"""Application wiring: window, engine, backend, tray, IPC, AT-SPI, clipboard."""
from __future__ import annotations

import json
import math
import os
import shutil
import signal
import subprocess
import struct
import sys
import time
import wave

from PyQt6.QtCore import QEventLoop, QMimeData, QObject, QProcess, QProcessEnvironment, QTimer, Qt
from PyQt6.QtGui import QAction, QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PyQt6.QtNetwork import QLocalServer
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import __version__
from .backends import UInputBackend, create_backend
from .cli import socket_path
from .config import Config, data_home
from .engine import Engine
from .keycodes import KEY
from .layouts import load_languages
from .panels import ClipboardHistory
from .window import KeyboardWindow, LauncherBubble


REBUILD_KEYS = {"number_row", "number_hints", "show_language_key", "show_emoji_key", "show_modifier_row",
                "theme", "custom_colors", "key_borders", "key_radius", "key_gap", "font_scale", "show_key_hints",
                "one_handed", "one_handed_width", "opacity", "show_toolbar", "toolbar_keys", "always_on_top",
                "toolbar_height", "toolbar_mode_button", "toolbar_hide_button", "toolbar_drag_handle",
                "drag_handle_size", "resize_grip_size",
                "mode", "dock_edge", "dock_width", "dock_height", "reserve_space", "height_scale", "screen", "*"}


def make_icon() -> QIcon:
    icon = QIcon.fromTheme("input-keyboard-virtual")
    if not icon.isNull():
        return icon
    pm = QPixmap(64, 64)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#3daee9"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(4, 14, 56, 36, 8, 8)
    p.setBrush(QColor("white"))
    for row in range(2):
        for col in range(6):
            p.drawRect(10 + col * 8, 20 + row * 9, 5, 5)
    p.drawRect(18, 39, 28, 5)
    p.end()
    return QIcon(pm)


def make_dbus_adaptor(app):
    """D-Bus service io.github.LinuxKeyboard /Keyboard (control + reports from the KWin script)."""
    try:
        from PyQt6.QtCore import pyqtClassInfo, pyqtSlot
        from PyQt6.QtDBus import QDBusAbstractAdaptor, QDBusConnection
    except ImportError:
        return None

    @pyqtClassInfo("D-Bus Interface", "io.github.LinuxKeyboard")
    class Adaptor(QDBusAbstractAdaptor):
        @pyqtSlot(str)
        def report(self, message):
            app.kwin_reports.append(message)
            del app.kwin_reports[:-20]

        @pyqtSlot()
        def show(self):
            app.show(manual=True)

        @pyqtSlot()
        def hide(self):
            app.hide()

        @pyqtSlot()
        def toggle(self):
            app.toggle()

    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return None
    adaptor = Adaptor(app)
    bus.registerObject("/Keyboard", app)
    if not bus.registerService("io.github.LinuxKeyboard"):
        print("[linux-keyboard] D-Bus name io.github.LinuxKeyboard is taken")
    return adaptor


def autostart_file():
    from pathlib import Path
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "autostart" / "linux-keyboard.desktop"


def set_autostart(enabled: bool):
    import shutil
    path = autostart_file()
    if not enabled:
        path.unlink(missing_ok=True)
        return
    from pathlib import Path
    pkg_parent = Path(__file__).resolve().parents[1]
    # <prefix>/lib/linux-keyboard/linux_keyboard/app.py -> <prefix>/bin/linux-keyboard (sets PYTHONPATH)
    launcher = pkg_parent.parent.parent / "bin" / "linux-keyboard"
    if pkg_parent.name == "linux-keyboard" and launcher.is_file():
        exe = str(launcher)
    else:
        exe = shutil.which("linux-keyboard") or f"env PYTHONPATH={pkg_parent} {sys.executable} -m linux_keyboard"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[Desktop Entry]\nType=Application\nName=Linux Keyboard\n"
                    f"Exec={exe}\nIcon=linux-keyboard\nTerminal=false\nNoDisplay=true\n"
                    "X-KDE-autostart-phase=1\n", encoding="utf-8")


