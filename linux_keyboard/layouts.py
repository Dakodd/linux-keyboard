"""Keyboard layout model.

A *language layout* (JSON in data/layouts or ~/.config/linux-keyboard/layouts)
only describes the letter rows, popup (long-press) keys and the mapping of
characters to physical keys for its XKB layout. Functional rows (Shift,
Ctrl, Win, arrows, F-keys, symbols, numpad ...) are generated here, so every
language gets the same functional keys.

JSON format::

    {
      "id": "ru", "name": "Русский", "short": "RU", "xkb": "ru",
      "rows": [["й","ц",...], ["ф",...], ["я",...]],
      "physical": "standard",        # rows map onto Q/A/Z rows (default)
      "popups": {"е": "ё", "ь": "ъ"},
      "charmap": {".": "SLASH", ",": "+SLASH"},   # '+' = with Shift
      "dict": "ru"
    }

Keys inside rows may also be objects:
    {"label": "ß", "code": "MINUS", "popups": "ẞ", "width": 1.0}
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .keycodes import KEY, code_of, us_char_to_key

DATA_DIR = Path(__file__).resolve().parent / "data"


def user_layout_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "linux-keyboard" / "layouts"

PHYSICAL_ROWS = [
    ["Q", "W", "E", "R", "T", "Y", "U", "I", "O", "P", "LEFTBRACE", "RIGHTBRACE"],
    ["A", "S", "D", "F", "G", "H", "J", "K", "L", "SEMICOLON", "APOSTROPHE", "BACKSLASH"],
    ["Z", "X", "C", "V", "B", "N", "M", "COMMA", "DOT", "SLASH"],
]
NUMBER_ROW = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]


@dataclass
class Key:
    """One key on the screen."""
    label: str
    kind: str = "char"          # char | code | action
    text: str = ""              # for char keys: text to output
    code: int | None = None     # physical evdev code (char/code keys)
    action: str = ""            # for action keys
    width: float = 1.0
    popups: list = field(default_factory=list)   # list[Key]
    hint: str = ""              # small label in the corner
    repeat: bool = False        # auto repeat when held
    functional: bool = False    # drawn with the "functional key" colour
    shift_label: str = ""       # label when shift is active (symbols)
    sticky: str = ""            # modifier name for modifier keys
    icon: str = ""              # optional icon name (unused when label is set)

    def display(self, shifted: bool) -> str:
        if self.kind == "char" and shifted:
            if self.shift_label:
                return self.shift_label
            return self.label.upper() if len(self.label) == 1 else self.label
        return self.label


def char_key(ch: str, code=None, popups=(), width=1.0, hint="", shift_label="") -> Key:
    return Key(label=ch, kind="char", text=ch, code=code_of(code), width=width,
               popups=[char_key(p) if isinstance(p, str) else p for p in popups],
               hint=hint, shift_label=shift_label)


def code_key(label: str, code, width=1.0, repeat=False, functional=True, popups=()) -> Key:
    return Key(label=label, kind="code", code=code_of(code), width=width, repeat=repeat,
               functional=functional, popups=list(popups))


def action_key(label: str, action: str, width=1.0, repeat=False, functional=True, sticky="",
               popups=()) -> Key:
    return Key(label=label, kind="action", action=action, width=width, repeat=repeat,
               functional=functional, sticky=sticky, popups=list(popups))


@dataclass
class Language:
    id: str
    name: str
    short: str
    xkb: str
    rows: list            # list[list[Key]] letter rows
    charmap: dict         # char -> (code, shift)
    dict_name: str = ""
    source: str = ""

    def key_for_char(self, ch: str):
        """(code, shift) that produces ``ch`` with this language's XKB layout."""
        if ch in self.charmap:
            return self.charmap[ch]
        if ch.isdigit() and ch.isascii():
            return KEY[ch], False
        if ch in (" ", "\n", "\t"):
            return us_char_to_key(ch)
        if self.xkb.split("(")[0] == "us":
            return us_char_to_key(ch)
        return None


