import collections
import errno
import os
import time
import unittest

from evdev import ecodes as e

from pxd import keys, store
from pxd.engine import Engine, Recorder
from pxd.sink import RecordingSink

L, R, M = keys.BTN_CODE["BTN_LEFT"], keys.BTN_CODE["BTN_RIGHT"], keys.BTN_CODE["BTN_MIDDLE"]
SIDE, EXTRA = keys.BTN_CODE["BTN_SIDE"], keys.BTN_CODE["BTN_EXTRA"]
CTRL, C, A = keys.key_code("ctrl"), keys.key_code("c"), keys.key_code("a")
SYN = (e.EV_SYN, e.SYN_REPORT, 0)


class FakeFwd:
    def __init__(self):
        self.writes, self.closed = [], False

    def write(self, t, c, v):
        self.writes.append((t, c, v))

    def close(self):
        self.closed = True

    def buttons(self):
        return [(c, v) for (t, c, v) in self.writes if t == e.EV_KEY]


class FakeSrc:
    name = "Fake PRO X"

    def __init__(self):
        self.r, self.w = os.pipe()
        os.set_blocking(self.r, False)
        self.q = collections.deque()
        self.grabbed = False
        self.fwd = None
        self.closed = False
        self.dead = False
        self.grab_calls = []

    def fileno(self):
        return self.r

    def push(self, *events):
        self.q.extend(events)
        os.write(self.w, b"x")

    def kill(self):
        self.dead = True
        os.write(self.w, b"x")

    def read(self):
        try:
            os.read(self.r, 4096)
        except BlockingIOError:
            pass
        if self.dead:
            raise OSError(errno.ENODEV, "No such device")
        out = list(self.q)
        self.q.clear()
        return out

    grab_fail = False

    def grab(self):
        self.grab_calls.append("grab")
        if FakeSrc.grab_fail:
            raise OSError(errno.EBUSY, "Device or resource busy")
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False
        self.grab_calls.append("ungrab")

    def make_forward(self):
        self.fwd = FakeFwd()
        return self.fwd

    def close(self):
        self.closed = True


class FakeHid:
    def __init__(self):
        self.calls, self.dpi = [], 800

    def apply(self, dpi=None, rate=None): self.calls.append(("apply", dpi, rate))
    def dpi_op(self, op, value=None):
        self.calls.append(("dpi_op", op, value))
        if op == "set":
            self.dpi = value
    def get_dpi(self): return self.dpi
    def snapshot(self): return {"connected": True, "dpi": self.dpi}


def press(code): return [(e.EV_KEY, code, 1), SYN]
def release(code): return [(e.EV_KEY, code, 0), SYN]


def wait_for(cond, t=3.0):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def data_with(assign=None, macros=None, script=None, extra_profiles=()):
    d = store.default_store()
    d["profiles"][0]["assignments"] = assign or {}
    if script:
        d["profiles"][0]["script"] = {"enabled": True, "source": script}
    d["macros"] = macros or []
    d["profiles"].extend(extra_profiles)
    return store.normalize(d)


class EngineBase(unittest.TestCase):
    def make(self, data, monitor=False):
        self.src = FakeSrc()
        used = []

        def disc():
            if used:
                return None
            used.append(1)
            return self.src
        self.hid = FakeHid()
        self.raw = RecordingSink()
        self.eng = Engine(self.hid, self.raw, discover_fn=disc, log=lambda m: None, monitor=False)
        self.eng.set_store(data)
        self.eng.start()
        self.assertTrue(wait_for(lambda: self.eng.device_name == "Fake PRO X"))
        self.assertTrue(wait_for(lambda: self.eng.profile is not None))
        return self.eng

    def tearDown(self):
        if hasattr(self, "eng"):
            self.eng.stop()


