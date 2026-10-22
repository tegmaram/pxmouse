import time
import unittest

from pxd import keys
from pxd.macro import MacroRunner
from pxd.sink import RecordingSink

A, CTRL, C = keys.key_code("a"), keys.key_code("ctrl"), keys.key_code("c")
LEFT = keys.BTN_CODE["BTN_LEFT"]


def mk(mid, mode, steps, count=1):
    return {"id": mid, "name": mid, "mode": mode, "count": count, "steps": steps}


class MacroTests(unittest.TestCase):
    def setUp(self):
        self.sink = RecordingSink()
        self.macros = {}
        self.logs = []
        self.r = MacroRunner(self.sink, self.macros.get, self.logs.append)

    def add(self, m):
        self.macros[m["id"]] = m
        return m["id"]

    def wait(self, run, t=2.0):
        self.assertTrue(run.done.wait(t), "macro did not finish")

    def test_once_key_tap_and_combo_order(self):
        run = self.r.press(self.add(mk("m", "once", [{"t": "key", "key": "ctrl+c", "act": "tap"}])))
        self.wait(run)
        self.assertEqual(self.sink.ops(), [("key", CTRL, True), ("key", C, True), ("key", C, False), ("key", CTRL, False)])

    def test_count_repeats(self):
        run = self.r.press(self.add(mk("m", "count", [{"t": "button", "btn": "BTN_LEFT", "act": "tap"}], count=4)))
        self.wait(run)
        self.assertEqual(sum(1 for o in self.sink.ops() if o[0] == "btn" and o[2]), 4)

    def test_delay_timing(self):
        run = self.r.press(self.add(mk("m", "once", [{"t": "key", "key": "a", "act": "down"}, {"t": "delay", "ms": 120},
                                                     {"t": "key", "key": "a", "act": "up"}])))
        self.wait(run)
        down, up = self.sink.log[0][0], self.sink.log[1][0]
        self.assertGreaterEqual(up - down, 0.11)
        self.assertLess(up - down, 0.25)

    def test_hold_repeats_until_release_and_nothing_stuck(self):
        mid = self.add(mk("m", "hold", [{"t": "button", "btn": "BTN_LEFT", "act": "down"}, {"t": "delay", "ms": 15},
                                        {"t": "button", "btn": "BTN_LEFT", "act": "up"}, {"t": "delay", "ms": 15}]))
        run = self.r.press(mid, trigger="BTN_SIDE")
        time.sleep(0.25)
        self.assertFalse(run.done.is_set())
        self.r.release("BTN_SIDE")
        self.wait(run)
        n = sum(1 for o in self.sink.ops() if o[0] == "btn" and o[2])
        self.assertGreaterEqual(n, 3)
        self.assertEqual(self.sink.down_set(), set())

    def test_abort_mid_step_releases_held_keys(self):
        mid = self.add(mk("m", "once", [{"t": "key", "key": "ctrl", "act": "down"}, {"t": "key", "key": "a", "act": "down"},
                                        {"t": "delay", "ms": 5000}]))
        run = self.r.press(mid)
        time.sleep(0.1)
        self.assertEqual(self.sink.down_set(), {("key", CTRL), ("key", A)})
        self.r.abort(mid)
        self.wait(run)
        self.assertEqual(self.sink.down_set(), set())

    def test_toggle_starts_then_stops(self):
        mid = self.add(mk("m", "toggle", [{"t": "key", "key": "a", "act": "tap"}, {"t": "delay", "ms": 10}]))
        run = self.r.press(mid, trigger="BTN_EXTRA")
        time.sleep(0.12)
        self.assertFalse(run.done.is_set())
        self.r.release("BTN_EXTRA")           # releasing must NOT stop a toggle
        time.sleep(0.05)
        self.assertFalse(run.done.is_set())
        self.r.press(mid, trigger="BTN_EXTRA")  # second press stops it
        self.wait(run)
        self.assertEqual(self.sink.down_set(), set())

    def test_once_ignores_repress_while_running(self):
        mid = self.add(mk("m", "once", [{"t": "delay", "ms": 200}, {"t": "key", "key": "a", "act": "tap"}]))
        r1 = self.r.press(mid, trigger="BTN_SIDE")
        r2 = self.r.press(mid, trigger="BTN_SIDE")
        self.assertIs(r1, r2)
        self.wait(r1)
        self.assertEqual(sum(1 for o in self.sink.ops() if o[0] == "key" and o[2]), 1)

    def test_text_uses_shift_for_capitals_and_symbols(self):
        run = self.r.press(self.add(mk("m", "once", [{"t": "text", "s": "Hi!"}])))
        self.wait(run)
        shift = keys.key_code("shift")
        downs = [o for o in self.sink.ops() if o[0] == "key" and o[2]]
        # 'H' = shift+h, 'i' plain, '!' = shift+1
        self.assertEqual([o[1] for o in downs], [shift, keys.key_code("h"), keys.key_code("i"), shift, keys.key_code("1")])
        self.assertEqual(self.sink.down_set(), set())

    def test_move_wheel_cmd_steps(self):
        run = self.r.press(self.add(mk("m", "once", [{"t": "move", "dx": 5, "dy": -3}, {"t": "wheel", "v": -2},
                                                     {"t": "cmd", "s": "echo hi"}])))
        self.wait(run)
        self.assertEqual(self.sink.ops(), [("rel", 5, -3), ("wheel", -2), ("spawn", "echo hi")])

    def test_unknown_macro_logged_not_raised(self):
        self.assertIsNone(self.r.press("ghost"))
        self.assertTrue(any("ghost" in l for l in self.logs))

    def test_stop_all(self):
        a = self.add(mk("a", "hold", [{"t": "key", "key": "a", "act": "down"}, {"t": "delay", "ms": 50}]))
        b = self.add(mk("b", "toggle", [{"t": "key", "key": "c", "act": "down"}, {"t": "delay", "ms": 50}]))
        self.r.press(a, "x")
        self.r.press(b, "y")
        time.sleep(0.1)
        self.assertEqual(sorted(self.r.running()), ["a", "b"])
        self.r.stop_all()
        self.assertEqual(self.r.running(), [])
        self.assertEqual(self.sink.down_set(), set())

    def test_bad_step_is_contained(self):
        mid = self.add(mk("m", "once", [{"t": "key", "key": "definitely-not-a-key", "act": "tap"}]))
        run = self.r.press(mid)
        self.wait(run)
        self.assertTrue(any("error" in l for l in self.logs))


if __name__ == "__main__":
    unittest.main()
