"""Settings → Engine: service control, master switch, panic, backups / import / export."""
import os
import subprocess
import sys
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from gui_common import dropdown, hbox, lbl, pill, set_options, vbox  # noqa: E402
from pxd import store  # noqa: E402

SERVICE = "pxmouse.service"
UNIT_DIR = Path.home() / ".config" / "systemd" / "user"
ROOT = Path(__file__).resolve().parent


def unit_text():
    return f"""[Unit]
Description=PRO X mouse engine (profiles, macros, Lua scripting)

[Service]
ExecStart={sys.executable} {ROOT / 'pxmoused'}
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
"""


def systemctl(*args, timeout=8):
    try:
        r = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as ex:
        return False, str(ex)


def unit_installed():
    return (UNIT_DIR / SERVICE).exists()


def unit_enabled():
    ok, out = systemctl("is-enabled", SERVICE)
    return ok and out.strip() == "enabled"


def _fmt_backup(path):
    stem = path.stem                                   # profiles-20261022-180511-123456
    try:
        t = time.strptime(stem.split("-")[1] + stem.split("-")[2], "%Y%m%d%H%M%S")
        return time.strftime("%d %b %Y, %H:%M:%S", t)
    except (IndexError, ValueError):
        return stem


class EngineSection(Gtk.Box):
    def __init__(self, ctx, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.ctx, self.win = ctx, window
        self.set_margin_top(28)

        h = lbl("Engine", "kv-k")
        self.append(h)
        self.dot = Gtk.Box()
        self.dot.add_css_class("dot")
        self.dot.set_valign(Gtk.Align.CENTER)
        self.state_lbl = lbl("", "kv-v", wrap=True)
        self.state_lbl.set_hexpand(True)
        self.append(hbox(self.dot, self.state_lbl, spacing=10))
        self.detail = lbl("", "hint", wrap=True)
        self.append(self.detail)

        self.start_btn = pill("Start", "primary", lambda: self._svc("start"))
        self.stop_btn = pill("Stop", "", lambda: self._svc("stop"))
        self.restart_btn = pill("Restart", "", lambda: self._svc("restart"))
        self.install_btn = pill("Install & start at login", "primary", self._install)
        self.uninstall_btn = pill("Remove service", "danger", self._uninstall)
        self.append(hbox(self.install_btn, self.start_btn, self.stop_btn, self.restart_btn, self.uninstall_btn, spacing=8))

        self.sw_btn = pill("", "", self._toggle_software)
        panic = pill("Release everything", "danger", self._panic)
        row = hbox(self.sw_btn, panic, spacing=8)
        self.append(row)
        self.append(lbl("Software assignments, macros and scripts route the mouse through a virtual device only while a "
                        "profile needs it. With them off, or with nothing remapped, the mouse stays fully native.",
                        "hint", wrap=True))

        # ---- backups
        h2 = lbl("Backup & restore", "kv-k")
        h2.set_margin_top(18)
        self.append(h2)
        self.backup_dd = dropdown([], width=230)
        self.restore_btn = pill("Restore", "", self._restore)
        self.append(hbox(pill("Export…", "", self._export), pill("Import…", "", self._import),
                         lbl("or", "hint"), self.backup_dd, self.restore_btn, spacing=8))
        self.append(lbl(f"Every save keeps the previous version (last {store.KEEP_BACKUPS}). Config file: "
                        f"{store.STORE_PATH}", "hint", wrap=True))
        self._backups = []

        ctx.on_status.append(lambda st: self.refresh())
        ctx.on_data.append(self.refresh)
        GLib.timeout_add(4000, self._poll_service)
        self._service_state = ("", False)
        self.refresh()

    # ---- state ---------------------------------------------------------------------------------------
    def _poll_service(self):
        self.refresh()
        return True

    def refresh(self):
        up, st = self.ctx.engine_up, self.ctx.status
        installed = unit_installed()
        self.dot.remove_css_class("on")
        self.dot.remove_css_class("warn")
        if up:
            self.dot.add_css_class("on")
            grab = "software assignments active (mouse routed through the virtual device)" if st.get("grabbed") \
                else "native input (nothing needs the virtual device right now)"
            self.state_lbl.set_label(f"Running · profile “{st.get('profile_name')}”")
            dev = st.get("device") or "mouse not found"
            track = st.get("window_backend")
            self.detail.set_label(f"{dev} · {grab}" + (f" · app tracking: {track}" if track else "")
                                  + (f" · script error: {st['script_error']}" if st.get("script_error") else ""))
        else:
            self.dot.add_css_class("warn")
            self.state_lbl.set_label("Not running" if installed else "Not installed")
            self.detail.set_label("Macros, per-app profiles, remapped buttons and Lua need the engine. "
                                  "The Device page works without it." if installed else
                                  "Install the service so the engine starts with your session.")
        self.install_btn.set_visible(not installed)
        self.uninstall_btn.set_visible(installed)
        self.start_btn.set_visible(installed and not up)
        self.stop_btn.set_visible(installed and up)
        self.restart_btn.set_visible(installed and up)
        on = self.ctx.data.get("software_enabled", True)
        self.sw_btn.set_label("Software assignments: On" if on else "Software assignments: Off")
        (self.sw_btn.add_css_class if on else self.sw_btn.remove_css_class)("on")
        self._backups = self.ctx.store.backups()
        set_options(self.backup_dd, [_fmt_backup(b) for b in self._backups] or ["No backups yet"])
        self.restore_btn.set_sensitive(bool(self._backups))

    # ---- actions -------------------------------------------------------------------------------------------
    def _svc(self, action):
        ok, out = systemctl(action, SERVICE)
        self.ctx.toast(f"Engine {action}: {'ok' if ok else out}", not ok)
        GLib.timeout_add(900, lambda: self.refresh() or False)

    def _install(self):
        try:
            UNIT_DIR.mkdir(parents=True, exist_ok=True)
            (UNIT_DIR / SERVICE).write_text(unit_text())
        except OSError as ex:
            self.ctx.toast(f"Could not write the service file: {ex}", True)
            return
        ok1, o1 = systemctl("daemon-reload")
        ok2, o2 = systemctl("enable", "--now", SERVICE)
        self.ctx.toast("Engine installed and started" if ok1 and ok2 else f"Install failed: {o1 or o2}", not (ok1 and ok2))
        GLib.timeout_add(1200, lambda: self.refresh() or False)

    def _uninstall(self):
        systemctl("disable", "--now", SERVICE)
        try:
            (UNIT_DIR / SERVICE).unlink(missing_ok=True)
        except OSError:
            pass
        systemctl("daemon-reload")
        self.ctx.toast("Engine service removed (your profiles are kept)")
        GLib.timeout_add(900, lambda: self.refresh() or False)

    def _toggle_software(self):
        self.ctx.data["software_enabled"] = not self.ctx.data.get("software_enabled", True)
        self.ctx.save()
        self.refresh()

    def _panic(self):
        ok, res = self.ctx.call("panic")
        if ok:
            self.ctx.call("resume")
        self.ctx.toast("Everything released; the mouse is back with the system" if ok else f"Engine not reachable: {res}", not ok)

    def _export(self):
        dlg = Gtk.FileDialog()
        dlg.set_initial_name(f"pxmouse-profiles-{time.strftime('%Y%m%d')}.json")

        def done(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                return
            try:
                self.ctx.save()
                self.ctx.store.export_to(f.get_path())
                self.ctx.toast(f"Exported to {f.get_path()}")
            except OSError as ex:
                self.ctx.toast(f"Export failed: {ex}", True)
        dlg.save(self.win, None, done)

    def _import(self):
        dlg = Gtk.FileDialog()

        def picked(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                return
            self._ask_import(f.get_path())
        dlg.open(self.win, None, picked)

    def _ask_import(self, path):
        a = Gtk.AlertDialog()
        a.set_message("Import profiles")
        a.set_detail("Merge adds the file's profiles and macros to yours (names are kept unique). "
                     "Replace swaps everything for the file's contents. A backup is made either way.")
        a.set_buttons(["Cancel", "Merge", "Replace"])
        a.set_cancel_button(0)
        a.set_default_button(1)

        def done(d, res):
            try:
                choice = d.choose_finish(res)
            except GLib.Error:
                return
            if choice == 0:
                return
            try:
                self.ctx.data = self.ctx.store.import_from(path, merge=(choice == 1))
            except (ValueError, OSError) as ex:
                self.ctx.toast(str(ex), True)
                return
            self.ctx._mtime = self.ctx.store.mtime()
            for cb in list(self.ctx.on_data):
                cb()
            self.ctx.toast("Imported")
        a.choose(self.win, None, done)

    def _restore(self):
        i = self.backup_dd.get_selected()
        if not self._backups or i >= len(self._backups):
            return
        b = self._backups[i]
        a = Gtk.AlertDialog()
        a.set_message(f"Restore the version from {_fmt_backup(b)}?")
        a.set_detail("Your current profiles are backed up first, so this can be undone.")
        a.set_buttons(["Cancel", "Restore"])
        a.set_cancel_button(0)
        a.set_default_button(0)

        def done(d, res):
            try:
                if d.choose_finish(res) != 1:
                    return
            except GLib.Error:
                return
            try:
                self.ctx.data = self.ctx.store.restore(b)
            except (ValueError, OSError) as ex:
                self.ctx.toast(f"Restore failed: {ex}", True)
                return
            self.ctx._mtime = self.ctx.store.mtime()
            for cb in list(self.ctx.on_data):
                cb()
            self.ctx.toast("Restored")
        a.choose(self.win, None, done)