class GrabPolicy(EngineBase):
    def test_no_assignments_means_no_grab(self):
        self.make(data_with())
        self.src.push(*press(L), *release(L))
        time.sleep(0.4)
        self.assertFalse(self.src.grabbed)
        self.assertIsNone(self.src.fwd)

    def test_default_assignments_do_not_grab(self):
        self.make(data_with({"BTN_SIDE": {"type": "default"}}))
        time.sleep(0.4)
        self.assertFalse(self.src.grabbed)

    def test_remap_grabs_and_forwards_everything_else(self):
        self.make(data_with({"BTN_SIDE": {"type": "key", "keys": "ctrl+c"}}))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push((e.EV_REL, e.REL_X, 5), (e.EV_REL, e.REL_Y, -3), SYN, *press(L), *release(L))
        self.assertTrue(wait_for(lambda: len(self.src.fwd.writes) >= 7))
        self.assertIn((e.EV_REL, e.REL_X, 5), self.src.fwd.writes)
        self.assertEqual(self.src.fwd.buttons(), [(L, 1), (L, 0)])

    def test_grab_released_when_profile_stops_needing_it(self):
        d = data_with({"BTN_SIDE": {"type": "key", "keys": "a"}})
        self.make(d)
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.eng.set_store(data_with())
        self.assertTrue(wait_for(lambda: not self.src.grabbed))
        self.assertTrue(self.src.fwd.closed)

    def test_grab_deferred_while_a_button_is_physically_down(self):
        self.make(data_with())
        self.src.push(*press(L))                     # left held, not grabbed
        self.assertTrue(wait_for(lambda: L in [c for c in self.eng._routes]))
        self.assertTrue(wait_for(lambda: "BTN_LEFT" in self.eng.pressed_phys))
        self.eng.set_store(data_with({"BTN_SIDE": {"type": "key", "keys": "a"}}))
        time.sleep(0.6)
        self.assertFalse(self.src.grabbed, "must not grab while a button is down (compositor would see it stuck)")
        self.src.push(*release(L))
        self.assertTrue(wait_for(lambda: self.src.grabbed))

    def test_failed_grab_is_survivable_and_leaves_input_native(self):
        FakeSrc.grab_fail = True
        try:
            self.make(data_with({"BTN_SIDE": {"type": "key", "keys": "a"}}))
            self.assertTrue(wait_for(lambda: self.src.grab_calls == ["grab"]))
            time.sleep(0.4)
            self.assertFalse(self.eng.grabbed)
            self.assertTrue(self.src.fwd.closed)                  # the clone was torn down again
            self.assertEqual(self.eng.device_name, "Fake PRO X")  # engine still alive
            self.src.push(*press(SIDE), *release(SIDE))
            time.sleep(0.2)
            self.assertEqual(self.raw.ops(), [], "must not act on buttons it does not hold")
            self.assertEqual(self.src.grab_calls, ["grab"], "must back off after a failed grab, not spin")
        finally:
            FakeSrc.grab_fail = False


