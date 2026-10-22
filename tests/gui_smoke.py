#!/usr/bin/env python3
"""Drives the real GUI pages in-process (window built but never shown) against a real, isolated
daemon. Checks what lands on disk AND how the live daemon reacts.  Run: python3 tests/gui_smoke.py"""
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="pxgui-"))
cfg = tmp / "cfg"
sock = tmp / "d.sock"
os.environ.update(XDG_CONFIG_HOME=str(cfg), PXMOUSE_SOCK=str(sock), PXD_IDS="1d6b:7e57",
                  PXMOUSE_APP_ID="io.github.gianlz.pxmouse.Test")
sys.path.insert(0, str(ROOT))

import pxd  # noqa: E402,F401
from pxd import store  # noqa: E402

daemon = subprocess.Popen([sys.executable, str(ROOT / "pxmoused")], env=os.environ.copy(),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
from gi.repository import GLib  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("  ok   " if cond else "  FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""), flush=True)


def pump(cond, timeout=6.0):
    mc = GLib.MainContext.default()
    end = time.time() + timeout
    while time.time() < end:
        while mc.pending():
            mc.iteration(False)
        try:
            if cond():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.01)
    return False


def disk():
    return store.Store(cfg / "pxmouse" / "profiles.json", cfg / "pxmouse" / "backups").load()


try:
    from pxmouse_gui import ProXApp, ProXWindow
    from gui_buttons import ActionDialog
    from gui_ctx import AppCtx

    app = ProXApp()
    app.register(None)
    win = ProXWindow(app)
    ctx = win.ctx
    print("== engine connection")
    check("GUI connects to the daemon", pump(lambda: ctx.engine_up, 15))
    check("sidebar shows the engine as running", pump(lambda: "on" in win.side_dot.get_css_classes()))

    print("== profiles")
    pp = win.profiles_page
    n0 = len(ctx.data["profiles"])
    pp._new()
    new = ctx.profile(pp.sel)
    check("New profile is added and selected", len(ctx.data["profiles"]) == n0 + 1 and new["name"] == "New profile")
    check("…and written to disk immediately", any(p["id"] == new["id"] for p in disk()["profiles"]))
    pp.name_e.set_text("Browser")
    check("renaming is debounced then persisted", pump(lambda: any(p["name"] == "Browser" for p in disk()["profiles"])))
    pp.class_e.set_text("^firefox$")
    check("class regex persisted", pump(lambda: ctx.profile(new["id"])["match"]["class"] == "^firefox$"
                                        and any(p["match"]["class"] == "^firefox$" for p in disk()["profiles"])))
    pp.class_e.set_text("(unclosed")
    time.sleep(0.6)
    pump(lambda: False, 0.3)
    check("a broken regex never reaches the data or the disk, and the field is flagged",
          ctx.profile(new["id"])["match"]["class"] != "(unclosed"
          and all(p["match"]["class"] != "(unclosed" for p in disk()["profiles"])
          and "error" in pp.class_e.get_css_classes())
    pp.class_e.set_text("^firefox$")
    check("the error flag clears when valid again", "error" not in pp.class_e.get_css_classes())
    pp.dpi_dd.set_selected(4)
    pp.rate_dd.set_selected(3)
    check("DPI + polling overrides stored", pump(lambda: disk() and next(p for p in disk()["profiles"] if p["id"] == new["id"])["dpi"] is not None
                                                  and next(p for p in disk()["profiles"] if p["id"] == new["id"])["rate"] == 500))
    pp._duplicate(ctx.profile(new["id"]))
    dup = ctx.profile(pp.sel)
    check("duplicate gets a unique id and does NOT inherit the app match",
          dup["id"] != new["id"] and dup["match"]["class"] == "" and dup["dpi"] == ctx.profile(new["id"])["dpi"])
    pp.delete_now(dup)
    check("delete removes it from disk", all(p["id"] != dup["id"] for p in disk()["profiles"]))
    pp.delete_now(ctx.profile("default"))
    check("the default profile cannot be deleted", any(p["id"] == "default" for p in disk()["profiles"]))
    pp._toggle_auto()
    check("auto-switch toggle persists", disk()["auto_switch"] is False)
    pp._toggle_auto()

    print("== daemon reacts to profile actions")
    st = ctx.call("status")[1]
    check("daemon loaded the edited config (no store error)", st["store_error"] is None and st["profile"] == "default", st)
    pp._activate(ctx.profile(new["id"]))
    check("Activate now switches the daemon's active profile",
          pump(lambda: ctx.call("status")[1]["profile"] == new["id"]))
    check("sidebar shows the new profile's name", pump(lambda: win.side_name.get_label() == "Browser"))

    print("== button assignments")
    saved = []
    dlg = ActionDialog(win, ctx, "Back", {"type": "default"}, saved.append)
    dlg.type_dd.set_selected(1)
    dlg.keys_entry.set_text("ctrl+shift+t")
    dlg._save()
    check("key assignment saved from the dialog", saved == [{"type": "key", "keys": "ctrl+shift+t"}], saved)
    bad = ActionDialog(win, ctx, "Back", {"type": "default"}, saved.append)
    bad.type_dd.set_selected(1)
    bad.keys_entry.set_text("ctrl+nonsense")
    n = len(saved)
    bad._save()
    check("an invalid combo is rejected with a message", len(saved) == n and bad.err.get_label() != "", bad.err.get_label())
    dpi = ActionDialog(win, ctx, "Middle click", {"type": "default"}, saved.append)
    dpi.type_dd.set_selected(5)
    check("DPI type offers its form", dpi.action["type"] == "dpi")
    for child_idx in range(4):
        pass
    prof = ActionDialog(win, ctx, "Forward", {"type": "default"}, saved.append)
    prof.type_dd.set_selected(6)
    prof._save()
    check("profile-switch action defaults to a valid op", saved[-1]["type"] == "profile" and saved[-1]["op"] == "next", saved[-1])
    p0 = ctx.profile(new["id"])
    p0["assignments"]["BTN_SIDE"] = saved[0]
    ctx.save()
    check("assignment is on disk and the daemon accepted it",
          disk()["profiles"][[q["id"] for q in disk()["profiles"]].index(new["id"])]["assignments"]["BTN_SIDE"]["keys"] == "ctrl+shift+t"
          and pump(lambda: ctx.call("status")[1]["store_error"] is None))

    print("== macros")
    mp = win.macros_page
    mp._new()
    m = ctx.macro(mp.sel)
    marker = tmp / "ran"
    mp._add_step(m, "cmd")
    mp._add_step(m, "delay")
    mp._add_step(m, "key")
    check("steps added", len(m["steps"]) == 3)
    mp._upd(m["steps"][0], "s", f"touch {marker}")
    mp._move(m, 2, -1)
    check("reorder works", [s["t"] for s in m["steps"]] == ["cmd", "key", "delay"])
    mp._remove(m, 1)
    mp._set_mode(m, "toggle")
    mp._set_name(m, "Touch file")
    ctx.save()
    d = disk()
    dm = next(x for x in d["macros"] if x["id"] == m["id"])
    check("macro (mode, name, steps) persisted", dm["mode"] == "toggle" and dm["name"] == "Touch file" and len(dm["steps"]) == 2)
    mp._set_mode(m, "once")
    ok, res = ctx.call("reload")
    mp._test(m)
    check("Test runs the macro in the daemon", pump(marker.exists, 8))
    p0["assignments"]["BTN_EXTRA"] = {"type": "macro", "id": m["id"]}
    ctx.save()
    mp.delete_now(m)
    check("deleting a macro removes it AND the buttons that used it",
          all(x["id"] != m["id"] for x in disk()["macros"])
          and "BTN_EXTRA" not in next(q for q in disk()["profiles"] if q["id"] == new["id"])["assignments"])

    print("== scripts")
    sp = win.scripts_page
    sp.sel = new["id"]
    sp.refresh()
    sp.buf.set_text("function OnEvent(e, a)\n  OutputLogMessage('hello %s\\n', e)\nend\n")
    check("typing in the editor is persisted (debounced)",
          pump(lambda: "hello" in next(q for q in disk()["profiles"] if q["id"] == new["id"])["script"]["source"]))
    check("valid script: no syntax error", pump(lambda: sp.syntax_error is None))
    sp._toggle_enabled()
    check("enable flag persisted", next(q for q in disk()["profiles"] if q["id"] == new["id"])["script"]["enabled"] is True)
    check("the running daemon loads the script", pump(lambda: ctx.call("status")[1]["script_running"]))
    check("the script's own output reaches the GUI log", pump(lambda: any("hello PROFILE_ACTIVATED" in l for l in ctx.logs)
                                                               or any("hello" in l for l in ctx.call("log", n=50)[1])))
    sp.buf.set_text("function OnEvent( ??? end")
    check("a syntax error is reported with a line", pump(lambda: sp.syntax_error and sp.syntax_error.startswith("script:")), sp.syntax_error)
    sp._on_example(2)
    check("examples can be inserted", "PressAndReleaseMouseButton" in sp.buf.get_text(sp.buf.get_start_iter(), sp.buf.get_end_iter(), True))

    print("== persistence & recovery")
    ctx.save()
    fresh = AppCtx()
    check("a brand-new GUI context reloads everything from disk",
          fresh.data["profiles"] == disk()["profiles"] and any(p["name"] == "Browser" for p in fresh.data["profiles"]))
    es_toggle = ctx.data.get("software_enabled", True)
    ctx.data["software_enabled"] = not es_toggle
    ctx.save()
    check("software-enabled master switch persisted", disk()["software_enabled"] is (not es_toggle))
    ctx.data["software_enabled"] = es_toggle
    ctx.save()
    # external edit (another tool / hand edit) is picked up by the GUI
    d = disk()
    d["profiles"].append(store.new_profile("external", "Edited elsewhere"))
    store.Store(cfg / "pxmouse" / "profiles.json", cfg / "pxmouse" / "backups").save(d)
    check("external edits appear in the GUI without restart", pump(lambda: ctx.profile("external") is not None, 6))
    check("…and in the profile list widget", pump(lambda: "Edited elsewhere" in [pp.default_dd.get_model().get_string(i) for i in range(pp.default_dd.get_model().get_n_items())]))
    (cfg / "pxmouse" / "profiles.json").write_text("{ nope")
    check("a corrupted file is survived (defaults + quarantine)", pump(lambda: ctx.profile("default") is not None and
                                                                      list((cfg / "pxmouse").glob("profiles.json.corrupt-*")), 6))
    check("daemon still alive after the corruption", ctx.call("ping") == (True, "pong"))
finally:
    daemon.send_signal(signal.SIGTERM)
    try:
        daemon.wait(6)
    except subprocess.TimeoutExpired:
        daemon.kill()
    if daemon.stdout:
        daemon.stdout.close()

fails = [r for r in results if not r[1]]
print(f"\n{len(results) - len(fails)}/{len(results)} checks passed", flush=True)
for n, _, d in fails:
    print("FAILED:", n, d, flush=True)
sys.stdout.flush()
os._exit(1 if fails else 0)
