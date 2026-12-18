"""Notices clicks and taps (mouse buttons, touchpad, touchscreen) from evdev.

Accessibility events do not report a click into a text field that already has
focus, so the keyboard could not reappear "on demand". This monitor reads
*pointer* devices only (devices with BTN_LEFT / BTN_TOUCH and without letter
keys), so keyboards are never read. Access to /dev/input/event* for pointer
devices is granted by packaging/71-linux-keyboard-pointer.rules (opt-in).
"""
from __future__ import annotations

import fcntl
import glob
import os
import struct

from PyQt6.QtCore import QObject, QSocketNotifier, QTimer, pyqtSignal

EV_KEY = 0x01
BTN_LEFT, BTN_TOUCH, BTN_STYLUS, BTN_TOOL_FINGER = 0x110, 0x14A, 0x14B, 0x145
INPUT_PROP_DIRECT = 0x01
POINTER_BUTTONS = (BTN_LEFT, BTN_TOUCH)
KEY_A, KEY_SPACE = 30, 57
_EVENT = struct.Struct("llHHi")
_KEY_BYTES = 96            # KEY_MAX (0x2ff) / 8 + 1


def _ioc_read(nr, size):
    return 0x80000000 | (size << 16) | (ord("E") << 8) | nr


def device_name(fd) -> str:
    buf = bytearray(256)
    try:
        n = fcntl.ioctl(fd, _ioc_read(0x06, len(buf)), buf)
        return bytes(buf[: max(0, n - 1)]).decode(errors="replace")
    except OSError:
        return ""


def key_bits(fd) -> bytes:
    buf = bytearray(_KEY_BYTES)
    fcntl.ioctl(fd, _ioc_read(0x20 + EV_KEY, len(buf)), buf)
    return bytes(buf)


def has_bit(bits: bytes, code: int) -> bool:
    return bool(bits[code // 8] & (1 << (code % 8)))


def is_pointer(bits: bytes) -> bool:
    """Mouse / touchpad / touchscreen, and definitely not a keyboard."""
    pointer = has_bit(bits, BTN_LEFT) or has_bit(bits, BTN_TOUCH)
    keyboard = has_bit(bits, KEY_A) or has_bit(bits, KEY_SPACE)
    return pointer and not keyboard


def is_touchpad(fd) -> bool:
    """Indirect device with finger tools: BTN_TOUCH there is a resting finger, not a click."""
    try:
        props = bytearray(4)
        fcntl.ioctl(fd, _ioc_read(0x09, len(props)), props)          # EVIOCGPROP
        direct = bool(props[INPUT_PROP_DIRECT // 8] & (1 << (INPUT_PROP_DIRECT % 8)))
        return not direct and has_bit(key_bits(fd), BTN_TOOL_FINGER)
    except OSError:
        return False


class PointerMonitor(QObject):
    pressed = pyqtSignal()

    def __init__(self, parent=None, pattern="/dev/input/event*", rescan_ms=5000):
        super().__init__(parent)
        self.pattern = pattern
        self.devices: dict[str, tuple[int, QSocketNotifier]] = {}
        self.denied = 0
        self._buttons: dict[str, tuple[int, ...]] = {}
        self._timer = QTimer(self, interval=rescan_ms, timeout=self.scan)

    def start(self):
        self.scan()
        self._timer.start()

    def stop(self):
        self._timer.stop()
        for path in list(self.devices):
            self._close(path)

    def status(self) -> str:
        if self.devices:
            return f"reading {len(self.devices)} pointer device(s)"
        if self.denied:
            return "no access to pointer devices — run: ./install.sh --click-rule"
        return "no pointer devices found"

    def scan(self):
        self.denied = 0
        fifo = os.environ.get("LINUX_KEYBOARD_TEST_POINTER_FIFO")   # tests: fake pointer device
        if fifo:
            if fifo not in self.devices and os.path.exists(fifo):
                self.add_fd(fifo, os.open(fifo, os.O_RDONLY | os.O_NONBLOCK))
            return
        for path in sorted(glob.glob(self.pattern)):
            if path in self.devices:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except PermissionError:
                self.denied += 1
                continue
            except OSError:
                continue
            try:
                ok = is_pointer(key_bits(fd)) and "Linux Keyboard" not in device_name(fd)
            except OSError:
                ok = False
            if not ok:
                os.close(fd)
                continue
            self.add_fd(path, fd)

    def add_fd(self, path, fd):
        notifier = QSocketNotifier(fd, QSocketNotifier.Type.Read, self)
        notifier.activated.connect(lambda *_: self._read(path))
        self.devices[path] = (fd, notifier)
        # touchpads report every finger landing as BTN_TOUCH: only physical clicks count there
        self._buttons[path] = (BTN_LEFT,) if is_touchpad(fd) else POINTER_BUTTONS

    def _close(self, path):
        fd, notifier = self.devices.pop(path)
        self._buttons.pop(path, None)
        notifier.setEnabled(False)
        notifier.deleteLater()
        try:
            os.close(fd)
        except OSError:
            pass

    def _read(self, path):
        if path not in self.devices:
            return
        fd = self.devices[path][0]
        try:
            data = os.read(fd, _EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:            # device unplugged
            self._close(path)
            return
        if not data:
            self._close(path)
            return
        buttons = self._buttons.get(path, POINTER_BUTTONS)
        press = False
        for off in range(0, len(data) - _EVENT.size + 1, _EVENT.size):
            _, _, etype, code, value = _EVENT.unpack_from(data, off)
            if etype == EV_KEY and code in buttons and value == 1:
                press = True
        if press:
            self.pressed.emit()
