"""Command checkpoints are scoped to the effective child environment."""

import json
import sys
from contextlib import nullcontext

import pytest

from workflow.file_identity import exact_analysis_command_scope
from workflow.runner import CommandRunner


@pytest.mark.parametrize("exact_scope", [False, True])
def test_changed_explicit_environment_reexecutes_command(tmp_path, exact_scope):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c",
               "import os,pathlib; pathlib.Path('observable.txt').write_text(os.environ['AUTOGMX_REVIEW_DEFINITION'])"]
    source = tmp_path / "frozen-source.dat"
    source.write_bytes(b"unchanged scientific source")

    def scope():
        return (exact_analysis_command_scope(tmp_path, {}, {"topology": source})
                if exact_scope else nullcontext())

    with scope():
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output],
                   env={"AUTOGMX_REVIEW_DEFINITION": "definition-A"})
    with scope():
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output],
                   env={"AUTOGMX_REVIEW_DEFINITION": "definition-B"})

    assert output.read_text() == "definition-B"
    assert runner.external_command_launches == 2
    assert runner.command_checkpoint_hits == 0


def test_same_effective_environment_reuses_regardless_of_override_order(tmp_path):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c", "import pathlib; pathlib.Path('observable.txt').write_text('ok')"]
    runner.run(command, cwd=tmp_path, expected_outputs=[output],
               env={"AUTOGMX_ENV_A": "a", "AUTOGMX_ENV_B": "b"})
    runner.run(command, cwd=tmp_path, expected_outputs=[output],
               env={"AUTOGMX_ENV_B": "b", "AUTOGMX_ENV_A": "a"})
    assert runner.external_command_launches == 1
    assert runner.command_checkpoint_hits == 1


def test_changed_inherited_environment_reexecutes_command(tmp_path, monkeypatch):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c",
               "import os,pathlib; pathlib.Path('observable.txt').write_text(os.environ['AUTOGMX_INHERITED_REVIEW'])"]
    monkeypatch.setenv("AUTOGMX_INHERITED_REVIEW", "inherited-A")
    runner.run(command, cwd=tmp_path, expected_outputs=[output])
    monkeypatch.setenv("AUTOGMX_INHERITED_REVIEW", "inherited-B")
    runner.run(command, cwd=tmp_path, expected_outputs=[output])
    assert output.read_text() == "inherited-B"
    assert runner.external_command_launches == 2
    assert runner.command_checkpoint_hits == 0


def test_identity_is_digest_only_and_public_apis_agree(tmp_path):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c", "import pathlib; pathlib.Path('observable.txt').write_text('ok')"]
    env = {"AUTOGMX_SECRET_REVIEW_VALUE": "do-not-persist"}
    runner.run(command, cwd=tmp_path, expected_outputs=[output], env=env)
    assert runner.can_resume(command, cwd=tmp_path, expected_outputs=[output], env=env)
    assert runner.inspect_resume_checkpoint(command, cwd=tmp_path, expected_outputs=[output], env=env).reusable
    text = "\n".join(path.read_text(encoding="utf-8") for path in (tmp_path / "logs").glob("*.jsonl"))
    assert "do-not-persist" not in text
    checkpoint_text = "\n".join(path.read_text(encoding="utf-8") for path in runner.command_checkpoints.glob("*.json"))
    assert "do-not-persist" not in checkpoint_text


def test_old_marker_without_environment_identity_is_rejected(tmp_path):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c", "import pathlib; pathlib.Path('observable.txt').write_text('ok')"]
    runner.run(command, cwd=tmp_path, expected_outputs=[output])
    checkpoint = next(runner.command_checkpoints.glob("*.json"))
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    payload["identity"].pop("environment_identity", None)
    checkpoint.write_text(json.dumps(payload), encoding="utf-8")
    assert not runner.can_resume(command, cwd=tmp_path, expected_outputs=[output])
