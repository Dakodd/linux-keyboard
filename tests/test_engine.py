"""Engine behaviour: modifiers, routing, corrections, languages."""
from linux_keyboard.engine import AUTO, LOCKED, OFF, ONESHOT
from linux_keyboard.keycodes import KEY
from linux_keyboard.layouts import action_key, char_key, code_key

SHIFT, CTRL, META, ALT = KEY["LEFTSHIFT"], KEY["LEFTCTRL"], KEY["LEFTMETA"], KEY["LEFTALT"]


def taps(engine):
    """Collapse (code, down) events into readable strings like 'ctrl+a'."""
    names = {v: k.lower() for k, v in KEY.items()}
    names.update({SHIFT: "shift", CTRL: "ctrl", META: "meta", ALT: "alt", KEY["RIGHTALT"]: "altgr"})
    out, held = [], []
    for code, down in engine.backend.events:
        if code in (SHIFT, CTRL, META, ALT, KEY["RIGHTALT"]):
            if down:
                held.append(names[code])
            else:
                held.remove(names[code])
            continue
        if down:
            out.append("+".join(held + [names[code]]))
    return out


def type_chars(engine, text):
    for ch in text:
        if ch == " ":
            engine.do_action("space")
        else:
            engine.press(char_key(ch, code=None))


def test_plain_typing_uses_keycodes(make_engine):
    e = make_engine(auto_capitalization=False)
    type_chars(e, "hi!")
    assert taps(e) == ["h", "i", "shift+1"]
    assert e.pasted == []


def test_shift_oneshot_and_caps_lock(make_engine, clock):
    e = make_engine(auto_capitalization=False)
    e.tap_modifier("shift")
    assert e.mods["shift"] == ONESHOT
    type_chars(e, "ab")
    assert taps(e) == ["shift+a", "b"]
    assert e.mods["shift"] == OFF
    e.tap_modifier("shift")
    clock.advance(100)
    e.tap_modifier("shift")              # double tap -> caps lock
    assert e.mods["shift"] == LOCKED
    e.backend.events.clear()
    type_chars(e, "cd")
    assert taps(e) == ["shift+c", "shift+d"]
    e.tap_modifier("shift")
    assert e.mods["shift"] == OFF


def test_slow_second_tap_turns_shift_off(make_engine, clock):
    e = make_engine()
    e.tap_modifier("shift")
    clock.advance(1000)
    e.tap_modifier("shift")
    assert e.mods["shift"] == OFF


def test_ctrl_combo_uses_physical_key_in_russian(make_engine):
    e = make_engine(languages=["en", "ru"], current_language="ru")
    e.tap_modifier("ctrl")
    ru_c = next(k for row in e.lang.rows for k in row if k.text == "с")
    e.press(ru_c)                        # Ctrl + С (physical C) = copy
    assert taps(e) == ["ctrl+c"]
    assert e.mods["ctrl"] == OFF


def test_win_and_alt_with_code_keys(make_engine):
    e = make_engine()
    e.tap_modifier("meta")
    e.press(code_key("F1", "F1"))
    e.tap_modifier("alt")
    e.press(code_key("Tab", "TAB"))
    assert taps(e) == ["meta+f1", "alt+tab"]


def test_locked_ctrl_stays(make_engine, clock):
    e = make_engine()
    e.tap_modifier("ctrl")
    clock.advance(50)
    e.tap_modifier("ctrl")
    assert e.mods["ctrl"] == LOCKED
    e.press(char_key("a"))
    e.press(char_key("c"))
    assert taps(e) == ["ctrl+a", "ctrl+c"]


def test_shift_arrow_selects(make_engine):
    e = make_engine()
    e.tap_modifier("shift")
    e.press(code_key("←", "LEFT"))
    assert taps(e) == ["shift+left"]


def test_non_sticky_modifiers_toggle(make_engine):
    e = make_engine(sticky_modifiers=False)
    e.tap_modifier("ctrl")
    assert e.mods["ctrl"] == LOCKED
    e.tap_modifier("ctrl")
    assert e.mods["ctrl"] == OFF


def test_russian_without_system_layout_goes_through_unicode(make_engine):
    e = make_engine(languages=["en", "ru"], current_language="ru", auto_capitalization=False)
    type_chars(e, "да, 1")
    assert e.pasted == ["д", "а"]        # Cyrillic is not on the (assumed) US layout
    assert taps(e) == ["comma", "space", "1"]


def test_russian_with_synced_system_layout_uses_keycodes(make_engine):
    e = make_engine(languages=["en", "ru"], current_language="en", auto_capitalization=False)
    e.layout_switcher = lambda lang: True
    e.do_action("lang:next")
    assert e.lang_id == "ru" and e.system_layout == "ru"
    type_chars(e, "да.")
    assert e.pasted == []
    assert taps(e) == ["l", "f", "slash"]   # д=L, а=F, '.'=SLASH on xkb ru


def test_unicode_mode_forces_paste(make_engine):
    e = make_engine(text_input="unicode", auto_capitalization=False)
    type_chars(e, "ab c")
    assert e.pasted == ["a", "b", "c"]
    e.pasted.clear()
    e.output("xyz")                      # one output call = one paste
    assert e.pasted == ["xyz"]
    assert taps(e) == ["space"]


def test_language_cycles_with_one_key(make_engine):
    e = make_engine(languages=["en", "ru", "de"], current_language="en")
    seen = []
    for _ in range(3):
        e.do_action("lang:next")
        seen.append(e.lang_id)
    assert seen == ["ru", "de", "en"]
    assert e.cfg.get("current_language") == "en"


