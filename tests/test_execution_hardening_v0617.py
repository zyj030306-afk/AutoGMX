from __future__ import annotations

import importlib.util
import json
import os
import socket
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import server.execution as execution
from server.execution import (
    DuplicateSubmissionError,
    JobSpec,
    LocalBackend,
    ResourceRequest,
    SchedulerRequest,
    SlurmBackend,
    SubmissionResult,
    execution_submission_lock,
    read_authoritative_execution,
    record_authoritative_execution,
)
from server.portable_bundle import build_execution_plan, build_job_spec, default_server_profile, prepare_effective_execution_snapshot


def _job(tmp_path: Path, *, command: tuple[str, ...] | None = None) -> JobSpec:
    return JobSpec(
        name="autogmx-test",
        working_directory=tmp_path,
        command=command or ("autogmx-server", "worker"),
        resources=ResourceRequest(nodes=1, mpi_ranks=1, omp_threads=1),
        scheduler=SchedulerRequest(scheduler="local"),
        stdout="logs/worker.out",
        stderr="logs/worker.err",
        execution_instance_id="run-1",
    )


def test_stale_submission_lock_is_reclaimed(tmp_path: Path) -> None:
    control = tmp_path / ".autogmx-control"
    control.mkdir()
    lock = control / "execution-submit.lock"
    lock.write_text(json.dumps({
        "schema_version": 2, "pid": 999_999_999, "created_at": time.time(),
        "hostname": socket.gethostname(), "lock_id": "stale-owner",
    }), encoding="utf-8")
    with execution_submission_lock(tmp_path):
        assert lock.is_file()
    assert not lock.exists()


def test_live_submission_lock_is_not_reclaimed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if os.name == "nt":
        def fail_if_called(pid: int, signal: int) -> None:
            pytest.fail(f"Windows liveness probe routed through os.kill({pid}, {signal})")

        monkeypatch.setattr(execution.os, "kill", fail_if_called)
    control = tmp_path / ".autogmx-control"
    control.mkdir()
    (control / "execution-submit.lock").write_text(
        json.dumps({
            "schema_version": 2, "pid": os.getpid(), "created_at": time.time(),
            "hostname": socket.gethostname(), "lock_id": "live-owner",
        }), encoding="utf-8",
    )
    with pytest.raises(DuplicateSubmissionError):
        with execution_submission_lock(tmp_path, stale_after_seconds=0):
            pass


def test_foreign_host_submission_lock_is_never_probed_or_reclaimed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    control = tmp_path / ".autogmx-control"
    control.mkdir()
    lock = control / "execution-submit.lock"
    marker = {
        "schema_version": 2, "pid": 999_999_999, "created_at": 1.0,
        "hostname": "different-cluster-node", "lock_id": "foreign-owner",
    }
    lock.write_text(json.dumps(marker), encoding="utf-8")
    monkeypatch.setattr(execution, "_owner_alive", lambda _pid: pytest.fail("foreign PID was probed locally"))
    with pytest.raises(DuplicateSubmissionError):
        with execution_submission_lock(tmp_path, stale_after_seconds=0):
            pass
    assert json.loads(lock.read_text(encoding="utf-8")) == marker


def test_reclamation_detects_replaced_marker_and_preserves_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    control = tmp_path / ".autogmx-control"
    control.mkdir()
    lock = control / "execution-submit.lock"
    stale = {
        "schema_version": 2, "pid": 999_999_999, "created_at": 1.0,
        "hostname": socket.gethostname(), "lock_id": "stale-owner",
    }
    replacement = {
        "schema_version": 2, "pid": os.getpid(), "created_at": time.time(),
        "hostname": socket.gethostname(), "lock_id": "replacement-owner",
    }
    lock.write_text(json.dumps(stale), encoding="utf-8")
    real_replace = execution.os.replace
    replaced = {"done": False}

    def replace(source, destination):
        if Path(source) == lock and not replaced["done"]:
            replaced["done"] = True
            lock.write_text(json.dumps(replacement), encoding="utf-8")
        return real_replace(source, destination)

    monkeypatch.setattr(execution.os, "replace", replace)
    with pytest.raises(DuplicateSubmissionError, match="changed during reclamation"):
        with execution_submission_lock(tmp_path):
            pass
    assert json.loads(lock.read_text(encoding="utf-8"))["lock_id"] == "replacement-owner"


