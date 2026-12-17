"""Top-level keyboard window: docked to a screen edge or floating."""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QHBoxLayout, QSizeGrip, QStackedWidget, QVBoxLayout, QWidget, QPushButton

from .keyboard_view import KeyboardView
from .panels import ClipboardPanel, EmojiPanel, Toolbar, stylesheet

BASE_FLAGS = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
              | Qt.WindowType.WindowDoesNotAcceptFocus)


def is_x11() -> bool:
    return QGuiApplication.platformName() == "xcb"


class X11Props:
    """Sets EWMH properties (dock type, struts) on X11 / XWayland."""

    def __init__(self):
        self.ok = False
        if not is_x11():
            return
        try:
            from Xlib import display
            self.d = display.Display()
            self.ok = True
        except Exception:  # noqa: BLE001
            self.ok = False

    def _win(self, wid):
        return self.d.create_resource_object("window", int(wid))

    def set_strut(self, wid, edge, rect: QRect | None, screen_rect: QRect):
        if not self.ok:
            return
        from Xlib import Xatom
        w = self._win(wid)
        strut = self.d.intern_atom("_NET_WM_STRUT")
        partial = self.d.intern_atom("_NET_WM_STRUT_PARTIAL")
        if rect is None:
            w.delete_property(strut)
            w.delete_property(partial)
        else:
            vals = [0] * 12
            if edge == "bottom":
                vals[3] = screen_rect.bottom() + 1 - rect.top()
                vals[10], vals[11] = rect.left(), rect.right()
            else:
                vals[2] = rect.bottom() + 1 - screen_rect.top()
                vals[8], vals[9] = rect.left(), rect.right()
            w.change_property(partial, Xatom.CARDINAL, 32, vals)
            w.change_property(strut, Xatom.CARDINAL, 32, vals[:4])
        self.d.flush()

    def set_type(self, wid, kind: str):
        """_NET_WM_WINDOW_TYPE: 'dock' (KWin honours struts of docks) or 'utility'."""
        if not self.ok:
            return
        from Xlib import Xatom
        atom = self.d.intern_atom("_NET_WM_WINDOW_TYPE_DOCK" if kind == "dock" else "_NET_WM_WINDOW_TYPE_UTILITY")
        self._win(wid).change_property(self.d.intern_atom("_NET_WM_WINDOW_TYPE"), Xatom.ATOM, 32, [atom])
        self.d.flush()

    def get_type(self, wid):
        prop = self._win(wid).get_full_property(self.d.intern_atom("_NET_WM_WINDOW_TYPE"), 0)
        return [self.d.get_atom_name(a) for a in prop.value] if prop else []

    def set_skip_taskbar(self, wid):
        if not self.ok:
            return
        from Xlib import X, Xatom
        w = self._win(wid)
        state = self.d.intern_atom("_NET_WM_STATE")
        atoms = [self.d.intern_atom(a) for a in ("_NET_WM_STATE_SKIP_TASKBAR", "_NET_WM_STATE_SKIP_PAGER",
                                                 "_NET_WM_STATE_ABOVE")]
        w.change_property(state, Xatom.ATOM, 32, atoms, X.PropModeReplace)
        self.d.flush()


