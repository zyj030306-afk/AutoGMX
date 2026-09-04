#!/usr/bin/env sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if ! command -v python3 >/dev/null 2>&1; then
  printf '%s\n' 'Python 3.10+ is required to open the graphical installer.' >&2
  exit 2
fi
if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
  printf '%s\n' 'tkinter is missing. On Debian/Ubuntu install python3-tk, then run this script again.' >&2
  exit 2
fi
exec python3 "$ROOT/visual_installer.py"
