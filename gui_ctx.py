"""Shared GUI state: the profiles store, the daemon connection, status + log streaming.

The GUI edits profiles.json (atomically, validated) and the daemon hot-reloads it; live
state (active profile, grab, logs) comes from the daemon over its socket.
"""
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib  # noqa: E402

import pxd  # noqa: F401,E402  (adds vendor/)
from pxd import ipc, store  # noqa: E402


class AppCtx:
    def __init__(self):
        self.store = store.Store()
        self.data = self.store.load()
        self.load_error = self.store.last_error
        self.client = ipc.Client(timeout=1.0)
        self.status = {}
        self.engine_up = False
        self.logs = []
        self.on_status = []       # callbacks(status)           (run on the GTK thread)
        self.on_log = []          # callbacks(line)
        self.on_data = []         # callbacks()                 (store reloaded from disk)
        self.on_toast = []        # callbacks(text, is_error)
        self._save_timer = 0
        self._mtime = self.store.mtime()
        self._halt = threading.Event()
        threading.Thread(target=self._stream_loop, name="ctx-stream", daemon=True).start()
        GLib.timeout_add(1000, self._watch_disk)

    # ---- persistence -------------------------------------------------------------------------
    def save(self, delay_ms=0):
        """Write the store. With delay_ms, coalesce rapid edits (typing) into one write."""
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = 0
        if delay_ms:
            self._save_timer = GLib.timeout_add(delay_ms, self._save_now)
            return True
        return self._save_now()

    def _save_now(self):
        self._save_timer = 0
        try:
            # Write, but keep the SAME object in self.data: editors hold references to its profile/macro
            # dicts, and swapping in a copy would turn their later edits into silent no-ops.
            self.store.save(self.data)
            self._mtime = self.store.mtime()
            return False
        except ValueError as ex:
            self.toast(f"Not saved: {ex}", True)
            return False

    def _watch_disk(self):
        m = self.store.mtime()
        if m and m != self._mtime and not self._save_timer:
            self._mtime = m
            self.data = self.store.load()
            for cb in list(self.on_data):
                cb()
        return True

    def toast(self, text, error=False):
        for cb in list(self.on_toast):
            cb(text, error)

    # ---- helpers on the data ------------------------------------------------------------------
    def profile(self, pid):
        return next((p for p in self.data["profiles"] if p["id"] == pid), None)

    def macro(self, mid):
        return next((m for m in self.data["macros"] if m["id"] == mid), None)

    # ---- daemon -------------------------------------------------------------------------------
    def call(self, cmd, **args):
        """Daemon call that never raises into the UI; returns (ok, result_or_error)."""
        try:
            return True, self.client.call(cmd, **args)
        except ConnectionError as ex:
            self._set_up(False)
            return False, str(ex)
        except RuntimeError as ex:
            return False, str(ex)

    def _set_up(self, up, status=None):
        def apply():
            changed = up != self.engine_up
            self.engine_up = up
            if status is not None:
                self.status = status
            if not up:
                self.status = {}
            if changed or status is not None:
                for cb in list(self.on_status):
                    cb(self.status)
            return False
        GLib.idle_add(apply)

    def _stream_loop(self):
        while not self._halt.is_set():
            try:
                st = self.client.call("status")
                self._set_up(True, st)
                for line in self.client.call("log", n=300):
                    self.logs.append(line)
                del self.logs[:-500]

                def on_event(msg):
                    if msg["event"] == "state":
                        self._set_up(True, msg["status"])
                    elif msg["event"] == "log":
                        def add():
                            self.logs.append(msg["line"])
                            del self.logs[:-500]
                            for cb in list(self.on_log):
                                cb(msg["line"])
                            return False
                        GLib.idle_add(add)
                ipc.subscribe(on_event, stop=self._halt)
            except (ConnectionError, OSError, RuntimeError):
                pass
            self._set_up(False)
            self._halt.wait(1.5)
