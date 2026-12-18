"""Gesture typing, KWin reserve script logic, auto show/hide, toolbar."""
import json
import types

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest

from linux_keyboard.gesture import GestureDecoder, resample

QWERTY = ["qwertyuiop", "asdfghjkl", "zxcvbnm"]


def qwerty_centers(kw=40.0):
    centers = {}
    for r, row in enumerate(QWERTY):
        off = r * kw * 0.5
        for c, ch in enumerate(row):
            centers[ch] = (off + c * kw + kw / 2, r * kw + kw / 2)
    return centers


def path_for(word, centers, steps=6, jitter=4.0):
    import random
    rnd = random.Random(1)
    pts = []
    keys = [centers[c] for c in word]
    for (x1, y1), (x2, y2) in zip(keys, keys[1:]):
        for i in range(steps):
            t = i / steps
            pts.append((x1 + (x2 - x1) * t + rnd.uniform(-jitter, jitter),
                        y1 + (y2 - y1) * t + rnd.uniform(-jitter, jitter)))
    pts.append(keys[-1])
    return pts


def test_resample_length():
    pts = resample([(0, 0), (10, 0), (10, 10)], 21)
    assert len(pts) == 21 and pts[0] == (0, 0) and pts[-1] == (10, 10)


@pytest.mark.parametrize("word", ["hello", "world", "keyboard", "thanks", "linux", "please"])
def test_gesture_decoder_finds_word(word):
    centers = qwerty_centers()
    dec = GestureDecoder(centers, 40.0)
    from linux_keyboard.dictionary import Dictionary
    import tempfile
    from pathlib import Path
    d = Dictionary("en", user_dir=Path(tempfile.mkdtemp()))
    words = d.all_words()
    assert word in words
    out = dec.decode(path_for(word, centers), words, freq=d.score)
    assert out and out[0] == word, out


def test_gesture_requires_movement():
    dec = GestureDecoder(qwerty_centers(), 40.0)
    assert dec.decode([(10, 10), (12, 11)], ["hello"]) == []


# ------------------------------------------------------------- GUI parts --
@pytest.fixture
def app(qtbot, qapp):
    from linux_keyboard.app import KeyboardApp
    a = KeyboardApp(qapp, types.SimpleNamespace(backend="dummy", show=True, config=None, command="run"))
    a.cfg.set("animations", False)
    a.cfg.set("auto_show", False)
    a.cfg.set("auto_hide", False)
    a.window.setFixedSize(900, 320)
    a.window.view.resize(900, 260)
    a.window.view._layout()
    yield a
    a.cleanup()
    a.window.close()
    a.window.deleteLater()


def center_of(app, label):
    for rect, key in app.window.view.rects:
        if key.label == label:
            return QPoint(int(rect.center().x()), int(rect.center().y()))
    raise KeyError(label)


def test_gesture_in_view_types_word(app):
    app.cfg.set("auto_capitalization", False)
    view = app.window.view
    pts = [center_of(app, ch) for ch in "hello"]
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=pts[0])
    for a, b in zip(pts, pts[1:]):
        for i in range(1, 7):
            QTest.mouseMove(view, a + (b - a) * i / 6)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=pts[-1])
    assert app.engine.buffer.endswith("hello")
    # the next gesture gets an automatic space before it
    pts = [center_of(app, ch) for ch in "world"]
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=pts[0])
    for a, b in zip(pts, pts[1:]):
        for i in range(1, 7):
            QTest.mouseMove(view, a + (b - a) * i / 6)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=pts[-1])
    assert app.engine.buffer.endswith("hello world")


def test_gesture_alternative_replaces_word(app):
    app.cfg.set("auto_capitalization", False)
    app.engine.commit_gesture("tank", ["thanks", "thank"])
    assert app.engine.suggestions[:2] == ["thanks", "thank"]
    app.engine.pick_suggestion("thanks")
    assert app.engine.buffer.endswith("thanks")
    assert not app.engine.buffer.endswith("tankthanks")


def test_tap_is_not_a_gesture(app):
    app.cfg.set("auto_capitalization", False)
    QTest.mouseClick(app.window.view, Qt.MouseButton.LeftButton, pos=center_of(app, "q"))
    assert app.engine.buffer == "q"