class KeyboardWindow(QWidget):
    action = pyqtSignal(str)
    geometrySaved = pyqtSignal()

    def __init__(self, engine, cfg, clipboard_history, parent=None):
        super().__init__(parent, BASE_FLAGS)
        self.engine = engine
        self.cfg = cfg
        self.setObjectName("lkRoot")
        self.setWindowTitle("Linux Keyboard")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_X11DoNotAcceptFocus)
        self.x11 = X11Props()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.toolbar = Toolbar(cfg)
        self.toolbar.action.connect(self.action.emit)
        self.toolbar.suggestion.connect(engine.pick_suggestion)
        self.toolbar.dragStarted.connect(self.start_move)
        root.addWidget(self.toolbar)
        self.stack = QStackedWidget()
        self.view = KeyboardView(engine, cfg)
        self.emoji = EmojiPanel()
        self.clip = ClipboardPanel(clipboard_history)
        for w in (self.view, self.emoji, self.clip):
            self.stack.addWidget(w)
        self.emoji.back.connect(lambda: self.show_panel("keys"))
        self.clip.back.connect(lambda: self.show_panel("keys"))
        root.addWidget(self.stack, 1)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.addStretch(1)
        self.grip = QSizeGrip(self)
        bottom.addWidget(self.grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        self.grip_row = QWidget()
        self.grip_row.setLayout(bottom)
        self.grip_row.setFixedHeight(14)
        root.addWidget(self.grip_row)
        self._save_timer = QTimer(self, singleShot=True, interval=500, timeout=self._save_geometry)
        self._applying = False
        engine.listeners.append(self._on_engine)
        self.apply_config()

    # ------------------------------------------------------------ config --
    def apply_config(self):
        colors = self.cfg.colors()
        self.setStyleSheet(stylesheet(colors, float(self.cfg.get("font_scale"))))
        self.setWindowOpacity(float(self.cfg.get("opacity")))
        flags = BASE_FLAGS
        if self.cfg.get("always_on_top"):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if self.windowFlags() != flags:
            visible = self.isVisible()
            self.setWindowFlags(flags)
            if visible:
                self.show()
        self.toolbar.setVisible(bool(self.cfg.get("show_toolbar")))
        self.toolbar.rebuild_keys()
        self.view.rebuild()
        self.place()

    def floating(self) -> bool:
        return self.cfg.get("mode") == "float"

    def target_screen(self):
        name = self.cfg.get("screen")
        for s in QGuiApplication.screens():
            if name and s.name() == name:
                return s
        return QGuiApplication.primaryScreen()

    def place(self):
        self._applying = True
        screen = self.target_screen()
        avail = screen.availableGeometry()
        full = screen.geometry()
        floating = self.floating()
        self.toolbar.set_floating(floating)
        self.grip_row.setVisible(floating)
        hs = float(self.cfg.get("height_scale"))
        if floating:
            geo = self.cfg.get("float_geometry")
            if geo and len(geo) == 4:
                rect = QRect(*[int(v) for v in geo])
                if not any(s.geometry().intersects(rect) for s in QGuiApplication.screens()):
                    geo = None
            if not geo:
                w = int(avail.width() * 0.55)
                h = int(avail.height() * 0.34 * hs)
                rect = QRect(avail.left() + (avail.width() - w) // 2, avail.bottom() - h - 40, w, h)
            self.setMinimumSize(320, 160)
            self.setMaximumSize(16777215, 16777215)
            self.setGeometry(rect)
            if self.isVisible() and self.x11.ok:
                self.x11.set_strut(self.winId(), "bottom", None, full)
        else:
            w = int(avail.width() * float(self.cfg.get("dock_width")))
            h = int(full.height() * float(self.cfg.get("dock_height")) * hs)
            x = avail.left() + (avail.width() - w) // 2
            y = avail.top() if self.cfg.get("dock_edge") == "top" else avail.bottom() - h + 1
            rect = QRect(x, y, w, h)
            self.setMinimumSize(0, 0)
            self.setGeometry(rect)
            self.setFixedSize(w, h)
            self._update_strut()
        self._applying = False

    def _update_strut(self):
        if not self.x11.ok or not self.isVisible():
            return
        if ("_NET_WM_WINDOW_TYPE_DOCK" in self.x11.get_type(self.winId())) != self.wants_dock_type():
            # the window type can only change while unmapped
            QTimer.singleShot(0, self._remap)
            return
        full = self.target_screen().geometry()
        if not self.floating() and self.cfg.get("reserve_space"):
            self.x11.set_strut(self.winId(), self.cfg.get("dock_edge"), self.geometry(), full)
        else:
            self.x11.set_strut(self.winId(), "bottom", None, full)

    def wants_dock_type(self) -> bool:
        return not self.floating() and bool(self.cfg.get("reserve_space"))

    def showEvent(self, e):
        super().showEvent(e)
        if self.x11.ok:
            # set before the window is mapped, so the window manager sees it
            self.x11.set_type(self.winId(), "dock" if self.wants_dock_type() else "utility")
            self.x11.set_skip_taskbar(self.winId())
        QTimer.singleShot(0, self.place)

    def _remap(self):
        if self.isVisible():
            self.hide()
            self.show()

    def hideEvent(self, e):
        if self.x11.ok:
            self.x11.set_strut(self.winId(), "bottom", None, self.target_screen().geometry())
        self.show_panel("keys")
        super().hideEvent(e)

    # -------------------------------------------------------------- move --
    def start_move(self):
        if not self.floating():
            return
        handle = self.windowHandle()
        if handle is not None and handle.startSystemMove():
            return
        self._manual_drag = True
        self.grabMouse()

    def mouseMoveEvent(self, e):
        if getattr(self, "_manual_drag", False):
            self.move(e.globalPosition().toPoint() - QPoint(self.width() // 2, 10))

    def mouseReleaseEvent(self, e):
        if getattr(self, "_manual_drag", False):
            self._manual_drag = False
            self.releaseMouse()
            self._save_timer.start()

    def moveEvent(self, e):
        super().moveEvent(e)
        if self.floating() and not self._applying and self.isVisible():
            self._save_timer.start()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.floating() and not self._applying and self.isVisible():
            self._save_timer.start()

    def _save_geometry(self):
        if self.floating():
            g = self.geometry()
            self.cfg.data["float_geometry"] = [g.x(), g.y(), g.width(), g.height()]
            self.cfg.save()
            self.geometrySaved.emit()

    # ------------------------------------------------------------ panels --
    def show_panel(self, name):
        target = {"keys": self.view, "emoji": self.emoji, "clipboard": self.clip}.get(name, self.view)
        if target is self.clip:
            self.clip.refresh()
        self.stack.setCurrentWidget(target)

    def _on_engine(self):
        self.toolbar.set_suggestions(self.engine.suggestions)


class LauncherBubble(QWidget):
    """Small floating round button shown while the keyboard is hidden."""
    clicked = pyqtSignal()

    def __init__(self, cfg):
        super().__init__(None, BASE_FLAGS | Qt.WindowType.WindowStaysOnTopHint)
        self.cfg = cfg
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.btn = QPushButton("⌨")
        self.btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn.setFixedSize(52, 52)
        lay.addWidget(self.btn)
        self.btn.clicked.connect(self.clicked.emit)
        self.apply_config()

    def apply_config(self):
        c = self.cfg.colors()
        self.btn.setStyleSheet(f"QPushButton {{ background: {c['accent']}; color: {c['background']};"
                               f" border-radius: 26px; font-size: 24px; border: none; }}")
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.setGeometry(screen.right() - 70, screen.bottom() - 70, 52, 52)
