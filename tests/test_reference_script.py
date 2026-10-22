"""The shipped examples/reference.lua must do exactly what its comments promise."""
import time
import unittest
from pathlib import Path

from pxd import keys
from pxd.luaenv import LuaScript, check_syntax
from tests.test_lua import Host, wait_for

SRC = (Path(__file__).resolve().parent.parent / "examples" / "reference.lua").read_text()


class ReferenceScript(unittest.TestCase):
    def setUp(self):
        self.h = Host()
        self.scripts = []

    def tearDown(self):
        for s in self.scripts:
            s.stop()

    def load(self, src=SRC):
        s = LuaScript(src, self.h, name="reference")
        self.scripts.append(s)
        return s

    def logs(self):
        return [l.rstrip("\n") for l in self.h.logs]

    def test_compiles(self):
        self.assertIsNone(check_syntax(SRC))

    def test_requests_primary_button_events(self):
        self.load()
        self.assertTrue(self.h.primary)

    def test_default_is_observe_only(self):
        s = self.load()
        for ev, a in [("PROFILE_ACTIVATED", 0), ("MOUSE_BUTTON_PRESSED", 5), ("MOUSE_BUTTON_RELEASED", 5),
                      ("MOUSE_BUTTON_PRESSED", 4), ("MOUSE_BUTTON_RELEASED", 4), ("MOUSE_BUTTON_PRESSED", 2)]:
            s.fire(ev, a)
        self.assertTrue(wait_for(lambda: len(self.h.logs) >= 6))
        self.assertEqual(self.h.sink.ops(), [], "DEMO is off: the script must not press anything")
        self.assertEqual(self.h.dpi, [], "DEMO is off: the script must not change DPI")

    def test_logs_activation_banner_and_press_details(self):
        self.h.key_state.add(keys.key_code("lshift"))
        s = self.load()
        s.fire("PROFILE_ACTIVATED", 0)
        s.fire("MOUSE_BUTTON_PRESSED", 4)
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 2))
        banner, down = self.logs()
        self.assertTrue(banner.startswith("[ref] activated at "))
        self.assertIn("dpi=800", banner)
        self.assertIn("capslock=true", banner)           # the fake host reports capslock on
        self.assertIn("back", down)
        self.assertIn("mods=shift", down)
        self.assertIn("pointer=1.5%,3.1%", down)          # fake cursor (1000, 2000) of 65535
        self.assertIn("dpi=800", down)

    def test_held_time_and_long_press(self):
        s = self.load()
        s.fire("MOUSE_BUTTON_PRESSED", 2)
        time.sleep(0.7)
        s.fire("MOUSE_BUTTON_RELEASED", 2)
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 2))
        up = self.logs()[1]
        self.assertIn("up", up)
        self.assertIn("(long press)", up)
        held = int(up.split("held=")[1].split("ms")[0])
        self.assertTrue(650 <= held <= 1000, held)

    def test_short_press_is_not_long(self):
        s = self.load()
        s.fire("MOUSE_BUTTON_PRESSED", 2)
        s.fire("MOUSE_BUTTON_RELEASED", 2)
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 2))
        self.assertNotIn("long press", self.logs()[1])

    def test_double_click_detection(self):
        s = self.load()
        s.fire("MOUSE_BUTTON_PRESSED", 4)
        s.fire("MOUSE_BUTTON_RELEASED", 4)
        s.fire("MOUSE_BUTTON_PRESSED", 4)                # immediately again: a double
        time.sleep(0.45)
        s.fire("MOUSE_BUTTON_PRESSED", 4)                # >300 ms after the previous: not a double
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 4))
        downs = [l for l in self.logs() if " down " in l]
        self.assertEqual(["(double)" in l for l in downs], [False, True, False])

    def test_summary_on_deactivate_and_reset_on_activate(self):
        s = self.load()
        for _ in range(3):
            s.fire("MOUSE_BUTTON_PRESSED", 5)
        s.fire("MOUSE_BUTTON_PRESSED", 1)
        s.fire("PROFILE_DEACTIVATED", 0)
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 5))
        last = self.logs()[-1]
        self.assertIn("left=1", last)
        self.assertIn("forward=3", last)
        s.fire("PROFILE_ACTIVATED", 0)
        s.fire("PROFILE_DEACTIVATED", 0)
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 7))
        self.assertIn("no presses", self.logs()[-1])

    def test_unknown_button_number_does_not_crash(self):
        s = self.load()
        s.fire("MOUSE_BUTTON_PRESSED", 9)
        s.fire("MOUSE_BUTTON_PRESSED", 4)
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 2))
        self.assertIn("button 9", self.logs()[0])

    # ---- DEMO = true ---------------------------------------------------------------------------
    def demo(self):
        self.assertIn("local DEMO = false", SRC)
        return self.load(SRC.replace("local DEMO = false", "local DEMO = true"))

    def test_demo_forward_cycles_dpi(self):
        s = self.demo()
        s.fire("MOUSE_BUTTON_PRESSED", 5)
        self.assertTrue(wait_for(lambda: ("next", None) in self.h.dpi))

    def test_demo_shift_back_sets_800_only_with_shift(self):
        s = self.demo()
        s.fire("MOUSE_BUTTON_PRESSED", 4)
        time.sleep(0.15)
        self.assertEqual(self.h.dpi, [])
        self.h.key_state.add(keys.key_code("lshift"))
        s.fire("MOUSE_BUTTON_PRESSED", 4)
        self.assertTrue(wait_for(lambda: ("set", 800) in self.h.dpi))

    def test_demo_ctrl_middle_types_hi_and_releases_everything(self):
        s = self.demo()
        self.h.key_state.add(keys.key_code("lctrl"))
        s.fire("MOUSE_BUTTON_PRESSED", 2)
        h, i = keys.key_code("h"), keys.key_code("i")
        self.assertTrue(wait_for(lambda: ("key", i, False) in self.h.sink.ops()))
        downs = [o[1] for o in self.h.sink.ops() if o[0] == "key" and o[2]]
        self.assertEqual(downs, [h, i])
        self.assertEqual(self.h.sink.down_set(), set())


if __name__ == "__main__":
    unittest.main()
