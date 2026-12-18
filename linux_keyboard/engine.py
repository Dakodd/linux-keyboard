"""Input engine: modifier state machine, text routing, corrections.

The engine has no GUI dependency; the GUI feeds it ``Key`` presses and
receives state change notifications through ``listeners``.
"""
from __future__ import annotations

import re
import time

from .backends import Backend
from .dictionary import Dictionary
from .keycodes import KEY, MODIFIER_CODES, us_char_to_key
from .layouts import Key, Language

OFF, ONESHOT, LOCKED, AUTO = 0, 1, 2, 3
MODIFIERS = ("shift", "ctrl", "alt", "meta", "altgr")
WORD_CHARS = re.compile(r"[\w'’-]+$", re.UNICODE)
SENTENCE_END = re.compile(r"(^|[.!?…]\s+|\n\s*)$")


class Engine:
    def __init__(self, config, backend: Backend, languages: dict, unicode_sender=None,
                 layout_switcher=None, clock=time.monotonic, dict_dir=None):
        self.cfg = config
        self.backend = backend
        self.languages = languages
        self.unicode_sender = unicode_sender          # callable(text, terminal: bool) -> bool
        self.layout_switcher = layout_switcher        # callable(Language) -> bool
        self.clock = clock
        self.dict_dir = dict_dir
        self.listeners = []
        self.action_handler = None                    # callable(action) for GUI actions
        self.mods = {m: OFF for m in MODIFIERS}
        self._last_mod_tap = {m: 0.0 for m in MODIFIERS}
        self.page = "main"
        self.buffer = ""          # text before the cursor as far as we know
        self.context_known = False
        self.password = False     # focused field is a password field
        self.terminal = False     # focused widget is a terminal
        self.suggestions: list[str] = []
        self.system_layout = None  # XKB layout we believe is active (None = unknown/us)
        self._dicts: dict[str, Dictionary] = {}
        self._last_autocorrect = None
        self._last_was_space = False
        self.lang_id = config.get("current_language")
        if self.lang_id not in self.enabled_languages():
            self.lang_id = self.enabled_languages()[0]

    # ------------------------------------------------------------ helpers --
    def enabled_languages(self) -> list[str]:
        ids = [l for l in self.cfg.get("languages") if l in self.languages]
        return ids or [next(iter(self.languages))]

    @property
    def lang(self) -> Language:
        return self.languages[self.lang_id]

    def dictionary(self) -> Dictionary:
        name = self.lang.dict_name
        if name not in self._dicts:
            self._dicts[name] = Dictionary(name, user_dir=self.dict_dir)
        return self._dicts[name]

    def notify(self):
        for cb in list(self.listeners):
            cb()

    def shifted(self) -> bool:
        return self.mods["shift"] != OFF

    def combo_active(self) -> bool:
        return any(self.mods[m] != OFF for m in ("ctrl", "alt", "meta", "altgr"))

    def held_mod_codes(self, include_shift=True) -> list[int]:
        return [MODIFIER_CODES[m] for m in MODIFIERS
                if self.mods[m] != OFF and (include_shift or m != "shift")]

    def release_oneshots(self):
        for m in MODIFIERS:
            if self.mods[m] in (ONESHOT, AUTO):
                self.mods[m] = OFF

    def learning_allowed(self) -> bool:
        return self.cfg.get("learn_words") and not self.cfg.get("incognito") and not self.password

    # ---------------------------------------------------------- modifiers --
    def tap_modifier(self, mod: str):
        now = self.clock()
        state = self.mods[mod]
        quick = (now - self._last_mod_tap[mod]) * 1000 <= self.cfg.get("double_tap_caps")
        self._last_mod_tap[mod] = now
        if not self.cfg.get("sticky_modifiers"):
            self.mods[mod] = OFF if state == LOCKED else LOCKED
        elif state == AUTO:              # one tap cancels auto-capitalisation
            self.mods[mod] = OFF
        elif state == OFF:
            self.mods[mod] = ONESHOT
        elif state == ONESHOT:
            self.mods[mod] = LOCKED if quick else OFF
        else:
            self.mods[mod] = OFF
        self.notify()

    # ------------------------------------------------------------ routing --
    def _effective_layout(self):
        if self.cfg.get("text_input") == "keycodes":
            return self.lang
        sys_layout = (self.system_layout or "us").split("(")[0]
        if self.lang.xkb.split("(")[0] == sys_layout:
            return self.lang
        for lang in self.languages.values():
            if lang.xkb.split("(")[0] == sys_layout:
                return lang
        return "us" if sys_layout == "us" else None

    def _key_for(self, ch: str):
        layout = self._effective_layout()
        if layout is None:
            return None
        if layout == "us":
            return us_char_to_key(ch)
        return layout.key_for_char(ch)

    def output(self, text: str):
        """Type ``text`` into the focused application."""
        mode = self.cfg.get("text_input")
        pending = []

        def flush():
            if pending:
                self._send_unicode("".join(pending))
                pending.clear()

        for ch in text:
            route = self._key_for(ch)
            if mode == "unicode" and ch not in (" ", "\n", "\t"):
                route = None
            if route is None:
                pending.append(ch)
                continue
            flush()
            code, shift = route
            self.backend.tap(code, [KEY["LEFTSHIFT"]] if shift else [])
        flush()

    def _send_unicode(self, text: str):
        if self.backend.native_unicode and self.backend.type_unicode(text):
            return
        if self.unicode_sender and self.unicode_sender(text, self.terminal):
            return
        print(f"[linux-keyboard] cannot type {text!r}: no unicode method available")

    def send_code(self, code: int, extra_mods=()):
        mods = self.held_mod_codes() + [MODIFIER_CODES[m] for m in extra_mods]
        self.backend.tap(code, mods)

    # ------------------------------------------------------------- buffer --
    def set_context(self, text_before, password=False, terminal=False):
        """Called when focus moves to an editable field."""
        self.password = password
        self.terminal = terminal
        if text_before is None:
            self.buffer, self.context_known = "", False
        else:
            self.buffer, self.context_known = text_before[-200:], True
        self._last_autocorrect = None
        self._last_was_space = False
        self.update_autocap()
        self.update_suggestions()
        self.notify()

    def reset_context(self, known=False):
        self.buffer = ""
        self.context_known = known
        self._last_autocorrect = None
        self._last_was_space = False
        self.update_suggestions()

    def current_word(self) -> str:
        m = WORD_CHARS.search(self.buffer)
        return m.group(0) if m else ""

    def update_autocap(self):
        if self.mods["shift"] in (ONESHOT, LOCKED):
            return
        want = (self.cfg.get("auto_capitalization") and self.context_known and not self.password
                and not self.terminal and self.page == "main" and bool(SENTENCE_END.search(self.buffer)))
        self.mods["shift"] = AUTO if want else OFF

    def update_suggestions(self):
        if not self.cfg.get("show_suggestions") or self.password or self.terminal:
            self.suggestions = []
            return
        word = self.current_word()
        self.suggestions = self.dictionary().suggest(word) if word else []

    # --------------------------------------------------------- text input --
    def commit_text(self, text: str):
        """Type text produced by character keys, applying corrections."""
        is_sep = len(text) == 1 and not (text.isalnum() or text in "'’-")
        word = self.current_word()
        if text == " " and self._last_was_space and self.cfg.get("double_space_period") \
                and self.context_known and len(self.buffer) >= 2 and self.buffer[-2].isalnum():
            self.backend.tap(KEY["BACKSPACE"])
            self.buffer = self.buffer[:-1]
            self.output(". ")
            self.buffer += ". "
            self._last_was_space = False
            self._after_commit()
            return
        if is_sep and word:
            corrected = None
            if self.cfg.get("auto_correct") and not self.password and not self.terminal \
                    and word != getattr(self, "_reverted_word", None):
                corrected = self.dictionary().correction(word)
            if corrected and corrected != word:
                for _ in word:
                    self.backend.tap(KEY["BACKSPACE"])
                self.output(corrected)
                self.buffer = self.buffer[: -len(word)] + corrected
                self._last_autocorrect = (word, corrected, text)
                if self.learning_allowed():
                    self.dictionary().learn(corrected)
            else:
                self._last_autocorrect = None
                if self.learning_allowed():
                    self.dictionary().learn(word)
        else:
            self._last_autocorrect = None
        self.output(text)
        self.buffer = (self.buffer + text)[-200:]
        self._last_was_space = text == " "
        self._after_commit()

    def _after_commit(self):
        self._gesture_word = None
        if self.mods["shift"] in (ONESHOT, AUTO):
            self.mods["shift"] = OFF
        self.update_autocap()
        self.update_suggestions()
        self.notify()

    def commit_gesture(self, word: str, alternatives=()):
        """Insert a word typed by a gesture (auto space before it, like HeliBoard)."""
        if not word:
            return
        if self.mods["shift"] == LOCKED:
            word = word.upper()
        elif self.shifted():
            word = word[:1].upper() + word[1:]
        if self.buffer and (self.buffer[-1].isalnum() or self.buffer[-1] in ".,!?;:"):
            self.output(" ")
            self.buffer += " "
        self.output(word)
        self.buffer = (self.buffer + word)[-200:]
        self._gesture_word = word
        self._last_autocorrect = None
        self._last_was_space = False
        if self.learning_allowed():
            self.dictionary().learn(word)
        if self.mods["shift"] in (ONESHOT, AUTO):
            self.mods["shift"] = OFF
        # offer the other candidates in the suggestion strip
        alts = [a for a in alternatives if a.lower() != word.lower()]
        self.suggestions = [(a[:1].upper() + a[1:]) if word[:1].isupper() else a for a in alts][:3]
        self.notify()

    def pick_suggestion(self, word: str):
        gw = getattr(self, "_gesture_word", None)
        if gw and self.buffer.endswith(gw):
            # replace the word that was just typed by a gesture
            for _ in gw:
                self.backend.tap(KEY["BACKSPACE"])
            self.buffer = self.buffer[: -len(gw)]
            self._gesture_word = None
            self.output(word)
            self.buffer += word
            if self.learning_allowed():
                self.dictionary().learn(word)
            self._after_commit()
            return
        current = self.current_word()
        if current and word[: len(current)] == current:
            self.output(word[len(current):])
        else:
            for _ in current:
                self.backend.tap(KEY["BACKSPACE"])
            self.output(word)
        self.buffer = self.buffer[: len(self.buffer) - len(current)] + word
        if self.learning_allowed():
            self.dictionary().learn(word)
        if self.cfg.get("space_after_suggestion"):
            self.output(" ")
            self.buffer += " "
            self._last_was_space = True
        self._last_autocorrect = None
        self._after_commit()

    def backspace(self):
        if self.combo_active():
            self.send_code(KEY["BACKSPACE"])
            self.release_oneshots()
            self.reset_context()
            self.notify()
            return
        if self._last_autocorrect and self.buffer.endswith(self._last_autocorrect[1] + self._last_autocorrect[2]):
            original, corrected, sep = self._last_autocorrect
            for _ in range(len(corrected) + len(sep)):
                self.backend.tap(KEY["BACKSPACE"])
            self.output(original)
            self.buffer = self.buffer[: -(len(corrected) + len(sep))] + original
            self._reverted_word = original   # do not re-correct it on the next separator
            self._last_autocorrect = None
        else:
            self.backend.tap(KEY["BACKSPACE"])
            self.buffer = self.buffer[:-1]
            self._last_autocorrect = None
        self._last_was_space = False
        self.update_autocap()
        self.update_suggestions()
        self.notify()

    def delete_words(self, count: int):
        for _ in range(max(0, count)):
            self.backend.tap(KEY["BACKSPACE"], [KEY["LEFTCTRL"]])
        self.reset_context()
        self.notify()

    def move_cursor(self, steps: int):
        code = KEY["RIGHT"] if steps > 0 else KEY["LEFT"]
        mods = [KEY["LEFTSHIFT"]] if self.mods["shift"] in (ONESHOT, LOCKED) else []
        for _ in range(abs(steps)):
            self.backend.tap(code, mods)
        self.reset_context()
        self.notify()

    # ----------------------------------------------------------- key press --
    def press(self, key: Key):
        if key.kind == "char":
            self.press_char(key)
        elif key.kind == "code":
            self.press_code(key.code)
        elif key.kind == "action":
            self.do_action(key.action)

    def press_char(self, key: Key):
        text = key.text or key.label
        if self.combo_active():
            code = key.code
            shift = False
            # The key's own code is its physical position in this language's layout; when
            # another XKB layout is active, route by the letter so Ctrl+A stays Ctrl+A.
            route = self._key_for(text.lower())
            if code is None or (route and self._effective_layout() is not self.lang):
                route = route or us_char_to_key(text.lower())
                if route:
                    code, shift = route
            if code is None:
                self.release_oneshots()
                self.notify()
                return
            self.send_code(code, ["shift"] if shift and self.mods["shift"] == OFF else [])
            self.release_oneshots()
            self.reset_context()
            self.notify()
            return
        if self.shifted() and len(text) == 1:
            text = key.shift_label or text.upper()
        self.commit_text(text)

    def press_code(self, code: int):
        self.send_code(code)
        if code in (KEY["LEFT"], KEY["RIGHT"], KEY["UP"], KEY["DOWN"], KEY["HOME"], KEY["END"],
                    KEY["PAGEUP"], KEY["PAGEDOWN"], KEY["DELETE"], KEY["ESC"]) or self.combo_active():
            self.reset_context()
        elif code == KEY["TAB"]:
            self.reset_context()
        elif code == KEY["SPACE"]:
            self.buffer += " "
        locked_shift = self.mods["shift"] == LOCKED
        self.release_oneshots()
        if not locked_shift:
            self.update_autocap()
        self.update_suggestions()
        self.notify()

    SHORTCUTS = {
        "select_all": ("A", ["ctrl"]), "copy": ("C", ["ctrl"]), "cut": ("X", ["ctrl"]),
        "paste": ("V", ["ctrl"]), "undo": ("Z", ["ctrl"]), "redo": ("Z", ["ctrl", "shift"]),
        "word_left": ("LEFT", ["ctrl"]), "word_right": ("RIGHT", ["ctrl"]),
    }

    def do_action(self, action: str):
        if action.startswith("mod:"):
            self.tap_modifier(action[4:])
            return
        if action == "backspace":
            self.backspace()
        elif action == "space":
            if self.combo_active():
                self.send_code(KEY["SPACE"])
                self.release_oneshots()
                self.notify()
            else:
                self.commit_text(" ")
        elif action == "enter":
            if self.combo_active() or self.mods["shift"] in (ONESHOT, LOCKED):
                self.send_code(KEY["ENTER"])
                self.release_oneshots()
                self.reset_context()
            else:
                word = self.current_word()
                if word and self.learning_allowed():
                    self.dictionary().learn(word)
                self.backend.tap(KEY["ENTER"])
                self.buffer += "\n"
                self._last_was_space = False
                self.update_autocap()
                self.update_suggestions()
            self.notify()
            if self.action_handler:
                self.action_handler("enter_pressed")
        elif action in self.SHORTCUTS:
            name, mods = self.SHORTCUTS[action]
            if action == "word_left" or action == "word_right":
                mods = mods + (["shift"] if self.mods["shift"] in (ONESHOT, LOCKED) else [])
            self.backend.tap(KEY[name], [MODIFIER_CODES[m] for m in mods])
            self.reset_context()
            self.notify()
        elif action == "lang:next":
            self.switch_language(+1)
        elif action == "lang:prev":
            self.switch_language(-1)
        elif action.startswith("lang:"):
            self.set_language(action[5:])
        elif action.startswith("page:"):
            self.set_page(action[5:])
        elif self.action_handler:
            self.action_handler(action)

    def set_page(self, page: str):
        self.page = page
        if page != "main" and self.mods["shift"] == AUTO:
            self.mods["shift"] = OFF
        self.update_autocap()
        self.notify()

    # ----------------------------------------------------------- language --
    def switch_language(self, step: int):
        ids = self.enabled_languages()
        idx = ids.index(self.lang_id) if self.lang_id in ids else 0
        self.set_language(ids[(idx + step) % len(ids)])

    def set_language(self, lang_id: str):
        if lang_id not in self.languages:
            return
        self.lang_id = lang_id
        self.cfg.set("current_language", lang_id)
        self.sync_layout()
        if self.page != "main":
            self.page = "main"
        self.update_autocap()
        self.update_suggestions()
        self.notify()

    def sync_layout(self):
        if self.cfg.get("sync_system_layout") and self.layout_switcher:
            try:
                if self.layout_switcher(self.lang):
                    self.system_layout = self.lang.xkb
            except Exception as exc:  # noqa: BLE001
                print(f"[linux-keyboard] layout sync failed: {exc}")
