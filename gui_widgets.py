"""Cairo-drawn widgets for the PRO X app: icons, G logo, battery."""
import math
import os

import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402


def rrect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def rgba(cr, c, a=None):
    cr.set_source_rgba(c.red, c.green, c.blue, c.alpha if a is None else a)


# ---------------------------------------------------------------- G logo
def draw_g(cr, cx, cy, size, color):
    """Logitech G: left half-ring cut flat on the right + a hooked bar (measured
    off the reference: R = size/2, total width 1.9R)."""
    R = size / 2
    cr.save()
    cr.translate(cx + 0.05 * R, cy)
    cr.set_source_rgba(*color)
    # half ring, flat vertical cut at x = 0
    t = 0.49 * R
    cr.set_line_width(t)
    cr.set_line_cap(cairo.LINE_CAP_BUTT)
    cr.new_path()
    cr.arc_negative(0, 0, R - t / 2, math.radians(-90), math.radians(-270))
    cr.stroke()
    # bar + stem on the right
    cr.rectangle(0.02 * R, -0.14 * R, 0.88 * R, 0.33 * R)
    cr.fill()
    cr.rectangle(0.49 * R, -0.14 * R, 0.41 * R, 0.82 * R)
    cr.fill()
    cr.restore()


def draw_neutral_mark(cr, cx, cy, size, color):
    """The project's own mark: a sensor ring with a dot. Used unless the user opts in to the
    manufacturer's logo via assets/local/ (we don't ship trademarked artwork)."""
    r = size * 0.40
    cr.save()
    cr.set_source_rgba(*color)
    cr.set_line_width(size * 0.13)
    cr.new_sub_path()
    cr.arc(cx, cy, r, 0.35 * math.pi, 2.15 * math.pi)     # open ring, like a pointer cursor
    cr.stroke()
    cr.new_sub_path()
    cr.arc(cx + r * 0.05, cy + r * 0.05, size * 0.11, 0, 2 * math.pi)
    cr.fill()
    cr.restore()


class GLogo(Gtk.DrawingArea):
    """Sidebar mark. `branded=True` draws the Logitech G (only when the user opted in locally)."""

    def __init__(self, size=40, branded=False):
        super().__init__()
        self.branded = branded
        self.set_content_width(size)
        self.set_content_height(size)
        self.set_draw_func(self._draw)

    def _draw(self, a, cr, w, h):
        c = a.get_color()
        fn = draw_g if self.branded else draw_neutral_mark
        fn(cr, w / 2, h / 2, min(w, h), (c.red, c.green, c.blue, c.alpha))


# ---------------------------------------------------------------- nav icons
# 40x40 box, 1 unit = 1 px, drawn to match the reference's hand-cut icons.
def _icon_mouse(cr):
    cr.set_line_width(2.43)
    rrect(cr, 8, 4, 24, 32, 12)
    cr.stroke()
    cr.set_line_width(2.7)
    cr.move_to(20, 3.6)
    cr.line_to(20, 16.5)
    cr.stroke()


def _icon_buttons(cr):
    cr.set_line_width(2.34)
    for x, y in ((12.6, 12.6), (27.4, 12.6), (12.6, 27.4), (27.4, 27.4)):
        cr.new_sub_path()
        cr.arc(x, y, 4.6, 0, 2 * math.pi)
        cr.stroke()


def _icon_dpi(cr):
    cr.set_line_width(1.98)
    cr.new_sub_path()
    cr.arc(20, 20, 9.8, 0, 2 * math.pi)
    cr.stroke()
    cr.set_line_width(2.16)
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        cr.move_to(20 + dx * 7.6, 20 + dy * 7.6)
        cr.line_to(20 + dx * 15.6, 20 + dy * 15.6)
        cr.stroke()
    cr.set_line_width(1.35)
    cr.move_to(20, 17.2)
    cr.line_to(22.8, 20)
    cr.line_to(20, 22.8)
    cr.line_to(17.2, 20)
    cr.close_path()
    cr.stroke()


def _icon_battery(cr):
    cr.set_line_width(2.07)
    rrect(cr, 9.5, 7.6, 21, 28, 3.6)
    cr.stroke()
    rrect(cr, 16, 3.8, 8, 4.4, 1.4)
    cr.stroke()


