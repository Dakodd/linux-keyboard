"""Regression tests for system-level fixes (AT-SPI watcher process, pointer monitor)."""
from __future__ import annotations

import os
import signal
import struct
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _gi_available() -> bool:
    try:
        from gi.repository import GLib  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _gone(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return True
    return "\nState:\tZ" in state


# --- atspi_watcher: SIGTERM must be handled inside the C GLib loop -----------------------------

@pytest.mark.skipif(not _gi_available(), reason="PyGObject not available")
def test_exit_handler_runs_inside_glib_loop():
    code = textwrap.dedent("""
        import os, sys
        from gi.repository import GLib
        from linux_keyboard import atspi_watcher as w
        def restore(*_):
            sys.stdout.write("restored\\n"); sys.stdout.flush()
            os._exit(0)
        w.install_exit_handler(restore)
        print("ready", flush=True)
        ctx = GLib.MainContext.default()
        while True:          # stands in for Atspi.event_main(): blocks in C
            ctx.iteration(True)
    """)
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    try:
        assert proc.stdout.readline().strip() == "ready"
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0
    assert "restored" in out


# --- atspi_watcher: an orphaned watcher must not outlive the keyboard --------------------------

def test_watcher_dies_with_parent():
    grandchild = textwrap.dedent("""
        import time
        from linux_keyboard import atspi_watcher as w
        getattr(w, "die_with_parent", lambda: None)()   # missing before the fix: orphan lives on
        print("ready", flush=True)
        time.sleep(30)
    """)
    parent = textwrap.dedent(f"""
        import os, subprocess, sys
        p = subprocess.Popen([sys.executable, "-c", {grandchild!r}], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
        p.stdout.readline()
        print(p.pid, flush=True)
        os._exit(0)          # the keyboard dies without its quit path
    """)
    proc = subprocess.run([sys.executable, "-c", parent], cwd=ROOT, capture_output=True,
                          text=True, timeout=20)
    pid = int(proc.stdout.strip())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not _gone(pid):
        time.sleep(0.05)
    try:
        assert _gone(pid), "watcher kept running after its parent died"
    finally:
        if not _gone(pid):
            os.kill(pid, signal.SIGKILL)


# --- pointer_monitor: a finger landing on a touchpad is not a click ----------------------------

def test_is_touchpad_detection(monkeypatch):
    from linux_keyboard import pointer_monitor as pm

    def fake_ioctl(direct, finger):
        def ioctl(fd, req, buf):
            nr = req & 0xFF
            if nr == 0x09:                         # EVIOCGPROP
                buf[0] = 0x02 if direct else 0
            else:                                  # EVIOCGBIT(EV_KEY)
                for c in (pm.BTN_LEFT, pm.BTN_TOUCH) + ((pm.BTN_TOOL_FINGER,) if finger else ()):
                    buf[c // 8] |= 1 << (c % 8)
            return 0
        return ioctl

    monkeypatch.setattr(pm.fcntl, "ioctl", fake_ioctl(direct=False, finger=True))
    assert pm.is_touchpad(0)
    monkeypatch.setattr(pm.fcntl, "ioctl", fake_ioctl(direct=True, finger=True))
    assert not pm.is_touchpad(0)                   # touchscreen: BTN_TOUCH is a tap
    monkeypatch.setattr(pm.fcntl, "ioctl", fake_ioctl(direct=False, finger=False))
    assert not pm.is_touchpad(0)

    def failing(*_):
        raise OSError(25, "ENOTTY")
    monkeypatch.setattr(pm.fcntl, "ioctl", failing)
    assert not pm.is_touchpad(0)


def test_touchpad_finger_touch_is_not_a_click(qtbot, monkeypatch):
    from linux_keyboard import pointer_monitor as pm
    monkeypatch.setattr(pm, "is_touchpad", lambda fd: True)
    r, w = os.pipe()
    os.set_blocking(r, False)
    mon = pm.PointerMonitor()
    mon.add_fd("touchpad", r)
    ev = struct.Struct("llHHi")
    try:
        with qtbot.assertNotEmitted(mon.pressed, wait=300):
            os.write(w, ev.pack(0, 0, pm.EV_KEY, pm.BTN_TOUCH, 1) + ev.pack(0, 0, 0, 0, 0))
        with qtbot.waitSignal(mon.pressed, timeout=2000):   # a physical clickpad press still counts
            os.write(w, ev.pack(0, 0, pm.EV_KEY, pm.BTN_LEFT, 1) + ev.pack(0, 0, 0, 0, 0))
    finally:
        mon.stop()
        os.close(w)


def test_touchscreen_touch_still_counts(qtbot, monkeypatch):
    from linux_keyboard import pointer_monitor as pm
    monkeypatch.setattr(pm, "is_touchpad", lambda fd: False)
    r, w = os.pipe()
    os.set_blocking(r, False)
    mon = pm.PointerMonitor()
    mon.add_fd("touchscreen", r)
    ev = struct.Struct("llHHi")
    try:
        with qtbot.waitSignal(mon.pressed, timeout=2000):
            os.write(w, ev.pack(0, 0, pm.EV_KEY, pm.BTN_TOUCH, 1) + ev.pack(0, 0, 0, 0, 0))
    finally:
        mon.stop()
        os.close(w)
