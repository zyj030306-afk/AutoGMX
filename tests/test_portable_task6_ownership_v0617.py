from __future__ import annotations

import importlib.util
import json
import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.execution import (
    CancelResult,
    LocalBackend,
    SubmissionResult,
    admit_worker_execution,
    record_authoritative_execution,
    transition_worker_execution,
)
from server.portable_bundle import (
    build_execution_plan,
    build_job_spec,
    default_server_profile,
    prepare_effective_execution_snapshot,
)
from workflow.runner import CommandRunner
from workflow.project_lock import project_run_lock
from workflow.state_machine.store import WorkflowStore


ROOT = Path(__file__).resolve().parents[1]


def _load_runner():
    path = ROOT / "server/bundle_templates/bundle_runner.py"
    spec = importlib.util.spec_from_file_location("portable_task6_runner", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = _load_runner()


def _authority(root: Path, *, instance: str = "attempt-1", job_id: str = "42") -> dict:
    profile = default_server_profile()
    profile["scheduler"] = "slurm"
    project = {"project": {"name": "task6"}}
    plan = build_execution_plan(project, profile, execution_instance_id=instance, project_id="project-1")
    spec = build_job_spec(project, profile, plan, bundle_root=root)
    record_authoritative_execution(
        root, execution_instance_id=instance, project_id=plan.project_id,
        scheduler="slurm", backend="slurm", job_id=None, state="SUBMITTING",
        submission={}, execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )
    result = SubmissionResult("slurm", job_id, "SUBMITTED")
    evidence = prepare_effective_execution_snapshot(
        plan, spec, resolved_environment={}, profile_digest="a" * 64,
        bootstrap_digest="b" * 64,
    )
    return record_authoritative_execution(
        root, execution_instance_id=instance, project_id=plan.project_id,
        scheduler="slurm", backend="slurm", job_id=job_id, state="SUBMITTED",
        submission={**result.to_dict(), "accepted_evidence": evidence},
        execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )


def test_compute_worker_binds_execution_and_rejects_identity_or_job_mismatch(tmp_path: Path) -> None:
    authority = _authority(tmp_path)
    config = tmp_path / "config/project.yaml"
    admitted = admit_worker_execution(
        tmp_path, "attempt-1", scheduler_job_id="42",
        config_path=config, stage="worker", resume=False,
    )
    assert admitted == authority
    handoffs = list((tmp_path / ".autogmx-control/workers").glob("*.json"))
    assert len(handoffs) == 1
    assert json.loads(handoffs[0].read_text(encoding="utf-8"))["execution_instance_id"] == "attempt-1"
    with pytest.raises(RuntimeError, match="identity does not match"):
        admit_worker_execution(tmp_path, "stale-attempt", scheduler_job_id="42", config_path=config, stage="worker", resume=False)
    with pytest.raises(RuntimeError, match="scheduler job identity"):
        admit_worker_execution(tmp_path, "attempt-1", scheduler_job_id="99", config_path=config, stage="worker", resume=False)
    with pytest.raises(RuntimeError, match="project config"):
        admit_worker_execution(tmp_path, "attempt-1", scheduler_job_id="42", config_path=tmp_path / "other.yaml", stage="worker", resume=False)
    with pytest.raises(RuntimeError, match="stage"):
        admit_worker_execution(tmp_path, "attempt-1", scheduler_job_id="42", config_path=config, stage="analysis", resume=False)
    with pytest.raises(RuntimeError, match="resume mode"):
        admit_worker_execution(tmp_path, "attempt-1", scheduler_job_id="42", config_path=config, stage="worker", resume=True)


def test_worker_lifecycle_transitions_preserve_execution_owner(tmp_path: Path) -> None:
    _authority(tmp_path)
    admit_worker_execution(
        tmp_path, "attempt-1", scheduler_job_id="42",
        config_path=tmp_path / "config/project.yaml", stage="worker", resume=False,
    )
    running = transition_worker_execution(tmp_path, "attempt-1", "RUNNING")
    completed = transition_worker_execution(tmp_path, "attempt-1", "COMPLETED")
    assert running["state"] == "RUNNING"
    assert completed["state"] == "COMPLETED"
    assert completed["execution_instance_id"] == "attempt-1"
    assert completed["job_id"] == "42"


@pytest.mark.parametrize("operation", ["status", "cancel"])
def test_status_and_cancel_fail_closed_when_profile_differs_from_recorded_owner(
    operation: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    metadata = {"scheduler": "slurm", "backend": "slurm", "job_id": "42"}
    api = {
        "read_authoritative_execution": lambda *_args, **_kwargs: metadata,
        "SlurmBackend": lambda: pytest.fail("mutable backend was queried"),
        "LocalBackend": lambda: pytest.fail("mutable backend was queried"),
    }
    (tmp_path / ".autogmx-control").mkdir()
    (tmp_path / ".autogmx-control/execution.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    context = {"scheduler": "local"}
    function = runner._status_locked if operation == "status" else runner._cancel_locked
    assert function(context, api) == 2


def test_cancel_uses_recorded_backend_and_frozen_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    metadata = {
        "scheduler": "slurm", "backend": "slurm", "job_id": "42",
        "execution_instance_id": "attempt-1", "execution_plan_digest": "a" * 64,
    }
    calls: list[tuple[str, str]] = []
    backend = SimpleNamespace(cancel=lambda job: calls.append(("cancel", job)) or CancelResult("slurm", job, True))
    api = {
        "read_authoritative_execution": lambda *_args, **_kwargs: metadata,
        "SlurmBackend": lambda: backend,
        "LocalBackend": lambda: pytest.fail("wrong backend"),
        "record_authoritative_execution": lambda _root, **payload: calls.append(("record", payload["scheduler"])),
    }
    (tmp_path / ".autogmx-control").mkdir()
    (tmp_path / ".autogmx-control/execution.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    assert runner._cancel_locked({"scheduler": "slurm"}, api) == 0
    assert calls == [("cancel", "42"), ("record", "slurm")]


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        (("passed", "skipped"), "RECONCILIATION_REQUIRED"),
        (("passed", "running"), "RECONCILIATION_REQUIRED"),
        (("passed", "failed"), "FAILED"),
        (("passed", "stale"), "FAILED"),
    ],
)
def test_scheduler_completion_requires_durable_terminal_workflow_evidence(
    statuses: tuple[str, ...], expected: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "workflow_state.json").write_text(json.dumps({
        "nodes": {str(index): {"status": status} for index, status in enumerate(statuses)}
    }), encoding="utf-8")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    assert runner._workflow_reconciliation()[0] == expected


def test_completed_workflow_never_reaches_submission_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    authority = _authority(tmp_path)
    admit_worker_execution(
        tmp_path, "attempt-1", scheduler_job_id="42",
        config_path=tmp_path / "config/project.yaml", stage="worker", resume=False,
    )
    output = tmp_path / "analysis/analysis_summary.json"
    output.parent.mkdir()
    output.write_text("{}", encoding="utf-8")
    store = WorkflowStore(tmp_path)
    (tmp_path / "workflow_state.json").write_text(json.dumps({
        "schema_version": 1, "nodes": {"analysis": {"status": "passed"}}
    }), encoding="utf-8")
    plan = authority["submission"]["accepted_evidence"]["execution_plan"]
    store.bind_execution(
        execution_id="attempt-1", scheduler_project_id="project-1",
        execution_plan_digest=authority["execution_plan_digest"], expected_stages=plan["stages"],
    )
    store.complete_execution(execution_id="attempt-1", outputs=[output])
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: {
        "read_authoritative_execution": lambda _root: authority,
    })
    assert runner._run_submission({}) == 0
    output.write_text('{"tampered": true}', encoding="utf-8")
    assert runner._workflow_reconciliation(authority)[0] == "RECONCILIATION_REQUIRED"


def test_local_active_status_is_not_downgraded_without_terminal_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    metadata = {"scheduler": "local", "backend": "local", "job_id": "local-1-aaaaaaaaaaaa", "state": "RUNNING", "execution_instance_id": "local-run"}
    api = {
        "read_authoritative_execution": lambda *_args, **_kwargs: metadata,
        "record_authoritative_execution": lambda *_args, **_kwargs: pytest.fail("active local state was rewritten"),
    }
    (tmp_path / ".autogmx-control").mkdir()
    (tmp_path / ".autogmx-control/execution.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    assert runner._status_locked({"scheduler": "local"}, api) == 0
    assert metadata["state"] == "RUNNING"


def test_local_cancel_uses_persisted_worker_identity_across_backend_instances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid = 4321
    instance = "local-attempt"
    token = "owner-token"
    authority = {
        "execution_instance_id": instance, "job_id": f"local-{pid}-aaaaaaaaaaaa",
        "submission": {"raw": {"pid": pid, "owner_token": token}},
    }
    worker_dir = tmp_path / ".autogmx-control/workers"
    worker_dir.mkdir(parents=True)
    (worker_dir / (hashlib.sha256(instance.encode()).hexdigest() + ".json")).write_text(json.dumps({
        "execution_instance_id": instance, "job_id": authority["job_id"],
        "local_pid": pid, "local_created": 12.5, "local_owner_token": token,
    }), encoding="utf-8")
    monkeypatch.setattr("server.execution.read_authoritative_execution", lambda *_args, **_kwargs: authority)
    monkeypatch.setattr("server.execution._process_creation_time", lambda value: 12.5 if value == pid else -1)
    terminated: list[int] = []
    monkeypatch.setattr("server.execution._terminate_owned_local_process", terminated.append)
    result = LocalBackend(owner_root=tmp_path).cancel(authority["job_id"])
    assert result.cancelled is True
    assert terminated == [pid]


def test_local_worker_rejects_wrong_pid_before_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    authority = _authority(tmp_path)
    authority["scheduler"] = authority["backend"] = "local"
    authority["job_id"] = "local-999999-aaaaaaaaaaaa"
    authority["submission"]["job_id"] = authority["job_id"]
    authority["submission"]["backend"] = "local"
    authority["submission"]["scheduler"] = "local"
    authority["submission"]["raw"] = {"pid": 999999, "owner_token": "token"}
    authority["submission"]["accepted_evidence"]["scheduler"] = "local"
    authority["submission"]["accepted_evidence"]["backend"] = "local"
    monkeypatch.setattr("server.execution.read_authoritative_execution", lambda *_args, **_kwargs: authority)
    with pytest.raises(RuntimeError, match="local worker PID"):
        admit_worker_execution(
            tmp_path, "attempt-1", local_owner_token="token",
            config_path=tmp_path / "config/project.yaml", stage="worker", resume=False,
        )


def test_project_lock_and_runtime_persist_scheduler_execution_link(tmp_path: Path) -> None:
    config = tmp_path / "project.yaml"
    config.write_text("project: {}", encoding="utf-8")
    with project_run_lock(
        tmp_path, config, check_processes=False,
        execution_id="scheduler-attempt", execution_project_id="scheduler-project",
    ):
        active = json.loads((tmp_path / ".autogmx-control/active.json").read_text(encoding="utf-8"))
        assert active["execution_id"] == "scheduler-attempt"
        command_runner = CommandRunner(
            tmp_path / "logs", run_id=active["run_id"], project_id=active["project_id"],
            execution_id=active["execution_id"], stop_file=tmp_path / ".autogmx-control/workflow.stop.json",
        )
        command_runner._publish_runtime("RUNNING", cwd=tmp_path)
        runtime = json.loads((tmp_path / ".autogmx-control/runtime.json").read_text(encoding="utf-8"))
        assert runtime["execution_id"] == "scheduler-attempt"


def test_unknown_scheduler_state_fails_closed_without_authority_rewrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    metadata = {
        "scheduler": "slurm", "backend": "slurm", "job_id": "42",
        "state": "SUBMITTED", "execution_instance_id": "attempt-1",
    }
    api = {
        "read_authoritative_execution": lambda *_args, **_kwargs: metadata,
        "SlurmBackend": lambda: SimpleNamespace(status=lambda _job: SimpleNamespace(state="UNKNOWN")),
        "record_authoritative_execution": lambda *_args, **_kwargs: pytest.fail("unknown state was persisted"),
    }
    (tmp_path / ".autogmx-control").mkdir()
    (tmp_path / ".autogmx-control/execution.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    assert runner._status_locked({"scheduler": "slurm"}, api) == 2


@pytest.mark.parametrize(("state_name", "allowed"), [("CPT_VALID", True), ("CPT_INVALID", False), ("CPT_VALIDATION_NOT_RUN", False)])
def test_resume_checkpoint_gate_uses_existing_validator(
    state_name: str, allowed: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import workflow.md_resume as md_resume

    state = getattr(md_resume, state_name)
    checkpoint = tmp_path / "09_md/md.cpt"
    checkpoint.parent.mkdir()
    checkpoint.write_bytes(b"checkpoint")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(
        "workflow.md_resume.validate_checkpoint_for_resume",
        lambda *_args, **_kwargs: SimpleNamespace(state=state, detail=state, returncode=0),
    )
    assert runner._resume_checkpoint_reconciliation({"gromacs_executable": "gmx"})[0] is allowed


def test_login_and_compute_launchers_never_embed_direct_mdrun() -> None:
    launchers = [
        ROOT / "server/bundle_templates/bundle_runner.py",
        ROOT / "server/bundle_templates/run.sh",
        ROOT / "server/run_autogmx.sh",
        ROOT / "server/slurm/autogmx.slurm",
    ]
    text = "\n".join(path.read_text(encoding="utf-8") for path in launchers)
    assert "gmx mdrun" not in text
    assert "mdrun(" not in text
    login_wrapper = (ROOT / "server/run_autogmx.sh").read_text(encoding="utf-8")
    slurm_template = (ROOT / "server/slurm/autogmx.slurm").read_text(encoding="utf-8")
    assert "Direct production workflow execution is disabled" in login_wrapper
    assert "worker_args=(worker" in slurm_template
    assert '"$AUTOGMX_BIN" resume' not in slurm_template
    server_cli = (ROOT / "server/autogmx-server").read_text(encoding="utf-8")
    assert 'run|resume)' in server_cli
    assert "Direct production run/resume is disabled" in server_cli


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="native POSIX bash unavailable")
@pytest.mark.parametrize("operation", ["run", "resume"])
def test_autogmx_server_cli_blocks_direct_production(operation: str) -> None:
    result = subprocess.run(
        ["bash", str(ROOT / "server/autogmx-server"), operation, "--config", "missing.yaml"],
        cwd=ROOT, text=True, capture_output=True, timeout=30, check=False,
    )
    assert result.returncode == 2
    assert "Direct production run/resume is disabled" in result.stderr
