import threading
import time
import unittest

from pxd import keys
from pxd.luaenv import LuaScript, ScriptError, ScriptHost, check_syntax
from pxd.sink import RecordingSink

A = keys.key_code("a")
CTRL = keys.key_code("ctrl")
LEFT = keys.BTN_CODE["BTN_LEFT"]


class Host(ScriptHost):
    def __init__(self):
        self.sink = RecordingSink()
        self.logs, self.dpi, self.macros, self.aborted = [], [], [], 0
        self.mouse_state, self.key_state, self.primary = set(), set(), None
        self.profile = None

    def log(self, msg): self.logs.append(msg)
    def clear_log(self): self.logs.clear()
    def mouse_pressed(self, b): return b in self.mouse_state
    def key_pressed(self, c): return c in self.key_state
    def lock_on(self, n): return n == "capslock"
    def cursor_pos(self): return (1000, 2000)
    def play_macro(self, name, abort): self.macros.append(name)
    def abort_macros(self): self.aborted += 1
    def set_primary_events(self, on): self.primary = on
    def dpi_op(self, op, value=None): self.dpi.append((op, value))
    def get_dpi(self): return 800
    def set_profile(self, pid): self.profile = pid
    def spawn(self, cmd): self.sink.spawn(cmd)


def wait_for(cond, t=3.0):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class LuaTests(unittest.TestCase):
    def setUp(self):
        self.h = Host()
        self.scripts = []

    def tearDown(self):
        for s in self.scripts:
            s.stop()

    def load(self, src):
        s = LuaScript(src, self.h)
        self.scripts.append(s)
        return s

    def test_onevent_receives_args_and_logs_with_format(self):
        s = self.load('function OnEvent(event, arg, family) OutputLogMessage("%s %d %s\\n", event, arg, family) end')
        s.fire("MOUSE_BUTTON_PRESSED", 4, "mouse")
        self.assertTrue(wait_for(lambda: self.h.logs))
        self.assertEqual(self.h.logs[0], "MOUSE_BUTTON_PRESSED 4 mouse")   # trailing \n is stripped

    def test_events_are_handled_in_order(self):
        s = self.load('function OnEvent(e, a) OutputLogMessage("%d", a) end')
        for i in range(30):
            s.fire("X", i)
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 30))
        self.assertEqual(self.h.logs, [str(i) for i in range(30)])

    def test_press_and_release_key_combo(self):
        s = self.load('function OnEvent() PressAndReleaseKey("ctrl", "a") end')
        s.fire("E")
        self.assertTrue(wait_for(lambda: len(self.h.sink.ops()) == 4))
        self.assertEqual(self.h.sink.ops(), [("key", CTRL, True), ("key", A, True), ("key", A, False), ("key", CTRL, False)])

    def test_mouse_button_numbering_follows_g_hub(self):
        s = self.load('function OnEvent() PressAndReleaseMouseButton(1); PressAndReleaseMouseButton(4) end')
        s.fire("E")
        self.assertTrue(wait_for(lambda: len(self.h.sink.ops()) == 4))
        codes = [o[1] for o in self.h.sink.ops() if o[2]]
        self.assertEqual(codes, [keys.BTN_CODE["BTN_LEFT"], keys.BTN_CODE["BTN_SIDE"]])

    def test_sleep_blocks_script_not_host(self):
        s = self.load('function OnEvent() PressKey("a") Sleep(150) ReleaseKey("a") end')
        t0 = time.time()
        s.fire("E")
        self.assertTrue(wait_for(lambda: len(self.h.sink.ops()) == 2))
        self.assertGreaterEqual(self.h.sink.log[1][0] - self.h.sink.log[0][0], 0.14)
        self.assertLess(time.time() - t0, 1.0)

    def test_state_queries(self):
        self.h.mouse_state.add("BTN_SIDE")
        self.h.key_state.add(keys.key_code("lshift"))
        s = self.load('''function OnEvent()
            local x, y = GetMousePosition()
            OutputLogMessage("%s %s %s %s %d %d %d", tostring(IsMouseButtonPressed(4)), tostring(IsMouseButtonPressed(5)),
              tostring(IsModifierPressed("shift")), tostring(IsKeyLockOn("capslock")), x, y, GetDPI())
          end''')
        s.fire("E")
        self.assertTrue(wait_for(lambda: self.h.logs))
        self.assertEqual(self.h.logs[0], "true false true true 1000 2000 800")

    def test_move_wheel_abs_primary_macro_dpi_profile(self):
        s = self.load('''EnablePrimaryMouseButtonEvents(true)
          function OnEvent()
            MoveMouseRelative(3, -4) MoveMouseWheel(-1) MoveMouseTo(100, 200)
            PlayMacro("spam") NextDPI() SetDPI(1600) SetProfile("game") RunCommand("echo x")
          end''')
        self.assertTrue(self.h.primary)
        s.fire("E")
        self.assertTrue(wait_for(lambda: self.h.profile == "game" and len(self.h.sink.ops()) == 4))
        self.assertEqual(self.h.sink.ops(), [("rel", 3, -4), ("wheel", -1), ("abs", 100, 200), ("spawn", "echo x")])
        self.assertEqual(self.h.macros, ["spam"])
        self.assertEqual(self.h.dpi, [("next", None), ("set", 1600)])

    def test_syntax_error_reported_with_line(self):
        with self.assertRaises(ScriptError) as cm:
            LuaScript("function OnEvent(\n  x = ", self.h)
        self.assertIn("script:", str(cm.exception))
        self.assertIn("script:", check_syntax("local = 3"))
        self.assertIsNone(check_syntax("function OnEvent() end"))

    def test_runtime_error_logged_script_survives(self):
        s = self.load('''function OnEvent(e, a)
            if a == 1 then error("boom") end
            OutputLogMessage("ok %d", a)
          end''')
        s.fire("E", 1)
        s.fire("E", 2)
        self.assertTrue(wait_for(lambda: any(l == "ok 2" for l in self.h.logs)))
        self.assertTrue(any("boom" in l for l in self.h.logs))

    def test_bad_key_name_logged_not_fatal(self):
        s = self.load('function OnEvent(e, a) if a == 1 then PressKey("nonsense") end OutputLogMessage("alive") end')
        s.fire("E", 1)
        s.fire("E", 2)
        self.assertTrue(wait_for(lambda: "alive" in self.h.logs))
        self.assertTrue(any("nonsense" in l for l in self.h.logs))

    def test_sandbox_blocks_io_os_and_require(self):
        s = self.load('''function OnEvent()
            OutputLogMessage("%s %s %s %s %s %s", tostring(io), tostring(require), tostring(package),
                             tostring(os.execute), tostring(os.remove), tostring(debug))
            OutputLogMessage("%s", type(os.time()))
          end''')
        s.fire("E")
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 2))
        self.assertEqual(self.h.logs[0], "nil nil nil nil nil nil")
        self.assertEqual(self.h.logs[1], "number")

    def test_load_rejects_binary_chunks(self):
        s = self.load('''function OnEvent()
            local f = string.dump(function() end)
            local fn, err = load(f)
            OutputLogMessage("%s", tostring(fn))
          end''')
        s.fire("E")
        self.assertTrue(wait_for(lambda: self.h.logs))
        self.assertEqual(self.h.logs[0], "nil")

    def test_runaway_loop_is_killed_on_stop(self):
        s = self.load('function OnEvent() while true do end end')
        s.fire("E")
        time.sleep(0.2)
        t0 = time.time()
        s.stop(wait=3)
        self.assertLess(time.time() - t0, 2.0)
        self.assertFalse(s.thread.is_alive())

    def test_pcall_cannot_swallow_abort(self):
        s = self.load('function OnEvent() while true do pcall(function() while true do end end) end end')
        s.fire("E")
        time.sleep(0.2)
        s.stop(wait=3)
        self.assertFalse(s.thread.is_alive())

    def test_memory_bomb_is_contained(self):
        s = self.load('function OnEvent() local t = {} for i = 1, 1e9 do t[i] = string.rep("x", 100000) end end')
        s.fire("E")
        self.assertTrue(wait_for(lambda: self.h.logs, 20))
        s.fire("E")  # still alive afterwards
        self.assertTrue(s.thread.is_alive())

    def test_stop_releases_everything_the_script_held(self):
        s = self.load('function OnEvent() PressKey("ctrl", "a") PressMouseButton(1) end')
        s.fire("E")
        self.assertTrue(wait_for(lambda: len(self.h.sink.ops()) == 3))
        s.stop()
        self.assertEqual(self.h.sink.down_set(), set())
        self.assertGreaterEqual(self.h.aborted, 1)

    def test_top_level_infinite_loop_times_out_and_dies(self):
        import pxd.luaenv as L
        old, L.LOAD_TIMEOUT = L.LOAD_TIMEOUT, 0.4
        try:
            before = {t for t in threading.enumerate() if t.name.startswith("lua-")}
            with self.assertRaises(ScriptError) as cm:
                LuaScript("while true do end", self.h)
            self.assertIn("did not finish loading", str(cm.exception))
            time.sleep(0.5)
            leaked = {t for t in threading.enumerate() if t.name.startswith("lua-")} - before
            self.assertEqual([t for t in leaked if t.is_alive()], [])
        finally:
            L.LOAD_TIMEOUT = old

    def test_only_one_thread_touches_lua(self):
        s = self.load('''local main = 0
            function OnEvent() main = main + 1 OutputLogMessage("%d", main) end''')
        for _ in range(5):
            s.fire("E")
        self.assertTrue(wait_for(lambda: len(self.h.logs) == 5))
        self.assertEqual(self.h.logs, ["1", "2", "3", "4", "5"])

    def test_get_running_time_and_date(self):
        s = self.load('function OnEvent() OutputLogMessage("%d %s", GetRunningTime() >= 0 and 1 or 0, GetDate("%Y")) end')
        s.fire("E")
        self.assertTrue(wait_for(lambda: self.h.logs))
        self.assertEqual(self.h.logs[0].split()[0], "1")
        self.assertEqual(len(self.h.logs[0].split()[1]), 4)


if __name__ == "__main__":
    unittest.main()
