"""Scripts page: per-profile Lua editor (GtkSourceView), live syntax check, log, API reference."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("GtkSource", "5")
from gi.repository import GLib, Gtk, GtkSource  # noqa: E402

from gui_common import dropdown, hbox, lbl, make_page, pill, scrolled, set_options, vbox  # noqa: E402
from pxd import luaenv  # noqa: E402

GtkSource.init()

EXAMPLES = {
    "Log every event": '''-- Shows up in the log below (and in the daemon log)
function OnEvent(event, arg, family)
  OutputLogMessage("event=%s arg=%s family=%s\\n", event, tostring(arg), family)
end
''',
    "Rapid fire while Forward is held": '''-- Assign Forward to "Lua script" on the Buttons page to stop it also acting as Forward.
function OnEvent(event, arg)
  if event == "MOUSE_BUTTON_PRESSED" and arg == 5 then
    repeat
      PressAndReleaseMouseButton(1)   -- left click
      Sleep(25)
    until not IsMouseButtonPressed(5)
  end
end
''',
    "Sniper DPI while Back is held": '''function OnEvent(event, arg)
  if event == "MOUSE_BUTTON_PRESSED" and arg == 4 then
    SetDPI(400)
  elseif event == "MOUSE_BUTTON_RELEASED" and arg == 4 then
    SetDPI(1600)
  end
end
''',
    "Back = copy, Shift+Back = paste": '''function OnEvent(event, arg)
  if event == "MOUSE_BUTTON_PRESSED" and arg == 4 then
    if IsModifierPressed("shift") then
      PressAndReleaseKey("lctrl", "v")
    else
      PressAndReleaseKey("lctrl", "c")
    end
  end
end
''',
    "Middle click toggles auto-click": '''local clicking = false

function OnEvent(event, arg)
  if event == "PROFILE_DEACTIVATED" then clicking = false end
  if event == "MOUSE_BUTTON_PRESSED" and arg == 2 then
    clicking = not clicking
    OutputLogMessage("auto-click %s\\n", clicking and "on" or "off")
    while clicking do
      PressAndReleaseMouseButton(1)
      Sleep(40)
    end
  end
end
''',
}

REFERENCE = """OnEvent(event, arg, family)   called for every event below
  PROFILE_ACTIVATED / PROFILE_DEACTIVATED   arg = 0
  MOUSE_BUTTON_PRESSED / MOUSE_BUTTON_RELEASED   arg = button number, family = "mouse"
  Button numbers: 1 left · 2 middle · 3 right · 4 back · 5 forward
  Left/right only arrive after EnablePrimaryMouseButtonEvents(true).
  A button reaches OnEvent when it is Default (it also acts natively) or assigned to “Lua script”.

Output
  OutputLogMessage(fmt, ...)    string.format-style, shown in the log
  ClearLog()
  Sleep(ms)                     blocks this script only
  GetRunningTime()              ms since the script loaded
  GetDate(fmt)                  os.date-style

Mouse
  PressMouseButton(n) · ReleaseMouseButton(n) · PressAndReleaseMouseButton(n)
  IsMouseButtonPressed(n)
  MoveMouseWheel(clicks)        negative = down
  MoveMouseRelative(dx, dy)
  MoveMouseTo(x, y)             0..65535 across all monitors
  GetMousePosition()            -> x, y  (0..65535)
  EnablePrimaryMouseButtonEvents(true|false)

Keyboard
  PressKey(k, ...) · ReleaseKey(k, ...) · PressAndReleaseKey(k, ...)
  IsModifierPressed("shift"|"ctrl"|"alt"|"gui"|"lshift"…) · IsKeyLockOn("capslock"|"numlock"|"scrolllock")
  Key names: a-z 0-9 f1-f24 lctrl rctrl lshift rshift lalt ralt lgui enter escape tab space backspace
             delete insert home end pageup pagedown up down left right capslock … (also KEY_* names)

Macros
  PlayMacro("name")             runs a macro from the Macros page and waits for it
  AbortMacro()

