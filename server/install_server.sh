#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'EOF'
Usage: install_server.sh [--prefix PATH] [--gmx PATH] [--python PATH] [--no-deps]

Install the AutoGMX CLI workflow into a Linux user-space prefix.
EOF
}

PREFIX="${AUTOGMX_SERVER_PREFIX:-$HOME/autogmx-runtime}"
PYTHON_BIN="${AUTOGMX_PYTHON:-python3}"
GMX_PATH="${AUTOGMX_GMX:-}"
NO_DEPS=0
while (($#)); do
  case "$1" in
    --prefix) PREFIX="$2"; shift 2 ;;
    --gmx) GMX_PATH="$2"; shift 2 ;;
    --python) PYTHON_BIN="$2"; shift 2 ;;
    --no-deps) NO_DEPS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

SOURCE_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PREFIX=$(mkdir -p "$PREFIX" && CDPATH= cd -- "$PREFIX" && pwd)
SOURCE_DEST="$PREFIX/share/autogmx-source"
VENV="$PREFIX/venv"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "ERROR: Python 3.10+ not found: $PYTHON_BIN" >&2
  exit 2
fi
PY_VERSION=$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "ERROR: AutoGMX requires Python 3.10+, found $PY_VERSION" >&2
  exit 2
fi
if [[ -n "$GMX_PATH" && ! -x "$GMX_PATH" ]]; then
  echo "ERROR: GROMACS executable is not executable: $GMX_PATH" >&2
  exit 2
fi

rm -rf "$SOURCE_DEST"
mkdir -p "$SOURCE_DEST" "$PREFIX/bin" "$PREFIX/etc"
if command -v rsync >/dev/null 2>&1; then
  rsync -a \
    --exclude 'runtime/' --exclude '__pycache__/' --exclude '.pytest_cache/' \
    --exclude '*.pyc' --exclude '*.pyo' --exclude '*.gro' --exclude '*.xtc' \
    --exclude '*.trr' --exclude 'dist/' --exclude '.autogmx_preview_sessions/' \
    "$SOURCE_ROOT/" "$SOURCE_DEST/"
else
  cp -a "$SOURCE_ROOT/." "$SOURCE_DEST/"
  rm -rf "$SOURCE_DEST/runtime" "$SOURCE_DEST/dist" "$SOURCE_DEST/.pytest_cache" \
    "$SOURCE_DEST/.autogmx_preview_sessions"
  find "$SOURCE_DEST" -type d -name __pycache__ -prune -exec rm -rf {} +
  find "$SOURCE_DEST" -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '*.gro' -o -name '*.xtc' -o -name '*.trr' \) -delete
fi

"$PYTHON_BIN" -m venv "$VENV"
PY="$VENV/bin/python"
"$PY" -m pip install --upgrade pip >/dev/null
if ((NO_DEPS)); then
  "$PY" -m pip install --no-deps -e "$SOURCE_DEST"
else
  "$PY" -m pip install -r "$SOURCE_DEST/server/requirements-server.txt"
  "$PY" -m pip install --no-deps -e "$SOURCE_DEST"
fi

cat > "$PREFIX/etc/autogmx-server.env" <<EOF
export AUTOGMX_SERVER_PREFIX=$(printf '%q' "$PREFIX")
export AUTOGMX_SOURCE_ROOT=$(printf '%q' "$SOURCE_DEST")
export AUTOGMX_GMX=$(printf '%q' "$GMX_PATH")
EOF
cp "$SOURCE_DEST/server/autogmx-server" "$PREFIX/bin/autogmx-server"
cp "$SOURCE_DEST/server/doctor.sh" "$PREFIX/bin/autogmx-doctor"
cp "$SOURCE_DEST/server/run_autogmx.sh" "$PREFIX/bin/autogmx-run"
chmod +x "$PREFIX/bin/autogmx-server" "$PREFIX/bin/autogmx-doctor" "$PREFIX/bin/autogmx-run"

if [[ -n "$GMX_PATH" ]]; then
  echo "Configured GROMACS: $GMX_PATH"
fi
echo "AutoGMX server installation complete: $PREFIX"
echo "Next: $PREFIX/bin/autogmx-doctor"
