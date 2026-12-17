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
    exe = shutil.which("linux-keyboard") or f"{sys.executable} -m linux_keyboard"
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
        self.qapp.clipboard().dataChanged.connect(self._clipboard_changed)
        self.cfg.on_change(self.on_config)
        self._setup_tray()
        self._setup_bubble()
        self._setup_ipc()
        self._setup_atspi()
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
        if key == "autostart":
            set_autostart(bool(value))
        if key == "clipboard_history_size":
            self.clip_history.size = int(value)
        if key in ("show_suggestions", "incognito", "learn_words"):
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
        if not self.window.isVisible():
            self.window.place()
            self.window.show()
            self.window.raise_()
            self.shown_by = "manual" if manual else "auto"
        elif manual:
            self.shown_by = "manual"
        self._update_bubble()

    def hide(self):
        self.hide_timer.stop()
        self.window.hide()
        self.shown_by = None
        self._update_bubble()

    def toggle(self):
        if self.window.isVisible():
            self.hide()
        else:
            self.show(manual=True)

    def set_mode(self, mode):
        self.cfg.set("mode", mode)
        if self.window.isVisible():
            self.window.place()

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

    def _setup_bubble(self):
        if self.cfg.get("launcher_bubble") and self.bubble is None:
            self.bubble = LauncherBubble(self.cfg)
            self.bubble.clicked.connect(lambda: self.show(manual=True))
        elif not self.cfg.get("launcher_bubble") and self.bubble is not None:
            self.bubble.close()
            self.bubble.deleteLater()
            self.bubble = None

    def _update_bubble(self):
        if self.bubble is not None:
            self.bubble.setVisible(not self.window.isVisible())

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
        return {"visible": self.window.isVisible(), "mode": self.cfg.get("mode"),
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
            "Control socket": self.socket_path,
        }

    # -------------------------------------------------------------- AT-SPI --
    def _setup_atspi(self):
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
            self.watcher.kill()
            self.watcher.waitForFinished(1000)
            self.watcher = None
            self.atspi_state = "disabled"

    def _watcher_finished(self, *_):
        if self.atspi_state != "error":
            self.atspi_state = "stopped"
        self.watcher = None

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
            elif kind == "error":
                self.atspi_state = "error"
                print(f"[linux-keyboard] {ev.get('message')}")
            elif kind == "warning":
                print(f"[linux-keyboard] AT-SPI: {ev.get('message')}")
            elif kind == "focus":
                self._on_focus_event(ev)

    def _on_focus_event(self, ev):
        if ev.get("editable"):
            self.hide_timer.stop()
            self.engine.set_context(ev.get("before"), password=bool(ev.get("password")),
                                    terminal=bool(ev.get("terminal")))
            if self.cfg.get("auto_show") and not self.window.isVisible():
                self.show(manual=False)
        else:
            self.engine.reset_context()
            self.engine.password = False
            if self.cfg.get("auto_hide") and self.window.isVisible() and self.shown_by == "auto":
                self.hide_timer.start(int(self.cfg.get("auto_hide_delay")))

    def _auto_hide(self):
        if self.shown_by == "auto":
            self.hide()

    # ---------------------------------------------------------------- exit --
    def cleanup(self):
        self.hide_timer.stop()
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
    if "QT_QPA_PLATFORM" not in os.environ and os.environ.get("LINUX_KEYBOARD_PLATFORM", "xcb") == "xcb" \
            and os.environ.get("DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"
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
