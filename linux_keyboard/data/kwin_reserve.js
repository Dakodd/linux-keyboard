/*
 * Linux Keyboard — KWin script (KWin 6 / Plasma 6, Wayland and X11).
 *
 * Reserves screen space for the docked keyboard: while the keyboard window
 * (caption "Linux Keyboard [dock]") is mapped, normal windows on the same
 * screen that it would cover are moved up (and shrunk if needed). They follow
 * the keyboard's top edge while it slides in or out and get their original
 * geometry back when the keyboard is hidden. Windows the user moves meanwhile
 * are left alone.
 *
 * Loaded at runtime over D-Bus by the keyboard (org.kde.KWin /Scripting),
 * unloaded when the keyboard quits. Nothing is installed or persisted.
 */
const MARK = "Linux Keyboard";
const DOCK_TAG = "[dock]";
const MIN_HEIGHT = 120;

let keyboard = null;
let lastReport = "";

// tell the keyboard what the script is doing (shown by `linux-keyboard diagnose`)
function report(msg) {
    if (msg === lastReport) { return; }
    lastReport = msg;
    if (typeof callDBus === "function") {
        callDBus("io.github.LinuxKeyboard", "/Keyboard", "io.github.LinuxKeyboard", "report", String(msg));
    }
}

function sameOutput(a, b) {
    if (!a || !b) { return true; }
    if (a === b) { return true; }
    return a.name !== undefined && a.name === b.name;
}
// internalId -> {orig: rect, applied: rect, window}
const tracked = {};

function rect(r) { return { x: r.x, y: r.y, width: r.width, height: r.height }; }
function sameRect(a, b) {
    return a && b && Math.abs(a.x - b.x) < 2 && Math.abs(a.y - b.y) < 2 &&
        Math.abs(a.width - b.width) < 2 && Math.abs(a.height - b.height) < 2;
}
function isKeyboard(w) {
    return w && typeof w.caption === "string" && w.caption.indexOf(MARK) === 0 &&
        w.caption.indexOf("Settings") < 0;
}
function docked(w) { return isKeyboard(w) && w.caption.indexOf(DOCK_TAG) >= 0; }

function candidates() {
    const list = workspace.windowList ? workspace.windowList() : workspace.clientList();
    return list.filter(function (w) {
        return w && !isKeyboard(w) && w.normalWindow && !w.minimized && !w.fullScreen &&
            w.moveable !== false && (!keyboard || sameOutput(w.output, keyboard.output));
    });
}

function key(w) { return String(w.internalId); }

function adjust() {
    try {
        adjustUnsafe();
    } catch (e) {
        report("error: " + e);
    }
}

function adjustUnsafe() {
    if (!keyboard || !docked(keyboard)) { restoreAll(); return; }
    const kb = keyboard.frameGeometry;
    const area = workspace.clientArea(KWin.MaximizeArea, keyboard.output, workspace.currentDesktop);
    const fromBottom = kb.y + kb.height / 2 > area.y + area.height / 2;
    candidates().forEach(function (w) {
        const id = key(w);
        let t = tracked[id];
        if (t && !sameRect(w.frameGeometry, t.applied)) {   // moved by the user: forget it
            delete tracked[id];
            t = null;
        }
        const g = t ? t.orig : rect(w.frameGeometry);
        let target = rect(g);
        if (fromBottom) {
            const limit = kb.y;
            if (g.y + g.height > limit) {
                target.y = Math.max(area.y, Math.min(g.y, limit - g.height));
                target.height = Math.max(MIN_HEIGHT, Math.min(g.height, limit - target.y));
            }
        } else {
            const limit = kb.y + kb.height;
            if (g.y < limit) {
                target.y = limit;
                target.height = Math.max(MIN_HEIGHT, Math.min(g.height, area.y + area.height - limit));
            }
        }
        if (sameRect(target, g)) {
            if (t) { restore(id); }
            return;
        }
        if (!t) {
            t = tracked[id] = { orig: g, applied: null, window: w };
        }
        if (typeof w.setMaximize === "function" && sameRect(g, area)) {
            t.wasMaximized = true;
            w.setMaximize(false, false);
        }
        w.frameGeometry = target;
        t.applied = rect(w.frameGeometry);
    });
    report("keyboard top " + Math.round(kb.y) + ", windows moved: " + Object.keys(tracked).length);
}

function restore(id) {
    const t = tracked[id];
    delete tracked[id];
    if (!t || !t.window) { return; }
    try {
        if (sameRect(t.window.frameGeometry, t.applied)) {
            if (t.wasMaximized && typeof t.window.setMaximize === "function") {
                t.window.setMaximize(true, true);
            } else {
                t.window.frameGeometry = t.orig;
            }
        }
    } catch (e) { /* window already gone */ }
}

function restoreAll() { Object.keys(tracked).forEach(restore); }

function attach(w) {
    if (!isKeyboard(w)) {
        if (keyboard) { adjust(); }
        return;
    }
    keyboard = w;
    report("keyboard window found: " + w.caption);
    w.frameGeometryChanged.connect(adjust);
    if (w.captionChanged) { w.captionChanged.connect(adjust); }
    adjust();
}

workspace.windowAdded.connect(attach);
workspace.windowRemoved.connect(function (w) {
    if (w === keyboard) {
        keyboard = null;
        restoreAll();
        report("keyboard hidden, windows restored");
    } else if (w) {
        delete tracked[key(w)];
    }
});
(workspace.windowList ? workspace.windowList() : workspace.clientList()).forEach(function (w) {
    if (isKeyboard(w)) { attach(w); }
});
report("script running");
