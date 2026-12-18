"""End-to-end test in an isolated X server (Xvfb) and private D-Bus session.

Run:  tests/e2e/run_e2e.sh   (wraps this script in dbus-run-session)

Real pieces exercised: X11 window placement, mouse clicks on the keyboard
(XTEST via xdotool), key injection into another application (XTEST backend),
AT-SPI focus tracking (auto show / auto hide), Unicode input, Ctrl/F-keys,
arrows, language switching, floating/docked modes and the control socket.
Nothing touches the user's real desktop session.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable
DISPLAY = os.environ.get("E2E_DISPLAY", ":97")
WORK = Path(tempfile.mkdtemp(prefix="lk-e2e-"))
SHOT = Path(sys.argv[1]) if len(sys.argv) > 1 else WORK / "screenshot.png"

env = dict(os.environ)
for var in ("WAYLAND_DISPLAY", "QT_QPA_PLATFORM"):
    env.pop(var, None)
env.update({
    "DISPLAY": DISPLAY, "XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "E2E",
    "XDG_CONFIG_HOME": str(WORK / "config"), "XDG_DATA_HOME": str(WORK / "data"),
    "XDG_RUNTIME_DIR": str(WORK / "run"), "LINUX_KEYBOARD_SOCKET": str(WORK / "run" / "lk.sock"),
    "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "QT_ACCESSIBILITY": "1", "PYTHONPATH": str(ROOT),
    "NO_AT_BRIDGE": "0", "GSETTINGS_BACKEND": "memory", "LINUX_KEYBOARD_OFFLINE": "1",
})
(WORK / "run").mkdir(mode=0o700)
os.environ.update({k: env[k] for k in ("LINUX_KEYBOARD_SOCKET", "XDG_RUNTIME_DIR")})
sys.path.insert(0, str(ROOT))
from linux_keyboard.cli import send  # noqa: E402

STATE = WORK / "target.json"
results: list[tuple[str, bool, str]] = []
procs: list[subprocess.Popen] = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)


def wait(pred, timeout=8.0, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = pred()
            if v:
                return v
        except Exception:  # noqa: BLE001
            pass
        time.sleep(step)
    return None


def target():
    return json.loads(STATE.read_text())


def xdo(*args):
    subprocess.run(["xdotool", *args], env=env, check=True)


def click_at(x, y):
    xdo("mousemove", str(x), str(y))
    time.sleep(0.05)
    xdo("click", "1")
    time.sleep(0.25)


def find_key(label):
    reply = send("keys")
    for k in reply["keys"]:
        if k["label"] == label or k["action"] == label:
            return k
    raise KeyError(label)


def tap(*labels):
    for label in labels:
        k = find_key(label)
        click_at(k["x"], k["y"])


def start_keyboard(extra_env=None, settings=None):
    cfg_dir = WORK / "config" / "linux-keyboard"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    base = {"auto_show": True, "auto_hide": True, "auto_hide_delay": 300, "tray_icon": False,
            "languages": ["en", "ru"], "current_language": "en", "popup_on_keypress": False,
            "dock_height": 0.4}
    base.update(settings or {})
    (cfg_dir / "settings.json").write_text(json.dumps(base))
    e = dict(env)
    e.update(extra_env or {})
    log = open(WORK / "keyboard.log", "a")
    p = subprocess.Popen([PY, "-m", "linux_keyboard", "--backend", "xtest"], env=e, cwd=str(ROOT),
                         stdout=log, stderr=subprocess.STDOUT)
    procs.append(p)
    ok = wait(lambda: (send("status") or {}).get("atspi") == "running", timeout=15)
    return p, ok


def stop(p):
    send("quit")
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        p.kill()


def x11_dock_strut():
    """Return (types, strut) of the keyboard window if it is a dock with a bottom strut."""
    from Xlib import display
    d = display.Display(DISPLAY)
    root = d.screen().root
    def walk(w):
        for c in w.query_tree().children:
            yield c
            yield from walk(c)
    for wid in walk(root):
        try:
            name = wid.get_wm_name() or ""
        except Exception:  # noqa: BLE001
            continue
        if name != "Linux Keyboard":
            continue
        t = wid.get_full_property(d.intern_atom("_NET_WM_WINDOW_TYPE"), 0)
        s = wid.get_full_property(d.intern_atom("_NET_WM_STRUT_PARTIAL"), 0)
        types = [d.get_atom_name(a) for a in t.value] if t else []
        if "_NET_WM_WINDOW_TYPE_DOCK" in types and s and s.value[3] > 0:
            return types, list(s.value)
    return None


def active_window_name():
    from Xlib import display
    d = display.Display(DISPLAY)
    prop = d.screen().root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), 0)
    if not prop or not prop.value or not prop.value[0]:
        return None
    w = d.create_resource_object("window", prop.value[0])
    return w.get_wm_name()


def active_is_target():
    name = active_window_name()
    return name is None or name == "E2E target"


def screenshot(path):
    from Xlib import X, display
    from PIL import Image
    d = display.Display(DISPLAY)
    root = d.screen().root
    g = root.get_geometry()
    raw = root.get_image(0, 0, g.width, g.height, X.ZPixmap, 0xFFFFFFFF)
    Image.frombytes("RGB", (g.width, g.height), raw.data, "raw", "BGRX").save(path)


def main():
    xvfb = subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(xvfb)
    time.sleep(1.0)
    # a real window manager, so focus behaves like on a desktop (KWin also honours WM_TAKE_FOCUS)
    wm = shutil.which("openbox") or str(ROOT / ".devlibs" / "root" / "usr" / "bin" / "openbox")
    if os.environ.get("E2E_WM", "openbox") == "openbox" and os.path.exists(wm):
        wm_env = dict(env)
        dev = ROOT / ".devlibs" / "root"
        wm_env["XDG_DATA_DIRS"] = f"{dev}/usr/share:/usr/share"
        wm_env["XDG_CONFIG_DIRS"] = f"{dev}/etc/xdg:/etc/xdg"
        procs.append(subprocess.Popen([wm, "--sm-disable"], env=wm_env, stdout=open(WORK / "wm.log", "w"),
                                      stderr=subprocess.STDOUT))
        time.sleep(1.0)
        check("window manager (openbox) running", procs[-1].poll() is None)
    # the keyboard starts first (as with autostart at login), then the application
    kb, ok = start_keyboard()
    check("keyboard started, AT-SPI watcher running", ok, json.dumps(send("status")))
    check("keyboard hidden on start", send("status")["visible"] is False)
    tgt = subprocess.Popen([PY, str(ROOT / "tests" / "e2e" / "target_app.py"), str(STATE)], env=env,
                           stdout=open(WORK / "target.log", "w"), stderr=subprocess.STDOUT)
    procs.append(tgt)
    check("target app started", wait(lambda: STATE.exists() and target()["focus"] == "edit"))

    # --- focus button, then the text field: AT-SPI must show the keyboard
    click_at(270, 110)      # button
    check("non-text focus keeps keyboard hidden", wait(lambda: target()["focus"] == "button")
          and not send("status")["visible"])
    click_at(270, 45)       # line edit
    st = wait(lambda: (s := send("status"))["visible"] and not s["animating"] and s)
    check("auto show on text field focus", st and st["shown_by"] == "auto", json.dumps(st))
    check("docked at bottom edge", st and st["geometry"][1] + st["geometry"][3] == 800 and st["geometry"][2] == 1280,
          str(st and st["geometry"]))
    check("keyboard did not steal focus", target()["focus"] == "edit")
    xp = send("xprops")
    check("window is non-focusable for KWin (input=0, no WM_TAKE_FOCUS)",
          xp.get("input") == 0 and "WM_TAKE_FOCUS" not in xp.get("protocols", []), json.dumps(xp))

    # --- typing with auto-capitalisation (context comes from AT-SPI: empty field)
    tap("h", "i", "space", "w", "o", "r", "l", "d")
    check("typing via XTEST + auto-capitalisation", wait(lambda: target()["text"] == "Hi world"), target()["text"])
    check("text field keeps focus after clicking keys", target()["focus"] == "edit" and active_is_target(),
          f"focus={target()['focus']} active={active_window_name()}")

    # --- suggestions strip + picking a suggestion is covered by unit tests; double space period:
    tap("space", "space")
    check("double-space period", wait(lambda: target()["text"] == "Hi world. "), repr(target()["text"]))

    # --- language switch with one key, Cyrillic via Unicode route
    tap("lang:next")
    check("language switched to ru", send("status")["language"] == "ru")
    tap("п", "р", "и")
    check("Cyrillic input", wait(lambda: target()["text"].endswith("При")), target()["text"])
    tap("lang:next")

    # --- Ctrl+A then Backspace clears the field (Ctrl is a sticky modifier)
    tap("mod:ctrl", "a", "backspace")
    check("Ctrl+A, Backspace", wait(lambda: target()["text"] == ""), repr(target()["text"]))

    # --- arrows: type "ab", Left, "X" -> "aXb"
    tap("mod:shift")        # cancel auto-cap
    tap("mod:shift")
    tap("a", "b", "←", "x")
    check("arrow keys move the cursor", wait(lambda: target()["text"].lower() == "axb"), target()["text"])

    # --- Shift + Home selects, Win+key and F-keys in the Fn menu
    tap("page:fn", "F5")
    check("Fn menu: F5 delivered", wait(lambda: "F5" in target()["keys"]), str(target()["keys"][-3:]))
    tap("mod:ctrl", "Home")
    check("Ctrl + Home from Fn menu", wait(lambda: "Ctrl+Home" in target()["keys"]), str(target()["keys"][-3:]))
    tap("page:main")

    # --- symbols page
    tap("page:symbols", "@", "#", "page:main")
    check("symbols page", wait(lambda: "@#" in target()["text"]), target()["text"])

    # --- gesture typing: glide over h-e-l-l-o with the real mouse
    pts = [find_key(ch) for ch in "hello"]
    xdo("mousemove", str(pts[0]["x"]), str(pts[0]["y"]))
    xdo("mousedown", "1")
    for a, b in zip(pts, pts[1:]):
        for i in range(1, 7):
            xdo("mousemove", str(int(a["x"] + (b["x"] - a["x"]) * i / 6)), str(int(a["y"] + (b["y"] - a["y"]) * i / 6)))
    check("word shown while swiping (live preview)", wait(lambda: send("status")["gesture"] == "hello", timeout=3),
          send("status")["gesture"])
    if os.environ.get("E2E_GESTURE_SHOT"):
        screenshot(os.environ["E2E_GESTURE_SHOT"])
    xdo("mouseup", "1")
    check("gesture typing types a word", wait(lambda: "hello" in target()["text"].lower()), target()["text"])

    # --- floating mode via control socket, geometry remembered
    send("float")
    st = wait(lambda: (s := send("status"))["mode"] == "float" and not s["animating"] and s)
    check("floating mode", st and st["geometry"][2] < 1280, str(st and st["geometry"]))
    tap("z")
    check("typing in floating mode", wait(lambda: "helloz" in target()["text"].lower()), target()["text"])
    screenshot(SHOT)
    send("dock")

    # --- reserve screen space when docked: window type DOCK + _NET_WM_STRUT_PARTIAL
    send("set reserve_space true")
    time.sleep(0.8)
    check("set command over the control socket", send("get reserve_space")["value"] is True)
    check("docked window reserves space (DOCK type + strut)", wait(lambda: x11_dock_strut()), str(x11_dock_strut()))
    send("set reserve_space false")

    # --- manual hide / toggle
    send("hide")
    check("manual hide (animated)", wait(lambda: send("status")["visible"] is False))
    send("toggle")
    check("toggle shows", wait(lambda: send("status")["visible"] is True))

    # --- auto hide when focus moves to a non-text widget (only for auto-shown keyboard)
    send("hide")
    click_at(270, 110)      # button
    click_at(270, 45)       # edit -> auto show
    wait(lambda: send("status")["visible"])
    click_at(270, 110)      # button -> auto hide
    check("auto hide when focus leaves text field", wait(lambda: send("status")["visible"] is False, timeout=5))

    # --- clicking into a field that already has focus shows the keyboard again
    click_at(270, 45)
    wait(lambda: send("status")["visible"])
    send("hide")
    wait(lambda: not send("status")["visible"])
    time.sleep(0.8)
    click_at(36, 45)        # same, already focused field: only the caret moves
    check("click into already focused field shows keyboard", wait(lambda: send("status")["visible"], timeout=5))
    stop(kb)

    # --- Unicode through clipboard paste (no xdotool available for the keyboard)
    click_at(270, 45)
    xdo("key", "ctrl+a", "BackSpace")
    nodo = WORK / "bin"
    nodo.mkdir(exist_ok=True)
    for tool in ("python3",):
        if shutil.which(tool):
            (nodo / tool).symlink_to(shutil.which(tool))
    kb2, ok = start_keyboard({"PATH": str(nodo)}, {"show_on_start": True, "text_input": "unicode",
                                                     "auto_capitalization": False})
    check("restart without xdotool (clipboard paste route)", ok)
    send("show")
    wait(lambda: send("status")["visible"])
    tap("lang:next", "е", "ж")
    check("Unicode via clipboard paste", wait(lambda: target()["text"].endswith("еж")), repr(target()["text"]))
    stop(kb2)


if __name__ == "__main__":
    code = 0
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("e2e run completed without exceptions", False, str(exc))
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(3)
                except subprocess.TimeoutExpired:
                    p.kill()
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\nE2E: {passed}/{len(results)} checks passed; logs in {WORK}; screenshot {SHOT}")
    sys.exit(0 if passed == len(results) else 1)