def test_reclamation_fence_blocks_second_contender(tmp_path: Path) -> None:
    control = tmp_path / ".autogmx-control"
    control.mkdir()
    lock = control / "execution-submit.lock"
    lock.write_text(json.dumps({
        "schema_version": 2, "pid": 999_999_999, "created_at": 1.0,
        "hostname": socket.gethostname(), "lock_id": "stale-owner",
    }), encoding="utf-8")
    (control / "execution-submit.reclaim").write_text("occupied", encoding="utf-8")
    with pytest.raises(DuplicateSubmissionError, match="reclam"):
        with execution_submission_lock(tmp_path):
            pass
    assert lock.exists()


def test_reclaim_loser_never_removes_winner_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    control = tmp_path / ".autogmx-control"
    control.mkdir()
    lock = control / "execution-submit.lock"
    lock.write_text(json.dumps({
        "schema_version": 2, "pid": 999_999_999, "created_at": 1.0,
        "hostname": socket.gethostname(), "lock_id": "stale-owner",
    }), encoding="utf-8")
    reclaim = control / "execution-submit.reclaim"
    real_open = execution.os.open
    winner = {
        "schema_version": 2, "pid": os.getpid(), "created_at": time.time(),
        "hostname": socket.gethostname(), "lock_id": "winner", "reclaim_id": "winner-reclaim",
    }

    def open_with_winner(path, flags, *args, **kwargs):
        if Path(path) == reclaim and flags & os.O_EXCL:
            reclaim.write_text(json.dumps(winner), encoding="utf-8")
            raise FileExistsError(path)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(execution.os, "open", open_with_winner)
    with pytest.raises(DuplicateSubmissionError, match="reclaiming"):
        with execution_submission_lock(tmp_path):
            pass
    assert json.loads(reclaim.read_text(encoding="utf-8"))["reclaim_id"] == "winner-reclaim"
    assert lock.exists()


def test_dead_local_authoritative_owner_requires_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    control = tmp_path / ".autogmx-control"
    control.mkdir()
    (control / "execution.json").write_text(json.dumps({
        "schema_version": 2, "execution_instance_id": "run-local", "project_id": "project",
        "scheduler": "local", "backend": "local", "state": "RUNNING",
        "job_id": "local-999-aaaaaaaaaaaa", "execution_plan_digest": "a" * 64,
        "job_spec_digest": "b" * 64,
        "submission_started_at": "2026-09-21T00:00:00+00:00",
        "updated_at": "2026-09-21T00:00:00+00:00", "workflow_state": None,
        "submission": {
            "backend": "local", "job_id": "local-999-aaaaaaaaaaaa", "status": "SUBMITTED",
            "execution_instance_id": "run-local", "project_id": "project", "scheduler": "local",
            "ambiguous": False, "raw": {"pid": 999},
        },
    }), encoding="utf-8")
    monkeypatch.setattr(execution, "_owner_alive", lambda _pid: False)
    with pytest.raises(RuntimeError, match="not live"):
        read_authoritative_execution(tmp_path)


