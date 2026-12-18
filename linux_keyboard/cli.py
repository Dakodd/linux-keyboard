"""Command line interface.

    linux-keyboard                 start (or show, if already running)
    linux-keyboard toggle|show|hide|settings|float|dock|status|quit
    linux-keyboard lang [next|<id>]
    linux-keyboard diagnose        print environment checks and exit
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys

from . import __version__

COMMANDS = ["run", "show", "hide", "toggle", "settings", "float", "dock", "lang", "status", "quit",
            "diagnose", "focus", "press", "keys", "set", "get", "xprops"]


def socket_path():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/linux-keyboard-{os.getuid()}"
    return os.environ.get("LINUX_KEYBOARD_SOCKET") or os.path.join(runtime, "linux-keyboard.sock")


def send(cmd: str, timeout=3.0):
    """Send a command to the running instance. Returns the reply dict or None."""
    path = socket_path()
    if not os.path.exists(path):
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall((cmd + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode() or "null")
    except (OSError, ValueError):
        return None
    finally:
        s.close()


def diagnose():
    from .backends import UInputBackend
    from .layouts import load_languages
    print(f"linux-keyboard {__version__}")
    print(f"session: {os.environ.get('XDG_SESSION_TYPE')} desktop: {os.environ.get('XDG_CURRENT_DESKTOP')}")
    print(f"DISPLAY={os.environ.get('DISPLAY')} WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY')}")
    print(f"/dev/uinput writable: {UInputBackend.available()}")
    try:
        import PyQt6.QtCore as qc
        print(f"PyQt6 / Qt: {qc.PYQT_VERSION_STR} / {qc.QT_VERSION_STR}")
    except ImportError:
        print("PyQt6: MISSING")
    try:
        import Xlib  # noqa: F401
        print("python-xlib: ok")
    except ImportError:
        print("python-xlib: missing (XTEST backend and struts disabled)")
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # noqa: F401
        print("AT-SPI (python-gobject + at-spi2-core): ok")
    except Exception as exc:  # noqa: BLE001
        print(f"AT-SPI: unavailable ({exc}) — auto show disabled")
    print("layouts: " + ", ".join(sorted(load_languages())))
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        r = bus.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties", "Get",
                          GLib.Variant("(ss)", ("org.a11y.Status", "IsEnabled")), None, Gio.DBusCallFlags.NONE,
                          2000, None)
        print(f"accessibility bus (org.a11y.Bus) IsEnabled: {r.unpack()[0]}")
    except Exception as exc:  # noqa: BLE001
        print(f"accessibility bus (org.a11y.Bus): NOT reachable ({exc}) — install/start at-spi2-core")
    reply = send("status")
    print(f"running instance: {json.dumps(reply, ensure_ascii=False) if reply else 'no'}")
    if reply:
        print(f"reserve space: {reply.get('reserve', '?')}")
        print(f"show on click / tap: {reply.get('click', '?')}")
        for name, st in (reply.get("dictionaries") or {}).items():
            print(f"dictionary {name}: {st}")
        rules = [r for r in ("/etc/udev/rules.d/71-linux-keyboard-pointer.rules",) if os.path.exists(r)]
        if not rules:
            print("   click rule not installed: without it a click into an already focused field cannot be\n"
                  "   seen; the ⌨ button brings the keyboard back. Install: ./install.sh --click-rule")
    ev = send("events")
    if ev:
        print(f"AT-SPI watcher: {ev.get('atspi')}  auto_show={ev.get('auto_show')} auto_hide={ev.get('auto_hide')}")
        events = ev.get("events") or []
        if events:
            print("last accessibility events (newest last):")
            for line in events:
                print("   " + line)
        else:
            print("no accessibility events received yet. Click into a text field and run diagnose again.\n"
                  "If it stays empty: restart the application you type into (it may have started before\n"
                  "accessibility was enabled); Chromium/Electron apps need --force-renderer-accessibility.")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="linux-keyboard", description="On-screen keyboard for Linux / KDE Plasma")
    p.add_argument("command", nargs="?", default="run", choices=COMMANDS)
    p.add_argument("arg", nargs="*", default=[])
    p.add_argument("--show", action="store_true", help="show the keyboard on start")
    p.add_argument("--backend", help="input backend: auto, uinput, xtest, xdotool, dummy")
    p.add_argument("--config", help="path to settings.json (default ~/.config/linux-keyboard/settings.json)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = p.parse_args(argv)

    if args.command in ("diagnose", "run"):
        args.arg = " ".join(args.arg)
    if args.command == "diagnose":
        return diagnose()
    if args.command == "run":
        reply = send("show" if args.show else "status")
        if reply is not None:
            if not args.show:
                send("show")
            print("linux-keyboard is already running; showing it.")
            return 0
        from .app import run
        return run(args)

    args.arg = " ".join(args.arg)
    cmd = args.command + (f" {args.arg}" if args.arg else "")
    reply = send(cmd)
    if reply is None:
        if args.command in ("show", "toggle", "settings", "float", "dock"):
            # not running yet: start it and apply the command
            from .app import run
            args.show = args.command in ("show", "toggle", "float", "dock")
            if args.command in ("float", "dock"):
                from .config import Config
                cfg = Config(args.config)
                cfg.set("mode", args.command)
            return run(args)
        if args.command == "status":
            print(json.dumps({"running": False}))
            return 1
        print("linux-keyboard is not running", file=sys.stderr)
        return 1
    print(json.dumps(reply, ensure_ascii=False))
    return 0 if reply.get("ok", True) else 1
