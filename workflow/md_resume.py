"""Fail-closed GROMACS checkpoint validation and resume decisions.

Filesystem facts are deliberately kept separate from the pure recovery
decision.  A non-empty ``.cpt`` is evidence that a checkpoint may exist; it
is not evidence that the selected GROMACS can read it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import shutil
import subprocess
from typing import Sequence


_OUTPUT_TAIL_BYTES = 8 * 1024

CPT_MISSING = "CPT_MISSING"
CPT_INVALID = "CPT_INVALID"
CPT_VALIDATION_NOT_RUN = "CPT_GROMACS_VALIDATION_NOT_RUN"
CPT_VALID = "CPT_GROMACS_VALID"

ADOPT_COMPLETED_STAGE = "ADOPT_COMPLETED_STAGE"
MD_CHECKPOINT_RECOVERABLE = "MD_CHECKPOINT_RECOVERABLE"
RESTART_CURRENT_STAGE = "RESTART_CURRENT_STAGE_FROM_BEGINNING"
BLOCK_RECOVERY = "BLOCK_RECOVERY"


@dataclass(frozen=True)
class CheckpointValidation:
    """Evidence from validating one checkpoint with the selected GROMACS."""

    state: str
    checkpoint: Path
    detail: str
    gmx_executable: str | None = None
    gmx_version: str | None = None
    command: tuple[str, ...] = ()
    returncode: int | None = None
    stdout_tail: str = ""
    stderr_tail: str = ""

    @property
    def valid(self) -> bool:
        return self.state == CPT_VALID


@dataclass(frozen=True)
class StageResumeDecision:
    """Pure decision result; this object never mutates stage outputs."""

    action: str
    detail: str
    checkpoint: Path | None = None

    @property
    def may_launch_mdrun(self) -> bool:
        return self.action in {MD_CHECKPOINT_RECOVERABLE, RESTART_CURRENT_STAGE}


def _tail(value: str | bytes | None) -> str:
    if isinstance(value, bytes):
        return value[-_OUTPUT_TAIL_BYTES:].decode("utf-8", errors="replace")
    return str(value or "")[-_OUTPUT_TAIL_BYTES:]


def _resolve_gmx(value: str | os.PathLike[str] | None) -> str | None:
    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_file():
        return str(candidate.resolve())
    return shutil.which(str(value))


def validate_checkpoint_for_resume(
    checkpoint: Path | str,
    *,
    gmx_executable: str | os.PathLike[str] | None,
    timeout: float = 10.0,
) -> CheckpointValidation:
    """Require ``gmx dump -cp`` success before authorizing continuation.

    When GROMACS is unavailable the result is explicitly NOT RUN.  Callers
    that need semantic checkpoint validity must treat that state as a block.
    """

    path = Path(checkpoint)
    try:
        stat = path.stat()
    except OSError:
        return CheckpointValidation(
            CPT_MISSING, path, f"Checkpoint is missing: {path}",
        )
    if stat.st_size <= 0:
        return CheckpointValidation(
            CPT_INVALID, path, f"Checkpoint is empty: {path}",
        )
    try:
        with path.open("rb") as handle:
            handle.read(1)
    except OSError as exc:
        return CheckpointValidation(
            CPT_INVALID, path, f"Checkpoint is unreadable: {path}: {exc}",
        )

    executable = _resolve_gmx(gmx_executable)
    if executable is None:
        return CheckpointValidation(
            CPT_VALIDATION_NOT_RUN,
            path,
            "Selected GROMACS executable is unavailable; checkpoint semantics were not validated.",
        )

    bounded_timeout = max(0.1, float(timeout))
    version_text: str | None = None
    try:
        version_result = subprocess.run(
            [executable, "--version"], capture_output=True,
            timeout=bounded_timeout, check=False,
        )
        version_text = (_tail(version_result.stdout) + _tail(version_result.stderr)).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        version_text = f"unavailable: {type(exc).__name__}: {exc}"

    command = (executable, "dump", "-cp", str(path))
    try:
        result = subprocess.run(
            list(command), capture_output=True, timeout=bounded_timeout, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return CheckpointValidation(
            CPT_INVALID, path,
            f"GROMACS checkpoint validation timed out after {bounded_timeout:g} seconds.",
            executable, version_text, command, 124,
            _tail(exc.stdout), _tail(exc.stderr),
        )
    except OSError as exc:
        return CheckpointValidation(
            CPT_INVALID, path, f"GROMACS checkpoint validation could not run: {exc}",
            executable, version_text, command, 127, "", str(exc),
        )

    returncode = int(result.returncode)
    stdout_tail = _tail(result.stdout)
    stderr_tail = _tail(result.stderr)
    if returncode != 0:
        return CheckpointValidation(
            CPT_INVALID, path,
            f"GROMACS rejected checkpoint with exit code {returncode}.",
            executable, version_text, command, returncode,
            stdout_tail, stderr_tail,
        )
    return CheckpointValidation(
        CPT_VALID, path, "GROMACS successfully parsed the checkpoint.",
        executable, version_text, command, returncode,
        stdout_tail, stderr_tail,
    )


def decide_stage_resume(
    *,
    completed_stage: bool,
    scientific_identity_matches: bool,
    partial_outputs_exist: bool,
    checkpoint_validation: CheckpointValidation,
) -> StageResumeDecision:
    """Classify one stopped stage without touching any production output."""

    if completed_stage:
        return StageResumeDecision(
            ADOPT_COMPLETED_STAGE,
            "Completion evidence takes precedence over a leftover checkpoint.",
        )
    if not scientific_identity_matches:
        return StageResumeDecision(
            BLOCK_RECOVERY,
            "Current scientific identity differs from the interrupted stage.",
        )
    if checkpoint_validation.state == CPT_VALID:
        return StageResumeDecision(
            MD_CHECKPOINT_RECOVERABLE,
            checkpoint_validation.detail,
            checkpoint_validation.checkpoint,
        )
    if checkpoint_validation.state == CPT_MISSING and not partial_outputs_exist:
        return StageResumeDecision(
            RESTART_CURRENT_STAGE,
            "No stage outputs or checkpoint exist; a clean current-stage start is safe.",
        )
    return StageResumeDecision(
        BLOCK_RECOVERY,
        checkpoint_validation.detail
        if checkpoint_validation.state != CPT_MISSING
        else "Partial stage outputs exist without a valid checkpoint; destructive restart is blocked.",
    )


def build_checkpoint_continuation_command(
    original_command: Sequence[str | os.PathLike[str]], checkpoint: Path | str,
) -> tuple[str, ...]:
    """Add an idempotent continuation suffix without changing runtime policy."""

    command = tuple(str(part) for part in original_command)
    cpt_value = Path(checkpoint).name
    if command.count("-cpi") > 1 or command.count("-append") > 1:
        raise ValueError("Ambiguous duplicate GROMACS continuation flags")
    if "-noappend" in command:
        raise ValueError("Refusing checkpoint continuation with -noappend")
    if "-cpi" in command:
        index = command.index("-cpi")
        if index + 1 >= len(command) or command[index + 1] != cpt_value:
            raise ValueError("Existing -cpi does not reference the selected checkpoint")
        result = command
    else:
        result = (*command, "-cpi", cpt_value)
    if "-append" not in result:
        result = (*result, "-append")
    return result