def test_toolbar_mode_switch_and_long_press(app, qtbot):
    tb = app.window.toolbar
    assert tb.mode_btn.isVisible() or not app.window.isVisible()
    tb.mode_btn.click()
    assert app.cfg.get("mode") == "float" and tb.mode_btn.isChecked()
    tb.mode_btn.click()
    assert app.cfg.get("mode") == "dock" and not tb.mode_btn.isChecked()
    QTest.mousePress(tb.mode_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: app.settings_dialog is not None, timeout=2000)
    QTest.mouseRelease(tb.mode_btn, Qt.MouseButton.LeftButton)
    assert app.cfg.get("mode") == "dock"           # long press did not toggle
    assert app.settings_dialog.nav.currentRow() == app.settings_dialog.TABS.index("window")
    app.settings_dialog.close()


def test_toolbar_settings(app):
    app.open_settings("toolbar")
    dlg = app.settings_dialog
    dlg.tb_list.setCurrentRow(1)
    dlg._move_toolbar(-1)
    assert app.cfg.get("toolbar_keys")[:2] == ["clipboard", "settings"]
    app.cfg.set("toolbar_mode_button", False)
    assert not app.window.toolbar.mode_btn.isVisibleTo(app.window)
    app.cfg.set("toolbar_height", 1.5)
    assert app.window.toolbar.height() == 51
    dlg._reset_toolbar()
    assert app.cfg.get("toolbar_keys")[0] == "settings"
    dlg.close()


def test_auto_hide_manual_with_grace(app, qtbot):
    app.cfg.set("auto_hide", True)
    app.cfg.set("auto_hide_delay", 30)
    app.hide()
    app.show(manual=True)
    app._on_focus_event({"editable": False})          # click on the widget/panel that opened it
    qtbot.wait(100)
    assert app.visible()
    app._shown_at -= 5
    app._on_focus_event({"editable": False})
    qtbot.waitUntil(lambda: not app.visible(), timeout=2000)
    app.cfg.set("auto_hide_manual", False)
    app.show(manual=True)
    app._shown_at -= 5
    app._on_focus_event({"editable": False})
    qtbot.wait(100)
    assert app.visible()


def test_caret_event_shows_again(app):
    app.cfg.set("auto_show", True)
    app.hide()
    app._last_activity = 0
    app._on_caret_event({"event": "caret", "editable": True})
    assert app.visible() and app.shown_by == "auto"
    app.hide()
    app._note_activity()                                # our own typing moves the caret
    app._on_caret_event({"event": "caret", "editable": True})
    assert not app.visible()


def test_slide_animation(app, qtbot):
    app.cfg.set("animations", True)
    app.cfg.set("animation_ms", 60)
    app.hide()
    qtbot.waitUntil(lambda: not app.window.isVisible(), timeout=2000)
    app.show()
    target = app.window.target_rect()
    assert app.window.animating()
    qtbot.waitUntil(lambda: not app.window.animating(), timeout=2000)
    assert app.window.geometry().topLeft() == target.topLeft()
    app.hide()
    assert not app.visible()                           # reported hidden while sliding out
    qtbot.waitUntil(lambda: not app.window.isVisible(), timeout=2000)


# ------------------------------------------------------ KWin script logic --
KWIN_MOCK = r"""
function Signal() { this.slots = []; }
Signal.prototype.connect = function (f) { this.slots.push(f); };
Signal.prototype.emit = function (a) { this.slots.forEach(function (f) { f(a); }); };
function Win(caption, x, y, w, h) {
  this.caption = caption; this._g = {x: x, y: y, width: w, height: h};
  this.normalWindow = caption.indexOf("Linux Keyboard") !== 0; this.minimized = false;
  this.fullScreen = false; this.moveable = true; this.output = {name: "eDP-1"};   // a new wrapper per window
  this.internalId = caption; this.frameGeometryChanged = new Signal(); this.captionChanged = new Signal();
}
Object.defineProperty(Win.prototype, "frameGeometry", {
  get: function () { return this._g; },
  set: function (g) { this._g = {x: g.x, y: g.y, width: g.width, height: g.height}; this.frameGeometryChanged.emit(); }
});
var KWin = {MaximizeArea: 2};
var reports = [];
function callDBus(service, path, iface, method, msg) { reports.push(service + " " + method + " " + msg); }
var windows = [];
var workspace = {
  windowAdded: new Signal(), windowRemoved: new Signal(), currentDesktop: 1,
  windowList: function () { return windows; },
  clientArea: function () { return {x: 0, y: 0, width: 1000, height: 760}; }
};
var editor = new Win("Editor", 100, 300, 600, 400);     // bottom at 700
var top = new Win("Small", 50, 20, 300, 200);           // never covered
windows.push(editor, top);
"""