pxmouse extras (not in G HUB)
  SetDPI(n) · NextDPI() · PrevDPI() · GetDPI() · SetProfile("profile-id") · RunCommand("sh command")

Not available (no such hardware): lighting, G-keys/M-keys, io/os file access. Scripts are sandboxed:
no io, require, debug or os.execute; runaway loops are stopped when the profile changes or the script is edited.
"""


class ScriptsPage:
    def __init__(self, ctx, window):
        self.ctx, self.win = ctx, window
        self.sel = ctx.data["default_profile"]
        self._building = False
        self._check_timer = 0
        self.widget, body = make_page("Scripts", "Lua scripting",
                                      "G HUB-style scripts, one per profile. Define OnEvent(event, arg, family).")
        self.profile_dd = dropdown([], on_change=self._on_profile, width=220)
        self.enable_btn = pill("", "", self._toggle_enabled)
        self.example_dd = dropdown(["Insert example…"] + list(EXAMPLES), 0, self._on_example, width=250)
        ref_btn = Gtk.MenuButton(label="API reference")
        ref_btn.add_css_class("pill")
        ref_btn.set_popover(self._reference_popover())
        top = hbox(lbl("Script for profile", "fieldname"), self.profile_dd, self.enable_btn, spacing=10)
        top.append(Gtk.Box(hexpand=True))
        top.append(self.example_dd)
        top.append(ref_btn)
        body.append(top)

        self.buf = GtkSource.Buffer()
        self.buf.set_language(GtkSource.LanguageManager.get_default().get_language("lua"))
        self.buf.set_style_scheme(GtkSource.StyleSchemeManager.get_default().get_scheme("Adwaita-dark"))
        self.view = GtkSource.View(buffer=self.buf)
        self.view.add_css_class("code")
        self.view.set_show_line_numbers(True)
        self.view.set_tab_width(2)
        self.view.set_insert_spaces_instead_of_tabs(True)
        self.view.set_auto_indent(True)
        self.view.set_highlight_current_line(True)
        self.view.set_monospace(True)
        self.view.set_top_margin(10)
        self.view.set_bottom_margin(10)
        self.view.set_left_margin(6)
        wrap = Gtk.Box()
        wrap.add_css_class("codewrap")
        sw = scrolled(self.view)
        sw.set_hexpand(True)
        sw.set_min_content_height(230)
        wrap.append(sw)
        body.append(wrap)

        self.status = lbl("", "hint", wrap=True)
        self.pos = lbl("Ln 1, Col 1", "hint")
        body.append(hbox(self.status, Gtk.Box(hexpand=True), self.pos, spacing=10))

        logbar = hbox(lbl("Log", "fieldname"), Gtk.Box(hexpand=True),
                      pill("Clear", "small", self._clear_log, small=True), spacing=8)
        body.append(logbar)
        self.log_view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.log_view.add_css_class("logview")
        self.log_view.set_left_margin(10)
        self.log_view.set_top_margin(6)
        self.log_view.set_bottom_margin(6)
        lw = Gtk.Box()
        lw.add_css_class("codewrap")
        lsw = scrolled(self.log_view)
        lsw.set_hexpand(True)
        lsw.set_min_content_height(96)
        lsw.set_max_content_height(120)
        lsw.set_vexpand(False)
        lw.append(lsw)
        body.append(lw)
        self.log_scroll = lsw

        self.buf.connect("changed", self._on_changed)
        self.buf.connect("notify::cursor-position", self._on_cursor)
        ctx.on_data.append(self.refresh)
        ctx.on_log.append(self._append_log)
        ctx.on_status.append(lambda st: self._update_status())
        self._load_log()
        self.refresh()

    # ---- helpers --------------------------------------------------------------------------------
    def _reference_popover(self):
        pop = Gtk.Popover()
        lab = lbl(REFERENCE, "hint", selectable=True)
        lab.set_margin_start(14)
        lab.set_margin_end(14)
        lab.set_margin_top(12)
        lab.set_margin_bottom(12)
        sw = scrolled(lab)
        sw.set_min_content_width(620)
        sw.set_min_content_height(420)
        sw.set_max_content_height(520)
        pop.set_child(sw)
        return pop

    def refresh(self):
        d = self.ctx.data
        if not self.ctx.profile(self.sel):
            self.sel = d["default_profile"]
        ids = [p["id"] for p in d["profiles"]]
        self._building = True
        set_options(self.profile_dd, [p["name"] for p in d["profiles"]], ids.index(self.sel))
        sc = self.ctx.profile(self.sel)["script"]
        if self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True) != sc["source"]:
            self.buf.set_text(sc["source"])
        self._building = False
        self._update_enable()
        self._check_now()

    def _script(self):
        return self.ctx.profile(self.sel)["script"]

    def _update_enable(self):
        on = self._script()["enabled"]
        self.enable_btn.set_label("Script enabled" if on else "Script disabled")
        (self.enable_btn.add_css_class if on else self.enable_btn.remove_css_class)("on")

    def _on_profile(self, i):
        if self._building:
            return
        self.sel = self.ctx.data["profiles"][i]["id"]
        self.refresh()

    def _toggle_enabled(self):
        sc = self._script()
        sc["enabled"] = not sc["enabled"]
        self.ctx.save()
        self._update_enable()
        self._update_status()

    def _on_example(self, i):
        if self._building or i == 0:
            return
        text = list(EXAMPLES.values())[i - 1]
        cur = self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True)
        self.buf.set_text(text if not cur.strip() else cur.rstrip() + "\n\n" + text)
        self._building = True
        self.example_dd.set_selected(0)
        self._building = False

    def _on_changed(self, _buf):
        if self._building:
            return
        self._script()["source"] = self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True)
        self.ctx.save(delay_ms=700)
        if self._check_timer:
            GLib.source_remove(self._check_timer)
        self._check_timer = GLib.timeout_add(450, self._check_now)

    def _on_cursor(self, *_):
        it = self.buf.get_iter_at_offset(self.buf.get_property("cursor-position"))
        self.pos.set_label(f"Ln {it.get_line() + 1}, Col {it.get_line_offset() + 1}")

    # ---- status / check -------------------------------------------------------------------------------
    def _check_now(self):
        self._check_timer = 0
        src = self._script()["source"]
        self.syntax_error = luaenv.check_syntax(src) if src.strip() else None
        self._update_status()
        return False

    def _update_status(self):
        err = getattr(self, "syntax_error", None)
        st = self.ctx.status
        running_here = st.get("profile") == self.sel
        if err:
            self.status.set_label(f"✗ {err}")
        elif st.get("script_error") and running_here:
            self.status.set_label(f"✗ The running script failed to load: {st['script_error']}")
        elif not self._script()["source"].strip():
            self.status.set_label("Empty. Pick an example to start from.")
        elif not self._script()["enabled"]:
            self.status.set_label("✓ Syntax OK. The script is disabled, so it isn't running.")
        elif not self.ctx.engine_up:
            self.status.set_label("✓ Syntax OK. Saved. The engine isn't running (Settings → Engine).")
        elif running_here and st.get("script_running"):
            self.status.set_label("✓ Running in this profile.")
        else:
            self.status.set_label("✓ Syntax OK. Runs while this profile is active.")

    # ---- log -------------------------------------------------------------------------------------------
    def _load_log(self):
        b = self.log_view.get_buffer()
        b.set_text("\n".join(self.ctx.logs[-120:]) + ("\n" if self.ctx.logs else ""))

    def _append_log(self, line):
        b = self.log_view.get_buffer()
        b.insert(b.get_end_iter(), line + "\n")
        if b.get_line_count() > 400:
            b.delete(b.get_start_iter(), b.get_iter_at_line(b.get_line_count() - 400))
        GLib.idle_add(lambda: self.log_scroll.get_vadjustment().set_value(
            self.log_scroll.get_vadjustment().get_upper()) or False)

    def _clear_log(self):
        self.ctx.call("clear_log")
        self.ctx.logs.clear()
        self.log_view.get_buffer().set_text("")
