"""pxd -- the PRO X engine: profiles, assignments, macros, Lua scripting, persistence.

Layout (each module is testable without a real mouse):
  store.py   persistent profiles/macros (atomic JSON, backups, validation)
  keys.py    key/button naming (evdev codes <-> friendly + G HUB names), combos, typing
  macro.py   macro runner (once / count / while-held / toggle), stuck-key safe
  luaenv.py  sandboxed Lua 5.3 with the G HUB scripting API
  engine.py  evdev grab/forward, assignment dispatch, uinput sink
  hypr.py    Hyprland IPC (active window -> profile auto-switch)
  hid.py     HID++ worker (DPI / report rate) for profile application
  ipc.py     tiny JSON-lines unix-socket protocol between daemon and GUI
  daemon.py  wires everything together (the systemd user service)
"""
import sys
from pathlib import Path

_vendor = Path(__file__).resolve().parent.parent / "vendor"
if _vendor.is_dir() and str(_vendor) not in sys.path:
    sys.path.insert(0, str(_vendor))