class KeyboardApp(QObject):
    def __init__(self, qapp: QApplication, args):
        super().__init__()
        self.qapp = qapp
        self.args = args
        self.cfg = Config(getattr(args, "config", None))
        self.cfg.data["autostart"] = autostart_file().exists()
        self.languages = load_languages()
        self.backend = create_backend(getattr(args, "backend", None) or self.cfg.get("backend"))
        self.kde = None
        self._init_kde()
        self.engine = Engine(self.cfg, self.backend, self.languages, unicode_sender=self.paste_text,
                             layout_switcher=self._switch_system_layout)
        self.engine.action_handler = self.handle_action
        self.engine.listeners.append(self._note_activity)
        if self.kde and self.kde.ok:
            # follow the active system layout at start instead of overriding it
            current = self.kde.current()
            if current:
                self._system_layout_changed(current)
        self.clip_history = ClipboardHistory(int(self.cfg.get("clipboard_history_size")))
        self._ignore_clip = None
        self._restore_token = 0
        self.window = KeyboardWindow(self.engine, self.cfg, self.clip_history)
        self.window.action.connect(self.handle_action)
        self.window.emoji.picked.connect(self._emoji_picked)
        self.window.clip.picked.connect(lambda t: self.paste_text(t, self.engine.terminal, restore=False))
        self.window.view.keyPressed.connect(self._feedback)
        self.shown_by = None
        self.settings_dialog = None
        self.tray = None
        self.bubble = None
        self.sound = None
        self.watcher = None
        self.atspi_state = "disabled"
        self.hide_timer = QTimer(self, singleShot=True, timeout=self._auto_hide)
        self._hiding = False
        self._shown_at = 0.0
        self.atspi_events: list[str] = []
        self._focused_editable = None     # last focus event: editable field info or None
        self._manual_hide_at = 0.0
        self.pointer = None
        self.qapp.clipboard().dataChanged.connect(self._clipboard_changed)
        self.cfg.on_change(self.on_config)
        self._setup_tray()
        self._setup_bubble()
        self._setup_ipc()
        self._setup_atspi()
        self.kwin = None
        self.kwin_reports = []
        self.dbus_adaptor = make_dbus_adaptor(self)
        self._setup_pointer()
        from .downloader import DictionaryDownloader
        self.downloader = DictionaryDownloader(self.cfg, self)
        self.downloader.finished.connect(self._dictionary_ready)
        self.downloader.failed.connect(lambda lang, err: print(f"[linux-keyboard] dictionary {lang}: {err}"))
        QTimer.singleShot(3000, self.download_dictionaries)
        self._update_reserve()
        if getattr(args, "command", "") == "settings":
            QTimer.singleShot(0, lambda: self.open_settings(getattr(args, "arg", "")))
        if self.cfg.get("show_on_start") or getattr(args, "show", False):
            self.show(manual=True)
        else:
            self._update_bubble()

    # ------------------------------------------------------------ system --
    def _init_kde(self):
        try:
            from .kde import KdeLayouts, is_plasma
            if is_plasma() or os.environ.get("LINUX_KEYBOARD_FORCE_KDE"):
                self.kde = KdeLayouts(self)
                if self.kde.ok:
                    self.kde.layoutChanged.connect(self._system_layout_changed)
        except Exception as exc:  # noqa: BLE001
            print(f"[linux-keyboard] KDE integration unavailable: {exc}")
            self.kde = None

    def _switch_system_layout(self, lang) -> bool:
        if self.kde and self.kde.ok:
            return self.kde.switch_to(lang.xkb)
        return False

    def _system_layout_changed(self, xkb):
        self.engine.system_layout = xkb
        if not self.cfg.get("sync_system_layout"):
            return
        for lid in self.engine.enabled_languages():
            if self.languages[lid].xkb.split("(")[0] == xkb and lid != self.engine.lang_id:
                self.engine.lang_id = lid
                self.cfg.set("current_language", lid)
                self.engine.update_suggestions()
                self.engine.notify()
                break

    # ------------------------------------------------------------ config --
    def on_config(self, key, value):
        if key in REBUILD_KEYS:
            self.window.apply_config()
            if self.bubble:
                self.bubble.apply_config()
        if key in ("languages", "auto_download_dictionaries", "*"):
            QTimer.singleShot(0, self.download_dictionaries)
        if key in ("languages", "*"):
            if self.engine.lang_id not in self.engine.enabled_languages():
                self.engine.set_language(self.engine.enabled_languages()[0])
            self.engine.notify()
        if key == "current_language" and value != self.engine.lang_id and value in self.languages:
            self.engine.set_language(value)
        if key in ("tray_icon", "*"):
            self._setup_tray()
        if key in ("launcher_bubble", "*"):
            self._setup_bubble()
            self._update_bubble()
        if key in ("auto_show", "auto_hide", "*"):
            self._setup_atspi()
        if key in ("auto_show", "show_on_click", "*"):
            self._setup_pointer()
        if key in ("reserve_space", "*"):
            self._update_reserve()
        if key in ("autostart", "*"):
            set_autostart(bool(self.cfg.get("autostart")))
        if key == "clipboard_history_size":
            self.clip_history.size = int(value)
        if key in ("show_suggestions", "incognito", "learn_words", "toolbar_suggestions"):
            self.engine.update_suggestions()
            self.engine.notify()

    def dictionary_names(self):
        return sorted({self.languages[l].dict_name for l in self.engine.enabled_languages()})

    def download_dictionaries(self, force=False):
        if getattr(self, "_closed", False):
            return
        self.downloader.ensure(self.dictionary_names(), force=force)

    def _dictionary_ready(self, lang, count):
        if getattr(self, "_closed", False):
            return
        print(f"[linux-keyboard] dictionary {lang}: {count} words downloaded")
        self.engine._dicts.pop(lang, None)       # reloaded with the big list on next use
        self.engine.update_suggestions()
        self.engine.notify()

    def reload_layouts(self):
        self.languages.clear()
        self.languages.update(load_languages())
        self.engine.notify()
        self.window.view.rebuild()

    def restart(self):
        self.cleanup()
        os.execv(sys.executable, [sys.executable, "-m", "linux_keyboard"] + sys.argv[1:])

    # ------------------------------------------------------- visibility --
    def show(self, manual=True):
        self.hide_timer.stop()
        if not self.window.isVisible() or self._hiding:
            self._hiding = False
            self.window.animate_show()
            self.window.raise_()
            self.shown_by = "manual" if manual else "auto"
        elif manual:
            self.shown_by = "manual"
        self._shown_at = time.monotonic()
        self._update_bubble()

    def hide(self, manual=True):
        self.hide_timer.stop()
        if manual:
            self._manual_hide_at = time.monotonic()
        self.shown_by = None
        if self.window.isVisible() and not (self._hiding and self.window.animating()):
            self._hiding = True

            def done():
                self._hiding = False
                self._update_bubble()
            self.window.animate_hide(done)
        self._update_bubble()

    def visible(self) -> bool:
        return self.window.isVisible() and not self._hiding

    def toggle(self):
        if self.visible():
            self.hide()
        else:
            self.show(manual=True)

    def set_mode(self, mode):
        self.cfg.set("mode", mode)
        if self.window.isVisible():
            self.window.place()
        self._update_reserve()

    # ------------------------------------------------------------ actions --
    def handle_action(self, action: str):
        if action == "hide":
            self.hide()
        elif action == "settings" or action.startswith("settings:"):
            self.open_settings(action.partition(":")[2])
        elif action == "panel:emoji":
            self.window.show_panel("emoji")
        elif action == "panel:clipboard":
            self.window.show_panel("clipboard")
        elif action == "toggle_mode":
            self.set_mode("dock" if self.cfg.get("mode") == "float" else "float")
        elif action == "toggle_one_handed":
            order = ["off", "left", "right"]
            self.cfg.set("one_handed", order[(order.index(self.cfg.get("one_handed")) + 1) % 3])
        elif action == "toggle_incognito":
            self.cfg.set("incognito", not self.cfg.get("incognito"))
        elif action == "enter_pressed":
            if self.cfg.get("hide_on_enter"):
                self.hide()
        else:
            # toolbar actions handled by the engine (pages, shortcuts, languages)
            if action.startswith(("page:", "lang:")) or action in self.engine.SHORTCUTS:
                if action.startswith("page:"):
                    self.window.show_panel("keys")
                self.engine.do_action(action)

    def open_settings(self, tab=""):
        from .settings_dialog import SettingsDialog
        if self.settings_dialog is None:
            self.settings_dialog = SettingsDialog(self)
            self.settings_dialog.finished.connect(self._settings_closed)
        if tab:
            self.settings_dialog.open_tab(tab)
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def _settings_closed(self):
        self.settings_dialog.deleteLater()
        self.settings_dialog = None

    def _emoji_picked(self, s):
        if s == "\b":
            self.engine.backspace()
        else:
            self.engine.commit_text(s)

    # ---------------------------------------------------------- clipboard --
    def paste_text(self, text: str, terminal: bool = False, restore: bool = True) -> bool:
        """Type arbitrary Unicode text by pasting it through the clipboard."""
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
            return self._paste_wayland(text, terminal, restore)
        cb = self.qapp.clipboard()
        old = None
        if restore:
            src = cb.mimeData()
            if src is not None:
                old = QMimeData()
                for fmt in src.formats():
                    old.setData(fmt, src.data(fmt))
        self._ignore_clip = text
        cb.setText(text)
        self.qapp.processEvents()
        self._send_paste_shortcut(terminal)
        # serve the clipboard request of the target application before typing on
        loop = QEventLoop()
        QTimer.singleShot(90, loop.quit)
        loop.exec()
        if restore:
            self._restore_token += 1
            token = self._restore_token

            def do_restore():
                if token == self._restore_token and cb.text() == text:
                    if old is not None and old.formats():
                        cb.setMimeData(old)
                    else:
                        cb.clear()
                    self._ignore_clip = None
            QTimer.singleShot(600, do_restore)
        return True

    def _send_paste_shortcut(self, terminal):
        mode = self.cfg.get("paste_shortcut")
        if mode == "auto":
            mode = "ctrl+shift+v" if terminal else "ctrl+v"
        if mode == "shift+insert":
            self.backend.tap(KEY["INSERT"], [KEY["LEFTSHIFT"]])
        elif mode == "ctrl+shift+v":
            self.backend.tap(KEY["V"], [KEY["LEFTCTRL"], KEY["LEFTSHIFT"]])
        else:
            self.backend.tap(KEY["V"], [KEY["LEFTCTRL"]])

    def _paste_wayland(self, text, terminal, restore):
        """Wayland clipboard through wl-clipboard (KWin data-control), for native Wayland apps."""
        old = None
        if restore:
            r = subprocess.run(["wl-paste", "--no-newline", "--type", "text/plain"], capture_output=True,
                               timeout=2)
            old = r.stdout if r.returncode == 0 else None
        self._ignore_clip = text
        subprocess.run(["wl-copy", "--", text], timeout=2)
        self._send_paste_shortcut(terminal)
        loop = QEventLoop()
        QTimer.singleShot(90, loop.quit)
        loop.exec()
        if restore:
            self._restore_token += 1
            token = self._restore_token

            def do_restore():
                if token != self._restore_token:
                    return
                if old:
                    subprocess.run(["wl-copy"], input=old, timeout=2)
                else:
                    subprocess.run(["wl-copy", "--clear"], timeout=2)
            QTimer.singleShot(600, do_restore)
        return True

    def _clipboard_changed(self):
        if not self.cfg.get("clipboard_history"):
            return
        text = self.qapp.clipboard().text()
        if text and text == self._ignore_clip:
            return
        if self.engine.password:
            return
        if self.clip_history.add(text) and self.window.stack.currentWidget() is self.window.clip:
            self.window.clip.refresh()

    # ----------------------------------------------------------- feedback --
    def _feedback(self, key):
        if not self.cfg.get("sound_on_keypress"):
            return
        if self.sound is None:
            try:
                from PyQt6.QtCore import QUrl
                from PyQt6.QtMultimedia import QSoundEffect
                path = data_home() / "click.wav"
                if not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with wave.open(str(path), "wb") as w:
                        w.setnchannels(1)
                        w.setsampwidth(2)
                        w.setframerate(44100)
                        frames = b"".join(struct.pack("<h", int(12000 * math.exp(-i / 180.0)
                                                                * math.sin(i * 2 * math.pi * 1800 / 44100)))
                                          for i in range(1600))
                        w.writeframes(frames)
                self.sound = QSoundEffect(self)
                self.sound.setSource(QUrl.fromLocalFile(str(path)))
            except Exception as exc:  # noqa: BLE001
                print(f"[linux-keyboard] sound unavailable: {exc}")
                self.sound = False
        if self.sound:
            self.sound.setVolume(float(self.cfg.get("sound_volume")))
            self.sound.play()

    # --------------------------------------------------------------- tray --
    def _setup_tray(self):
        want = bool(self.cfg.get("tray_icon")) and QSystemTrayIcon.isSystemTrayAvailable()
        if want and self.tray is None:
            self.tray = QSystemTrayIcon(make_icon(), self)
            self.tray.setToolTip("Linux Keyboard")
            menu = QMenu()
            for text, slot in (("Show / hide", self.toggle), ("Floating window", lambda: self.set_mode("float")),
                               ("Dock to screen edge", lambda: self.set_mode("dock")),
                               ("Next language", lambda: self.engine.switch_language(1)),
                               ("Settings…", self.open_settings), ("Quit", self.quit)):
                act = QAction(text, menu)
                act.triggered.connect(slot)
                menu.addAction(act)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(self._tray_activated)
            self.tray.show()
            self._tray_menu = menu
        elif not want and self.tray is not None:
            self.tray.hide()
            self.tray.deleteLater()
            self.tray = None

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.MiddleClick):
            self.toggle()

    def bubble_mode(self) -> str:
        mode = self.cfg.get("launcher_bubble")
        if mode is True:
            return "always"
        if mode in (False, None):
            return "off"
        return mode if mode in ("auto", "always", "off") else "auto"

    def _setup_bubble(self):
        on = self.bubble_mode() != "off"
        if on and self.bubble is None:
            self.bubble = LauncherBubble(self.cfg)
            self.bubble.clicked.connect(lambda: self.show(manual=True))
        elif not on and self.bubble is not None:
            self.bubble.close()
            self.bubble.deleteLater()
            self.bubble = None

    def _update_bubble(self):
        """⌨ button: guarantees a way back when the keyboard is hidden but a text field has focus."""
        if getattr(self, "_closed", False):
            return
        if self.bubble is None:
            return
        mode = self.bubble_mode()
        want = not self.visible() and (mode == "always" or (mode == "auto" and self._focused_editable is not None))
        if want != self.bubble.isVisible():
            self.bubble.setVisible(want)

    # ---------------------------------------------------------------- IPC --
    def _setup_ipc(self):
        self.socket_path = socket_path()
        os.makedirs(os.path.dirname(self.socket_path), mode=0o700, exist_ok=True)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self.server.listen(self.socket_path):
            QLocalServer.removeServer(self.socket_path)
            if not self.server.listen(self.socket_path):
                print(f"[linux-keyboard] cannot listen on {self.socket_path}: {self.server.errorString()}")
        self.server.newConnection.connect(self._ipc_connection)

    def _ipc_connection(self):
        sock = self.server.nextPendingConnection()
        sock.readyRead.connect(lambda: self._ipc_read(sock))

    def _ipc_read(self, sock):
        if not sock.canReadLine():
            return
        cmd = bytes(sock.readLine()).decode().strip()
        reply = self.command(cmd)
        sock.write((json.dumps(reply, ensure_ascii=False) + "\n").encode())
        sock.flush()
        sock.disconnectFromServer()

    def command(self, cmd: str):
        name, _, arg = cmd.partition(" ")
        if name == "show":
            self.show(manual=True)
        elif name == "hide":
            self.hide()
        elif name == "toggle":
            self.toggle()
        elif name == "settings":
            self.open_settings(arg)
        elif name in ("float", "dock"):
            self.set_mode(name)
        elif name == "lang":
            if arg in ("", "next"):
                self.engine.switch_language(1)
            else:
                self.engine.set_language(arg)
        elif name == "quit":
            QTimer.singleShot(0, self.quit)
        elif name == "set":       # set <key> <json value>
            key, _, raw = arg.partition(" ")
            if key not in self.cfg.data:
                return {"ok": False, "error": f"unknown setting {key!r}"}
            try:
                value = json.loads(raw)
            except ValueError:
                value = raw
            self.cfg.set(key, value)
        elif name == "xprops":    # diagnostics: focus related X11 properties of the window
            if not self.window.x11.ok:
                return {"ok": False, "error": "not running on X11/XWayland"}
            return {"ok": True, **self.window.x11.focus_props(self.window.winId())}
        elif name == "events":    # diagnostics: last accessibility events
            return {"ok": True, "atspi": self.atspi_state, "events": self.atspi_events,
                    "auto_show": self.cfg.get("auto_show"), "auto_hide": self.cfg.get("auto_hide")}
        elif name == "get":
            return {"ok": True, "value": self.cfg.get(arg)}
        elif name == "focus":     # testing hook: simulate an AT-SPI focus event
            self._on_focus_event(json.loads(arg))
        elif name == "press":     # testing hook: press keys by label
            for label in arg.split():
                self._press_label(label)
        elif name == "keys":      # testing hook: global centres of the visible keys
            view = self.window.view
            keys = []
            for rect, key in view.rects:
                c = view.mapToGlobal(rect.center().toPoint())
                keys.append({"label": key.label, "action": key.action, "x": c.x(), "y": c.y()})
            return {"ok": True, "keys": keys, **self.status()}
        elif name not in ("status", "ping"):
            return {"ok": False, "error": f"unknown command {name!r}"}
        return {"ok": True, **self.status()}

    def _press_label(self, label):
        for _, key in self.window.view.rects:
            if key.label == label or key.action == label:
                self.engine.press(key)
                return

    def status(self):
        return {"visible": self.visible(), "animating": self.window.animating(),
                "reserve": self.reserve_state(), "click": self.click_state(),
                "dictionaries": {d: self.downloader.status(d) for d in self.dictionary_names()},
                "bubble": ([self.bubble.x(), self.bubble.y(), self.bubble.width(), self.bubble.height()]
                           if self.bubble is not None and self.bubble.isVisible() else None),
                "gesture": self.window.view.gesture_word if self.window.view.swipe_mode == "gesture" else "", "mode": self.cfg.get("mode"),
                "language": self.engine.lang_id, "page": self.engine.page,
                "backend": self.backend.name, "atspi": self.atspi_state, "shown_by": self.shown_by,
                "geometry": [self.window.x(), self.window.y(), self.window.width(), self.window.height()]}

    def diagnostics(self):
        session = os.environ.get("XDG_SESSION_TYPE", "?")
        return {
            "Version": __version__,
            "Session": f"{session} / {os.environ.get('XDG_CURRENT_DESKTOP', '?')} / Qt platform: "
                       f"{QGuiApplication.platformName()}",
            "Input backend": self.backend.name,
            "/dev/uinput writable": "yes" if UInputBackend.available() else
            "no — run install.sh --uinput-rule (see README)",
            "KDE layout sync": ("on, layouts: " + ", ".join(self.kde.layouts)) if self.kde and self.kde.ok
            else "not available (not Plasma or org.kde.keyboard missing)",
            "AT-SPI auto show": self.atspi_state,
            "Reserve space": self.reserve_state(),
            "Show on click / tap": self.click_state(),
            "Dictionaries": "; ".join(f"{d}: {self.downloader.status(d)}" for d in self.dictionary_names()),
            "Control socket": self.socket_path,
        }

    # -------------------------------------------------------------- AT-SPI --
    def _setup_atspi(self):
        if getattr(self, "_closed", False):
            return
        want = self.cfg.get("auto_show") or self.cfg.get("auto_hide")
        if want and self.watcher is None:
            self.watcher = QProcess(self)
            env = QProcessEnvironment.systemEnvironment()
            env.insert("LINUX_KEYBOARD_PID", str(os.getpid()))
            pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            env.insert("PYTHONPATH", pkg_parent + os.pathsep + env.value("PYTHONPATH", ""))
            self.watcher.setProcessEnvironment(env)
            self.watcher.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
            self.watcher.readyReadStandardOutput.connect(self._watcher_output)
            self.watcher.finished.connect(self._watcher_finished)
            self.atspi_state = "starting"
            self.watcher.start(sys.executable, ["-m", "linux_keyboard.atspi_watcher"])
        elif not want and self.watcher is not None:
            self.watcher.finished.disconnect()
            self.watcher.terminate()          # SIGTERM: the watcher restores the a11y flag
            if not self.watcher.waitForFinished(2000):
                self.watcher.kill()
                self.watcher.waitForFinished(1000)
            self.watcher = None
            self.atspi_state = "disabled"

    def _watcher_finished(self, *_):
        self.watcher = None
        if self.atspi_state == "error":
            return
        # the accessibility bus can restart (e.g. after a Plasma restart): start again with back-off
        self.atspi_state = "restarting"
        self._watcher_restarts = getattr(self, "_watcher_restarts", 0) + 1
        delay = min(30000, 1000 * 2 ** min(self._watcher_restarts, 5))
        QTimer.singleShot(delay, self._setup_atspi)

    def _watcher_output(self):
        while self.watcher is not None and self.watcher.canReadLine():
            line = bytes(self.watcher.readLine()).decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            kind = ev.get("event")
            if kind == "ready":
                self.atspi_state = "running"
                self._watcher_restarts = 0
            elif kind == "error":
                self.atspi_state = "error"
                print(f"[linux-keyboard] {ev.get('message')}")
            elif kind == "warning":
                print(f"[linux-keyboard] AT-SPI: {ev.get('message')}")
            elif kind in ("focus", "caret"):
                self._log_event(ev)
                if kind == "focus":
                    self._on_focus_event(ev)
                else:
                    self._on_caret_event(ev)

    def _log_event(self, ev):
        """Keep the last accessibility events for `linux-keyboard diagnose`."""
        entry = f"{time.strftime('%H:%M:%S')} {ev.get('event')} app={ev.get('app') or '?'} " \
                f"role={ev.get('role')} editable={ev.get('editable')}"
        self.atspi_events.append(entry)
        del self.atspi_events[:-15]

    def _note_activity(self):
        self._last_activity = time.monotonic()

    def _on_focus_event(self, ev):
        self._focused_editable = ev if ev.get("editable") else None
        QTimer.singleShot(0, self._update_bubble)
        if ev.get("editable"):
            self.hide_timer.stop()
            self.engine.set_context(ev.get("before"), password=bool(ev.get("password")),
                                    terminal=bool(ev.get("terminal")))
            if self.cfg.get("auto_show") and not self.visible():
                self.show(manual=False)
        else:
            self.engine.reset_context()
            self.engine.password = False
            self._schedule_auto_hide()

    def _on_caret_event(self, ev):
        """Caret moved without typing = the user clicked into a field that already had focus."""
        if not (ev.get("editable") and self.cfg.get("auto_show") and self.cfg.get("show_on_caret")):
            return
        if self.visible() or time.monotonic() - getattr(self, "_last_activity", 0.0) < 0.6:
            return
        self.engine.set_context(None, password=bool(ev.get("password")), terminal=bool(ev.get("terminal")))
        self.show(manual=False)

    def _may_auto_hide(self) -> bool:
        return bool(self.cfg.get("auto_hide")) and self.visible() and \
            (self.shown_by == "auto" or bool(self.cfg.get("auto_hide_manual")))

    def _schedule_auto_hide(self):
        if not self._may_auto_hide():
            return
        # ignore the focus change caused by the click that opened the keyboard (tray, widget, panel)
        if self.shown_by == "manual" and time.monotonic() - self._shown_at < 1.2:
            return
        self.hide_timer.start(int(self.cfg.get("auto_hide_delay")))

    def _auto_hide(self):
        if self._may_auto_hide():
            self.hide(manual=False)

    # ------------------------------------------------- click / tap detection --
    def _setup_pointer(self):
        want = bool(self.cfg.get("show_on_click")) and bool(self.cfg.get("auto_show"))
        if want and self.pointer is None:
            from .pointer_monitor import PointerMonitor
            self.pointer = PointerMonitor(self)
            self.pointer.pressed.connect(self._on_pointer_press)
            self.pointer.start()
        elif not want and self.pointer is not None:
            self.pointer.stop()
            self.pointer = None

    def _on_pointer_press(self):
        """A click or tap somewhere. If a text field keeps the focus after it, show the keyboard."""
        if self.visible():
            return                      # clicks on the keyboard itself, the tray, the widget...
        pressed_at = time.monotonic()
        QTimer.singleShot(250, lambda: self._check_click(pressed_at))

    def _check_click(self, pressed_at):
        if getattr(self, "_closed", False):
            return
        if self.visible() or not self.cfg.get("auto_show"):
            return
        if self._manual_hide_at >= pressed_at - 0.3:
            return                      # this click was the one that hid the keyboard
        info = self._focused_editable
        if info is None:
            return
        self.engine.set_context(None, password=bool(info.get("password")), terminal=bool(info.get("terminal")))
        self.show(manual=False)

    # ---------------------------------------------------------------- exit --
    def click_state(self) -> str:
        if not (self.cfg.get("show_on_click") and self.cfg.get("auto_show")):
            return "off"
        return self.pointer.status() if self.pointer else "off"

    def reserve_state(self) -> str:
        if not self.cfg.get("reserve_space"):
            return "off (Settings → Window & visibility)"
        if self.cfg.get("mode") == "float":
            return "inactive in floating mode"
        if self.kwin is not None:
            if not self.kwin.loaded:
                return f"KWin script NOT loaded: {self.kwin.error}"
            last = self.kwin_reports[-1] if self.kwin_reports else "no report from the script yet"
            return f"KWin script loaded; last report: {last}"
        return "X11 struts (no KWin)"

    def _update_reserve(self):
        """Use the KWin script for reserving space on Plasma, X11 struts elsewhere."""
        want = bool(self.cfg.get("reserve_space"))
        if want and self.kwin is None and (self.kde is not None or os.environ.get("LINUX_KEYBOARD_FORCE_KDE")):
            from .kwin import KWinReserve
            self.kwin = KWinReserve()
            if not self.kwin.load():
                print(f"[linux-keyboard] KWin script not loaded: {self.kwin.error}; using X11 struts")
        elif not want and self.kwin is not None:
            self.kwin.unload()
            self.kwin = None
        self.window.kwin_mode = bool(self.kwin and self.kwin.loaded)
        if self.window.isVisible() and not self.window.animating():
            self.window.place()
        else:
            self.window.update_title()

    def cleanup(self):
        self._closed = True
        self.engine.listeners.clear()          # no late timer may touch destroyed widgets
        self.hide_timer.stop()
        if getattr(self, "pointer", None) is not None:
            self.pointer.stop()
        if getattr(self, "kwin", None) is not None:
            if self.window.isVisible():
                self.window.hide()              # the script restores the windows on windowRemoved
                self.qapp.sync()
                loop = QEventLoop()
                QTimer.singleShot(150, loop.quit)
                loop.exec()
            self.kwin.unload()
        try:
            self.qapp.clipboard().dataChanged.disconnect(self._clipboard_changed)
        except (TypeError, RuntimeError):
            pass
        if self.on_config in self.cfg._listeners:
            self.cfg._listeners.remove(self.on_config)
        if self.tray is not None:
            self.tray.hide()
        if self.bubble is not None:
            self.bubble.close()
        if self.watcher is not None:
            self.watcher.finished.disconnect()
            self.watcher.terminate()          # SIGTERM: the watcher restores the a11y flag
            if not self.watcher.waitForFinished(2000):
                self.watcher.kill()
                self.watcher.waitForFinished(1000)
            self.watcher = None
        try:
            self.server.close()
        except Exception:  # noqa: BLE001
            pass
        self.backend.close()

    def quit(self):
        self.cleanup()
        self.qapp.quit()


def run(args) -> int:
    # The keyboard must never take keyboard focus. KWin honours that for X11
    # (XWayland) windows, so xcb is the default platform even on Wayland.
    # QT_QPA_PLATFORM=wayland (often set globally on Arch) would make Qt ignore
    # WindowDoesNotAcceptFocus, so it is overridden unless LINUX_KEYBOARD_PLATFORM=wayland.
    platform = os.environ.get("LINUX_KEYBOARD_PLATFORM", "xcb")
    if platform == "xcb" and os.environ.get("DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"
    elif platform != "xcb":
        os.environ["QT_QPA_PLATFORM"] = platform
    else:
        print("[linux-keyboard] WARNING: no DISPLAY (XWayland); the keyboard may take focus from other windows")
    QApplication.setApplicationName("linux-keyboard")
    QApplication.setApplicationDisplayName("Linux Keyboard")
    QApplication.setDesktopFileName("linux-keyboard")
    qapp = QApplication(sys.argv[:1])
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setWindowIcon(make_icon())
    app = KeyboardApp(qapp, args)
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    tick = QTimer()
    tick.start(300)
    tick.timeout.connect(lambda: None)   # let Python handle POSIX signals
    qapp._lk_app = app
    return qapp.exec()
