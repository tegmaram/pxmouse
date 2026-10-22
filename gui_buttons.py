"""Buttons page: per-profile button assignments + the action editor dialog."""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from gui_common import (KeyCaptureDialog, clear, dropdown, entry, field, hbox, lbl, make_page,  # noqa: E402
                        pill, scrolled, set_options, spin, vbox)
from pxd import keys, store  # noqa: E402

ORDER = ["BTN_LEFT", "BTN_RIGHT", "BTN_MIDDLE", "BTN_SIDE", "BTN_EXTRA"]
LOCKED = {"BTN_LEFT", "BTN_RIGHT"}          # never remappable from the UI (you must always be able to click)

TYPES = [("default", "Default (native)"), ("key", "Keyboard shortcut"), ("button", "Mouse button"),
         ("macro", "Macro"), ("command", "Run a command"), ("dpi", "DPI"),
         ("profile", "Switch profile"), ("script", "Lua script"), ("disabled", "Disabled")]
DPI_OPS = [("next", "Next DPI stage"), ("prev", "Previous DPI stage"), ("set", "Set DPI to…"),
           ("shift", "Hold to use a different DPI (sniper)")]
PROFILE_OPS = [("next", "Next profile"), ("prev", "Previous profile"), ("set", "Switch to…")]


def describe(a, ctx):
    t = (a or {}).get("type", "default")
    if t == "default":
        return "Default (native)"
    if t == "key":
        return f"Press {a.get('keys', '?')}"
    if t == "button":
        return f"Click as {keys.BTN_LABEL.get(a.get('btn'), a.get('btn'))}"
    if t == "macro":
        m = ctx.macro(a.get("id"))
        return f"Macro: {m['name'] if m else '(missing)'}" + (f" · {m['mode']}" if m else "")
    if t == "command":
        c = a.get("cmd", "")
        return "Run: " + (c if len(c) < 38 else c[:36] + "…")
    if t == "dpi":
        op = a.get("op")
        return {"next": "Next DPI stage", "prev": "Previous DPI stage",
                "set": f"Set DPI to {a.get('value')}", "shift": f"Hold: {a.get('value')} DPI"}.get(op, "DPI")
    if t == "profile":
        op = a.get("op")
        if op == "set":
            p = ctx.profile(a.get("id"))
            return f"Switch to {p['name'] if p else '(missing)'}"
        return "Next profile" if op == "next" else "Previous profile"
    if t == "script":
        return "Handled by the profile's Lua script"
    return "Disabled"


