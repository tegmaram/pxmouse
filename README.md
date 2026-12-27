# pxmouse

**An open-source G HUB alternative for the Logitech PRO X Superlight on Linux.** Per-app profiles, button
assignments, macros, G HUB-style Lua scripting and DPI / polling-rate control, in a native GTK4 panel with a
small background engine.

> **This is a fork of [Gianlz/pxmouse](https://github.com/Gianlz/pxmouse)** (MIT). It keeps everything from
> upstream and adds Linux-first tooling:
>
> * **Per-app profiles on more than Hyprland** — Hyprland, sway/i3, niri, KDE Plasma (via `kdotool`) and plain
>   X11 / XWayland are detected automatically. Force one with `PXMOUSE_WM=hypr|i3|niri|kwin|x11|none`.
> * **A real command line (`pxmouse`)** — switch profiles, run or abort macros, toggle auto-switching, panic,
>   follow logs, run diagnostics (`pxmouse doctor`), all scriptable from keybinds, scripts and status bars.
> * **A Waybar / swaybar / i3blocks module** — `pxmouse waybar` prints battery, active profile and state as
>   JSON; ready-made config in [`contrib/waybar`](contrib/waybar).
> * Battery is now reported by the engine, so the CLI and status bar show it even when the GUI is closed.

[![CI](https://github.com/Gianlz/pxmouse/actions/workflows/ci.yml/badge.svg)](https://github.com/Gianlz/pxmouse/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Status: alpha](https://img.shields.io/badge/status-alpha-orange)

<p align="center">
  <img src="docs/screenshots/device.png" alt="Device page: DPI, polling rate, battery" width="49%">
  <img src="docs/screenshots/profiles.png" alt="Profiles page: per-app profiles" width="49%">
  <img src="docs/screenshots/macros.png" alt="Macros page: step editor and recorder" width="49%">
  <img src="docs/screenshots/scripts.png" alt="Scripts page: Lua editor with live log" width="49%">
</p>

## Why

Logitech's G HUB doesn't run on Linux, and the existing tools cover only part of it (DPI here, button
remapping there). pxmouse aims for the whole workflow in one place, and it only ever shows controls your
mouse genuinely supports, because the UI is built from the device's own HID++ feature table.

## Features

| | |
|---|---|
| **Device** | DPI (the profile's real stages plus a fine slider), polling rate (125 to 1000 Hz), battery, firmware and feature table. All of it read from, and written to, the mouse over HID++ 2.0. |
| **Profiles** | Each has its own DPI, polling rate, button assignments and Lua script. They switch automatically with the focused app (class and/or title regex), or by hand — on Hyprland, sway/i3, niri, KDE Plasma with `kdotool`, and X11 (see [Compatibility](#compatibility)). |
| **Buttons** | Keyboard shortcut, mouse-button remap, macro, shell command, DPI up/down/set/*hold for sniper*, profile switch, Lua, or disabled. Left and Right click stay native on purpose. |
| **Macros** | Step editor (keys, clicks, delays, text, commands, wheel, movement), a recorder, test-run, and four modes: once, N times, repeat while held, toggle. |
| **Lua scripting** | Lua 5.3 with the G HUB API (`OnEvent`, `PressKey`, `Sleep`, `PlayMacro`, ...). Highlighted editor, live syntax check, live log. Sandboxed. See [docs/lua-api.md](docs/lua-api.md). |
| **Persistence** | One JSON file, written atomically, last 12 versions kept. Import (merge or replace), export, restore. A corrupted file is quarantined and defaults load. |
| **CLI** | `pxmouse` controls the engine and the hardware from a terminal: profiles, macros, toggles, logs, panic/resume, JSON status, diagnostics. See [Command line](#command-line). |
| **Status bar** | `pxmouse waybar` emits Waybar/swaybar/i3blocks JSON (battery, profile, grab/auto/recording state, rich tooltip). |

### Designed not to get in the way

* The engine **only grabs your mouse while the active profile replaces a native button.** Otherwise it merely
  observes, so there is no added latency and your compositor's pointer settings apply untouched.
* It never grabs or releases the device while a button is physically held, so a button can't get stuck.
* Everything a macro or script presses is tracked and released on abort, profile change and shutdown.
* "Release everything" in Settings, or `systemctl --user stop pxmouse`, hands the mouse straight back.

## Install

**1. Dependencies** (GTK4 panel, GtkSourceView for the Lua editor, evdev for input):

```sh
# Arch / CachyOS
sudo pacman -S python-gobject gtk4 gtksourceview5 python-evdev python-pip
# Debian / Ubuntu
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-gtksource-5 python3-evdev python3-pip
# Fedora
sudo dnf install python3-gobject gtk4 gtksourceview5 python3-evdev python3-pip
```

**2. Install** — one command on a fresh machine (clones the fork to `~/.local/share/pxmouse`, installs the
missing packages, device permissions and the user service; asks for your sudo password once):

```sh
bash -c "$(curl -fsSL https://raw.githubusercontent.com/tegmaram/pxmouse/main/get.sh)"
```

Then log out and back in once (for the `input` group) and start the panel with `pxmouse-gui`.

Or from a manual clone:

```sh
git clone https://github.com/tegmaram/pxmouse.git
cd pxmouse
./install.sh --udev      # --udev adds device permissions + input group + uinput autoload (asks for sudo)
pxmouse-gui
```

`install.sh` is user-level: it fetches the Lua runtime into `./vendor`, creates `~/.local/bin/pxmouse-gui`,
`~/.local/bin/pxmouse` (the CLI) and `~/.local/bin/pxmoused` (the engine), a desktop entry and a
`pxmouse.service` systemd *user* unit. `./install.sh --uninstall` removes them again (your profiles are kept).
Prefer to run it by hand? `./pxmoused` is the engine, `./pxmouse_gui.py` the panel and `./pxmouse.py` the CLI.

**3. Permissions.** pxmouse needs `/dev/hidraw*` (HID++), `/dev/uinput` (to send keys and clicks) and read
access to the mouse's `/dev/input/event*` node. `--udev` installs [`packaging/70-pxmouse.rules`](packaging/70-pxmouse.rules)
and loads `uinput`. If the engine still can't read the mouse, add yourself to the `input` group and log in again.

**Optional: the real product photo.** pxmouse ships a neutral silhouette, not Logitech's artwork.
`python3 tools/fetch_assets.py` downloads the official render into `assets/local/` (git-ignored) for your own use.
See [assets/README.md](assets/README.md).

## A first five minutes

1. Open **Profiles → New profile**, name it *Browser*, and pick Firefox from *recent apps*.
2. Open **Buttons**, choose that profile, and set **Back** to *Keyboard shortcut* → `ctrl+w`.
3. Open **Macros → New macro**, hit **Record…**, type something, and assign it to **Forward**.
4. Open **Scripts**, pick *Insert example → Log every event*, enable the script and press some buttons.

A Lua script is just G HUB's API. Hold **Forward** to rapid-fire the left button:

```lua
function OnEvent(event, arg)
  if event == "MOUSE_BUTTON_PRESSED" and arg == 5 then   -- 1 left, 2 middle, 3 right, 4 back, 5 forward
    repeat
      PressAndReleaseMouseButton(1)
      Sleep(25)
    until not IsMouseButtonPressed(5)
  end
end
```

[`examples/reference.lua`](examples/reference.lua) is a safe, observe-only script that logs positions,
modifiers, hold times and double-clicks. A good first thing to run.

## Command line

Every install also puts `pxmouse` on your `PATH`. Hardware commands talk HID++ directly to the mouse
(read-only unless you pass `--write`); the rest talk to the running engine over its socket, so they work from
Hyprland/Sway keybinds, cron jobs, scripts or over SSH in the same session.

```sh
pxmouse status                  # device, profile, focused window, grab state, DPI, rate, battery
pxmouse status --json           # the same as machine-readable JSON
pxmouse doctor                  # check hidraw, uinput, permissions, daemon and window tracking

pxmouse profile list            # profiles from profiles.json, * marks the active one
pxmouse profile use work        # switch by name or id
pxmouse profile next            # cycle forward (profile prev for backward)
pxmouse auto toggle             # per-app auto-switching on/off
pxmouse software off            # master switch: never grab the mouse

pxmouse macro list              # macros and their modes
pxmouse macro run "Rapid click" # run a macro by name or id
pxmouse macro abort             # stop all running macros
pxmouse panic                   # stop macros/scripts and hand the mouse back
pxmouse resume                  # re-enable software assignments after a panic
pxmouse log -f                  # follow the engine log
pxmouse watch --logs            # live one-line status, plus log lines
```

Hardware commands (no engine needed):

```sh
pxmouse info | features | battery | dpi get | rate get
pxmouse dpi set 1600 --write | pxmouse rate set 1000 --write
pxmouse profiles                # read-only dump of the onboard profile memory
```

Bind it in Hyprland (`hyprland.conf`):

```ini
bind = , F9, exec, pxmouse profile next
bind = , F10, exec, pxmouse panic
```

## Status bar (Waybar, swaybar, i3blocks)

`pxmouse waybar` prints one JSON object for a `custom` module: text like `85% · Browser`, CSS classes
`connected|offline`, `grabbed|idle`, `auto|manual`, `recording`, `error`, a multi-line tooltip with
profile, window, DPI, polling rate and battery, and `percentage` when the mouse reports it.

```jsonc
"custom/pxmouse": {
  "exec": "pxmouse waybar",
  "return-type": "json",
  "interval": 5,
  "on-click": "pxmouse profile next",
  "on-click-right": "pxmouse auto toggle",
  "on-scroll-up": "pxmouse profile next",
  "on-scroll-down": "pxmouse profile prev"
}
```

Copy-paste config and styling live in [`contrib/waybar`](contrib/waybar).

## Compatibility

| | |
|---|---|
| **Mouse** | Developed and tested on the **Logitech PRO X Superlight** (USB `046d:4093`) through its Lightspeed receiver. The UI follows the device's HID++ feature table, so other HID++ 2.0 mice may partly work (DPI, polling rate, battery), but they are **untested**. See [docs/device-support.md](docs/device-support.md) to help add one. |
| **OS** | Linux with `uinput`/`evdev`. Developed on Arch-based CachyOS. |
| **Compositor** | The engine (grab, macros, Lua, assignments) is compositor-independent. **Per-app profile switching** picks a backend automatically, in this order: Hyprland (IPC), sway/i3 (i3-ipc), niri (`niri msg`), KDE Plasma Wayland (`kdotool`), X11/XWayland (`libX11` via ctypes, no extra packages). Force one with `PXMOUSE_WM=hypr|i3|niri|kwin|x11`, or `PXMOUSE_WM=none` to disable. GNOME Wayland has no standard focused-window API and is not supported (switch manually or by button). `pxmouse doctor` shows which backend is active. |
| **Python** | 3.11 or newer (CI runs 3.11, 3.12, 3.13). |

**Not implemented (yet):** writing profiles into the mouse's own memory (read-only today), lighting (the
Superlight has none), firmware updates, GNOME Wayland window tracking. A sleep-timer setting isn't exposed
because no HID++ register for it has been identified.

## How it works

```
 pxmouse-gui  ──────────────►  profiles.json  ◄─────────────  pxmoused  (systemd user service)
 (GTK4 panel)   edits, atomic   (+12 backups)    hot reload     │
      ▲                                                         ├─ evdev: reads the mouse; grabs only if needed
      ├────── JSON-lines over a unix socket ─────────────────── ├─ uinput: keys, clicks, macros, forwarding
      │       (status, logs, recorder, test-run)                ├─ Lua 5.3 sandbox (G HUB API)
  pxmouse (CLI, waybar)  ◄────────────────────────────────────── ├─ HID++ worker: DPI / polling / battery
                                                                └─ pxd/wm.py: focused app → profile
                                                                   (Hyprland, sway/i3, niri, KWin, X11)
```

See [docs/architecture.md](docs/architecture.md) for the threads, the grab policy, the config schema and the
IPC protocol.

## Development

```sh
python3 -m unittest discover -s tests -t .   # unit + integration tests (hardware tests skip themselves)
python3 tests/gui_smoke.py                    # drives the real GUI pages against an isolated daemon
python3 tools/screenshots.py                  # regenerates docs/screenshots/
python3 pxmouse.py doctor                     # environment diagnostics (after installing)
```

Window tracking can be tested without a desktop: `tests/test_wm.py` runs a fake i3-ipc server, parses
KWin/niri output and probes X11 when a display is available. Set `PXMOUSE_WM` to exercise a specific
backend against the real session.

Tests never touch your real mouse: virtual devices are exclusively grabbed before anything is emitted, and the
daemon tests use a made-up USB id. Read [CONTRIBUTING.md](CONTRIBUTING.md) before changing input handling.

## Contributing

Bug reports, device support, new compositor backends and Lua API additions are all welcome. Start with
[CONTRIBUTING.md](CONTRIBUTING.md); security-relevant reports go through [SECURITY.md](SECURITY.md).

## License and disclaimer

MIT, see [LICENSE](LICENSE). Original work © Gianlz and pxmouse contributors; fork changes © their authors.

pxmouse is an independent community project. It is **not affiliated with, endorsed by or sponsored by
Logitech**. "Logitech", "G HUB", "PRO X" and "SUPERLIGHT" are trademarks of Logitech Europe S.A. and are
used here only to describe the hardware this software works with. The HID++ protocol notes come from
observing a device the author owns and from public community documentation. Use at your own risk; this is
alpha software that can send input events and change settings on your mouse.
