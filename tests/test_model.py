"""Layouts, dictionary, config, keycodes and backend packing."""
import json
import struct

import pytest

from linux_keyboard import backends
from linux_keyboard.config import DEFAULTS, THEMES, Config
from linux_keyboard.dictionary import Dictionary
from linux_keyboard.keycodes import KEY, us_char_to_key
from linux_keyboard.layouts import PAGES, build_page, load_languages, parse_language


def test_all_builtin_layouts_load():
    langs = load_languages()
    assert {"en", "ru", "uk", "de", "fr"} <= set(langs)
    ru = langs["ru"]
    assert ru.key_for_char("й") == (KEY["Q"], False)
    assert ru.key_for_char("Ю") == (KEY["DOT"], True)
    assert ru.key_for_char("ъ") == (KEY["RIGHTBRACE"], False)
    assert langs["de"].key_for_char("z") == (KEY["Y"], False)     # QWERTZ
    assert langs["fr"].key_for_char("1") == (KEY["1"], True)      # AZERTY digits need shift


@pytest.mark.parametrize("page", sorted(PAGES))
@pytest.mark.parametrize("lang", ["en", "ru", "uk", "de", "fr"])
def test_every_page_builds(page, lang):
    cfg = Config.__new__(Config)
    cfg.data = dict(DEFAULTS)
    rows = build_page(page, cfg, load_languages()[lang])
    assert rows and all(rows)
    for row in rows:
        for k in row:
            assert k.kind in ("char", "code", "action")
            if k.kind == "code":
                assert k.code is not None, k.label


def test_functional_keys_present():
    cfg = Config.__new__(Config)
    cfg.data = dict(DEFAULTS)
    main = build_page("main", cfg, load_languages()["en"])
    actions = {k.action for r in main for k in r} | {k.label for r in main for k in r}
    for needed in ("mod:shift", "mod:ctrl", "mod:meta", "mod:alt", "lang:next", "page:fn", "←", "→", "↑", "↓"):
        assert needed in actions
    fn = build_page("fn", cfg, load_languages()["en"])
    assert [f"F{i}" for i in range(1, 13)] == [k.label for r in fn for k in r if k.label.startswith("F")
                                              and k.label[1:].isdigit()]


def test_custom_layout_from_user_dir(tmp_path):
    d = tmp_path / "layouts"
    d.mkdir()
    (d / "test.json").write_text(json.dumps({"id": "xx", "name": "Test", "xkb": "us",
                                             "rows": [["a", {"label": "ß", "code": "S", "popups": "x y"}]]}))
    langs = load_languages([d])
    assert langs["xx"].rows[0][1].code == KEY["S"]
    assert [p.text for p in langs["xx"].rows[0][1].popups] == ["x", "y"]


def test_parse_language_popups():
    lang = parse_language({"id": "t", "rows": [["e"]], "popups": {"e": "è é"}})
    assert [p.text for p in lang.rows[0][0].popups] == ["è", "é"]


def test_us_mapping():
    assert us_char_to_key("A") == (KEY["A"], True)
    assert us_char_to_key("?") == (KEY["SLASH"], True)
    assert us_char_to_key("й") is None


def test_dictionary(tmp_path):
    d = Dictionary("en", user_dir=tmp_path)
    assert d.suggest("hel")[0] == "hello"
    assert d.suggest("Hel")[0] == "Hello"
    assert d.correction("helo") == "hello"
    d.learn("frobnicate")
    assert Dictionary("en", user_dir=tmp_path).suggest("frob")[0] == "frobnicate"
    d.forget("frobnicate")
    assert Dictionary("en", user_dir=tmp_path).suggest("frob") == ["from"]


def test_config_roundtrip(tmp_path):
    p = tmp_path / "s.json"
    c = Config(p)
    seen = []
    c.on_change(lambda k, v: seen.append(k))
    c.set("theme", "light")
    assert Config(p).get("theme") == "light"
    assert seen == ["theme"]
    p.write_text("{broken")
    assert Config(p).get("theme") == DEFAULTS["theme"]
    for name in THEMES:
        c.set("theme", name)
        assert set(c.colors()) == {"background", "key", "functional", "text", "accent"}


def test_uinput_struct_sizes():
    # struct uinput_setup is 92 bytes -> matches the encoded ioctl number
    assert struct.calcsize("HHHH80sI") == 92 == (backends.UI_DEV_SETUP >> 16) & 0x3FFF
    assert backends._EVENT.size == 24      # struct input_event on 64-bit


def test_create_backend_falls_back_to_dummy(monkeypatch):
    monkeypatch.setattr(backends.UInputBackend, "available", staticmethod(lambda: False))
    monkeypatch.delenv("DISPLAY", raising=False)
    msgs = []
    b = backends.create_backend("auto", log=msgs.append)
    assert isinstance(b, backends.DummyBackend)
    assert "no input backend" in msgs[-1]


def test_config_saves_only_changes_and_migrates(tmp_path):
    p = tmp_path / "s.json"
    old = dict(DEFAULTS)              # a 1.0.0 file: every key written, old defaults included
    old["reserve_space"] = False
    old["theme"] = "light"
    p.write_text(json.dumps(old))
    c = Config(p)
    assert c.get("reserve_space") is True          # old default replaced by the new one
    assert c.get("theme") == "light"               # real user choice kept
    stored = json.loads(p.read_text())
    assert stored == {"theme": "light", "_version": Config.VERSION}
    c.set("reserve_space", False)                  # explicit choice after upgrade is kept
    assert Config(p).get("reserve_space") is False


def test_config_migrates_launcher_bubble(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"_version": 2, "launcher_bubble": False, "theme": "black"}))
    c = Config(p)
    assert c.get("launcher_bubble") == "auto" and c.get("theme") == "black"