def _icon_gear(cr):
    cr.set_line_width(2.07)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    pts = []
    for k in range(8):
        a = k * math.pi / 4
        for rad, da in ((11.4, -0.36), (14.6, -0.21), (14.6, 0.21), (11.4, 0.36)):
            pts.append((20 + rad * math.cos(a + da), 20 + rad * math.sin(a + da)))
    cr.move_to(*pts[0])
    for p in pts[1:]:
        cr.line_to(*p)
    cr.close_path()
    cr.stroke()
    cr.new_sub_path()
    cr.arc(20, 20, 3.3, 0, 2 * math.pi)
    cr.stroke()


def _icon_profiles(cr):
    """Stacked layers."""
    cr.set_line_width(2.1)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(20, 6.5)
    cr.line_to(33.5, 13.5)
    cr.line_to(20, 20.5)
    cr.line_to(6.5, 13.5)
    cr.close_path()
    cr.stroke()
    for y in (19.5, 25.5):
        cr.move_to(6.5, y)
        cr.line_to(20, y + 7)
        cr.line_to(33.5, y)
        cr.stroke()


def _icon_macros(cr):
    """Play button in a rounded square."""
    cr.set_line_width(2.1)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    rrect(cr, 6.5, 6.5, 27, 27, 7)
    cr.stroke()
    cr.move_to(17, 13.5)
    cr.line_to(27, 20)
    cr.line_to(17, 26.5)
    cr.close_path()
    cr.stroke()


def _icon_scripts(cr):
    """</>"""
    cr.set_line_width(2.2)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(14.5, 11.5)
    cr.line_to(6, 20)
    cr.line_to(14.5, 28.5)
    cr.stroke()
    cr.move_to(25.5, 11.5)
    cr.line_to(34, 20)
    cr.line_to(25.5, 28.5)
    cr.stroke()
    cr.move_to(22.5, 9)
    cr.line_to(17.5, 31)
    cr.stroke()


ICONS = {"mouse": _icon_mouse, "buttons": _icon_buttons, "dpi": _icon_dpi,
         "battery": _icon_battery, "settings": _icon_gear,
         "profiles": _icon_profiles, "macros": _icon_macros, "scripts": _icon_scripts}


class NavIcon(Gtk.DrawingArea):
    """40x40 stroke icon that follows the CSS `color` of its widget."""

    def __init__(self, kind):
        super().__init__()
        self.kind = kind
        self.set_content_width(30)
        self.set_content_height(30)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.add_css_class("nav-icon")
        self.set_draw_func(self._draw)

    def _draw(self, a, cr, w, h):
        cr.scale(w / 40, h / 40)  # icons are authored on a 40-unit grid
        rgba(cr, a.get_color())
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        ICONS[self.kind](cr)


