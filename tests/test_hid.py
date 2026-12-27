"""HidWorker battery polling (no hardware: a fake Device)."""
import unittest

from hidpp import HidppError
from pxd.hid import HidWorker


class FakeDevice:
    def __init__(self, battery=None):
        self.battery_value = battery
        self.battery_calls = 0

    def dpi_get(self):
        return 1600, 1600

    def rate_get(self):
        return 1

    def battery(self):
        self.battery_calls += 1
        if isinstance(self.battery_value, Exception):
            raise self.battery_value
        return self.battery_value


class HidBatteryTests(unittest.TestCase):
    def test_poll_reads_battery_then_caches_it(self):
        w = HidWorker()
        d = FakeDevice({"percent": 77, "status": "discharging"})
        w._poll(d)
        self.assertEqual(w.snapshot()["battery"], {"percent": 77, "status": "discharging"})
        self.assertEqual(w.snapshot()["dpi"], 1600)
        self.assertEqual(w.snapshot()["rate_hz"], 1000)
        w._poll(d)
        self.assertEqual(d.battery_calls, 1)          # within 15 s: served from the snapshot
        w._battery_at = 0.0
        w._poll(d)
        self.assertEqual(d.battery_calls, 2)          # interval elapsed: refreshed

    def test_missing_battery_feature_is_not_fatal(self):
        w = HidWorker()
        d = FakeDevice(HidppError("device lacks feature 0x1004"))
        w._poll(d)
        self.assertIsNone(w.snapshot()["battery"])
        self.assertEqual(w.snapshot()["dpi"], 1600)


if __name__ == "__main__":
    unittest.main()
