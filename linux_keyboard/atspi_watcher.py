"""AT-SPI focus watcher (runs as a separate process).

Prints one JSON object per line on stdout:
  {"event": "focus", "editable": true, "role": "text", "password": false,
   "terminal": false, "pid": 1234, "app": "kate", "before": "Hello wor"}
  {"event": "ready"}
The keyboard reads this stream through QProcess.
"""
from __future__ import annotations

import json
import os
import sys


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _a11y_enabled(value=None):
    """Read or set org.a11y.Status.IsEnabled on the session's accessibility bus."""
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    props = ("org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties")
    if value is None:
        r = bus.call_sync(*props, "Get", GLib.Variant("(ss)", ("org.a11y.Status", "IsEnabled")),
                          None, Gio.DBusCallFlags.NONE, 2000, None)
        return bool(r.unpack()[0])
    bus.call_sync(*props, "Set", GLib.Variant("(ssv)", ("org.a11y.Status", "IsEnabled", GLib.Variant("b", value))),
                  None, Gio.DBusCallFlags.NONE, 2000, None)


def enable_a11y_bus():
    """Ask toolkits (Qt in particular) to expose their accessibility tree.

    Sets ``org.a11y.Status.IsEnabled``. at-spi-bus-launcher mirrors this flag
    into the gsettings key org.gnome.desktop.interface toolkit-accessibility
    when that schema is installed, so the previous value is returned so it
    can be restored on exit (see ``main``).
    """
    try:
        before = _a11y_enabled()
        if not before:
            _a11y_enabled(True)
        return before
    except Exception as exc:  # noqa: BLE001
        emit({"event": "warning", "message": f"cannot enable accessibility bus: {exc}"})
        return None


def die_with_parent():
    """Get SIGTERM when the keyboard process dies (PR_SET_PDEATHSIG), so an orphaned
    watcher does not keep running and keep the accessibility flag on."""
    try:
        import ctypes
        import signal
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM)   # PR_SET_PDEATHSIG
    except Exception:  # noqa: BLE001
        pass


def install_exit_handler(handler):
    """Run ``handler`` on SIGTERM / SIGINT from inside the GLib main loop.

    Atspi.event_main() runs GLib's loop in C, so Python-level ``signal.signal``
    handlers would only run at the next AT-SPI callback (often never before the
    keyboard falls back to SIGKILL). GLib's own Unix signal source runs at once.
    """
    import signal
    import warnings
    from gi.repository import GLib
    with warnings.catch_warnings():     # newer PyGObject: deprecated in favour of GLibUnix
        warnings.simplefilter("ignore")
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, handler)


def main():
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
    except Exception as exc:  # noqa: BLE001
        emit({"event": "error", "message": f"AT-SPI unavailable: {exc}"})
        return 2

    die_with_parent()
    previous = None
    if "--no-enable" not in sys.argv:
        previous = enable_a11y_bus()
    if previous is False:
        # put the flag back when the keyboard stops us (SIGTERM / SIGINT)
        def restore(*_):
            try:
                _a11y_enabled(False)
            finally:
                os._exit(0)
        install_exit_handler(restore)
        emit({"event": "info", "message": "accessibility enabled for this session; restored on exit"})
    Atspi.init()
    own_pid = int(os.environ.get("LINUX_KEYBOARD_PID", "0"))
    R = Atspi.Role
    S = Atspi.StateType
    text_roles = {R.TEXT, R.ENTRY, R.PASSWORD_TEXT, R.TERMINAL, R.DOCUMENT_TEXT, R.PARAGRAPH,
                  R.EDITBAR, R.SPIN_BUTTON, R.COMBO_BOX, R.DOCUMENT_FRAME, R.SECTION}

    def describe(acc):
        role = acc.get_role()
        states = acc.get_state_set()
        read_only = hasattr(S, "READ_ONLY") and states.contains(S.READ_ONLY)
        terminal = role == R.TERMINAL
        password = role == R.PASSWORD_TEXT
        editable = (states.contains(S.EDITABLE) and not read_only) or terminal or \
            (password and role in text_roles)
        try:
            pid = acc.get_process_id()
        except Exception:  # noqa: BLE001
            pid = 0
        try:
            app = acc.get_application().get_name()
        except Exception:  # noqa: BLE001
            app = ""
        before = None
        if editable and not password and not terminal:
            try:
                text = acc.get_text_iface() if hasattr(acc, "get_text_iface") else acc
                caret = Atspi.Text.get_caret_offset(text)
                if caret >= 0:
                    before = Atspi.Text.get_text(text, max(0, caret - 200), caret)
            except Exception:  # noqa: BLE001
                before = None
        return {"event": "focus", "editable": editable, "role": acc.get_role_name(),
                "password": password, "terminal": terminal, "pid": pid, "app": app, "before": before}

    def on_focus(event):
        try:
            if event.detail1 != 1:
                return
            info = describe(event.source)
            if own_pid and info["pid"] == own_pid:
                return
            emit(info)
        except Exception as exc:  # noqa: BLE001
            emit({"event": "warning", "message": str(exc)})

    from gi.repository import GLib
    import time
    state = {"text_changed": 0.0, "pending": None}

    def on_text_changed(event):
        state["text_changed"] = time.monotonic()

    def flush_caret(source):
        state["pending"] = None
        # typing (by any keyboard) changes text around the caret move: not a click
        if time.monotonic() - state["text_changed"] < 0.3:
            return False
        try:
            info = describe(source)
            if info["editable"] and not (own_pid and info["pid"] == own_pid):
                info["event"] = "caret"
                info["before"] = None
                emit(info)
        except Exception as exc:  # noqa: BLE001
            emit({"event": "warning", "message": str(exc)})
        return False

    def on_caret(event):
        if state["pending"] is not None:
            GLib.source_remove(state["pending"])
        state["pending"] = GLib.timeout_add(150, flush_caret, event.source)

    listener = Atspi.EventListener.new(on_focus)
    listener.register("object:state-changed:focused")
    text_listener = Atspi.EventListener.new(on_text_changed)
    text_listener.register("object:text-changed")
    caret_listener = Atspi.EventListener.new(on_caret)
    caret_listener.register("object:text-caret-moved")
    emit({"event": "ready"})
    Atspi.event_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