class Assignments(EngineBase):
    def test_key_combo_press_release_and_swallow(self):
        self.make(data_with({"BTN_SIDE": {"type": "key", "keys": "ctrl+c"}}))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(SIDE))
        self.assertTrue(wait_for(lambda: self.raw.ops() == [("key", CTRL, True), ("key", C, True)]))
        self.src.push(*release(SIDE))
        self.assertTrue(wait_for(lambda: len(self.raw.ops()) == 4))
        self.assertEqual(self.raw.ops()[2:], [("key", C, False), ("key", CTRL, False)])
        self.assertEqual(self.src.fwd.buttons(), [])           # the original BTN_SIDE never reached the system

    def test_button_remap(self):
        self.make(data_with({"BTN_EXTRA": {"type": "button", "btn": "BTN_MIDDLE"}}))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(EXTRA), *release(EXTRA))
        self.assertTrue(wait_for(lambda: len(self.raw.ops()) == 2))
        self.assertEqual(self.raw.ops(), [("btn", M, True), ("btn", M, False)])

    def test_disabled_button_is_swallowed(self):
        self.make(data_with({"BTN_SIDE": {"type": "disabled"}}))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(SIDE), *release(SIDE), *press(L), *release(L))
        self.assertTrue(wait_for(lambda: len(self.src.fwd.buttons()) == 2))
        self.assertEqual(self.src.fwd.buttons(), [(L, 1), (L, 0)])
        self.assertEqual(self.raw.ops(), [])

    def test_command_spawns_on_press_only(self):
        self.make(data_with({"BTN_SIDE": {"type": "command", "cmd": "notify-nothing"}}))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(SIDE), *release(SIDE))
        self.assertTrue(wait_for(lambda: self.raw.ops()))
        time.sleep(0.2)
        self.assertEqual(self.raw.ops(), [("spawn", "notify-nothing")])

    def test_macro_hold_runs_while_held_and_stops_on_release(self):
        macros = [{"id": "clk", "name": "clk", "mode": "hold", "count": 1,
                   "steps": [{"t": "button", "btn": "BTN_LEFT", "act": "tap"}, {"t": "delay", "ms": 15}]}]
        self.make(data_with({"BTN_EXTRA": {"type": "macro", "id": "clk"}}, macros))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(EXTRA))
        self.assertTrue(wait_for(lambda: sum(1 for o in self.raw.ops() if o[0] == "btn" and o[2]) >= 4))
        self.src.push(*release(EXTRA))
        self.assertTrue(wait_for(lambda: self.eng.macros.running() == []))
        n = len(self.raw.ops())
        time.sleep(0.15)
        self.assertEqual(len(self.raw.ops()), n, "macro kept clicking after release")
        self.assertEqual(self.raw.down_set(), set())

    def test_dpi_shift_sets_on_press_restores_on_release(self):
        self.make(data_with({"BTN_SIDE": {"type": "dpi", "op": "shift", "value": 400}}))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.hid.dpi = 1600
        self.src.push(*press(SIDE))
        self.assertTrue(wait_for(lambda: ("dpi_op", "set", 400) in self.hid.calls))
        self.src.push(*release(SIDE))
        self.assertTrue(wait_for(lambda: ("dpi_op", "set", 1600) in self.hid.calls))

    def test_dpi_next(self):
        self.make(data_with({"BTN_SIDE": {"type": "dpi", "op": "next"}}))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(SIDE), *release(SIDE))
        self.assertTrue(wait_for(lambda: ("dpi_op", "next", None) in self.hid.calls))

    def test_release_follows_the_route_taken_at_press_even_if_profile_changes(self):
        d = data_with({"BTN_SIDE": {"type": "key", "keys": "a"}},
                      extra_profiles=[dict(store.new_profile("plain", "Plain"))])
        self.make(d)
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(SIDE))
        self.assertTrue(wait_for(lambda: ("key", A, True) in self.raw.ops()))
        self.eng.activate("plain")                                     # profile with no remap
        self.assertTrue(wait_for(lambda: self.eng.active_id == "plain"))
        self.src.push(*release(SIDE))
        self.assertTrue(wait_for(lambda: ("key", A, False) in self.raw.ops()))
        self.assertEqual(self.src.fwd.buttons(), [])
        self.assertEqual(self.raw.down_set(), set())

    def test_forwarded_press_is_released_natively_after_profile_adds_a_remap(self):
        d = data_with({"BTN_SIDE": {"type": "key", "keys": "a"}},
                      extra_profiles=[dict(store.new_profile("p2", "P2"))])
        d["profiles"][1]["assignments"] = {"BTN_LEFT": {"type": "key", "keys": "b"}}
        self.make(d)
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(L))                      # profile 'default' leaves LEFT native => forwarded
        self.assertTrue(wait_for(lambda: self.src.fwd.buttons() == [(L, 1)]))
        self.eng.activate("p2")
        self.assertTrue(wait_for(lambda: self.eng.active_id == "p2"))
        self.src.push(*release(L))
        self.assertTrue(wait_for(lambda: self.src.fwd.buttons() == [(L, 1), (L, 0)]))
        self.assertEqual(self.raw.ops(), [])

    def test_profile_switch_assignment(self):
        d = data_with({"BTN_SIDE": {"type": "profile", "op": "next"}},
                      extra_profiles=[dict(store.new_profile("p2", "P2"))])
        self.make(d)
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(SIDE), *release(SIDE))
        self.assertTrue(wait_for(lambda: self.eng.active_id == "p2"))


