"""Regression tests: LongPressButton re-press after long press; state reset on keyboard hide."""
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


def test_long_press_then_move_does_not_click(qtbot):
    from linux_keyboard.panels import LongPressButton
    b = LongPressButton("x", delay=50)
    b.setCheckable(True)
    qtbot.addWidget(b)
    b.resize(60, 40)
    b.show()
    events = []
    b.longPressed.connect(lambda: events.append("long"))
    b.clicked.connect(lambda: events.append("clicked"))
    QTest.mousePress(b, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
    qtbot.waitUntil(lambda: "long" in events, timeout=2000)
    QTest.mouseMove(b, QPoint(21, 20))   # finger jitter; QTest sends it with the button held
    QTest.mouseRelease(b, Qt.MouseButton.LeftButton, pos=QPoint(21, 20))
    assert events == ["long"]
    assert not b.isChecked()


def test_hide_stops_key_repeat(app, qtbot):
    app.cfg.set("key_repeat_delay", 100)
    app.cfg.set("key_repeat_interval", 20)
    view = app.window.view
    pos = next(QPoint(int(r.center().x()), int(r.center().y()))
               for r, k in view.rects if k.action == "backspace")
    count = lambda: sum(1 for c, d in app.backend.events if d and c == KEY["BACKSPACE"])
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: count() >= 3, timeout=3000)
    app.window.hide()
    n = count()
    qtbot.wait(300)
    assert count() == n
    assert view.pressed is None
    assert not view.repeat_timer.isActive()
    assert not view._preview_timer.isActive()