def test_authoritative_job_identity_is_frozen_after_acceptance(tmp_path: Path) -> None:
    profile = default_server_profile()
    profile["scheduler"] = "slurm"
    project = {"project": {"name": "freeze"}}
    plan = build_execution_plan(project, profile, execution_instance_id="freeze-run", project_id="freeze-project")
    spec = build_job_spec(project, profile, plan, bundle_root=tmp_path)
    evidence = prepare_effective_execution_snapshot(
        plan, spec, resolved_environment={}, profile_digest="a" * 64, bootstrap_digest="b" * 64,
    )
    record_authoritative_execution(
        tmp_path, execution_instance_id=plan.execution_instance_id, project_id=plan.project_id,
        scheduler="slurm", backend="slurm", job_id=None, state="SUBMITTING", submission={},
        execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )
    submission = SubmissionResult("slurm", "1001", "SUBMITTED").to_dict()
    record_authoritative_execution(
        tmp_path, execution_instance_id=plan.execution_instance_id, project_id=plan.project_id,
        scheduler="slurm", backend="slurm", job_id="1001", state="SUBMITTED",
        submission={**submission, "accepted_evidence": evidence},
        execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )
    # Exact idempotent transition remains legal.
    record_authoritative_execution(
        tmp_path, execution_instance_id=plan.execution_instance_id, project_id=plan.project_id,
        scheduler="slurm", backend="slurm", job_id="1001", state="SUBMITTED",
        submission={**submission, "accepted_evidence": evidence},
        execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )
    with pytest.raises(DuplicateSubmissionError, match="frozen"):
        record_authoritative_execution(
            tmp_path, execution_instance_id=plan.execution_instance_id, project_id=plan.project_id,
            scheduler="slurm", backend="slurm", job_id="1002", state="SUBMITTED",
            submission={**SubmissionResult("slurm", "1002", "SUBMITTED").to_dict(), "accepted_evidence": evidence},
            execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
        )
    assert read_authoritative_execution(tmp_path)["job_id"] == "1001"


def test_oversized_authoritative_metadata_fails_before_parse(tmp_path: Path) -> None:
    path = tmp_path / ".autogmx-control" / "execution.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"{" + b"x" * (2 * 1024 * 1024 + 1))
    with pytest.raises(RuntimeError, match="size limit"):
        read_authoritative_execution(tmp_path)


@pytest.mark.parametrize("error_code", [execution._ERROR_ACCESS_DENIED, 12345])
def test_windows_liveness_probe_failures_are_conservatively_alive(
    monkeypatch: pytest.MonkeyPatch,
    error_code: int,
) -> None:
    monkeypatch.setattr(
        execution,
        "_win32_process_exit_code",
        lambda pid: (None, error_code, False),
    )
    assert execution._windows_process_alive(1234) is True


def test_windows_invalid_pid_probe_is_dead(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        execution,
        "_win32_process_exit_code",
        lambda pid: (None, execution._ERROR_INVALID_PARAMETER, False),
    )
    assert execution._windows_process_alive(1234) is False


def test_windows_post_open_probe_failure_is_conservatively_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        execution,
        "_win32_process_exit_code",
        lambda pid: (None, execution._ERROR_INVALID_PARAMETER, True),
    )
    assert execution._windows_process_alive(1234) is True


@pytest.mark.parametrize(
    ("probe_error", "expected"),
    [
        (None, True),
        (ProcessLookupError(), False),
        (PermissionError(), True),
        (OSError(), False),
    ],
)
def test_posix_owner_liveness_semantics_are_unchanged(
    monkeypatch: pytest.MonkeyPatch,
    probe_error: OSError | None,
    expected: bool,
) -> None:
    monkeypatch.setattr(execution, "_IS_WINDOWS", False)

    def fake_kill(pid: int, signal: int) -> None:
        assert (pid, signal) == (1234, 0)
        if probe_error is not None:
            raise probe_error

    monkeypatch.setattr(execution.os, "kill", fake_kill)
    assert execution._owner_alive(1234) is expected


def test_local_backend_runs_real_worker_and_resolves_relative_logs(tmp_path: Path) -> None:
    backend = LocalBackend()
    worker = tmp_path / "md_workflow.py"
    worker.write_text(
        "from pathlib import Path\nPath('worker.ok').write_text('ok')\n",
        encoding="utf-8",
    )
    job = _job(
        tmp_path,
        command=(sys.executable, str(worker), "worker"),
    )
    result = backend.submit(job)
    assert result.success
    deadline = time.monotonic() + 5
    status = backend.status(result.job_id)
    while status.state == "RUNNING" and time.monotonic() < deadline:
        time.sleep(0.02)
        status = backend.status(result.job_id)
    assert status.state == "COMPLETED"
    assert (tmp_path / "worker.ok").read_text(encoding="utf-8") == "ok"
    assert (tmp_path / "logs" / "worker.out").is_file()


