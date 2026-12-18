# Maintainer: Linux Keyboard contributors
# Build from the cloned repository:  makepkg -si
pkgname=linux-keyboard
pkgver=1.4.0
pkgrel=1
pkgdesc="On-screen keyboard for KDE Plasma with HeliBoard features (layouts, popups, suggestions, floating/docked)"
arch=('any')
url="https://github.com/Dakodd/linux-keyboard"
license=('GPL-3.0-or-later')
depends=('python' 'python-pyqt6' 'python-xlib' 'python-gobject' 'at-spi2-core')
optdepends=('xdotool: Unicode typing fallback on X11'
            'qt6-multimedia: key press sound'
            'wl-clipboard: Unicode/emoji typing into native Wayland apps'
            'plasma-workspace: Plasma widget and keyboard layout sync')
install=linux-keyboard.install
source=()

package() {
  local src="$startdir"
  install -dm755 "$pkgdir/usr/lib/linux-keyboard"
  cp -r "$src/linux_keyboard" "$pkgdir/usr/lib/linux-keyboard/"
  find "$pkgdir/usr/lib/linux-keyboard" -name '__pycache__' -type d -prune -exec rm -rf {} +
  python -m compileall -q -d /usr/lib/linux-keyboard "$pkgdir/usr/lib/linux-keyboard"

  install -Dm755 /dev/stdin "$pkgdir/usr/bin/linux-keyboard" <<'SH'
#!/bin/sh
export PYTHONPATH="/usr/lib/linux-keyboard${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m linux_keyboard "$@"
SH
  sed 's|@BIN@|/usr/bin/linux-keyboard|g' "$src/packaging/linux-keyboard.desktop" \
    | install -Dm644 /dev/stdin "$pkgdir/usr/share/applications/linux-keyboard.desktop"
  sed 's|@BIN@|/usr/bin/linux-keyboard|g' "$src/packaging/linux-keyboard-autostart.desktop" \
    | install -Dm644 /dev/stdin "$pkgdir/usr/share/linux-keyboard/linux-keyboard-autostart.desktop"
  install -Dm644 "$src/packaging/linux-keyboard.svg" "$pkgdir/usr/share/icons/hicolor/scalable/apps/linux-keyboard.svg"
  install -Dm644 "$src/packaging/70-linux-keyboard-uinput.rules" "$pkgdir/usr/lib/udev/rules.d/70-linux-keyboard-uinput.rules"
  install -Dm644 "$src/packaging/linux-keyboard-uinput.conf" "$pkgdir/usr/lib/modules-load.d/linux-keyboard-uinput.conf"
  # optional, not active by default: copy to /etc/udev/rules.d to enable "show on click / tap"
  install -Dm644 "$src/packaging/71-linux-keyboard-pointer.rules" "$pkgdir/usr/share/linux-keyboard/71-linux-keyboard-pointer.rules"

  local pid=io.github.linuxkeyboard.toggle
  install -dm755 "$pkgdir/usr/share/plasma/plasmoids"
  cp -r "$src/plasmoid/$pid" "$pkgdir/usr/share/plasma/plasmoids/"
  sed -i 's|@BIN@|/usr/bin/linux-keyboard|g' "$pkgdir/usr/share/plasma/plasmoids/$pid/contents/ui/main.qml"
  install -Dm644 "$src/README.md" "$pkgdir/usr/share/doc/linux-keyboard/README.md"
}