def test_kwin_script_moves_and_restores_windows():
    from PyQt6.QtQml import QJSEngine
    from linux_keyboard.kwin import SCRIPT
    eng = QJSEngine()
    for code in (KWIN_MOCK, SCRIPT.read_text()):
        r = eng.evaluate(code)
        assert not r.isError(), r.toString()

    def ev(code):
        r = eng.evaluate(code)
        assert not r.isError(), r.toString()
        return r.toVariant()

    # keyboard appears below the screen and slides up to y=480 (height 280)
    ev('var kb = new Win("Linux Keyboard [dock]", 0, 760, 1000, 280); windows.push(kb); workspace.windowAdded.emit(kb);')
    assert ev("JSON.stringify(editor.frameGeometry)") == json.dumps({"x": 100, "y": 300, "width": 600, "height": 400}, separators=(",", ":"))
    ev("kb.frameGeometry = {x: 0, y: 600, width: 1000, height: 280};")    # halfway
    assert ev("editor.frameGeometry.y") == 200
    ev("kb.frameGeometry = {x: 0, y: 480, width: 1000, height: 280};")    # fully shown
    assert ev("editor.frameGeometry.y + editor.frameGeometry.height") == 480
    assert ev("editor.frameGeometry.height") == 400                        # moved, not shrunk
    assert ev("JSON.stringify(top.frameGeometry)").startswith('{"x":50,"y":20')
    # keyboard hidden -> original geometry back
    ev("windows.pop(); workspace.windowRemoved.emit(kb);")
    assert ev("editor.frameGeometry.y") == 300 and ev("editor.frameGeometry.height") == 400
    reports = ev("reports")
    assert reports[0] == "io.github.LinuxKeyboard report script running"
    assert "io.github.LinuxKeyboard report keyboard top 480, windows moved: 1" in reports
    assert reports[-1].endswith("keyboard hidden, windows restored")


def test_kwin_script_reports_errors():
    from PyQt6.QtQml import QJSEngine
    from linux_keyboard.kwin import SCRIPT
    eng = QJSEngine()
    eng.evaluate(KWIN_MOCK + "workspace.clientArea = function () { throw new Error('boom'); };")
    eng.evaluate(SCRIPT.read_text())
    eng.evaluate('var kb = new Win("Linux Keyboard [dock]", 0, 480, 1000, 280); windows.push(kb); workspace.windowAdded.emit(kb);')
    assert any("error: Error: boom" in r for r in eng.evaluate("reports").toVariant())


def test_kwin_script_ignores_floating_and_user_moves():
    from PyQt6.QtQml import QJSEngine
    from linux_keyboard.kwin import SCRIPT
    eng = QJSEngine()
    eng.evaluate(KWIN_MOCK)
    eng.evaluate(SCRIPT.read_text())
    ev = lambda c: eng.evaluate(c).toVariant()   # noqa: E731
    ev('var kb = new Win("Linux Keyboard", 0, 480, 1000, 280); windows.push(kb); workspace.windowAdded.emit(kb);')
    assert ev("editor.frameGeometry.y") == 300          # floating keyboard: nothing moves
    ev('kb.caption = "Linux Keyboard [dock]"; kb.captionChanged.emit();')
    assert ev("editor.frameGeometry.y") == 80
    ev("editor.frameGeometry = {x: 10, y: 10, width: 300, height: 300};")   # user moves it
    ev("windows.pop(); workspace.windowRemoved.emit(kb);")
    assert ev("editor.frameGeometry.x") == 10            # left where the user put it


