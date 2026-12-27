# Architecture

pxmouse is a GUI, a CLI and a daemon that share one config file.

```
 pxmouse_gui.py  (GTK4)                         pxmoused  (systemd user service)
 ├ gui_*.py pages                               ├ pxd/engine.py   evdev loop, grab policy, assignments, profiles
 ├ gui_ctx.py   store + daemon connection  ───► ├ pxd/macro.py    macro runner
 └ hidpp.py     HID++ for the Device page       ├ pxd/luaenv.py   Lua sandbox + G HUB API
     pxmouse.py (CLI, waybar module)            ├ pxd/hid.py      HID++ worker (DPI / polling / battery)
      │                                         ├ pxd/wm.py       focused app (Hyprland, sway/i3, niri, KWin, X11)
      │                                         ├ pxd/hypr.py     Hyprland IPC helpers
      │                                         ├ pxd/store.py    persistence, validation, backups
      ▼                                         └ pxd/ipc.py      status, logs, recorder, test-run
        profiles.json  ◄── atomic writes ───
        unix socket (JSON lines)  ◄──────────►
```

* The **GUI and the CLI** write `profiles.json` (`pxmouse auto on|off`, `pxmouse software on|off`); writes are
  atomic and the daemon only reads the file (it polls the mtime and reloads). The daemon's own mutable state
  never goes in that file.
* The **Device page and the CLI's hardware commands talk HID++ directly** (`hidpp.py`) and work without the
  daemon. Profiles, macros, Lua and assignments need the daemon.

## Two layers of "the mouse"

| layer | how | what it covers |
|---|---|---|
| Hardware (`hidpp.py`) | `/dev/hidraw*`, HID++ 2.0 | DPI, polling rate, battery, firmware, onboard-profile *reads* |
| Software (`pxd/`) | evdev in, uinput out | assignments, macros, Lua, per-app profiles |

The USB side of a Lightspeed receiver is plain HID plus HID++; the radio link is encrypted inside the
receiver and never visible to the host.

## The grab policy

The one design rule that matters most: **don't sit between the user and a gaming mouse unless needed.**

* The engine always *opens* the mouse's evdev node (reading doesn't affect other readers).
* It **grabs** (`EVIOCGRAB`) only while the active profile has an assignment other than *Default*. While
  grabbed, every event is forwarded to a virtual clone made from the real device's capabilities
  (`UInput.from_device`), minus the buttons that were swallowed.
* It never grabs or ungrabs while a button is physically down; the compositor would otherwise see a press
  without its release.
* A press's route (forwarded or swallowed) is remembered, so its release follows the same route even if the
  profile changed in between.
* A failed grab backs off for 5 s instead of retrying in a loop. A crash releases the grab (the kernel does it
  when the process exits). `Settings → Release everything` disables grabbing until resumed.
* Left and Right click can't be reassigned from the UI, so you can always click.

## Threads (pxmoused)

| thread | job |
|---|---|
| `evdev` | read/forward events; **never blocks** (no Lua load, no HID++, no subprocess waits) |
| `ctl` | profile changes, store reloads, script loading (serialised; may take seconds) |
| `monitor` | reads *other* keyboards/mice (no grab) for modifier state and the recorder |
| `hid` | HID++ requests; reconnects when the mouse wakes and re-applies the profile's DPI/rate |
| `wm-*` | focused-window events from the detected backend → `Engine.on_window` |
| `ipc` | accepts GUI and CLI connections |
| `macro-*`, `lua-*` | one per running macro / script |

## Window tracking (`pxd/wm.py`)

`wm.create_watcher()` probes backends in this order and starts the first available one; set
`PXMOUSE_WM=hypr|i3|niri|kwin|x11|none` to override:

