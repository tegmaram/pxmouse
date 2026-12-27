#!/usr/bin/env bash
# pxmouse one-command installer for a fresh Linux machine.
#
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/tegmaram/pxmouse/main/get.sh)"
#
# Clones (or updates) the fork into ~/.local/share/pxmouse, installs the packages it
# needs, then runs the regular install.sh --udev (device permissions, user service,
# pxmouse + pxmouse-gui + pxmoused launchers).
#
# Optional environment overrides:
#   PXMOUSE_REPO  git URL to clone     (default: the fork on GitHub)
#   PXMOUSE_DIR   checkout location    (default: ~/.local/share/pxmouse)
# Extra arguments are passed straight to install.sh (e.g. --no-service).
set -euo pipefail

REPO_URL="${PXMOUSE_REPO:-https://github.com/tegmaram/pxmouse.git}"
SRC_DIR="${PXMOUSE_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/pxmouse}"

say() { printf '\033[1m==>\033[0m %s\n' "$*"; }
die() { printf 'pxmouse installer: %s\n' "$*" >&2; exit 1; }

command -v git >/dev/null 2>&1 || die "git is required (Arch/CachyOS: sudo pacman -S git; Debian/Ubuntu: sudo apt install git)"
command -v python3 >/dev/null 2>&1 || die "python3 is required"

deps_ok() {
  python3 - <<'PY' >/dev/null 2>&1
import sys
assert sys.version_info >= (3, 11)
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("GtkSource", "5")
from gi.repository import Gtk, GtkSource  # noqa: F401
import cairo, evdev, lupa  # noqa: F401
PY
}

if deps_ok; then
  say "Python dependencies already present"
elif command -v pacman >/dev/null 2>&1; then
  # Arch / CachyOS / Manjaro: install only what is missing.
  need=()
  for p in python-gobject python-cairo gtk4 gtksourceview5 python-evdev python-pip python-lupa; do
    pacman -Qq "$p" >/dev/null 2>&1 || need+=("$p")
  done
  if [ "${#need[@]}" -gt 0 ]; then
    say "Installing system packages: ${need[*]}"
    sudo pacman -S --needed --noconfirm "${need[@]}"
  fi
elif command -v apt-get >/dev/null 2>&1; then
  say "Installing system packages (apt)"
  sudo apt-get update -qq
  sudo apt-get install -y python3-gi python3-cairo gir1.2-gtk-4.0 gir1.2-gtksource-5 python3-evdev python3-pip
elif command -v dnf >/dev/null 2>&1; then
  say "Installing system packages (dnf)"
  sudo dnf install -y python3-gobject python3-cairo gtk4 gtksourceview5 python3-evdev python3-pip
else
  say "Unknown package manager: install GTK4, GtkSourceView 5, PyGObject, pycairo and python-evdev, then re-run"
fi

say "Fetching pxmouse into $SRC_DIR"
if [ -d "$SRC_DIR/.git" ]; then
  git -C "$SRC_DIR" pull --ff-only --quiet || say "Could not fast-forward (local changes?); using the existing checkout"
elif [ -e "$SRC_DIR" ]; then
  die "$SRC_DIR exists but is not a git checkout; move it away or set PXMOUSE_DIR"
else
  mkdir -p "$(dirname "$SRC_DIR")"
  git clone --quiet --depth 1 "$REPO_URL" "$SRC_DIR"
fi

say "Running the installer (sudo will ask for your password for device permissions)"
"$SRC_DIR/install.sh" --udev "$@"

cat <<EOF

pxmouse is installed.

  Panel:   ~/.local/bin/pxmouse-gui    (or the "PRO X" app icon)
  CLI:     ~/.local/bin/pxmouse --help
  Check:   ~/.local/bin/pxmouse doctor
  Engine:  systemctl --user status pxmouse.service

Log out and back in once (or reboot) so the new input-group membership takes effect,
then plug in the Superlight receiver and open the panel.
If the panel does not open, run this in a terminal and keep the output:
  ~/.local/bin/pxmouse-gui ; ~/.local/bin/pxmouse doctor
EOF
