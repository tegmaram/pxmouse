"""Profiles page: list + editor, per-app matching, per-profile DPI / polling."""
import copy
import re

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from gui_common import (clear, dropdown, entry, field, hbox, lbl, make_page, pill, scrolled,  # noqa: E402
                        set_options, vbox)
from pxd import store  # noqa: E402

COMMON_DPI = [400, 800, 1600, 3200, 6400, 12800, 25600]
RATES = [125, 250, 500, 1000]


class ProfilesPage:
    def __init__(self, ctx, window):
        self.ctx, self.win = ctx, window
        self.sel = ctx.data["default_profile"]
        self._building = False
        self.widget, body = make_page("Profiles", "Profiles",
                                      "Each profile has its own DPI, button assignments and script. "
                                      "They switch automatically with the focused app.")

        self.auto_btn = pill("", on_click=self._toggle_auto)
        self.default_dd = dropdown([], on_change=self._on_default)
        self.new_btn = pill("New profile", "primary", self._new)
        row = hbox(self.auto_btn, lbl("Default profile", "fieldname"), self.default_dd, spacing=10)
        row.append(Gtk.Box(hexpand=True))
        row.append(self.new_btn)
        body.append(row)

        cols = hbox(spacing=16)
        cols.set_vexpand(True)
        self.list_box = vbox(spacing=6)
        sw = scrolled(self.list_box)
        sw.set_size_request(250, -1)
        cols.append(sw)

        self.editor = vbox(spacing=14)
        ed_pad = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        ed_pad.add_css_class("editor-card")
        ed_pad.set_hexpand(True)
        ed_pad.set_valign(Gtk.Align.START)
        self.editor.set_margin_start(20)
        self.editor.set_margin_end(20)
        self.editor.set_margin_top(18)
        self.editor.set_margin_bottom(18)
        ed_pad.append(self.editor)
        cols.append(ed_pad)
        body.append(cols)

        ctx.on_data.append(self.refresh)
        ctx.on_status.append(lambda st: self._refresh_list())
        self.refresh()

    # ---- building ------------------------------------------------------------------------------
    def refresh(self):
        d = self.ctx.data
        if not self.ctx.profile(self.sel):
            self.sel = d["default_profile"]
        self._building = True
        self.auto_btn.set_label("Auto-switch: On" if d.get("auto_switch") else "Auto-switch: Off")
        (self.auto_btn.add_css_class if d.get("auto_switch") else self.auto_btn.remove_css_class)("on")
        names = [p["name"] for p in d["profiles"]]
        set_options(self.default_dd, names, [p["id"] for p in d["profiles"]].index(d["default_profile"]))
        self._building = False
        self._refresh_list()
        self._build_editor()

    def _summary(self, p):
        m = p.get("match") or {}
        parts = []
        if m.get("class"):
            parts.append(f"app {m['class']}")
        if m.get("title"):
            parts.append(f"title {m['title']}")
        return " · ".join(parts) or ("Default · any app" if p["id"] == self.ctx.data["default_profile"] else "Manual only")

    def _refresh_list(self):
        clear(self.list_box)
        active = self.ctx.status.get("profile")
        for p in self.ctx.data["profiles"]:
            b = Gtk.Button()
            b.add_css_class("listrow")
            if p["id"] == self.sel:
                b.add_css_class("selected")
            inner = vbox(spacing=3)
            top = hbox(lbl(p["name"]), spacing=8)
            if p["id"] == active:
                badge = lbl("active", "badge")
                top.append(badge)
            inner.append(top)
            inner.append(lbl(self._summary(p), "sub"))
            b.set_child(inner)
            b.connect("clicked", lambda _b, pid=p["id"]: self._select(pid))
            self.list_box.append(b)

    def _select(self, pid):
        self.sel = pid
        self._refresh_list()
        self._build_editor()

    def _build_editor(self):
        p = self.ctx.profile(self.sel)
        clear(self.editor)
        if not p:
            return
        self._building = True
        is_default = p["id"] == self.ctx.data["default_profile"]

        self.name_e = entry(p["name"], "Profile name", lambda t: self._set(p, "name", t.strip() or p["id"]))
        self.editor.append(field("Name", self.name_e))

        m = p["match"]
        self.class_e = entry(m.get("class", ""), "e.g. ^steam_app_\\d+$ or firefox", lambda t: self._set_match(p, "class", t))
        recents = ["Pick from recent apps…"] + list(self.ctx.status.get("recent", []))
        self.recent_dd = dropdown(recents, 0, lambda i: self._pick_recent(p, i), width=220)
        self.editor.append(field("Use this profile when the focused app's class matches (regex)",
                                 hbox(self.class_e, self.recent_dd, spacing=8),
                                 "Leave both fields empty for a profile you only switch to by hand (or the default)."))
        self.class_e.set_hexpand(True)
        self.title_e = entry(m.get("title", ""), "optional: part of the window title (regex)",
                             lambda t: self._set_match(p, "title", t))
        self.editor.append(field("…and the window title matches (regex, optional)", self.title_e))

        stages = sorted(set(self.ctx.status.get("hid", {}).get("stages", []) or []) | set(COMMON_DPI))
        dpi_opts = ["Don't change"] + [f"{v} DPI" for v in stages]
        sel = 0 if not p.get("dpi") else (stages.index(p["dpi"]) + 1 if p["dpi"] in stages else 0)
        self.dpi_dd = dropdown(dpi_opts, sel, lambda i: self._set(p, "dpi", None if i == 0 else stages[i - 1]), width=190)
        rate_opts = ["Don't change"] + [f"{v} Hz" for v in RATES]
        rsel = 0 if not p.get("rate") else (RATES.index(p["rate"]) + 1 if p["rate"] in RATES else 0)
        self.rate_dd = dropdown(rate_opts, rsel, lambda i: self._set(p, "rate", None if i == 0 else RATES[i - 1]), width=190)
        self.editor.append(hbox(field("DPI when active", self.dpi_dd), field("Polling rate when active", self.rate_dd), spacing=18))

        actions = hbox(pill("Activate now", "primary", lambda: self._activate(p)),
                       pill("Duplicate", "", lambda: self._duplicate(p)),
                       pill("Make default", "", lambda: self._make_default(p)) if not is_default else lbl(""),
                       spacing=8)
        spacer = Gtk.Box(hexpand=True)
        actions.append(spacer)
        dele = pill("Delete", "danger", lambda: self._delete(p))
        dele.set_sensitive(not is_default)
        if is_default:
            dele.set_tooltip_text("The default profile can't be deleted. Make another profile the default first.")
        actions.append(dele)
        self.editor.append(actions)
        self._building = False

    # ---- edits ---------------------------------------------------------------------------------
    def _set(self, p, key, value):
        if self._building:
            return
        p[key] = value
        self.ctx.save(delay_ms=350)
        if key == "name":
            self._refresh_list()
            names = [q["name"] for q in self.ctx.data["profiles"]]
            self._building = True
            set_options(self.default_dd, names, [q["id"] for q in self.ctx.data["profiles"]].index(self.ctx.data["default_profile"]))
            self._building = False

    def _set_match(self, p, key, text):
        if self._building:
            return
        try:
            re.compile(text)
            ok = True
        except re.error:
            ok = False
        w = self.class_e if key == "class" else self.title_e
        (w.remove_css_class if ok else w.add_css_class)("error")
        if not ok:
            return                                  # don't persist a broken regex
        p["match"][key] = text
        self.ctx.save(delay_ms=350)
        self._refresh_list()

    def _pick_recent(self, p, i):
        if self._building or i == 0:
            return
        cls = self.ctx.status.get("recent", [])[i - 1]
        self.class_e.set_text("^" + re.escape(cls) + "$")
        self._building = True
        self.recent_dd.set_selected(0)
        self._building = False

    def _toggle_auto(self):
        self.ctx.data["auto_switch"] = not self.ctx.data.get("auto_switch", True)
        self.ctx.save()
        self.refresh()

    def _on_default(self, i):
        if self._building:
            return
        self.ctx.data["default_profile"] = self.ctx.data["profiles"][i]["id"]
        self.ctx.save()
        self.refresh()

    def _new(self):
        d = self.ctx.data
        ids = {p["id"] for p in d["profiles"]}
        name = "New profile"
        n = 2
        while name in [p["name"] for p in d["profiles"]]:
            name, n = f"New profile {n}", n + 1
        p = store.new_profile(store.slugify(name, ids), name)
        d["profiles"].append(p)
        self.ctx.save()
        self.sel = p["id"]
        self.refresh()

    def _duplicate(self, p):
        d = self.ctx.data
        ids = {q["id"] for q in d["profiles"]}
        c = copy.deepcopy(p)
        c["name"] = f"{p['name']} copy"
        c["id"] = store.slugify(c["name"], ids)
        c["match"] = {"class": "", "title": ""}        # a copy must not steal the original's app
        d["profiles"].append(c)
        self.ctx.save()
        self.sel = c["id"]
        self.refresh()
        self.ctx.toast(f"Duplicated as “{c['name']}”")

    def _make_default(self, p):
        self.ctx.data["default_profile"] = p["id"]
        self.ctx.save()
        self.refresh()

    def _activate(self, p):
        ok, res = self.ctx.call("activate", id=p["id"])
        self.ctx.toast(f"Activated {p['name']}" if ok else f"Engine not reachable: {res}", not ok)

    def _delete(self, p):
        dlg = Gtk.AlertDialog()
        dlg.set_message(f"Delete “{p['name']}”?")
        dlg.set_detail("Its button assignments and Lua script go with it. A backup is kept, so you can restore it from Settings.")
        dlg.set_buttons(["Cancel", "Delete"])
        dlg.set_cancel_button(0)
        dlg.set_default_button(0)

        def done(d, res):
            try:
                if d.choose_finish(res) != 1:
                    return
            except Exception:  # noqa: BLE001
                return
            self.delete_now(p)

        dlg.choose(self.win, None, done)

    def delete_now(self, p):
        data = self.ctx.data
        if p["id"] == data["default_profile"]:
            return
        data["profiles"] = [q for q in data["profiles"] if q["id"] != p["id"]]
        for q in data["profiles"]:                       # profile-switch assignments that pointed here
            for btn, a in list(q["assignments"].items()):
                if a.get("type") == "profile" and a.get("op") == "set" and a.get("id") == p["id"]:
                    q["assignments"][btn] = {"type": "default"}
        self.ctx.save()
        self.sel = data["default_profile"]
        self.refresh()
        self.ctx.toast(f"Deleted {p['name']}")