# ---------------------------------------------------------------- battery
class BatteryIcon(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.percent = None            # unknown until the mouse answers (shown neutral, not red)
        self.set_content_width(30)
        self.set_content_height(15)
        self.set_valign(Gtk.Align.CENTER)
        self.set_draw_func(self._draw)

    def set_percent(self, p):
        self.percent = max(0, min(100, p))
        self.queue_draw()

    def _color(self):
        if self.percent is None:
            return (0.43, 0.43, 0.46)
        if self.percent <= 15:
            return (0.95, 0.30, 0.30)
        if self.percent <= 30:
            return (0.96, 0.72, 0.25)
        return (0.373, 0.965, 0.518)  # #5ff684

    def _draw(self, a, cr, w, h):
        cr.scale(w / 40, h / 20)  # authored on a 40x20 box
        col = self._color()
        x, y, bw, bh = 2, 2.5, 32, 15
        cr.set_source_rgba(*col, 1)
        cr.set_line_width(1.8)
        rrect(cr, x, y, bw, bh, 3.5)
        cr.stroke()
        cr.rectangle(x + bw + 1.5, y + 4.5, 2.6, 6)
        cr.fill()
        iw = (bw - 5) * (self.percent or 0) / 100
        if iw > 0:
            rrect(cr, x + 2.5, y + 2.5, iw, bh - 5, 1.8)
            cr.fill()


# ---------------------------------------------------------------- mouse photo
def local_asset_dir(assets):
    """assets/local/ if it holds the optional product photos (gitignored, never shipped), else None.
    Set PXMOUSE_NO_LOCAL_ASSETS=1 to ignore them (used for README screenshots)."""
    if os.environ.get("PXMOUSE_NO_LOCAL_ASSETS"):
        return None
    d = assets / "local"
    return d if (d / "mouse-364.png").is_file() and (d / "mouse-728.png").is_file() else None


def branded_mark_enabled(assets):
    return not os.environ.get("PXMOUSE_NO_LOCAL_ASSETS") and (assets / "local" / "use-logitech-mark").exists()


def draw_mouse_silhouette(cr, w, h):
    """Generic top-down mouse outline: no manufacturer details, so it is safe to ship."""
    sx = sy = 0.75
    cr.save()
    cr.translate(w / 2, 0)
    cr.scale(sx * 0.98, sy * 0.99)
    cr.move_to(0, 0)
    cr.curve_to(60, 0, 108, 20, 116, 78)
    cr.curve_to(121, 122, 121, 190, 118, 252)
    cr.curve_to(115, 310, 124, 352, 124, 398)
    cr.curve_to(124, 452, 86, 485, 0, 485)
    cr.curve_to(-86, 485, -124, 452, -124, 398)
    cr.curve_to(-124, 352, -115, 310, -118, 252)
    cr.curve_to(-121, 190, -121, 122, -116, 78)
    cr.curve_to(-108, 20, -60, 0, 0, 0)
    cr.close_path()
    g = cairo.LinearGradient(-124, 0, 124, 0)
    g.add_color_stop_rgb(0, 0.15, 0.155, 0.17)
    g.add_color_stop_rgb(0.2, 0.085, 0.09, 0.10)
    g.add_color_stop_rgb(0.5, 0.07, 0.075, 0.085)
    g.add_color_stop_rgb(0.8, 0.085, 0.09, 0.10)
    g.add_color_stop_rgb(1, 0.15, 0.155, 0.17)
    cr.set_source(g)
    cr.fill_preserve()
    cr.set_source_rgba(1, 1, 1, 0.16)
    cr.set_line_width(1.6)
    cr.stroke()
    cr.set_source_rgba(0, 0, 0, 0.9)             # button seams
    cr.set_line_width(2.6)
    cr.move_to(0, 6)
    cr.line_to(0, 214)
    cr.stroke()
    for sgn in (-1, 1):
        cr.move_to(sgn * 116, 96)
        cr.curve_to(sgn * 113, 150, sgn * 104, 200, sgn * 78, 208)
        cr.curve_to(sgn * 50, 216, sgn * 20, 216, 0, 216)
        cr.stroke()
    cr.set_source_rgba(1, 1, 1, 0.22)            # scroll wheel
    rrect(cr, -11, 60, 22, 70, 8)
    cr.fill()
    cr.restore()


class MouseImage(Gtk.DrawingArea):
    """Fixed-size product photo, drawn from pre-scaled 1x/2x PNGs so it is crisp
    and can never grow past its box (Gtk.Picture would)."""
    W, H = 184, 364

    def __init__(self, assets):
        super().__init__()
        self._assets = assets
        self._surf = {}
        self._has_photo = local_asset_dir(assets) is not None
        self.set_content_width(self.W)
        self.set_content_height(self.H)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.START)
        self.set_draw_func(self._draw)

    def _surface(self, sf):
        name = "mouse-728.png" if sf >= 2 else "mouse-364.png"
        if name not in self._surf:
            self._surf[name] = cairo.ImageSurface.create_from_png(str(local_asset_dir(self._assets) / name))
        return self._surf[name], (2 if sf >= 2 else 1)

    def _draw(self, a, cr, w, h):
        if not self._has_photo:
            return draw_mouse_silhouette(cr, w, h)
        surf, k = self._surface(self.get_scale_factor())
        cr.scale(1 / k, 1 / k)
        cr.set_source_surface(surf, ((w * k) - surf.get_width()) / 2, 0)
        cr.paint()
