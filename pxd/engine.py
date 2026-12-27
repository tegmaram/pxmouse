"""The input engine.

Responsibilities
  * find the mouse's evdev node and read it
  * GRAB it only while the active profile has an assignment that must replace the native
    button (otherwise events keep flowing natively and we merely observe)
  * when grabbed, forward every event to a virtual clone, minus swallowed buttons
  * run assignments (key / button / macro / command / dpi / profile / script)
  * switch profiles (focused app, manual, hot-key, script) and run per-profile Lua
  * record keyboard/mouse input into macro steps

Threads: `evdev` (event loop; never blocks), `ctl` (profile changes / script loading),
`monitor` (keyboards, for modifier state + recording), plus macro and Lua workers.
"""
import os
import re
import select
import subprocess
import threading
import time
import queue
from pathlib import Path

from evdev import InputDevice, UInput, UInputError, AbsInfo, ecodes as e, list_devices

from . import keys, wm
from .luaenv import LuaScript, ScriptError, ScriptHost
from .macro import MacroRunner
from .sink import Sink, TrackedSink

DEFAULT_IDS = ((0x046D, 0x4093),)       # Logitech PRO X Superlight
BUTTON_NAMES = list(keys.BTN_CODE)
SPAWN_MIN_INTERVAL = 0.1                 # a runaway macro must not fork-bomb the session


