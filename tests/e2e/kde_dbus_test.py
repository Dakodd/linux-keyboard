"""Checks the KDE layout sync against a mock of Plasma's org.kde.keyboard service.

Run inside a private bus:  dbus-run-session -- python tests/e2e/kde_dbus_test.py
The mock implements org.kde.KeyboardLayouts exactly as Plasma 6 exports it
(getLayoutsList -> a(sss), getLayout -> u, setLayout(u) -> b, layoutChanged(u)).
"""
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MOCK = textwrap.dedent('''
    import sys
    from gi.repository import Gio, GLib
    XML = """<node><interface name="org.kde.KeyboardLayouts">
      <method name="getLayoutsList"><arg type="a(sss)" direction="out"/></method>
      <method name="getLayout"><arg type="u" direction="out"/></method>
      <method name="setLayout"><arg name="index" type="u" direction="in"/><arg type="b" direction="out"/></method>
      <signal name="layoutChanged"><arg name="index" type="u"/></signal>
      <signal name="layoutListChanged"/>
    </interface></node>"""
    layouts = [("us", "", "English (US)"), ("ru", "", "Russian")]
    state = {"cur": int(sys.argv[1]) if len(sys.argv) > 1 else 0}
    def call(conn, sender, path, iface, method, params, inv):
        if method == "getLayoutsList":
            inv.return_value(GLib.Variant("(a(sss))", (layouts,)))
        elif method == "getLayout":
            inv.return_value(GLib.Variant("(u)", (state["cur"],)))
        elif method == "setLayout":
            idx = params.unpack()[0]
            ok = idx < len(layouts)
            if ok:
                state["cur"] = idx
                print("SET", layouts[idx][0], flush=True)
                conn.emit_signal(None, "/Layouts", "org.kde.KeyboardLayouts", "layoutChanged", GLib.Variant("(u)", (idx,)))
            inv.return_value(GLib.Variant("(b)", (ok,)))
    def acquired(conn, name):
        node = Gio.DBusNodeInfo.new_for_xml(XML)
        conn.register_object("/Layouts", node.interfaces[0], call, None, None)
    def got(conn, name):
        print("READY", flush=True)
    Gio.bus_own_name(Gio.BusType.SESSION, "org.kde.keyboard", 0, acquired, got, None)
    GLib.MainLoop().run()
''')


def main():
    mock = subprocess.Popen(["/usr/bin/python3", "-c", MOCK], stdout=subprocess.PIPE, text=True)
    assert mock.stdout.readline().strip() == "READY"
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(ROOT))
    from PyQt6.QtWidgets import QApplication
    from linux_keyboard.kde import KdeLayouts
    from linux_keyboard.layouts import load_languages
    app = QApplication([])
    kde = KdeLayouts()
    results = []
    results.append(("service detected", kde.ok))
    results.append(("layout list read", kde.layouts == ["us", "ru"]))
    results.append(("current layout", kde.current() == "us"))
    seen = []
    kde.layoutChanged.connect(seen.append)
    results.append(("switch to ru", kde.switch_to(load_languages()["ru"].xkb)))
    results.append(("mock received setLayout(ru)", mock.stdout.readline().strip() == "SET ru"))
    end = time.time() + 3
    while not seen and time.time() < end:
        app.processEvents()
        time.sleep(0.05)
    results.append(("layoutChanged signal", seen == ["ru"]))
    results.append(("unknown layout refused", kde.switch_to("de") is False))
    mock.terminate()
    mock.wait()
    results += app_level()
    for name, ok in results:
        print(("PASS " if ok else "FAIL ") + "KDE " + name)
    return 0 if all(ok for _, ok in results) else 1


def app_level():
    """KeyboardApp against the mock: follows the active layout at start, 🌐 switches KDE."""
    import tempfile
    import types
    tmp = tempfile.mkdtemp(prefix="lk-kde-")
    os.environ.update({"XDG_CONFIG_HOME": tmp + "/c", "XDG_DATA_HOME": tmp + "/d", "XDG_RUNTIME_DIR": tmp,
                       "LINUX_KEYBOARD_SOCKET": tmp + "/lk.sock", "LINUX_KEYBOARD_FORCE_KDE": "1"})
    mock = subprocess.Popen(["/usr/bin/python3", "-c", MOCK, "1"], stdout=subprocess.PIPE, text=True)
    assert mock.stdout.readline().strip() == "READY"
    from PyQt6.QtWidgets import QApplication
    from linux_keyboard.app import KeyboardApp
    qapp = QApplication.instance() or QApplication([])
    a = KeyboardApp(qapp, types.SimpleNamespace(backend="dummy", show=True, config=None, command="run"))
    a.cfg.set("auto_show", False)
    a.cfg.set("auto_capitalization", False)
    out = [("app follows active KDE layout at start (ru)", a.engine.lang_id == "ru")]
    pasted = []
    a.engine.unicode_sender = lambda t, term: pasted.append(t) or True
    a._press_label("д")
    out.append(("Cyrillic sent as key codes when KDE layout is ru", not pasted and (38, True) in a.backend.events))
    a.engine.do_action("lang:next")
    out.append(("language key switches KDE layout to us", mock.stdout.readline().strip() == "SET us"))
    out.append(("keyboard language is en", a.engine.lang_id == "en"))
    a.cleanup()
    mock.terminate()
    return out


if __name__ == "__main__":
    sys.exit(main())
