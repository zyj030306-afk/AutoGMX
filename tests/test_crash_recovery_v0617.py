"""Runtime-generation crash recovery must be ordered and fail closed."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from workflow.project_lock import ProjectBusyError, project_run_lock
from workflow.runtime_state import RuntimeStateStore, project_id_for_root, read_runtime_state
from workflow.stage_status import update_stage_status
from workflow.transactions import TransactionJournal
import workflow.transactions as transactions


def _stale_active(root: Path, *, pid: int, created: float) -> None:
    control = root / ".autogmx-control"
    control.mkdir(parents=True, exist_ok=True)
    (control / "active.json").write_text(json.dumps({
        "pid": pid, "created": created, "root": str(root),
        "run_id": "old-run", "project_id": project_id_for_root(root),
        # Old releases did not record these fields.  A definitely dead owner
        # remains recoverable; a live legacy owner must be treated as ambiguous.
    }), encoding="utf-8")


def test_dead_running_generation_is_interrupted_before_new_generation(tmp_path: Path) -> None:
    project_id = project_id_for_root(tmp_path)
    old = RuntimeStateStore(tmp_path, "old-run", project_id)
    old.transition("RUNNING")
    update_stage_status(tmp_path, "nvt", 1, "running")
    journal = TransactionJournal(tmp_path, "topology-build")
    journal.begin("topology")
    journal.transition("RUNNING")
    _stale_active(tmp_path, pid=999_999_999, created=1.0)

    with project_run_lock(tmp_path, check_processes=False) as recovery:
        state = read_runtime_state(tmp_path)
        assert recovery["runtime_recovered"] is True
        assert state["state"] == "INTERRUPTED"
        assert state["termination_cause"] == "PARENT_CRASH"
        assert json.loads((tmp_path / "stage_status.json").read_text(encoding="utf-8"))["stages"]["nvt:replica_001"]["termination_cause"] == "PARENT_CRASH"
        transaction = TransactionJournal.load(tmp_path, "topology-build")
        assert transaction["state"] == "INTERRUPTED"
        assert transaction["metadata"]["termination_cause"] == "PARENT_CRASH"
        active = json.loads((tmp_path / ".autogmx-control" / "active.json").read_text(encoding="utf-8"))
        assert active["run_id"] != "old-run"
        new = RuntimeStateStore(tmp_path, active["run_id"], project_id).transition("RUNNING")
        assert new.get("stale_generation") is not True
        assert new["state"] == "RUNNING"


def test_live_owner_blocks_without_termination_or_adoption(tmp_path: Path) -> None:
    psutil = pytest.importorskip("psutil")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        process = psutil.Process(child.pid)
        control = tmp_path / ".autogmx-control"
        control.mkdir()
        (control / "active.json").write_text(json.dumps({
            "pid": child.pid, "created": process.create_time(), "root": str(tmp_path),
            "run_id": "old-run", "session_id": "old-run",
            "project_id": project_id_for_root(tmp_path), "executable": process.exe(),
        }), encoding="utf-8")
        with pytest.raises(ProjectBusyError, match="运行|接管"):
            with project_run_lock(tmp_path, check_processes=False):
                pass
        assert child.poll() is None
        assert json.loads((control / "active.json").read_text(encoding="utf-8"))["run_id"] == "old-run"
    finally:
        child.terminate()
        child.wait(timeout=10)


def test_recycled_pid_is_not_treated_as_live_owner(tmp_path: Path) -> None:
    project_id = project_id_for_root(tmp_path)
    RuntimeStateStore(tmp_path, "old-run", project_id).transition("RUNNING")
    # This PID is live, but the creation timestamp proves it is not the old
    # session.  Recovery must not attach to or kill the current Python process.
    _stale_active(tmp_path, pid=os.getpid(), created=0.0)

    with project_run_lock(tmp_path, check_processes=False):
        state = read_runtime_state(tmp_path)
        assert state["state"] == "INTERRUPTED"
        assert state["termination_cause"] == "PARENT_CRASH"
    assert os.getpid() > 0


def test_recovery_is_project_isolated(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    RuntimeStateStore(first, "old-run", project_id_for_root(first)).transition("RUNNING")

    with project_run_lock(second, check_processes=False):
        assert read_runtime_state(first)["state"] == "RUNNING"
        active = json.loads((second / ".autogmx-control" / "active.json").read_text(encoding="utf-8"))
        assert active["project_id"] == project_id_for_root(second)


def test_reconciliation_runs_after_lock_and_before_active_publication(tmp_path: Path, monkeypatch) -> None:
    import workflow.runtime_recovery as recovery_module

    original = recovery_module.reconcile_project_crash
    observed: list[bool] = []

    def checked(root: Path):
        observed.append((Path(root) / ".autogmx-control" / "active.json").exists())
        return original(root)

    monkeypatch.setattr(recovery_module, "reconcile_project_crash", checked)
    with project_run_lock(tmp_path, check_processes=False):
        assert (tmp_path / ".autogmx-control" / "active.json").is_file()
    assert observed == [False]


@pytest.mark.skipif(os.name != "nt", reason="Windows replace locks only")
def test_transaction_journal_retries_transient_windows_replace_lock(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "journal.json"
    original_replace = transactions.os.replace
    calls = 0
    delays: list[float] = []

    def replace_once(source: Path, destination: Path) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PermissionError(5, "sharing violation")
        original_replace(source, destination)

    monkeypatch.setattr(transactions.os, "replace", replace_once)
    monkeypatch.setattr(transactions.time, "sleep", delays.append)
    transactions._atomic_json(target, {"state": "RUNNING"})

    assert calls == 2
    assert delays == [transactions._ATOMIC_REPLACE_RETRY_DELAYS[0]]
    assert json.loads(target.read_text(encoding="utf-8"))["state"] == "RUNNING"


@pytest.mark.skipif(os.name != "nt", reason="Windows replace locks only")
def test_transaction_journal_lock_exhaustion_preserves_previous_record(
    tmp_path: Path, monkeypatch,
) -> None:
    target = tmp_path / "journal.json"
    target.write_text('{"state":"OLD"}\n', encoding="utf-8")
    monkeypatch.setattr(transactions.os, "replace", lambda *_args: (_ for _ in ()).throw(
        PermissionError(5, "persistent lock"),
    ))
    monkeypatch.setattr(transactions.time, "sleep", lambda _delay: None)

    with pytest.raises(PermissionError, match="persistent lock"):
        transactions._atomic_json(target, {"state": "NEW"})

    assert json.loads(target.read_text(encoding="utf-8"))["state"] == "OLD"
    assert not list(tmp_path.glob("journal.json.tmp"))