def test_autocap_and_double_space_period(make_engine):
    e = make_engine()
    e.set_context("")
    assert e.mods["shift"] == AUTO
    type_chars(e, "hi")
    assert e.buffer == "Hi"
    type_chars(e, "  ")
    assert e.buffer == "Hi. "
    assert e.mods["shift"] == AUTO       # new sentence
    assert taps(e)[-4:] == ["space", "backspace", "dot", "space"]


def test_no_autocap_in_unknown_context_or_password(make_engine):
    e = make_engine()
    e.reset_context()
    e.update_autocap()
    assert e.mods["shift"] == OFF
    e.set_context("", password=True)
    assert e.mods["shift"] == OFF


def test_suggestions_and_pick(make_engine):
    e = make_engine(auto_capitalization=False)
    e.set_context("")
    type_chars(e, "keyb")
    assert "keyboard" in e.suggestions
    e.backend.events.clear()
    e.pick_suggestion("keyboard")
    assert e.buffer == "keyboard "
    assert taps(e) == list("oard") + ["space"]


def test_learning_and_incognito(make_engine):
    e = make_engine(auto_capitalization=False)
    e.set_context("")
    type_chars(e, "zorblax ")
    assert e.dictionary().user.get("zorblax") == 1
    e.cfg.set("incognito", True, save=False)
    type_chars(e, "quuxer ")
    assert "quuxer" not in e.dictionary().user


def test_autocorrect_and_revert_with_backspace(make_engine):
    e = make_engine(auto_correct=True, auto_capitalization=False, learn_words=False)
    e.set_context("")
    type_chars(e, "keybaord ")
    assert e.buffer == "keyboard "
    e.backspace()                         # revert auto-correction
    assert e.buffer == "keybaord"


def test_actions_shortcuts(make_engine):
    e = make_engine()
    for a in ("select_all", "copy", "cut", "paste", "undo", "redo", "word_left"):
        e.do_action(a)
    assert taps(e) == ["ctrl+a", "ctrl+c", "ctrl+x", "ctrl+v", "ctrl+z", "ctrl+shift+z", "ctrl+left"]


def test_swipe_helpers(make_engine):
    e = make_engine()
    e.move_cursor(-2)
    e.delete_words(2)
    assert taps(e) == ["left", "left", "ctrl+backspace", "ctrl+backspace"]


def test_gui_actions_forwarded(make_engine):
    e = make_engine()
    got = []
    e.action_handler = got.append
    e.press(action_key("x", "panel:emoji"))
    e.do_action("enter")
    assert got == ["panel:emoji", "enter_pressed"]


def test_terminal_disables_suggestions(make_engine):
    e = make_engine()
    e.set_context(None, terminal=True)
    type_chars(e, "keyb")
    assert e.suggestions == []


def _french(make_engine, **kw):
    e = make_engine(languages=["en", "fr"], current_language="fr", auto_capitalization=False, **kw)
    e.system_layout = "fr"
    return e


def test_french_shifted_accented_capitals_are_pasted_not_digits(make_engine):
    e = _french(make_engine)
    for ch in "ÉÈÇÀ":
        assert e.lang.key_for_char(ch) is None   # Shift + the digit key types the digit
    e.tap_modifier("shift")
    e.press(char_key("é", code=None))
    assert "shift+2" not in taps(e)
    assert e.pasted == ["É"]
    e.pasted.clear()
    e.backend.events.clear()
    e.press(char_key("é", code=None))            # lowercase still uses the key
    assert taps(e) == ["2"] and e.pasted == []


def test_russian_shift_derived_capitals_still_mapped(make_engine):
    from linux_keyboard.layouts import load_languages
    ru = load_languages()["ru"]
    assert ru.key_for_char("Ъ") == (KEY["RIGHTBRACE"], True)


def test_shift_tap_cancels_autocap(make_engine):
    e = make_engine()
    e.set_context("")
    assert e.mods["shift"] == AUTO
    e.tap_modifier("shift")
    assert e.mods["shift"] == OFF
    type_chars(e, "a")
    assert taps(e) == ["a"]
    e.tap_modifier("shift")
    assert e.mods["shift"] == ONESHOT


def test_ctrl_combo_follows_active_layout_when_it_differs(make_engine):
    e = make_engine(languages=["en", "fr"], current_language="fr")
    e.system_layout = "us"                        # KDE has no fr layout / sync off
    fr_a = next(k for row in e.lang.rows for k in row if k.text == "a")
    e.tap_modifier("ctrl")
    e.press(fr_a)
    assert taps(e) == ["ctrl+a"]                  # not ctrl+q (physical AZERTY position)
    e.backend.events.clear()
    e.system_layout = "fr"
    e.tap_modifier("ctrl")
    e.press(fr_a)
    assert taps(e) == ["ctrl+q"]                  # AZERTY active: physical key is right


def test_reverted_autocorrect_is_not_corrected_again(make_engine):
    e = make_engine(auto_correct=True, auto_capitalization=False, learn_words=False)
    e.set_context("")
    type_chars(e, "keybaord ")
    assert e.buffer == "keyboard "
    e.backspace()
    assert e.buffer == "keybaord"
    type_chars(e, " ")
    assert e.buffer == "keybaord "


def test_french_punctuation_uses_keycodes(make_engine):
    e = _french(make_engine)
    type_chars(e, "a.b-c'd?")
    assert e.pasted == []
    assert taps(e) == ["q", "shift+comma", "b", "6", "c", "4", "d", "shift+m"]
