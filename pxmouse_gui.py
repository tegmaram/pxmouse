#!/usr/bin/env python3
"""PRO X -- native GTK4/Wayland control panel for the Logitech PRO X Superlight.

Talks HID++ 2.0 straight to /dev/hidraw (see hidpp.py). Design follows the
supplied mock-up (reference 1672x941) at 75% scale; the UI only offers features the
connected mouse reports.
"""
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from gui_widgets import BatteryIcon, GLogo, MouseImage, NavIcon, branded_mark_enabled  # noqa: E402
from hidpp import FEATURES, Device, HidppError  # noqa: E402
from gui_buttons import ButtonsPage  # noqa: E402
from gui_common import EXTRA_CSS, Toast, lbl as _lbl  # noqa: E402
from gui_ctx import AppCtx  # noqa: E402
from gui_engine import EngineSection  # noqa: E402
from gui_macros import MacrosPage  # noqa: E402
from gui_profiles import ProfilesPage  # noqa: E402
from gui_scripts import ScriptsPage  # noqa: E402

APP_ID = os.environ.get("PXMOUSE_APP_ID", "io.github.gianlz.pxmouse")   # tests use their own id
ASSETS = Path(__file__).resolve().parent / "assets"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "pxmouse" / "config.json"
DPI_PRESETS = [400, 800, 1600, 3200, 6400]
RATES = [125, 250, 500, 1000]
BATTERY_FEATURES = (0x1004, 0x1000, 0x1001)
# Friendly names for the features this app understands (everything else is shown as a bare id).
FEATURE_LABELS = {
    0x0001: "Feature set", 0x0003: "Firmware version", 0x0005: "Device name",
    0x1D4B: "Wireless status", 0x1004: "Battery", 0x8100: "Onboard profiles",
    0x8110: "Button events", 0x8060: "Report rate", 0x2201: "Adjustable DPI",
    0x1802: "Device reset", 0x1806: "Config change", 0x18A1: "LED control",
    0x1E00: "Hidden-features gate",
}
# Things people expect from a gaming mouse, shown on Settings only when the mouse lacks them.
ABSENT_CHECKS = [
    ((0x1B04,), "Host-side button remapping"),
    ((0x8070, 0x8071), "RGB lighting"),
    ((0x1814, 0x1815), "Multi-host switching"),
    ((0x8061,), "Extended report rate (up to 8 kHz)"),
]
CURVE = 2.52  # slider position -> dpi exponent (gives the mock-up's 800 @ 24 %)

# --------------------------------------------------------------------- CSS
CSS = """
* { outline: none; }
window.prox {
  background-color: #101114;
  color: #ffffff;
  font-family: "Adwaita Sans", "Inter", "Noto Sans", sans-serif;
}
.nav {
  background: none; border: none; box-shadow: none; padding: 0;
  border-radius: 12px; min-height: 52px; min-width: 184px;
  color: #a0a0a4; font-size: 15px; font-weight: 400;
}
.nav:hover { background: rgba(255,255,255,0.03); }
.nav.active { background: #1a1b1d; color: #ffffff; }
.nav label { color: inherit; }
.nav-icon { color: #aeadb1; }
.nav.active .nav-icon { color: #ffffff; }
.brand { color: #ffffff; }

.eyebrow { font-size: 12px; letter-spacing: 3px; color: #7d7e81; font-weight: 400; }
.title { font-size: 28px; font-weight: 400; color: #ffffff; }
.batt-pct { font-size: 15px; font-weight: 400; color: #ffffff; }
.status { font-size: 12px; letter-spacing: 2px; color: #696a6c; }

.card { background: #141517; border-radius: 16px; border: none; }
.card-title { font-size: 16px; font-weight: 400; color: #ffffff; }

button.chip {
  background: #141517; border: 1px solid #1c1d20;
  border-radius: 10px; box-shadow: none;
  min-height: 46px; padding: 0;
  color: #a8abab; font-size: 13px; font-weight: 400;
}
button.chip label { color: inherit; }
button.chip:hover { background: #191a1c; }
button.chip:disabled { opacity: 0.35; }
button.chip.selected {
  background: #191e26; border: 1px solid #3b96e0;
  box-shadow: inset 0 0 0 1px rgba(59,150,224,0.55);
  color: #ffffff;
}

scale.dpi { min-height: 24px; padding: 0; }
scale.dpi trough { min-height: 4px; background: #202123; border-radius: 2px; border: none; }
scale.dpi highlight { background: #4191f2; border-radius: 2px; border: none; min-height: 4px; }
scale.dpi slider {
  min-width: 16px; min-height: 16px; margin: -6px; padding: 0;
  background: #fcfcfe; border: none; border-radius: 50%; box-shadow: none;
}
scale.dpi slider:hover { background: #ffffff; }
.dpi-val { font-size: 13px; color: #a2a0a3; }


.big { font-size: 48px; font-weight: 400; color: #ffffff; }
.sub { font-size: 14px; color: #a2a0a3; }
.kv-k { font-size: 13px; color: #7d7e81; }
.kv-v { font-size: 14px; color: #ffffff; }
.empty { font-size: 14px; color: #7d7e81; }
"""


