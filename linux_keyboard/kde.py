"""KDE Plasma integration through D-Bus.

Only the *active* layout is switched (the same thing the user does with the
Plasma layout switcher). The configured layout list is never modified.
"""
from __future__ import annotations

import os

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

try:
    from PyQt6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage
except ImportError:  # pragma: no cover
    QDBusConnection = None

SERVICE = "org.kde.keyboard"
PATH = "/Layouts"
IFACE = "org.kde.KeyboardLayouts"


def is_plasma() -> bool:
    return "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper() or \
        os.environ.get("KDE_FULL_SESSION") == "true"


class KdeLayouts(QObject):
    """Wrapper around org.kde.KeyboardLayouts (Plasma 5.24+ / Plasma 6)."""
    layoutChanged = pyqtSignal(str)   # xkb short name of the active layout

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ok = False
        self.layouts: list[str] = []
        if QDBusConnection is None:
            return
        self.bus = QDBusConnection.sessionBus()
        if not self.bus.isConnected():
            return
        self.iface = QDBusInterface(SERVICE, PATH, IFACE, self.bus)
        if not self.iface.isValid():
            return
        self.ok = True
        self.refresh()
        self.bus.connect(SERVICE, PATH, IFACE, "layoutChanged", self._on_changed)
        self.bus.connect(SERVICE, PATH, IFACE, "layoutListChanged", self.refresh)

    @pyqtSlot()
    def refresh(self):
        reply = self.iface.call("getLayoutsList")
        self.layouts = []
        if reply.type() == QDBusMessage.MessageType.ReplyMessage and reply.arguments():
            for item in reply.arguments()[0] or []:
                # item is (shortName, variant, longName)
                try:
                    self.layouts.append(str(item[0]))
                except Exception:  # noqa: BLE001
                    pass

    def current(self) -> str | None:
        reply = self.iface.call("getLayout")
        if reply.type() == QDBusMessage.MessageType.ReplyMessage and reply.arguments():
            idx = int(reply.arguments()[0])
            if 0 <= idx < len(self.layouts):
                return self.layouts[idx]
        return None

    @pyqtSlot("uint")
    def _on_changed(self, idx):
        if 0 <= idx < len(self.layouts):
            self.layoutChanged.emit(self.layouts[idx])

    def switch_to(self, xkb: str) -> bool:
        """Activate the configured layout ``xkb``. Returns False if not configured."""
        if not self.ok:
            return False
        base = xkb.split("(")[0]
        if base not in self.layouts:
            self.refresh()
        if base not in self.layouts:
            return False
        from PyQt6.QtDBus import QDBusArgument
        from PyQt6.QtCore import QMetaType
        arg = QDBusArgument()
        arg.add(self.layouts.index(base), QMetaType.Type.UInt.value)
        reply = self.iface.call("setLayout", arg)
        if reply.type() != QDBusMessage.MessageType.ReplyMessage:
            return False
        args = reply.arguments()
        return bool(args[0]) if args else True
