"""Sandboxed Lua 5.3 scripting with the G HUB API.

A script defines ``function OnEvent(event, arg, family) ... end`` exactly like G HUB.
Events delivered:
    PROFILE_ACTIVATED / PROFILE_DEACTIVATED   arg = 0
    MOUSE_BUTTON_PRESSED / MOUSE_BUTTON_RELEASED   arg = G HUB button number
        1 left, 2 middle, 3 right, 4 back, 5 forward   (family = "mouse")
    Buttons 1 and 3 are only delivered after EnablePrimaryMouseButtonEvents(true).

API (G HUB compatible): OutputLogMessage, ClearLog, Sleep, GetRunningTime, GetDate,
    PressMouseButton, ReleaseMouseButton, PressAndReleaseMouseButton, IsMouseButtonPressed,
    PressKey, ReleaseKey, PressAndReleaseKey, IsModifierPressed, IsKeyLockOn,
    MoveMouseWheel, MoveMouseRelative, MoveMouseTo, GetMousePosition,
    EnablePrimaryMouseButtonEvents, PlayMacro, AbortMacro, GetMKeyState, SetMKeyState.
Extensions (not in G HUB): SetDPI, NextDPI, PrevDPI, GetDPI, SetProfile, RunCommand.

Everything runs on ONE worker thread per script (events are queued and handled in order,
like G HUB). Runaway loops are killed by an instruction-count hook; pcall cannot swallow
that. Memory is capped.
"""
import queue
import threading
import time

from . import keys

MAX_MEMORY = 64 * 1024 * 1024
HOOK_EVERY = 2000          # VM instructions between abort checks
KEY_TAP_S = 0.008
LOAD_TIMEOUT = 10.0       # a top-level chunk that never returns is killed after this long


class ScriptError(Exception):
    pass


class _Aborted(Exception):
    pass


class ScriptHost:
    """What a script may reach. The engine implements this; tests subclass it."""
    sink = None

    def log(self, msg: str): ...
    def clear_log(self): ...
    def mouse_pressed(self, btn_name: str) -> bool: return False
    def key_pressed(self, code: int) -> bool: return False
    def lock_on(self, name: str) -> bool: return False
    def cursor_pos(self): return (32767, 32767)
    def play_macro(self, name: str, abort: threading.Event): ...
    def abort_macros(self): ...
    def set_primary_events(self, enabled: bool): ...
    def dpi_op(self, op: str, value=None): ...
    def get_dpi(self): return 0
    def set_profile(self, pid: str): ...
    def spawn(self, cmd: str): ...


_PRELUDE = r"""
local _pcall, _xpcall, _error, _pack, _unpack = pcall, xpcall, error, table.pack, table.unpack
local _fmt, _tostring, _load = string.format, tostring, load
local aborted, logfn = __aborted, __log
pcall = function(f, ...)
  local r = _pack(_pcall(f, ...))
  if aborted() then _error("script aborted", 0) end
  return _unpack(r, 1, r.n)
end
xpcall = function(f, h, ...)
  local r = _pack(_xpcall(f, h, ...))
  if aborted() then _error("script aborted", 0) end
  return _unpack(r, 1, r.n)
end
OutputLogMessage = function(fmt, ...)
  local ok, s = _pcall(_fmt, fmt, ...)
  logfn(ok and s or _tostring(fmt))
end
OutputDebugMessage = OutputLogMessage
load = function(s, name, mode, ...) return _load(s, name, "t", ...) end  -- text only; env only if given
local _os = os
os = { time = _os.time, date = _os.date, clock = _os.clock, difftime = _os.difftime }
io, package, require, dofile, loadfile, debug = nil, nil, nil, nil, nil, nil
__aborted, __log = nil, nil
"""


def _compile(lua, source):
    """-> (function, None) or (None, 'script:LINE: message'). With unpack_returned_tuples,
    load() yields a bare function on success and an (nil, msg) tuple on failure."""
    res = lua.eval("load")(source, "=script", "t")
    if isinstance(res, tuple):
        return None, str(res[1])
    return res, None


