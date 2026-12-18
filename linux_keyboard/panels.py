"""Toolbar / suggestion strip, emoji panel and clipboard history panel."""
from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
                             QVBoxLayout, QWidget)

from .config import data_home

TOOLBAR_KEYS = {
    # id: (label, tooltip)
    "settings": ("⚙", "Settings"),
    "clipboard": ("📋", "Clipboard history"),
    "emoji": ("☺", "Emoji"),
    "nav": ("✥", "Text editing / arrows"),
    "fn": ("Fn", "F-keys menu"),
    "numpad": ("123", "Numpad"),
    "select_all": ("⬚", "Select all"),
    "copy": ("⎘", "Copy"),
    "cut": ("✂", "Cut"),
    "paste": ("📥", "Paste"),
    "undo": ("↶", "Undo"),
    "redo": ("↷", "Redo"),
    "word_left": ("⇤", "Word left"),
    "word_right": ("⇥", "Word right"),
    "one_handed": ("◧", "One-handed mode"),
    "incognito": ("🕶", "Incognito (no learning)"),
    "mode": ("⧉", "Floating / docked"),
    "language": ("🌐", "Next language"),
    "hide": ("⌄", "Hide keyboard"),
}
TOOLBAR_ACTIONS = {
    "settings": "settings", "clipboard": "panel:clipboard", "emoji": "panel:emoji", "nav": "page:nav",
    "fn": "page:fn", "numpad": "page:numpad", "select_all": "select_all", "copy": "copy", "cut": "cut",
    "paste": "paste", "undo": "undo", "redo": "redo", "word_left": "word_left", "word_right": "word_right",
    "one_handed": "toggle_one_handed", "incognito": "toggle_incognito", "mode": "toggle_mode",
    "language": "lang:next", "hide": "hide",
}


def stylesheet(colors: dict, font_scale: float = 1.0) -> str:
    fs = int(14 * font_scale)
    return f"""
    QWidget#lkRoot, QWidget#lkPanel, QScrollArea, QScrollArea > QWidget > QWidget {{
        background: {colors['background']}; color: {colors['text']}; }}
    QPushButton {{ background: {colors['functional']}; color: {colors['text']}; border: none;
        border-radius: 6px; padding: 2px 6px; font-size: {fs}px; }}
    QPushButton:pressed, QPushButton:checked {{ background: {colors['accent']}; color: {colors['background']}; }}
    QPushButton#suggestion {{ background: transparent; font-size: {fs + 1}px; }}
    QPushButton#suggestion:pressed {{ background: {colors['accent']}; }}
    QPushButton#modeSwitch {{ font-size: {fs + 2}px; min-width: 30px; }}
    QPushButton#emoji {{ background: transparent; font-size: {fs + 8}px; padding: 0; }}
    QPushButton#clip {{ text-align: left; padding: 6px; background: {colors['key']}; }}
    QLabel {{ color: {colors['text']}; }}
    QLabel#handle {{ color: {colors['text']}; background: {colors['functional']}; border-radius: 6px; }}
    """


def _btn(text, tooltip="", obj="") -> QPushButton:
    b = QPushButton(text)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.setToolTip(tooltip)
    if obj:
        b.setObjectName(obj)
    return b


class LongPressButton(QPushButton):
    """Push button that emits ``longPressed`` instead of ``clicked`` when held."""
    longPressed = pyqtSignal()

    def __init__(self, text, delay=600):
        super().__init__(text)
        self._timer = QTimer(self, singleShot=True, interval=delay, timeout=self._fire)
        self._fired = False
        self.pressed.connect(self._start)
        self.released.connect(self._timer.stop)

    def _start(self):
        self._fired = False
        self._timer.start()

    def _fire(self):
        self._fired = True
        self.setDown(False)
        self.longPressed.emit()

    def nextCheckState(self):
        if not self._fired:
            super().nextCheckState()

    def mouseMoveEvent(self, e):
        if self._fired:          # long press already handled: don't let Qt re-press the button
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._fired:
            self._timer.stop()
            self.setDown(False)
            return
        super().mouseReleaseEvent(e)


def _lbtn(text, tooltip="", obj="") -> LongPressButton:
    b = LongPressButton(text)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.setToolTip(tooltip)
    if obj:
        b.setObjectName(obj)
    return b


