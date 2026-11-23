#!/usr/bin/env sh
# AutoGMX - open the graphical installer or reuse an installed desktop runtime.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export AUTOGMX_APP_ROOT="$ROOT"
export AUTOGMX_RUNTIME_PREFIX="${AUTOGMX_RUNTIME_PREFIX:-$ROOT/runtime}"

PY=${AUTOGMX_BOOTSTRAP_PYTHON:-python3}
if ! command -v "$PY" >/dev/null 2>&1; then
    echo "AutoGMX needs Python 3.10+ (python3) to bootstrap. Please install it first." >&2
    exit 2
fi

if [ -f "$AUTOGMX_RUNTIME_PREFIX/install/installation.json" ] || (
    cd "$ROOT"
    "$PY" -c 'import sys; from installer.runtime_pointer import resolve_runtime; sys.exit(resolve_runtime(sys.argv[1]) is None)' "$AUTOGMX_RUNTIME_PREFIX"
); then
    exec "$PY" "$ROOT/launcher.py" gui
fi

if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && "$PY" -c "import tkinter" >/dev/null 2>&1; then
    exec "$PY" "$ROOT/visual_installer.py"
fi

printf '%s\n' 'First-time desktop setup needs a graphical session and Python with Tk.' >&2
printf '%s\n' 'For terminal setup, run ./install.sh plan, then ./install.sh install to review and confirm.' >&2
exit 2
