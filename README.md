# pxmouse

**An open-source G HUB alternative for the Logitech PRO X Superlight on Linux.** Per-app profiles, button
assignments, macros, G HUB-style Lua scripting and DPI / polling-rate control, in a native GTK4 panel with a
small background engine.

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
| **Profiles** | Each has its own DPI, polling rate, button assignments and Lua script. They switch automatically with the focused app (class and/or title regex), or by hand. Hyprland only for now (see [Compatibility](#compatibility)). |
| **Buttons** | Keyboard shortcut, mouse-button remap, macro, shell command, DPI up/down/set/*hold for sniper*, profile switch, Lua, or disabled. Left and Right click stay native on purpose. |
| **Macros** | Step editor (keys, clicks, delays, text, commands, wheel, movement), a recorder, test-run, and four modes: once, N times, repeat while held, toggle. |
| **Lua scripting** | Lua 5.3 with the G HUB API (`OnEvent`, `PressKey`, `Sleep`, `PlayMacro`, ...). Highlighted editor, live syntax check, live log. Sandboxed. See [docs/lua-api.md](docs/lua-api.md). |
| **Persistence** | One JSON file, written atomically, last 12 versions kept. Import (merge or replace), export, restore. A corrupted file is quarantined and defaults load. |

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

**2. Install**

```sh
git clone https://github.com/Gianlz/pxmouse.git
cd pxmouse
./install.sh --udev      # --udev adds device permissions (asks for sudo); omit if you already have access
pxmouse-gui
```

`install.sh` is user-level: it fetches the Lua runtime into `./vendor`, creates `~/.local/bin/pxmouse-gui`,
a desktop entry and a `pxmouse.service` systemd *user* unit. `./install.sh --uninstall` removes them again
(your profiles are kept). Prefer to run it by hand? `./pxmoused` is the engine and `./pxmouse_gui.py` the panel.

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

## Compatibility

| | |
|---|---|
| **Mouse** | Developed and tested on the **Logitech PRO X Superlight** (USB `046d:4093`) through its Lightspeed receiver. The UI follows the device's HID++ feature table, so other HID++ 2.0 mice may partly work (DPI, polling rate, battery), but they are **untested**. See [docs/device-support.md](docs/device-support.md) to help add one. |
| **OS** | Linux with `uinput`/`evdev`. Developed on Arch-based CachyOS. |
| **Compositor** | The engine (grab, macros, Lua, assignments) is compositor-independent. **Per-app profile switching currently needs Hyprland** (it uses its IPC); on anything else, switch profiles by hand or with a button. Adding sway / KDE / GNOME is a contained, welcome contribution. |
| **Python** | 3.11 or newer (CI runs 3.11, 3.12, 3.13). |

**Not implemented (yet):** writing profiles into the mouse's own memory (read-only today), lighting (the
Superlight has none), firmware updates, X11 window tracking. A sleep-timer setting isn't exposed because
no HID++ register for it has been identified.

## How it works

```
 pxmouse-gui  ──────────────►  profiles.json  ◄─────────────  pxmoused  (systemd user service)
 (GTK4 panel)   edits, atomic   (+12 backups)    hot reload     │
      ▲                                                         ├─ evdev: reads the mouse; grabs only if needed
      └────── JSON-lines over a unix socket ─────────────────── ├─ uinput: keys, clicks, macros, forwarding
              (status, logs, recorder, test-run)                ├─ Lua 5.3 sandbox (G HUB API)
                                                                ├─ HID++ worker: DPI / polling per profile
                                                                └─ Hyprland IPC: focused app → profile
```

See [docs/architecture.md](docs/architecture.md) for the threads, the grab policy, the config schema and the
IPC protocol.

## Development

```sh
python3 -m unittest discover -s tests -t .   # unit + integration tests (hardware tests skip themselves)
python3 tests/gui_smoke.py                    # drives the real GUI pages against an isolated daemon
python3 tools/screenshots.py                  # regenerates docs/screenshots/
```

Tests never touch your real mouse: virtual devices are exclusively grabbed before anything is emitted, and the
daemon tests use a made-up USB id. Read [CONTRIBUTING.md](CONTRIBUTING.md) before changing input handling.

## Contributing

Bug reports, device support, new compositor backends and Lua API additions are all welcome. Start with
[CONTRIBUTING.md](CONTRIBUTING.md); security-relevant reports go through [SECURITY.md](SECURITY.md).

## License and disclaimer

MIT, see [LICENSE](LICENSE).

pxmouse is an independent community project. It is **not affiliated with, endorsed by or sponsored by
Logitech**. "Logitech", "G HUB", "PRO X" and "SUPERLIGHT" are trademarks of Logitech Europe S.A. and are
used here only to describe the hardware this software works with. The HID++ protocol notes come from
observing a device the author owns and from public community documentation. Use at your own risk; this is
alpha software that can send input events and change settings on your mouse.