| backend | desktop | how |
|---|---|---|
| `hypr` | Hyprland | event socket (`.socket2.sock`), instance discovered even without env vars |
| `i3` | sway, i3 | i3-ipc: `SUBSCRIBE ["window"]` + `GET_TREE`; handles XWayland `window_properties.class` and native `app_id` |
| `niri` | niri | polls `niri msg --json focused-window` |
| `kwin` | KDE Plasma Wayland | polls `kdotool getactivewindow getwindowname getwindowclassname` |
| `x11` | any X11 session / XWayland | libX11 via ctypes: `_NET_ACTIVE_WINDOW`, `WM_CLASS`, `_NET_WM_NAME` |

All backends emit `(class, title)` only when it changes. `wm.cursor_pos_scaled()` serves Lua's
`GetMousePosition()` (Hyprland and X11; centre elsewhere). `wm.child_env()` exports session variables
(`HYPRLAND_INSTANCE_SIGNATURE`, `SWAYSOCK`/`I3SOCK`) to processes spawned by macros and scripts.

## Config schema (`~/.config/pxmouse/profiles.json`)

```jsonc
{
  "version": 1,
  "default_profile": "default",
  "auto_switch": true,                       // follow the focused app
  "software_enabled": true,                  // master switch: false = never grab
  "profiles": [{
    "id": "default", "name": "Default",
    "match": { "class": "", "title": "" },   // regexes; both empty = manual/default only
    "dpi": null, "rate": null,               // applied when the profile activates
    "assignments": { "BTN_SIDE": { "type": "key", "keys": "ctrl+c" } },
    "script": { "enabled": false, "source": "" }
  }],
  "macros": [{
    "id": "m1", "name": "Rapid click", "mode": "hold", "count": 1,   // once | count | hold | toggle
    "steps": [ { "t": "button", "btn": "BTN_LEFT", "act": "tap" }, { "t": "delay", "ms": 25 } ]
  }]
}
```

Assignment types: `default key button macro command dpi profile disabled script`.
Step types: `key button delay move wheel text cmd`. `pxd/store.py` is the schema (and validator) of record.

Writes are validated, backed up (`backups/`, last 12) and replaced atomically. A file that fails validation
is renamed `profiles.json.corrupt-<time>` and defaults are used.

## IPC (daemon ⇄ GUI)

JSON lines over `$XDG_RUNTIME_DIR/pxmouse.sock` (mode 0600; override with `PXMOUSE_SOCK`).

```
→ {"id": 7, "cmd": "status", "args": {}}
← {"id": 7, "ok": true, "result": {...}}          or  {"id": 7, "ok": false, "error": "..."}
→ {"id": 0, "cmd": "subscribe"}                   then the server pushes
← {"event": "log", "line": "..."}   {"event": "state", "status": {...}}
```

Commands: `ping status reload activate profile_op run_macro abort_macros panic resume record_start record_stop
check_script log clear_log`. `profile_op` takes `{"op": "next"|"prev"|"set", "id": "..."}`; `status` includes
`window_backend`, `software_enabled` and the HID worker's `battery` snapshot.''

`pxmouse.py` is a small client of the same socket (`status`, `watch`, `profile`, `auto`, `software`, `macro`,
`panic`, `resume`, `reload`, `log`, `waybar`, `doctor`).

## Testing strategy

* `tests/test_store.py`, `test_macro.py`, `test_lua.py`, `test_reference_script.py`: pure logic.
* `tests/test_engine.py`: the real engine threads against **fake** evdev sources (pipe-backed), a fake forward
  device and a fake HID worker. This is where grab/route/profile behaviour is pinned down.
* `tests/test_uinput.py`: real `/dev/uinput`. Every virtual device is exclusively grabbed by the test *before*
  anything is emitted, so nothing reaches your session. Skipped when `/dev/uinput` isn't writable.
* `tests/test_daemon.py`: the real daemon as a subprocess with an isolated config/socket and a made-up USB id.
* `tests/test_cli.py`: formatting helpers plus the real `pxmouse` CLI against an isolated daemon.
* `tests/test_wm.py`: i3-ipc codec and a fake i3 server, sway tree parsing, KWin/niri output parsing, backend
  selection, and a live X11 probe when a display is present.
* `tests/gui_smoke.py`: drives the real GUI pages in-process against that daemon.
