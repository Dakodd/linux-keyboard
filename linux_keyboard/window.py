"""Top-level keyboard window: docked to a screen edge or floating."""
from __future__ import annotations

import time

from PyQt6.QtCore import QEasingCurve, QPoint, QRect, Qt, QTimer, QVariantAnimation, pyqtSignal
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

    def set_no_focus(self, wid):
        """Make the window non-focusable for any window manager (KWin included).

        Qt sets WM_HINTS.input = False for WindowDoesNotAcceptFocus, but still
        advertises WM_TAKE_FOCUS; KWin treats such windows as wanting input and
        activates them on click, which takes the focus away from the text field.
        """
        if not self.ok:
            return
        from Xlib import Xatom, Xutil
        w = self._win(wid)
        hints = w.get_wm_hints() or {}
        flags = (hints.get("flags", 0) if isinstance(hints, dict) else hints.flags) | Xutil.InputHint
        w.set_wm_hints(flags=flags, input=0)
        protocols = self.d.intern_atom("WM_PROTOCOLS")
        take_focus = self.d.intern_atom("WM_TAKE_FOCUS")
        prop = w.get_full_property(protocols, Xatom.ATOM)
        current = list(prop.value) if prop else []
        w.change_property(protocols, Xatom.ATOM, 32, [a for a in current if a != take_focus])
        self.d.flush()

    def focus_props(self, wid):
        from Xlib import Xatom
        w = self._win(wid)
        hints = w.get_wm_hints()
        prop = w.get_full_property(self.d.intern_atom("WM_PROTOCOLS"), Xatom.ATOM)
        names = [self.d.get_atom_name(a) for a in prop.value] if prop else []
        return {"input": getattr(hints, "input", None), "protocols": names}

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


