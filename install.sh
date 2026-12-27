#!/usr/bin/env bash
# pxmouse installer. User-level only; it never needs root except for the optional --udev step.
#
#   ./install.sh              deps check, vendored Lua runtime, launchers (pxmouse, pxmouse-gui, pxmoused),
#                             desktop entry, systemd user service
#   ./install.sh --udev       also install device-permission rules + uinput autoload (asks for sudo)
#   ./install.sh --no-service skip the systemd user service (run ./pxmoused yourself)
#   ./install.sh --uninstall  remove launchers, desktop entry and service (your profiles are kept)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="${HOME}/.local/bin"
APPS="${HOME}/.local/share/applications"
UNIT_DIR="${HOME}/.config/systemd/user"
APP_ID="io.github.gianlz.pxmouse"
DO_UDEV=0 DO_SERVICE=1 UNINSTALL=0

for a in "$@"; do
  case "$a" in
    --udev) DO_UDEV=1 ;;
    --no-service) DO_SERVICE=0 ;;
    --uninstall) UNINSTALL=1 ;;
    -h|--help) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1m==>\033[0m %s\n' "$*"; }

if [ "$UNINSTALL" = 1 ]; then
  say "Removing pxmouse (profiles in ~/.config/pxmouse are kept)"
  if [ -f "$UNIT_DIR/pxmouse.service" ]; then      # only touch systemd if *this* install created the unit
    systemctl --user disable --now pxmouse.service 2>/dev/null || true
    rm -f "$UNIT_DIR/pxmouse.service"
    systemctl --user daemon-reload 2>/dev/null || true
  fi
  rm -f "$BIN/pxmouse-gui" "$BIN/pxmouse" "$BIN/pxmoused" "$APPS/$APP_ID.desktop"
  echo "Done. Device rules (if installed) are in /etc/udev/rules.d/70-pxmouse.rules; remove them with sudo if you wish."
  exit 0
fi

say "Checking Python dependencies"
check_deps() {
  python3 - <<'PY'
import sys
assert sys.version_info >= (3, 11), "Python 3.11+ is required"
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("GtkSource", "5")
from gi.repository import Gtk, GtkSource  # noqa: F401
import cairo, evdev  # noqa: F401
PY
}
if ! check_deps; then
  cat >&2 <<'MSG'

Missing dependencies. Install them with your package manager, then re-run:
  Arch / CachyOS : sudo pacman -S python-gobject gtk4 gtksourceview5 python-evdev python-pip
  Debian / Ubuntu: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-gtksource-5 python3-evdev python3-pip
  Fedora         : sudo dnf install python3-gobject gtk4 gtksourceview5 python3-evdev python3-pip
MSG
  exit 1
fi

if [ ! -d "$ROOT/vendor/lupa" ] && ! python3 -c "import lupa" >/dev/null 2>&1; then
  say "Installing the Lua runtime (lupa) into ./vendor (nothing system-wide is touched)"
  python3 -m pip install --quiet --target "$ROOT/vendor" --no-deps --only-binary=:all: lupa \
    || python3 -m pip install --quiet --target "$ROOT/vendor" --no-deps --break-system-packages lupa \
    || { echo "Could not install lupa. Install it with your package manager (Arch: python-lupa, Debian: python3-lupa) and re-run." >&2; exit 1; }
fi

say "Installing launchers and the desktop entry"
mkdir -p "$BIN" "$APPS"
printf '#!/bin/sh\nexec python3 "%s/pxmouse_gui.py" "$@"\n' "$ROOT" > "$BIN/pxmouse-gui"
printf '#!/bin/sh\nexec python3 "%s/pxmoused" "$@"\n' "$ROOT" > "$BIN/pxmoused"
printf '#!/bin/sh\nexec python3 "%s/pxmouse.py" "$@"\n' "$ROOT" > "$BIN/pxmouse"
chmod +x "$BIN/pxmouse-gui" "$BIN/pxmouse" "$BIN/pxmoused" "$ROOT/pxmoused"
# Absolute Exec: GUI launchers often run with a session PATH that lacks ~/.local/bin.
sed "s|^Exec=.*|Exec=$BIN/pxmouse-gui|" "$ROOT/packaging/pxmouse.desktop" > "$APPS/$APP_ID.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS" >/dev/null 2>&1 || true
fi

if [ "$DO_SERVICE" = 1 ]; then
  say "Installing the systemd user service (pxmouse.service)"
  mkdir -p "$UNIT_DIR"
  cat > "$UNIT_DIR/pxmouse.service" <<UNIT
[Unit]
Description=pxmouse engine (profiles, macros, Lua scripting)

[Service]
ExecStart=$(command -v python3) $ROOT/pxmoused
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
UNIT
  systemctl --user daemon-reload
  systemctl --user enable --now pxmouse.service
fi

if [ "$DO_UDEV" = 1 ]; then
  say "Installing device rules (sudo)"
  sudo install -m 0644 "$ROOT/packaging/70-pxmouse.rules" /etc/udev/rules.d/70-pxmouse.rules
  echo uinput | sudo tee /etc/modules-load.d/pxmouse.conf >/dev/null
  sudo modprobe uinput || true
  sudo udevadm control --reload
  sudo udevadm trigger --subsystem-match=hidraw --subsystem-match=misc
  if ! id -nG | tr ' ' '\n' | grep -qx input; then
    say "Adding $USER to the 'input' group (read access to the mouse's button events)"
    sudo usermod -aG input "$USER" || true
  fi
  echo "Log out and in again (or reboot) so the new permissions apply, then plug the receiver back in."
fi

say "Done. Start the panel with: pxmouse-gui   ·   CLI: pxmouse --help"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Note: $BIN is not in your PATH." ;; esac
if ! id -nG "$USER" | tr ' ' '\n' | grep -qx input; then
  echo "Note: you are not in the 'input' group; if the engine can't read the mouse, run: sudo usermod -aG input \$USER (then re-login)."
fi
