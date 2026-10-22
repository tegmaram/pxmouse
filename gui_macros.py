"""Macros page: list + step editor + recorder + test run."""
import copy

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from gui_common import (KeyCaptureDialog, clear, dropdown, entry, field, hbox, lbl, make_page,  # noqa: E402
                        pill, scrolled, set_options, spin, vbox)
from pxd import keys, store  # noqa: E402

MODES = [("once", "Run once"), ("count", "Repeat a number of times"), ("hold", "Repeat while the button is held"),
         ("toggle", "Toggle: repeat until pressed again")]
ACTS = [("tap", "Tap"), ("down", "Press"), ("up", "Release")]
BTN_ORDER = ["BTN_LEFT", "BTN_RIGHT", "BTN_MIDDLE", "BTN_SIDE", "BTN_EXTRA"]
ADD = [("key", "+ Key"), ("button", "+ Mouse"), ("delay", "+ Delay"), ("text", "+ Text"),
       ("cmd", "+ Command"), ("wheel", "+ Wheel"), ("move", "+ Move")]


def new_step(kind):
    return {"key": {"t": "key", "key": "a", "act": "tap"},
            "button": {"t": "button", "btn": "BTN_LEFT", "act": "tap"},
            "delay": {"t": "delay", "ms": 50},
            "text": {"t": "text", "s": "hello"},
            "cmd": {"t": "cmd", "s": "true"},
            "wheel": {"t": "wheel", "v": -1},
            "move": {"t": "move", "dx": 10, "dy": 0}}[kind]