def test_gesture_live_preview(app):
    app.cfg.set("auto_capitalization", False)
    view = app.window.view
    pts = [center_of(app, ch) for ch in "hello"]
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=pts[0])
    for a, b in zip(pts, pts[1:]):
        for i in range(1, 7):
            QTest.mouseMove(view, a + (b - a) * i / 6)
    view._update_gesture_preview(force=True)
    assert view.gesture_word == "hello"
    assert view.preview.isVisible() and view.preview.items == ["hello"]
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=pts[-1])
    assert not view.preview.isVisible()
    assert app.engine.buffer.endswith("hello")


def test_drag_handle_and_grip_sizes(app):
    app.set_mode("float")
    app.cfg.set("drag_handle_size", 2.0)
    assert app.window.toolbar.handle.width() == int(34 * 1.6 * 2.0)
    app.cfg.set("resize_grip_size", 48)
    assert app.window.grip.width() == 48 and app.window.grip_row.height() == 48
    app.cfg.set("toolbar_height", 1.5)
    assert app.window.toolbar.handle.width() == int(51 * 1.6 * 2.0)


# --------------------------------------------------- click / tap detection --
def _bits(*codes):
    b = bytearray(96)
    for c in codes:
        b[c // 8] |= 1 << (c % 8)
    return bytes(b)


def test_pointer_device_classification():
    from linux_keyboard import pointer_monitor as pm
    assert pm.is_pointer(_bits(pm.BTN_LEFT))                    # mouse
    assert pm.is_pointer(_bits(pm.BTN_TOUCH))                   # touchscreen
    assert not pm.is_pointer(_bits(pm.KEY_A, pm.KEY_SPACE))     # keyboard
    assert not pm.is_pointer(_bits(pm.BTN_LEFT, pm.KEY_A))      # keyboard with a pointing stick: never read


def test_pointer_monitor_emits_press(qtbot):
    import os
    import struct
    from linux_keyboard.pointer_monitor import BTN_LEFT, EV_KEY, PointerMonitor
    r, w = os.pipe()
    os.set_blocking(r, False)
    mon = PointerMonitor()
    mon.add_fd("fake", r)
    ev = struct.Struct("llHHi")
    with qtbot.waitSignal(mon.pressed, timeout=2000):
        os.write(w, ev.pack(0, 0, 2, 0, 5) + ev.pack(0, 0, EV_KEY, BTN_LEFT, 1) + ev.pack(0, 0, 0, 0, 0))
    os.write(w, ev.pack(0, 0, EV_KEY, BTN_LEFT, 0))             # release: no signal
    with qtbot.assertNotEmitted(mon.pressed, wait=200):
        pass
    mon.stop()
    os.close(w)


def test_click_into_focused_field_shows_keyboard(app, qtbot):
    app.cfg.set("auto_show", True)
    app.cfg.set("show_on_click", True)
    app._on_focus_event({"event": "focus", "editable": True, "before": ""})
    app.hide()                                      # user hid it manually
    app._manual_hide_at -= 5
    app._on_pointer_press()                         # later: click into the same field
    qtbot.waitUntil(lambda: app.visible(), timeout=2000)
    assert app.shown_by == "auto"


def test_click_that_hides_does_not_reopen(app, qtbot):
    app.cfg.set("auto_show", True)
    app._on_focus_event({"event": "focus", "editable": True, "before": ""})
    app.hide()
    app._manual_hide_at -= 5
    app._on_pointer_press()                         # the press of a tray / widget click ...
    app.hide()                                      # ... that hides the keyboard right after
    qtbot.wait(400)
    assert not app.visible()


def test_click_without_text_focus_does_nothing(app, qtbot):
    app.cfg.set("auto_show", True)
    app._on_focus_event({"event": "focus", "editable": False})
    app.hide()
    app._manual_hide_at -= 5
    app._on_pointer_press()
    qtbot.wait(400)
    assert not app.visible()


def test_gesture_trail_paints(app):
    view = app.window.view
    view.swipe_mode = "gesture"
    view.gesture_points = [(10.0, 10.0, 0.0), (60.0, 40.0, 0.05), (120.0, 20.0, 0.1)]
    view.grab()                      # forces paintEvent with the trail
    view.swipe_mode = None


# ----------------------------------------------------- dwell (pause) timing --
def timed_line(points, pauses, speed=600.0, dt=0.012):
    """Straight segments between points; ``pauses`` = {index: seconds} rest at that point."""
    out, t = [], 0.0
    for idx, ((x1, y1), (x2, y2)) in enumerate(zip(points, points[1:])):
        if idx in pauses:
            for _ in range(int(pauses[idx] / dt)):
                out.append((x1 + 0.5, y1 - 0.5, t))
                t += dt
        steps = max(2, int(math.dist((x1, y1), (x2, y2)) / speed / dt))
        for i in range(steps):
            out.append((x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps, t))
            t += dt
    out.append((points[-1][0], points[-1][1], t))
    return out


import math  # noqa: E402


def test_pause_decides_between_same_shape_words():
    c = qwerty_centers()
    dec = GestureDecoder(c, 40.0)
    words = ["tip", "top", "tup", "typ"]
    on_o = timed_line([c["t"], c["o"], c["p"]], {1: 0.25})     # straight t→p, rest on O
    on_i = timed_line([c["t"], c["i"], c["p"]], {1: 0.25})     # straight t→p, rest on I
    assert dec.decode(on_o, words)[0] == "top"
    assert dec.decode(on_i, words)[0] == "tip"


def test_pause_does_not_override_shape_for_clear_paths():
    c = qwerty_centers()
    dec = GestureDecoder(c, 40.0)
    # "hello" drawn quickly without pauses still decodes by shape
    fast = timed_line([c[ch] for ch in "helo"], {})
    assert dec.decode(fast, ["hello", "help", "hero", "halo"])[0] == "hello"


def test_unknown_word_letters_come_from_pauses():
    c = qwerty_centers()
    dec = GestureDecoder(c, 40.0)
    path = timed_line([c["q"], c["e"], c["p"]], {1: 0.3})       # passes w, r, t, y, u, i, o
    assert dec.letters(path) == "qep"


def test_long_pause_on_double_letter():
    c = qwerty_centers()
    dec = GestureDecoder(c, 40.0)
    words = ["helo", "hello"]
    long_l = timed_line([c[ch] for ch in "helo"], {2: 0.45})
    assert dec.decode(long_l, words)[0] == "hello"


# --------------------------------------------------- dictionary download --
def test_clean_wordlist():
    from linux_keyboard.downloader import clean_wordlist
    text = "я 500\nне 400\nПривет 300\nпривет 5\n123 900\nx 50\nкое-что 30\nбу! 20\nбред\n"
    assert clean_wordlist(text, "ru") == [("я", 500), ("не", 400), ("привет", 305), ("кое-что", 30)]


def test_download_and_use_dictionary(qtbot, tmp_path, monkeypatch):
    """Download pipeline (file:// URL: the sandbox intercepts local HTTP), then the big list is used."""
    from linux_keyboard.config import Config
    from linux_keyboard.dictionary import Dictionary
    from linux_keyboard.downloader import DictionaryDownloader
    src = tmp_path / "src"
    src.mkdir()
    alpha = "абвгдежзиклмнопрстуфхцчшщэюя"
    filler = "\n".join(f"{alpha[i % 28]}{alpha[i // 28]}ка {300 - i}" for i in range(250))
    (src / "ru.txt").write_text("привет 1000\nпривычка 900\nпример 800\n123 5\n" + filler, encoding="utf-8")
    monkeypatch.delenv("LINUX_KEYBOARD_OFFLINE")
    cfg = Config(tmp_path / "s.json")
    cfg.set("dictionary_url", src.as_uri() + "/{lang}.txt")
    dl = DictionaryDownloader(cfg)
    with qtbot.waitSignal(dl.finished, timeout=5000) as sig:
        dl.ensure(["ru"])
    assert sig.args[0] == "ru" and sig.args[1] > 100
    assert "words" in dl.status("ru")
    d = Dictionary("ru", user_dir=tmp_path)
    assert d.downloaded > 100 and d.suggest("прив")[:2] == ["привет", "привычка"]
    assert "123" not in d.words
    with qtbot.waitSignal(dl.failed, timeout=5000):
        dl.ensure(["xx"])
    assert "failed" in dl.status("xx")


def test_offline_env_blocks_download(tmp_path):
    from linux_keyboard.config import Config
    from linux_keyboard.downloader import DictionaryDownloader
    dl = DictionaryDownloader(Config(tmp_path / "s.json"))
    dl.ensure(["ru"])
    assert dl.active == {}
