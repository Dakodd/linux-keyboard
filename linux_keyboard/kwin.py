"""Runtime KWin script that moves windows out of the docked keyboard's way.

The script (data/kwin_reserve.js) is loaded through org.kde.KWin /Scripting
when the keyboard starts and unloaded when it quits. It is not installed into
the user's KWin configuration.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

PLUGIN = "linux-keyboard-reserve"
SCRIPT = Path(__file__).resolve().parent / "data" / "kwin_reserve.js"

try:
    from PyQt6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage
except ImportError:  # pragma: no cover
    QDBusConnection = None


def _ok(reply) -> bool:
    return reply.type() == QDBusMessage.MessageType.ReplyMessage


class KWinReserve:
    def __init__(self, bus=None):
        self.loaded = False
        self.error = ""
        if QDBusConnection is None:
            self.error = "QtDBus missing"
            return
        self.bus = bus or QDBusConnection.sessionBus()
        self.iface = QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", self.bus)

    def available(self) -> bool:
        return QDBusConnection is not None and self.iface.isValid()

    def load(self) -> bool:
        if not self.available():
            self.error = "KWin scripting interface not found"
            return False
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
        path = runtime / "linux-keyboard-kwin-reserve.js"
        shutil.copyfile(SCRIPT, path)
        if _ok(r := self.iface.call("isScriptLoaded", PLUGIN)) and r.arguments() and r.arguments()[0]:
            self.iface.call("unloadScript", PLUGIN)
        reply = self.iface.call("loadScript", str(path), PLUGIN)
        if not _ok(reply) or not reply.arguments():
            self.error = reply.errorMessage() or "loadScript failed"
            return False
        sid = int(reply.arguments()[0])
        if sid < 0:
            self.error = f"loadScript returned {sid}"
            return False
        for obj in (f"/Scripting/Script{sid}", f"/{sid}"):       # Plasma 6 / Plasma 5 object paths
            script = QDBusInterface("org.kde.KWin", obj, "org.kde.kwin.Script", self.bus)
            if script.isValid() and _ok(script.call("run")):
                self.loaded = True
                return True
        self.error = "cannot run the loaded script"
        return False

    def unload(self):
        if self.loaded and self.available():
            self.iface.call("unloadScript", PLUGIN)
        self.loaded = False