class MacrosPage:
    def __init__(self, ctx, window):
        self.ctx, self.win = ctx, window
        self.sel = ctx.data["macros"][0]["id"] if ctx.data["macros"] else None
        self._building = False
        self.widget, body = make_page("Macros", "Macros",
                                      "Record or build sequences of keys, clicks, delays and text, then assign them to a button.")
        row = hbox(spacing=10)
        row.append(Gtk.Box(hexpand=True))
        row.append(pill("New macro", "primary", self._new))
        body.append(row)

        cols = hbox(spacing=16)
        cols.set_vexpand(True)
        self.list_box = vbox(spacing=6)
        sw = scrolled(self.list_box)
        sw.set_size_request(220, -1)
        cols.append(sw)

        self.editor = vbox(spacing=12)
        self.editor.set_margin_start(20)
        self.editor.set_margin_end(20)
        self.editor.set_margin_top(16)
        self.editor.set_margin_bottom(16)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("editor-card")
        card.set_hexpand(True)
        card.append(self.editor)
        cols.append(card)
        body.append(cols)
        ctx.on_data.append(self.refresh)
        self.refresh()

    # ---- building ----------------------------------------------------------------------------
    def refresh(self):
        if not self.ctx.macro(self.sel):
            self.sel = self.ctx.data["macros"][0]["id"] if self.ctx.data["macros"] else None
        self._refresh_list()
        self._build_editor()

    def _refresh_list(self):
        clear(self.list_box)
        running = set(self.ctx.status.get("macros_running", []))
        if not self.ctx.data["macros"]:
            self.list_box.append(lbl("No macros yet", "hint"))
        for m in self.ctx.data["macros"]:
            b = Gtk.Button()
            b.add_css_class("listrow")
            if m["id"] == self.sel:
                b.add_css_class("selected")
            inner = vbox(spacing=3)
            top = hbox(lbl(m["name"]), spacing=8)
            if m["id"] in running:
                top.append(lbl("running", "badge"))
            inner.append(top)
            inner.append(lbl(f"{len(m['steps'])} steps · {dict(MODES)[m['mode']].split(':')[0].lower()}", "sub"))
            b.set_child(inner)
            b.connect("clicked", lambda _b, mid=m["id"]: self._select(mid))
            self.list_box.append(b)

    def _select(self, mid):
        self.sel = mid
        self._refresh_list()
        self._build_editor()

    def _build_editor(self):
        clear(self.editor)
        m = self.ctx.macro(self.sel)
        if not m:
            self.editor.append(lbl("Create a macro with “New macro”, or record one.", "hint"))
            return
        self._building = True
        name = entry(m["name"], "Macro name", lambda t: self._set_name(m, t))
        name.set_hexpand(True)
        mids = [k for k, _ in MODES]
        self.count_spin = spin(m.get("count", 1), 1, 9999, 1, lambda v: self._set(m, "count", v), width=100)
        self.count_field = field("Times", self.count_spin)
        self.count_field.set_visible(m["mode"] == "count")
        mode_dd = dropdown([n for _, n in MODES], mids.index(m["mode"]), lambda i: self._set_mode(m, mids[i]), width=290)
        self.editor.append(hbox(field("Name", name, hexpand=True), field("Mode", mode_dd), self.count_field, spacing=14))

        bar = hbox(spacing=8)
        self.steps_title = lbl("", "heading2")
        bar.append(self.steps_title)
        bar.append(Gtk.Box(hexpand=True))
        bar.append(pill("Record…", "", lambda: self._record(m), small=True))
        bar.append(pill("Test", "", lambda: self._test(m), small=True))
        bar.append(pill("Stop", "", self._abort, small=True))
        self.editor.append(bar)

        self.steps_box = vbox(spacing=6)
        sw = scrolled(self.steps_box)
        sw.set_min_content_height(190)
        sw.set_vexpand(True)
        self.editor.append(sw)
        self._fill_steps(m)

        add = hbox(spacing=6)
        for kind, text in ADD:
            add.append(pill(text, "", lambda k=kind: self._add_step(m, k), small=True))
        self.editor.append(add)

        foot = hbox(pill("Duplicate", "", lambda: self._duplicate(m), small=True), spacing=8)
        foot.append(Gtk.Box(hexpand=True))
        foot.append(pill("Delete macro", "danger", lambda: self._delete(m), small=True))
        self.editor.append(foot)
        self._building = False

    def _fill_steps(self, m):
        clear(self.steps_box)
        self.steps_title.set_label(f"Steps ({len(m['steps'])})")
        if not m["steps"]:
            self.steps_box.append(lbl("No steps yet. Use Record… or add steps below.", "hint"))
        for i, st in enumerate(m["steps"]):
            self.steps_box.append(self._step_row(m, i, st))

    def _step_row(self, m, i, st):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.add_css_class("step-row")
        for side in ("start", "end"):
            getattr(row, f"set_margin_{side}")(8)
        row.set_margin_top(5)
        row.set_margin_bottom(5)
        row.append(lbl(str(i + 1), "step-idx"))
        t = st["t"]
        if t == "key":
            e = self._validated_entry(st, "key", st["key"], "key combo")
            e.set_hexpand(True)
            row.append(lbl("Key", "fieldname"))
            row.append(e)
            row.append(pill("⌨", "small", lambda: KeyCaptureDialog(self.win, lambda c: e.set_text(c)).present()))
            row.append(self._act_dd(st))
        elif t == "button":
            row.append(lbl("Mouse", "fieldname"))
            cur = BTN_ORDER.index(st["btn"]) if st["btn"] in BTN_ORDER else 0
            dd = dropdown([keys.BTN_LABEL[b] for b in BTN_ORDER], cur, lambda k: self._upd(st, "btn", BTN_ORDER[k]), width=170)
            dd.set_hexpand(True)
            row.append(dd)
            row.append(self._act_dd(st))
        elif t == "delay":
            row.append(lbl("Wait", "fieldname"))
            row.append(spin(st["ms"], 0, 600000, 10, lambda v: self._upd(st, "ms", v), width=120))
            row.append(lbl("ms", "hint"))
            row.append(Gtk.Box(hexpand=True))
        elif t in ("text", "cmd"):
            row.append(lbl("Type" if t == "text" else "Run", "fieldname"))
            e = entry(st["s"], "text to type" if t == "text" else "shell command",
                      lambda v: self._upd(st, "s", v) if v else None)
            e.set_hexpand(True)
            row.append(e)
        elif t == "wheel":
            row.append(lbl("Scroll", "fieldname"))
            row.append(spin(st["v"], -50, 50, 1, lambda v: self._upd(st, "v", v), width=100))
            row.append(lbl("notches (negative = down)", "hint"))
            row.append(Gtk.Box(hexpand=True))
        elif t == "move":
            row.append(lbl("Move", "fieldname"))
            row.append(spin(st["dx"], -5000, 5000, 1, lambda v: self._upd(st, "dx", v), width=100))
            row.append(lbl("×", "hint"))
            row.append(spin(st["dy"], -5000, 5000, 1, lambda v: self._upd(st, "dy", v), width=100))
            row.append(lbl("px", "hint"))
            row.append(Gtk.Box(hexpand=True))
        up = pill("↑", "small", lambda: self._move(m, i, -1))
        dn = pill("↓", "small", lambda: self._move(m, i, +1))
        up.set_sensitive(i > 0)
        dn.set_sensitive(i < len(m["steps"]) - 1)
        row.append(up)
        row.append(dn)
        row.append(pill("✕", "small danger", lambda: self._remove(m, i)))
        return row

    def _act_dd(self, st):
        ids = [k for k, _ in ACTS]
        return dropdown([n for _, n in ACTS], ids.index(st.get("act", "tap")), lambda k: self._upd(st, "act", ids[k]), width=110)

    def _validated_entry(self, st, field_name, value, what):
        e = entry(value, what)

        def changed(w):
            if self._building:
                return
            trial = dict(st, **{field_name: w.get_text().strip()})
            if store._check_step(trial):
                w.add_css_class("error")
                return
            w.remove_css_class("error")
            self._upd(st, field_name, trial[field_name])
        e.connect("changed", changed)
        return e

    # ---- edits -------------------------------------------------------------------------------
    def _upd(self, st, key, value):
        if self._building:
            return
        st[key] = value
        self.ctx.save(delay_ms=400)

    def _set(self, m, key, value):
        if self._building:
            return
        m[key] = value
        self.ctx.save(delay_ms=300)

    def _set_name(self, m, text):
        if self._building:
            return
        m["name"] = text.strip() or m["id"]
        self.ctx.save(delay_ms=400)
        self._refresh_list()

    def _set_mode(self, m, mode):
        if self._building:
            return
        m["mode"] = mode
        self.count_field.set_visible(mode == "count")
        self.ctx.save()
        self._refresh_list()

    def _add_step(self, m, kind):
        m["steps"].append(new_step(kind))
        self.ctx.save()
        self._fill_steps(m)
        self._refresh_list()

    def _remove(self, m, i):
        del m["steps"][i]
        self.ctx.save()
        self._fill_steps(m)
        self._refresh_list()

    def _move(self, m, i, d):
        j = i + d
        if 0 <= j < len(m["steps"]):
            m["steps"][i], m["steps"][j] = m["steps"][j], m["steps"][i]
            self.ctx.save()
            self._fill_steps(m)

    def _new(self):
        d = self.ctx.data
        ids = {m["id"] for m in d["macros"]}
        name, n = "New macro", 2
        while name in [m["name"] for m in d["macros"]]:
            name, n = f"New macro {n}", n + 1
        m = {"id": store.slugify(name, ids), "name": name, "mode": "once", "count": 1, "steps": []}
        d["macros"].append(m)
        self.ctx.save()
        self.sel = m["id"]
        self.refresh()

    def _duplicate(self, m):
        d = self.ctx.data
        c = copy.deepcopy(m)
        c["name"] = f"{m['name']} copy"
        c["id"] = store.slugify(c["name"], {x["id"] for x in d["macros"]})
        d["macros"].append(c)
        self.ctx.save()
        self.sel = c["id"]
        self.refresh()

    def _delete(self, m):
        users = [(p["name"], b) for p in self.ctx.data["profiles"] for b, a in p["assignments"].items()
                 if a.get("type") == "macro" and a.get("id") == m["id"]]
        dlg = Gtk.AlertDialog()
        dlg.set_message(f"Delete “{m['name']}”?")
        dlg.set_detail((f"It is assigned to {len(users)} button(s); those go back to default. " if users else "")
                       + "A backup is kept in Settings.")
        dlg.set_buttons(["Cancel", "Delete"])
        dlg.set_cancel_button(0)
        dlg.set_default_button(0)

        def done(d, res):
            try:
                if d.choose_finish(res) != 1:
                    return
            except Exception:  # noqa: BLE001
                return
            self.delete_now(m)
        dlg.choose(self.win, None, done)

    def delete_now(self, m):
        data = self.ctx.data
        data["macros"] = [x for x in data["macros"] if x["id"] != m["id"]]
        for p in data["profiles"]:
            for b, a in list(p["assignments"].items()):
                if a.get("type") == "macro" and a.get("id") == m["id"]:
                    del p["assignments"][b]
        self.ctx.save()
        self.refresh()

    # ---- run / record ----------------------------------------------------------------------------
    def _test(self, m):
        self.ctx.save()
        ok, res = self.ctx.call("run_macro", id=m["id"])
        self.ctx.toast("Running… use Stop to cancel a repeating macro" if ok else f"Engine not reachable: {res}", not ok)

    def _abort(self):
        ok, res = self.ctx.call("abort_macros")
        self.ctx.toast("Stopped" if ok else f"Engine not reachable: {res}", not ok)

    def _record(self, m):
        if not self.ctx.engine_up:
            self.ctx.toast("Recording needs the engine running (Settings → Engine).", True)
            return
        RecordDialog(self.win, self.ctx, lambda steps: self._recorded(m, steps)).present()

    def _recorded(self, m, steps):
        if not steps:
            self.ctx.toast("Nothing was recorded")
            return
        m["steps"].extend(steps)
        self.ctx.save()
        self._fill_steps(m)
        self._refresh_list()
        self.ctx.toast(f"Added {len(steps)} recorded steps")


