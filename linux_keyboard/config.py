"""Persistent settings (~/.config/linux-keyboard/settings.json)."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "linux-keyboard"


def data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "linux-keyboard"

DEFAULTS = {
    # --- languages & layouts
    "languages": ["en", "ru"],
    "current_language": "en",
    "sync_system_layout": True,        # switch the KDE/XKB layout together with the on-screen one
    "text_input": "auto",              # auto | keycodes | unicode
    "paste_shortcut": "auto",          # auto | ctrl+v | ctrl+shift+v | shift+insert

    # --- preferences (HeliBoard "Preferences")
    "number_row": False,
    "number_hints": True,
    "show_language_key": True,
    "show_emoji_key": False,
    "show_modifier_row": True,
    "popup_on_keypress": True,
    "sound_on_keypress": False,
    "sound_volume": 0.4,
    "long_press_delay": 350,           # ms
    "key_repeat_delay": 400,           # ms
    "key_repeat_interval": 50,         # ms
    "double_tap_caps": 400,            # ms window for double tap to lock
    "space_swipe": "cursor",           # cursor | language | off
    "delete_swipe": True,              # swipe left on backspace deletes words
    "gesture_typing": True,            # glide / flow typing over the letters
    "gesture_trail": True,             # draw the finger trail
    "gesture_preview": True,           # show the recognised word while swiping
    "sticky_modifiers": True,          # Ctrl/Alt/Win/Shift latch until next key

    # --- text correction
    "auto_capitalization": True,
    "double_space_period": True,
    "show_suggestions": True,
    "auto_correct": False,
    "learn_words": True,
    "incognito": False,
    "space_after_suggestion": True,
    "auto_download_dictionaries": True,   # fetch large word lists for the enabled languages
    "dictionary_url": "",                 # "" = FrequencyWords (see downloader.py); {lang} placeholder
    "dictionary_max_words": 50000,

    # --- toolbar
    "show_toolbar": True,
    "toolbar_keys": ["settings", "clipboard", "emoji", "nav", "fn", "numpad", "select_all",
                     "copy", "paste", "undo", "redo"],
    "toolbar_height": 1.0,             # scale of the top panel height
    "toolbar_mode_button": True,       # floating / docked switch on the right
    "toolbar_hide_button": True,
    "toolbar_drag_handle": True,       # ⠿ handle in floating mode
    "drag_handle_size": 1.0,           # scale of the drag handle (width and glyph)
    "resize_grip_size": 28,            # px, corner for resizing the floating window
    "toolbar_suggestions": True,       # show word suggestions in the top panel
    "clipboard_history": True,
    "clipboard_history_size": 30,

    # --- appearance
    "theme": "dark",                   # light | dark | black | blue | custom
    "custom_colors": {"background": "#202124", "key": "#3c4043", "functional": "#2d2f31",
                      "text": "#e8eaed", "accent": "#8ab4f8"},
    "key_borders": True,
    "key_radius": 6,
    "key_gap": 4,
    "font_scale": 1.0,
    "height_scale": 1.0,
    "opacity": 0.97,
    "show_key_hints": True,
    "one_handed": "off",               # off | left | right
    "one_handed_width": 0.7,

    # --- window
    "mode": "dock",                    # dock | float
    "dock_edge": "bottom",             # bottom | top
    "dock_width": 1.0,                 # fraction of the screen width
    "dock_height": 0.36,               # fraction of the screen height
    "reserve_space": True,             # move windows out of the docked keyboard's way
    "animations": True,                # slide / fade when showing and hiding
    "animation_ms": 180,
    "float_geometry": None,            # [x, y, w, h]
    "always_on_top": True,
    "screen": "",                      # screen name, "" = primary

    # --- showing / hiding
    "auto_show": True,                 # show when a text field gets focus (AT-SPI)
    "auto_hide": True,                 # hide when focus leaves text fields
    "auto_hide_delay": 600,            # ms
    "show_on_caret": True,             # show again when clicking into an already focused field
    "show_on_click": True,             # show on click / tap while a text field has focus (needs --click-rule)
    "auto_hide_manual": True,          # auto-hide also when the keyboard was opened manually
    "show_on_start": False,
    "autostart": False,                # start at login (~/.config/autostart)
    "tray_icon": True,
    "launcher_bubble": "auto",         # ⌨ button while hidden: auto (a text field has focus) | always | off
    "hide_on_enter": False,

    # --- input backend
    "backend": "auto",                 # auto | uinput | xtest | xdotool | dummy
}

THEMES = {
    "light": {"background": "#e8eaed", "key": "#ffffff", "functional": "#d2d5db",
              "text": "#202124", "accent": "#1a73e8"},
    "dark": {"background": "#202124", "key": "#3c4043", "functional": "#2d2f31",
             "text": "#e8eaed", "accent": "#8ab4f8"},
    "black": {"background": "#000000", "key": "#161616", "functional": "#0c0c0c",
              "text": "#f1f1f1", "accent": "#4fc3f7"},
    "blue": {"background": "#1b2733", "key": "#2c3e50", "functional": "#22313f",
             "text": "#ecf0f1", "accent": "#3daee9"},          # Breeze-like accent
}


class Config:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else config_dir() / "settings.json"
        self.data = copy.deepcopy(DEFAULTS)
        self._listeners = []
        self.load()

    VERSION = 3
    # values that were defaults in older versions and were written to the file by
    # mistake (1.0.0 saved every key); they are reset to the new default on upgrade
    MIGRATIONS = {3: {"launcher_bubble": False}, 2: {"reserve_space": False, "toolbar_keys": [
        "settings", "clipboard", "emoji", "nav", "fn", "numpad", "select_all",
        "copy", "paste", "undo", "redo", "mode", "hide"]}}

    def load(self):
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except Exception as exc:  # noqa: BLE001
            print(f"[linux-keyboard] cannot read {self.path}: {exc}; using defaults")
            return
        if not isinstance(stored, dict):
            return
        version = int(stored.get("_version", 1))
        for v, old_defaults in sorted(self.MIGRATIONS.items()):
            if version < v:
                for k, old in old_defaults.items():
                    if stored.get(k) == old:
                        stored.pop(k)
        for k, v in stored.items():
            if k in DEFAULTS:
                self.data[k] = v
        if isinstance(self.data.get("launcher_bubble"), bool):   # 1.x stored a bool
            self.data["launcher_bubble"] = "always" if self.data["launcher_bubble"] else "off"
        if version < self.VERSION:
            self.save()

    def save(self):
        """Write only the values that differ from the defaults (so new defaults apply)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        changed = {k: v for k, v in self.data.items() if DEFAULTS.get(k) != v}
        changed["_version"] = self.VERSION
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(changed, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, key, default=None):
        return self.data.get(key, DEFAULTS.get(key, default))

    def __getitem__(self, key):
        return self.get(key)

    def set(self, key, value, save=True):
        if self.data.get(key) == value:
            return
        self.data[key] = value
        if save:
            self.save()
        for cb in list(self._listeners):
            cb(key, value)

    def reset(self):
        self.data = copy.deepcopy(DEFAULTS)
        self.save()
        for cb in list(self._listeners):
            cb("*", None)

    def on_change(self, cb):
        self._listeners.append(cb)

    def colors(self) -> dict:
        if self.get("theme") == "custom":
            return {**THEMES["dark"], **(self.get("custom_colors") or {})}
        return THEMES.get(self.get("theme"), THEMES["dark"])
