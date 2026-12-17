#!/usr/bin/env bash
# End-to-end test in Xvfb + private D-Bus session (does not touch your desktop).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${PYTHON:-$(command -v python3)}"
[ -x "$HERE/../../.venv/bin/python" ] && PY="${PYTHON:-$HERE/../../.venv/bin/python}"
# Dev machines without libxcb-cursor0 can provide it in .devlibs (see AGENTS.md)
if [ -d "$HERE/../../.devlibs/root/usr/lib/x86_64-linux-gnu" ]; then
  export LD_LIBRARY_PATH="$HERE/../../.devlibs/root/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
# never let the private session write to the real dconf database
export GSETTINGS_BACKEND=memory
exec dbus-run-session -- "$PY" "$HERE/run_e2e.py" "$@"