def _parse_ref(value):
    shift = False
    if isinstance(value, str) and value.startswith("+") and len(value) > 1:
        shift, value = True, value[1:]
    return code_of(value), shift


def _make_key(spec, default_code, popups_map):
    if isinstance(spec, str):
        spec = {"label": spec}
    label = spec["label"]
    code = code_of(spec.get("code")) if spec.get("code") is not None else default_code
    popups = spec.get("popups", popups_map.get(label, ""))
    if isinstance(popups, str):
        popups = list(popups.replace(" ", "")) if " " not in popups.strip() else popups.split()
    return char_key(label, code=code, popups=popups, width=float(spec.get("width", 1.0)),
                    hint=spec.get("hint", ""), shift_label=spec.get("shift", ""))


def parse_language(data: dict, source: str = "") -> Language:
    popups_map = {}
    for k, v in (data.get("popups") or {}).items():
        popups_map[k] = v
    rows = []
    physical = data.get("physical", "standard")
    for r, row in enumerate(data["rows"]):
        keys = []
        for c, spec in enumerate(row):
            default = None
            if physical == "standard" and r < len(PHYSICAL_ROWS) and c < len(PHYSICAL_ROWS[r]):
                default = KEY[PHYSICAL_ROWS[r][c]]
            keys.append(_make_key(spec, default, popups_map))
        rows.append(keys)
    charmap = {}
    for row in rows:
        for k in row:
            if k.code is not None and len(k.text) == 1:
                charmap.setdefault(k.text.lower(), (k.code, False))
                if k.text.upper() != k.text.lower() and len(k.text.upper()) == 1:
                    charmap.setdefault(k.text.upper(), (k.code, True))
    for ch, ref in (data.get("charmap") or {}).items():
        code, shift = _parse_ref(ref)
        if code is not None:
            charmap[ch] = (code, shift)
            # A digit key's shifted level is the digit itself on AZERTY-like layouts,
            # never the capital (fr: é on '2' -> Shift+2 types '2', not 'É').
            if (not shift and ch.upper() != ch and len(ch.upper()) == 1
                    and not (isinstance(ref, str) and ref.isdigit())):
                charmap.setdefault(ch.upper(), (code, True))
    return Language(
        id=data["id"], name=data.get("name", data["id"]), short=data.get("short", data["id"][:2].upper()),
        xkb=data.get("xkb", "us"), rows=rows, charmap=charmap, dict_name=data.get("dict", data["id"]),
        source=source,
    )


def load_languages(extra_dirs=None) -> dict:
    """Load built-in and user layouts. User files override built-in ones by id."""
    langs = {}
    dirs = [DATA_DIR / "layouts", user_layout_dir()] + [Path(d) for d in (extra_dirs or [])]
    for d in dirs:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            try:
                lang = parse_language(json.loads(f.read_text(encoding="utf-8")), str(f))
                langs[lang.id] = lang
            except Exception as exc:  # noqa: BLE001
                print(f"[linux-keyboard] cannot load layout {f}: {exc}")
    return langs


# ---------------------------------------------------------------- pages -----

def _symbol_row(chars, popups=None):
    popups = popups or {}
    return [char_key(c, popups=popups.get(c, "")) for c in chars]


SYMBOL_POPUPS = {
    "1": "¹½⅓¼⅛", "2": "²⅔", "3": "³¾⅜", "4": "⁴", "5": "⅝", "7": "⅞", "0": "ⁿ∅",
    "$": "€£¥₽₴¢₩", "%": "‰℅", "&": "§", "-": "–—_·", "+": "±", "(": "<[{", ")": ">]}",
    "\"": "“”„«»", "'": "‘’‚‹›", "!": "¡", "?": "¿", "*": "★†‡", "#": "№", "/": "\\÷",
    ".": "…·", ",": ";",
}
LETTER_POPUP_PUNCT = "!?,;:'\"-()/@&#%*"


