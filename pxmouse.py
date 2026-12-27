#!/usr/bin/env python3
"""pxmouse -- control a Logitech PRO X mouse on Linux.

Two halves, one command:
  * hardware commands talk HID++ 2.0 to /dev/hidraw directly (read-only unless --write)
  * daemon commands talk to the running pxmoused over its socket (profiles, macros,
    scripts, status, and a Waybar/status-bar JSON module)

Run `pxmouse <command> --help` for the options of any subcommand.
"""
import argparse
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).parent

HARDWARE_CMDS = ("nodes", "info", "features", "battery", "profiles", "monitor", "dpi", "rate", "decode")
DAEMON_CMDS = ("status", "watch", "profile", "auto", "software", "macro", "panic", "resume", "reload",
               "log", "waybar", "doctor")


# =============================================================================== hardware (HID++)
def cmd_nodes(a, d=None):
    from hidpp import find_nodes
    for p, vid, pid, h in find_nodes():
        print(f"{p}  {vid:04x}:{pid:04x}  hid++={'yes' if h else 'no'}")


def cmd_info(a, d):
    from hidpp import HidppError
    mj, mn = d.protocol()
    print(f"node      {d.path}  (device index {d.index})")
    print(f"protocol  HID++ {mj}.{mn}")
    print(f"name      {d.name()}")
    for kind, nm, ver, build in d.fw_versions():
        print(f"fw        kind={kind} {nm} {ver} {build}")
    try:
        print("battery  ", d.battery())
    except HidppError as e:
        print("battery   n/a:", e)
    print(f"dpi       {d.dpi_get()} (current, default)")
    print(f"rate      {1000 // d.rate_get()} Hz  (supported: {[1000 // m for m in d.rate_list()]})")


def cmd_features(a, d):
    print(" idx  id      flags  name")
    for i, fid, fl, nm in d.feature_table():
        print(f" {i:02x}   {fid:04x}    {fl:02x}     {nm}")


def cmd_battery(a, d):
    print(d.battery())


def cmd_dpi(a, d):
    if a.action == "get":
        cur, dflt = d.dpi_get()
        print(f"current {cur}  default {dflt}")
        lst = d.dpi_list()
        print(f"range   {lst[0]}..{lst[-1]}  ({len(lst)} steps)")
    else:
        need_write(a)
        d.dpi_set(int(a.value))
        print("set; now", d.dpi_get()[0])


