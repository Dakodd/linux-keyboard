#!/usr/bin/env bash
# Linux Keyboard uninstaller.
#
#   ./uninstall.sh                remove the program installed by install.sh (keeps settings)
#   ./uninstall.sh --purge        also remove settings, personal dictionaries and emoji history
#   ./uninstall.sh --uinput-rule  also remove the udev rules (/dev/uinput and pointer devices; sudo)
#   ./uninstall.sh --prefix DIR   if you installed with --prefix
set -euo pipefail

PREFIX="${HOME}/.local"
PURGE=0 UINPUT=0
PLASMOID_ID="io.github.linuxkeyboard.toggle"
while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) PREFIX="$2"; shift ;;
    --purge) PURGE=1 ;;
    --uinput-rule) UINPUT=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

APPDIR="$PREFIX/lib/linux-keyboard"
BIN="$PREFIX/bin/linux-keyboard"
MANIFEST="$APPDIR/install-manifest.txt"

if [ -x "$BIN" ]; then
  "$BIN" quit >/dev/null 2>&1 || true
fi

if [ -f "$MANIFEST" ]; then
  while IFS= read -r line; do
    case "$line" in
      plasmoid:*)
        id="${line#plasmoid:}"
        if command -v kpackagetool6 >/dev/null && kpackagetool6 -t Plasma/Applet -r "$id" >/dev/null 2>&1; then
          say "Removed Plasma widget $id"
        fi
        rm -rf "$PREFIX/share/plasma/plasmoids/$id"
        ;;
      uinput-rule|click-rule) UINPUT=1 ;;
      *) [ -e "$line" ] && rm -f "$line" && say "Removed $line" ;;
    esac
  done < "$MANIFEST"
else
  rm -f "$BIN" "$PREFIX/share/applications/linux-keyboard.desktop" \
        "$PREFIX/share/icons/hicolor/scalable/apps/linux-keyboard.svg"
  rm -rf "$PREFIX/share/plasma/plasmoids/$PLASMOID_ID"
fi
rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/linux-keyboard.desktop"
rm -rf "$APPDIR"
say "Removed $APPDIR"

if [ "$PURGE" = 1 ]; then
  rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/linux-keyboard" "${XDG_DATA_HOME:-$HOME/.local/share}/linux-keyboard"
  say "Removed settings and personal data"
fi

if [ "$UINPUT" = 1 ]; then
  say "Removing udev rule (needs sudo)"
  sudo rm -f /etc/udev/rules.d/70-linux-keyboard-uinput.rules /etc/modules-load.d/linux-keyboard-uinput.conf \
             /etc/udev/rules.d/71-linux-keyboard-pointer.rules
  sudo udevadm control --reload || true
fi
command -v update-desktop-database >/dev/null && update-desktop-database -q "$PREFIX/share/applications" 2>/dev/null || true
say "Linux Keyboard uninstalled."
