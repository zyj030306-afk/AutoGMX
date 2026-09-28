"""Content normalizations applied only to portable release archives."""

from __future__ import annotations

import re
from pathlib import Path


_LOCAL_CHECKOUT_METADATA = re.compile(
    r"(?im)^(?P<prefix>\s*(?:source tree|source root|source directory)\s*:\s*)"
    r"(?:`[^`\r\n]+`|[^\r\n]+)(?P<suffix>\s*)$"
)
_MACHINE_GROMACS_BINARY = re.compile(
    r"/data/Software/gromacs-gpu-2020\.3/bin/gmx_mpi",
    flags=re.IGNORECASE,
)
_WINDOWS_USER_HOME = re.compile(
    r"(?i)\b[A-Z]:[\\/]Users[\\/][^\\/\r\n]+",
)
_WINDOWS_DRIVE_ROOT = re.compile(r"(?i)\b[A-Z]:(?P<separator>[\\/])")
_POSIX_USER_HOME = re.compile(r"(?<!\w)/home/[^/\s`'\"\\]+")


def sanitized_archive_payload(path: Path) -> bytes | None:
    """Return generalized UTF-8 Markdown/text bytes, or ``None`` if unchanged.

    Historical reports remain unchanged in the working tree. Local checkout
    metadata is generalized only in distributable archives.
    """

    path = Path(path)
    if path.suffix.lower() not in {".md", ".txt"}:
        return None
    try:
        original = path.read_bytes()
        text = original.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    normalized = _LOCAL_CHECKOUT_METADATA.sub(
        lambda match: (
            f"{match.group('prefix')}`[local source checkout]`"
            f"{match.group('suffix')}"
        ),
        text,
    )
    normalized = _MACHINE_GROMACS_BINARY.sub(
        "[configured GROMACS 2020.3 binary path]", normalized,
    )
    # Historical plans/reports include local sample paths. Preserve their
    # surrounding evidence in the checkout but make distributed copies portable.
    normalized = _WINDOWS_USER_HOME.sub("[local Windows user home]", normalized)
    normalized = _WINDOWS_DRIVE_ROOT.sub(
        lambda match: "[local Windows drive]" + match.group("separator"), normalized,
    )
    normalized = _POSIX_USER_HOME.sub("/home/[user]", normalized)
    payload = normalized.encode("utf-8")
    return payload if payload != original else None
