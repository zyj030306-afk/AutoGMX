"""Read-only task admission for GUI presentation and launch callbacks."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TaskReadiness:
    reasons: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return not self.reasons

    @classmethod
    def evaluate(cls, *checks: tuple[bool, str]) -> TaskReadiness:
        return cls(tuple(reason for allowed, reason in checks if not allowed))

    def describe(self, ready: str = "可以开始。") -> str:
        return " · ".join(self.reasons) if self.reasons else ready


def file_stamp(path: str | Path | None) -> tuple | None:
    """A cheap cache identity for programs and inputs; not scientific evidence."""
    if not path:
        return None
    try:
        target = Path(path).expanduser().resolve(strict=True)
        stat = target.stat()
        if not target.is_file():
            return None
        return str(target), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
    except (OSError, ValueError):
        return None


def executable_stamp(command: str) -> tuple | None:
    return file_stamp(shutil.which(command) or command)


def usable_output_parent(path: str) -> bool:
    """Reject missing fields and paths with a file in their parent chain."""
    if not path.strip():
        return False
    try:
        directory = Path(path).expanduser().absolute()
        existing = next((candidate for candidate in (directory, *directory.parents) if candidate.exists()), None)
        return existing is not None and existing.is_dir() and os.access(existing, os.W_OK)
    except (OSError, ValueError):
        return False
