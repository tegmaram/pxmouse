"""Starts the real pxmoused as a subprocess with an isolated config/runtime dir and a made-up
device id (so it never touches the real mouse), then drives it over the real socket."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from pxd import ipc, store

ROOT = Path(__file__).resolve().parent.parent


def wait_for(cond, t=8.0):
    end = time.time() + t
    while time.time() < end:
        try:
            if cond():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.05)
    return False


@unittest.skipUnless(os.access("/dev/uinput", os.W_OK), "needs a writable /dev/uinput")
class DaemonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="pxdaemon-"))
        (cls.tmp / "run").mkdir(mode=0o700)
        cls.cfg = cls.tmp / "cfg"
        cls.env = dict(os.environ, XDG_CONFIG_HOME=str(cls.cfg), XDG_RUNTIME_DIR=str(cls.tmp / "run"),
                       PXD_IDS="1d6b:7e57")
        cls.env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        cls.store = store.Store(cls.cfg / "pxmouse" / "profiles.json", cls.cfg / "pxmouse" / "backups")
        cls.marker = cls.tmp / "macro-ran"
        d = store.default_store()
        d["macros"] = [{"id": "touch", "name": "touch", "mode": "once", "count": 1,
                        "steps": [{"t": "cmd", "s": f"touch {cls.marker}"}]}]
        cls.store.save(d)
        cls.proc = subprocess.Popen([sys.executable, str(ROOT / "pxmoused")], env=cls.env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True)
        cls.client = ipc.Client(cls.tmp / "run" / "pxmouse.sock")
        ok = wait_for(lambda: cls.client.call("ping") == "pong", 15)
        if not ok:
            cls.proc.terminate()
            raise AssertionError("daemon did not come up:\n" + (cls.proc.stdout.read() if cls.proc.stdout else ""))

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        if cls.proc.stdout:
            cls.proc.stdout.close()
        if cls.proc.poll() is None:
            cls.proc.send_signal(signal.SIGTERM)
            try:
                cls.proc.wait(8)
            except subprocess.TimeoutExpired:
                cls.proc.kill()

    def test_01_status_shape(self):
        st = self.client.call("status")
        self.assertEqual(st["profile"], "default")
        self.assertIsNone(st["device"])          # the synthetic id matches no hardware
        self.assertFalse(st["grabbed"])
        self.assertIsNone(st["store_error"])

    def test_02_run_macro_over_ipc(self):
        self.marker.unlink(missing_ok=True)
        self.assertTrue(self.client.call("run_macro", id="touch"))
        self.assertTrue(wait_for(self.marker.exists), "macro cmd step did not run")

    def test_03_check_script(self):
        self.assertIsNone(self.client.call("check_script", source="function OnEvent() end"))
        self.assertIn("script:", self.client.call("check_script", source="function ("))

    def test_04_hot_reload_and_activate(self):
        d = self.store.load()
        d["auto_switch"] = False
        d["profiles"].append(store.new_profile("p2", "Second"))
        self.store.save(d)                        # the daemon notices by mtime
        self.assertTrue(wait_for(lambda: self.client.call("activate", id="p2") and
                                 self.client.call("status")["profile"] == "p2"))
        self.assertEqual(self.client.call("status")["profile_name"], "Second")

    def test_05_unknown_command_and_error_reporting(self):
        with self.assertRaises(RuntimeError) as cm:
            self.client.call("definitely_not_a_command")
        self.assertIn("unknown command", str(cm.exception))
        with self.assertRaises(RuntimeError):
            self.client.call("run_macro")        # missing argument

    def test_06_subscription_streams_logs_and_state(self):
        got = []
        stop = threading.Event()
        t = threading.Thread(target=lambda: ipc.subscribe(got.append, self.tmp / "run" / "pxmouse.sock", stop), daemon=True)
        t.start()
        time.sleep(0.4)
        self.client.call("activate", id="default")
        self.assertTrue(wait_for(lambda: any(m["event"] == "log" and "profile:" in m["line"] for m in got)))
        self.assertTrue(wait_for(lambda: any(m["event"] == "state" for m in got)))
        stop.set()

    def test_07_corrupt_config_does_not_kill_the_daemon(self):
        (self.cfg / "pxmouse" / "profiles.json").write_text("{ this is not json")
        self.assertTrue(wait_for(lambda: self.client.call("status")["store_error"]))
        self.assertIn("invalid", self.client.call("status")["store_error"])
        self.assertEqual(self.client.call("ping"), "pong")
        self.assertTrue(list((self.cfg / "pxmouse").glob("profiles.json.corrupt-*")))

    def test_08_log_tail_and_clear(self):
        self.assertTrue(any("pxmoused" in l or "config" in l for l in self.client.call("log", n=50)))
        self.client.call("clear_log")
        self.assertEqual(self.client.call("log", n=50), [])

    def test_09_second_instance_refuses(self):
        p = subprocess.run([sys.executable, str(ROOT / "pxmoused")], env=self.env, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("already running", p.stderr)

    def test_99_sigterm_exits_cleanly_and_removes_socket(self):
        self.proc.send_signal(signal.SIGTERM)
        self.assertEqual(self.proc.wait(10), 0)
        self.assertFalse((self.tmp / "run" / "pxmouse.sock").exists())


if __name__ == "__main__":
    unittest.main()
