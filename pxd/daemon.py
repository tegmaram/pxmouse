"""pxmoused -- the always-on part. Run by the systemd user service (or by hand with -f).

  profiles.json --(mtime poll / SIGHUP / IPC reload)--> Engine --> uinput
  focus events (Hyprland / sway / i3 / niri / KDE / X11) -> Engine (per-app profiles)
  GUI <--(unix socket, JSON lines)--> Daemon
"""
import argparse
import os
import signal
import sys
import threading
import time

from evdev import UInputError

from . import ipc, luaenv, store, wm
from .engine import DEFAULT_IDS, Engine, UInputSink
from .hid import HidWorker

VERSION = "0.1.0"


def parse_ids(text):
    out = []
    for part in text.split(","):
        v, _, p = part.strip().partition(":")
        out.append((int(v, 16), int(p, 16)))
    return tuple(out)


class Daemon:
    def __init__(self, ids=DEFAULT_IDS, store_path=None):
        self.log = lambda m: print(m, flush=True)
        self.store = store.Store(store_path) if store_path else store.Store()
        self.sink = UInputSink()
        self.hid = HidWorker(lambda m: self.engine.log(m))
        self.engine = Engine(self.hid, self.sink, log=self.log, ids=ids)
        self.watcher = wm.create_watcher(self.engine.on_window, lambda m: self.engine.log(m))
        self.ipc = ipc.Server(self.handle, log=self.log)
        self._dirty = threading.Event()
        self._halt = threading.Event()
        self._reload_req = threading.Event()
        self._mtime = None
        self.engine.on_state_change = self._dirty.set
        self.engine.on_log_line = lambda line: self.ipc.push({"event": "log", "line": line})

    # ---- config ----------------------------------------------------------------------------
    def reload(self):
        data = self.store.load()
        if self.store.last_error:
            self.engine.log(f"config: {self.store.last_error}")
        self._mtime = self.store.mtime()
        self.engine.set_store(data)
        self.engine.log("config loaded")
        return data

    # ---- IPC -------------------------------------------------------------------------------
    def status(self):
        st = self.engine.status()
        st["store_error"] = self.store.last_error
        st["version"] = VERSION
        st["window_backend"] = self.watcher.name
        return st

    def handle(self, cmd, a):
        e = self.engine
        if cmd == "ping":
            return "pong"
        if cmd == "status":
            return self.status()
        if cmd == "reload":
            self.reload()
            return True
        if cmd == "activate":
            e.activate(a["id"], manual=True)
            return True
        if cmd == "profile_op":
            e.profile_op(a.get("op", "next"), a.get("id"))
            return True
        if cmd == "run_macro":
            return bool(e.macros.press(a["id"], trigger=("ipc", a["id"])))
        if cmd == "abort_macros":
            e.macros.abort()
            return True
        if cmd == "panic":
            e.panic()
            return True
        if cmd == "resume":
            e.grab_enabled = True
            e.log("resumed: software assignments re-enabled")
            return True
        if cmd == "record_start":
            e.record_start(bool(a.get("moves")))
            return True
        if cmd == "record_stop":
            return e.record_stop()
        if cmd == "check_script":
            return luaenv.check_syntax(a.get("source", ""))
        if cmd == "log":
            return e.log_tail(int(a.get("n", 200)))
        if cmd == "clear_log":
            e.clear_log()
            return True
        raise ValueError(f"unknown command {cmd!r}")

    # ---- main loop ----------------------------------------------------------------------------
    def run(self):
        self.ipc.bind()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: self._halt.set())
        signal.signal(signal.SIGHUP, lambda *_: self._reload_req.set())
        self.hid.start()
        self.engine.start()
        self.reload()
        self.watcher.start()
        self.ipc.start()
        self.engine.log(f"pxmoused {VERSION} ready")
        last_push = 0.0
        try:
            while not self._halt.wait(0.25):
                m = self.store.mtime()
                if self._reload_req.is_set() or (m and m != self._mtime):
                    self._reload_req.clear()
                    time.sleep(0.08)          # let a writer finish; the store writes atomically anyway
                    self.reload()
                if self._dirty.is_set() and time.monotonic() - last_push > 0.2:
                    self._dirty.clear()
                    last_push = time.monotonic()
                    self.ipc.push({"event": "state", "status": self.status()})
        finally:
            self.shutdown()

    def shutdown(self):
        self.engine.log("shutting down")
        self.watcher.stop()
        self.ipc.stop()
        self.engine.stop()          # stops script + macros, releases held keys, ungrabs
        self.hid.stop()
        self.sink.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pxmoused", description="PRO X engine (profiles, macros, Lua)")
    ap.add_argument("-f", "--foreground", action="store_true", help="(default; kept for clarity)")
    ap.add_argument("--ids", default=os.environ.get("PXD_IDS"),
                    help="vendor:product[,..] of the mouse to manage (default 046d:4093)")
    args = ap.parse_args(argv)
    ids = parse_ids(args.ids) if args.ids else DEFAULT_IDS
    try:
        d = Daemon(ids=ids)
    except (OSError, UInputError) as ex:      # python-evdev raises UInputError, which is not an OSError
        print(f"pxmoused: cannot open /dev/uinput ({ex}). Is the uinput module loaded and are you allowed to use it?",
              file=sys.stderr)
        return 2
    try:
        d.run()
    except RuntimeError as ex:
        print(f"pxmoused: {ex}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
