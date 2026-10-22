"""Minimal HID++ 2.0 library over raw /dev/hidraw (no third-party deps).

Talks to a Logitech Lightspeed receiver (046d:c547) or a directly-attached
device. Everything here is plaintext on the USB side; the AES-encrypted
radio link is terminated inside the receiver.
"""
import glob
import os
import select
import struct
import time

SHORT, LONG = 0x10, 0x11
SW_ID = 0x07  # our software id; nonzero so we can tell replies from events

# Feature id -> name (subset, from the public HID++ 2.0 feature list)
FEATURES = {
    0x0000: "Root", 0x0001: "FeatureSet", 0x0003: "DeviceFWVersion",
    0x0005: "DeviceNameType", 0x0007: "DeviceFriendlyName",
    0x1000: "BatteryStatus", 0x1001: "BatteryVoltage", 0x1004: "UnifiedBattery",
    0x1814: "ChangeHost", 0x1815: "HostsInfo", 0x1B04: "ReprogControlsV4",
    0x1D4B: "WirelessDeviceStatus", 0x1E00: "EnableHiddenFeatures",
    0x1F20: "ADCMeasurement", 0x2200: "MousePointer", 0x2201: "AdjustableDPI",
    0x2205: "PointerMotionScaling", 0x8060: "ReportRate", 0x8061: "ExtendedReportRate",
    0x8070: "ColorLEDEffects", 0x8071: "RGBEffects", 0x8100: "OnboardProfiles",
    0x8110: "MouseButtonSpy", 0x1802: "DeviceReset", 0x1806: "ConfigChange",
    0x18A1: "LEDControl", 0x00C2: "DFUControlSigned", 0x00D0: "DFU",
}


class HidppError(Exception):
    pass


def find_nodes():
    """Return [(path, vid, pid, has_hidpp)] for Logitech hidraw nodes."""
    out = []
    for d in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            uev = open(f"{d}/device/uevent").read()
            desc = open(f"{d}/device/report_descriptor", "rb").read()
        except OSError:
            continue
        hid_id = next((l.split("=")[1] for l in uev.splitlines() if l.startswith("HID_ID=")), "")
        try:
            _, vid, pid = (int(x, 16) for x in hid_id.split(":"))
        except ValueError:
            continue
        if vid != 0x046D:
            continue
        # vendor usage page ff00 + report ids 0x10/0x11 => HID++ capable
        has = b"\x06\x00\xff" in desc and b"\x85\x10" in desc and b"\x85\x11" in desc
        out.append((f"/dev/{os.path.basename(d)}", vid, pid, has))
    return out


