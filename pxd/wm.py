"""Focused-window tracking (for per-app profiles) across Linux desktops.

The engine only needs one thing from the desktop: which window has focus, as
(class, title). Hyprland exposes that over its IPC sockets, sway and i3 over
i3-ipc, KDE Plasma Wayland through kdotool, niri through its CLI, and plain X11
sessions (plus XWayland windows) through libX11. Backends are probed in that
order; set PXMOUSE_WM=hypr|i3|kwin|niri|x11|none to force one.

Every backend is a daemon thread with the same small interface:

    name              short label for the log and status
    start() / stop()  run and shut down the watcher
    active()          -> (class, title), or ("", "") when unknown
    cursor_scaled()   -> (x, y) in 0..65535 over the whole layout (centre if unsupported)
"""
import ctypes
import ctypes.util
import json
import os
import shutil
import socket
import struct
import subprocess
import threading
from pathlib import Path

from . import hypr

CENTER = (32767, 32767)
BACKENDS = ("hypr", "i3", "niri", "kwin", "x11")


# =============================================================================== base
class _Watcher(threading.Thread):
    name = "none"

    def __init__(self, on_window, log=lambda m: None):
        super().__init__(name="wm-" + self.name, daemon=True)
        self.on_window = on_window
        self.log = log
        self._halt = threading.Event()
        self._last = None

    def stop(self):
        self._halt.set()

    def _emit(self, cls, title):
        key = (cls or "", title or "")
        if key != self._last:
            self._last = key
            try:
                self.on_window(*key)
            except Exception as ex:  # noqa: BLE001 - a broken handler must not kill the watcher
                self.log(f"wm: handler error: {ex}")

    def active(self):
        return "", ""

    def cursor_scaled(self):
        return CENTER

    def _loop(self):
        """One connection's worth of work. Override in subclasses."""

    def run(self):
        try:
            self._loop()
        except Exception as ex:  # noqa: BLE001
            self.log(f"wm[{self.name}]: stopped: {ex}")


class _PollWatcher(_Watcher):
    interval = 0.4

    def _loop(self):
        while not self._halt.is_set():
            try:
                self._emit(*self.active())
            except Exception as ex:  # noqa: BLE001
                self.log(f"wm[{self.name}]: {ex}")
            self._halt.wait(self.interval)


class NoneWatcher(_Watcher):
    """No supported desktop found: stay quiet and leave profiles manual."""
    name = "none"

    def run(self):
        self.log("wm: no supported window tracker found; per-app profiles stay manual "
                "(Hyprland, sway/i3, KDE + kdotool, niri and X11 are supported; PXMOUSE_WM forces one)")


# =============================================================================== Hyprland
class Hypr(hypr.Watcher):
    name = "hypr"

    def cursor_scaled(self):
        return hypr.cursor_pos_scaled()


# =============================================================================== sway / i3
I3_EVENT = 1 << 31
I3_WINDOW_EVENT = I3_EVENT | 3
_I3_MAGIC = b"i3-ipc"
_I3_HEADER = struct.Struct("<6sII")


def i3_socket():
    """Locate the running sway/i3 IPC socket (environment, then defaults)."""
    for var in ("SWAYSOCK", "I3SOCK"):
        p = os.environ.get(var)
        if p and os.path.exists(p):
            return p
    rt = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    for exe in ("sway", "i3"):
        path = shutil.which(exe)
        if not path:
            continue
        try:
            r = subprocess.run([path, "--get-socketpath"], capture_output=True, text=True, timeout=1.5)
        except (OSError, subprocess.SubprocessError):
            continue
        p = r.stdout.strip()
        if r.returncode == 0 and p and os.path.exists(p):
            return p
    cands = list(rt.glob("sway-ipc.*.sock")) + list(rt.glob("i3/ipc-socket.*"))
    cands = [p for p in cands if p.exists()]
    if cands:
        return str(max(cands, key=lambda p: p.stat().st_mtime))
    return None


def i3_pack(mtype, payload=b""):
    """Frame an i3-ipc message. Python objects are sent as JSON."""
    if not isinstance(payload, (bytes, bytearray)):
        payload = json.dumps(payload).encode()
    payload = bytes(payload)
    return _I3_HEADER.pack(_I3_MAGIC, len(payload), mtype) + payload


