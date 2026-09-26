"""Safe independent-replica production concurrency regressions for 0.5.85."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from workflow.errors import CommandExecutionError, WorkflowCancelled
from workflow.runner import CommandResult
from workflow.simulation import (
    MdrunInvocation,
    _production_parallel_jobs,
    _run_mdrun_batch,
)


CUFFT_TEXT = "Fatal error:\ncuFFT R2C execution failure (error code 6)"


class TrackingRunner:
    def __init__(
        self,
        *,
        fail_name: str | None = None,
        failure: Exception | None = None,
        failures_by_name: dict[str, Exception] | None = None,
        outcomes_by_name: dict[str, list[Exception | None]] | None = None,
    ) -> None:
        self.fail_name = fail_name
        self.failure = failure or RuntimeError("synthetic mdrun failure")
        self.failures_by_name = dict(failures_by_name or {})
        self.outcomes_by_name = {
            name: list(outcomes)
            for name, outcomes in (outcomes_by_name or {}).items()
        }
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()
        self.calls_by_dir: dict[str, int] = {}
        self.active_at_call: list[tuple[str, int]] = []

    def run(self, command, *, cwd, expected_outputs=(), **_kwargs):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            call_number = self.calls_by_dir.get(cwd.name, 0) + 1
            self.calls_by_dir[cwd.name] = call_number
            self.active_at_call.append((cwd.name, self.active))
            outcomes = self.outcomes_by_name.get(cwd.name, [])
            outcome = (
                outcomes[call_number - 1]
                if call_number <= len(outcomes)
                else None
            )
        try:
            time.sleep(0.04)
            cwd.mkdir(parents=True, exist_ok=True)
            (cwd / "md.cpt").write_text("checkpoint", encoding="utf-8")
            if outcome is not None:
                raise outcome
            failure = self.failures_by_name.get(cwd.name)
            if call_number == 1 and failure is not None:
                raise failure
            if cwd.name == self.fail_name and call_number == 1:
                raise self.failure
            for path in expected_outputs:
                Path(path).write_text("complete", encoding="utf-8")
            return CommandResult(tuple(command), 0, "", "", cwd)
        finally:
            with self.lock:
                self.active -= 1


def invocation(root: Path, replica: int) -> MdrunInvocation:
    cwd = root / f"replica_{replica:03d}"
    tpr = cwd / "md.tpr"
    cwd.mkdir(parents=True)
    tpr.write_text("tpr", encoding="utf-8")
    return MdrunInvocation(
        command=("gmx", "mdrun", "-deffnm", "md"),
        cwd=cwd,
        required_inputs=(tpr,),
        expected_outputs=(cwd / "md.gro", cwd / "md.edr"),
        environment=(),
    )


def test_two_independent_production_invocations_overlap(tmp_path: Path) -> None:
    runner = TrackingRunner()
    _run_mdrun_batch(
        runner, [invocation(tmp_path, 1), invocation(tmp_path, 2)], parallel_jobs=2,
    )
    assert runner.max_active == 2
    assert (tmp_path / "replica_001" / "md.gro").is_file()
    assert (tmp_path / "replica_002" / "md.gro").is_file()


def test_parallel_failure_preserves_both_replicas_checkpoints(tmp_path: Path) -> None:
    runner = TrackingRunner(fail_name="replica_002")
    with pytest.raises(RuntimeError, match="synthetic"):
        _run_mdrun_batch(
            runner, [invocation(tmp_path, 1), invocation(tmp_path, 2)], parallel_jobs=2,
        )
    assert (tmp_path / "replica_001" / "md.cpt").is_file()
    assert (tmp_path / "replica_002" / "md.cpt").is_file()


def test_parallel_cufft_retry_waits_for_initial_batch_and_is_serial(
    tmp_path: Path,
) -> None:
    runner = TrackingRunner(
        fail_name="replica_002",
        failure=CommandExecutionError(CUFFT_TEXT),
    )

    _run_mdrun_batch(
        runner, [invocation(tmp_path, 1), invocation(tmp_path, 2)], parallel_jobs=2,
    )

    assert runner.max_active == 2
    assert len(runner.active_at_call) == 3
    assert max(active for _name, active in runner.active_at_call[:2]) == 2
    assert all(active == 1 for _name, active in runner.active_at_call[2:])
    assert runner.calls_by_dir == {"replica_001": 1, "replica_002": 2}
    assert (tmp_path / "replica_001" / "md.gro").is_file()
    assert (tmp_path / "replica_002" / "md.gro").is_file()


def test_parallel_cancellation_wins_before_any_fallback(tmp_path: Path) -> None:
    cancelled = WorkflowCancelled("cancelled after cuFFT failure")
    runner = TrackingRunner(failures_by_name={
        "replica_001": RuntimeError(CUFFT_TEXT),
        "replica_002": cancelled,
    })

    with pytest.raises(WorkflowCancelled) as raised:
        _run_mdrun_batch(
            runner,
            [invocation(tmp_path, 1), invocation(tmp_path, 2)],
            parallel_jobs=2,
        )

    assert raised.value is cancelled
    assert runner.calls_by_dir == {"replica_001": 1, "replica_002": 1}


def test_recovery_cancellation_stops_before_next_failed_replica(
    tmp_path: Path,
) -> None:
    cancelled = WorkflowCancelled("cancelled during first replica fallback")
    runner = TrackingRunner(outcomes_by_name={
        "replica_001": [CommandExecutionError(CUFFT_TEXT), cancelled],
        "replica_002": [CommandExecutionError(CUFFT_TEXT), None],
    })

    with pytest.raises(WorkflowCancelled) as raised:
        _run_mdrun_batch(
            runner,
            [invocation(tmp_path, 1), invocation(tmp_path, 2)],
            parallel_jobs=2,
        )

    assert raised.value is cancelled
    assert runner.calls_by_dir == {"replica_001": 2, "replica_002": 1}


def test_parallelism_is_gpu_only_replica_bounded() -> None:
    assert _production_parallel_jobs(
        {"hardware": {"use_gpu": True, "production_parallel_jobs": 2}}, 3,
    ) == 2
    assert _production_parallel_jobs(
        {"hardware": {"use_gpu": True, "production_parallel_jobs": 2}}, 1,
    ) == 1
    assert _production_parallel_jobs(
        {"hardware": {"use_gpu": False, "production_parallel_jobs": 2}}, 3,
    ) == 1
    assert _production_parallel_jobs(
        {"hardware": {"use_gpu": True, "production_parallel_jobs": 99}}, 10,
    ) == 2
