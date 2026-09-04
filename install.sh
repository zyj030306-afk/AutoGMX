#!/usr/bin/env sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if command -v python3 >/dev/null 2>&1; then
  exec python3 "$ROOT/install.py" "$@"
fi
printf '%s\n' '需要 Python 3.10+ 作为安全引导程序；科学计算环境随后会自动下载到项目私有目录。' >&2
exit 2