def i3_unpack(buf):
    """-> ((mtype, data), rest) or (None, buf) when more bytes are needed."""
    if len(buf) < _I3_HEADER.size:
        return None, buf
    magic, length, mtype = _I3_HEADER.unpack_from(buf)
    if magic != _I3_MAGIC:
        raise ValueError("not an i3-ipc stream")
    end = _I3_HEADER.size + length
    if len(buf) < end:
        return None, buf
    payload = bytes(buf[_I3_HEADER.size:end])
    try:
        data = json.loads(payload.decode(errors="replace"))
    except ValueError:
        data = payload.decode(errors="replace")
    return (mtype, data), buf[end:]


class I3Conn:
    """A connected i3-ipc socket with synchronous request/reply + event reads."""

    def __init__(self, sock):
        self.sock = sock
        self._buf = b""

    @classmethod
    def connect(cls, path, timeout=1.0):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(timeout)
            s.connect(path)
        except OSError:
            s.close()
            raise
        return cls(s)

    def send(self, mtype, payload=b""):
        self.sock.sendall(i3_pack(mtype, payload))

    def read(self):
        """Next message. socket.timeout bubbles up to the caller."""
        while True:
            msg, self._buf = i3_unpack(self._buf)
            if msg is not None:
                return msg
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("i3-ipc connection closed")
            self._buf += chunk

    def request(self, mtype, payload=b""):
        self.send(mtype, payload)
        while True:
            kind, data = self.read()
            if not kind & I3_EVENT:
                return data

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def focused_from_tree(tree):
    """The focused leaf window in a GET_TREE reply -> (class, title)."""
    found = ("", "")
    stack = [tree]
    while stack:
        n = stack.pop()
        if not isinstance(n, dict):
            continue
        if n.get("focused") and n.get("type") in ("con", "floating_con"):
            props = n.get("window_properties") or {}
            cls = props.get("class") or n.get("app_id") or ""
            title = n.get("name") or props.get("title") or ""
            if cls or title:
                found = (cls, title)      # deeper nodes come later and win
        stack.extend(reversed(n.get("nodes") or []))
        stack.extend(reversed(n.get("floating_nodes") or []))
    return found


class I3(_Watcher):
    name = "sway/i3"

    def __init__(self, on_window, log=lambda m: None, path=None):
        super().__init__(on_window, log)
        self.path = path

    def _get_active(self, conn):
        return focused_from_tree(conn.request(4))          # GET_TREE

    def _loop(self):
        warned = False
        while not self._halt.is_set():
            path = self.path or i3_socket()
            if not path:
                if not warned:
                    self.log("wm: sway/i3 socket not found; will keep trying")
                    warned = True
                self._halt.wait(2.0)
                continue
            conn = None
            try:
                conn = I3Conn.connect(path)
                conn.sock.settimeout(1.0)
                conn.request(2, ["window"])                # SUBSCRIBE window events
                warned = False
                self._emit(*self._get_active(conn))
                while not self._halt.is_set():
                    try:
                        mtype, _ = conn.read()
                    except socket.timeout:
                        continue
                    if mtype == I3_WINDOW_EVENT:
                        self._emit(*self._get_active(conn))
            except (OSError, ValueError, ConnectionError) as ex:
                if not self._halt.is_set():
                    self.log(f"wm: sway/i3 connection lost ({ex}); retrying")
            finally:
                if conn:
                    conn.close()
            self._halt.wait(2.0)


# =============================================================================== niri
def niri_active():
    try:
        r = subprocess.run(["niri", "msg", "--json", "focused-window"], capture_output=True, text=True,
                           timeout=1.0)
        if r.returncode != 0 or not r.stdout.strip():
            return "", ""
        d = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "", ""
    if not isinstance(d, dict):
        return "", ""
    return d.get("app_id") or "", d.get("title") or ""


class Niri(_PollWatcher):
    name = "niri"
    interval = 0.5

    def active(self):
        return niri_active()


