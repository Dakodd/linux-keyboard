"""Regression tests for settings/packaging fixes (launcher_bubble migration, single
drag_handle_size control, install.sh keeping udev-rule markers, PKGBUILD url)."""
import json
import re
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("stored, expected", [(True, "always"), (False, "off")])
def test_legacy_bool_launcher_bubble_is_converted(tmp_path, stored, expected):
    from linux_keyboard.config import Config
    path = tmp_path / "settings.json"
    # a v3 file can still carry False if the user explicitly kept it; a 1.x file carries True
    version = 2 if stored else 3
    path.write_text(json.dumps({"launcher_bubble": stored, "_version": version}))
    cfg = Config(path)
    assert cfg.get("launcher_bubble") == expected
    if version < Config.VERSION:            # old files are re-saved with the converted value
        assert json.loads(path.read_text())["launcher_bubble"] == expected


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


def test_dialog_shows_converted_legacy_bubble(app, tmp_path):
    from PyQt6.QtWidgets import QComboBox
    from linux_keyboard.config import Config
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"launcher_bubble": True, "_version": 2}))
    app.cfg = Config(path)
    app.open_settings("window")
    dlg = app.settings_dialog
    combo = dlg.findChild(QComboBox, "launcher_bubble")
    assert combo.currentData() == "always"
    combo.setCurrentIndex(combo.findData("auto"))
    assert app.cfg.get("launcher_bubble") == "auto"
    dlg.close()


def test_drag_handle_size_has_a_single_control(app):
    from PyQt6.QtWidgets import QDoubleSpinBox
    app.open_settings("toolbar")
    dlg = app.settings_dialog
    boxes = dlg.findChildren(QDoubleSpinBox, "drag_handle_size")
    assert len(boxes) == 1
    boxes[0].setValue(2.5)
    assert app.cfg.get("drag_handle_size") == 2.5
    dlg.close()


def test_install_keeps_udev_rule_markers_on_reinstall():
    text = (ROOT / "install.sh").read_text()
    manifest_write = text.index('} > "$MANIFEST"')
    uinput_block = text.index('if [ "$UINPUT" = 1 ]')
    between = text[manifest_write:uinput_block]
    # markers re-added from the installed /etc files, before the optional rule blocks
    assert re.search(r'\[ -e /etc/udev/rules\.d/70-linux-keyboard-uinput\.rules \] && echo "uinput-rule" >> "\$MANIFEST"', between)
    assert re.search(r'\[ -e /etc/udev/rules\.d/71-linux-keyboard-pointer\.rules \] && echo "click-rule" >> "\$MANIFEST"', between)


def test_pkgbuild_url_points_to_this_project():
    text = (ROOT / "PKGBUILD").read_text()
    assert re.search(r'^url="https://github\.com/Dakodd/linux-keyboard"$', text, re.M)
    assert "heliboard" not in text.lower().split("url=")[1].splitlines()[0]
