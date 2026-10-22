"""Real-kernel tests (/dev/uinput). Every virtual device is exclusively grabbed by the test
BEFORE anything is emitted, so nothing can leak into the user's session."""
import os
import select
import tempfile
import time
import unittest

from evdev import InputDevice, UInput, AbsInfo, ecodes as e, list_devices

from pxd import keys, store
from pxd.engine import Engine, EvdevSource, UInputSink, discover
from pxd.sink import TrackedSink

try:
    UInput({e.EV_KEY: [e.KEY_F13]}, name="pxtest-probe").close()
    HAVE_UINPUT = True
except Exception:          # python-evdev raises UInputError (not an OSError) when /dev/uinput is unusable
    HAVE_UINPUT = False

F13, F14 = e.KEY_F13, e.KEY_F14


def find_node(name, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        for path in list_devices():
            try:
                d = InputDevice(path)
            except OSError:
                continue
            if d.name == name:
                return d
            d.close()
        time.sleep(0.05)
    raise AssertionError(f"input node {name!r} did not appear")


def read_events(dev, want, timeout=3.0):
    """Collect events (type,code,value), excluding SYN, until `want` were seen."""
    got, end = [], time.time() + timeout
    os.set_blocking(dev.fd, False)
    while len(got) < want and time.time() < end:
        r, _, _ = select.select([dev.fd], [], [], 0.1)
        if r:
            try:
                for ev in dev.read():
                    if ev.type != e.EV_SYN:
                        got.append((ev.type, ev.code, ev.value))
            except BlockingIOError:
                pass
    return got


def wait_for(cond, t=5.0):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@unittest.skipUnless(HAVE_UINPUT, "/dev/uinput not accessible")
class UInputSinkTests(unittest.TestCase):
    def setUp(self):
        self.sink = UInputSink()
        self.node = find_node(UInputSink.NAME)
        self.node.grab()                      # exclusive: the compositor never sees our test events

    def tearDown(self):
        try:
            self.node.ungrab()
        except OSError:
            pass
        self.node.close()
        self.sink.close()

    def test_key_events_round_trip(self):
        self.sink.key(F13, True)
        self.sink.key(F13, False)
        self.assertEqual(read_events(self.node, 2), [(e.EV_KEY, F13, 1), (e.EV_KEY, F13, 0)])

    def test_relative_motion(self):
        self.sink.rel(3, -2)
        self.assertEqual(read_events(self.node, 2), [(e.EV_REL, e.REL_X, 3), (e.EV_REL, e.REL_Y, -2)])

    def test_wheel_emits_notch_and_hires(self):
        self.sink.wheel(-1)
        got = read_events(self.node, 2)
        self.assertIn((e.EV_REL, e.REL_WHEEL, -1), got)
        self.assertIn((e.EV_REL, e.REL_WHEEL_HI_RES, -120), got)

    def test_every_key_we_can_name_is_advertised(self):
        caps = self.node.capabilities()[e.EV_KEY]
        for name in ("a", "ctrl", "f24", "pageup", "enter", "volumeup"):
            self.assertIn(keys.key_code(name), caps, name)
        for b in keys.BTN_CODE.values():
            self.assertIn(b, caps)

    def test_tracked_sink_release_all_reaches_the_device(self):
        t = TrackedSink(self.sink)
        t.key(F13, True)
        t.key(F14, True)
        read_events(self.node, 2)
        t.release_all()
        got = read_events(self.node, 2)
        self.assertEqual(sorted(got), sorted([(e.EV_KEY, F13, 0), (e.EV_KEY, F14, 0)]))

    def test_spawn_runs_and_is_rate_limited(self):
        tmp = tempfile.mkdtemp(prefix="pxspawn-")
        f1, f2 = os.path.join(tmp, "one"), os.path.join(tmp, "two")
        self.sink._last_spawn = 0
        self.sink.spawn(f"touch {f1}")
        self.sink.spawn(f"touch {f2}")        # immediately after: dropped by the limiter
        self.assertTrue(wait_for(lambda: os.path.exists(f1)))
        time.sleep(0.3)
        self.assertFalse(os.path.exists(f2), "spawn limiter should have dropped the 2nd command")

    def test_absolute_pointer_range(self):
        self.sink.ensure_abs()
        node = find_node("pxmouse virtual absolute")
        node.grab()
        try:
            ai = node.absinfo(e.ABS_X)
            self.assertEqual((ai.min, ai.max), (0, 65535))
            self.sink.abs_to(70000, 100)        # x is clamped to the axis maximum
            got = read_events(node, 2)
            self.assertIn((e.EV_ABS, e.ABS_X, 65535), got)
            self.assertIn((e.EV_ABS, e.ABS_Y, 100), got)
            self.sink.abs_to(65535, -50)        # y is clamped to the axis minimum (x unchanged => no event)
            self.assertIn((e.EV_ABS, e.ABS_Y, 0), read_events(node, 1))
        finally:
            node.ungrab()
            node.close()


class FakeHid:
    def apply(self, *a, **k): pass
    def dpi_op(self, *a, **k): pass
    def get_dpi(self): return 800
    def snapshot(self): return {"connected": True}


@unittest.skipUnless(HAVE_UINPUT, "/dev/uinput not accessible")
class RealEvdevPath(unittest.TestCase):
    """Engine <- real evdev source node, -> real uinput clone. The 'mouse' is a synthetic device
    with a made-up USB id so the user's real PRO X is never involved."""
    IDS = ((0x1D6B, 0x7E57),)

    def test_grab_remap_forward_and_release(self):
        side = e.BTN_SIDE
        src_ui = UInput({e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE, e.BTN_SIDE, e.BTN_EXTRA],
                         e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL]},
                        name="pxtest source mouse", vendor=self.IDS[0][0], product=self.IDS[0][1])
        raw_out = UInputSink()
        out_node = find_node(UInputSink.NAME)
        out_node.grab()
        d = store.default_store()
        d["profiles"][0]["assignments"] = {"BTN_SIDE": {"type": "key", "keys": "f13"}}
        eng = Engine(FakeHid(), raw_out, discover_fn=lambda: discover(self.IDS), log=lambda m: None,
                     ids=self.IDS, monitor=False)
        eng.set_store(store.normalize(d))
        eng.start()
        clone = None
        try:
            self.assertTrue(wait_for(lambda: eng.grabbed), "engine did not grab the source")
            clone = find_node("pxmouse forward (pxtest source mouse)")
            clone.grab()                                        # now nothing can leak
            # swallowed button -> key F13 on the output device; the BTN_SIDE itself must NOT be forwarded
            src_ui.write(e.EV_KEY, side, 1); src_ui.syn()
            self.assertEqual(read_events(out_node, 1), [(e.EV_KEY, F13, 1)])
            src_ui.write(e.EV_KEY, side, 0); src_ui.syn()
            self.assertEqual(read_events(out_node, 1), [(e.EV_KEY, F13, 0)])
            # everything else flows through the clone untouched, in order
            src_ui.write(e.EV_REL, e.REL_X, 7); src_ui.write(e.EV_REL, e.REL_Y, -4); src_ui.syn()
            src_ui.write(e.EV_KEY, e.BTN_LEFT, 1); src_ui.syn()
            src_ui.write(e.EV_KEY, e.BTN_LEFT, 0); src_ui.syn()
            got = read_events(clone, 4)
            self.assertEqual(got, [(e.EV_REL, e.REL_X, 7), (e.EV_REL, e.REL_Y, -4),
                                   (e.EV_KEY, e.BTN_LEFT, 1), (e.EV_KEY, e.BTN_LEFT, 0)])
            self.assertEqual(read_events(clone, 1, timeout=0.3), [], "BTN_SIDE leaked to the clone")
            # switching to a profile that needs no grab hands the device back
            eng.set_store(store.default_store())
            self.assertTrue(wait_for(lambda: not eng.grabbed))
            self.assertTrue(wait_for(lambda: "pxmouse forward (pxtest source mouse)" not in
                                     [InputDevice(p).name for p in list_devices()]), "clone not destroyed")
        finally:
            eng.stop()
            for n in (clone, out_node):
                if n:
                    try:
                        n.ungrab()
                    except OSError:
                        pass
                    n.close()
            raw_out.close()
            src_ui.close()


if __name__ == "__main__":
    unittest.main()
