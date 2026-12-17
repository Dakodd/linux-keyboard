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


def enable_a11y_bus():
    """Ask toolkits (Qt in particular) to expose their accessibility tree.

    This flips the in-memory ``org.a11y.Status.IsEnabled`` property of the
    session's accessibility bus; it does not edit any configuration file.
    """
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties", "Set",
                      GLib.Variant("(ssv)", ("org.a11y.Status", "IsEnabled", GLib.Variant("b", True))),
                      None, Gio.DBusCallFlags.NONE, 2000, None)
    except Exception as exc:  # noqa: BLE001
        emit({"event": "warning", "message": f"cannot enable accessibility bus: {exc}"})


def main():
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
    except Exception as exc:  # noqa: BLE001
        emit({"event": "error", "message": f"AT-SPI unavailable: {exc}"})
        return 2

    if "--no-enable" not in sys.argv:
        enable_a11y_bus()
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

    listener = Atspi.EventListener.new(on_focus)
    listener.register("object:state-changed:focused")
    emit({"event": "ready"})
    Atspi.event_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