def test_local_backend_discards_unlogged_chatty_worker_streams_without_blocking(tmp_path: Path) -> None:
    backend = LocalBackend()
    worker = tmp_path / "md_workflow.py"
    worker.write_text(
        "import sys\n"
        "chunk = 'x' * 65536\n"
        "for _ in range(48):\n"
        "    print(chunk)\n"
        "    print(chunk, file=sys.stderr)\n",
        encoding="utf-8",
    )
    job = JobSpec(
        name="chatty-worker", working_directory=tmp_path,
        command=(sys.executable, str(worker), "worker"),
        resources=ResourceRequest(), scheduler=SchedulerRequest(scheduler="local"),
    )
    result = backend.submit(job)
    assert result.success
    deadline = time.monotonic() + 5
    try:
        status = backend.status(result.job_id)
        while status.state == "RUNNING" and time.monotonic() < deadline:
            time.sleep(0.02)
            status = backend.status(result.job_id)
        assert status.state == "COMPLETED"
    finally:
        if backend.status(result.job_id).state == "RUNNING":
            backend.cancel(result.job_id)


def test_slurm_render_rejects_directive_injection() -> None:
    job = JobSpec(
        name="safe\n#SBATCH --partition=evil",
        working_directory="/work/project",
        command=("autogmx-server", "worker"),
        scheduler=SchedulerRequest(scheduler="slurm"),
    )
    with pytest.raises(ValueError):
        SlurmBackend().render(job)
    with pytest.raises(ValueError):
        SchedulerRequest(scheduler="slurm", extra_options=["--wrap=echo evil"])


def test_sacct_status_uses_exit_code_and_full_state_mapping() -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(returncode=0, stdout="TIMEOUT|0:0\n", stderr=""),
    ])

    def runner(command, **kwargs):
        return next(outputs)

    status = SlurmBackend(runner=runner).status("123")
    assert status.state == "TIMEOUT"
    assert status.exit_code == "0:0"


def test_squeue_reason_is_not_misclassified_as_exit_code() -> None:
    result = SimpleNamespace(returncode=0, stdout="PD|Priority\n", stderr="")

    status = SlurmBackend(runner=lambda command, **kwargs: result).status("123")

    assert status.state == "PENDING"
    assert status.reason == "Priority"
    assert status.exit_code is None


def test_squeue_multiple_or_malformed_rows_are_unknown() -> None:
    outputs = iter([
        SimpleNamespace(returncode=0, stdout="PD|Priority\nR|None\n", stderr=""),
        SimpleNamespace(returncode=1, stdout="", stderr="accounting unavailable"),
    ])

    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123")

    assert status.state == "UNKNOWN"
    assert status.reason == "scheduler state unavailable"
    assert status.exit_code is None


def test_sacct_actual_columns_select_parent_over_batch_row() -> None:
    calls: list[list[str]] = []
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(
            returncode=0,
            stdout="123.batch|FAILED|1:0\n123|COMPLETED|0:0\n123.extern|COMPLETED|0:0\n",
            stderr="",
        ),
    ])

    def runner(command, **kwargs):
        calls.append(command)
        return next(outputs)

    status = SlurmBackend(runner=runner).status("123")

    assert status.state == "COMPLETED"
    assert status.exit_code == "0:0"
    assert calls[1][-2:] == ["--format=JobIDRaw,State,ExitCode", "--allocations"]


def test_sacct_exact_array_task_row_is_selected() -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(
            returncode=0,
            stdout="123_3|FAILED|2:0\n123_4.batch|FAILED|1:0\n123_4|TIMEOUT|0:9\n",
            stderr="",
        ),
    ])

    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123_4")

    assert status.state == "TIMEOUT"
    assert status.exit_code == "0:9"


def test_sacct_exact_id_wins_over_mixed_compact_row() -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(
            returncode=0,
            stdout="TIMEOUT|0:0\n123|COMPLETED|0:0\n",
            stderr="",
        ),
    ])

    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123")

    assert status.state == "COMPLETED"
    assert status.exit_code == "0:0"