class Profiles(EngineBase):
    def two(self):
        g = store.new_profile("game", "Game")
        g["match"]["class"] = "^steam_app_\\d+$"
        g["dpi"], g["rate"] = 1600, 500
        d = data_with({}, extra_profiles=[g])
        return d

    def test_auto_switch_by_window_class_and_back(self):
        self.make(self.two())
        self.eng.on_window("steam_app_730", "Counter-Strike")
        self.assertTrue(wait_for(lambda: self.eng.active_id == "game"))
        self.assertIn(("apply", 1600, 500), self.hid.calls)
        self.eng.on_window("kitty", "term")
        self.assertTrue(wait_for(lambda: self.eng.active_id == "default"))

    def test_title_regex_and_both_must_match(self):
        g = store.new_profile("both", "Both")
        g["match"] = {"class": "^firefox$", "title": "YouTube"}
        self.make(data_with({}, extra_profiles=[g]))
        self.eng.on_window("firefox", "Some page")
        time.sleep(0.2)
        self.assertEqual(self.eng.active_id, "default")
        self.eng.on_window("firefox", "Cats - YouTube")
        self.assertTrue(wait_for(lambda: self.eng.active_id == "both"))

    def test_title_churn_does_not_reactivate(self):
        self.make(self.two())
        self.eng.on_window("steam_app_730", "a")
        self.assertTrue(wait_for(lambda: self.eng.active_id == "game"))
        n = len(self.hid.calls)
        for i in range(10):
            self.eng.on_window("steam_app_730", f"title {i}")
        time.sleep(0.3)
        self.assertEqual(len(self.hid.calls), n)

    def test_manual_choice_holds_until_the_app_changes(self):
        self.make(self.two())
        self.eng.on_window("kitty", "x")
        time.sleep(0.2)
        self.eng.activate("game")                       # manual, while kitty is focused
        self.assertTrue(wait_for(lambda: self.eng.active_id == "game"))
        self.eng.on_window("kitty", "other title")      # same app: keep manual choice
        time.sleep(0.2)
        self.assertEqual(self.eng.active_id, "game")
        self.eng.on_window("firefox", "page")           # app changed: auto-switch resumes
        self.assertTrue(wait_for(lambda: self.eng.active_id == "default"))

    def test_auto_switch_off_ignores_windows(self):
        d = self.two()
        d["auto_switch"] = False
        self.make(d)
        self.eng.on_window("steam_app_730", "x")
        time.sleep(0.3)
        self.assertEqual(self.eng.active_id, "default")

    def test_removed_active_profile_falls_back_to_default(self):
        self.make(self.two())
        self.eng.activate("game")
        self.assertTrue(wait_for(lambda: self.eng.active_id == "game"))
        self.eng.set_store(data_with())
        self.assertTrue(wait_for(lambda: self.eng.active_id == "default"))

    def test_macros_stop_when_profile_changes(self):
        macros = [{"id": "m", "name": "m", "mode": "toggle", "count": 1,
                   "steps": [{"t": "key", "key": "a", "act": "down"}, {"t": "delay", "ms": 30}]}]
        d = data_with({"BTN_SIDE": {"type": "macro", "id": "m"}}, macros,
                      extra_profiles=[dict(store.new_profile("p2", "P2"))])
        self.make(d)
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(SIDE), *release(SIDE))
        self.assertTrue(wait_for(lambda: self.eng.macros.running() == ["m"]))
        self.eng.activate("p2")
        self.assertTrue(wait_for(lambda: self.eng.macros.running() == []))
        self.assertEqual(self.raw.down_set(), set())


