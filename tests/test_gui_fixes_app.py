"""Regression tests for window/app fixes (animation, KWin caption, hide, cleanup, autostart)."""
import types

import pytest
from PyQt6.QtTest import QTest


@pytest.fixture
def app(qtbot, qapp):
    from linux_keyboard.app import KeyboardApp
    args = types.SimpleNamespace(backend="dummy", show=True, config=None, command="run")
    a = KeyboardApp(qapp, args)
    a.cfg.set("auto_show", False)
    a.cfg.set("auto_hide", False)
    yield a
    a.cleanup()
    a.window.close()
    a.window.deleteLater()


@pytest.mark.parametrize("mode", ["dock", "float"])
def test_show_animation_survives_event_loop(app, mode):
    app.cfg.set("mode", mode)
    app.cfg.set("animations", False)
    app.hide()
    assert not app.window.isVisible()
    app.cfg.set("animations", True)
    app.cfg.set("animation_ms", 400)
    app.show()
    QTest.qWait(50)                     # the deferred place() of showEvent would run here
    assert app.window.animating()
    QTest.qWait(600)
    assert not app.window.animating()
    assert app.window.isVisible()


def test_launcher_bubble_caption_not_taken_for_keyboard():
    from linux_keyboard.window import LauncherBubble
    from linux_keyboard.config import Config
    import pathlib
    import tempfile
    b = LauncherBubble(Config(pathlib.Path(tempfile.mkdtemp()) / "s.json"))
    try:
        assert b.windowTitle()
        assert not b.windowTitle().startswith("Linux Keyboard")   # MARK in kwin_reserve.js
    finally:
        b.deleteLater()


def test_hide_works_after_place_interrupts_hide_animation(app):
    app.cfg.set("animations", True)
    app.cfg.set("animation_ms", 300)
    app.cfg.set("mode", "dock")
    app.show()
    QTest.qWait(500)
    app.hide()
    assert app._hiding and app.window.animating()
    app.set_mode("float")               # place() stops the hide animation without finished()
    assert app.window.isVisible() and not app.window.animating()
    app.hide()
    QTest.qWait(600)
    assert not app.window.isVisible()
    assert not app._hiding


def test_cleanup_hides_window_before_kwin_unload(app):
    app.cfg.set("animations", False)
    app.show()
    assert app.window.isVisible()
    seen = []
    app.kwin = types.SimpleNamespace(loaded=True, error=None,
                                     unload=lambda: seen.append(app.window.isVisible()))
    app.cleanup()
    assert seen == [False]
    app.kwin = None


def test_autostart_exec_works_without_launcher_on_path(app, monkeypatch):
    import shutil
    from linux_keyboard.app import autostart_file
    monkeypatch.setattr(shutil, "which", lambda name: None)
    app.cfg.set("autostart", True)
    text = autostart_file().read_text()
    exec_line = next(l for l in text.splitlines() if l.startswith("Exec="))
    assert "PYTHONPATH=" in exec_line and "-m linux_keyboard" in exec_line


def test_autostart_uses_installed_launcher(tmp_path, monkeypatch):
    import linux_keyboard.app as appmod
    prefix = tmp_path / "prefix"
    pkg = prefix / "lib" / "linux-keyboard" / "linux_keyboard"
    pkg.mkdir(parents=True)
    (pkg / "app.py").write_text("")
    (prefix / "bin").mkdir()
    (prefix / "bin" / "linux-keyboard").write_text("#!/bin/sh\n")
    monkeypatch.setattr(appmod, "__file__", str(pkg / "app.py"))
    appmod.set_autostart(True)
    assert f"Exec={prefix / 'bin' / 'linux-keyboard'}\n" in appmod.autostart_file().read_text()


def test_restore_defaults_removes_autostart_file(app):
    from linux_keyboard.app import autostart_file
    app.cfg.set("autostart", True)
    assert autostart_file().exists()
    app.cfg.reset()
    assert not autostart_file().exists()