class ButtonsPage:
    def __init__(self, ctx, window):
        self.ctx, self.win = ctx, window
        self.sel = ctx.data["default_profile"]
        self._building = False
        self.widget, body = make_page(
            "Buttons", "Button assignments",
            "What each button does while the selected profile is active. Software assignments take over from "
            "the mouse's own bindings; Left and Right click always stay native.")
        self.profile_dd = dropdown([], on_change=self._on_profile, width=220)
        self.warn = lbl("", "hint", wrap=True)
        self.warn.add_css_class("badge")
        head = hbox(lbl("Editing profile", "fieldname"), self.profile_dd, spacing=10)
        head.append(Gtk.Box(hexpand=True))
        self.panic_btn = pill("Release everything", "danger", self._panic)
        head.append(self.panic_btn)
        body.append(head)
        body.append(self.warn)
        self.rows = vbox(spacing=8)
        body.append(scrolled(self.rows))
        ctx.on_data.append(self.refresh)
        ctx.on_status.append(lambda st: self._update_warn())
        self.refresh()

    def hw(self):
        return list(self.win.state.get("buttons") or [])

    def refresh(self):
        d = self.ctx.data
        if not self.ctx.profile(self.sel):
            self.sel = d["default_profile"]
        ids = [p["id"] for p in d["profiles"]]
        self._building = True
        set_options(self.profile_dd, [p["name"] for p in d["profiles"]], ids.index(self.sel))
        self._building = False
        self._build_rows()
        self._update_warn()

    def _update_warn(self):
        d = self.ctx.data
        msgs = []
        if not d.get("software_enabled", True):
            msgs.append("Software assignments are switched off in Settings, so these take no effect.")
        elif not self.ctx.engine_up:
            msgs.append("The engine isn't running, so assignments are saved but not active. Start it in Settings.")
        self.warn.set_label("  ".join(msgs))
        self.warn.set_visible(bool(msgs))

    def _on_profile(self, i):
        if self._building:
            return
        self.sel = self.ctx.data["profiles"][i]["id"]
        self._build_rows()

    def _build_rows(self):
        clear(self.rows)
        p = self.ctx.profile(self.sel)
        hw = self.hw()
        for i, name in enumerate(ORDER):
            a = p["assignments"].get(name) or {"type": "default"}
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            row.add_css_class("editor-card")
            row.set_margin_bottom(0)
            inner = hbox(spacing=14)
            inner.set_margin_start(18)
            inner.set_margin_end(14)
            inner.set_margin_top(12)
            inner.set_margin_bottom(12)
            inner.set_size_request(-1, 36)
            left = vbox(lbl(keys.BTN_LABEL[name], "heading2"), spacing=2)
            hint = f"On the mouse: {hw[i]}" if i < len(hw) else ""
            if hint:
                left.append(lbl(hint, "hint"))
            left.set_size_request(190, -1)
            left.set_valign(Gtk.Align.CENTER)
            inner.append(left)
            summary = lbl(describe(a, self.ctx), "", wrap=True)
            summary.set_hexpand(True)
            summary.set_valign(Gtk.Align.CENTER)
            if a.get("type", "default") != "default":
                summary.add_css_class("badge")
                summary.add_css_class("blue")
            inner.append(summary)
            if name in LOCKED:
                lock = lbl("Always native", "hint")
                lock.set_valign(Gtk.Align.CENTER)
                inner.append(lock)
            else:
                b = pill("Edit", "", lambda n=name: self._edit(n))
                b.set_valign(Gtk.Align.CENTER)
                inner.append(b)
            row.append(inner)
            row.set_hexpand(True)
            inner.set_hexpand(True)
            self.rows.append(row)

    def _edit(self, name):
        p = self.ctx.profile(self.sel)
        cur = p["assignments"].get(name) or {"type": "default"}

        def save(action):
            if action["type"] == "default":
                p["assignments"].pop(name, None)
            else:
                p["assignments"][name] = action
            self.ctx.save()
            self._build_rows()
            self.ctx.toast(f"{keys.BTN_LABEL[name]}: {describe(action, self.ctx)}")

        ActionDialog(self.win, self.ctx, keys.BTN_LABEL[name], cur, save).present()

    def _panic(self):
        ok, res = self.ctx.call("panic")
        self.ctx.toast("Released everything and gave the mouse back to the system" if ok
                       else f"Engine not reachable: {res}", not ok)
        if ok:
            self.ctx.call("resume")