class Scripts(EngineBase):
    SCRIPT = '''function OnEvent(event, arg, family)
        OutputLogMessage("%s:%s", event, tostring(arg))
      end'''

    def logs(self):
        return [l.split(" ", 1)[1] for l in self.eng.log_tail()]

    def test_profile_and_button_events_reach_the_script_without_grabbing(self):
        self.make(data_with(script=self.SCRIPT))
        self.assertTrue(wait_for(lambda: "PROFILE_ACTIVATED:0" in self.logs()))
        self.src.push(*press(SIDE), *release(SIDE), *press(EXTRA), *release(EXTRA))
        self.assertTrue(wait_for(lambda: "MOUSE_BUTTON_RELEASED:5" in self.logs()))
        lg = self.logs()
        self.assertIn("MOUSE_BUTTON_PRESSED:4", lg)
        self.assertIn("MOUSE_BUTTON_PRESSED:5", lg)
        self.assertFalse(self.src.grabbed)               # observing is enough; native input untouched

    def test_primary_buttons_need_opt_in(self):
        self.make(data_with(script=self.SCRIPT))
        self.assertTrue(wait_for(lambda: "PROFILE_ACTIVATED:0" in self.logs()))
        self.src.push(*press(L), *release(L), *press(M), *release(M))
        self.assertTrue(wait_for(lambda: "MOUSE_BUTTON_RELEASED:2" in self.logs()))
        self.assertNotIn("MOUSE_BUTTON_PRESSED:1", self.logs())

    def test_primary_buttons_after_enable(self):
        src = "EnablePrimaryMouseButtonEvents(true)\n" + self.SCRIPT
        self.make(data_with(script=src))
        self.assertTrue(wait_for(lambda: "PROFILE_ACTIVATED:0" in self.logs()))
        self.src.push(*press(L), *release(L), *press(R), *release(R))
        self.assertTrue(wait_for(lambda: "MOUSE_BUTTON_RELEASED:3" in self.logs()))
        self.assertIn("MOUSE_BUTTON_PRESSED:1", self.logs())

    def test_script_can_drive_output_and_button_is_still_native_when_default(self):
        s = 'function OnEvent(e, a) if e == "MOUSE_BUTTON_PRESSED" and a == 4 then PressAndReleaseKey("a") end end'
        self.make(data_with(script=s))
        self.assertTrue(wait_for(lambda: self.eng.script is not None))
        self.src.push(*press(SIDE), *release(SIDE))
        self.assertTrue(wait_for(lambda: ("key", A, True) in self.raw.ops()))

    def test_script_assignment_swallows_the_button(self):
        s = 'function OnEvent(e, a) if e == "MOUSE_BUTTON_PRESSED" and a == 4 then PressAndReleaseKey("a") end end'
        self.make(data_with({"BTN_SIDE": {"type": "script"}}, script=s))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.assertTrue(wait_for(lambda: self.eng.script is not None))
        self.src.push(*press(SIDE), *release(SIDE))
        self.assertTrue(wait_for(lambda: ("key", A, True) in self.raw.ops()))
        self.assertEqual(self.src.fwd.buttons(), [])

    def test_syntax_error_keeps_engine_running_and_is_reported(self):
        self.make(data_with(script="function OnEvent( ?? end"))
        self.assertTrue(wait_for(lambda: self.eng.script_error))
        self.assertIn("script:", self.eng.script_error)
        self.assertIsNone(self.eng.script)
        self.src.push(*press(L), *release(L))
        time.sleep(0.2)
        self.assertTrue(self.eng.status()["device"])

    def test_script_replaced_on_edit_and_stopped_on_disable(self):
        self.make(data_with(script=self.SCRIPT))
        self.assertTrue(wait_for(lambda: self.eng.script is not None))
        first = self.eng.script
        d = data_with(script=self.SCRIPT.replace("OutputLogMessage", "OutputLogMessage") + "\n-- edited")
        self.eng.set_store(d)
        self.assertTrue(wait_for(lambda: self.eng.script is not None and self.eng.script is not first))
        d2 = data_with()
        self.eng.set_store(d2)
        self.assertTrue(wait_for(lambda: self.eng.script is None))

    def test_deactivate_event_delivered_on_switch(self):
        d = data_with(script=self.SCRIPT, extra_profiles=[dict(store.new_profile("p2", "P2"))])
        self.make(d)
        self.assertTrue(wait_for(lambda: "PROFILE_ACTIVATED:0" in self.logs()))
        self.eng.activate("p2")
        self.assertTrue(wait_for(lambda: "PROFILE_DEACTIVATED:0" in self.logs()))

    def test_script_can_switch_its_own_profile(self):
        s = 'function OnEvent(e, a) if e == "MOUSE_BUTTON_PRESSED" and a == 4 then SetProfile("p2") end end'
        d = data_with(script=s, extra_profiles=[dict(store.new_profile("p2", "P2"))])
        self.make(d)
        self.assertTrue(wait_for(lambda: self.eng.script is not None))
        self.src.push(*press(SIDE), *release(SIDE))
        self.assertTrue(wait_for(lambda: self.eng.active_id == "p2"), "SetProfile from inside a script deadlocked")