class RecordDialog(Gtk.Window):
    def __init__(self, parent, ctx, on_done):
        super().__init__(transient_for=parent, modal=False, resizable=False, decorated=False)
        self.add_css_class("prox")
        self.ctx, self.on_done = ctx, on_done
        self._left = 3
        box = vbox(spacing=12)
        for side in ("start", "end"):
            getattr(box, f"set_margin_{side}")(28)
        box.set_margin_top(24)
        box.set_margin_bottom(22)
        box.append(lbl("Record a macro", "heading2"))
        self.msg = lbl("", "title")
        self.msg.set_size_request(360, -1)
        box.append(self.msg)
        self.sub = lbl("Recording starts after the countdown. Switch to any app, do your sequence, then come back "
                       "and press Stop. Everything you type or click meanwhile is also sent to that app.", "hint", wrap=True)
        box.append(self.sub)
        self.moves = Gtk.CheckButton(label="Also record mouse movement")
        box.append(self.moves)
        self.stop_btn = pill("Cancel", "", self._cancel)
        self.go_btn = pill("Start", "primary", self._start)
        bar = hbox(Gtk.Box(hexpand=True), self.stop_btn, self.go_btn, spacing=8)
        box.append(bar)
        self.set_child(box)
        self._timer = 0
        self._recording = False
        self.msg.set_label("Ready")
        self.connect("close-request", self._on_close)

    def _start(self):
        self.go_btn.set_sensitive(False)
        self.moves.set_sensitive(False)
        self._tick()
        self._timer = GLib.timeout_add(1000, self._tick)

    def _tick(self):
        if self._left > 0:
            self.msg.set_label(f"Starting in {self._left}…")
            self._left -= 1
            return True
        self._timer = 0
        ok, res = self.ctx.call("record_start", moves=self.moves.get_active())
        if not ok:
            self.ctx.toast(f"Could not start recording: {res}", True)
            self.close()
            return False
        self.msg.set_label("● Recording")
        self.stop_btn.set_label("Stop")
        self._recording = True
        return False

    def _on_close(self, *_):
        """However the dialog closes, never leave the recorder running."""
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._recording:
            self._recording = False
            ok, steps = self.ctx.call("record_stop")
            if ok:
                self.on_done(steps)
        return False

    def _cancel(self):
        self.close()