class ActionDialog(Gtk.Window):
    def __init__(self, parent, ctx, btn_label, action, on_save):
        super().__init__(transient_for=parent, modal=True, resizable=False, title=btn_label)
        self.add_css_class("prox")
        self.set_decorated(False)
        self.ctx, self.on_save, self.parent_win = ctx, on_save, parent
        self.action = dict(action)
        self.set_default_size(520, -1)
        outer = vbox(spacing=14)
        for side in ("start", "end"):
            getattr(outer, f"set_margin_{side}")(26)
        outer.set_margin_top(24)
        outer.set_margin_bottom(22)
        outer.append(lbl(btn_label, "heading2"))
        keys_t = [k for k, _ in TYPES]
        self.type_dd = dropdown([n for _, n in TYPES], keys_t.index(self.action.get("type", "default")),
                                self._on_type, width=300)
        outer.append(field("When pressed", self.type_dd))
        self.form = vbox(spacing=12)
        outer.append(self.form)
        self.err = lbl("", "hint", wrap=True)
        self.err.add_css_class("error")
        outer.append(self.err)
        bar = hbox(spacing=8)
        bar.append(Gtk.Box(hexpand=True))
        bar.append(pill("Cancel", "", self.close))
        bar.append(pill("Save", "primary", self._save))
        outer.append(bar)
        self.set_child(outer)
        self._build_form()

    def _on_type(self, i):
        t = TYPES[i][0]
        if t != self.action.get("type"):
            self.action = {"type": t}
            if t == "key":
                self.action["keys"] = ""
            elif t == "button":
                self.action["btn"] = "BTN_MIDDLE"
            elif t == "macro":
                ms = self.ctx.data["macros"]
                self.action["id"] = ms[0]["id"] if ms else ""
            elif t == "command":
                self.action["cmd"] = ""
            elif t == "dpi":
                self.action.update(op="next")
            elif t == "profile":
                self.action.update(op="next")
        self._build_form()

    def _build_form(self):
        clear(self.form)
        a, t = self.action, self.action.get("type", "default")
        if t == "default":
            self.form.append(lbl("The button keeps doing what the mouse already makes it do.", "hint", wrap=True))
        elif t == "disabled":
            self.form.append(lbl("The button is ignored completely.", "hint", wrap=True))
        elif t == "key":
            e = entry(a.get("keys", ""), "e.g. ctrl+shift+t", lambda v: a.__setitem__("keys", v.strip()))
            e.set_hexpand(True)
            self.keys_entry = e
            self.form.append(field("Keys", hbox(e, pill("Record…", "", self._capture), spacing=8),
                                   "The keys are held for as long as you hold the button."))
        elif t == "button":
            names = [keys.BTN_LABEL[n] for n in ORDER]
            cur = ORDER.index(a.get("btn")) if a.get("btn") in ORDER else 2
            self.form.append(field("Act as", dropdown(names, cur, lambda i: a.__setitem__("btn", ORDER[i]), width=240)))
        elif t == "macro":
            ms = self.ctx.data["macros"]
            if not ms:
                self.form.append(lbl("You have no macros yet. Create one on the Macros page, then come back.", "hint", wrap=True))
            else:
                ids = [m["id"] for m in ms]
                cur = ids.index(a["id"]) if a.get("id") in ids else 0
                a["id"] = ids[cur]
                self.form.append(field("Macro", dropdown([f"{m['name']}  ·  {m['mode']}" for m in ms], cur,
                                                         lambda i: a.__setitem__("id", ids[i]), width=320),
                                       "Hold and toggle macros keep repeating; “once” and “count” run to the end."))
        elif t == "command":
            self.form.append(field("Shell command", entry(a.get("cmd", ""), "e.g. playerctl play-pause",
                                                          lambda v: a.__setitem__("cmd", v)),
                                   "Run with sh -c when the button is pressed. Not repeated while held."))
        elif t == "dpi":
            ops = [k for k, _ in DPI_OPS]
            a.setdefault("op", "next")
            holder = vbox(spacing=12)
            self.form.append(field("Action", dropdown([n for _, n in DPI_OPS], ops.index(a["op"]),
                                                      lambda i: self._set_dpi_op(ops[i], holder), width=330)))
            self.form.append(holder)
            self._fill_dpi_value(holder)
        elif t == "profile":
            ops = [k for k, _ in PROFILE_OPS]
            a.setdefault("op", "next")
            holder = vbox(spacing=12)
            self.form.append(field("Action", dropdown([n for _, n in PROFILE_OPS], ops.index(a["op"]),
                                                      lambda i: self._set_profile_op(ops[i], holder), width=330)))
            self.form.append(holder)
            self._fill_profile_target(holder)
        elif t == "script":
            self.form.append(lbl("The button is swallowed and reported to the profile's Lua script as "
                                 "MOUSE_BUTTON_PRESSED / RELEASED. Write the script on the Scripts page.", "hint", wrap=True))
        self.err.set_label("")

    def _set_dpi_op(self, op, holder):
        self.action["op"] = op
        self._fill_dpi_value(holder)

    def _fill_dpi_value(self, holder):
        clear(holder)
        a = self.action
        if a.get("op") in ("set", "shift"):
            a.setdefault("value", 800)
            holder.append(field("DPI", spin(a["value"], 100, 25600, 50, lambda v: a.__setitem__("value", v), width=140)))
        else:
            a.pop("value", None)

    def _set_profile_op(self, op, holder):
        self.action["op"] = op
        self._fill_profile_target(holder)

    def _fill_profile_target(self, holder):
        clear(holder)
        a = self.action
        if a.get("op") == "set":
            ps = self.ctx.data["profiles"]
            ids = [p["id"] for p in ps]
            cur = ids.index(a["id"]) if a.get("id") in ids else 0
            a["id"] = ids[cur]
            holder.append(field("Profile", dropdown([p["name"] for p in ps], cur,
                                                    lambda i: a.__setitem__("id", ids[i]), width=240)))
        else:
            a.pop("id", None)

    def _capture(self):
        def done(combo):
            self.action["keys"] = combo
            self.keys_entry.set_text(combo)
        KeyCaptureDialog(self, done).present()

    def _save(self):
        a = self.action
        macro_ids = {m["id"] for m in self.ctx.data["macros"]}
        errs = store._check_assignment(a, macro_ids)
        if a.get("type") == "profile" and a.get("op") == "set" and not self.ctx.profile(a.get("id")):
            errs.append("pick a profile")
        if errs:
            self.err.set_label(errs[0])
            return
        self.on_save(a)
        self.close()