def check_syntax(source: str):
    """Return None if the source compiles, else 'script:LINE: message'."""
    from lupa.lua53 import LuaRuntime
    lua = LuaRuntime(unpack_returned_tuples=True, register_eval=False, register_builtins=False)
    fn, err = _compile(lua, source)
    return None if fn else err


class LuaScript:
    def __init__(self, source: str, host: ScriptHost, name: str = "script"):
        self.source = source
        self.host = host
        self.name = name
        self.abort = threading.Event()
        self._q = queue.Queue(maxsize=512)
        self._ready = threading.Event()
        self._load_error = None
        self._held_keys, self._held_btns = set(), set()
        self._inflight = 0
        self._inflight_lock = threading.Lock()
        self._t0 = time.monotonic()
        self.stopped = False
        self.thread = threading.Thread(target=self._worker, name=f"lua-{name}", daemon=True)
        self.thread.start()
        if not self._ready.wait(LOAD_TIMEOUT):
            self.abort.set()   # the instruction hook kills the runaway chunk
            self.stopped = True
            raise ScriptError(f"script did not finish loading within {LOAD_TIMEOUT:g} s (infinite loop at top level?)")
        if self._load_error:
            self.stop()
            raise ScriptError(self._load_error)

    # ---- public ------------------------------------------------------------------
    def fire(self, event: str, arg=0, family: str = "mouse"):
        if self.stopped:
            return
        with self._inflight_lock:
            try:
                self._q.put_nowait((event, arg, family))
                self._inflight += 1
            except queue.Full:
                self.host.log("script is too slow: event dropped")

    def pending(self) -> int:
        return self._q.qsize()

    def idle(self) -> bool:
        """True when every queued event has been handled."""
        with self._inflight_lock:
            return self._inflight == 0

    def stop(self, wait=2.0):
        if self.stopped:
            return
        self.stopped = True
        self.abort.set()
        self.host.abort_macros()
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        if threading.current_thread() is not self.thread:   # a script may call SetProfile() on itself
            self.thread.join(wait)
        sink = self.host.sink
        if sink:  # nothing the script pressed may stay down
            for c in sorted(self._held_btns):
                sink.button(c, False)
            for c in reversed(sorted(self._held_keys)):
                sink.key(c, False)
        self._held_btns.clear()
        self._held_keys.clear()

    # ---- worker --------------------------------------------------------------------
    def _worker(self):
        try:
            from lupa.lua53 import LuaRuntime, LuaError
            self._LuaError = LuaError
            self.lua = LuaRuntime(unpack_returned_tuples=True, register_eval=False, register_builtins=False,
                                  max_memory=MAX_MEMORY)
            self._install()
            fn, err = _compile(self.lua, self.source)
            if not fn:
                raise ScriptError(err)
            self._ready_after_chunk = fn
        except ScriptError as e:
            self._load_error = str(e)
            self._ready.set()
            return
        except Exception as e:  # noqa: BLE001
            self._load_error = f"cannot start Lua: {e}"
            self._ready.set()
            return
        try:
            self._ready_after_chunk()      # top-level chunk (defines OnEvent, may Sleep)
        except Exception as e:  # noqa: BLE001
            self._load_error = self._fmt_err(e)
            self._ready.set()
            return
        self._ready.set()
        while True:
            item = self._q.get()
            if item is None or self.abort.is_set():
                break
            try:
                self._dispatch(*item)
            finally:
                with self._inflight_lock:
                    self._inflight -= 1

    def _dispatch(self, event, arg, family):
        try:
            fn = self.lua.globals().OnEvent
            if fn is None:
                return
            fn(event, arg, family)
        except _Aborted:
            return
        except Exception as e:  # noqa: BLE001 - one bad event must not kill the script
            if not self.abort.is_set():
                self.host.log(f"error in OnEvent({event}, {arg}): {self._fmt_err(e)}")

    @staticmethod
    def _fmt_err(e):
        msg = str(e).splitlines()[0] if str(e) else type(e).__name__
        return msg

    # ---- sandbox + API ----------------------------------------------------------------
    def _install(self):
        lua, host = self.lua, self.host
        g = lua.globals()

        def hook():
            if self.abort.is_set():
                raise _Aborted("script aborted")

        g["__hook"] = hook
        lua.execute(f"local h = __hook; debug.sethook(function() h() end, '', {HOOK_EVERY}); __hook = nil")
        g["__aborted"] = self.abort.is_set
        g["__log"] = lambda s: host.log(str(s).rstrip("\n"))   # G HUB scripts end lines with \n; the log adds its own

        def sleep(ms):
            if self.abort.wait(max(0.0, float(ms)) / 1000.0):
                raise _Aborted("script aborted")

        def btn_code(n):
            return keys.BTN_CODE[keys.lgs_button(n)]

        def press_btn(n):
            c = btn_code(n)
            host.sink.button(c, True)
            self._held_btns.add(c)

        def release_btn(n):
            c = btn_code(n)
            host.sink.button(c, False)
            self._held_btns.discard(c)

        def tap_btn(n):
            press_btn(n)
            sleep(KEY_TAP_S * 1000)
            release_btn(n)

        def codes(names):
            if not names:
                raise ScriptError("at least one key name is required")
            return [keys.key_code(str(n)) for n in names]

        def press_key(*names):
            for c in codes(names):
                host.sink.key(c, True)
                self._held_keys.add(c)

        def release_key(*names):
            for c in reversed(codes(names)):
                host.sink.key(c, False)
                self._held_keys.discard(c)

        def tap_key(*names):
            press_key(*names)
            sleep(KEY_TAP_S * 1000)
            release_key(*names)

        def is_modifier(name):
            n = str(name).lower()
            if n in keys.MODIFIER_CODES:
                return any(host.key_pressed(c) for c in keys.MODIFIER_CODES[n])
            return host.key_pressed(keys.key_code(n))

        def mouse_pressed(n):
            return bool(host.mouse_pressed(keys.lgs_button(n)))

        def play_macro(name):
            host.play_macro(str(name), self.abort)

        api = {
            "Sleep": sleep,
            "GetRunningTime": lambda: int((time.monotonic() - self._t0) * 1000),
            "GetDate": lambda fmt=None, t=None: time.strftime(fmt or "%c", time.localtime(t)) if t is not None
                       else time.strftime(fmt or "%c"),
            "ClearLog": host.clear_log,
            "PressMouseButton": press_btn, "ReleaseMouseButton": release_btn,
            "PressAndReleaseMouseButton": tap_btn, "IsMouseButtonPressed": mouse_pressed,
            "PressKey": press_key, "ReleaseKey": release_key, "PressAndReleaseKey": tap_key,
            "IsModifierPressed": is_modifier, "IsKeyLockOn": lambda n: bool(host.lock_on(str(n).lower())),
            "MoveMouseWheel": lambda clicks: host.sink.wheel(int(clicks)),
            "MoveMouseRelative": lambda dx, dy: host.sink.rel(int(dx), int(dy)),
            "MoveMouseTo": lambda x, y: host.sink.abs_to(int(x), int(y)),
            "GetMousePosition": lambda: tuple(host.cursor_pos()),
            "EnablePrimaryMouseButtonEvents": lambda on=True: host.set_primary_events(bool(on)),
            "PlayMacro": play_macro, "AbortMacro": lambda: host.abort_macros(),
            "GetMKeyState": lambda family=None: 1, "SetMKeyState": lambda *a: None,
            # extensions
            "SetDPI": lambda n: host.dpi_op("set", int(n)), "NextDPI": lambda: host.dpi_op("next"),
            "PrevDPI": lambda: host.dpi_op("prev"), "GetDPI": lambda: int(host.get_dpi() or 0),
            "SetProfile": lambda pid: host.set_profile(str(pid)),
            "RunCommand": lambda cmd: host.spawn(str(cmd)),
        }
        for k, v in api.items():
            g[k] = v
        lua.execute(_PRELUDE)