def test_sacct_duplicate_exact_rows_are_ambiguous() -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(
            returncode=0,
            stdout="123|COMPLETED|0:0\n123|FAILED|1:0\n",
            stderr="",
        ),
    ])

    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123")

    assert status.state == "UNKNOWN"
    assert status.reason == "scheduler state unavailable"
    assert status.exit_code is None


def test_sacct_empty_three_column_identity_is_not_legacy_compact_evidence() -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(returncode=0, stdout="|COMPLETED|0:0\n", stderr=""),
    ])
    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123")
    assert status.state == "UNKNOWN"
    assert status.exit_code is None


def test_sacct_malformed_row_poisoning_prevents_exact_row_certainty() -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(returncode=0, stdout="|FAILED|1:0\n123|COMPLETED|0:0\n", stderr=""),
    ])
    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123")
    assert status.state == "UNKNOWN"
    assert status.exit_code is None


@pytest.mark.parametrize(
    "accounting_output",
    [
        "COMPLETED||| 0:0\n",
        "COMPLETED||| 0:0\n123|COMPLETED|0:0\n",
    ],
)
def test_sacct_malformed_pipe_shape_never_falls_through_to_whitespace_compatibility(
    accounting_output: str,
) -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(returncode=0, stdout=accounting_output, stderr=""),
    ])
    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123")
    assert status.state == "UNKNOWN"
    assert status.exit_code is None


def test_sacct_nonzero_exit_does_not_supply_status_evidence() -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(returncode=1, stdout="123|COMPLETED|0:0\n", stderr="accounting failed"),
    ])

    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123")

    assert status.state == "UNKNOWN"
    assert status.reason == "scheduler state unavailable"
    assert status.exit_code is None


def test_sacct_compact_plus_nonexact_identified_row_is_unknown() -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(
            returncode=0,
            stdout="TIMEOUT|0:0\n999|COMPLETED|0:0\n",
            stderr="",
        ),
    ])

    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123")

    assert status.state == "UNKNOWN"
    assert status.exit_code is None
    assert status.reason == "scheduler state unavailable"


def test_backends_reject_a_mutated_non_worker_jobspec(tmp_path: Path) -> None:
    job = _job(tmp_path)
    object.__setattr__(job, "command", ("gmx", "mdrun"))
    with pytest.raises(execution.ExecutionSpecError):
        LocalBackend().submit(job)
    with pytest.raises(execution.ExecutionSpecError):
        SlurmBackend().submit(job)


@pytest.mark.parametrize(
    "accounting_output",
    [
        "123|COMPLETED|\n",
        "123|COMPLETED|not-an-exit-code\n",
        "123_1|FAILED|1:0\n",
        "999|COMPLETED|0:0\n",
        "123_1|COMPLETED|0:0\n123_2|FAILED|1:0\n",
        "unstructured wrapper output\n",
    ],
)
def test_sacct_malformed_partial_or_ambiguous_output_is_unknown(
    accounting_output: str,
) -> None:
    outputs = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="not in queue"),
        SimpleNamespace(returncode=0, stdout=accounting_output, stderr=""),
    ])

    status = SlurmBackend(runner=lambda command, **kwargs: next(outputs)).status("123")

    assert status.state == "UNKNOWN"
    assert status.exit_code is None
    assert status.reason == "scheduler state unavailable"


def test_newer_capability_generation_is_compatible() -> None:
    path = Path("server/bundle_templates/bundle_verify.py")
    spec = importlib.util.spec_from_file_location("bundle_verify_hardening", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = module.capability_status(
        ["python>=3.10", "worker_v0617"],
        {"capabilities": ["python>=3.14", "worker_v0618"]},
    )
    assert all(row["status"] == "REQUIRED/PASS" for row in rows)


def test_scheduler_completion_without_workflow_evidence_requires_reconciliation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = Path("server/bundle_templates/bundle_runner.py")
    spec = importlib.util.spec_from_file_location("bundle_runner_hardening", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    state, evidence = module._workflow_reconciliation()
    assert state == "RECONCILIATION_REQUIRED"
    assert "diagnostic" in evidence