class Toolbar(QWidget):
    """Top panel: drag handle, suggestions or toolbar keys, mode switch, hide."""
    action = pyqtSignal(str)
    suggestion = pyqtSignal(str)
    dragStarted = pyqtSignal()

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setObjectName("lkPanel")
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(4, 2, 4, 2)
        self.lay.setSpacing(4)
        self.handle = QLabel("⠿")
        self.handle.setObjectName("handle")
        self.handle.setToolTip("Drag to move")
        self.handle.setCursor(Qt.CursorShape.SizeAllCursor)
        self.handle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.handle.mousePressEvent = lambda e: self.dragStarted.emit()
        self.lay.addWidget(self.handle)
        self.expand = _lbtn("⋯", "Toolbar keys (hold: toolbar settings)")
        self.expand.setCheckable(True)
        self.expand.clicked.connect(self._refresh)
        self.expand.longPressed.connect(lambda: self.action.emit("settings:toolbar"))
        self.lay.addWidget(self.expand)
        self.sugg_box = QWidget()
        self.sugg_lay = QHBoxLayout(self.sugg_box)
        self.sugg_lay.setContentsMargins(0, 0, 0, 0)
        self.keys_box = QWidget()
        self.keys_lay = QHBoxLayout(self.keys_box)
        self.keys_lay.setContentsMargins(0, 0, 0, 0)
        self.keys_lay.setSpacing(3)
        self.lay.addWidget(self.sugg_box, 1)
        self.lay.addWidget(self.keys_box, 1)
        self.mode_btn = _lbtn("⧉", "Floating / docked (hold: window settings)")
        self.mode_btn.setObjectName("modeSwitch")
        self.mode_btn.setCheckable(True)
        self.mode_btn.clicked.connect(lambda: self.action.emit("toggle_mode"))
        self.mode_btn.longPressed.connect(lambda: self.action.emit("settings:window"))
        self.lay.addWidget(self.mode_btn)
        self.hide_btn = _btn("⌄", "Hide keyboard")
        self.hide_btn.clicked.connect(lambda: self.action.emit("hide"))
        self.lay.addWidget(self.hide_btn)
        self.suggestions: list[str] = []
        self.floating = False
        self.rebuild_keys()

    def rebuild_keys(self):
        while self.keys_lay.count():
            w = self.keys_lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        for kid in self.cfg.get("toolbar_keys"):
            if kid not in TOOLBAR_KEYS or kid == "hide":
                continue
            label, tip = TOOLBAR_KEYS[kid]
            b = _lbtn(label, tip + " (hold: toolbar settings)")
            b.setProperty("toolbar_id", kid)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            b.clicked.connect(lambda _=False, a=TOOLBAR_ACTIONS[kid]: self.action.emit(a))
            b.longPressed.connect(lambda: self.action.emit("settings:toolbar"))
            self.keys_lay.addWidget(b)
        height = int(34 * float(self.cfg.get("toolbar_height")))
        self.setFixedHeight(height)
        scale = float(self.cfg.get("drag_handle_size"))
        self.handle.setFixedWidth(int(height * 1.6 * scale))
        self.handle.setStyleSheet(f"font-size: {max(10, int(height * 0.75 * min(scale, 1.6)))}px;")
        self.mode_btn.setVisible(bool(self.cfg.get("toolbar_mode_button")))
        self.hide_btn.setVisible(bool(self.cfg.get("toolbar_hide_button")))
        self.set_floating(self.floating)
        self._refresh()

    def set_floating(self, floating: bool):
        self.floating = floating
        self.handle.setVisible(floating and bool(self.cfg.get("toolbar_drag_handle")))
        self.mode_btn.setChecked(floating)
        self.mode_btn.setText("⧉" if floating else "▁")
        self.mode_btn.setToolTip(("Floating window — click to dock" if floating else
                                  "Docked — click for a floating window") + " (hold: window settings)")

    def set_suggestions(self, words):
        if not self.cfg.get("toolbar_suggestions"):
            words = []
        if words == self.suggestions:
            return
        self.suggestions = list(words)
        while self.sugg_lay.count():
            w = self.sugg_lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        for w in self.suggestions:
            b = _btn(w, obj="suggestion")
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            b.clicked.connect(lambda _=False, word=w: self.suggestion.emit(word))
            self.sugg_lay.addWidget(b)
        self._refresh()

    def _refresh(self):
        show_sugg = bool(self.suggestions) and not self.expand.isChecked()
        self.sugg_box.setVisible(show_sugg)
        self.keys_box.setVisible(not show_sugg)
        self.expand.setVisible(bool(self.suggestions))


