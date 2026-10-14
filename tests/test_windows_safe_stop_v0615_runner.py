from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from workflow.control import (
    read_stop_request,
    request_stop,
    stop_request_path,
    stop_requested,
)
from workflow.errors import WorkflowCancelled
from workflow.process_control import SignalResult
from workflow.runner import CommandRunner
from workflow.runtime_state import (
    ProcessRecord,
    RuntimeStateStore,
    project_id_for_root,
    read_runtime_state,
)
from workflow.simulation import MdrunInvocation, _execute_mdrun


class _InterruptibleProcess:
    pid = 4111

    def __init__(self, *, exits=False):
        self.returncode = 0 if exits else None
        self.terminate = Mock()
        self.kill = Mock()
        self.send_signal = Mock()
        self.wait = Mock(side_effect=subprocess.TimeoutExpired("gmx", 0.01))
        self.stdout = io.BufferedReader(io.BytesIO())
        self.stderr = io.BufferedReader(io.BytesIO())

    def poll(self):
        return self.returncode

    def communicate(self, input=None, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("gmx", timeout)
        return "", ""


class _Backend:
    def __init__(self, outcome: SignalResult):
        self.outcome = outcome
        self.calls = []

    def register_process(self, process, **kwargs):
        self.calls.append(("register", process, kwargs))
        return ProcessRecord(
            run_id=kwargs["run_id"],
            project_id=kwargs["project_id"],
            stage=kwargs["stage"],
            replica=kwargs["replica"],
            pid=process.pid,
            cwd=str(kwargs["cwd"]),
            command=list(kwargs["command"]),
            checkpoint_paths=list(kwargs["checkpoint_paths"]),
        )

    def request_safe_stop(self, record, *, process=None):
        self.calls.append(("stop", record, process))
        if self.outcome.state == "PROCESS_EXITED" and process is not None:
            process.returncode = 130
        return self.outcome


def _runner(tmp_path: Path, *, backend=None):
    run_id = "run-current"
    project_id = project_id_for_root(tmp_path)
    store = RuntimeStateStore(tmp_path, run_id, project_id)
    return (
        CommandRunner(
            tmp_path / "logs",
            stop_file=stop_request_path(tmp_path),
            run_id=run_id,
            project_id=project_id,
            runtime_store=store,
            process_backend=backend,
        ),
        run_id,
        project_id,
    )


def test_safe_timeout_does_not_terminate_or_kill(monkeypatch, tmp_path):
    process = _InterruptibleProcess()
    backend = _Backend(SignalResult("SIGNAL_SENT", pid=process.pid))
    runner, run_id, project_id = _runner(tmp_path, backend=backend)
    runner.safe_stop_grace_mdrun = 0.01
    monkeypatch.setattr(
        "workflow.runner.subprocess.Popen", lambda *args, **kwargs: process,
    )
    monkeypatch.setattr(runner, "raise_if_cancelled", lambda: None)
    request_stop(tmp_path, run_id=run_id, project_id=project_id)

    result = runner.run(
        ["gmx", "mdrun"], cwd=tmp_path, allow_failure=True,
    )

    assert result.returncode == 130
    assert read_runtime_state(tmp_path)["workflow_state"] == "SAFE_STOP_TIMEOUT"
    process.terminate.assert_not_called()
    process.kill.assert_not_called()
    assert backend.calls[-1][0] == "stop"


def test_signal_failed_is_not_reported_as_safe(monkeypatch, tmp_path):
    process = _InterruptibleProcess()
    backend = _Backend(
        SignalResult("SIGNAL_FAILED", pid=process.pid, error_message="boom"),
    )
    runner, run_id, project_id = _runner(tmp_path, backend=backend)
    monkeypatch.setattr(
        "workflow.runner.subprocess.Popen", lambda *args, **kwargs: process,
    )
    monkeypatch.setattr(runner, "raise_if_cancelled", lambda: None)
    request_stop(tmp_path, run_id=run_id, project_id=project_id)

    with pytest.raises(WorkflowCancelled, match="SIGNAL_FAILED"):
        runner.run(["gmx", "mdrun"], cwd=tmp_path)

    state = read_runtime_state(tmp_path)
    assert state["workflow_state"] == "SIGNAL_FAILED"
    assert "已安全停止" not in str(state.get("detail", ""))


@pytest.mark.parametrize("payload", ["[]", "null", '"stop"', "1"])
def test_malformed_or_scalar_stop_payload_does_not_stop_runner(
    monkeypatch, tmp_path, payload,
):
    process = _InterruptibleProcess(exits=True)
    backend = _Backend(SignalResult("SIGNAL_SENT", pid=process.pid))
    runner, _run_id, _project_id = _runner(tmp_path, backend=backend)
    stop_file = stop_request_path(tmp_path)
    stop_file.parent.mkdir(parents=True, exist_ok=True)
    stop_file.write_text(payload, encoding="utf-8")
    monkeypatch.setattr(
        "workflow.runner.subprocess.Popen", lambda *args, **kwargs: process,
    )

    result = runner.run(["python", "-c", "pass"], cwd=tmp_path)

    assert result.returncode == 0
    assert not stop_requested(stop_file)
    assert not [call for call in backend.calls if call[0] == "stop"]
    assert read_stop_request(stop_file)["status"] == "INVALID_REQUEST"


def test_only_matching_run_and_project_request_stops(monkeypatch, tmp_path):
    process = _InterruptibleProcess(exits=True)
    backend = _Backend(
        SignalResult("PROCESS_EXITED", pid=process.pid),
    )
    runner, run_id, project_id = _runner(tmp_path, backend=backend)
    monkeypatch.setattr(
        "workflow.runner.subprocess.Popen", lambda *args, **kwargs: process,
    )
    monkeypatch.setattr(runner, "raise_if_cancelled", lambda: None)
    request_stop(tmp_path, run_id="other-run", project_id=project_id)

    result = runner.run(["python", "-c", "pass"], cwd=tmp_path)

    assert result.returncode == 0
    assert not [call for call in backend.calls if call[0] == "stop"]

    process = _InterruptibleProcess()
    backend = _Backend(SignalResult("PROCESS_EXITED", pid=process.pid))
    runner, run_id, project_id = _runner(tmp_path, backend=backend)
    monkeypatch.setattr(
        "workflow.runner.subprocess.Popen", lambda *args, **kwargs: process,
    )
    monkeypatch.setattr(runner, "raise_if_cancelled", lambda: None)
    request_stop(tmp_path, run_id=run_id, project_id=project_id)

    with pytest.raises(WorkflowCancelled, match="STOPPED_SAFE"):
        runner.run(["python", "-c", "pass"], cwd=tmp_path)

    assert [call for call in backend.calls if call[0] == "stop"]
    assert read_runtime_state(tmp_path)["workflow_state"] == "STOPPED_SAFE"


def test_runtime_state_records_exact_terminal_state(monkeypatch, tmp_path):
    process = _InterruptibleProcess()
    backend = _Backend(
        SignalResult("SIGNAL_FAILED", pid=process.pid, error_message="no console"),
    )
    runner, run_id, project_id = _runner(tmp_path, backend=backend)
    monkeypatch.setattr(
        "workflow.runner.subprocess.Popen", lambda *args, **kwargs: process,
    )
    monkeypatch.setattr(runner, "raise_if_cancelled", lambda: None)
    request_stop(tmp_path, run_id=run_id, project_id=project_id)

    with pytest.raises(WorkflowCancelled):
        runner.run(["gmx", "mdrun"], cwd=tmp_path)

    state = read_runtime_state(tmp_path)
    assert state["state"] == "SIGNAL_FAILED"
    assert state["workflow_state"] == "SIGNAL_FAILED"
    assert state["process"]["alive"] is True
    events = (tmp_path / "logs" / "safe_stop.jsonl").read_text(
        encoding="utf-8",
    ).splitlines()
    states = [json.loads(line)["state"] for line in events]
    assert states[-1] == "SIGNAL_FAILED"


def test_invalid_v2_object_is_not_admitted(tmp_path):
    stop_file = stop_request_path(tmp_path)
    stop_file.parent.mkdir(parents=True, exist_ok=True)
    stop_file.write_text(
        json.dumps({
            "schema_version": 2,
            "request_id": "",
            "run_id": "run-current",
            "project_id": project_id_for_root(tmp_path),
            "requested_mode": "SAFE",
            "status": "REQUESTED",
        }),
        encoding="utf-8",
    )
    assert stop_requested(stop_file) is False
    assert read_stop_request(stop_file)["status"] == "INVALID_REQUEST"


def test_aggregate_state_keeps_unresolved_replica_from_safe_success(tmp_path):
    runner, _run_id, _project_id = _runner(tmp_path)
    runner._runtime_records = {
        1: ProcessRecord(state="STOPPED_SAFE", pid=1),
        2: ProcessRecord(state="SAFE_STOP_TIMEOUT", pid=2),
    }
    assert runner._aggregate_state("STOPPED_SAFE") == "SAFE_STOP_TIMEOUT"


def test_runtime_store_merges_replica_records_across_runner_instances(tmp_path):
    run_id = "run-shared"
    project_id = project_id_for_root(tmp_path)
    runner_a = CommandRunner(
        tmp_path / "logs-a",
        run_id=run_id,
        project_id=project_id,
        runtime_store=RuntimeStateStore(tmp_path, run_id, project_id),
    )
    runner_b = CommandRunner(
        tmp_path / "logs-b",
        run_id=run_id,
        project_id=project_id,
        runtime_store=RuntimeStateStore(tmp_path, run_id, project_id),
    )
    runner_a._publish_runtime(
        "STOPPED_SAFE",
        record=ProcessRecord(
            run_id=run_id, project_id=project_id, stage="md",
            replica=1, pid=101, state="STOPPED_SAFE",
        ),
        cwd=tmp_path,
    )
    runner_b._publish_runtime(
        "SAFE_STOP_TIMEOUT",
        record=ProcessRecord(
            run_id=run_id, project_id=project_id, stage="md",
            replica=2, pid=202, state="SAFE_STOP_TIMEOUT", alive=True,
        ),
        cwd=tmp_path,
    )

    state = read_runtime_state(tmp_path)
    assert state["workflow_state"] == "SAFE_STOP_TIMEOUT"
    assert {
        (record["replica"], record["pid"])
        for record in state["processes"]
    } == {(1, 101), (2, 202)}


def test_stale_runtime_generation_cannot_overwrite_new_generation(tmp_path):
    project_id = project_id_for_root(tmp_path)
    old_store = RuntimeStateStore(tmp_path, "run-old", project_id)
    new_store = RuntimeStateStore(tmp_path, "run-new", project_id)

    new_store.transition("RUNNING", marker="new")
    result = old_store.transition("FAILED", marker="old")

    state = read_runtime_state(tmp_path)
    assert state["run_id"] == "run-new"
    assert state["state"] == "RUNNING"
    assert state["marker"] == "new"
    assert result["stale_generation"] is True


def test_streaming_callback_failure_publishes_failed_terminal_state(tmp_path):
    run_id = "run-callback"
    project_id = project_id_for_root(tmp_path)
    runner = CommandRunner(
        tmp_path / "logs",
        stop_file=stop_request_path(tmp_path),
        run_id=run_id,
        project_id=project_id,
        runtime_store=RuntimeStateStore(tmp_path, run_id, project_id),
    )

    def fail_callback(_stream, _text):
        raise RuntimeError("callback boom")

    with pytest.raises(Exception, match="callback boom"):
        runner.run(
            [
                "python", "-u", "-c",
                "print('callback output', flush=True)",
            ],
            cwd=tmp_path,
            on_output=fail_callback,
        )

    state = read_runtime_state(tmp_path)
    assert state["workflow_state"] == "FAILED"
    assert state["process"]["alive"] is False
    events = (tmp_path / "logs" / "safe_stop.jsonl").read_text(
        encoding="utf-8",
    ).splitlines()
    assert json.loads(events[-1])["state"] == "FAILED"


def test_mdrun_metadata_is_forwarded_to_runner(tmp_path):
    checkpoint = tmp_path / "md.cpt"
    calls = []

    class CapturingRunner:
        def run(self, command, **kwargs):
            calls.append((command, kwargs))

    item = MdrunInvocation(
        ("gmx", "mdrun"),
        tmp_path,
        (),
        (),
        stage="md",
        replica=3,
        run_id="run-replica",
        checkpoint_paths=(checkpoint,),
    )
    _execute_mdrun(CapturingRunner(), item)

    assert calls[0][1]["stage"] == "md"
    assert calls[0][1]["replica"] == 3
    assert calls[0][1]["checkpoint_paths"] == [checkpoint]