def bottom_row(cfg, page: str, lang: Language | None) -> list:
    """Bottom row shared by letter and symbol pages."""
    row = []
    if page == "main":
        row.append(action_key("?123", "page:symbols", width=1.4))
    else:
        row.append(action_key("ABC", "page:main", width=1.4))
    if cfg.get("show_language_key", True):
        label = lang.short if lang else "🌐"
        row.append(action_key("🌐", "lang:next", width=1.0, popups=[]))
        row[-1].hint = label
    if cfg.get("show_emoji_key", False):
        row.append(action_key("☺", "panel:emoji"))
    row.append(char_key(",", popups=list(";:") if page == "main" else []))
    space = action_key(lang.name if lang and page == "main" else "", "space", width=4.2, functional=False)
    row.append(space)
    row.append(char_key(".", popups=list(LETTER_POPUP_PUNCT) if page == "main" else list("…·")))
    row.append(action_key("⏎", "enter", width=1.6))
    return row


def modifier_row(cfg) -> list:
    """PC style row: Esc Tab Ctrl Win Alt ← ↑ ↓ → Fn."""
    k = [
        code_key("Esc", "ESC"),
        code_key("Tab", "TAB"),
        action_key("Ctrl", "mod:ctrl", sticky="ctrl"),
        action_key("Win", "mod:meta", sticky="meta"),
        action_key("Alt", "mod:alt", sticky="alt"),
        code_key("←", "LEFT", repeat=True),
        code_key("↑", "UP", repeat=True),
        code_key("↓", "DOWN", repeat=True),
        code_key("→", "RIGHT", repeat=True),
        action_key("Fn", "page:fn"),
    ]
    return k


def letters_page(cfg, lang: Language) -> list:
    rows = []
    if cfg.get("number_row", False):
        rows.append([char_key(d, code=d) for d in NUMBER_ROW])
    for i, row in enumerate(lang.rows):
        keys = []
        for c, k in enumerate(row):
            k = Key(**{**k.__dict__, "popups": list(k.popups)})
            if i == 0 and not cfg.get("number_row", False) and cfg.get("number_hints", True) and c < 10:
                digit = NUMBER_ROW[c]
                k.hint = digit
                k.popups = [char_key(digit, code=digit)] + [p for p in k.popups if p.text != digit]
            keys.append(k)
        rows.append(keys)
    # last letter row gets Shift and Backspace around it
    rows[-1] = ([action_key("⇧", "mod:shift", width=1.4, sticky="shift")] + rows[-1]
                + [action_key("⌫", "backspace", width=1.4, repeat=True)])
    if cfg.get("show_modifier_row", True):
        rows.append(modifier_row(cfg))
    rows.append(bottom_row(cfg, "main", lang))
    return rows


def symbols_page(cfg, lang) -> list:
    rows = [
        _symbol_row("1234567890", SYMBOL_POPUPS),
        _symbol_row("@#$_&-+()/", SYMBOL_POPUPS),
        [action_key("=\\<", "page:symbols2", width=1.4)] + _symbol_row("*\"':;!?", SYMBOL_POPUPS)
        + [action_key("⌫", "backspace", width=1.4, repeat=True)],
    ]
    if cfg.get("show_modifier_row", True):
        rows.append(modifier_row(cfg))
    rows.append(bottom_row(cfg, "symbols", lang))
    return rows


def symbols2_page(cfg, lang) -> list:
    rows = [
        _symbol_row("~`|•√π÷×¶∆"),
        _symbol_row("£€¥₽^°={}\\"),
        [action_key("?123", "page:symbols", width=1.4)] + _symbol_row("%©®™✓[]<>")
        + [action_key("⌫", "backspace", width=1.4, repeat=True)],
    ]
    if cfg.get("show_modifier_row", True):
        rows.append(modifier_row(cfg))
    rows.append(bottom_row(cfg, "symbols", lang))
    return rows


