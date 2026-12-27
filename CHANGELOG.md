# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/),
and the project uses [Semantic Versioning](https://semver.org/) (pre-1.0: minor versions may change behaviour).

## [Unreleased]

### Added (fork)
- **Per-app profiles beyond Hyprland**: new `pxd/wm.py` detects Hyprland, sway/i3 (i3-ipc), niri, KDE Plasma
  Wayland (`kdotool`) and X11/XWayland (libX11 via ctypes), with `PXMOUSE_WM` override and a `none` fallback.
  The daemon status reports the active backend (`window_backend`) and Settings → Engine shows it.
- **`pxmouse` command line**: `status` (`--json`), `watch`, `profile list|use|next|prev`, `auto on|off|toggle`,
  `software on|off|toggle`, `macro list|run|abort`, `panic`, `resume`, `reload`, `log [-f]`, `waybar` and
  `doctor`; the existing HID++ commands (info, features, battery, dpi, rate, profiles, monitor, decode) stay.
- **Waybar / status bar module**: `pxmouse waybar` emits JSON (text, classes, tooltip, percentage) and
  `contrib/waybar/` ships a ready-made module config and stylesheet.
- `install.sh` installs the `pxmouse` launcher next to `pxmouse-gui` and `pxmoused`; `--udev` now also adds
  the user to the `input` group.
- `get.sh`: one-command remote installer (`bash -c "$(curl -fsSL https://raw.githubusercontent.com/tegmaram/pxmouse/main/get.sh)"`):
  installs missing packages, clones/updates the fork to `~/.local/share/pxmouse` and runs `install.sh --udev`.
- `install.sh` skips vendoring lupa when the system already provides it (`python-lupa` / `python3-lupa`).
- New daemon IPC command `profile_op` (`next`/`prev`/`set`) and `software_enabled` in `status`.

### Changed
- The HID++ worker now polls battery (at most every 15 s) and exposes it in the status snapshot, so the CLI
  and status bar show battery without the GUI running.
- Lua `GetMousePosition()` works on X11 sessions too; processes spawned by macros/scripts receive
  `SWAYSOCK`/`I3SOCK` (as well as `HYPRLAND_INSTANCE_SIGNATURE`) when available.

### Tests
- `tests/test_wm.py` (20 tests): i3-ipc codec + fake i3 server, sway tree parsing, KWin/niri parsing, backend
  detection, live X11 probe. `tests/test_cli.py` (17 tests): CLI helpers and the real CLI against a daemon.

## [0.1.0] - 2026-10-22

First public release (alpha).

### Added
- GTK4 control panel: Device, Profiles, Buttons, Macros, Scripts, DPI, Battery and Settings pages.
- HID++ 2.0 library and CLI (`hidpp.py`, `pxmouse.py`): feature table, DPI, polling rate, battery, firmware,
  read-only onboard-profile decoding.
- `pxmoused` engine (systemd user service): per-app profiles (Hyprland), button assignments, macros,
  Lua 5.3 scripting with the G HUB API, an input recorder, and an IPC socket for the GUI.
- Persistent, validated, atomically written configuration with rotating backups, import/export and restore.
- Grab-only-when-needed input policy, stuck-key protection and an emergency "Release everything".
- `install.sh`, udev rules, 100+ automated tests and a GUI interaction test.
