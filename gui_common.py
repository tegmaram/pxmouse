"""Shared widgets + styles for the editor pages (same design language as the Device page)."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import pxd  # noqa: F401,E402
from pxd import keys  # noqa: E402

EXTRA_CSS = """
entry.px, spinbutton.px {
  background: #1b1c1d; border: 1px solid #232425; border-radius: 10px; box-shadow: none;
  min-height: 36px; padding: 0 12px; color: #ffffff; font-size: 13px;
}
entry.px:focus-within, spinbutton.px:focus-within { border-color: #3b96e0; }
entry.px.error { border-color: #b5483f; }
entry.px text, spinbutton.px text { color: #ffffff; background: none; }
entry.px placeholder { color: #5f5f67; }
spinbutton.px button { background: none; border: none; box-shadow: none; color: #a9a9a9; min-width: 22px; }

dropdown.px > button {
  background: #1b1c1d; border: 1px solid #232425; border-radius: 10px; box-shadow: none;
  min-height: 36px; padding: 0 12px; color: #cfd0cd; font-size: 13px;
}
dropdown.px > button:hover { background: #202122; }
dropdown.px arrow { color: #a9a9a9; -gtk-icon-size: 14px; }
dropdown.px > button * { background: none; background-image: none; box-shadow: none; outline: none; }
dropdown.px > button *:selected { background: none; color: inherit; }
popover.background > contents {
  background: #1b1c1d; border: 1px solid #2a2b2d; border-radius: 10px; padding: 4px;
  color: #cfd0cd; box-shadow: none;
}
popover listview { background: transparent; }
popover listview row { border-radius: 6px; padding: 7px 10px; min-height: 18px; font-size: 13px; }
popover listview row:hover { background: #242527; }
popover listview row:selected { background: #191e26; color: #ffffff; }

button.pill {
  background: #1b1c1d; border: 1px solid #232425; border-radius: 10px; box-shadow: none;
  min-height: 34px; padding: 0 14px; color: #cfd0cd; font-size: 13px; font-weight: 400;
}
button.pill:hover { background: #222324; }
button.pill:disabled { opacity: 0.4; }
button.pill.primary { background: #2f6fdc; border-color: #2f6fdc; color: #ffffff; }
button.pill.primary:hover { background: #3a7bea; }
button.pill.danger { color: #ff9b90; }
button.pill.danger:hover { background: #2a1d1d; }
button.pill.on { background: #191e26; border-color: #3b96e0; color: #ffffff; }
menubutton.pill > button {
  background: #1b1c1d; border: 1px solid #232425; border-radius: 10px; box-shadow: none;
  min-height: 34px; padding: 0 14px; color: #cfd0cd; font-size: 13px; font-weight: 400;
}
menubutton.pill > button:hover { background: #222324; }
button.pill.small { min-height: 28px; padding: 0 10px; font-size: 12px; border-radius: 8px; }

button.listrow {
  background: #141517; border: 1px solid transparent; border-radius: 12px; box-shadow: none;
  padding: 10px 14px; color: #cfd0cd; font-size: 13px;
}
button.listrow:hover { background: #191a1c; }
button.listrow.selected { background: #191e26; border-color: #3b96e0; color: #ffffff; }
button.listrow label.sub { color: #7d7e81; font-size: 12px; }

.badge { font-size: 11px; padding: 1px 8px; border-radius: 8px; background: #19261c; color: #6fe38a; }
.badge.blue { background: #191e26; color: #7fb6f0; }
.hint { font-size: 12px; color: #7d7e81; }
.fieldname { font-size: 12px; color: #9a9aa0; }
.heading2 { font-size: 16px; font-weight: 400; color: #ffffff; }
.editor-card { background: #141517; border-radius: 16px; }
.step-row { background: #181a1c; border-radius: 10px; }
.step-idx { font-size: 12px; color: #5f5f67; min-width: 22px; }
.toast { background: #1b1c1d; border: 1px solid #2a2b2d; border-radius: 10px; padding: 10px 16px;
         color: #ffffff; font-size: 13px; }
.toast.error { border-color: #7a2f2f; color: #ffb4a9; }
.dot { min-width: 8px; min-height: 8px; border-radius: 4px; background: #696a6c; }
.dot.on { background: #5ff684; }
.dot.warn { background: #f5b83d; }
.sidebar-status { font-size: 12px; color: #7d7e81; }
.sidebar-status.strong { color: #cfd0cd; font-size: 13px; }

textview.logview, textview.logview text { background: #0d0e10; color: #a8abab; font-size: 12px;
  font-family: "JetBrainsMono Nerd Font Mono", "JetBrains Mono", monospace; }
.codewrap { background: #0d0e10; border: 1px solid #1c1d20; border-radius: 12px; }
.codewrap:focus-within { border-color: #3b96e0; }
textview.code, textview.code text { background: #0d0e10; color: #d4d4d8; font-size: 13px;
  font-family: "JetBrainsMono Nerd Font Mono", "JetBrains Mono", monospace; }
textview.code border, textview.code border.left { background: #0d0e10; color: #5f5f67; }
scrolledwindow undershoot.top, scrolledwindow undershoot.bottom { background: none; }
scrollbar slider { background: #2a2b2d; border-radius: 4px; min-width: 6px; }
"""


def lbl(text="", css=None, xalign=0.0, wrap=False, selectable=False):
    l = Gtk.Label(label=text, xalign=xalign)
    if css:
        for c in css.split():
            l.add_css_class(c)
    l.set_wrap(wrap)
    l.set_selectable(selectable)
    return l


def entry(text="", placeholder="", on_change=None, width=None):
    e = Gtk.Entry()
    e.add_css_class("px")
    e.set_text(text or "")
    e.set_placeholder_text(placeholder)
    if width:
        e.set_size_request(width, -1)
    if on_change:
        e.connect("changed", lambda w: on_change(w.get_text()))
    return e


def spin(value, lo, hi, step=1, on_change=None, width=96):
    s = Gtk.SpinButton.new_with_range(lo, hi, step)
    s.add_css_class("px")
    s.set_value(value)
    s.set_size_request(width, -1)
    if on_change:
        s.connect("value-changed", lambda w: on_change(int(w.get_value())))
    return s


def dropdown(options, selected=0, on_change=None, width=None):
    d = Gtk.DropDown.new_from_strings(list(options))
    d.add_css_class("px")
    d.set_selected(max(0, min(selected, len(options) - 1)) if options else 0)
    if width:
        d.set_size_request(width, -1)
    if on_change:
        d.connect("notify::selected", lambda w, _p: on_change(w.get_selected()))
    return d


def set_options(dd, options, selected=0):
    dd.set_model(Gtk.StringList.new(list(options)))
    dd.set_selected(max(0, min(selected, len(options) - 1)) if options else 0)


def pill(text, kind="", on_click=None, small=False):
    b = Gtk.Button(label=text)
    b.add_css_class("pill")
    for k in kind.split():
        b.add_css_class(k)
    if small:
        b.add_css_class("small")
    b.set_cursor(Gdk.Cursor.new_from_name("pointer"))
    if on_click:
        b.connect("clicked", lambda _b: on_click())
    return b


def field(title, widget, hint=None, hexpand=False):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.append(lbl(title, "fieldname"))
    box.append(widget)
    if hint:
        h = lbl(hint, "hint", wrap=True)
        box.append(h)
    box.set_hexpand(hexpand)
    return box


def hbox(*children, spacing=10, hexpand=False):
    b = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)
    b.set_hexpand(hexpand)
    for c in children:
        b.append(c)
    return b


def vbox(*children, spacing=10):
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    for c in children:
        b.append(c)
    return b


def clear(box):
    child = box.get_first_child()
    while child:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def make_page(eyebrow, title, subtitle=None):
    """-> (outer_widget, body_box). Same margins as the other info pages."""
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    outer.set_margin_start(96)
    outer.set_margin_end(56)
    outer.set_margin_top(56)
    outer.set_margin_bottom(28)
    outer.append(lbl(eyebrow.upper(), "eyebrow"))
    outer.append(lbl(title, "title"))
    if subtitle:
        s = lbl(subtitle, "sub", wrap=True)
        s.set_margin_top(4)
        outer.append(s)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
    body.set_margin_top(16)
    body.set_vexpand(True)
    outer.append(body)
    return outer, body


def scrolled(child, min_height=-1, max_height=-1):
    sw = Gtk.ScrolledWindow()
    sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    sw.set_child(child)
    sw.set_vexpand(True)
    if min_height > 0:
        sw.set_min_content_height(min_height)
    if max_height > 0:
        sw.set_max_content_height(max_height)
    return sw


# ------------------------------------------------------------------------------ toast
class Toast(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.END)
        self.set_margin_bottom(28)
        self.set_visible(False)
        self.label = Gtk.Label()
        self.label.add_css_class("toast")
        self.append(self.label)
        self._timer = 0

    def show_text(self, text, error=False):
        self.label.set_label(text)
        (self.label.add_css_class if error else self.label.remove_css_class)("error")
        self.set_visible(True)
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(4500 if error else 2200, self._hide)

    def _hide(self):
        self._timer = 0
        self.set_visible(False)
        return False


# ------------------------------------------------------------------------------ key capture
_MODS = [("ctrl", keys.key_code("lctrl"), keys.key_code("rctrl")),
         ("shift", keys.key_code("lshift"), keys.key_code("rshift")),
         ("alt", keys.key_code("lalt"), keys.key_code("ralt")),
         ("super", keys.key_code("lgui"), keys.key_code("rgui"))]
_MOD_BY_CODE = {c: n for n, l, r in _MODS for c in (l, r)}


class KeyCaptureDialog(Gtk.Window):
    """Modal 'press your combination' dialog. Layout-independent: uses the hardware keycode
    (GTK keycode - 8 == evdev code), so it works on any keyboard layout."""

    def __init__(self, parent, on_done, title="Press the keys"):
        super().__init__(transient_for=parent, modal=True, decorated=False, resizable=False)
        self.add_css_class("prox")
        self.on_done = on_done
        self.held, self.main, self.mods_seen = set(), None, []
        box = vbox(spacing=10)
        box.set_margin_top(22)
        box.set_margin_bottom(22)
        box.set_margin_start(30)
        box.set_margin_end(30)
        box.append(lbl(title, "heading2"))
        self.preview = lbl("Waiting…", "title")
        self.preview.set_size_request(320, -1)
        box.append(self.preview)
        box.append(lbl("Press a key or a combination such as Ctrl+Shift+T. Esc cancels.", "hint", wrap=True))
        box.append(hbox(pill("Cancel", on_click=self.close), spacing=8))
        self.set_child(box)
        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", self._pressed)
        kc.connect("key-released", self._released)
        self.add_controller(kc)

    def _combo(self):
        names = [n for n, _l, _r in _MODS if n in self.mods_seen]
        if self.main is not None:
            names.append(keys.key_name(self.main))
        return "+".join(names)

    def _pressed(self, _c, _keyval, keycode, _state):
        code = keycode - 8
        if code == keys.key_code("esc") and not self.held:
            self.close()
            return True
        self.held.add(code)
        if code in _MOD_BY_CODE:
            n = _MOD_BY_CODE[code]
            if n not in self.mods_seen:
                self.mods_seen.append(n)
        else:
            self.main = code
            self._finish()
        self.preview.set_label(self._combo() or "…")
        return True

    def _released(self, _c, _keyval, keycode, _state):
        code = keycode - 8
        self.held.discard(code)
        if code in _MOD_BY_CODE and self.main is None and not any(c in _MOD_BY_CODE for c in self.held):
            self._finish()          # a modifier on its own (e.g. just "ctrl")

    def _finish(self):
        combo = self._combo()
        if combo:
            self.on_done(combo)
        self.close()
