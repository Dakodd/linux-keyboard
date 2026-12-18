"""Hide -> bring back: every way a hidden keyboard should come back (real AT-SPI, Xvfb + openbox)."""
import os
import struct
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
import run_e2e as E  # noqa: E402  (sets up the isolated environment)

FIFO = E.WORK / "pointer.fifo"
os.mkfifo(FIFO)
EV = struct.Struct("llHHi")


def fake_click(x, y):
    """Real X click + the same click reported by a (fake) pointer device."""
    E.click_at(x, y)
    with open(FIFO, "wb", buffering=0) as f:
        f.write(EV.pack(0, 0, 1, 0x110, 1) + EV.pack(0, 0, 1, 0x110, 0))


def visible():
    return E.send("status")["visible"]


def back_via_bubble():
    """No click detection: the ⌨ button must be there and bring the keyboard back."""
    b = E.wait(lambda: E.send("status")["bubble"], timeout=3)
    if not b:
        return False
    E.click_at(b[0] + b[2] // 2, b[1] + b[3] // 2)
    return E.wait(visible, timeout=3)


def expect_back(mode, name):
    if mode == "click-rule":
        E.check(f"[{mode}] {name}", E.wait(visible, timeout=3))
    else:
        ok = E.wait(visible, timeout=2) or back_via_bubble()
        E.check(f"[{mode}] {name} (by click or the ⌨ button)", ok)


def hide_with_button():
    # the ⌄ button moves while the keyboard slides in: click it only when it has arrived
    st = E.wait(lambda: (s := E.send("status"))["visible"] and not s["animating"] and s, timeout=3) or E.send("status")
    # the ⌄ button sits at the right end of the top panel
    x, y, w, _ = st["geometry"]
    E.click_at(x + w - 14, y + 16)
    return E.wait(lambda: not visible(), timeout=3)


def main():
    xvfb = subprocess.Popen(["Xvfb", E.DISPLAY, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    E.procs.append(xvfb)
    time.sleep(1)
    wm = str(E.ROOT / ".devlibs" / "root" / "usr" / "bin" / "openbox")
    if os.path.exists(wm):
        wm_env = dict(E.env, XDG_DATA_DIRS=f"{E.ROOT}/.devlibs/root/usr/share:/usr/share",
                      XDG_CONFIG_DIRS=f"{E.ROOT}/.devlibs/root/etc/xdg:/etc/xdg")
        E.procs.append(subprocess.Popen([wm, "--sm-disable"], env=wm_env, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL))
        time.sleep(1)
    mode = sys.argv[1] if len(sys.argv) > 1 else "click-rule"
    extra = {"LINUX_KEYBOARD_TEST_POINTER_FIFO": str(FIFO)} if mode == "click-rule" else {}
    kb, ok = E.start_keyboard(extra, {"auto_hide_delay": 200})
    E.check(f"[{mode}] keyboard running", ok)
    tgt = subprocess.Popen([E.PY, str(E.ROOT / "tests" / "e2e" / "target_app.py"), str(E.STATE)], env=E.env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    E.procs.append(tgt)
    E.wait(lambda: E.STATE.exists() and E.target()["focus"] == "edit")
    click = fake_click if mode == "click-rule" else E.click_at

    click(270, 110)                    # button
    click(270, 45)                     # field -> focus event
    E.check(f"[{mode}] shown on focus", E.wait(visible))
    E.tap("h", "i")

    # 1. hidden with ⌄, click elsewhere in the text (caret moves)
    E.check(f"[{mode}] ⌄ hides", hide_with_button())
    time.sleep(0.7)
    click(36, 45)
    E.check(f"[{mode}] 1. back after click that moves the caret", E.wait(visible, timeout=3))

    # 2. hidden with ⌄, click at the same place (caret does not move)
    hide_with_button()
    time.sleep(0.7)
    click(36, 45)
    expect_back(mode, "2. back after click at the same place")

    # the ⌨ button appears only while a text field has focus and the keyboard is hidden
    hide_with_button()
    E.check(f"[{mode}] ⌨ button shown while hidden in a text field", E.wait(lambda: E.send("status")["bubble"], timeout=3))
    click(270, 110)
    E.check(f"[{mode}] ⌨ button gone when focus leaves text fields",
            E.wait(lambda: E.send("status")["bubble"] is None, timeout=3))
    click(270, 45)
    E.wait(visible, timeout=3)

    # 3. hidden with ⌄, focus elsewhere and back
    hide_with_button()
    time.sleep(0.7)
    click(270, 110)
    click(270, 45)
    E.check(f"[{mode}] 3. back after focus leaves and returns", E.wait(visible, timeout=3))

    # 4. auto-hidden, then click into the field
    click(270, 110)
    E.check(f"[{mode}] auto-hidden on button focus", E.wait(lambda: not visible(), timeout=3))
    click(270, 45)
    E.check(f"[{mode}] 4. back after auto-hide", E.wait(visible, timeout=3))

    # 5. empty field: clear it, hide, click into it
    E.xdo("key", "ctrl+a", "BackSpace")
    hide_with_button()
    time.sleep(0.7)
    click(270, 45)
    expect_back(mode, "5. back after click into empty focused field")

    # 6. fast hide/show/hide/show via the control socket
    for cmd in ("hide", "show", "hide", "show"):
        E.send(cmd)
    E.check(f"[{mode}] 6. rapid hide/show ends visible", E.wait(lambda: visible() and not E.send("status")["animating"]))
    E.send("hide")
    E.send("show")
    E.send("hide")
    E.check(f"[{mode}] 6b. rapid show/hide ends hidden", E.wait(lambda: not visible() and not E.send("status")["animating"]))
    time.sleep(0.5)
    E.check(f"[{mode}] 6c. no window left on screen after hide", not window_mapped())
    E.stop(kb)


def window_mapped():
    from Xlib import X, display
    d = display.Display(E.DISPLAY)

    def walk(w):
        for c in w.query_tree().children:
            yield c
            yield from walk(c)
    for w in walk(d.screen().root):
        try:
            if (w.get_wm_name() or "").startswith("Linux Keyboard") and w.get_attributes().map_state == X.IsViewable:
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        E.check("completed without exceptions", False, str(exc))
    finally:
        for p in reversed(E.procs):
            if p.poll() is None:
                p.terminate()
    passed = sum(1 for _, ok, _ in E.results if ok)
    print(f"\nHIDE/RETURN: {passed}/{len(E.results)} passed; logs {E.WORK}")
    sys.exit(0 if passed == len(E.results) else 1)
