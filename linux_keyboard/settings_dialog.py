"""Settings window (mirrors HeliBoard's settings sections)."""
from __future__ import annotations

import subprocess

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                             QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QListWidget,
                             QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSpinBox, QStackedWidget,
                             QVBoxLayout, QWidget)

from .layouts import user_layout_dir
from .panels import TOOLBAR_KEYS


class SettingsDialog(QDialog):
    TABS = ["languages", "preferences", "correction", "appearance", "toolbar", "window", "advanced", "about"]

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.cfg = app.cfg
        self.setWindowTitle("Linux Keyboard — Settings")
        self.resize(820, 600)
        lay = QVBoxLayout(self)
        body = QHBoxLayout()
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(190)
        self.pages = QStackedWidget()
        sections = [("Languages & layouts", self._languages), ("Preferences", self._preferences),
                    ("Text correction", self._correction), ("Appearance", self._appearance),
                    ("Toolbar", self._toolbar), ("Window & visibility", self._window),
                    ("Advanced", self._advanced), ("About", self._about)]
        for title, factory in sections:
            self.nav.addItem(title)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            scroll.setWidget(factory())
            self.pages.addWidget(scroll)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(0)
        body.addWidget(self.nav)
        body.addWidget(self.pages, 1)
        lay.addLayout(body, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close
                                   | QDialogButtonBox.StandardButton.RestoreDefaults)
        buttons.rejected.connect(self.close)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self._reset)
        lay.addWidget(buttons)

    def open_tab(self, name):
        if name in self.TABS:
            self.nav.setCurrentRow(self.TABS.index(name))

    # ----------------------------------------------------------- helpers --
    def check(self, key, text, tip=""):
        w = QCheckBox(text)
        w.setChecked(bool(self.cfg.get(key)))
        w.setToolTip(tip)
        w.toggled.connect(lambda v: self.cfg.set(key, bool(v)))
        w.setObjectName(key)
        return w

    def spin(self, key, lo, hi, step=1, suffix=""):
        w = QSpinBox()
        w.setRange(lo, hi)
        w.setSingleStep(step)
        w.setSuffix(suffix)
        w.setValue(int(self.cfg.get(key)))
        w.valueChanged.connect(lambda v: self.cfg.set(key, int(v)))
        w.setObjectName(key)
        return w

    def dspin(self, key, lo, hi, step=0.05):
        w = QDoubleSpinBox()
        w.setRange(lo, hi)
        w.setSingleStep(step)
        w.setDecimals(2)
        w.setValue(float(self.cfg.get(key)))
        w.valueChanged.connect(lambda v: self.cfg.set(key, round(float(v), 2)))
        w.setObjectName(key)
        return w

    def combo(self, key, options):
        w = QComboBox()
        for value, label in options:
            w.addItem(label, value)
        idx = max(0, w.findData(self.cfg.get(key)))
        w.setCurrentIndex(idx)
        w.currentIndexChanged.connect(lambda i: self.cfg.set(key, w.itemData(i)))
        w.setObjectName(key)
        return w

    @staticmethod
    def form():
        page = QWidget()
        f = QFormLayout(page)
        f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        return page, f

    # -------------------------------------------------------------- tabs --
    def _languages(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(QLabel("Enabled languages (checked) and switching order. "
                           "The 🌐 key cycles through them with one tap."))
        self.lang_list = QListWidget()
        self.lang_list.setObjectName("languages")
        enabled = list(self.cfg.get("languages"))
        langs = self.app.languages
        order = [l for l in enabled if l in langs] + sorted(l for l in langs if l not in enabled)
        for lid in order:
            it = QListWidgetItem(f"{langs[lid].name}  [{langs[lid].short}, xkb: {langs[lid].xkb}]")
            it.setData(Qt.ItemDataRole.UserRole, lid)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if lid in enabled else Qt.CheckState.Unchecked)
            self.lang_list.addItem(it)
        self.lang_list.itemChanged.connect(lambda _: self._save_langs())
        v.addWidget(self.lang_list, 1)
        row = QHBoxLayout()
        up, down = QPushButton("▲ Up"), QPushButton("▼ Down")
        up.clicked.connect(lambda: self._move_lang(-1))
        down.clicked.connect(lambda: self._move_lang(1))
        folder = QPushButton("Open custom layouts folder")
        folder.clicked.connect(self._open_layout_dir)
        reload_ = QPushButton("Reload layouts")
        reload_.clicked.connect(self.app.reload_layouts)
        for b in (up, down, folder, reload_):
            row.addWidget(b)
        v.addLayout(row)
        f = QFormLayout()
        f.addRow(self.check("sync_system_layout", "Switch the system (KDE) keyboard layout together with the keyboard",
                            "Uses org.kde.keyboard over D-Bus. The layout must be added in System Settings → Keyboard."))
        f.addRow("Typing method:", self.combo("text_input", [
            ("auto", "Auto (key codes when the system layout matches, otherwise Unicode paste)"),
            ("keycodes", "Always key codes (system layout must match)"),
            ("unicode", "Always Unicode paste (works with any system layout)")]))
        v.addLayout(f)
        return page

    def _save_langs(self):
        ids = []
        for i in range(self.lang_list.count()):
            it = self.lang_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                ids.append(it.data(Qt.ItemDataRole.UserRole))
        if not ids:
            ids = [self.lang_list.item(0).data(Qt.ItemDataRole.UserRole)]
        self.cfg.set("languages", ids)

    def _move_lang(self, step):
        row = self.lang_list.currentRow()
        new = row + step
        if row < 0 or not (0 <= new < self.lang_list.count()):
            return
        it = self.lang_list.takeItem(row)
        self.lang_list.insertItem(new, it)
        self.lang_list.setCurrentRow(new)
        self._save_langs()

    def _open_layout_dir(self):
        user_layout_dir().mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(user_layout_dir())])

    def _preferences(self):
        page, f = self.form()
        f.addRow(self.check("number_row", "Number row"))
        f.addRow(self.check("number_hints", "Number hints on the top letter row (long press)"))
        f.addRow(self.check("show_modifier_row", "Function row: Esc, Tab, Ctrl, Win, Alt, arrows, Fn"))
        f.addRow(self.check("show_language_key", "Language switch key 🌐"))
        f.addRow(self.check("show_emoji_key", "Emoji key"))
        f.addRow(self.check("popup_on_keypress", "Popup on key press"))
        f.addRow(self.check("sound_on_keypress", "Sound on key press"))
        f.addRow("Sound volume:", self.dspin("sound_volume", 0, 1, 0.1))
        f.addRow(self.check("sticky_modifiers", "Sticky modifiers (tap = once, double tap = lock)"))
        f.addRow("Space bar swipe:", self.combo("space_swipe", [("cursor", "Move cursor"),
                                                                ("language", "Switch language"), ("off", "Off")]))
        f.addRow(self.check("delete_swipe", "Swipe left on Backspace deletes words"))
        f.addRow(self.check("gesture_typing", "Gesture typing: glide over the letters to type a word"))
        f.addRow(self.check("gesture_trail", "Show the gesture trail"))
        f.addRow(self.check("gesture_preview", "Show the word being typed while swiping"))
        f.addRow("Long press delay:", self.spin("long_press_delay", 100, 1500, 25, " ms"))
        f.addRow("Key repeat delay:", self.spin("key_repeat_delay", 100, 1500, 25, " ms"))
        f.addRow("Key repeat interval:", self.spin("key_repeat_interval", 10, 500, 5, " ms"))
        f.addRow("Double tap (caps lock) window:", self.spin("double_tap_caps", 100, 1000, 25, " ms"))
        return page

    def _correction(self):
        page, f = self.form()
        f.addRow(self.check("show_suggestions", "Show suggestions"))
        f.addRow(self.check("auto_correct", "Auto-correction on space / punctuation (Backspace reverts)"))
        f.addRow(self.check("auto_capitalization", "Auto-capitalization"))
        f.addRow(self.check("double_space_period", "Double-space period"))
        f.addRow(self.check("space_after_suggestion", "Insert space after picking a suggestion"))
        f.addRow(self.check("learn_words", "Learn new words (personal dictionary)"))
        f.addRow(self.check("incognito", "Incognito mode (never learn)"))
        f.addRow(self.check("auto_download_dictionaries",
                            "Download large dictionaries automatically (50k words per language, FrequencyWords)"))
        dl_status = QLabel("\n".join(f"{d}: {self.app.downloader.status(d)}" for d in self.app.dictionary_names()))
        dl_status.setObjectName("dictionary_status")
        f.addRow("Dictionaries:", dl_status)
        dl = QPushButton("Download / update dictionaries now")
        dl.clicked.connect(lambda: (self.app.download_dictionaries(force=True),
                                    dl_status.setText("\n".join(f"{d}: {self.app.downloader.status(d)}"
                                                                for d in self.app.dictionary_names()))))
        f.addRow(dl)
        clear = QPushButton("Clear personal dictionaries")
        clear.clicked.connect(self._clear_dicts)
        f.addRow(clear)
        return page

    def _clear_dicts(self):
        from .config import data_home
        for p in data_home().glob("userdict-*.json"):
            p.unlink()
        self.app.engine._dicts.clear()
        QMessageBox.information(self, "Linux Keyboard", "Personal dictionaries cleared.")

    def _appearance(self):
        page, f = self.form()
        f.addRow("Theme:", self.combo("theme", [("dark", "Dark"), ("light", "Light"), ("black", "Black (OLED)"),
                                                ("blue", "Breeze blue"), ("custom", "Custom colors")]))
        colors = QHBoxLayout()
        for name in ("background", "key", "functional", "text", "accent"):
            b = QPushButton(name)
            b.setObjectName(f"color_{name}")
            b.clicked.connect(lambda _=False, n=name: self._pick_color(n))
            colors.addWidget(b)
        f.addRow("Custom colors:", colors)
        f.addRow(self.check("key_borders", "Key borders / backgrounds"))
        f.addRow("Key corner radius:", self.spin("key_radius", 0, 30))
        f.addRow("Gap between keys:", self.spin("key_gap", 0, 20))
        f.addRow("Font scale:", self.dspin("font_scale", 0.5, 2.5))
        f.addRow("Keyboard height scale:", self.dspin("height_scale", 0.5, 2.0))
        f.addRow("Opacity:", self.dspin("opacity", 0.3, 1.0))
        f.addRow(self.check("show_key_hints", "Show hints on keys"))
        f.addRow("One-handed mode:", self.combo("one_handed", [("off", "Off"), ("left", "Left"), ("right", "Right")]))
        f.addRow("One-handed width:", self.dspin("one_handed_width", 0.4, 0.95))
        return page

    def _pick_color(self, name):
        colors = dict(self.cfg.get("custom_colors") or {})
        col = QColorDialog.getColor(QColor(colors.get(name, "#808080")), self, f"Color: {name}")
        if col.isValid():
            colors[name] = col.name()
            self.cfg.set("custom_colors", colors)
            self.cfg.set("theme", "custom")

    def _toolbar(self):
        page = QWidget()
        v = QVBoxLayout(page)
        f = QFormLayout()
        f.addRow(self.check("show_toolbar", "Show the top panel (toolbar)"))
        f.addRow(self.check("toolbar_suggestions", "Word suggestions in the top panel while typing"))
        f.addRow(self.check("toolbar_mode_button", "Floating / docked switch button"))
        f.addRow(self.check("toolbar_hide_button", "Hide keyboard button"))
        f.addRow(self.check("toolbar_drag_handle", "Drag handle in floating mode"))
        f.addRow("Panel height:", self.dspin("toolbar_height", 0.6, 2.5, 0.1))
        f.addRow("Drag handle size:", self.dspin("drag_handle_size", 0.5, 4.0, 0.1))
        v.addLayout(f)
        v.addWidget(QLabel("Toolbar buttons — checked ones are shown, in this order "
                           "(tip: hold any toolbar button to open this page):"))
        row = QHBoxLayout()
        self.tb_list = QListWidget()
        self.tb_list.setObjectName("toolbar_keys")
        self._fill_toolbar_list(list(self.cfg.get("toolbar_keys")))
        self.tb_list.itemChanged.connect(lambda _: self._save_toolbar())
        row.addWidget(self.tb_list, 1)
        col = QVBoxLayout()
        for text, step in (("▲ Up", -1), ("▼ Down", 1)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, st=step: self._move_toolbar(st))
            col.addWidget(b)
        reset = QPushButton("Defaults")
        reset.clicked.connect(self._reset_toolbar)
        col.addWidget(reset)
        col.addStretch(1)
        row.addLayout(col)
        v.addLayout(row, 1)
        f2 = QFormLayout()
        f2.addRow(self.check("clipboard_history", "Clipboard history (kept in memory only)"))
        f2.addRow("History size:", self.spin("clipboard_history_size", 5, 200))
        v.addLayout(f2)
        return page

    def _fill_toolbar_list(self, current):
        self.tb_list.blockSignals(True)
        self.tb_list.clear()
        for kid in current + [k for k in TOOLBAR_KEYS if k not in current and k != "hide"]:
            if kid not in TOOLBAR_KEYS:
                continue
            label, tip = TOOLBAR_KEYS[kid]
            it = QListWidgetItem(f"{label}  {tip}")
            it.setData(Qt.ItemDataRole.UserRole, kid)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if kid in current else Qt.CheckState.Unchecked)
            self.tb_list.addItem(it)
        self.tb_list.blockSignals(False)

    def _move_toolbar(self, step):
        row = self.tb_list.currentRow()
        new = row + step
        if row < 0 or not (0 <= new < self.tb_list.count()):
            return
        it = self.tb_list.takeItem(row)
        self.tb_list.insertItem(new, it)
        self.tb_list.setCurrentRow(new)
        self._save_toolbar()

    def _reset_toolbar(self):
        from .config import DEFAULTS
        self._fill_toolbar_list(list(DEFAULTS["toolbar_keys"]))
        self._save_toolbar()

    def _save_toolbar(self):
        ids = [self.tb_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.tb_list.count())
               if self.tb_list.item(i).checkState() == Qt.CheckState.Checked]
        self.cfg.set("toolbar_keys", ids)

    def _window(self):
        page, f = self.form()
        f.addRow("Mode:", self.combo("mode", [("dock", "Docked to screen edge"), ("float", "Floating window")]))
        f.addRow("Dock edge:", self.combo("dock_edge", [("bottom", "Bottom"), ("top", "Top")]))
        f.addRow("Docked width (fraction of screen):", self.dspin("dock_width", 0.3, 1.0))
        f.addRow("Docked height (fraction of screen):", self.dspin("dock_height", 0.15, 0.7))
        f.addRow(self.check("reserve_space", "Reserve screen space when docked: windows move out of the keyboard's way"))
        f.addRow(self.check("animations", "Smooth slide / fade animations"))
        f.addRow("Animation duration:", self.spin("animation_ms", 50, 1000, 10, " ms"))
        f.addRow(self.check("always_on_top", "Always on top"))
        f.addRow("Drag handle size (top panel, floating):", self.dspin("drag_handle_size", 0.5, 4.0, 0.1))
        f.addRow("Resize corner size (floating):", self.spin("resize_grip_size", 12, 96, 2, " px"))
        screens = [("", "Primary screen")] + [(s.name(), s.name()) for s in self.app.qapp.screens()]
        f.addRow("Screen:", self.combo("screen", screens))
        f.addRow(QLabel("<b>Showing and hiding</b>"))
        f.addRow(self.check("auto_show", "Show automatically when a text field is focused (AT-SPI)"))
        f.addRow(self.check("auto_hide", "Hide automatically when focus leaves text fields"))
        f.addRow(self.check("show_on_caret", "Show again when clicking into a field that already has focus"))
        f.addRow(self.check("show_on_click", "Show on any click / tap while a text field has focus "
                                             "(reads mouse/touch devices only; needs install.sh --click-rule)"))
        f.addRow(self.check("auto_hide_manual", "Auto-hide also when the keyboard was opened manually"))
        f.addRow("Auto-hide delay:", self.spin("auto_hide_delay", 0, 5000, 100, " ms"))
        f.addRow(self.check("hide_on_enter", "Hide after Enter"))
        f.addRow(self.check("autostart", "Start at login (hidden until a text field is focused)"))
        f.addRow(self.check("show_on_start", "Show on start"))
        f.addRow(self.check("tray_icon", "System tray icon (click toggles)"))
        f.addRow("Launcher button ⌨ while hidden:", self.combo("launcher_bubble", [
            ("auto", "When a text field has focus (a way back after hiding)"),
            ("always", "Always"), ("off", "Off")]))
        return page

    def _advanced(self):
        page, f = self.form()
        f.addRow("Input backend:", self.combo("backend", [
            ("auto", "Auto (uinput → XTEST → xdotool)"), ("uinput", "uinput (Wayland + X11, kernel level)"),
            ("xtest", "XTEST (X11 / XWayland apps)"), ("xdotool", "xdotool (X11)"), ("dummy", "None (testing)")]))
        f.addRow("Paste shortcut for Unicode text:", self.combo("paste_shortcut", [
            ("auto", "Auto (Ctrl+Shift+V in terminals, else Ctrl+V)"), ("ctrl+v", "Ctrl+V"),
            ("ctrl+shift+v", "Ctrl+Shift+V"), ("shift+insert", "Shift+Insert")]))
        note = QLabel("Backend changes are applied after restarting the keyboard.")
        note.setWordWrap(True)
        f.addRow(note)
        restart = QPushButton("Restart keyboard")
        restart.clicked.connect(self.app.restart)
        f.addRow(restart)
        return page

    def _about(self):
        from . import __version__
        page = QWidget()
        v = QVBoxLayout(page)
        diag = self.app.diagnostics()
        text = (f"<h3>Linux Keyboard {__version__}</h3>"
                "<p>On-screen keyboard for Linux (KDE Plasma first), inspired by and following the "
                "feature set of HeliBoard (Android, GPL-3.0).</p><table>"
                + "".join(f"<tr><td><b>{k}</b></td><td>{v}</td></tr>" for k, v in diag.items())
                + "</table>")
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(lbl)
        v.addStretch(1)
        return page

    def _reset(self):
        if QMessageBox.question(self, "Linux Keyboard", "Reset all settings to defaults?") \
                == QMessageBox.StandardButton.Yes:
            self.cfg.reset()
            self.close()