def fn_page(cfg, lang) -> list:
    """F-keys and system keys menu."""
    return [
        [code_key(f"F{i}", f"F{i}", functional=False) for i in range(1, 7)]
        + [code_key("PrtSc", "PRINT"), code_key("Ins", "INSERT"), code_key("Del", "DELETE", repeat=True)],
        [code_key(f"F{i}", f"F{i}", functional=False) for i in range(7, 13)]
        + [code_key("Pause", "PAUSE"), code_key("Home", "HOME"), code_key("End", "END")],
        [code_key("🔇", "MUTE"), code_key("🔉", "VOLUMEDOWN", repeat=True), code_key("🔊", "VOLUMEUP", repeat=True),
         code_key("⏮", "PREVIOUSSONG"), code_key("⏯", "PLAYPAUSE"), code_key("⏭", "NEXTSONG"),
         code_key("☀−", "BRIGHTNESSDOWN", repeat=True), code_key("☀+", "BRIGHTNESSUP", repeat=True),
         code_key("PgUp", "PAGEUP", repeat=True)],
        [action_key("⇧", "mod:shift", sticky="shift"), action_key("Ctrl", "mod:ctrl", sticky="ctrl"),
         action_key("Win", "mod:meta", sticky="meta"), action_key("Alt", "mod:alt", sticky="alt"),
         action_key("AltGr", "mod:altgr", sticky="altgr"),
         code_key("Esc", "ESC"), code_key("Tab", "TAB"), code_key("Menu", "COMPOSE"),
         code_key("PgDn", "PAGEDOWN", repeat=True)],
        [action_key("ABC", "page:main", width=1.5), action_key("Nav", "page:nav", width=1.5),
         action_key("123", "page:numpad", width=1.5), code_key("Space", "SPACE", width=2.5, functional=False),
         action_key("⌫", "backspace", repeat=True), action_key("⏎", "enter", width=1.5)],
    ]


def nav_page(cfg, lang) -> list:
    """Text editing / navigation menu (like HeliBoard's toolbar keys)."""
    return [
        [action_key("Sel.all", "select_all"), action_key("Copy", "copy"), action_key("Cut", "cut"),
         action_key("Paste", "paste"), action_key("Undo", "undo"), action_key("Redo", "redo")],
        [code_key("Home", "HOME"), action_key("⇤ word", "word_left", repeat=True), code_key("↑", "UP", repeat=True),
         action_key("word ⇥", "word_right", repeat=True), code_key("End", "END"), code_key("PgUp", "PAGEUP", repeat=True)],
        [action_key("⇧ Select", "mod:shift", sticky="shift"), code_key("←", "LEFT", repeat=True),
         code_key("↓", "DOWN", repeat=True), code_key("→", "RIGHT", repeat=True),
         code_key("Del", "DELETE", repeat=True), code_key("PgDn", "PAGEDOWN", repeat=True)],
        [action_key("ABC", "page:main", width=1.5), action_key("Fn", "page:fn"), action_key("Ctrl", "mod:ctrl", sticky="ctrl"),
         code_key("Space", "SPACE", width=1.5, functional=False),
         action_key("⌫", "backspace", repeat=True), action_key("⏎", "enter", width=1.5)],
    ]


def numpad_page(cfg, lang) -> list:
    return [
        [char_key(c) for c in "789"] + [char_key("/"), char_key("("), char_key(")")],
        [char_key(c) for c in "456"] + [char_key("*"), char_key("%"), action_key("⌫", "backspace", repeat=True)],
        [char_key(c) for c in "123"] + [char_key("-"), char_key("="), code_key("Tab", "TAB")],
        [char_key(",")] + [char_key("0"), char_key(".")] + [char_key("+"), code_key("←", "LEFT", repeat=True),
                                                             code_key("→", "RIGHT", repeat=True)],
        [action_key("ABC", "page:main", width=1.5), action_key("?123", "page:symbols", width=1.5),
         code_key("Space", "SPACE", width=2, functional=False), action_key("⏎", "enter", width=1.5)],
    ]


PAGES = {
    "main": letters_page,
    "symbols": symbols_page,
    "symbols2": symbols2_page,
    "fn": fn_page,
    "nav": nav_page,
    "numpad": numpad_page,
}


def build_page(page: str, cfg, lang: Language) -> list:
    return PAGES.get(page, letters_page)(cfg, lang)
