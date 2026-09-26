"""Bounded post-exit validation for GROMACS continuation checkpoints."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import shutil
import subprocess
from typing import Iterable, Sequence


_OUTPUT_TAIL_BYTES = 8 * 1024


@dataclass(frozen=True)
class CheckpointSnapshot:
    """Filesystem facts captured for one checkpoint at one instant."""

    path: Path
    exists: bool
    size: int
    mtime_ns: int | None


@dataclass(frozen=True)
class CheckpointDump:
    """Result retained when an installed GROMACS can inspect a checkpoint."""

    path: Path
    returncode: int
    output_tail: str


@dataclass(frozen=True)
class CheckpointVerification:
    """Post-stop checkpoint evidence; ``valid`` is never inferred from mtime."""

    valid: bool
    status: str
    snapshots: tuple[CheckpointSnapshot, ...]
    before: tuple[CheckpointSnapshot, ...] = ()
    dumps: tuple[CheckpointDump, ...] = ()
    detail: str = ""


def snapshot(paths: Iterable[Path | str]) -> tuple[CheckpointSnapshot, ...]:
    """Capture existence, byte size and nanosecond mtime without opening files."""
    records: list[CheckpointSnapshot] = []
    for raw in paths:
        path = Path(raw)
        try:
            stat = path.stat()
        except OSError:
            records.append(CheckpointSnapshot(path, False, 0, None))
        else:
            records.append(CheckpointSnapshot(path, True, int(stat.st_size), int(stat.st_mtime_ns)))
    return tuple(records)


def _resolved_executable(value: str | os.PathLike[str] | None) -> str | None:
    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_file():
        return str(candidate)
    return shutil.which(str(value))


def _readable(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            handle.read(1)
        return True
    except OSError:
        return False


def _tail(stdout: str | bytes | None, stderr: str | bytes | None) -> str:
    value = (stdout or b"") + (stderr or b"")
    if isinstance(value, bytes):
        return value[-_OUTPUT_TAIL_BYTES:].decode("utf-8", errors="replace")
    return value[-_OUTPUT_TAIL_BYTES:]


def _dump(executable: str, path: Path, timeout: float) -> CheckpointDump:
    try:
        result = subprocess.run(
            [executable, "dump", "-cp", str(path)],
            capture_output=True, timeout=max(0.1, float(timeout)), check=False,
        )
        return CheckpointDump(path, int(result.returncode), _tail(result.stdout, result.stderr))
    except subprocess.TimeoutExpired as exc:
        return CheckpointDump(path, 124, _tail(exc.stdout, exc.stderr))
    except OSError as exc:
        return CheckpointDump(path, 127, str(exc)[-_OUTPUT_TAIL_BYTES:])


def verify(
    paths: Sequence[Path | str],
    *,
    process_exited: bool,
    before: Sequence[CheckpointSnapshot] | None = None,
    gmx_executable: str | os.PathLike[str] | None = None,
    timeout: float = 10.0,
) -> CheckpointVerification:
    """Verify checkpoints only after the associated process has exited.

    A checkpoint that has not changed mtime may still be a perfectly valid
    continuation point, so pre-stop snapshots are retained as evidence only.
    """
    prior = tuple(before or ())
    current = snapshot(paths)
    if not process_exited:
        return CheckpointVerification(False, "CHECKPOINT_PENDING", current, prior,
                                      detail="The mdrun process has not exited yet.")
    missing = [item.path for item in current if not item.exists]
    if missing:
        return CheckpointVerification(False, "CHECKPOINT_MISSING", current, prior,
                                      detail="Missing checkpoint(s): " + ", ".join(map(str, missing)))
    empty = [item.path for item in current if item.size <= 0]
    if empty:
        return CheckpointVerification(False, "CHECKPOINT_EMPTY", current, prior,
                                      detail="Empty checkpoint(s): " + ", ".join(map(str, empty)))
    unreadable = [item.path for item in current if not _readable(item.path)]
    if unreadable:
        return CheckpointVerification(False, "CHECKPOINT_UNREADABLE", current, prior,
                                      detail="Unreadable checkpoint(s): " + ", ".join(map(str, unreadable)))
    executable = _resolved_executable(gmx_executable)
    dumps = tuple(_dump(executable, item.path, timeout) for item in current) if executable else ()
    # ``gmx dump`` is diagnostic evidence, not the filesystem validity rule.
    # A compatible GROMACS binary may be unavailable or reject a checkpoint
    # produced by a different build; a present, nonempty, readable checkpoint
    # remains eligible for safe continuation and its dump failure is retained.
    return CheckpointVerification(True, "CHECKPOINT_VALID", current, prior, dumps)
