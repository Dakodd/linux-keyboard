"""Target application for the end-to-end test: a line edit and a button.

Writes its state (text + received key names) to the JSON file given as argv[1].
"""
import json
import sys

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import QApplication, QLineEdit, QPushButton, QVBoxLayout, QWidget

out = sys.argv[1]
app = QApplication(sys.argv[:1])
w = QWidget()
w.setWindowTitle("E2E target")
lay = QVBoxLayout(w)
edit = QLineEdit()
edit.setAccessibleName("edit")
button = QPushButton("Button")
lay.addWidget(edit)
lay.addWidget(button)
keys = []


def dump():
    with open(out, "w") as f:
        json.dump({"text": edit.text(), "keys": keys, "focus": "edit" if edit.hasFocus() else
                   ("button" if button.hasFocus() else "none")}, f, ensure_ascii=False)


class Spy(QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.KeyPress:
            keys.append(QKeySequence(ev.keyCombination()).toString())
            dump()
        if ev.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            dump()
        return False


spy = Spy()
edit.installEventFilter(spy)
button.installEventFilter(spy)
edit.textChanged.connect(lambda _: dump())
w.setGeometry(20, 20, 500, 120)
w.show()
w.activateWindow()
edit.setFocus(Qt.FocusReason.OtherFocusReason)
dump()
sys.exit(app.exec())
