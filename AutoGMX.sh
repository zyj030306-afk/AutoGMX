#!/usr/bin/env sh
# AutoGMX - one step, no EXE. First run opens the graphical installer (when a
# desktop/tkinter is available, same visual flow as 0.5.4), otherwise installs
# in place from the console; then it opens the app. Later runs open the app.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export AUTOGMX_APP_ROOT="$ROOT"

PY=${AUTOGMX_BOOTSTRAP_PYTHON:-python3}
if ! command -v "$PY" >/dev/null 2>&1; then
    echo "AutoGMX needs Python 3.10+ (python3) to bootstrap. Please install it first." >&2
    exit 2
fi

if [ ! -f "$ROOT/runtime/install/installation.json" ]; then
    if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && "$PY" -c "import tkinter" >/dev/null 2>&1; then
        # Graphical installer wizard (system scan, live log, then opens the app).
        exec "$PY" "$ROOT/visual_installer.py"
    fi
    echo "First run: installing the AutoGMX private environment into $ROOT/runtime (online only this once)..."
    "$PY" "$ROOT/install.py" install --yes "$@"
fi

exec "$PY" "$ROOT/launcher.py" gui
