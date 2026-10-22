# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/),
and the project uses [Semantic Versioning](https://semver.org/) (pre-1.0: minor versions may change behaviour).

## [Unreleased]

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