class EmojiPanel(QWidget):
    picked = pyqtSignal(str)
    back = pyqtSignal()


    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("lkPanel")
        data = json.loads((Path(__file__).resolve().parent / "data" / "emoji.json").read_text(encoding="utf-8"))
        self.categories = data
        self.recent_file = data_home() / "recent-emoji.json"
        try:
            self.recent = json.loads(self.recent_file.read_text(encoding="utf-8"))[:40]
        except (FileNotFoundError, ValueError):
            self.recent = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lay.addWidget(self.scroll, 1)
        bar = QHBoxLayout()
        abc = _btn("ABC", "Back to keyboard")
        abc.clicked.connect(self.back.emit)
        bar.addWidget(abc)
        self.cat_buttons = []
        recent_btn = _btn("🕘", "Recent")
        recent_btn.clicked.connect(lambda: self.show_category("recent"))
        bar.addWidget(recent_btn)
        for cat in data:
            b = _btn(cat["icon"], cat["id"])
            b.clicked.connect(lambda _=False, cid=cat["id"]: self.show_category(cid))
            bar.addWidget(b)
        bksp = _btn("⌫", "Backspace")
        bksp.clicked.connect(lambda: self.picked.emit("\b"))
        bar.addWidget(bksp)
        lay.addLayout(bar)
        self.show_category("recent" if self.recent else data[0]["id"])

    def show_category(self, cid):
        items = self.recent if cid == "recent" else next(c["items"] for c in self.categories if c["id"] == cid)
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setSpacing(2)
        cols = max(6, self.width() // 46) if self.width() > 100 else 10
        for i, e in enumerate(items):
            b = _btn(e, obj="emoji")
            b.setMinimumSize(QSize(40, 38))
            b.clicked.connect(lambda _=False, s=e: self._pick(s))
            grid.addWidget(b, i // cols, i % cols)
        self.scroll.setWidget(grid_host)
        self.current = cid

    def _pick(self, s):
        self.picked.emit(s)
        if s in self.recent:
            self.recent.remove(s)
        self.recent.insert(0, s)
        self.recent = self.recent[:40]
        try:
            self.recent_file.parent.mkdir(parents=True, exist_ok=True)
            self.recent_file.write_text(json.dumps(self.recent, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


class ClipboardHistory:
    """In-memory clipboard history (never written to disk)."""

    def __init__(self, size=30):
        self.size = size
        self.items: list[str] = []
        self.pinned: set[str] = set()

    def add(self, text: str):
        if not text or not text.strip():
            return False
        if text in self.items:
            self.items.remove(text)
        self.items.insert(0, text)
        unpinned = [t for t in self.items if t not in self.pinned]
        while len(self.items) > self.size and unpinned:
            victim = unpinned.pop()
            self.items.remove(victim)
        return True

    def remove(self, text):
        if text in self.items:
            self.items.remove(text)
        self.pinned.discard(text)

    def toggle_pin(self, text):
        if text in self.pinned:
            self.pinned.discard(text)
        else:
            self.pinned.add(text)

    def clear(self):
        self.items = [t for t in self.items if t in self.pinned]

    def ordered(self):
        return [t for t in self.items if t in self.pinned] + [t for t in self.items if t not in self.pinned]


class ClipboardPanel(QWidget):
    picked = pyqtSignal(str)
    back = pyqtSignal()

    def __init__(self, history: ClipboardHistory, parent=None):
        super().__init__(parent)
        self.history = history
        self.setObjectName("lkPanel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lay.addWidget(self.scroll, 1)
        bar = QHBoxLayout()
        abc = _btn("ABC", "Back to keyboard")
        abc.clicked.connect(self.back.emit)
        clear = _btn("🗑 Clear", "Clear unpinned items")
        clear.clicked.connect(self._clear)
        bar.addWidget(abc)
        bar.addStretch(1)
        bar.addWidget(clear)
        lay.addLayout(bar)
        self.refresh()

    def _clear(self):
        self.history.clear()
        self.refresh()

    def refresh(self):
        host = QWidget()
        v = QVBoxLayout(host)
        v.setSpacing(3)
        items = self.history.ordered()
        if not items:
            v.addWidget(QLabel("Clipboard history is empty"))
        for text in items:
            row = QHBoxLayout()
            shown = text.replace("\n", " ⏎ ")
            b = _btn(("📌 " if text in self.history.pinned else "") + (shown[:120] + ("…" if len(shown) > 120 else "")),
                     obj="clip")
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            b.clicked.connect(lambda _=False, t=text: self.picked.emit(t))
            pin = _btn("📌", "Pin / unpin")
            pin.clicked.connect(lambda _=False, t=text: (self.history.toggle_pin(t), self.refresh()))
            rm = _btn("✕", "Remove")
            rm.clicked.connect(lambda _=False, t=text: (self.history.remove(t), self.refresh()))
            row.addWidget(b, 1)
            row.addWidget(pin)
            row.addWidget(rm)
            v.addLayout(row)
        v.addStretch(1)
        self.scroll.setWidget(host)
