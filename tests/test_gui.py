"""Widget-level tests (offscreen Qt platform)."""
import json
import socket
import types

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest

from linux_keyboard.keycodes import KEY


@pytest.fixture
def app(qtbot, qapp):
    from linux_keyboard.app import KeyboardApp
    args = types.SimpleNamespace(backend="dummy", show=True, config=None, command="run")
    a = KeyboardApp(qapp, args)
    a.cfg.set("auto_show", False)
    a.cfg.set("auto_hide", False)
    a.window.setFixedSize(900, 320)
    a.window.view.resize(900, 260)
    a.window.view._layout()
    yield a
    a.cleanup()
    a.window.close()
    a.window.deleteLater()


def key_center(app, pred):
    for rect, key in app.window.view.rects:
        if pred(key):
            return QPoint(int(rect.center().x()), int(rect.center().y())), key
    raise AssertionError("key not found")


def click(app, label):
    pos, _ = key_center(app, lambda k: k.label == label or k.action == label)
    QTest.mouseClick(app.window.view, Qt.MouseButton.LeftButton, pos=pos)


def typed_codes(app):
    return [c for c, down in app.backend.events if down]


def test_click_keys_types(app):
    app.cfg.set("auto_capitalization", False)
    for label in ("q", "w", "space"):
        click(app, label)
    assert typed_codes(app) == [KEY["Q"], KEY["W"], KEY["SPACE"]]


def test_shift_click_and_modifier_highlight(app):
    click(app, "mod:shift")
    assert app.engine.mods["shift"] == 1
    click(app, "a")
    assert app.backend.events[:2] == [(KEY["LEFTSHIFT"], True), (KEY["A"], True)]


def test_long_press_popup_selects_alternative(app, qtbot):
    app.cfg.set("long_press_delay", 100)
    app.cfg.set("auto_capitalization", False)
    view = app.window.view
    pos, key = key_center(app, lambda k: k.label == "e")
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: view.popup_open, timeout=2000)
    labels = [k.label for k in view.popup_keys]
    assert labels[0] == "3" and "é" in labels            # number hint first, then accents
    idx = labels.index("é")
    view.popup.selected = idx
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=pos)
    assert app.engine.buffer.endswith("é")


def test_long_press_language_key_lists_languages(app, qtbot):
    app.cfg.set("long_press_delay", 100)
    view = app.window.view
    pos, _ = key_center(app, lambda k: k.action == "lang:next")
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: view.popup_open, timeout=2000)
    assert [k.action for k in view.popup_keys][:2] == ["lang:en", "lang:ru"]
    view.popup.selected = 1
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=pos)
    assert app.engine.lang_id == "ru"


def test_language_key_single_tap_switches(app):
    click(app, "lang:next")
    assert app.engine.lang_id == "ru"
    assert any(k.label == "й" for _, k in app.window.view.rects)
    click(app, "lang:next")
    assert app.engine.lang_id == "en"


def test_space_swipe_moves_cursor(app):
    view = app.window.view
    pos, _ = key_center(app, lambda k: k.action == "space")
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=pos)
    for dx in range(0, -200, -20):
        QTest.mouseMove(view, pos + QPoint(dx, 0))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=pos + QPoint(-200, 0))
    codes = typed_codes(app)
    assert codes and set(codes) == {KEY["LEFT"]}


def test_delete_swipe_deletes_words(app):
    view = app.window.view
    pos, _ = key_center(app, lambda k: k.action == "backspace")
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=pos)
    for dx in range(0, -400, -20):
        QTest.mouseMove(view, pos + QPoint(dx, 0))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=pos + QPoint(-400, 0))
    assert KEY["BACKSPACE"] in typed_codes(app)
    assert (KEY["LEFTCTRL"], True) in app.backend.events


def test_backspace_auto_repeat(app, qtbot):
    app.cfg.set("key_repeat_delay", 100)
    app.cfg.set("key_repeat_interval", 20)
    view = app.window.view
    pos, _ = key_center(app, lambda k: k.action == "backspace")
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: typed_codes(app).count(KEY["BACKSPACE"]) >= 4, timeout=3000)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=pos)


def test_fn_page_and_f_keys(app):
    click(app, "page:fn")
    assert app.engine.page == "fn"
    click(app, "F5")
    click(app, "page:main")
    assert typed_codes(app) == [KEY["F5"]]


def test_toolbar_and_panels(app):
    app.handle_action("panel:emoji")
    assert app.window.stack.currentWidget() is app.window.emoji
    app.window.emoji._pick("👍")
    assert app.engine.buffer.endswith("👍")
    app.handle_action("page:nav")
    assert app.window.stack.currentWidget() is app.window.view and app.engine.page == "nav"
    app.handle_action("toggle_mode")
    assert app.cfg.get("mode") == "float"
    app.handle_action("toggle_mode")
    assert app.cfg.get("mode") == "dock"