class Device:
    def __init__(self, path=None, index=None):
        if path is None:
            cands = [n for n in find_nodes() if n[3]]
            if not cands:
                raise HidppError("no Logitech HID++ hidraw node found")
            # prefer the receiver node (we address the mouse by index there)
            cands.sort(key=lambda n: n[2] != 0xC547)
            path = cands[0][0]
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self.pending = []  # frames that arrived while waiting for a reply
        self._fcache = {}
        self.index = index if index is not None else self._probe_index()

    def close(self):
        os.close(self.fd)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # -- raw transport ------------------------------------------------
    def write(self, data: bytes):
        os.write(self.fd, data)

    def read(self, timeout=0.5):
        r, _, _ = select.select([self.fd], [], [], timeout)
        return os.read(self.fd, 64) if r else None

    def _drain(self):
        """Move unread frames into self.pending (events), don't lose them."""
        while True:
            r = self.read(0)
            if not r:
                break
            self._keep(r)

    def _keep(self, r):
        self.pending.append(r)
        del self.pending[:-256]

    # -- HID++ 2.0 request/response ----------------------------------
    def request(self, feat_idx, func, params=b"", timeout=1.0, index=None):
        idx = self.index if index is None else index
        payload = bytes(params).ljust(16, b"\0")
        msg = bytes([LONG, idx, feat_idx, (func << 4) | SW_ID]) + payload
        self._drain()
        self.write(msg)
        end = time.time() + timeout
        while time.time() < end:
            r = self.read(max(0.0, end - time.time()))
            if not r:
                continue
            if r[0] not in (SHORT, LONG) or r[1] != idx:
                self._keep(r)
                continue
            if r[2] == 0xFF:  # HID++ 2.0 error
                raise HidppError(f"HID++ 2.0 error 0x{r[5]:02x} (feat {feat_idx} func {func})")
            if r[2] == 0x8F:  # HID++ 1.0 error
                raise HidppError(f"HID++ 1.0 error 0x{r[5]:02x}")
            if r[2] == feat_idx and r[3] == ((func << 4) | SW_ID):
                return r[4:]
            self._keep(r)
        raise HidppError("timeout")

    def _probe_index(self):
        # a sleeping mouse needs a moment (and a few pings) to wake up
        for attempt in range(3):
            for idx in (1, 2, 3, 4, 5, 6, 0xFF, 0):
                try:
                    self.index = idx
                    r = self.request(0x00, 1, b"\0\0\x5a", timeout=0.4 + 0.4 * attempt)
                    if r[2] == 0x5A:
                        return idx
                except HidppError:
                    continue
        raise HidppError("no HID++ 2.0 device answered (is the mouse awake? wiggle it)")

    # -- features -----------------------------------------------------
    def protocol(self):
        r = self.request(0x00, 1, b"\0\0\x5a")
        return r[0], r[1]

    def feature_index(self, fid):
        if fid not in self._fcache:
            r = self.request(0x00, 0, struct.pack(">H", fid))
            self._fcache[fid] = r[0] or None
        return self._fcache[fid]

    def call(self, fid, func, params=b""):
        i = self.feature_index(fid)
        if i is None:
            raise HidppError(f"device lacks feature 0x{fid:04X} ({FEATURES.get(fid, '?')})")
        return self.request(i, func, params)

    def feature_table(self):
        fs = self.feature_index(0x0001)
        n = self.request(fs, 0)[0]
        rows = []
        for i in range(1, n + 1):
            r = self.request(fs, 1, bytes([i]))
            fid, flags = struct.unpack(">HB", r[:3])
            rows.append((i, fid, flags, FEATURES.get(fid, "?")))
        return rows

    def name(self):
        n = self.call(0x0005, 0)[0]
        s = b""
        while len(s) < n:
            s += self.call(0x0005, 1, bytes([len(s)]))[:n - len(s)]
        return s.rstrip(b"\0").decode(errors="replace")

    def fw_versions(self):
        n = self.call(0x0003, 0)[0]
        out = []
        for i in range(n):
            r = self.call(0x0003, 1, bytes([i]))
            kind = r[0] & 0x0F
            nm = r[1:4].decode(errors="replace")
            out.append((kind, nm, f"{r[4]:02x}.{r[5]:02x}", f"build {struct.unpack('>H', r[6:8])[0]:04x}"))
        return out

    def battery(self):
        if self.feature_index(0x1004):
            r = self.call(0x1004, 1)
            st = {0: "discharging", 1: "recharging", 2: "charge-in-final", 3: "charge-complete",
                  4: "recharging-below-optimal", 5: "too-hot", 6: "error"}
            return {"percent": r[0], "level_flags": r[1], "status": st.get(r[2], r[2])}
        if self.feature_index(0x1000):
            r = self.call(0x1000, 0)
            return {"percent": r[0], "next_level": r[1], "status": r[2]}
        if self.feature_index(0x1001):
            r = self.call(0x1001, 0)
            return {"millivolts": struct.unpack(">H", r[:2])[0], "flags": r[2]}
        raise HidppError("no battery feature")

    # DPI (0x2201)
    def dpi_get(self, sensor=0):
        r = self.call(0x2201, 2, bytes([sensor]))
        return struct.unpack(">H", r[1:3])[0], struct.unpack(">H", r[3:5])[0]  # current, default

    def dpi_set(self, dpi, sensor=0):
        self.call(0x2201, 3, bytes([sensor]) + struct.pack(">H", dpi))

    def dpi_list(self, sensor=0):
        r = self.call(0x2201, 1, bytes([sensor]))
        vals = struct.unpack(">7H", r[1:15])
        out, i, step = [], 0, None
        while i < len(vals) and vals[i]:
            v = vals[i]
            if v >> 13 == 0b111:  # step marker: previous..next in steps
                step = v & 0x1FFF
                lo, hi = out[-1], vals[i + 1]
                out.extend(range(lo + step, hi + 1, step))
                i += 2
                continue
            out.append(v)
            i += 1
        return out

    # Report rate (0x8060), ms interval
    def rate_get(self):
        return self.call(0x8060, 1)[0]

    def rate_list(self):
        mask = self.call(0x8060, 0)[0]
        return [ms for ms in range(1, 9) if mask & (1 << (ms - 1))]

    def rate_set(self, ms):
        self.call(0x8060, 2, bytes([ms]))

    # Onboard profiles (0x8100) -- read-only
    def profiles_info(self):
        r = self.call(0x8100, 0)
        return {"memory_model": r[0], "profile_format": r[1], "macro_format": r[2],
                "profile_count": r[3], "profile_count_oob": r[4], "button_count": r[5],
                "sector_count": r[6], "sector_size": struct.unpack(">H", r[7:9])[0]}

    def profiles_mode(self):
        return self.call(0x8100, 2)[0]  # 1 onboard, 2 host

    def memory_read(self, sector, offset):
        return self.call(0x8100, 5, struct.pack(">HH", sector, offset))[:16]

    def dump_sector(self, sector, size):
        buf = b""
        for off in range(0, size, 16):
            o = min(off, size - 16)
            buf += self.memory_read(sector, o)[off - o:]
        return buf[:size]


