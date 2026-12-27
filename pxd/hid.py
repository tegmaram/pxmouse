"""HID++ worker used by the daemon: applies per-profile DPI / report rate and handles
DPI-step actions. It owns its own hidraw handle (the GUI has another; HID++ requests are
idempotent so the two don't conflict) and reconnects whenever the mouse wakes up.
"""
import queue
import threading
import time

from hidpp import Device, HidppError

FALLBACK_STAGES = [400, 800, 1600, 3200]


class HidWorker(threading.Thread):
    def __init__(self, log=lambda m: None):
        super().__init__(name="hid", daemon=True)
        self.log = log
        self.q = queue.Queue()
        self.state = {"connected": False, "dpi": None, "rate_hz": None, "stages": list(FALLBACK_STAGES),
                      "range": (100, 25600), "battery": None}
        self._lock = threading.Lock()
        self._halt = threading.Event()
        self._pending_apply = {}     # applied again after a reconnect so profiles survive sleep
        self._battery_at = 0.0       # battery is polled at most every 15 s

    # ---- API (any thread) -------------------------------------------------------------
    def snapshot(self):
        with self._lock:
            return dict(self.state)

    def get_dpi(self):
        return self.snapshot()["dpi"]

    def apply(self, dpi=None, rate=None):
        """Make the mouse use these values now (and again after any reconnect)."""
        if dpi:
            self._pending_apply["dpi"] = int(dpi)
        if rate:
            self._pending_apply["rate"] = int(rate)
        self.q.put(("apply", dpi, rate))

    def dpi_op(self, op, value=None):
        self.q.put(("dpi_op", op, value))

    def stop(self):
        self._halt.set()
        self.q.put(None)

    # ---- worker ---------------------------------------------------------------------
    def _set(self, **kw):
        with self._lock:
            self.state.update(kw)

    def run(self):
        d = None
        while not self._halt.is_set():
            if d is None:
                d = self._connect()
                if d is None:
                    self._halt.wait(2.0)
                    continue
            try:
                try:
                    cmd = self.q.get(timeout=2.0)
                except queue.Empty:
                    cmd = ("poll",)
                if cmd is None:
                    break
                self._handle(d, cmd)
            except (HidppError, OSError) as ex:
                self.log(f"hid: {ex}")
                self._set(connected=False)
                try:
                    d.close()
                except OSError:
                    pass
                d = None
                self._halt.wait(1.0)
        if d:
            d.close()

    def _connect(self):
        d = None
        try:
            d = Device(index=1)
            d.protocol()
        except (HidppError, OSError):
            self._set(connected=False)
            if d:
                try:
                    d.close()
                except OSError:
                    pass
            return None
        try:
            lst = d.dpi_list()
            stages = FALLBACK_STAGES
            try:
                stages = d.onboard_profile()["stages"] or FALLBACK_STAGES
            except HidppError:
                pass
            self._set(connected=True, stages=stages, range=(lst[0], lst[-1]))
            if self._pending_apply:      # mouse (re)appeared: put the profile's settings back
                self._do_apply(d, self._pending_apply.get("dpi"), self._pending_apply.get("rate"))
            self._poll(d)
        except HidppError as ex:
            self.log(f"hid: setup failed: {ex}")
            d.close()
            return None
        return d

    def _poll(self, d):
        cur, _ = d.dpi_get()
        self._set(dpi=cur, rate_hz=1000 // d.rate_get())
        now = time.monotonic()
        if self.state.get("battery") is None or now - self._battery_at > 15.0:
            self._battery_at = now
            try:
                self._set(battery=d.battery())
            except HidppError:
                self._set(battery=None)

    def _do_apply(self, d, dpi, rate):
        if dpi:
            lo, hi = self.snapshot()["range"]
            d.dpi_set(max(lo, min(hi, int(dpi))))
        if rate and int(rate) in [1000 // m for m in d.rate_list()]:
            d.rate_set(1000 // int(rate))
        self._poll(d)

    def _handle(self, d, cmd):
        kind = cmd[0]
        if kind == "poll":
            self._poll(d)
        elif kind == "apply":
            self._do_apply(d, cmd[1], cmd[2])
        elif kind == "dpi_op":
            op, value = cmd[1], cmd[2]
            self._poll(d)
            cur, st = self.state["dpi"], sorted(self.state["stages"])
            if op == "set":
                target = int(value)
            elif op == "next":
                target = next((s for s in st if s > cur), st[0])
            elif op == "prev":
                target = next((s for s in reversed(st) if s < cur), st[-1])
            else:
                return
            self._do_apply(d, target, None)
