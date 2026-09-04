"""Shared, dependency-free WSL parsing and path helpers.

Both the zero-dependency installer and the scientific workflow import this
module.  Keeping the protocol types and locale-tolerant decoding here prevents
the two layers from drifting while remaining safe to import before the private
Python environment exists.
"""

from __future__ import annotations

import locale
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class WslDistribution:
    """One row returned by ``wsl --list --verbose``."""

    name: str
    version: int | None = None
    default: bool = False
    state: str | None = None


def decode_wsl_output(value: str | bytes | bytearray | None) -> str:
    """Decode WSL output from localized Windows consoles.

    ``wsl.exe`` commonly emits UTF-16LE when captured as bytes, but some Windows
    builds and test doubles return UTF-8 or an already decoded string.  A NUL
    density check avoids interpreting ordinary UTF-8 as UTF-16.
    """

    if value is None:
        return ""
    if isinstance(value, str):
        return value.replace("\ufeff", "").replace("\x00", "")
    raw = bytes(value)
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or raw.count(b"\x00") >= max(2, len(raw) // 5):
        for encoding in ("utf-16", "utf-16-le"):
            try:
                return raw.decode(encoding).replace("\ufeff", "").replace("\x00", "")
            except UnicodeDecodeError:
                continue
    encodings = ["utf-8-sig", locale.getpreferredencoding(False), "gb18030"]
    for encoding in encodings:
        try:
            return raw.decode(encoding).replace("\ufeff", "").replace("\x00", "")
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace").replace("\x00", "")


def _ignored(name: str, ignored_names: Iterable[str]) -> bool:
    ignored = {str(item).strip().lower() for item in ignored_names}
    return name.strip().lower() in ignored


def parse_wsl_list_verbose(
    text: str | bytes,
    *,
    ignored_names: Iterable[str] = ("docker-desktop", "docker-desktop-data"),
) -> list[WslDistribution]:
    """Parse localized ``wsl --list --verbose`` output.

    Only the final numeric WSL version is language-independent.  The first
    token is the registered distribution name and any middle text is retained
    as the localized state without making decisions from it.
    """

    rows: list[WslDistribution] = []
    for raw_line in decode_wsl_output(text).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        default = line.startswith("*")
        if default:
            line = line[1:].strip()
        fields = line.split()
        if len(fields) < 2 or fields[-1] not in {"1", "2"}:
            continue
        name = fields[0].strip()
        if not name or _ignored(name, ignored_names):
            continue
        rows.append(
            WslDistribution(
                name=name,
                version=int(fields[-1]),
                default=default,
                state=" ".join(fields[1:-1]).strip() or None,
            )
        )
    return rows


def parse_wsl_list_quiet(
    text: str | bytes,
    *,
    ignored_names: Iterable[str] = ("docker-desktop", "docker-desktop-data"),
) -> list[WslDistribution]:
    """Parse ``wsl --list --quiet`` output when verbose output is unavailable."""

    rows: list[WslDistribution] = []
    seen: set[str] = set()
    for raw_line in decode_wsl_output(text).splitlines():
        line = raw_line.strip()
        default = line.startswith("*")
        name = line[1:].strip() if default else line
        key = name.lower()
        if not name or key in seen or _ignored(name, ignored_names):
            continue
        seen.add(key)
        rows.append(WslDistribution(name=name, version=None, default=default))
    return rows


_WINDOWS_DRIVE = re.compile(r"^(?:\\\\\?\\)?([A-Za-z]):[\\/]*(.*)$")


def manual_windows_to_wsl_path(path: str | os.PathLike[str]) -> str:
    """Convert a drive-letter Windows path to the deterministic ``/mnt`` form."""

    value = str(Path(path)) if isinstance(path, Path) else str(path)
    if value.startswith("/"):
        return value
    match = _WINDOWS_DRIVE.match(value)
    if not match:
        return value.replace("\\", "/")
    drive, remainder = match.groups()
    normalized = remainder.replace("\\", "/").lstrip("/")
    return f"/mnt/{drive.lower()}/{normalized}" if normalized else f"/mnt/{drive.lower()}"

