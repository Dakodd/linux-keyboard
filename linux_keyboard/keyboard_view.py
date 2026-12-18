"""The key grid widget: painting, touch/mouse handling, popups, swipes."""
from __future__ import annotations

import time

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from .engine import AUTO, LOCKED, OFF, ONESHOT
from .layouts import Key, action_key, build_page

POPUP_FLAGS = (Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
               | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)


def _color(c, alpha=None):
    col = QColor(c)
    if alpha is not None:
        col.setAlphaF(alpha)
    return col


class PopupWindow(QWidget):
    """Key preview bubble and long-press alternatives (never takes focus)."""

    def __init__(self, view):
        super().__init__(None, POPUP_FLAGS)
        self.view = view
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.items: list[str] = []
        self.selected = -1
        self.cell_w = 40
        from .window import X11Props
        self.x11 = X11Props()

    def showEvent(self, e):
        super().showEvent(e)
        if self.x11.ok:
            self.x11.set_no_focus(self.winId())

    def show_items(self, items, anchor_global: QPoint, cell_w: int, cell_h: int, selected=0):
        self.items = items
        self.selected = selected
        self.cell_w = cell_w
        w, h = cell_w * len(items) + 8, cell_h + 8
        x = anchor_global.x() - cell_w // 2 - 4
        screen = self.view.screen().availableGeometry() if self.view.screen() else None
        if screen is not None:
            x = max(screen.left(), min(x, screen.right() - w))
        y = anchor_global.y() - h - 6
        if screen is not None and y < screen.top():
            y = anchor_global.y() + 6
        self.setGeometry(x, y, w, h)
        self.show()
        self.raise_()
        self.update()

    def index_at(self, global_pos: QPoint) -> int:
        if not self.items:
            return -1
        local_x = global_pos.x() - self.x() - 4
        idx = int(local_x // max(1, self.cell_w))
        return max(0, min(len(self.items) - 1, idx))

    def paintEvent(self, _):
        colors = self.view.colors
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(_color(colors["accent"]), 1.5))
        p.setBrush(_color(colors["key"]))
        p.drawRoundedRect(r, 8, 8)
        font = QFont(self.font())
        font.setPixelSize(max(10, int((self.height() - 8) * 0.45)))
        p.setFont(font)
        for i, text in enumerate(self.items):
            cell = QRectF(4 + i * self.cell_w, 4, self.cell_w, self.height() - 8)
            if i == self.selected and len(self.items) > 1:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_color(colors["accent"]))
                p.drawRoundedRect(cell.adjusted(2, 2, -2, -2), 6, 6)
                p.setPen(_color(colors["background"]))
            else:
                p.setPen(_color(colors["text"]))
            p.drawText(cell, Qt.AlignmentFlag.AlignCenter, text)
        p.end()