def test_clipboard_history(app, qapp):
    qapp.clipboard().setText("first item")
    qapp.processEvents()
    qapp.clipboard().setText("second item")
    qapp.processEvents()
    assert app.clip_history.ordered()[:2] == ["second item", "first item"]
    app.clip_history.toggle_pin("first item")
    assert app.clip_history.ordered()[0] == "first item"


def test_paste_text_sends_ctrl_v_and_restores(app, qapp, qtbot):
    qapp.clipboard().setText("original")
    app.backend.events.clear()
    app.paste_text("ёж")
    assert (KEY["LEFTCTRL"], True) in app.backend.events and (KEY["V"], True) in app.backend.events
    qtbot.waitUntil(lambda: qapp.clipboard().text() == "original", timeout=3000)
    app.backend.events.clear()
    app.paste_text("x", terminal=True, restore=False)
    assert (KEY["LEFTSHIFT"], True) in app.backend.events      # Ctrl+Shift+V in terminals


def test_dock_and_float_geometry(app):
    app.set_mode("dock")
    app.window.setMinimumSize(0, 0)
    app.window.setMaximumSize(16777215, 16777215)
    app.window.place()
    screen = app.window.target_screen().availableGeometry()
    g = app.window.geometry()
    assert g.bottom() == screen.bottom() and g.width() == screen.width()
    app.cfg.set("dock_edge", "top")
    assert app.window.geometry().top() == screen.top()
    app.cfg.set("float_geometry", [10, 20, 500, 220])
    app.set_mode("float")
    assert app.window.geometry().getRect() == (10, 20, 500, 220)


def test_focus_events_auto_show_and_hide(app, qtbot):
    app.hide()
    app.cfg.set("auto_show", True)
    app.cfg.set("auto_hide", True)
    app.cfg.set("auto_hide_delay", 50)
    app._on_focus_event({"event": "focus", "editable": True, "before": "Hello. ", "password": False})
    assert app.window.isVisible() and app.shown_by == "auto"
    assert app.engine.mods["shift"] == 3        # AUTO capitalisation after ". "
    app._on_focus_event({"event": "focus", "editable": False})
    qtbot.waitUntil(lambda: not app.window.isVisible(), timeout=2000)
    # manual show is not auto-hidden
    app.show(manual=True)
    app._on_focus_event({"event": "focus", "editable": False})
    qtbot.wait(150)
    assert app.window.isVisible()


def test_ipc_commands(app, qtbot, tmp_path):
    from linux_keyboard import cli
    import threading
    result = {}

    def worker():
        result["toggle"] = cli.send("toggle")
        result["lang"] = cli.send("lang ru")
        result["bad"] = cli.send("nope")
    t = threading.Thread(target=worker)
    t.start()
    qtbot.waitUntil(lambda: not t.is_alive(), timeout=5000)
    assert result["toggle"]["ok"] and result["toggle"]["visible"] is False
    assert result["lang"]["language"] == "ru"
    assert result["bad"]["ok"] is False


def test_settings_dialog_changes_config(app, qtbot):
    from PyQt6.QtWidgets import QCheckBox, QComboBox
    app.open_settings("appearance")
    dlg = app.settings_dialog
    assert dlg.nav.currentRow() == dlg.TABS.index("appearance")
    dlg.findChild(QCheckBox, "number_row").setChecked(True)
    assert app.cfg.get("number_row") is True
    assert any(k.label == "1" for _, k in app.window.view.rects[:10])
    combo = dlg.findChild(QComboBox, "theme")
    combo.setCurrentIndex(combo.findData("light"))
    assert app.cfg.get("theme") == "light"
    assert app.window.view.colors["background"] == "#e8eaed"
    diag = app.diagnostics()
    assert diag["Input backend"] == "dummy"
    dlg.close()


def test_status_and_press_hook(app):
    app.cfg.set("auto_capitalization", False)
    reply = app.command("press h i")
    assert reply["ok"] and app.engine.buffer == "hi"
    assert app.command("status")["backend"] == "dummy"
    assert json.dumps(app.status())
    socket.socket  # noqa: B018 - imported for the IPC test


def test_autostart_toggle(app, tmp_path):
    from linux_keyboard.app import autostart_file
    app.cfg.set("autostart", True)
    f = autostart_file()
    assert f.exists() and "Exec=" in f.read_text()
    assert str(tmp_path) in str(f)
    app.cfg.set("autostart", False)
    assert not f.exists()