class Resilience(EngineBase):
    def test_device_disappearing_releases_the_clone_and_buttons(self):
        self.make(data_with({"BTN_SIDE": {"type": "key", "keys": "a"}}))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(L))
        self.assertTrue(wait_for(lambda: self.src.fwd.buttons() == [(L, 1)]))
        self.src.kill()
        self.assertTrue(wait_for(lambda: self.eng.device_name is None))
        self.assertIn((L, 0), self.src.fwd.buttons())      # clone must not keep LEFT held
        self.assertTrue(self.src.fwd.closed)
        self.assertFalse(self.eng.grabbed)

    def test_panic_releases_everything_and_disables_grab(self):
        macros = [{"id": "m", "name": "m", "mode": "toggle", "count": 1,
                   "steps": [{"t": "key", "key": "a", "act": "down"}, {"t": "delay", "ms": 30}]}]
        self.make(data_with({"BTN_SIDE": {"type": "macro", "id": "m"}}, macros))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(SIDE), *release(SIDE))
        self.assertTrue(wait_for(lambda: self.eng.macros.running() == ["m"]))
        self.eng.panic()
        self.assertTrue(wait_for(lambda: not self.src.grabbed))
        self.assertEqual(self.eng.macros.running(), [])
        self.assertEqual(self.raw.down_set(), set())

    def test_stop_never_leaves_keys_down(self):
        self.make(data_with({"BTN_SIDE": {"type": "key", "keys": "ctrl+c"}}))
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.src.push(*press(SIDE))                        # held when we shut down
        self.assertTrue(wait_for(lambda: len(self.raw.ops()) == 2))
        self.eng.stop()
        self.assertEqual(self.raw.down_set(), set())
        self.assertFalse(self.src.grabbed)

    def test_bad_assignment_does_not_kill_the_loop(self):
        d = data_with({"BTN_SIDE": {"type": "key", "keys": "a"}})
        self.make(d)
        self.assertTrue(wait_for(lambda: self.src.grabbed))
        self.eng.profile["assignments"]["BTN_SIDE"] = {"type": "key", "keys": "nonsense-key"}   # bypass validation
        self.src.push(*press(SIDE), *release(SIDE), *press(L), *release(L))
        self.assertTrue(wait_for(lambda: self.src.fwd.buttons() == [(L, 1), (L, 0)]))


class RecorderTests(unittest.TestCase):
    def rec(self, evs, moves=False, stop_at=None):
        r = Recorder(moves)
        r.start()
        for (t, kind, c, v) in evs:
            r.feed(kind, c, v, now=t)
        return r.stop(now=stop_at if stop_at is not None else 100.0)

    def test_keys_become_taps_with_delays(self):
        steps = self.rec([(1.0, e.EV_KEY, keys.key_code("a"), 1), (1.03, e.EV_KEY, keys.key_code("a"), 0),
                          (1.5, e.EV_KEY, keys.key_code("b"), 1), (1.6, e.EV_KEY, keys.key_code("b"), 0)])
        self.assertEqual(steps, [{"t": "key", "key": "a", "act": "tap"}, {"t": "delay", "ms": 470},
                                 {"t": "key", "key": "b", "act": "down"}, {"t": "delay", "ms": 100},
                                 {"t": "key", "key": "b", "act": "up"}])

    def test_chord_keeps_modifier_down(self):
        steps = self.rec([(1.0, e.EV_KEY, CTRL, 1), (1.02, e.EV_KEY, C, 1), (1.05, e.EV_KEY, C, 0), (1.07, e.EV_KEY, CTRL, 0)])
        self.assertEqual([s.get("act") for s in steps if s["t"] == "key"], ["down", "tap", "up"])

    def test_mouse_button_and_wheel(self):
        steps = self.rec([(1.0, e.EV_KEY, L, 1), (1.04, e.EV_KEY, L, 0), (1.3, e.EV_REL, e.REL_WHEEL, -1)])
        self.assertEqual(steps[0], {"t": "button", "btn": "BTN_LEFT", "act": "tap"})
        self.assertEqual(steps[-1], {"t": "wheel", "v": -1})

    def test_trailing_left_click_on_stop_button_is_dropped(self):
        steps = self.rec([(1.0, e.EV_KEY, A, 1), (1.05, e.EV_KEY, A, 0),
                          (99.8, e.EV_KEY, L, 1), (99.85, e.EV_KEY, L, 0)], stop_at=100.0)
        self.assertEqual(steps, [{"t": "key", "key": "a", "act": "tap"}])

    def test_motion_only_when_requested(self):
        evs = [(1.0, e.EV_REL, e.REL_X, 5), (1.0, e.EV_REL, e.REL_Y, 2), (1.2, e.EV_KEY, A, 1), (1.25, e.EV_KEY, A, 0)]
        self.assertFalse(any(s["t"] == "move" for s in self.rec(evs, moves=False)))
        self.assertTrue(any(s["t"] == "move" for s in self.rec(evs, moves=True)))

    def test_recorded_steps_are_valid_for_the_store(self):
        steps = self.rec([(1.0, e.EV_KEY, CTRL, 1), (1.02, e.EV_KEY, C, 1), (1.05, e.EV_KEY, C, 0), (1.07, e.EV_KEY, CTRL, 0),
                          (1.5, e.EV_REL, e.REL_WHEEL, 1)])
        d = store.default_store()
        d["macros"] = [{"id": "rec", "name": "rec", "mode": "once", "count": 1, "steps": steps}]
        self.assertEqual(store.validate(d), [])


if __name__ == "__main__":
    unittest.main()
