from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import workflow.md_resume as md_resume
from workflow.md_resume import (
    ADOPT_COMPLETED_STAGE,
    BLOCK_RECOVERY,
    CPT_INVALID,
    CPT_MISSING,
    CPT_VALID,
    CPT_VALIDATION_NOT_RUN,
    MD_CHECKPOINT_RECOVERABLE,
    RESTART_CURRENT_STAGE,
    CheckpointValidation,
    build_checkpoint_continuation_command,
    decide_stage_resume,
    validate_checkpoint_for_resume,
)


def validation(state: str, checkpoint: Path) -> CheckpointValidation:
    return CheckpointValidation(state, checkpoint, state)


def test_checkpoint_existence_without_gromacs_is_not_resume_authority(
    tmp_path: Path, monkeypatch,
) -> None:
    checkpoint = tmp_path / "nvt.cpt"
    checkpoint.write_bytes(b"opaque checkpoint bytes")
    monkeypatch.setattr(md_resume, "_resolve_gmx", lambda _value: None)

    result = validate_checkpoint_for_resume(checkpoint, gmx_executable="gmx")
    decision = decide_stage_resume(
        completed_stage=False,
        scientific_identity_matches=True,
        partial_outputs_exist=True,
        checkpoint_validation=result,
    )

    assert result.state == CPT_VALIDATION_NOT_RUN
    assert result.valid is False
    assert decision.action == BLOCK_RECOVERY


def test_corrupt_checkpoint_never_generates_a_resume_command(
    tmp_path: Path, monkeypatch,
) -> None:
    checkpoint = tmp_path / "nvt.cpt"
    checkpoint.write_bytes(b"not a real checkpoint")
    calls: list[list[str]] = []
    monkeypatch.setattr(md_resume, "_resolve_gmx", lambda _value: "gmx")

    def fake_run(command, **_kwargs):
        calls.append(list(command))
        if command[1:] == ["--version"]:
            return SimpleNamespace(returncode=0, stdout=b"GROMACS 2026", stderr=b"")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"invalid checkpoint")

    monkeypatch.setattr(md_resume.subprocess, "run", fake_run)
    result = validate_checkpoint_for_resume(checkpoint, gmx_executable="gmx")
    decision = decide_stage_resume(
        completed_stage=False,
        scientific_identity_matches=True,
        partial_outputs_exist=True,
        checkpoint_validation=result,
    )

    assert calls[-1] == ["gmx", "dump", "-cp", str(checkpoint)]
    assert result.state == CPT_INVALID and result.returncode == 1
    assert decision.action == BLOCK_RECOVERY
    assert decision.may_launch_mdrun is False


def test_valid_checkpoint_preserves_every_original_runtime_argument(
    tmp_path: Path, monkeypatch,
) -> None:
    checkpoint = tmp_path / "nvt.cpt"
    checkpoint.write_bytes(b"checkpoint")
    monkeypatch.setattr(md_resume, "_resolve_gmx", lambda _value: "gmx")
    monkeypatch.setattr(
        md_resume.subprocess,
        "run",
        lambda command, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=b"GROMACS 2026" if command[1:] == ["--version"] else b"checkpoint dump",
            stderr=b"",
        ),
    )

    result = validate_checkpoint_for_resume(checkpoint, gmx_executable="gmx")
    decision = decide_stage_resume(
        completed_stage=False,
        scientific_identity_matches=True,
        partial_outputs_exist=True,
        checkpoint_validation=result,
    )
    original = (
        "gmx", "mdrun", "-deffnm", "nvt", "-ntmpi", "1", "-ntomp", "8",
        "-pin", "on", "-cpt", "5", "-nb", "gpu", "-gpu_id", "0",
    )
    command = build_checkpoint_continuation_command(original, checkpoint)

    assert result.state == CPT_VALID
    assert decision.action == MD_CHECKPOINT_RECOVERABLE
    assert command[: len(original)] == original
    assert command[-3:] == ("-cpi", "nvt.cpt", "-append")


def test_continuation_builder_is_idempotent_and_never_duplicates_resume_flags(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "md.cpt"
    original = ("gmx", "mdrun", "-deffnm", "md", "-cpi", "md.cpt", "-append")

    command = build_checkpoint_continuation_command(original, checkpoint)

    assert command == original
    assert command.count("-cpi") == 1
    assert command.count("-append") == 1


def test_completed_stage_wins_over_leftover_corrupt_checkpoint(tmp_path: Path) -> None:
    checkpoint = tmp_path / "nvt.cpt"
    decision = decide_stage_resume(
        completed_stage=True,
        scientific_identity_matches=True,
        partial_outputs_exist=True,
        checkpoint_validation=validation(CPT_INVALID, checkpoint),
    )

    assert decision.action == ADOPT_COMPLETED_STAGE
    assert decision.may_launch_mdrun is False


def test_no_checkpoint_restarts_only_a_clean_current_stage(tmp_path: Path) -> None:
    checkpoint = tmp_path / "nvt.cpt"
    missing = validation(CPT_MISSING, checkpoint)

    clean = decide_stage_resume(
        completed_stage=False,
        scientific_identity_matches=True,
        partial_outputs_exist=False,
        checkpoint_validation=missing,
    )
    partial = decide_stage_resume(
        completed_stage=False,
        scientific_identity_matches=True,
        partial_outputs_exist=True,
        checkpoint_validation=missing,
    )

    assert clean.action == RESTART_CURRENT_STAGE
    assert clean.may_launch_mdrun is True
    assert partial.action == BLOCK_RECOVERY
    assert partial.may_launch_mdrun is False