# =============================================================================== KDE Plasma (kdotool)
def _kdotool(*args):
    try:
        r = subprocess.run(["kdotool", *args], capture_output=True, text=True, timeout=1.5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def kwin_active():
    out = _kdotool("getactivewindow", "getwindowname", "getwindowclassname")
    lines = [ln.strip() for ln in out.splitlines()] if out else []
    if len(lines) >= 2:
        return lines[1], lines[0]
    title = lines[0] if lines else ""
    cls = _kdotool("getactivewindow", "getwindowclassname")
    return cls, title


class KWin(_PollWatcher):
    name = "kwin"
    interval = 0.6

    def active(self):
        return kwin_active()


# =============================================================================== X11 / XWayland
class _X11Conn:
    """The few libX11 calls we need, via ctypes (no python-xlib dependency)."""

    def __init__(self):
        name = ctypes.util.find_library("X11") or "libX11.so.6"
        L = ctypes.CDLL(name)
        L.XOpenDisplay.restype = ctypes.c_void_p
        L.XOpenDisplay.argtypes = [ctypes.c_char_p]
        L.XCloseDisplay.argtypes = [ctypes.c_void_p]
        L.XDefaultRootWindow.restype = ctypes.c_ulong
        L.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        L.XDefaultScreen.argtypes = [ctypes.c_void_p]
        L.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        L.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        L.XInternAtom.restype = ctypes.c_ulong
        L.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        L.XGetWindowProperty.restype = ctypes.c_int
        L.XGetWindowProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long,
                                         ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
                                         ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
                                         ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                                         ctypes.POINTER(ctypes.c_void_p)]
        L.XFree.argtypes = [ctypes.c_void_p]
        L.XQueryPointer.restype = ctypes.c_int
        L.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                    ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
                                    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                                    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_uint)]
        self.L = L
        self.dpy = L.XOpenDisplay(None)
        if not self.dpy:
            raise OSError("cannot open X display")
        self.root = L.XDefaultRootWindow(self.dpy)
        self._atoms = {}

    def atom(self, name):
        if name not in self._atoms:
            self._atoms[name] = self.L.XInternAtom(self.dpy, name.encode(), 0)
        return self._atoms[name]

    def prop(self, win, name):
        """-> (bytes for format 8 | list[int] for format 32 | None, actual_type)."""
        actual, fmt = ctypes.c_ulong(), ctypes.c_int()
        n, after, data = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_void_p()
        status = self.L.XGetWindowProperty(self.dpy, win, self.atom(name), 0, 4096, 0, 0,
                                           ctypes.byref(actual), ctypes.byref(fmt), ctypes.byref(n),
                                           ctypes.byref(after), ctypes.byref(data))
        if status != 0 or not data.value:
            return None, 0
        try:
            if fmt.value == 8:
                raw = ctypes.string_at(data.value, n.value)
            elif fmt.value == 32:
                raw = list((ctypes.c_ulong * n.value).from_address(data.value))
            else:
                raw = None
            return raw, actual.value
        finally:
            self.L.XFree(data)

    def active(self):
        raw, _ = self.prop(self.root, "_NET_ACTIVE_WINDOW")
        if not isinstance(raw, list) or not raw or not raw[0]:
            return "", ""
        win = raw[0]
        cls = ""
        raw_cls, _ = self.prop(win, "WM_CLASS")
        if isinstance(raw_cls, bytes) and raw_cls:
            parts = [p.decode(errors="replace") for p in raw_cls.split(b"\0") if p]
            cls = parts[-1] if parts else ""
        title = ""
        for prop in ("_NET_WM_NAME", "WM_NAME"):
            raw_t, _ = self.prop(win, prop)
            if isinstance(raw_t, bytes) and raw_t:
                title = raw_t.decode(errors="replace").strip("\0")
                break
        return cls, title

    def cursor_scaled(self):
        root_ret, child_ret = ctypes.c_ulong(), ctypes.c_ulong()
        rx, ry = ctypes.c_int(), ctypes.c_int()
        wx, wy = ctypes.c_int(), ctypes.c_int()
        mask = ctypes.c_uint()
        if not self.L.XQueryPointer(self.dpy, self.root, ctypes.byref(root_ret), ctypes.byref(child_ret),
                                    ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(wx), ctypes.byref(wy),
                                    ctypes.byref(mask)):
            return CENTER
        scr = self.L.XDefaultScreen(self.dpy)
        w, h = self.L.XDisplayWidth(self.dpy, scr), self.L.XDisplayHeight(self.dpy, scr)
        if w <= 0 or h <= 0:
            return CENTER
        return (int(max(0, min(65535, rx.value / w * 65535))),
                int(max(0, min(65535, ry.value / h * 65535))))

    def close(self):
        try:
            self.L.XCloseDisplay(self.dpy)
        except OSError:
            pass