# =============================================================================== output
class UInputSink(Sink):
    """Synthetic keyboard + mouse (+ lazy absolute pointer) on /dev/uinput."""
    NAME = "pxmouse virtual input"

    def __init__(self):
        key_codes = list(range(1, 249)) + [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE, e.BTN_SIDE, e.BTN_EXTRA,
                                           e.BTN_FORWARD, e.BTN_BACK, e.BTN_TASK]
        caps = {e.EV_KEY: key_codes,
                e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL, e.REL_WHEEL_HI_RES, e.REL_HWHEEL_HI_RES]}
        self.ui = UInput(caps, name=self.NAME, vendor=0x0001, product=0x0001, version=1)
        self._abs = None
        self._lock = threading.Lock()
        self._last_spawn = 0.0

    def _emit(self, *events):
        with self._lock:
            for t, c, v in events:
                self.ui.write(t, c, v)
            self.ui.syn()

    def key(self, code, down): self._emit((e.EV_KEY, code, 1 if down else 0))
    def button(self, code, down): self._emit((e.EV_KEY, code, 1 if down else 0))

    def rel(self, dx, dy):
        evs = []
        if dx:
            evs.append((e.EV_REL, e.REL_X, int(dx)))
        if dy:
            evs.append((e.EV_REL, e.REL_Y, int(dy)))
        if evs:
            self._emit(*evs)

    def wheel(self, clicks):
        if clicks:
            self._emit((e.EV_REL, e.REL_WHEEL, int(clicks)), (e.EV_REL, e.REL_WHEEL_HI_RES, 120 * int(clicks)))

    def ensure_abs(self):
        """Create the absolute pointer if needed (separate so tests can grab it before any write)."""
        with self._lock:
            if self._abs is None:       # an absolute pointer spanning the whole layout (0..65535)
                ai = AbsInfo(value=0, min=0, max=65535, fuzz=0, flat=0, resolution=0)
                self._abs = UInput({e.EV_KEY: [e.BTN_LEFT], e.EV_ABS: [(e.ABS_X, ai), (e.ABS_Y, ai)]},
                                   name="pxmouse virtual absolute", vendor=0x0001, product=0x0002,
                                   input_props=[e.INPUT_PROP_POINTER])

    def abs_to(self, x, y):
        self.ensure_abs()
        with self._lock:
            self._abs.write(e.EV_ABS, e.ABS_X, max(0, min(65535, int(x))))
            self._abs.write(e.EV_ABS, e.ABS_Y, max(0, min(65535, int(y))))
            self._abs.syn()

    def spawn(self, cmd):
        now = time.monotonic()
        if now - self._last_spawn < SPAWN_MIN_INTERVAL:
            return
        self._last_spawn = now
        env = dict(os.environ)
        rt = Path(env.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
        env.setdefault("XDG_RUNTIME_DIR", str(rt))
        if "WAYLAND_DISPLAY" not in env:
            socks = sorted(p.name for p in rt.glob("wayland-*") if not p.name.endswith(".lock"))
            if socks:
                env["WAYLAND_DISPLAY"] = socks[0]
        wm.child_env(env)
        proc = subprocess.Popen(["sh", "-c", cmd], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        threading.Thread(target=proc.wait, name="reap", daemon=True).start()   # no zombies in a long-lived daemon

    def close(self):
        for u in (self.ui, self._abs):
            if u:
                try:
                    u.close()
                except OSError:
                    pass


# =============================================================================== input
class EvdevSource:
    """A physical evdev node, behind the small interface the engine (and tests) use."""

    def __init__(self, dev: InputDevice):
        self.dev = dev
        self.name = dev.name
        self.path = dev.path
        os.set_blocking(dev.fd, False)

    def fileno(self):
        return self.dev.fd

    def read(self):
        out = []
        try:
            for ev in self.dev.read():
                out.append((ev.type, ev.code, ev.value))
        except BlockingIOError:
            pass
        return out

    def grab(self): self.dev.grab()
    def ungrab(self): self.dev.ungrab()
    def pressed(self): return set(self.dev.active_keys())

    def make_forward(self):
        return UInputForward(self.dev)

    def close(self):
        try:
            self.dev.close()
        except OSError:
            pass


class UInputForward:
    """Virtual clone of a physical device, used only while the original is grabbed."""

    def __init__(self, dev: InputDevice):
        self.ui = UInput.from_device(dev, name="pxmouse forward (" + dev.name + ")")

    def write(self, t, c, v):
        self.ui.write(t, c, v)

    def close(self):
        try:
            self.ui.close()
        except OSError:
            pass


def discover(ids=DEFAULT_IDS):
    """The first evdev node that is the mouse (has relative motion + a left button)."""
    for path in list_devices():
        try:
            dev = InputDevice(path)
            caps = dev.capabilities()
            if (dev.info.vendor, dev.info.product) in ids and e.EV_REL in caps \
                    and e.BTN_LEFT in caps.get(e.EV_KEY, []):
                return EvdevSource(dev)
            dev.close()
        except OSError:
            continue
    return None


class Recorder:
    """Collects key/button/wheel (and optionally motion) events and turns them into macro steps."""

    def __init__(self, moves=False):
        self.moves = moves
        self.active = False
        self.events = []
        self._t_stop = None

    def start(self):
        self.events, self.active = [], True

    def feed(self, t, c, v, now=None):
        if not self.active:
            return
        now = time.monotonic() if now is None else now
        if t == e.EV_KEY and v in (0, 1):
            self.events.append((now, "key", c, v))
        elif t == e.EV_REL and c == e.REL_WHEEL and v:
            self.events.append((now, "wheel", c, v))
        elif t == e.EV_REL and self.moves and c in (e.REL_X, e.REL_Y) and v:
            self.events.append((now, "rel", c, v))

    def stop(self, now=None, trim_s=0.5):
        """-> list of macro steps. Drops the trailing left-click(s) made on the GUI's Stop button."""
        self.active = False
        now = time.monotonic() if now is None else now
        ev = list(self.events)
        while ev and ev[-1][1] == "key" and ev[-1][2] == e.BTN_LEFT and now - ev[-1][0] < trim_s:
            ev.pop()
        return self._to_steps(ev)

    @staticmethod
    def _to_steps(ev):
        steps, prev_t = [], None
        pend_dx = pend_dy = 0
        for (t, kind, c, v) in ev:
            if prev_t is not None:
                ms = int(round((t - prev_t) * 1000))
                if ms >= 5:
                    if pend_dx or pend_dy:
                        steps.append({"t": "move", "dx": pend_dx, "dy": pend_dy})
                        pend_dx = pend_dy = 0
                    if steps and steps[-1]["t"] == "delay":
                        steps[-1]["ms"] += ms
                    else:
                        steps.append({"t": "delay", "ms": ms})
            prev_t = t
            if kind == "key":
                act = "down" if v else "up"
                if c in keys.BTN_NAME_BY_CODE:
                    steps.append({"t": "button", "btn": keys.BTN_NAME_BY_CODE[c], "act": act})
                elif c < 249:
                    steps.append({"t": "key", "key": keys.key_name(c), "act": act})
            elif kind == "wheel":
                steps.append({"t": "wheel", "v": v})
            elif kind == "rel":
                if c == e.REL_X:
                    pend_dx += v
                else:
                    pend_dy += v
        if pend_dx or pend_dy:
            steps.append({"t": "move", "dx": pend_dx, "dy": pend_dy})
        # fold  down, (delay <= 80ms), up  of the same key/button into a single tap
        def target(st):
            return (st["t"], st.get("key") or st.get("btn"))

        out, i = [], 0
        while i < len(steps):
            s = steps[i]
            if s["t"] in ("key", "button") and s["act"] == "down":
                j = i + 1
                if j < len(steps) and steps[j]["t"] == "delay" and steps[j]["ms"] <= 80:
                    j += 1
                if j < len(steps) and steps[j]["t"] == s["t"] and steps[j]["act"] == "up" \
                        and target(steps[j]) == target(s):
                    out.append({**s, "act": "tap"})
                    i = j + 1
                    continue
            out.append(s)
            i += 1
        return out


class InputMonitor(threading.Thread):
    """Reads every other keyboard/mouse (never grabs) to track held keys and to record."""

    def __init__(self, on_event, ignore_ids=DEFAULT_IDS, log=lambda m: None):
        super().__init__(name="monitor", daemon=True)
        self.on_event = on_event
        self.ignore_ids = set(ignore_ids)
        self.log = log
        self._halt = threading.Event()
        self._devs = {}          # fd -> InputDevice
        self._seen = set()

    def stop(self):
        self._halt.set()

    def _scan(self):
        present = set(list_devices())
        for fd, dev in list(self._devs.items()):          # drop vanished devices
            if dev.path not in present:
                self._devs.pop(fd)
                self._seen.discard(dev.path)
                try:
                    dev.close()
                except OSError:
                    pass
        for path in present - self._seen:
            self._seen.add(path)
            try:
                dev = InputDevice(path)
            except OSError:
                continue
            caps = dev.capabilities().get(e.EV_KEY, [])
            if dev.name.startswith("pxmouse") or (dev.info.vendor, dev.info.product) in self.ignore_ids \
                    or not (e.KEY_A in caps or e.BTN_LEFT in caps):
                dev.close()
                continue
            os.set_blocking(dev.fd, False)
            self._devs[dev.fd] = dev

    def run(self):
        last_scan = 0.0
        while not self._halt.is_set():
            if time.monotonic() - last_scan > 2.0:
                self._scan()
                last_scan = time.monotonic()
            if not self._devs:
                self._halt.wait(0.5)
                continue
            try:
                r, _, _ = select.select(list(self._devs), [], [], 0.25)
            except (OSError, ValueError):
                self._scan()
                continue
            for fd in r:
                dev = self._devs.get(fd)
                if not dev:
                    continue
                try:
                    for ev in dev.read():
                        self.on_event(ev.type, ev.code, ev.value)
                except BlockingIOError:
                    pass
                except OSError:
                    self._devs.pop(fd, None)
                    self._seen.discard(dev.path)


# =============================================================================== engine
class Engine(ScriptHost):
    def __init__(self, hid, sink: Sink, discover_fn=discover, log=print, ids=DEFAULT_IDS, monitor=True):
        self.hid = hid
        self.raw_sink = sink
        self.tsink = TrackedSink(sink)
        self.sink = self.tsink                        # ScriptHost.sink
        # the default finder must honour the configured ids (it used to fall back to the built-in ones)
        self.discover_fn = (lambda: discover(ids)) if discover_fn is discover else discover_fn
        self._log = log
        self.ids = ids
        self.macros = MacroRunner(self.tsink, self._macro_lookup, self.log)
        self.recorder = Recorder()
        self.key_state = set()
        self.pressed_phys = set()                     # physical mouse buttons currently down
        self.primary_events = False
        self.grab_enabled = True
        self.grabbed = False
        self.device_name = None
        self.data = None
        self.profile = None
        self.active_id = None
        self.script = None
        self.script_error = None
        self._script_key = None
        self._manual_class = None
        self._last_window = ("", "")
        self.recent_classes = []                       # most-recent-first, for the profile editor's app picker
        self._routes = {}                             # evdev code -> route dict (see _on_button)
        self._fwd_down = set()
        self._lock = threading.RLock()
        self._halt = threading.Event()
        self._ctl_q = queue.Queue()
        self._threads = []
        self.logs = []
        self._log_lock = threading.Lock()
        self._monitor = InputMonitor(self._on_monitor, ids, self.log) if monitor else None
        self.on_state_change = lambda: None
        self.on_log_line = lambda line: None

    # ---- logging (also feeds the GUI's log view) ---------------------------------------------
    def log(self, msg):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        with self._log_lock:
            self.logs.append(line)
            del self.logs[:-500]
        self._log(line)
        try:
            self.on_log_line(line)
        except Exception:  # noqa: BLE001 - a broken subscriber must never break the engine
            pass

    def clear_log(self):
        with self._log_lock:
            self.logs.clear()

    def log_tail(self, n=200):
        with self._log_lock:
            return self.logs[-n:]

    # ---- lifecycle -------------------------------------------------------------------------
    def start(self):
        for target, name in ((self._loop, "evdev"), (self._ctl_loop, "ctl")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        if self._monitor:
            self._monitor.start()

    def stop(self):
        self._halt.set()
        self._ctl_q.put(None)
        if self._monitor:
            self._monitor.stop()
        for t in self._threads:
            t.join(2.0)
        self._stop_script()
        self.macros.stop_all()
        self.tsink.release_all()

    def panic(self):
        """Emergency: stop everything we are doing and give the mouse back to the system."""
        self.grab_enabled = False
        self.macros.stop_all()
        self._stop_script()
        self.tsink.release_all()
        self.log("panic: macros stopped, script stopped, grab released")

    # ---- profiles ----------------------------------------------------------------------------
    def set_store(self, data):
        """Install new profile data (called at startup and on every config change)."""
        self._ctl(self._apply_store, data)

    def _ctl(self, fn, *args):
        self._ctl_q.put((fn, args))

    def _ctl_loop(self):
        while not self._halt.is_set():
            item = self._ctl_q.get()
            if item is None:
                break
            fn, args = item
            try:
                fn(*args)
            except Exception as ex:  # noqa: BLE001
                self.log(f"error: {fn.__name__}: {ex}")

    def _profile(self, pid):
        return next((p for p in (self.data or {}).get("profiles", []) if p["id"] == pid), None)

    def _apply_store(self, data):
        with self._lock:
            old = self.profile
            self.data = data
            pid = self.active_id if self._profile(self.active_id) else data["default_profile"]
            new = self._profile(pid)
            if self.active_id is None or pid != self.active_id:
                self._activate_locked(pid, reason="config")
            else:
                self.profile = new
                if self._script_key != self._script_sig(new):
                    self._start_script_locked()
                if old and (old.get("dpi") != new.get("dpi") or old.get("rate") != new.get("rate")):
                    self.hid.apply(new.get("dpi"), new.get("rate"))
            if data.get("auto_switch") and not self._manual_class:
                self._ctl_resolve_window()
            self.on_state_change()

    def activate(self, pid, manual=True):
        """Thread-safe request to switch profiles."""
        self._ctl(self._activate, pid, manual)

    def _activate(self, pid, manual=True):
        with self._lock:
            if not self._profile(pid):
                self.log(f"unknown profile {pid!r}")
                return
            if manual:
                self._manual_class = self._last_window[0] or "?"
            self._activate_locked(pid, reason="manual" if manual else "app")

    def _activate_locked(self, pid, reason):
        new = self._profile(pid)
        if new is None:
            return
        if pid == self.active_id and new is self.profile:
            return
        old_id = self.active_id
        if self.script:                           # let PROFILE_DEACTIVATED run before the script goes
            self.script.fire("PROFILE_DEACTIVATED", 0, "mouse")
            end = time.monotonic() + 0.5
            while not self.script.idle() and time.monotonic() < end:
                time.sleep(0.01)
        self._stop_script()
        self.macros.stop_all(wait=0.3)
        self.active_id, self.profile = pid, new
        self.log(f"profile: {new['name']} ({reason})" + (f" <- {old_id}" if old_id else ""))
        self._start_script_locked()
        if new.get("dpi") or new.get("rate"):
            self.hid.apply(new.get("dpi"), new.get("rate"))
        self.on_state_change()

    @staticmethod
    def _script_sig(p):
        s = p.get("script") or {}
        return (bool(s.get("enabled")), s.get("source", "")) if s.get("enabled") else (False, "")

    def _stop_script(self):
        if self.script:
            self.script.stop()
            self.script = None
        self._script_key = None
        self.primary_events = False

    def _start_script_locked(self):
        self._stop_script()
        p = self.profile
        self._script_key = self._script_sig(p)
        self.script_error = None
        sc = p.get("script") or {}
        if not sc.get("enabled") or not sc.get("source", "").strip():
            return
        try:
            self.script = LuaScript(sc["source"], self, name=p["id"])
            self.script.fire("PROFILE_ACTIVATED", 0, "mouse")
            self.log(f"script loaded for {p['name']}")
        except ScriptError as ex:
            self.script_error = str(ex)
            self.log(f"script error: {ex}")

    # ---- app matching ------------------------------------------------------------------------
    def on_window(self, cls, title):
        self._last_window = (cls, title)
        if cls:
            self.recent_classes = ([cls] + [c for c in self.recent_classes if c != cls])[:15]
        self._ctl(self._on_window, cls, title)

    def _on_window(self, cls, title):
        with self._lock:
            if not self.data or not self.data.get("auto_switch"):
                return
            if self._manual_class is not None:
                if cls == self._manual_class:
                    return
                self._manual_class = None
            pid = self.match_profile(cls, title)
            if pid != self.active_id:
                self._activate_locked(pid, reason="app")

    def _ctl_resolve_window(self):
        cls, title = self._last_window
        pid = self.match_profile(cls, title)
        if pid != self.active_id:
            self._activate_locked(pid, reason="app")

    def match_profile(self, cls, title):
        for p in self.data["profiles"]:
            m = p.get("match") or {}
            c, t = m.get("class", ""), m.get("title", "")
            if not c and not t:
                continue
            try:
                if (not c or re.search(c, cls or "")) and (not t or re.search(t, title or "")):
                    return p["id"]
            except re.error:
                continue
        return self.data["default_profile"]

    # ---- ScriptHost -------------------------------------------------------------------------
    def mouse_pressed(self, btn_name): return btn_name in self.pressed_phys
    def key_pressed(self, code): return code in self.key_state
    def cursor_pos(self): return wm.cursor_pos_scaled()
    def abort_macros(self): self.macros.abort()
    def set_primary_events(self, enabled): self.primary_events = bool(enabled)
    def dpi_op(self, op, value=None): self.hid.dpi_op(op, value)
    def get_dpi(self): return self.hid.get_dpi()
    def set_profile(self, pid): self.activate(pid, manual=True)
    def profile_op(self, op, pid=None):
        """Thread-safe next/prev/set from the CLI or a script."""
        self._ctl(self._profile_op, {"op": op, "id": pid} if pid else {"op": op})
    def spawn(self, cmd): self.tsink.spawn(cmd)

    def lock_on(self, name):
        for p in Path("/sys/class/leds").glob(f"*::{name}"):
            try:
                if int((p / "brightness").read_text()) > 0:
                    return True
            except (OSError, ValueError):
                pass
        return False

    def play_macro(self, name, abort):
        m = self._find_macro(name)
        if not m:
            self.log(f"PlayMacro: no macro named {name!r}")
            return
        run = self.macros.press(m["id"], trigger=("lua", threading.get_ident()))
        while run and not run.done.wait(0.02):
            if abort.is_set():
                run.stop()
                break

    def _find_macro(self, key):
        for m in (self.data or {}).get("macros", []):
            if m["id"] == key or m.get("name") == key:
                return m
        return None

    def _macro_lookup(self, mid):
        return self._find_macro(mid)

    # ---- recording ----------------------------------------------------------------------------
    def record_start(self, moves=False):
        self.recorder = Recorder(moves)
        self.recorder.start()

    def record_stop(self):
        return self.recorder.stop()

    # ---- input events ---------------------------------------------------------------------------
    def _on_monitor(self, t, c, v):
        if t == e.EV_KEY and v in (0, 1) and c < 249:
            (self.key_state.add if v else self.key_state.discard)(c)
        self.recorder.feed(t, c, v)

    def _want_grab(self):
        p = self.profile
        if not p or not self.grab_enabled or not (self.data or {}).get("software_enabled", True):
            return False
        return any((p["assignments"].get(n) or {"type": "default"})["type"] != "default" for n in BUTTON_NAMES)

    def _loop(self):
        src = fwd = None
        grab_block_until = 0.0
        while not self._halt.is_set():
            try:
                if src is None:
                    src = self.discover_fn()
                    if src is None:
                        self._halt.wait(1.0)
                        continue
                    self.device_name = src.name
                    self.pressed_phys.clear()
                    self._routes.clear()
                    self.log(f"mouse found: {src.name}")
                    self.on_state_change()
                want = self._want_grab()
                if want != self.grabbed and not self.pressed_phys and time.monotonic() >= grab_block_until:
                    try:
                        if want:
                            fwd = src.make_forward()
                            src.grab()
                            self.grabbed = True
                            self.log("grab: on (software assignments active)")
                        else:
                            src.ungrab()
                            self.grabbed = False
                            self._close_forward(fwd)
                            fwd = None
                            self.log("grab: off (native input)")
                        self.on_state_change()
                    except (OSError, UInputError) as ex:    # UInputError (no /dev/uinput access) is not an OSError
                        self.log(f"grab change failed: {ex}")
                        if want:
                            self._close_forward(fwd)
                            fwd = None
                        grab_block_until = time.monotonic() + 5.0
                r, _, _ = select.select([src.fileno()], [], [], 0.2)
                if r:
                    self._process(src.read(), fwd if self.grabbed else None)
            except OSError as ex:                                  # device vanished
                self.log(f"mouse lost: {ex}")
                self._close_forward(fwd)
                fwd = None
                if src:
                    src.close()
                src = None
                self.grabbed = False
                self.pressed_phys.clear()
                self.device_name = None
                self.on_state_change()
                self._halt.wait(0.5)
            except Exception as ex:  # noqa: BLE001 - never leave the mouse grabbed after a bug
                self.log(f"engine error: {type(ex).__name__}: {ex}")
                try:
                    if src and self.grabbed:
                        src.ungrab()
                except OSError:
                    pass
                self._close_forward(fwd)
                fwd = None
                self.grabbed = False
                grab_block_until = time.monotonic() + 5.0
        try:
            if src and self.grabbed:
                src.ungrab()
        except OSError:
            pass
        self._close_forward(fwd)
        if src:
            src.close()
        self.grabbed = False

    def _close_forward(self, fwd):
        if fwd is None:
            return
        for c in sorted(self._fwd_down):                     # never leave a button down on the clone
            try:
                fwd.write(e.EV_KEY, c, 0)
                fwd.write(e.EV_SYN, e.SYN_REPORT, 0)
            except OSError:
                break
        self._fwd_down.clear()
        fwd.close()

    def _process(self, events, fwd):
        for (t, c, v) in events:
            forward = True
            if t == e.EV_KEY and c in keys.BTN_NAME_BY_CODE and v in (0, 1):
                forward = self._on_button(keys.BTN_NAME_BY_CODE[c], c, v, grabbed=fwd is not None)
                self.recorder.feed(t, c, v)
                if forward and fwd is not None:
                    (self._fwd_down.add if v else self._fwd_down.discard)(c)
            elif t == e.EV_REL and c == e.REL_WHEEL:
                self.recorder.feed(t, c, v)
            elif t == e.EV_REL and self.recorder.active and self.recorder.moves:
                self.recorder.feed(t, c, v)
            elif t == e.EV_SYN and c == e.SYN_DROPPED:
                self.log("evdev: events dropped (resync)")
            if forward and fwd is not None:
                fwd.write(t, c, v)

    def _on_button(self, name, code, value, grabbed):
        """Returns True when the original event should still reach the system."""
        lgs = keys.LGS_BY_BTN[name]
        if value == 1:
            self.pressed_phys.add(name)
            action = (self.profile["assignments"].get(name) if self.profile else None) or {"type": "default"}
            if not grabbed:
                action = {"type": "default"}           # cannot replace what we do not hold
            t = action["type"]
            swallow = t != "default"
            sc = self.script
            to_script = bool(sc) and t in ("default", "script") and (lgs not in (1, 3) or self.primary_events)
            route = {"action": action, "swallow": swallow, "to_script": to_script, "lgs": lgs}
            self._routes[code] = route
            if to_script:
                sc.fire("MOUSE_BUTTON_PRESSED", lgs, "mouse")
            if swallow:
                self._act_press(name, route)
            return not swallow
        self.pressed_phys.discard(name)
        route = self._routes.pop(code, None) or {"action": {"type": "default"}, "swallow": False, "to_script": False}
        sc = self.script
        if route["to_script"] and sc:
            sc.fire("MOUSE_BUTTON_RELEASED", route["lgs"], "mouse")
        if route["swallow"]:
            self._act_release(name, route)
        return not route["swallow"]

    # ---- actions --------------------------------------------------------------------------------
    def _act_press(self, name, route):
        a = route["action"]
        t = a["type"]
        try:
            if t == "key":
                for c in keys.parse_combo(a["keys"]):
                    self.tsink.key(c, True)
            elif t == "button":
                self.tsink.button(keys.BTN_CODE[a["btn"]], True)
            elif t == "macro":
                self.macros.press(a["id"], trigger=name)
            elif t == "command":
                self.tsink.spawn(a["cmd"])
            elif t == "dpi":
                if a["op"] == "shift":
                    route["prev_dpi"] = self.hid.get_dpi()
                    self.hid.dpi_op("set", a["value"])
                else:
                    self.hid.dpi_op(a["op"], a.get("value"))
            elif t == "profile":
                self._profile_op(a)
        except Exception as ex:  # noqa: BLE001
            self.log(f"assignment error ({name}): {ex}")

    def _act_release(self, name, route):
        a = route["action"]
        t = a["type"]
        try:
            if t == "key":
                for c in reversed(keys.parse_combo(a["keys"])):
                    self.tsink.key(c, False)
            elif t == "button":
                self.tsink.button(keys.BTN_CODE[a["btn"]], False)
            elif t == "macro":
                self.macros.release(name)
            elif t == "dpi" and a["op"] == "shift" and route.get("prev_dpi"):
                self.hid.dpi_op("set", route["prev_dpi"])
        except Exception as ex:  # noqa: BLE001
            self.log(f"assignment error ({name}): {ex}")

    def _profile_op(self, a):
        ids = [p["id"] for p in self.data["profiles"]]
        if not ids:
            return
        if a["op"] == "set":
            self.activate(a["id"], manual=True)
            return
        i = ids.index(self.active_id) if self.active_id in ids else 0
        self.activate(ids[(i + (1 if a["op"] == "next" else -1)) % len(ids)], manual=True)

    # ---- status -----------------------------------------------------------------------------------
    def status(self):
        p = self.profile or {}
        return {"device": self.device_name, "grabbed": self.grabbed, "profile": self.active_id,
                "profile_name": p.get("name"), "script_running": bool(self.script),
                "script_error": self.script_error, "macros_running": self.macros.running(),
                "auto_switch": bool((self.data or {}).get("auto_switch")),
                "software_enabled": bool((self.data or {}).get("software_enabled", True)),
                "window": list(self._last_window), "recent": list(self.recent_classes),
                "hid": self.hid.snapshot(),
                "recording": self.recorder.active}
