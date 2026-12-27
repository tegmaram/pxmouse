"""The `pxmouse` command line: pure formatting helpers plus a real daemon driven over its
socket in an isolated config/runtime dir with a made-up USB id."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import pxmouse
from pxd import store

ROOT = Path(__file__).resolve().parent.parent

STATUS = {
    "device": "Fake PRO X", "grabbed": True, "profile": "browser", "profile_name": "Browser",
    "script_running": False, "script_error": None, "macros_running": [], "auto_switch": True,
    "software_enabled": True, "window": ["firefox", "GitHub"], "recent": ["firefox"],
    "window_backend": "hypr", "recording": False, "version": "0.1.0", "store_error": None,
    "hid": {"connected": True, "dpi": 1600, "rate_hz": 1000, "stages": [400, 800, 1600],
            "battery": {"percent": 85, "status": "discharging"}},
}


class FormattingTests(unittest.TestCase):
    def test_waybar_payload_connected(self):
        out = pxmouse.waybar_payload(STATUS)
        self.assertEqual(out["text"], "85% · Browser")
        self.assertEqual(out["percentage"], 85)
        for cls in ("pxmouse", "connected", "grabbed", "auto"):
            self.assertIn(cls, out["class"])
        self.assertNotIn("offline", out["class"])
        self.assertIn("Profile: Browser (browser)", out["tooltip"])
        self.assertIn("Window: firefox — GitHub", out["tooltip"])
        self.assertIn("1600 DPI · 1000 Hz · battery 85% (discharging)", out["tooltip"])
        self.assertIn("app tracking: hypr", out["tooltip"])

    def test_waybar_payload_offline(self):
        st = dict(STATUS, device=None, grabbed=False, auto_switch=False, window=["", ""],
                  hid={"connected": False, "dpi": None, "rate_hz": None, "battery": None})
        out = pxmouse.waybar_payload(st)
        self.assertEqual(out["text"], "mouse offline")
        self.assertNotIn("percentage", out)
        self.assertIn("offline", out["class"])
        self.assertIn("idle", out["class"])
        self.assertIn("manual", out["class"])
        self.assertIn("Mouse: not connected", out["tooltip"])

    def test_waybar_payload_extra_states(self):
        st = dict(STATUS, recording=True, script_error="boom", macros_running=["spam"],
                  hid=dict(STATUS["hid"], battery={"millivolts": 3950}))
        out = pxmouse.waybar_payload(st)
        self.assertEqual(out["text"], "Browser")            # no percent -> just the profile
        self.assertIn("recording", out["class"])
        self.assertIn("error", out["class"])
        self.assertIn("Script: error: boom", out["tooltip"])
        self.assertIn("Macros running: spam", out["tooltip"])
        self.assertIn("battery 3.95 V", out["tooltip"])

    def test_battery_text(self):
        self.assertEqual(pxmouse._battery_text({"percent": 61, "status": "recharging"}), "61% (recharging)")
        self.assertEqual(pxmouse._battery_text({"percent": 9}), "9%")
        self.assertEqual(pxmouse._battery_text({"millivolts": 4000}), "4.00 V")
        self.assertEqual(pxmouse._battery_text(None), "n/a")
        self.assertIsNone(pxmouse._battery_percent({"millivolts": 4000}))

    def test_status_lines(self):
        text = "\n".join(pxmouse._status_lines(STATUS))
        self.assertIn("device     Fake PRO X", text)
        self.assertIn("profile    Browser (browser)", text)
        self.assertIn("firefox — GitHub", text)
        self.assertIn("[hypr]", text)
        self.assertIn("grab on", text)
        self.assertIn("1600 DPI · 1000 Hz · battery 85% (discharging)", text)

    def test_status_brief(self):
        self.assertEqual(pxmouse._status_brief(STATUS), "Browser | firefox | 1600 DPI | 85% | grabbed")

    def test_resolve_by_id_and_name(self):
        items = [{"id": "default", "name": "Default"}, {"id": "work", "name": "Work Stuff"}]
        self.assertEqual(pxmouse._resolve(items, "work", "profile")["id"], "work")
        self.assertEqual(pxmouse._resolve(items, "work stuff", "profile")["id"], "work")
        with self.assertRaises(SystemExit) as cm:
            pxmouse._resolve(items, "nope", "profile")
        self.assertIn("default (Default)", str(cm.exception))

    def test_help_lists_daemon_commands(self):
        r = subprocess.run([sys.executable, str(ROOT / "pxmouse.py"), "--help"], capture_output=True, text=True,
                           timeout=20)
        self.assertEqual(r.returncode, 0)
        for cmd in ("status", "profile", "macro", "waybar", "doctor", "dpi", "info"):
            self.assertIn(cmd, r.stdout)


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
class CliDaemonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="pxcli-"))
        (cls.tmp / "run").mkdir(mode=0o700)
        cls.cfg = cls.tmp / "cfg"
        cls.env = dict(os.environ, XDG_CONFIG_HOME=str(cls.cfg), XDG_RUNTIME_DIR=str(cls.tmp / "run"),
                       PXD_IDS="1d6b:7e57", PXMOUSE_WM="none")
        cls.env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        cls.env.pop("PXMOUSE_SOCK", None)
        st = store.Store(cls.cfg / "pxmouse" / "profiles.json", cls.cfg / "pxmouse" / "backups")
        d = store.default_store()
        for pid, name in (("work", "Work Stuff"), ("game", "Game")):
            p = store.new_profile(pid, name)
            d["profiles"].append(p)
        cls.marker = cls.tmp / "macro-ran"
        d["macros"] = [{"id": "touch", "name": "Touch", "mode": "once", "count": 1,
                        "steps": [{"t": "cmd", "s": f"touch {cls.marker}"}]}]
        st.save(d)
        cls.proc = subprocess.Popen([sys.executable, str(ROOT / "pxmoused")], env=cls.env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True)
        from pxd import ipc
        cls.client = ipc.Client(cls.tmp / "run" / "pxmouse.sock")
        if not wait_for(lambda: cls.client.call("ping") == "pong", 15):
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

    def cli(self, *args, timeout=15, check=True):
        r = subprocess.run([sys.executable, str(ROOT / "pxmouse.py"), *args], env=self.env,
                           capture_output=True, text=True, timeout=timeout)
        if check and r.returncode != 0:
            self.fail(f"pxmouse {' '.join(args)} exited {r.returncode}\nstdout: {r.stdout}\nstderr: {r.stderr}")
        return r

    def status(self):
        return json.loads(self.cli("status", "--json").stdout)

    def test_01_status_and_json(self):
        st = self.status()
        self.assertEqual(st["profile"], "default")
        self.assertEqual(st["window_backend"], "none")
        self.assertTrue(st["software_enabled"])
        out = self.cli("status").stdout
        self.assertIn("profile    Default (default)", out)
        self.assertIn("grab off", out)

    def test_02_profile_list_use_next_prev(self):
        listing = self.cli("profile", "list").stdout
        self.assertIn("* default", listing)
        self.assertIn("Work Stuff", listing)
        self.cli("profile", "use", "work stuff")
        self.assertTrue(wait_for(lambda: self.status()["profile"] == "work"))
        self.assertIn("profile: Work Stuff (work)", self.cli("profile", "use", "work").stdout)
        self.cli("profile", "next")
        self.assertTrue(wait_for(lambda: self.status()["profile"] == "game"))
        self.cli("profile", "prev")
        self.assertTrue(wait_for(lambda: self.status()["profile"] == "work"))
        bad = self.cli("profile", "use", "nope", check=False)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("available:", bad.stderr)
        # listing works without the daemon too
        offline = self.cli("profile", "list", "--offline").stdout
        self.assertIn("game", offline)
        self.assertNotIn("*", offline)

    def test_03_auto_and_software_toggles(self):
        self.assertEqual(self.cli("auto").stdout.strip(), "auto-switch: on")
        self.assertEqual(self.cli("auto", "off").stdout.strip(), "auto-switch: off")
        self.assertTrue(wait_for(lambda: self.status()["auto_switch"] is False))
        self.assertEqual(self.cli("auto", "toggle").stdout.strip(), "auto-switch: on")
        self.assertTrue(wait_for(lambda: self.status()["auto_switch"] is True))
        self.assertEqual(self.cli("software", "off").stdout.strip(), "software assignments: off")
        self.assertTrue(wait_for(lambda: self.status()["software_enabled"] is False))
        self.cli("software", "on")
        self.assertTrue(wait_for(lambda: self.status()["software_enabled"] is True))

    def test_04_macro_list_run_abort(self):
        listing = self.cli("macro", "list").stdout
        self.assertIn("touch", listing)
        self.assertIn("Touch", listing)
        self.marker.unlink(missing_ok=True)
        out = self.cli("macro", "run", "Touch").stdout
        self.assertIn("started: Touch", out)
        self.assertTrue(wait_for(lambda: self.marker.exists(), 5))
        self.assertIn("macros aborted", self.cli("macro", "abort").stdout)

    def test_05_panic_resume_reload(self):
        self.assertIn("released", self.cli("panic").stdout)
        self.assertIn("resumed", self.cli("resume").stdout)
        self.assertIn("reloaded", self.cli("reload").stdout)

    def test_06_waybar_json(self):
        out = json.loads(self.cli("waybar").stdout)
        self.assertEqual(out["text"], "mouse offline")
        self.assertIn("offline", out["class"])
        self.assertIn("Profile:", out["tooltip"])
        self.assertIn("app tracking: none", out["tooltip"])

    def test_07_log_and_doctor(self):
        out = self.cli("log", "-n", "10").stdout
        self.assertTrue(out.strip())
        r = self.cli("doctor", check=False)
        self.assertIn("daemon     running", r.stdout)
        self.assertIn("tracking   none", r.stdout)
        self.assertIn("config", r.stdout)

    def test_08_watch_prints_initial_line(self):
        try:
            r = subprocess.run([sys.executable, str(ROOT / "pxmouse.py"), "watch"], env=self.env,
                               capture_output=True, text=True, timeout=1.5)
            out = r.stdout
        except subprocess.TimeoutExpired as ex:
            out = (ex.stdout or b"").decode() if isinstance(ex.stdout, bytes) else (ex.stdout or "")
        self.assertIn("|", out)
        self.assertIn("native", out)

    def test_09_cli_without_daemon_fails_helpfully(self):
        env = dict(self.env, XDG_RUNTIME_DIR=str(self.tmp / "empty-run"))
        (self.tmp / "empty-run").mkdir(mode=0o700, exist_ok=True)
        r = subprocess.run([sys.executable, str(ROOT / "pxmouse.py"), "status"], env=env,
                           capture_output=True, text=True, timeout=15)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pxmoused is not running", r.stderr)


if __name__ == "__main__":
    unittest.main()
