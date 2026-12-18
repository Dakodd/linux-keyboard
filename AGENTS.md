# AGENTS.md — Linux Keyboard

Instructions for AI agents and developers working on this repository.

## What this is

On-screen keyboard for Linux, targeted at Arch Linux + KDE Plasma 6, modelled on the Android
keyboard HeliBoard (feature set and behaviour, not code). Python 3.10+, PyQt6. User-facing docs are
in Russian (`README.md`); code, comments and this file are in English.

## Layout of the code

```
linux_keyboard/
  cli.py             argparse CLI; talks to a running instance over a Unix socket
  app.py             KeyboardApp: wiring, tray, IPC server, AT-SPI process, clipboard paste, autostart
  engine.py          input logic without Qt: modifier state machine, routing chars -> key codes or
                     Unicode paste, auto-caps, double-space period, suggestions, auto-correct, languages
  layouts.py         Key/Language model, JSON layout loader, generated pages
                     (main, symbols, symbols2, fn, nav, numpad)
  keycodes.py        evdev key codes, US character map
  backends.py        uinput (raw ioctl, no python-evdev), XTEST (python-xlib), xdotool, dummy
  keyboard_view.py   painted key grid: press/long press popups/repeat/space & delete swipes
  panels.py          toolbar + suggestion strip, emoji panel, clipboard history
  window.py          top-level window: dock/float, X11 EWMH props (DOCK type, struts), launcher bubble
  settings_dialog.py settings window (sections like HeliBoard)
  kde.py             org.kde.keyboard D-Bus: switch / follow the active KDE layout
  kwin.py            loads data/kwin_reserve.js into KWin over D-Bus (moves windows out of the dock's way)
  gesture.py         gesture (swipe) typing decoder: shape (path vs. word templates) + timing
                     (pauses/turns aligned with letters by DP) + frequency prior
  downloader.py      auto-download of FrequencyWords lists into ~/.local/share/linux-keyboard/dicts
  pointer_monitor.py reads pointer devices only (BTN_LEFT/BTN_TOUCH, never devices with letter keys)
                     to show the keyboard on click/tap into an already focused field
  atspi_watcher.py   separate process: AT-SPI focus events -> JSON lines on stdout
  data/              layouts/*.json, dict/*.txt (frequency-ordered word lists), emoji.json
packaging/           .desktop, autostart, icon, udev rule + modules-load for /dev/uinput
plasmoid/            Plasma 6 widget (QML); @BIN@ is replaced by install.sh / PKGBUILD
install.sh, uninstall.sh, PKGBUILD, linux-keyboard.install
tests/               pytest (engine, model, GUI) + tests/e2e (Xvfb end-to-end, KDE D-Bus mock)
```

Key design decisions (keep them unless there is a strong reason):

- Keys carry **physical** evdev codes; the compositor applies the XKB layout. Characters not
  reachable in the active layout go through the clipboard (`wl-copy` on Wayland, Qt clipboard on X11).
- The window runs on **xcb/XWayland** with `WindowDoesNotAcceptFocus`, so KWin never focuses it.
- AT-SPI runs in a **separate process** to keep GLib's main loop away from Qt.
- The window must never get focus: `X11Props.set_no_focus` sets `WM_HINTS.input=0` and removes
  `WM_TAKE_FOCUS` (KWin activates windows advertising it). Keep `QT_QPA_PLATFORM=xcb` forced.
- Reserving space on Plasma = KWin script keyed on the window caption `Linux Keyboard [dock]`;
  elsewhere X11 struts. `base_available()` excludes the keyboard's own strut from the work area.
- `engine.py` must stay free of Qt imports so it is unit-testable.
- Paths (`config_dir()`, `data_home()`, `user_layout_dir()`, `cli.socket_path()`) are resolved
  lazily from environment variables — tests rely on this to stay out of the real home directory.

## Development setup

```bash
python3 -m venv --system-site-packages .venv          # system site packages give PyGObject (AT-SPI)
.venv/bin/pip install PyQt6 python-xlib pytest pytest-qt
.venv/bin/python -m linux_keyboard --show              # run from source
```

If Qt's xcb plugin cannot load (missing `libxcb-cursor0`, `libxcb-icccm4`, … and no root), download
the packages into `.devlibs/` without installing them system-wide; the test scripts pick them up:

```bash
mkdir -p .devlibs/deb && cd .devlibs/deb
apt download libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-util1
apt download openbox libobt2v5 libobrender32v5 libstartup-notification0 libimlib2t64  # WM for e2e
for f in *.deb; do dpkg -x "$f" ../root; done
```

The e2e test starts openbox from `.devlibs` when present (it honours `WM_TAKE_FOCUS` like KWin, so
focus regressions show up). Package names differ between Ubuntu releases (`apt-cache depends openbox`).

## Tests

```bash
tests/run_all.sh                 # everything (pytest + KDE D-Bus mock + Xvfb end-to-end)
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests   # unit + GUI only
tests/e2e/run_e2e.sh [shot.png]  # end-to-end only
```

Rules:

- Tests must never touch the user's real desktop session, `~/.config` or `~/.local/share`, the
  real dconf database (`GSETTINGS_BACKEND=memory`) or the network (`LINUX_KEYBOARD_OFFLINE=1`).
  This sandbox intercepts even 127.0.0.1 HTTP, so download tests use file:// URLs.
  `tests/conftest.py` redirects XDG dirs; the e2e test uses its own Xvfb display and `dbus-run-session`.
- In e2e, start the keyboard **before** the target app (as autostart does) so the app registers
  with the accessibility bus.
- Add a test for every behaviour change in `engine.py`; GUI behaviour goes to `tests/test_gui.py`.

## Rules for changes

- Do not change system keyboard settings (XKB options, KDE layout list, udev rules) from code or
  scripts without an explicit user flag (`--uinput-rule`, `--deps`). Switching the *active* KDE
  layout at runtime is allowed (it is what the user asks for with the language key).
- Never commit secrets, `.venv/`, `.devlibs/`, caches or build artefacts (see `.gitignore`).
- New settings go into `config.DEFAULTS` **and** the settings dialog; layout-affecting keys into
  `app.REBUILD_KEYS`.
- New languages: add `linux_keyboard/data/layouts/<id>.json` (+ optional `data/dict/<id>.txt`);
  the parametrized tests in `tests/test_model.py` pick them up automatically once listed there.
- Keep `README.md` (Russian, user-facing) in sync with features and with the "What was tested" section.

## Release checklist

1. Bump `linux_keyboard/__init__.py:__version__`, `PKGBUILD:pkgver`, plasmoid `metadata.json`.
2. `tests/run_all.sh` must pass.
3. `bash -n install.sh uninstall.sh PKGBUILD`; test `install.sh` / `uninstall.sh --purge` with a
   throw-away `HOME`.