class KeyboardView(QWidget):
    keyPressed = pyqtSignal(object)      # Key (for sound / feedback)

    def __init__(self, engine, cfg, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.cfg = cfg
        self.colors = cfg.colors()
        self.rows: list[list[Key]] = []
        self.rects: list[tuple[QRectF, Key]] = []
        self.pressed: Key | None = None
        self.pressed_rect: QRectF | None = None
        self.press_pos = QPoint()
        self.repeated = False
        self.swipe_mode = None        # None | "space" | "delete" | "gesture"
        self.gesture_points: list[tuple[float, float]] = []
        self.swipe_steps = 0
        self.popup_open = False
        self.popup_keys: list[Key] = []
        self.popup = PopupWindow(self)
        self.preview = PopupWindow(self)      # live word while gesture typing
        self.gesture_word = ""
        self._preview_at = 0.0
        self._preview_timer = QTimer(self, singleShot=True, timeout=self._resting_preview)
        self.long_timer = QTimer(self, singleShot=True, timeout=self._on_long_press)
        self.repeat_timer = QTimer(self, timeout=self._on_repeat)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, False)
        self.setMouseTracking(False)
        self.setMinimumHeight(120)
        engine.listeners.append(self.on_engine_changed)
        self.rebuild()

    # -------------------------------------------------------------- model --
    def rebuild(self):
        self.colors = self.cfg.colors()
        self.rows = build_page(self.engine.page, self.cfg, self.engine.lang)
        self._layout()
        self.update()

    def on_engine_changed(self):
        new_rows = build_page(self.engine.page, self.cfg, self.engine.lang)
        if [[k.label for k in r] for r in new_rows] != [[k.label for k in r] for r in self.rows] \
                or [[k.hint for k in r] for r in new_rows] != [[k.hint for k in r] for r in self.rows]:
            self.rows = new_rows
            self._layout()
        self.update()

    def resizeEvent(self, e):
        self._layout()
        super().resizeEvent(e)

    def _layout(self):
        self.rects = []
        if not self.rows:
            return
        gap = float(self.cfg.get("key_gap"))
        W, H = float(self.width()), float(self.height())
        x0 = 0.0
        one = self.cfg.get("one_handed")
        if one in ("left", "right"):
            frac = float(self.cfg.get("one_handed_width"))
            new_w = W * frac
            x0 = 0.0 if one == "left" else W - new_w
            W = new_w
        n = len(self.rows)
        row_h = H / n
        letter_units = [sum(k.width for k in r) for r in self.rows
                        if all(k.kind == "char" for k in r)]
        max_letter = max(letter_units) if letter_units else 0
        for i, row in enumerate(self.rows):
            units = sum(k.width for k in row)
            only_chars = all(k.kind == "char" for k in row)
            if only_chars and max_letter and units < max_letter:
                unit = W / max_letter
                x = x0 + (W - unit * units) / 2
            else:
                unit = W / units
                x = x0
            y = i * row_h
            for k in row:
                w = unit * k.width
                self.rects.append((QRectF(x + gap / 2, y + gap / 2, w - gap, row_h - gap), k))
                x += w

    def key_at(self, pos) -> tuple[QRectF | None, Key | None]:
        pt = QPointF(pos)
        best, best_d = (None, None), None
        for r, k in self.rects:
            if r.contains(pt):
                return r, k
            # tolerate taps on the gaps between keys
            d = abs(r.center().x() - pt.x()) / r.width() + abs(r.center().y() - pt.y()) / r.height()
            if best_d is None or d < best_d:
                best, best_d = (r, k), d
        return best if best_d is not None and best_d < 1.2 else (None, None)

    # ------------------------------------------------------------ painting --
    def _mod_state(self, key: Key):
        if key.sticky:
            return self.engine.mods.get(key.sticky, OFF)
        return OFF

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), _color(c["background"]))
        radius = float(self.cfg.get("key_radius"))
        borders = self.cfg.get("key_borders")
        font_scale = float(self.cfg.get("font_scale"))
        shifted = self.engine.shifted()
        base = QFont(self.font())
        for rect, key in self.rects:
            state = self._mod_state(key)
            pressed = key is self.pressed
            bg = c["functional"] if key.functional else c["key"]
            if state == LOCKED:
                bg = c["accent"]
            if borders:
                path = QPainterPath()
                path.addRoundedRect(rect, radius, radius)
                fill = _color(bg)
                if pressed:
                    fill = fill.lighter(140) if fill.lightness() < 128 else fill.darker(120)
                p.fillPath(path, fill)
            elif pressed:
                path = QPainterPath()
                path.addRoundedRect(rect, radius, radius)
                p.fillPath(path, _color(c["accent"], 0.35))
            text_col = _color(c["background"]) if state == LOCKED else _color(c["text"])
            if state in (ONESHOT, AUTO):
                text_col = _color(c["accent"])
            label = key.display(shifted)
            if key.sticky == "shift":
                label = {OFF: "⇧", ONESHOT: "⬆", AUTO: "⬆", LOCKED: "⇪"}[state] if key.label == "⇧" else key.label
            if key.action == "space":
                label = self.engine.lang.name if self.engine.page == "main" and self.cfg.get("show_language_key") else ""
            font = QFont(base)
            small = len(label) > 2
            size = rect.height() * (0.30 if small else 0.46) * font_scale
            if key.action == "space":
                size = rect.height() * 0.26 * font_scale
            font.setPixelSize(max(8, int(min(size, rect.width() * (0.9 / max(1, len(label) * 0.62))))))
            p.setFont(font)
            p.setPen(_color(c["text"], 0.6) if key.action == "space" else text_col)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
            if key.hint and self.cfg.get("show_key_hints"):
                hf = QFont(base)
                hf.setPixelSize(max(7, int(rect.height() * 0.2 * font_scale)))
                p.setFont(hf)
                p.setPen(_color(c["text"], 0.55))
                p.drawText(rect.adjusted(2, 1, -4, -2),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, key.hint)
            elif key.popups and self.cfg.get("show_key_hints") and key.kind == "char":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_color(c["text"], 0.35))
                p.drawEllipse(QPointF(rect.right() - 6, rect.top() + 6), 1.6, 1.6)
        if self.swipe_mode == "gesture" and self.cfg.get("gesture_trail") and len(self.gesture_points) > 1:
            pts = self.gesture_points[-80:]
            for i in range(1, len(pts)):
                alpha = 0.15 + 0.75 * i / len(pts)
                p.setPen(QPen(_color(c["accent"], alpha), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(pts[i - 1][0], pts[i - 1][1]), QPointF(pts[i][0], pts[i][1]))
        p.end()

    # ---------------------------------------------------------------- input --
    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        rect, key = self.key_at(e.position().toPoint())
        if key is None:
            return
        self._cancel_timers()
        self.pressed, self.pressed_rect = key, rect
        self.press_pos = e.position().toPoint()
        self.repeated = False
        self.swipe_mode = None
        self.swipe_steps = 0
        self.popup_open = False
        p = e.position()
        self.gesture_points = [(p.x(), p.y(), time.monotonic())]
        if key.kind == "char" and self.cfg.get("popup_on_keypress"):
            label = key.display(self.engine.shifted())
            self.popup.show_items([label], self._global_top_center(rect), int(rect.width()), int(rect.height()))
        if key.popups or key.action in ("lang:next", "mod:shift", "space") or key.label == ",":
            self.long_timer.start(int(self.cfg.get("long_press_delay")))
        if key.repeat:
            self.repeat_timer.setInterval(int(self.cfg.get("key_repeat_delay")))
            self.repeat_timer.start()
        self.update()

    def mouseMoveEvent(self, e):
        if self.pressed is None:
            return
        pos = e.position().toPoint()
        if self.popup_open:
            self.popup.selected = self.popup.index_at(self.mapToGlobal(pos))
            self.popup.update()
            return
        dx = pos.x() - self.press_pos.x()
        step = max(8.0, (self.pressed_rect.width() if self.pressed_rect else 40) / 3.0)
        if self._gesture_allowed():
            self.gesture_points.append((e.position().x(), e.position().y(), time.monotonic()))
            moved = (pos - self.press_pos).manhattanLength()
            if self.swipe_mode == "gesture" or moved > 0.6 * (self.pressed_rect.width() if self.pressed_rect else 40):
                if self.swipe_mode != "gesture":
                    self.swipe_mode = "gesture"
                    self._cancel_timers()
                    self.popup.hide()
                self._update_gesture_preview()
                self.update()
            return
        if self.pressed.action == "space" and self.cfg.get("space_swipe") != "off":
            if self.swipe_mode or abs(dx) > step:
                self.swipe_mode = "space"
                self._cancel_timers()
                self.popup.hide()
                if self.cfg.get("space_swipe") == "cursor":
                    steps = int(dx / step)
                    if steps != self.swipe_steps:
                        self.engine.move_cursor(steps - self.swipe_steps)
                        self.swipe_steps = steps
        elif self.pressed.action == "backspace" and self.cfg.get("delete_swipe"):
            if self.swipe_mode or dx < -step * 2:
                self.swipe_mode = "delete"
                self._cancel_timers()
                self.swipe_steps = max(0, int(-dx / (step * 2)))
                self.update()

    def mouseReleaseEvent(self, e):
        key = self.pressed
        if key is None:
            return
        self._cancel_timers()
        self.popup.hide()
        if self.popup_open:
            idx = self.popup.selected
            if 0 <= idx < len(self.popup_keys):
                self._activate(self.popup_keys[idx])
        elif self.swipe_mode == "space":
            if self.cfg.get("space_swipe") == "language":
                dx = e.position().toPoint().x() - self.press_pos.x()
                self.engine.switch_language(1 if dx > 0 else -1)
        elif self.swipe_mode == "delete":
            if self.swipe_steps:
                self.engine.delete_words(self.swipe_steps)
        elif self.swipe_mode == "gesture":
            self._finish_gesture()
        elif not self.repeated:
            self._activate(key)
        self.pressed = None
        self.popup_open = False
        self.swipe_mode = None
        self.gesture_points = []
        self.update()

    # ------------------------------------------------------- gesture typing --
    def _is_letter(self, key) -> bool:
        return key is not None and key.kind == "char" and len(key.text) == 1 and key.text.isalpha()

    def _gesture_allowed(self) -> bool:
        return (bool(self.cfg.get("gesture_typing")) and self.engine.page == "main"
                and not self.engine.combo_active() and self._is_letter(self.pressed) and not self.popup_open)

    def decoder(self):
        """Decoder for the current key geometry (cached: word templates are reused)."""
        from .gesture import GestureDecoder
        centers, widths = {}, []
        for rect, key in self.rects:
            if self._is_letter(key):
                centers.setdefault(key.text.lower(), (rect.center().x(), rect.center().y()))
                widths.append(rect.width())
        widths.sort()
        sig = (tuple(sorted(centers.items())), widths[len(widths) // 2] if widths else 40.0)
        if getattr(self, "_decoder_sig", None) != sig:
            self._decoder_sig = sig
            self._decoder = GestureDecoder(centers, sig[1])
        return self._decoder

    def _letters_passed(self) -> str:
        """Unknown word: letters where the finger started, paused or turned, and ended."""
        return self.decoder().letters(self.gesture_points) if len(self.gesture_points) > 1 else ""

    def _update_gesture_preview(self, force=False):
        """Show the word recognised so far above the keyboard (and alternatives in the top panel)."""
        now = time.monotonic()
        if not force and now - self._preview_at < 0.09:
            # throttled: make sure the preview catches up once the finger stops / rests on a letter
            if not self._preview_timer.isActive():
                self._preview_timer.start(100)
            return
        self._preview_timer.stop()
        if self.swipe_mode != "gesture":
            return
        self._preview_at = now
        dictionary = self.engine.dictionary()
        words = self.decoder().decode(self.gesture_points, dictionary.all_words(), freq=dictionary.score,
                                        index=dictionary.index())
        word = words[0] if words else self._letters_passed()
        if self.engine.shifted() and word:
            word = word[:1].upper() + word[1:]
        self.gesture_word = word
        if not self.cfg.get("gesture_preview") or not word:
            return
        h = max(30, int(self.height() / max(1, len(self.rows)) * 0.9))
        cell = max(90, int(len(word) * h * 0.38) + 40)
        top = self.window()
        anchor = top.mapToGlobal(QPoint(top.width() // 2, 0))    # above the whole keyboard window
        self.preview.show_items([word], anchor, cell, h)
        self.engine.suggestions = words[1:4]
        self.engine.notify()

    def _resting_preview(self):
        """Finger resting (no move events): record the rest as time on the same spot, refresh."""
        if self.swipe_mode == "gesture" and self.gesture_points:
            x, y, _ = self.gesture_points[-1]
            self.gesture_points.append((x, y, time.monotonic()))
            self._update_gesture_preview(force=True)
            self._preview_timer.start(120)          # keep updating while the finger rests

    def _finish_gesture(self):
        self._preview_timer.stop()
        if self.gesture_points:                     # a rest before lifting counts as a pause
            x, y, _ = self.gesture_points[-1]
            self.gesture_points.append((x, y, time.monotonic()))
        self.preview.hide()
        dec = self.decoder()
        dictionary = self.engine.dictionary()
        words = dec.decode(self.gesture_points, dictionary.all_words(), freq=dictionary.score,
                                        index=dictionary.index())
        if words:
            self.engine.commit_gesture(words[0], words[1:])
        else:
            # not a known word: type the letters where the finger paused or turned
            letters = self._letters_passed()
            if letters:
                self.engine.commit_gesture(letters)

    def _activate(self, key: Key):
        self.keyPressed.emit(key)
        self.engine.press(key)

    def _cancel_timers(self):
        self.long_timer.stop()
        self.repeat_timer.stop()

    def _global_top_center(self, rect: QRectF) -> QPoint:
        return self.mapToGlobal(QPoint(int(rect.center().x()), int(rect.top())))

    def _on_repeat(self):
        if self.pressed is None:
            self.repeat_timer.stop()
            return
        self.repeated = True
        self.repeat_timer.setInterval(int(self.cfg.get("key_repeat_interval")))
        self._activate(self.pressed)

    def _on_long_press(self):
        key, rect = self.pressed, self.pressed_rect
        if key is None:
            return
        items: list[Key] = []
        if key.action == "lang:next":
            for lid in self.engine.enabled_languages():
                lang = self.engine.languages[lid]
                items.append(action_key(lang.short, f"lang:{lid}"))
            items.append(action_key("⚙", "settings:languages"))
        elif key.action == "mod:shift":
            # long press Shift = Caps Lock
            self.engine.mods["shift"] = LOCKED
            self.engine.notify()
            self.repeated = True
            return
        elif key.action == "space":
            items = [action_key(self.engine.languages[l].short, f"lang:{l}") for l in self.engine.enabled_languages()]
            if len(items) < 2:
                return
        elif key.label == ",":
            items = [action_key("☺", "panel:emoji"), action_key("⚙", "settings")] + list(key.popups)
        else:
            items = list(key.popups)
        if not items:
            return
        shifted = self.engine.shifted()
        if shifted:
            items = [Key(**{**k.__dict__, "text": k.text.upper(), "label": k.label.upper()})
                     if k.kind == "char" else k for k in items]
        self.popup_keys = items
        self.popup_open = True
        self.repeat_timer.stop()
        self.popup.show_items([k.label for k in items], self._global_top_center(rect),
                              int(min(rect.width(), 60)), int(rect.height()), selected=0)

    def hideEvent(self, e):
        # The release never arrives once the window is unmapped: stop repeat/gesture state here
        self._cancel_timers()
        self._preview_timer.stop()
        self.pressed = None
        self.popup_open = False
        self.swipe_mode = None
        self.gesture_points = []
        try:
            self.popup.hide()
            self.preview.hide()
        except RuntimeError:   # already destroyed during shutdown
            pass
        super().hideEvent(e)
