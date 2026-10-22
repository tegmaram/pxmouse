"""Hyprland IPC: focused-window events (for per-app profiles) and cursor position.

Works without HYPRLAND_INSTANCE_SIGNATURE in the environment (the systemd user service
starts before the session sets it): the newest instance directory is discovered and the
connection is retried until Hyprland is there.
"""
import json
import os
import socket
import threading
from pathlib import Path


def _runtime():
    return Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))


def find_instance():
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    base = _runtime() / "hypr"
    if sig and (base / sig / ".socket2.sock").exists():
        return base / sig
    cands = [p for p in base.glob("*/.socket2.sock")] if base.is_dir() else []
    if not cands:
        return None
    return max((p.parent for p in cands), key=lambda p: p.stat().st_mtime)


def request(cmd: str, timeout=1.0):
    """Send a command to Hyprland's request socket (e.g. 'j/activewindow', 'cursorpos')."""
    inst = find_instance()
    if not inst:
        raise OSError("Hyprland not running")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(inst / ".socket.sock"))
        s.sendall(cmd.encode())
        chunks = []
        while True:
            b = s.recv(65536)
            if not b:
                break
            chunks.append(b)
        return b"".join(chunks).decode(errors="replace")
    finally:
        s.close()


def active_window():
    """-> (class, title) of the focused window, or ('', '')."""
    try:
        d = json.loads(request("j/activewindow"))
        return d.get("class", "") or "", d.get("title", "") or ""
    except (OSError, ValueError, AttributeError):
        return "", ""


def cursor_pos_scaled():
    """Cursor position scaled to 0..65535 over the whole monitor layout (G HUB convention)."""
    try:
        x, y = (float(v) for v in request("cursorpos").replace(",", " ").split()[:2])
        mons = json.loads(request("j/monitors"))
        w = max(m["x"] + m["width"] / m.get("scale", 1) for m in mons)
        h = max(m["y"] + m["height"] / m.get("scale", 1) for m in mons)
        return int(max(0, min(65535, x / w * 65535))), int(max(0, min(65535, y / h * 65535)))
    except (OSError, ValueError, KeyError, ZeroDivisionError):
        return 32767, 32767


class Watcher(threading.Thread):
    """Calls on_window(class, title) whenever focus or the focused window's title changes."""

    def __init__(self, on_window, log=lambda m: None):
        super().__init__(name="hypr", daemon=True)
        self.on_window = on_window
        self.log = log
        self._halt = threading.Event()
        self._last = None

    def stop(self):
        self._halt.set()

    def _emit(self, cls, title):
        if (cls, title) != self._last:
            self._last = (cls, title)
            try:
                self.on_window(cls, title)
            except Exception as ex:  # noqa: BLE001
                self.log(f"hypr: handler error: {ex}")

    def run(self):
        warned = False
        while not self._halt.is_set():
            inst = find_instance()
            if not inst:
                if not warned:
                    self.log("hypr: Hyprland not found yet; will keep trying")
                    warned = True
                self._halt.wait(2.0)
                continue
            warned = False
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(str(inst / ".socket2.sock"))
                s.settimeout(1.0)
                self._emit(*active_window())
                buf = b""
                while not self._halt.is_set():
                    try:
                        chunk = s.recv(8192)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        ev, _, data = line.decode(errors="replace").partition(">>")
                        if ev == "activewindow":
                            cls, _, title = data.partition(",")
                            self._emit(cls, title)
                        elif ev == "closewindow":
                            self._emit(*active_window())
            except OSError as ex:
                self.log(f"hypr: connection lost ({ex}); retrying")
            finally:
                s.close()
            self._halt.wait(2.0)