def cmd_rate(a, d):
    if a.action == "get":
        print(f"{1000 // d.rate_get()} Hz")
    else:
        need_write(a)
        d.rate_set(1000 // int(a.value))
        print("set; now", 1000 // d.rate_get(), "Hz")


def cmd_profiles(a, d):
    from hidpp import HidppError
    info = d.profiles_info()
    print(json.dumps(info, indent=2))
    print("mode:", {1: "onboard", 2: "host"}.get(d.profiles_mode()))
    out = HERE / "captures" / f"profiles-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(exist_ok=True)
    sectors = {}
    for s in range(info["sector_count"]):
        try:
            sectors[s] = d.dump_sector(s, info["sector_size"]).hex()
        except HidppError as e:
            sectors[s] = f"error: {e}"
    out.write_text(json.dumps({"info": info, "sectors": sectors}, indent=1))
    print("dumped ->", out)


def cmd_monitor(a, d):
    from hidpp_decode import decode
    print("listening (ctrl-c to stop)...")
    fmap = {}
    try:
        for i, fid, fl, nm in d.feature_table():
            fmap[i] = nm
    except Exception:  # noqa: BLE001 - best effort
        pass
    t0 = time.time()
    while True:
        r = d.read(1.0)
        if r:
            print(f"{time.time() - t0:8.3f}  {r.hex()}  {decode(r, fmap)}")


def cmd_decode(a, d=None):
    from hidpp_decode import decode
    print(decode(bytes.fromhex("".join(a.hex))))


def need_write(a):
    if not a.write:
        sys.exit("refusing to write without --write")


# =============================================================================== daemon helpers
def _client():
    from pxd import ipc
    return ipc.Client(timeout=4.0)


def _call(cmd, **args):
    try:
        return _client().call(cmd, **args)
    except ConnectionError as ex:
        sys.exit(f"pxmouse: {ex}. Start it with: systemctl --user start pxmouse")
    except RuntimeError as ex:
        sys.exit(f"pxmouse: {ex}")


def _store():
    from pxd import store
    cfg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "pxmouse"
    return store.Store(cfg / "profiles.json", cfg / "backups")


def _battery_percent(b):
    if isinstance(b, dict) and isinstance(b.get("percent"), int):
        return b["percent"]
    return None


def _battery_text(b):
    if not b:
        return "n/a"
    if isinstance(b, dict):
        if isinstance(b.get("percent"), int):
            st = b.get("status")
            return f"{b['percent']}%" + (f" ({st})" if isinstance(st, str) and st else "")
        if isinstance(b.get("millivolts"), int):
            return f"{b['millivolts'] / 1000:.2f} V"
    return str(b)


def _resolve(items, ref, kind):
    """Find a profile or macro by id, then by (case-insensitive) name."""
    if not ref:
        sys.exit(f"pxmouse: {kind} name or id required")
    for it in items:
        if it["id"] == ref:
            return it
    low = ref.lower()
    for it in items:
        if (it.get("name") or "").lower() == low:
            return it
    names = ", ".join(f"{it['id']} ({it.get('name', it['id'])})" for it in items) or "none defined"
    sys.exit(f"pxmouse: no {kind} named {ref!r}; available: {names}")


def _status_lines(st):
    hid = st.get("hid") or {}
    win = st.get("window") or ["", ""]
    lines = [
        f"device     {st.get('device') or 'not connected'}",
        f"profile    {st.get('profile_name')} ({st.get('profile')})",
        f"window     {win[0] or '-'}" + (f" — {win[1]}" if win[1] else "")
        + (f"   [{st.get('window_backend')}]" if st.get("window_backend") else ""),
        f"mouse      grab {'on' if st.get('grabbed') else 'off'} · software assignments "
        f"{'on' if st.get('software_enabled', True) else 'off'} · auto-switch {'on' if st.get('auto_switch') else 'off'}",
    ]
    if hid.get("connected"):
        bits = []
        if hid.get("dpi"):
            bits.append(f"{hid['dpi']} DPI")
        if hid.get("rate_hz"):
            bits.append(f"{hid['rate_hz']} Hz")
        bits.append(f"battery {_battery_text(hid.get('battery'))}")
        lines.append("hardware   " + " · ".join(bits))
    if st.get("script_running") or st.get("script_error"):
        lines.append("script     " + (f"error: {st['script_error']}" if st.get("script_error") else "running"))
    if st.get("macros_running"):
        lines.append("macros     running: " + ", ".join(st["macros_running"]))
    if st.get("recording"):
        lines.append("recording  input capture active")
    return lines


def _status_brief(st):
    hid = st.get("hid") or {}
    win = st.get("window") or ["", ""]
    pct = _battery_percent(hid.get("battery"))
    bits = [str(st.get("profile_name") or st.get("profile") or "-")]
    if win[0]:
        bits.append(win[0])
    if hid.get("connected") and hid.get("dpi"):
        bits.append(f"{hid['dpi']} DPI")
    if pct is not None:
        bits.append(f"{pct}%")
    bits.append("grabbed" if st.get("grabbed") else "native")
    if st.get("script_error"):
        bits.append("script error")
    return " | ".join(bits)


# =============================================================================== daemon commands
def cmd_status(a):
    st = _call("status")
    if a.json:
        print(json.dumps(st, indent=2))
    else:
        print("\n".join(_status_lines(st)))


def cmd_watch(a):
    from pxd import ipc

    def show(st):
        print(json.dumps(st) if a.json else _status_brief(st), flush=True)

    show(_call("status"))
    stop = threading.Event()
    try:
        ipc.subscribe(lambda m: show(m["status"]) if m.get("event") == "state" else (
            print(m["line"], flush=True) if m.get("event") == "log" and a.logs else None), stop=stop)
    except ConnectionError as ex:
        sys.exit(f"pxmouse: {ex}")
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()


def cmd_profile(a):
    s = _store()
    if a.action == "list":
        data = s.load()
        active = None
        if not a.offline:
            try:
                active = _client().call("status").get("profile")
            except (ConnectionError, RuntimeError):
                pass                     # listing works without the daemon; no active marker then
        for p in data["profiles"]:
            mark = "*" if p["id"] == active else " "
            extra = []
            m = p.get("match") or {}
            if m.get("class"):
                extra.append(f"class≈{m['class']}")
            if m.get("title"):
                extra.append(f"title≈{m['title']}")
            if p.get("dpi"):
                extra.append(f"{p['dpi']} DPI")
            if p.get("rate"):
                extra.append(f"{p['rate']} Hz")
            print(f"{mark} {p['id']:<16} {p['name']}" + (f"  ({', '.join(extra)})" if extra else ""))
        return
    if a.action == "use":
        p = _resolve(s.load()["profiles"], a.ref, "profile")
        _call("activate", id=p["id"])
        print(f"profile: {p['name']} ({p['id']})")
        return
    if a.action in ("next", "prev"):
        _call("profile_op", op=a.action)
        return
    sys.exit(f"pxmouse: unknown profile action {a.action!r}")


def _toggle_setting(a, key, label):
    s = _store()
    d = s.load()
    cur = bool(d.get(key, True))
    if a.value is None:
        print(f"{label}: {'on' if cur else 'off'}")
        return
    new = (not cur) if a.value == "toggle" else (a.value == "on")
    if new != cur:
        d[key] = new
        s.save(d)
    print(f"{label}: {'on' if new else 'off'}")


def cmd_auto(a):
    _toggle_setting(a, "auto_switch", "auto-switch")


def cmd_software(a):
    _toggle_setting(a, "software_enabled", "software assignments")


def cmd_macro(a):
    macros = _store().load().get("macros", [])
    if a.action == "list":
        if not macros:
            print("no macros defined")
            return
        for m in macros:
            steps = len(m.get("steps") or [])
            print(f"{m['id']:<16} {m.get('name', m['id']):<24} {m.get('mode', 'once'):<7} {steps} step{'s' if steps != 1 else ''}")
        return
    if a.action == "run":
        m = _resolve(macros, a.ref, "macro")
        ok = _call("run_macro", id=m["id"])
        print(f"started: {m.get('name', m['id'])}" if ok else f"not started (busy or invalid): {m.get('name', m['id'])}")
        return
    if a.action == "abort":
        _call("abort_macros")
        print("macros aborted")
        return
    sys.exit(f"pxmouse: unknown macro action {a.action!r}")


def cmd_panic(a):
    _call("panic")
    print("released: macros stopped, script stopped, mouse back with the system")


def cmd_resume(a):
    _call("resume")
    print("resumed: software assignments re-enabled")


def cmd_reload(a):
    _call("reload")
    print("config reloaded")


def cmd_log(a):
    if a.follow:
        from pxd import ipc
        stop = threading.Event()
        try:
            ipc.subscribe(lambda m: print(m["line"], flush=True) if m.get("event") == "log" else None, stop=stop)
        except ConnectionError as ex:
            sys.exit(f"pxmouse: {ex}")
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
        return
    for line in _call("log", n=a.n):
        print(line)


def waybar_payload(st):
    """Waybar/swaybar/i3blocks JSON for a `custom/pxmouse` module."""
    hid = st.get("hid") or {}
    device = st.get("device")
    pct = _battery_percent(hid.get("battery"))
    profile = st.get("profile_name") or st.get("profile") or "-"
    if not device:
        text = "mouse offline"
    elif pct is not None:
        text = f"{pct}% · {profile}"
    else:
        text = profile
    classes = ["pxmouse", "connected" if device else "offline",
               "grabbed" if st.get("grabbed") else "idle",
               "auto" if st.get("auto_switch") else "manual"]
    if st.get("recording"):
        classes.append("recording")
    if st.get("script_error"):
        classes.append("error")
    win = st.get("window") or ["", ""]
    tip = [f"Profile: {profile} ({st.get('profile')})"]
    if win[0] or win[1]:
        tip.append("Window: " + " — ".join(x for x in win if x))
    tip.append(f"Mouse: {device or 'not connected'} · grab {'on' if st.get('grabbed') else 'off'}")
    if hid.get("connected"):
        bits = []
        if hid.get("dpi"):
            bits.append(f"{hid['dpi']} DPI")
        if hid.get("rate_hz"):
            bits.append(f"{hid['rate_hz']} Hz")
        if hid.get("battery"):
            bits.append(f"battery {_battery_text(hid['battery'])}")
        if bits:
            tip.append(" · ".join(bits))
    tip.append(f"Auto-switch: {'on' if st.get('auto_switch') else 'off'} · app tracking: {st.get('window_backend', 'none')}")
    if st.get("script_running") or st.get("script_error"):
        tip.append("Script: " + (f"error: {st['script_error']}" if st.get("script_error") else "running"))
    if st.get("macros_running"):
        tip.append("Macros running: " + ", ".join(st["macros_running"]))
    if st.get("recording"):
        tip.append("Recording input")
    out = {"text": text, "tooltip": "\n".join(tip), "class": classes, "alt": "pxmouse"}
    if pct is not None:
        out["percentage"] = pct
    return out


def cmd_waybar(a):
    print(json.dumps(waybar_payload(_call("status")), ensure_ascii=False))


def cmd_doctor(a):
    """Check everything the engine and hardware page need, with Linux-specific hints."""
    from pxd import store as store_mod, wm
    ok = True
    print(f"python     {sys.version.split()[0]}")

    # daemon
    try:
        st = _client().call("ping")
        print(f"daemon     running ({st})")
    except (ConnectionError, RuntimeError) as ex:
        ok = False
        print(f"daemon     NOT running — start it: systemctl --user start pxmouse  ({ex})")

    # hidraw / permissions
    from hidpp import find_nodes
    nodes = [n for n in find_nodes() if n[3]]
    if not nodes:
        ok = False
        print("hidraw     no Logitech HID++ node found (is the receiver plugged in?)")
    for path, vid, pid, _ in nodes:
        rw = os.access(path, os.R_OK | os.W_OK)
        print(f"hidraw     {path} {vid:04x}:{pid:04x} {'read/write' if rw else 'NOT readable/writable'}")
        if not rw:
            ok = False
            print("           fix: ./install.sh --udev  (installs packaging/70-pxmouse.rules) or add yourself to the input group")
    rules = Path("/etc/udev/rules.d/70-pxmouse.rules")
    print(f"udev rule  {'installed' if rules.exists() else 'not installed (run ./install.sh --udev)'}")

    # uinput
    ui = Path("/dev/uinput")
    if not ui.exists():
        ok = False
        print("uinput     /dev/uinput missing — load the module: sudo modprobe uinput")
    elif not os.access(ui, os.W_OK):
        ok = False
        print("uinput     /dev/uinput not writable — run ./install.sh --udev or join the input group")
    else:
        print("uinput     writable")

    # window tracking
    key = wm.choose_backend()
    print(f"tracking   {key}" + (" (per-app profiles available)" if key != "none" else
                                " — no supported desktop found; per-app profiles stay manual"))
    if key == "none":
        print("           supported: Hyprland, sway/i3, niri, KDE Plasma + kdotool, X11. "
              "Force with PXMOUSE_WM=hypr|i3|niri|kwin|x11|none")

    # config
    s = _store()
    data = s.load()
    print(f"config     {s.path} — {len(data['profiles'])} profiles, {len(data['macros'])} macros"
          + (f" — ERROR: {s.last_error}" if s.last_error else ""))
    if s.last_error:
        ok = False
    if key == "hypr" and not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        print("note       HYPRLAND_INSTANCE_SIGNATURE is not set here; the daemon discovers it by itself, "
              "but commands spawned from macros may need: systemctl --user import-environment HYPRLAND_INSTANCE_SIGNATURE")
    print("result     " + ("all good" if ok else "some checks need attention (see above)"))
    return 0 if ok else 1


# =============================================================================== CLI
def build_parser():
    p = argparse.ArgumentParser(prog="pxmouse", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--node", help="hidraw path (default: auto)")
    p.add_argument("--write", action="store_true", help="allow hardware commands that change the device")
    sp = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help=None, **kw):
        s = sp.add_parser(name, help=help, **kw)
        s.set_defaults(fn=fn)
        return s

    # hardware
    for n, f, h in [("nodes", cmd_nodes, "list Logitech hidraw nodes"),
                    ("info", cmd_info, "name, firmware, battery, DPI, polling rate"),
                    ("features", cmd_features, "the HID++ feature table"),
                    ("battery", cmd_battery, "battery status"),
                    ("profiles", cmd_profiles, "dump onboard profile memory (read-only)"),
                    ("monitor", cmd_monitor, "print incoming HID++ frames")]:
        add(n, f, h)
    for n, f, h in [("dpi", cmd_dpi, "get/set DPI"), ("rate", cmd_rate, "get/set polling rate")]:
        s = add(n, f, h)
        s.add_argument("action", choices=["get", "set"])
        s.add_argument("value", nargs="?")
    s = add("decode", cmd_decode, "decode a captured HID++ frame")
    s.add_argument("hex", nargs="+")

    # daemon
    s = add("status", cmd_status, "engine status")
    s.add_argument("--json", action="store_true")
    s = add("watch", cmd_watch, "live status lines as things change")
    s.add_argument("--json", action="store_true")
    s.add_argument("--logs", action="store_true", help="also print daemon log lines")
    s = add("profile", cmd_profile, "list, switch or cycle profiles")
    s.add_argument("action", nargs="?", default="list", choices=["list", "use", "next", "prev"])
    s.add_argument("ref", nargs="?", help="profile name or id (for 'use')")
    s.add_argument("--offline", action="store_true", help="list from the config without asking the daemon")
    s = add("auto", cmd_auto, "show or set per-app auto-switching")
    s.add_argument("value", nargs="?", choices=["on", "off", "toggle"])
    s = add("software", cmd_software, "show or set software assignments master switch")
    s.add_argument("value", nargs="?", choices=["on", "off", "toggle"])
    s = add("macro", cmd_macro, "list, run or abort macros")
    s.add_argument("action", nargs="?", default="list", choices=["list", "run", "abort"])
    s.add_argument("ref", nargs="?", help="macro name or id (for 'run')")
    add("panic", cmd_panic, "stop macros/scripts and hand the mouse back")
    add("resume", cmd_resume, "re-enable software assignments after a panic")
    add("reload", cmd_reload, "reload profiles.json now")
    s = add("log", cmd_log, "show or follow the daemon log")
    s.add_argument("-n", type=int, default=50, help="number of lines (default 50)")
    s.add_argument("-f", "--follow", action="store_true")
    add("waybar", cmd_waybar, "Waybar / swaybar / i3blocks JSON module")
    add("doctor", cmd_doctor, "check device, permissions, daemon and window tracking")
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    if a.cmd in DAEMON_CMDS:
        return a.fn(a)
    if a.cmd in ("nodes", "decode"):
        return a.fn(a)
    from hidpp import Device, HidppError
    try:
        with Device(a.node) as d:
            a.fn(a, d)
    except PermissionError:
        sys.exit("permission denied on hidraw: install the udev rule (./install.sh --udev) or run with sudo")
    except HidppError as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