def x11_cursor_scaled():
    try:
        c = _X11Conn()
    except OSError:
        return CENTER
    try:
        return c.cursor_scaled()
    finally:
        c.close()


class X11(_PollWatcher):
    name = "x11"

    def _loop(self):
        try:
            conn = _X11Conn()
        except OSError as ex:
            self.log(f"wm[x11]: {ex}")
            return
        try:
            while not self._halt.is_set():
                try:
                    self._emit(*conn.active())
                except Exception as ex:  # noqa: BLE001
                    self.log(f"wm[x11]: {ex}")
                self._halt.wait(self.interval)
        finally:
            conn.close()


# =============================================================================== detection
def _libx11_ok():
    try:
        return bool(ctypes.util.find_library("X11") or ctypes.CDLL("libX11.so.6"))
    except OSError:
        return False


def available(key):
    if key == "hypr":
        return hypr.find_instance() is not None
    if key == "i3":
        return i3_socket() is not None
    if key == "niri":
        return bool(shutil.which("niri")) and (
            "NIRI_SOCKET" in os.environ or "niri" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower())
    if key == "kwin":
        return bool(shutil.which("kdotool")) and bool(os.environ.get("WAYLAND_DISPLAY"))
    if key == "x11":
        return bool(os.environ.get("DISPLAY")) and _libx11_ok()
    return False


def forced_backend():
    """PXMOUSE_WM override, normalised; '' when automatic."""
    raw = os.environ.get("PXMOUSE_WM", "").strip().lower()
    if not raw or raw == "auto":
        return ""
    if raw in ("none", "off", "0"):
        return "none"
    return {"hyprland": "hypr", "sway": "i3", "kde": "kwin"}.get(raw, raw)


def choose_backend():
    forced = forced_backend()
    if forced == "none" or forced in BACKENDS:
        return forced
    if forced:
        return "none"
    return next((k for k in BACKENDS if available(k)), "none")


def active_window():
    """One-shot (class, title) from the detected backend, or ('', '')."""
    key = choose_backend()
    try:
        if key == "hypr":
            return hypr.active_window()
        if key == "i3":
            path = i3_socket()
            if not path:
                return "", ""
            conn = I3Conn.connect(path, timeout=1.0)
            try:
                return focused_from_tree(conn.request(4))
            finally:
                conn.close()
        if key == "niri":
            return niri_active()
        if key == "kwin":
            return kwin_active()
        if key == "x11":
            c = _X11Conn()
            try:
                return c.active()
            finally:
                c.close()
    except (OSError, ValueError, ConnectionError):
        pass
    return "", ""


def cursor_pos_scaled():
    key = choose_backend()
    if key == "hypr":
        return hypr.cursor_pos_scaled()
    if key == "x11":
        return x11_cursor_scaled()
    return CENTER


def create_watcher(on_window, log=lambda m: None):
    """Build the best watcher for this session (or a quiet NoneWatcher)."""
    forced = forced_backend()
    if forced and forced not in BACKENDS and forced != "none":
        log(f"wm: unknown PXMOUSE_WM={forced!r}; expected one of {', '.join(BACKENDS)} or none")
        key = "none"
    elif forced and forced != "none" and not available(forced):
        log(f"wm: PXMOUSE_WM={forced!r} forced, but that backend is not available")
        key = "none"
    elif forced in BACKENDS:
        key = forced
    elif forced == "none":
        key = "none"
    else:
        key = next((k for k in BACKENDS if available(k)), "none")
    cls = {"hypr": Hypr, "i3": I3, "niri": Niri, "kwin": KWin, "x11": X11, "none": NoneWatcher}[key]
    w = cls(on_window, log)
    if key != "none":
        log(f"wm: window tracking via {w.name}")
    return w


def child_env(env):
    """Make session variables available to processes spawned by macros / scripts."""
    inst = hypr.find_instance()
    if inst:
        env.setdefault("HYPRLAND_INSTANCE_SIGNATURE", inst.name)
    if not env.get("SWAYSOCK") and not env.get("I3SOCK"):
        p = i3_socket()
        if p:
            env.setdefault("SWAYSOCK" if "sway" in p else "I3SOCK", p)
    return env
