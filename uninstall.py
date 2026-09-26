#!/usr/bin/env python3
"""Uninstall AutoGMX: remove shortcuts, the Add/Remove Programs entry, the PATH
block, and (optionally) the private runtime directory.

Safe by design: it never deletes a filesystem root, a drive root, or the user's
home directory, and it only removes the runtime prefix that the install recorded.
On Windows the runtime tree is deleted by the generated ``Uninstall-AutoGMX.cmd``
(so the running interpreter is not deleted underneath itself); ``--no-runtime-
delete`` lets that wrapper do the final ``rmdir``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

from installer.common import InstallerError, validate_private_directory

ROOT = Path(os.environ.get("AUTOGMX_APP_ROOT", Path(__file__).resolve().parent)).expanduser().resolve()
DEFAULT_PREFIX = ROOT / "runtime"


def _refuse_dangerous(path: Path) -> None:
    try:
        validate_private_directory(path, "待删除运行环境目录")
    except InstallerError as exc:
        raise SystemExit(str(exc)) from exc


def _remove_profile_block() -> list[str]:
    changed: list[str] = []
    try:
        from installer.path_configurator import _MARKER, _MARKER_END
    except Exception:  # noqa: BLE001
        return changed
    pattern = re.compile(rf"{re.escape(_MARKER)}.*?{re.escape(_MARKER_END)}\n?", re.S)
    home = Path(os.environ.get("HOME") or Path.home())
    for name in (".bashrc", ".profile"):
        profile = home / name
        if not profile.is_file():
            continue
        try:
            text = profile.read_text(encoding="utf-8", errors="replace")
            new = pattern.sub("", text)
            if new != text:
                profile.write_text(new, encoding="utf-8")
                changed.append(str(profile))
        except OSError:
            continue
    return changed


def command_uninstall(args: argparse.Namespace) -> int:
    prefix = Path(args.prefix).expanduser().resolve()
    removed: dict[str, object] = {
        "shortcuts": [], "desktop": None, "registry": False, "profile": [], "runtime": None,
    }
    try:
        from installer import shortcuts
        if os.name == "nt":
            removed["shortcuts"] = shortcuts.remove_windows_shortcuts()
            removed["registry"] = shortcuts.unregister_windows_uninstall()
        # Also remove a POSIX/WSL desktop entry when present.  A source tree can
        # be reused across Windows and WSL, so cleanup must not depend solely on
        # the host running the uninstaller.
        home = Path(os.environ.get("HOME") or Path.home())
        entry = home / ".local" / "share" / "applications" / "autogmx.desktop"
        if entry.is_file():
            entry.unlink()
            removed["desktop"] = str(entry)
    except Exception as exc:  # noqa: BLE001 - continue removing what we can
        removed["shortcut_error"] = str(exc)

    removed["profile"] = _remove_profile_block()

    if not args.no_runtime_delete:
        _refuse_dangerous(prefix)
        if prefix.is_dir():
            shutil.rmtree(prefix, ignore_errors=True)
            removed["runtime"] = str(prefix)

    print(json.dumps({"uninstalled": removed, "note": "AutoGMX 已卸载。"}, indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AutoGMX 卸载器")
    parser.add_argument("--prefix", default=str(DEFAULT_PREFIX), help="运行环境目录（安装时的 --prefix）")
    parser.add_argument("--yes", action="store_true", help="跳过确认")
    parser.add_argument("--no-runtime-delete", action="store_true",
                        help="不删除运行环境目录（由 Uninstall-AutoGMX.cmd 在解释器退出后删除）")
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    if not args.yes and sys.stdin.isatty():
        answer = input(f"确认卸载 AutoGMX 并删除 {args.prefix}？[y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            print("已取消。")
            return 1
    return command_uninstall(args)


if __name__ == "__main__":
    raise SystemExit(main())
