"""Key injection backends.

* ``uinput``  – creates a virtual keyboard through /dev/uinput (kernel level).
  Works on KDE Plasma Wayland and X11. Needs write access to /dev/uinput
  (see packaging/70-linux-keyboard-uinput.rules).
* ``xtest``   – XTEST extension through python-xlib. Works on X11 sessions and
  for XWayland applications.
* ``xdotool`` – same as xtest but via the xdotool binary (fallback).
* ``dummy``   – records events; used by tests and when nothing else works.
"""
from __future__ import annotations

import fcntl
import os
import shutil
import struct
import subprocess
import time

from .keycodes import KEY

EV_SYN, EV_KEY, EV_REP = 0x00, 0x01, 0x14
SYN_REPORT = 0
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_DEV_SETUP = 0x405C5503
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
BUS_VIRTUAL = 0x06
_EVENT = struct.Struct("llHHi")


class Backend:
    name = "base"
    #: True when the backend can type arbitrary Unicode text itself
    native_unicode = False

    def key(self, code: int, down: bool) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def tap(self, code: int, modifiers=()) -> None:
        for m in modifiers:
            self.key(m, True)
        self.key(code, True)
        self.key(code, False)
        for m in reversed(list(modifiers)):
            self.key(m, False)

    def type_unicode(self, text: str) -> bool:
        return False

    def close(self) -> None:
        pass

    def describe(self) -> str:
        return self.name


class DummyBackend(Backend):
    name = "dummy"

    def __init__(self):
        self.events: list[tuple[int, bool]] = []
        self.unicode: list[str] = []
        self.native_unicode = False

    def key(self, code, down):
        self.events.append((code, down))

    def type_unicode(self, text):
        if self.native_unicode:
            self.unicode.append(text)
            return True
        return False


class UInputBackend(Backend):
    name = "uinput"
    DEVICE = "/dev/uinput"

    def __init__(self, path: str | None = None):
        self.fd = os.open(path or self.DEVICE, os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_SYN)
            for code in range(1, 249):
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
            name = b"Linux Keyboard (virtual)"
            setup = struct.pack("HHHH80sI", BUS_VIRTUAL, 0x1209, 0x4C4B, 1, name, 0)
            fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except OSError:
            os.close(self.fd)
            raise
        # give udev / the compositor a moment to pick up the new device
        time.sleep(0.15)

    @staticmethod
    def available() -> bool:
        return os.access(UInputBackend.DEVICE, os.W_OK)

    def _emit(self, etype, code, value):
        now = time.time()
        sec = int(now)
        os.write(self.fd, _EVENT.pack(sec, int((now - sec) * 1e6), etype, code, value))

    def key(self, code, down):
        self._emit(EV_KEY, code, 1 if down else 0)
        self._emit(EV_SYN, SYN_REPORT, 0)

    def close(self):
        if self.fd is not None:
            try:
                fcntl.ioctl(self.fd, UI_DEV_DESTROY)
            finally:
                os.close(self.fd)
                self.fd = None


class XTestBackend(Backend):
    name = "xtest"

    def __init__(self, display: str | None = None):
        from Xlib import X, display as xdisplay
        from Xlib.ext import xtest

        self._X = X
        self._xtest = xtest
        self.display = xdisplay.Display(display)
        if not self.display.has_extension("XTEST"):
            raise RuntimeError("XTEST extension is not available")
        self.native_unicode = bool(shutil.which("xdotool"))

    @staticmethod
    def available() -> bool:
        if not os.environ.get("DISPLAY"):
            return False
        try:
            import Xlib  # noqa: F401
        except ImportError:
            return False
        return True

    def key(self, code, down):
        self._xtest.fake_input(self.display, self._X.KeyPress if down else self._X.KeyRelease, code + 8)
        self.display.sync()

    def type_unicode(self, text):
        if not self.native_unicode:
            return False
        subprocess.run(["xdotool", "type", "--clearmodifiers", "--delay", "8", "--", text], check=False)
        return True

    def close(self):
        try:
            self.display.close()
        except Exception:
            pass


class XdotoolBackend(Backend):
    name = "xdotool"
    native_unicode = True

    @staticmethod
    def available() -> bool:
        return bool(os.environ.get("DISPLAY")) and bool(shutil.which("xdotool"))

    def key(self, code, down):
        action = "keydown" if down else "keyup"
        subprocess.run(["xdotool", action, str(code + 8)], check=False)

    def type_unicode(self, text):
        subprocess.run(["xdotool", "type", "--delay", "8", "--", text], check=False)
        return True


BACKENDS = {
    "uinput": UInputBackend,
    "xtest": XTestBackend,
    "xdotool": XdotoolBackend,
    "dummy": DummyBackend,
}


def create_backend(preferred: str = "auto", log=print) -> Backend:
    """Create the best available backend. ``preferred`` may be a backend name."""
    order = ["uinput", "xtest", "xdotool"] if preferred in ("auto", "", None) else [preferred]
    errors = []
    for name in order:
        cls = BACKENDS.get(name)
        if cls is None:
            errors.append(f"{name}: unknown backend")
            continue
        try:
            if name != "dummy" and not cls.available():
                errors.append(f"{name}: not available")
                continue
            backend = cls()
            log(f"[linux-keyboard] input backend: {name}")
            return backend
        except Exception as exc:  # noqa: BLE001 - report and try the next one
            errors.append(f"{name}: {exc}")
    log("[linux-keyboard] WARNING: no input backend available (" + "; ".join(errors) + ")."
        " Keys will not be sent. See README: 'uinput access'.")
    return DummyBackend()


__all__ = ["Backend", "DummyBackend", "UInputBackend", "XTestBackend", "XdotoolBackend",
           "create_backend", "KEY"]