# ----------------------------------------------------------------- backend
class Backend(threading.Thread):
    """Owns the hidraw device. UI -> backend via submit(), backend -> UI via on_state."""

    def __init__(self, on_state):
        super().__init__(daemon=True)
        self.on_state = on_state
        self.q = queue.Queue()
        self.caps = set()
        self.s = {"connected": False, "name": "", "battery": None, "status": None,
                  "dpi": None, "dpi_default": None, "dpi_range": (100, 25600),
                  "rate_hz": None, "rates": [], "fw": [], "protocol": "", "node": "",
                  "features": [], "stages": [], "default_stage": None, "buttons": [],
                  "onboard_mode": None, "profiles_total": None, "profiles_enabled": None,
                  "active_profile": None}

    def has(self, *fids):
        return any(f in self.caps for f in fids)

    def submit(self, *cmd):
        self.q.put(cmd)

    def emit(self, **kw):
        self.s.update(kw)
        GLib.idle_add(self.on_state, dict(self.s))

    # -- lifecycle
    def run(self):
        while True:
            d = None
            try:
                d = self._open()
                self._session(d)
            except (HidppError, OSError) as e:
                print("backend:", e, file=sys.stderr)
            finally:
                if d:
                    d.close()
            self.emit(connected=False)
            time.sleep(2)

    def _open(self):
        d = Device(index=1)
        for _ in range(3):
            try:
                d.protocol()
                return d
            except HidppError:
                time.sleep(0.3)
        try:
            d.index = d._probe_index()
            return d
        except HidppError:
            d.close()
            raise

    def _load_static(self, d):
        mj, mn = d.protocol()
        self.caps = {fid for _i, fid, _fl, _nm in d.feature_table()}
        kw = {}
        if self.has(0x2201):
            lst = d.dpi_list()
            kw["dpi_range"] = (lst[0], lst[-1])
        kw["rates"] = [1000 // m for m in d.rate_list()] if self.has(0x8060) else []
        if self.has(0x8100):
            try:
                p = d.onboard_profile()
                kw.update(stages=p["stages"], default_stage=p["default_stage"], buttons=p["buttons"],
                          onboard_mode=p["mode"], profiles_total=p["profiles_total"],
                          profiles_enabled=p["profiles_enabled"], active_profile=p["active_profile"])
            except HidppError as e:
                print("backend: onboard profile unreadable:", e, file=sys.stderr)
        self.emit(connected=True, protocol=f"HID++ {mj}.{mn}", node=d.path, name=d.name(),
                  fw=d.fw_versions(), features=sorted(self.caps), **kw)
        self._poll_all(d)

    def _poll_battery(self, d):
        if not self.has(*BATTERY_FEATURES):
            return
        b = d.battery()
        self.emit(battery=b.get("percent"), status=b.get("status"))

    def _poll_live(self, d):
        if self.has(0x2201):
            cur, dflt = d.dpi_get()
            self.emit(dpi=cur, dpi_default=dflt)
        if self.has(0x8060):
            self.emit(rate_hz=1000 // d.rate_get())

    def _poll_all(self, d):
        self._poll_battery(d)
        self._poll_live(d)

    def _session(self, d):
        self._load_static(d)
        fails, t_live, t_batt = 0, time.time() + 4, time.time() + 30
        fi_batt, fi_dpi = d.feature_index(0x1004), d.feature_index(0x2201)
        while True:
            try:
                try:
                    cmd = self.q.get(timeout=0.2)
                except queue.Empty:
                    cmd = None
                if cmd:
                    self._run_cmd(d, cmd)
                while True:  # live events
                    r = d.read(0)
                    if not r:
                        break
                    d.pending.append(r)
                for r in d.pending:
                    if r[0] in (0x10, 0x11) and r[1] == d.index and (r[3] & 0xF) == 0:
                        if r[2] == fi_batt:
                            t_batt = 0
                        elif r[2] == fi_dpi:
                            t_live = 0
                    elif r[0] == 0x10 and r[2] in (0x40, 0x41):  # receiver link notifications
                        t_live = t_batt = 0
                d.pending.clear()
                now = time.time()
                if now >= t_batt:
                    self._poll_battery(d)
                    t_batt = now + 30
                if now >= t_live:
                    self._poll_live(d)
                    t_live = now + 4
                if fails:
                    fails = 0
                    self.emit(connected=True)
            except HidppError as e:  # timeout / error -> mouse asleep or away
                fails += 1
                if fails == 2:
                    self.emit(connected=False)
                if fails >= 2:
                    time.sleep(1.5)
                    try:
                        d.protocol()
                        self._load_static(d)
                        fails = 0
                    except HidppError:
                        pass

    def _run_cmd(self, d, cmd):
        kind = cmd[0]
        try:
            if kind == "dpi" and self.has(0x2201):
                d.dpi_set(int(cmd[1]))
                self.emit(dpi=d.dpi_get()[0])
            elif kind == "rate" and self.has(0x8060):
                d.rate_set(1000 // int(cmd[1]))
                self.emit(rate_hz=1000 // d.rate_get())
        except HidppError as e:
            print(f"backend: {kind} failed: {e}", file=sys.stderr)


# --------------------------------------------------------------------- UI
def label(text, css, xalign=0.0, **kw):
    l = Gtk.Label(label=text, xalign=xalign, **kw)
    l.add_css_class(css)
    return l


def card(title, height, top=24):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.add_css_class("card")
    box.set_size_request(-1, height)
    t = label(title, "card-title")
    t.set_size_request(-1, 24)
    t.set_margin_top(top)
    t.set_margin_start(24)
    box.append(t)
    return box


class ProXWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="PRO X")
        self.add_css_class("prox")
        self.set_decorated(False)
        self.set_default_size(1248, 704)
        self._updating = False
        self._dpi_timer = 0
        self.cfg = self._load_cfg()
        self.state = {}
        self.range = (100, 25600)

        self.ctx = AppCtx()
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        overlay = Gtk.Overlay()
        overlay.set_child(root)
        self.toast = Toast()
        overlay.add_overlay(self.toast)
        self.set_child(overlay)
        self.ctx.on_toast.append(self.toast.show_text)
        root.append(self._build_sidebar())

        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        root.append(self.stack)
        self.stack.add_named(self._page_device(), "Device")
        self.profiles_page = ProfilesPage(self.ctx, self)
        self.buttons_page = ButtonsPage(self.ctx, self)
        self.macros_page = MacrosPage(self.ctx, self)
        self.scripts_page = ScriptsPage(self.ctx, self)
        self.stack.add_named(self.profiles_page.widget, "Profiles")
        self.stack.add_named(self.buttons_page.widget, "Buttons")
        self.stack.add_named(self.macros_page.widget, "Macros")
        self.stack.add_named(self.scripts_page.widget, "Scripts")
        self.stack.add_named(self._page_dpi(), "DPI")
        self.stack.add_named(self._page_battery(), "Battery")
        self.stack.add_named(self._page_settings(), "Settings")
        self._select(os.environ.get("PXMOUSE_PAGE", "Device"))

        keys = Gtk.ShortcutController()
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>q"),
                                           Gtk.CallbackAction.new(lambda *_: self.close() or True)))
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("Escape"),
                                           Gtk.CallbackAction.new(self._escape)))
        self.add_controller(keys)

    def _escape(self, *_):
        """Esc closes the app, except while typing in a field or the Lua editor."""
        f = self.get_focus()
        if isinstance(f, (Gtk.Editable, Gtk.TextView)):
            return False
        self.close()
        return True

    # -- config
    def _load_cfg(self):
        try:
            return json.loads(CONFIG.read_text())
        except (OSError, ValueError):
            return {}

    def _save_cfg(self):
        try:
            CONFIG.parent.mkdir(parents=True, exist_ok=True)
            CONFIG.write_text(json.dumps(self.cfg))
        except OSError:
            pass

    # -- sidebar
    def _build_sidebar(self):
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        side.set_size_request(236, -1)
        logo = GLogo(30, branded=branded_mark_enabled(ASSETS))
        logo.add_css_class("brand")
        logo.set_halign(Gtk.Align.START)
        logo.set_margin_start(72)
        logo.set_margin_top(84)
        logo.set_margin_bottom(36)
        side.append(logo)
        self.nav = {}
        for i, (name, icon) in enumerate((("Device", "mouse"), ("Profiles", "profiles"), ("Buttons", "buttons"),
                                           ("Macros", "macros"), ("Scripts", "scripts"), ("DPI", "dpi"),
                                           ("Battery", "battery"), ("Settings", "settings"))):
            btn = Gtk.Button()
            btn.add_css_class("nav")
            btn.set_margin_start(52)
            btn.set_margin_top(0 if i == 0 else 4)
            btn.set_size_request(184, 52)
            btn.set_halign(Gtk.Align.START)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            row.set_margin_start(18)
            row.append(NavIcon(icon))
            row.append(Gtk.Label(label=name))
            btn.set_child(row)
            btn.connect("clicked", lambda _b, n=name: self._select(n))
            btn.set_cursor(Gdk.Cursor.new_from_name("pointer"))
            side.append(btn)
            self.nav[name] = btn
        side.append(Gtk.Box(vexpand=True))
        self.side_dot = Gtk.Box()
        self.side_dot.add_css_class("dot")
        self.side_dot.set_valign(Gtk.Align.CENTER)
        self.side_name = _lbl("", "sidebar-status strong")
        self.side_sub = _lbl("", "sidebar-status")
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.append(self.side_name)
        text.append(self.side_sub)
        status = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        status.set_margin_start(70)
        status.set_margin_bottom(28)
        status.append(self.side_dot)
        status.append(text)
        side.append(status)
        self.ctx.on_status.append(self._update_side_status)
        self._update_side_status(self.ctx.status)
        return side

    def _update_side_status(self, st):
        for c in ("on", "warn"):
            self.side_dot.remove_css_class(c)
        if self.ctx.engine_up:
            self.side_dot.add_css_class("on")
            self.side_name.set_label(st.get("profile_name") or "Engine running")
            self.side_sub.set_label("Software remap active" if st.get("grabbed") else "Native input")
        else:
            self.side_dot.add_css_class("warn")
            self.side_name.set_label("Engine off")
            self.side_sub.set_label("Profiles & macros paused")

    def _select(self, name):
        self.stack.set_visible_child_name(name)
        for n, b in self.nav.items():
            (b.add_css_class if n == name else b.remove_css_class)("active")

    # -- device page
    def _page_device(self):
        page = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)

        # centre column
        centre = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        centre.set_margin_start(96)
        centre.set_margin_end(28)
        eyebrow = label("LOGITECH G", "eyebrow")
        eyebrow.set_size_request(-1, 16)
        eyebrow.set_margin_top(104)
        self.title = label("PRO X SUPERLIGHT", "title")
        self.title.set_size_request(-1, 36)
        self.title.set_margin_top(4)
        centre.append(eyebrow)
        centre.append(self.title)
        art = MouseImage(ASSETS)  # 364 px tall; photo from assets/local/ if present, else a silhouette
        art.set_margin_top(40)
        centre.append(art)
        brow = self.brow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, halign=Gtk.Align.CENTER)
        brow.set_margin_top(28)
        brow.set_size_request(-1, 24)
        self.batt_icon = BatteryIcon()
        self.batt_pct = label("--%", "batt-pct")
        brow.append(self.batt_icon)
        brow.append(self.batt_pct)
        centre.append(brow)
        self.conn = label("Connected", "status", xalign=0.5)
        self.conn.set_size_request(-1, 16)
        self.conn.set_margin_top(12)
        centre.append(self.conn)
        page.append(centre)

        # right column
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        right.set_size_request(416, -1)
        right.set_hexpand(False)
        right.set_halign(Gtk.Align.END)
        right.set_margin_end(56)
        right.set_margin_top(120)
        right.set_valign(Gtk.Align.START)

        self.c1 = card("DPI", 180)
        self.dpi_row = self._chip_row(top=16)
        self.c1.append(self.dpi_row)
        self._fill_chips(self.dpi_row, "dpi_chips", self.cfg.get("stages") or DPI_PRESETS, self._set_dpi)
        srow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        srow.set_margin_start(24)
        srow.set_margin_end(24)
        srow.set_margin_top(20)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.001)
        self.scale.add_css_class("dpi")
        self.scale.set_draw_value(False)
        self.scale.set_hexpand(True)
        self.scale.set_value(self._dpi_to_pos(800))
        self.scale.connect("value-changed", self._on_scale)
        self.dpi_val = label("800", "dpi-val", xalign=1.0)
        self.dpi_val.set_size_request(60, -1)
        srow.append(self.scale)
        srow.append(self.dpi_val)
        self.c1.append(srow)
        right.append(self.c1)

        self.c2 = card("Polling Rate", 136)
        self.rate_row = self._chip_row(top=16)
        self.c2.append(self.rate_row)
        self._fill_chips(self.rate_row, "rate_chips", self.cfg.get("rates") or RATES, self._set_rate)
        self.c2.set_margin_top(16)
        right.append(self.c2)
        page.append(right)
        return page

    def _chip_row(self, top):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
        row.set_margin_start(24)
        row.set_margin_end(24)
        row.set_margin_top(top)
        return row

    def _fill_chips(self, row, attr, values, cb):
        """(Re)build a chip row from the values the mouse really offers."""
        values = list(values)
        if getattr(self, "_chip_values", {}).get(attr) == values:
            return
        self._chip_values = {**getattr(self, "_chip_values", {}), attr: values}
        child = row.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            row.remove(child)
            child = nxt
        chips = {}
        for v in values:
            b = Gtk.Button(label=str(v))
            b.add_css_class("chip")
            b.set_cursor(Gdk.Cursor.new_from_name("pointer"))
            b.connect("clicked", lambda _b, v=v: cb(v))
            row.append(b)
            chips[v] = b
        setattr(self, attr, chips)

    # -- secondary pages
    def _info_page(self, title):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.set_margin_start(96)
        page.set_margin_top(56)
        page.set_margin_end(56)
        page.append(label(title.upper(), "eyebrow"))
        return page

    def _kv_row(self, key, value="--"):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        row.set_margin_top(12)
        k = label(key, "kv-k")
        k.set_size_request(136, -1)
        v = label(value, "kv-v")
        v.set_wrap(True)
        v.set_hexpand(True)
        row.append(k)
        row.append(v)
        return row, v

    def _kv(self, parent, key):
        row, v = self._kv_row(key)
        parent.append(row)
        return v

    @staticmethod
    def _clear(box):
        child = box.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            box.remove(child)
            child = nxt

    def _page_dpi(self):
        p = self._info_page("DPI")
        self.dpi_big = label("--", "big")
        self.dpi_big.set_margin_top(8)
        p.append(self.dpi_big)
        p.append(label("dots per inch, live from the sensor", "sub"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_margin_top(24)
        self.kv_dpi_stages = self._kv(box, "Profile stages")
        self.kv_dpi_pdefault = self._kv(box, "Profile default")
        self.kv_dpi_default = self._kv(box, "Sensor default")
        self.kv_dpi_range = self._kv(box, "Sensor range")
        p.append(box)
        return p

    def _page_battery(self):
        p = self._info_page("Battery")
        self.batt_big = label("--%", "big")
        self.batt_big.set_margin_top(8)
        p.append(self.batt_big)
        self.batt_sub = label("", "sub")
        p.append(self.batt_sub)
        return p

    def _page_settings(self):
        p = self._info_page("Settings")
        p.append(label("About this device", "title"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_margin_top(16)
        self.kv_name = self._kv(box, "Name")
        self.kv_proto = self._kv(box, "Protocol")
        self.kv_fw = self._kv(box, "Firmware")
        self.kv_node = self._kv(box, "Interface")
        self.kv_mode = self._kv(box, "Storage")
        self.kv_profiles = self._kv(box, "Profiles")
        p.append(box)
        p.append(EngineSection(self.ctx, self))
        h = label("Features on this mouse", "kv-k")
        h.set_margin_top(28)
        p.append(h)
        self.feat_grid = Gtk.Grid(column_spacing=24, row_spacing=6)
        self.feat_grid.set_margin_top(10)
        p.append(self.feat_grid)
        self.feat_internal = label("", "kv-k")
        self.feat_internal.set_wrap(True)
        self.feat_internal.set_margin_top(10)
        p.append(self.feat_internal)
        h2 = label("Not on this mouse", "kv-k")
        h2.set_margin_top(24)
        p.append(h2)
        self.feat_absent = label("", "kv-v")
        self.feat_absent.set_wrap(True)
        self.feat_absent.set_margin_top(6)
        p.append(self.feat_absent)
        p.set_margin_bottom(32)
        sw = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_child(p)
        return sw

    # -- DPI mapping (power curve gives the mock-up slider feel)
    def _pos_to_dpi(self, pos):
        lo, hi = self.range
        v = lo + (hi - lo) * (pos ** CURVE)
        return int(max(lo, min(hi, round(v / 50) * 50)))

    def _dpi_to_pos(self, dpi):
        lo, hi = self.range
        t = max(0.0, min(1.0, (dpi - lo) / (hi - lo)))
        return t ** (1 / CURVE)

    # -- user actions
    def _on_scale(self, scale):
        if self._updating:
            return
        dpi = self._pos_to_dpi(scale.get_value())
        self.dpi_val.set_label(str(dpi))
        self._mark(self.dpi_chips, dpi)
        if self._dpi_timer:
            GLib.source_remove(self._dpi_timer)
        self._dpi_timer = GLib.timeout_add(180, self._flush_dpi, dpi)

    def _flush_dpi(self, dpi):
        self._dpi_timer = 0
        self.backend.submit("dpi", dpi)
        return False

    def _set_dpi(self, dpi):
        self._apply_dpi(dpi)
        self.backend.submit("dpi", dpi)

    def _set_rate(self, hz):
        self._mark(self.rate_chips, hz)
        self.backend.submit("rate", hz)

    # -- state -> widgets
    def _mark(self, chips, value):
        for v, b in chips.items():
            (b.add_css_class if v == value else b.remove_css_class)("selected")

    def _apply_dpi(self, dpi):
        self._updating = True
        self.scale.set_value(self._dpi_to_pos(dpi))
        self._updating = False
        self.dpi_val.set_label(str(dpi))
        self._mark(self.dpi_chips, dpi)

    def _apply_caps(self, feats, s):
        """Show only what this mouse really supports. Unknown (not connected yet,
        nothing cached) means show everything rather than hide on a guess."""
        known = bool(feats)

        def has(*ids):
            return (not known) or any(i in feats for i in ids)

        self.c1.set_visible(has(0x2201))
        self.c2.set_visible(has(0x8060))
        self.brow.set_visible(has(*BATTERY_FEATURES))
        show = {"Device": True, "Profiles": True, "Buttons": True, "Macros": True, "Scripts": True,
                "DPI": has(0x2201), "Battery": has(*BATTERY_FEATURES), "Settings": True}
        for n, b in self.nav.items():
            b.set_visible(show[n])
        if not show.get(self.stack.get_visible_child_name(), True):
            self._select("Device")

    def apply_state(self, s):
        self.state = s
        feats = set(s.get("features") or []) or set(self.cfg.get("features") or [])
        self._apply_caps(feats, s)
        if s.get("features") and (self.cfg.get("features") != s["features"]):
            self.cfg["features"] = s["features"]
            self._save_cfg()
        if s.get("dpi_range"):
            self.range = tuple(s["dpi_range"])
        lo, hi = self.range
        name = s.get("name") or ""
        if name:
            self.title.set_label("PRO X SUPERLIGHT" if name == "PRO X Wireless" else name.upper())
        pct = s.get("battery")
        if pct is not None:
            self.batt_icon.set_percent(pct)
            self.batt_pct.set_label(f"{pct}%")
            self.batt_big.set_label(f"{pct}%")
            self.batt_sub.set_label(f"{s.get('status') or ''}")
        self.conn.set_label("Connected" if s.get("connected") else "Waiting for mouse")

        # DPI: chips are the profile's real stages, clipped to what the sensor accepts
        stages = [v for v in (s.get("stages") or []) if lo <= v <= hi]
        if stages:
            self._fill_chips(self.dpi_row, "dpi_chips", stages, self._set_dpi)
            if self.cfg.get("stages") != stages:
                self.cfg["stages"] = stages
                self._save_cfg()
        if s.get("dpi") and not self._dpi_timer:
            self._apply_dpi(s["dpi"])
            self.dpi_big.set_label(str(s["dpi"]))
        self.kv_dpi_stages.set_label(" · ".join(map(str, stages)) or "--")
        self.kv_dpi_pdefault.set_label(f"{s['default_stage']} DPI" if s.get("default_stage") else "--")
        self.kv_dpi_default.set_label(f"{s['dpi_default']} DPI" if s.get("dpi_default") else "--")
        self.kv_dpi_range.set_label(f"{lo} to {hi} DPI")

        # Polling: only the rates the mouse reports
        rates = sorted(s.get("rates") or [])
        if rates:
            self._fill_chips(self.rate_row, "rate_chips", rates, self._set_rate)
            if self.cfg.get("rates") != rates:
                self.cfg["rates"] = rates
                self._save_cfg()
        if s.get("rate_hz"):
            self._mark(self.rate_chips, s["rate_hz"])

        # Buttons page shows each button's hardware binding next to its software assignment
        prof = s.get("active_profile")
        if s.get("buttons") != getattr(self, "_btns_seen", None):
            self._btns_seen = s.get("buttons")
            self.buttons_page.refresh()

        # Settings: identity + the feature table, filtered to what exists
        self.kv_name.set_label(name or "--")
        self.kv_proto.set_label(s.get("protocol") or "--")
        fw = s.get("fw") or []
        self.kv_fw.set_label(", ".join(f"{(n or 'fw').strip()} {v}" for _k, n, v, _b in fw if v != "00.00") or "--")
        self.kv_node.set_label(s.get("node") or "--")
        self.kv_mode.set_label({1: "Onboard (settings live in the mouse)", 2: "Host-controlled"}.get(s.get("onboard_mode"), "--"))
        tot, en = s.get("profiles_total"), s.get("profiles_enabled")
        self.kv_profiles.set_label(f"{en} of {tot} enabled, profile {prof} active" if tot and prof else "--")
        fl = sorted(feats)
        if getattr(self, "_feat_key", None) != fl:
            self._feat_key = fl
            self._clear(self.feat_grid)
            named = [(f, FEATURE_LABELS[f]) for f in fl if f in FEATURE_LABELS]
            half = (len(named) + 1) // 2
            for i, (f, nm) in enumerate(named):
                cell = label(f"{nm}  0x{f:04X}", "kv-v")
                self.feat_grid.attach(cell, i // half, i % half, 1, 1)
            other = [f"0x{f:04X}" for f in fl if f not in FEATURE_LABELS]
            self.feat_internal.set_label(f"+ {len(other)} internal features: " + ", ".join(other) if other else "")
            miss = [nm for ids, nm in ABSENT_CHECKS if fl and not any(i in fl for i in ids)]
            if fl:
                miss.append("Sleep timer (no register identified)")
            self.feat_absent.set_label(", ".join(miss) if miss else "--")
        return False


class ProXApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_startup(self):
        Gtk.Application.do_startup(self)
        prov = Gtk.CssProvider()
        prov.load_from_string(CSS + EXTRA_CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)  # beat ~/.config/gtk-4.0/gtk.css

    def do_activate(self):
        win = self.props.active_window or ProXWindow(self)
        if not hasattr(win, "backend"):
            win.backend = Backend(win.apply_state)
            win.backend.start()
        out = os.environ.get("PXMOUSE_SNAPSHOT")
        if out:
            win.set_resizable(False)          # fixed size => the compositor gives exactly 1248x704
        win.present()
        if out:           # render the window to a PNG and quit (used by tools/screenshots.py)
            GLib.timeout_add(int(os.environ.get("PXMOUSE_SNAPSHOT_DELAY", "3500")), self._snapshot, win, out)

    def _snapshot(self, win, path):
        w, h = win.get_width(), win.get_height()
        snap = Gtk.Snapshot()
        Gtk.WidgetPaintable.new(win).snapshot(snap, w, h)
        node = snap.to_node()
        tex = win.get_native().get_renderer().render_texture(node, None)
        tex.save_to_png(path)
        self.quit()
        return False


if __name__ == "__main__":
    sys.exit(ProXApp().run(sys.argv))
