"""Macro runner.

Modes
  once    run the steps once
  count   run the steps `count` times
  hold    repeat for as long as the trigger button is held
  toggle  start on press, stop on the next press

Safety: a run tracks every key/button it pressed and releases them all when it ends or is
aborted, so aborting mid-macro can never leave a key stuck down.
"""
import threading
import time

from . import keys

MAX_STEPS = 5000
TAP_HOLD_S = 0.008   # gap between down and up of a tap, so apps register both edges
TEXT_GAP_S = 0.004


class Run:
    def __init__(self, macro, trigger):
        self.macro = macro
        self.trigger = trigger
        self.abort = threading.Event()
        self.thread = None
        self.done = threading.Event()

    def stop(self):
        self.abort.set()


class MacroRunner:
    def __init__(self, sink, lookup, on_log=None):
        """lookup(macro_id) -> macro dict or None."""
        self.sink = sink
        self.lookup = lookup
        self.on_log = on_log or (lambda msg: None)
        self._runs = []
        self._lock = threading.Lock()

    # ---- control ------------------------------------------------------------
    def press(self, macro_id, trigger=None):
        """Trigger pressed. Returns the Run (or None if unknown/ignored)."""
        macro = self.lookup(macro_id)
        if not macro:
            self.on_log(f"macro {macro_id!r} not found")
            return None
        mode = macro.get("mode", "once")
        with self._lock:
            if mode == "toggle":
                for r in self._runs:
                    if r.macro["id"] == macro["id"] and not r.done.is_set():
                        r.stop()
                        return r
            if mode in ("once", "count"):
                # a second press of a one-shot while it runs is ignored (no pile-up)
                for r in self._runs:
                    if r.macro["id"] == macro["id"] and r.trigger == trigger and not r.done.is_set():
                        return r
            run = Run(macro, trigger)
            self._runs.append(run)
        run.thread = threading.Thread(target=self._run, args=(run,), name=f"macro-{macro['id']}", daemon=True)
        run.thread.start()
        return run

    def release(self, trigger):
        """Trigger released: stops 'hold' macros started by it."""
        with self._lock:
            runs = [r for r in self._runs if r.trigger == trigger and r.macro.get("mode") == "hold"]
        for r in runs:
            r.stop()

    def abort(self, macro_id=None):
        with self._lock:
            runs = [r for r in self._runs if macro_id is None or r.macro["id"] == macro_id]
        for r in runs:
            r.stop()

    def stop_all(self, wait=1.0):
        self.abort()
        end = time.monotonic() + wait
        for r in list(self._runs):
            r.done.wait(max(0, end - time.monotonic()))

    def running(self):
        with self._lock:
            return [r.macro["id"] for r in self._runs if not r.done.is_set()]

    # ---- execution ----------------------------------------------------------
    def _run(self, run):
        macro = run.macro
        steps = macro.get("steps", [])[:MAX_STEPS]
        held_keys, held_btns = set(), set()
        mode = macro.get("mode", "once")
        loops = max(1, int(macro.get("count", 1))) if mode == "count" else 1
        forever = mode in ("hold", "toggle")
        try:
            i = 0
            while not run.abort.is_set():
                for st in steps:
                    if run.abort.is_set():
                        break
                    self._exec(st, run, held_keys, held_btns)
                else:
                    i += 1
                    if not forever and i >= loops:
                        break
                    if forever and run.abort.wait(0.001):  # never spin if a loop has no delays
                        break
                    continue
                break
        except Exception as ex:  # a bad step must not kill the daemon
            self.on_log(f"macro {macro['id']} error: {ex}")
        finally:
            for c in sorted(held_btns):
                self.sink.button(c, False)
            for c in reversed(sorted(held_keys)):
                self.sink.key(c, False)
            run.done.set()
            with self._lock:
                if run in self._runs:
                    self._runs.remove(run)

    def _exec(self, st, run, held_keys, held_btns):
        t = st["t"]
        if t == "delay":
            run.abort.wait(max(0, float(st["ms"])) / 1000.0)
        elif t == "key":
            codes = keys.parse_combo(st["key"])
            act = st.get("act", "tap")
            if act in ("tap", "down"):
                for c in codes:
                    self.sink.key(c, True)
                    held_keys.add(c)
            if act == "tap":
                run.abort.wait(TAP_HOLD_S)
            if act in ("tap", "up"):
                for c in reversed(codes):
                    self.sink.key(c, False)
                    held_keys.discard(c)
        elif t == "button":
            c = keys.BTN_CODE[st["btn"]]
            act = st.get("act", "tap")
            if act in ("tap", "down"):
                self.sink.button(c, True)
                held_btns.add(c)
            if act == "tap":
                run.abort.wait(TAP_HOLD_S)
            if act in ("tap", "up"):
                self.sink.button(c, False)
                held_btns.discard(c)
        elif t == "move":
            self.sink.rel(int(st["dx"]), int(st["dy"]))
        elif t == "wheel":
            self.sink.wheel(int(st["v"]))
        elif t == "text":
            for code, shift in keys.type_text(st["s"]):
                if run.abort.is_set():
                    break
                if shift:
                    self.sink.key(keys.key_code("shift"), True)
                self.sink.key(code, True)
                self.sink.key(code, False)
                if shift:
                    self.sink.key(keys.key_code("shift"), False)
                run.abort.wait(TEXT_GAP_S)
        elif t == "cmd":
            self.sink.spawn(st["s"])
