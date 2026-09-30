"""Regression coverage for non-mutating analysis command checkpoint inspection."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from workflow.runner import CheckpointInspection, CommandRunner
from version import __version__


def _counter_command(output_name: str) -> list[str]:
    return [
        sys.executable,
        "-c",
        "from pathlib import Path; "
        f"p=Path({output_name!r}); "
        "p.write_text(str(int(p.read_text()) + 1) if p.exists() and p.read_text() else '1', "
        "encoding='utf-8')",
    ]


def _legacy_checkpoint(runner: CommandRunner, command: list[str], cwd: Path, output: Path) -> Path:
    runner.run(command, cwd=cwd, expected_outputs=[output])
    current = next(runner.command_checkpoints.glob("*.json"))
    payload = json.loads(current.read_text(encoding="utf-8"))
    payload["identity"]["autogmx_version"] = __version__
    legacy = current.with_name("legacy-same-version.json")
    legacy.write_text(json.dumps(payload), encoding="utf-8")
    current.unlink()
    return legacy


def test_checkpoint_inspection_and_legacy_resume_preserve_marker_bytes(tmp_path: Path) -> None:
    output = tmp_path / "count.txt"
    command = _counter_command("count.txt")
    runner = CommandRunner(tmp_path / "logs", resume=True)
    legacy = _legacy_checkpoint(runner, command, tmp_path, output)

    before = {
        path: path.read_bytes()
        for path in runner.command_checkpoints.glob("*.json")
    }
    inspection_runner = CommandRunner(tmp_path / "logs")
    inspection = inspection_runner.inspect_resume_checkpoint(
        command, cwd=tmp_path, expected_outputs=[output],
    )
    after_inspection = {
        path: path.read_bytes()
        for path in runner.command_checkpoints.glob("*.json")
    }

    assert isinstance(inspection, CheckpointInspection)
    assert inspection.reusable
    assert inspection.source_path == legacy
    assert inspection.checkpoint_id
    assert inspection.rejection_reasons == ()
    assert after_inspection == before

    resumed = runner.run(command, cwd=tmp_path, expected_outputs=[output])
    after_resume = {
        path: path.read_bytes()
        for path in runner.command_checkpoints.glob("*.json")
    }
    assert resumed.diagnostics_available
    assert output.read_text(encoding="utf-8") == "1"
    assert after_resume == before


def test_incomplete_output_reruns_and_new_command_publishes_checkpoint(tmp_path: Path) -> None:
    output = tmp_path / "count.txt"
    command = _counter_command("count.txt")
    runner = CommandRunner(tmp_path / "logs", resume=True)

    runner.run(command, cwd=tmp_path, expected_outputs=[output])
    initial_markers = set(runner.command_checkpoints.glob("*.json"))
    assert initial_markers

    output.write_text("", encoding="utf-8")
    inspection = runner.inspect_resume_checkpoint(
        command, cwd=tmp_path, expected_outputs=[output],
    )
    assert not inspection.reusable
    assert inspection.rejection_reasons == ("expected_output_missing_or_empty",)

    runner.run(command, cwd=tmp_path, expected_outputs=[output])
    assert output.read_text(encoding="utf-8") == "1"
    assert set(runner.command_checkpoints.glob("*.json")) == initial_markers
    assert next(iter(initial_markers)).read_bytes()


def test_valid_json_non_object_checkpoint_is_rejected_and_rerun(tmp_path: Path) -> None:
    output = tmp_path / "count.txt"
    command = _counter_command("count.txt")
    runner = CommandRunner(tmp_path / "logs", resume=True)
    runner.run(command, cwd=tmp_path, expected_outputs=[output])
    marker = next(runner.command_checkpoints.glob("*.json"))
    marker.write_text("[]", encoding="utf-8")

    inspection = runner.inspect_resume_checkpoint(
        command, cwd=tmp_path, expected_outputs=[output],
    )
    assert not inspection.reusable
    assert inspection.rejection_reasons == ("checkpoint_not_an_object",)

    runner.run(command, cwd=tmp_path, expected_outputs=[output])
    assert output.read_text(encoding="utf-8") == "2"
    assert isinstance(json.loads(marker.read_text(encoding="utf-8")), dict)