# ---- onboard profile decoding (profile format 4, as in libratbag) ------------
HID_MOUSE_BUTTONS = ["Left click", "Right click", "Middle click", "Back", "Forward"]


def describe_button(b: bytes) -> str:
    """Human description of one 4-byte onboard button binding."""
    t = b[0]
    if t == 0x80 and b[1] == 0x01:  # HID mouse button bitmask
        mask = (b[2] << 8) | b[3]
        names = [HID_MOUSE_BUTTONS[i] if i < len(HID_MOUSE_BUTTONS) else f"Mouse button {i + 1}"
                 for i in range(16) if mask >> i & 1]
        return " + ".join(names) or "None"
    if t == 0x80 and b[1] == 0x02:
        return f"Keyboard key 0x{b[2]:02x}"
    if t == 0x80 and b[1] == 0x03:
        return "Media key"
    if t == 0x90:
        return "Special function"
    if t == 0x00:
        return "Macro"
    if t == 0xFF:
        return "Disabled"
    return f"Unknown (0x{t:02x})"


def _onboard_profile(self):
    """Read-only: active profile's DPI stages / buttons plus the profile directory."""
    info = self.profiles_info()
    size = info["sector_size"]
    active = struct.unpack(">H", self.call(0x8100, 4)[:2])[0]
    directory, raw = [], self.dump_sector(0, size)
    for i in range(0, size - 3, 4):
        e = raw[i:i + 4]
        if e[:2] == b"\xff\xff":
            break
        directory.append({"sector": struct.unpack(">H", e[:2])[0], "enabled": bool(e[2])})
    sec = self.dump_sector(active, size)
    stages = [struct.unpack("<H", sec[3 + 2 * i:5 + 2 * i])[0] for i in range(5)]
    stages = [v for v in stages if v not in (0, 0xFFFF)]
    default_idx = sec[1]
    buttons = [describe_button(sec[0x20 + 4 * i:0x24 + 4 * i]) for i in range(info["button_count"])]
    return {
        "mode": self.profiles_mode(),
        "stages": stages,
        "default_stage": stages[default_idx] if default_idx < len(stages) else None,
        "buttons": buttons,
        "profiles_total": info["profile_count"],
        "profiles_enabled": sum(1 for p in directory if p["enabled"]),
        "active_profile": next((i + 1 for i, p in enumerate(directory) if p["sector"] == active), None),
    }


Device.onboard_profile = _onboard_profile
