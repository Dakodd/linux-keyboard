#!/usr/bin/env bash
# Runs every automated check: unit + GUI tests, KDE D-Bus mock test, end-to-end test in Xvfb.
set -uo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"; [ -x .venv/bin/python ] && PY=.venv/bin/python
LIBS=.devlibs/root/usr/lib/x86_64-linux-gnu
[ -d "$LIBS" ] && export LD_LIBRARY_PATH="$PWD/$LIBS${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
rc=0
export GSETTINGS_BACKEND=memory   # keep test sessions away from the real dconf database
echo "== unit + GUI tests (pytest, offscreen Qt)"
QT_QPA_PLATFORM=offscreen "$PY" -m pytest -q -p no:cacheprovider tests 2>&1 | grep -v "plugin does not support" || rc=1
echo "== KDE layout sync against a mock org.kde.keyboard (private D-Bus)"
dbus-run-session -- "$PY" -W ignore tests/e2e/kde_dbus_test.py 2>/dev/null || rc=1
echo "== end-to-end in Xvfb (real X server, XTEST, AT-SPI)"
PYTHON="$PY" tests/e2e/run_e2e.sh 2>/dev/null | grep -E "^(PASS|FAIL|E2E)" || rc=1
echo "== hide -> bring back scenarios (with and without the click rule)"
for m in click-rule no-rule; do
  E2E_DISPLAY=:9$([ "$m" = no-rule ] && echo 1 || echo 0) dbus-run-session -- "$PY" tests/e2e/hide_return_test.py "$m" 2>/dev/null \
    | grep -E "^(FAIL|HIDE)" || rc=1
done
exit $rc
