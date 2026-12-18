import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Never touch the real ~/.config or ~/.local/share during tests."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("LINUX_KEYBOARD_SOCKET", str(tmp_path / "run" / "lk.sock"))
    monkeypatch.setenv("LINUX_KEYBOARD_OFFLINE", "1")         # no network in tests
    (tmp_path / "run").mkdir()
    yield tmp_path


class FakeClock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def advance(self, ms):
        self.t += ms / 1000.0


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def make_engine(tmp_path, clock):
    from linux_keyboard.backends import DummyBackend
    from linux_keyboard.config import Config
    from linux_keyboard.engine import Engine
    from linux_keyboard.layouts import load_languages

    def factory(**overrides):
        cfg = Config(tmp_path / "settings.json")
        for k, v in overrides.items():
            cfg.set(k, v, save=False)
        backend = DummyBackend()
        pasted = []
        engine = Engine(cfg, backend, load_languages(), clock=clock, dict_dir=tmp_path / "dicts",
                        unicode_sender=lambda text, terminal: pasted.append(text) or True)
        engine.pasted = pasted
        return engine
    return factory
