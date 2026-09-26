"""Task 6 multi-replica aggregation and ownership integration tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from workflow.process_control import WindowsProcessController, register_process
from workflow.runtime_state import ProcessRecord, RuntimeStateStore, project_id_for_root, read_runtime_state


pytestmark = pytest.mark.windows_integration


def _command(stage: Path, replica: int) -> list[str]:
    child = Path(__file__).with_name("windows_safe_stop_child.py")
    return [
        sys.executable,
        str(child),
        "--started-marker",
        str(stage / "started.json"),
        "--stopped-marker",
        str(stage / "stopped.json"),
        "--sleep",
        "3600",
    ]


def _start(stage: Path, tracked: list[subprocess.Popen], replica: int) -> subprocess.Popen:
    stage.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        _command(stage, replica), cwd=str(stage), stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=WindowsProcessController.creation_flags(True),
    )
    tracked.append(process)
    deadline = time.monotonic() + 10
    while not (stage / "started.json").is_file() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert (stage / "started.json").is_file()
    return process


@pytest.fixture
def tracked_processes():
    tracked: list[subprocess.Popen] = []
    yield tracked
    for process in reversed(tracked):
        if process.poll() is None:
            try:
                process.kill()
            except (OSError, ProcessLookupError):
                pass
        try:
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _record(process: subprocess.Popen, project: Path, stage: Path, run_id: str, replica: int) -> ProcessRecord:
    return register_process(
        process,
        run_id=run_id,
        project_id=project_id_for_root(project),
        project_root=project,
        stage="md",
        replica=replica,
        command=list(process.args),
        cwd=stage,
        checkpoint_paths=(),
    )


@pytest.mark.skipif(os.name != "nt", reason="real Windows console control is required")
def test_aggregate_remains_unresolved_until_every_replica_exits(tracked_processes, tmp_path):
    project = tmp_path / "project"
    run_id = "task6-replicas"
    project_id = project_id_for_root(project)
    stage_a = project / "md" / "replica_001"
    stage_b = project / "md" / "replica_002"
    process_a = _start(stage_a, tracked_processes, 1)
    process_b = _start(stage_b, tracked_processes, 2)
    record_a = _record(process_a, project, stage_a, run_id, 1)
    record_b = _record(process_b, project, stage_b, run_id, 2)
    store = RuntimeStateStore(project, run_id, project_id)
    controller = WindowsProcessController()

    store.transition("RUNNING", processes=[record_a.to_dict(), record_b.to_dict()])
    assert read_runtime_state(project)["workflow_state"] == "RUNNING"

    assert controller.request_safe_stop(record_a, process=process_a).state == "SIGNAL_SENT"
    assert process_a.wait(timeout=10) == 0
    record_a.state = "STOPPED_SAFE"
    record_a.alive = False
    store.transition("STOPPED_SAFE", processes=[record_a.to_dict(), record_b.to_dict()])
    mid = read_runtime_state(project)
    assert mid["workflow_state"] != "STOPPED_SAFE"
    assert {item["replica"] for item in mid["processes"]} == {1, 2}

    assert controller.request_safe_stop(record_b, process=process_b).state == "SIGNAL_SENT"
    assert process_b.wait(timeout=10) == 0
    record_b.state = "STOPPED_SAFE"
    record_b.alive = False
    store.transition("STOPPED_SAFE", processes=[record_a.to_dict(), record_b.to_dict()])
    final = read_runtime_state(project)
    assert final["workflow_state"] == "STOPPED_SAFE"
    assert all(item["state"] == "STOPPED_SAFE" for item in final["processes"])
