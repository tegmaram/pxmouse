"""Output abstraction: everything the engine can *do* to the machine goes through a Sink.

The production sink writes to a uinput device (engine.UInputSink). Tests use RecordingSink.
"""
import threading
import time


class Sink:
    def key(self, code: int, down: bool): raise NotImplementedError
    def button(self, code: int, down: bool): raise NotImplementedError
    def rel(self, dx: int, dy: int): raise NotImplementedError
    def wheel(self, clicks: int): raise NotImplementedError
    def abs_to(self, x: int, y: int): raise NotImplementedError  # 0..65535 across the whole layout
    def spawn(self, cmd: str): raise NotImplementedError


class RecordingSink(Sink):
    """Thread-safe recorder with timestamps (seconds since creation)."""

    def __init__(self):
        self.t0 = time.monotonic()
        self.log = []
        self._lock = threading.Lock()

    def _add(self, *rec):
        with self._lock:
            self.log.append((round(time.monotonic() - self.t0, 4),) + rec)

    def key(self, code, down): self._add("key", code, down)
    def button(self, code, down): self._add("btn", code, down)
    def rel(self, dx, dy): self._add("rel", dx, dy)
    def wheel(self, clicks): self._add("wheel", clicks)
    def abs_to(self, x, y): self._add("abs", x, y)
    def spawn(self, cmd): self._add("spawn", cmd)

    def ops(self):
        with self._lock:
            return [r[1:] for r in self.log]

    def down_set(self):
        """Keys/buttons currently held according to the log (for stuck-key assertions)."""
        held = set()
        for r in self.ops():
            if r[0] in ("key", "btn"):
                (held.add if r[2] else held.discard)((r[0], r[1]))
        return held


class TrackedSink(Sink):
    """Wraps a sink and remembers what is currently held (reference-counted, since a macro
    and a button remap may both hold the same key). release_all() is the panic button."""

    def __init__(self, inner: Sink):
        self.inner = inner
        self._held = {}          # ("key"|"btn", code) -> count
        self._lock = threading.Lock()

    def _track(self, kind, code, down):
        k = (kind, code)
        with self._lock:
            n = self._held.get(k, 0)
            if down:
                self._held[k] = n + 1
                return n == 0        # only the first holder actually presses
            if n <= 1:
                self._held.pop(k, None)
                return True          # last holder releases
            self._held[k] = n - 1
            return False

    def key(self, code, down):
        if self._track("key", code, down):
            self.inner.key(code, down)

    def button(self, code, down):
        if self._track("btn", code, down):
            self.inner.button(code, down)

    def rel(self, dx, dy): self.inner.rel(dx, dy)
    def wheel(self, clicks): self.inner.wheel(clicks)
    def abs_to(self, x, y): self.inner.abs_to(x, y)
    def spawn(self, cmd): self.inner.spawn(cmd)

    def held(self):
        with self._lock:
            return sorted(self._held)

    def release_all(self):
        with self._lock:
            held, self._held = sorted(self._held), {}
        for kind, code in reversed(held):
            (self.inner.key if kind == "key" else self.inner.button)(code, False)