class BigSizeGrip(QSizeGrip):
    """Size grip with a configurable, clearly visible corner."""

    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.cfg = cfg

    def paintEvent(self, _):
        from PyQt6.QtGui import QColor, QPainter, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = QColor(self.cfg.colors()["text"])
        col.setAlphaF(0.6)
        w, h = self.width(), self.height()
        p.setPen(QPen(col, max(1.5, w / 14)))
        for i in range(1, 4):           # three diagonal stripes in the bottom-right corner
            d = w * i / 4
            p.drawLine(int(w - d), h - 2, w - 2, int(h - d))
        p.end()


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
        self.grip = BigSizeGrip(self, cfg)
        bottom.addWidget(self.grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        self.grip_row = QWidget()
        self.grip_row.setLayout(bottom)
        self.grip_row.setFixedHeight(14)
        root.addWidget(self.grip_row)
        self._save_timer = QTimer(self, singleShot=True, interval=500, timeout=self._save_geometry)
        self._applying = False
        self._anim = None
        self.kwin_mode = False
        self._base_avail = None
        self._strut_on = False
        self._strut_off_at = 0.0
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
        grip = int(self.cfg.get("resize_grip_size"))
        self.grip.setFixedSize(grip, grip)
        self.grip_row.setFixedHeight(grip)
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

    def base_available(self, screen) -> QRect:
        """Available screen area without the space reserved by this keyboard itself."""
        avail = screen.availableGeometry()
        full = screen.geometry()
        cache = self._base_avail
        our_strut_live = self._strut_on or (time.monotonic() - self._strut_off_at) < 1.5
        if cache and cache[0] == full and our_strut_live:
            return cache[1]
        self._base_avail = (full, avail)
        return avail

    def target_rect(self) -> QRect:
        screen = self.target_screen()
        avail = self.base_available(screen)
        full = screen.geometry()
        hs = float(self.cfg.get("height_scale"))
        if self.floating():
            geo = self.cfg.get("float_geometry")
            if geo and len(geo) == 4:
                rect = QRect(*[int(v) for v in geo])
                if any(s.geometry().intersects(rect) for s in QGuiApplication.screens()):
                    return rect
            w = int(avail.width() * 0.55)
            h = int(avail.height() * 0.34 * hs)
            return QRect(avail.left() + (avail.width() - w) // 2, avail.bottom() - h - 40, w, h)
        w = int(avail.width() * float(self.cfg.get("dock_width")))
        h = int(full.height() * float(self.cfg.get("dock_height")) * hs)
        x = avail.left() + (avail.width() - w) // 2
        y = avail.top() if self.cfg.get("dock_edge") == "top" else avail.bottom() - h + 1
        return QRect(x, y, w, h)

    def offscreen_rect(self, rect: QRect) -> QRect:
        full = self.target_screen().geometry()
        if self.cfg.get("dock_edge") == "top":
            return QRect(rect.x(), full.top() - rect.height(), rect.width(), rect.height())
        return QRect(rect.x(), full.bottom() + 1, rect.width(), rect.height())

    def update_title(self):
        tag = " [dock]" if (not self.floating() and self.cfg.get("reserve_space") and self.kwin_mode) else ""
        title = "Linux Keyboard" + tag
        if self.windowTitle() != title:
            self.setWindowTitle(title)

    def place(self):
        if self._anim is not None:
            self._anim.stop()
            self._anim = None
            self.setWindowOpacity(float(self.cfg.get("opacity")))
        self._applying = True
        floating = self.floating()
        self.toolbar.set_floating(floating)
        self.grip_row.setVisible(floating)
        rect = self.target_rect()
        self.update_title()
        if floating:
            self.setMinimumSize(320, 160)
            self.setMaximumSize(16777215, 16777215)
            self.setGeometry(rect)
            if self.isVisible():
                self._clear_strut()
        else:
            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)
            self.setGeometry(rect)
            self.setFixedSize(rect.width(), rect.height())
            self._update_strut()
        self._applying = False

    # ---------------------------------------------------------- animation --
    def animations(self) -> bool:
        return bool(self.cfg.get("animations"))

    def animate_show(self):
        """Slide in from the screen edge (docked) or fade in (floating)."""
        self.place()
        if not self.animations():
            self.show()
            return
        target = self.target_rect()
        opacity = float(self.cfg.get("opacity"))
        self._applying = True
        if self.floating():
            self.setWindowOpacity(0.0)
            self.show()
            anim = QVariantAnimation(self, startValue=0.0, endValue=opacity,
                                     duration=int(self.cfg.get("animation_ms")))
            anim.valueChanged.connect(lambda v: self.setWindowOpacity(float(v)))
        else:
            self.setGeometry(self.offscreen_rect(target))
            self.show()
            anim = QVariantAnimation(self, startValue=self.offscreen_rect(target), endValue=target,
                                     duration=int(self.cfg.get("animation_ms")))
            anim.valueChanged.connect(lambda r: self.move(r.topLeft()))
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(self._anim_done)
        self._anim = anim
        anim.start()

    def animate_hide(self, done=None):
        if not self.isVisible() or not self.animations():
            self.hide()
            if done:
                done()
            return
        if self._anim is not None:
            self._anim.stop()
        self._applying = True
        if self.floating():
            anim = QVariantAnimation(self, startValue=self.windowOpacity(), endValue=0.0,
                                     duration=int(self.cfg.get("animation_ms")))
            anim.valueChanged.connect(lambda v: self.setWindowOpacity(float(v)))
        else:
            anim = QVariantAnimation(self, startValue=self.geometry(), endValue=self.offscreen_rect(self.geometry()),
                                     duration=int(self.cfg.get("animation_ms")))
            anim.valueChanged.connect(lambda r: self.move(r.topLeft()))
        anim.setEasingCurve(QEasingCurve.Type.InCubic)

        def finished():
            self._anim = None
            self.hide()
            self.setWindowOpacity(float(self.cfg.get("opacity")))
            self._applying = False
            if done:
                done()
        anim.finished.connect(finished)
        self._anim = anim
        anim.start()

    def animating(self) -> bool:
        return self._anim is not None

    def _anim_done(self):
        self._anim = None
        self._applying = False
        self.place()

    def _update_strut(self):
        if not self.x11.ok or not self.isVisible():
            return
        if ("_NET_WM_WINDOW_TYPE_DOCK" in self.x11.get_type(self.winId())) != self.wants_dock_type():
            # the window type can only change while unmapped
            QTimer.singleShot(0, self._remap)
            return
        full = self.target_screen().geometry()
        if self.wants_dock_type():
            self.base_available(self.target_screen())     # remember the area before reserving
            self._strut_on = True
            self.x11.set_strut(self.winId(), self.cfg.get("dock_edge"), self.geometry(), full)
        else:
            self._clear_strut()

    def _clear_strut(self):
        if self._strut_on:
            self._strut_on = False
            self._strut_off_at = time.monotonic()
        if self.x11.ok:
            self.x11.set_strut(self.winId(), "bottom", None, self.target_screen().geometry())

    def wants_dock_type(self) -> bool:
        # with the KWin script the window stays a normal utility window (no struts needed)
        return not self.floating() and bool(self.cfg.get("reserve_space")) and not self.kwin_mode

    def showEvent(self, e):
        super().showEvent(e)
        if self.x11.ok:
            # set before the window is mapped, so the window manager sees it
            self.x11.set_type(self.winId(), "dock" if self.wants_dock_type() else "utility")
            self.x11.set_no_focus(self.winId())
            self.x11.set_skip_taskbar(self.winId())
        if not self.animating() and not self._applying:   # animate_show: _anim_done places it
            QTimer.singleShot(0, self.place)

    def _remap(self):
        if self.isVisible():
            self.hide()
            self.show()

    def hideEvent(self, e):
        self._clear_strut()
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
        # caption 'Launcher — Linux Keyboard': must not start with the KWin script's keyboard mark
        self.setWindowTitle("Launcher")
        self.x11 = X11Props()
        self.apply_config()

    def showEvent(self, e):
        super().showEvent(e)
        if self.x11.ok:
            self.x11.set_no_focus(self.winId())

    def apply_config(self):
        c = self.cfg.colors()
        self.btn.setStyleSheet(f"QPushButton {{ background: {c['accent']}; color: {c['background']};"
                               f" border-radius: 26px; font-size: 24px; border: none; }}")
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.setGeometry(screen.right() - 70, screen.bottom() - 70, 52, 52)
