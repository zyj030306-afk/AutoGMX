"""Task 6 integration tests using the production Windows process backend.

The marker tests are intentionally real-process tests.  They are skipped on
non-Windows hosts because POSIX signal emulation cannot establish the Windows
console-control contract.  Every process started here is retained in
``tracked`` and cleaned up by PID/handle in fixture teardown.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import psutil

from workflow.control import request_stop, stop_request_path
from workflow.process_control import (
    WindowsProcessController,
    register_process,
)
from workflow.runtime_state import RuntimeStateStore, project_id_for_root, read_runtime_state
from workflow.runner import CommandRunner

from gromacs_safe_stop_fixture import resolve_gromacs, run_gromacs, write_neutral_system


pytestmark = pytest.mark.windows_integration
WINDOWS_REASON = "real Windows console control is required"


@pytest.fixture
def tracked_processes():
    tracked: list[subprocess.Popen] = []
    yield tracked
    # Only handles created by this fixture are touched.  Do not discover or
    # signal unrelated processes by image/name.
    for process in reversed(tracked):
        alive = process.is_running() if isinstance(process, psutil.Process) else process.poll() is None
        if alive:
            try:
                process.kill()
            except (OSError, ProcessLookupError, psutil.Error):
                pass
        try:
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired, psutil.Error):
            pass


def _child_command(root: Path, *, ignore: bool = False, spawn: bool = False) -> list[str]:
    command = [
        sys.executable,
        str(Path(__file__).with_name("windows_safe_stop_child.py")),
        "--started-marker",
        str(root / "started.json"),
        "--stopped-marker",
        str(root / "stopped.json"),
        "--sleep",
        "3600",
    ]
    if ignore:
        command.append("--ignore-signal")
    if spawn:
        command.extend(
            [
                "--spawn-child",
                "--descendant-started-marker",
                str(root / "descendant-started.json"),
                "--descendant-stopped-marker",
                str(root / "descendant-stopped.json"),
            ]
        )
    return command


def _start_child(root: Path, tracked: list[subprocess.Popen], **kwargs) -> subprocess.Popen:
    root.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        _child_command(root, **kwargs),
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=WindowsProcessController.creation_flags(True),
    )
    tracked.append(process)
    marker = root / "started.json"
    deadline = time.monotonic() + 10
    while not marker.is_file() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert marker.is_file(), f"child failed to publish started marker (rc={process.poll()})"
    return process


def _record(process: subprocess.Popen, root: Path, *, run_id: str, replica: int = 1):
    return register_process(
        process,
        run_id=run_id,
        project_id=project_id_for_root(root),
        project_root=root,
        stage="md",
        replica=replica,
        command=list(process.args),
        cwd=root,
        checkpoint_paths=(),
    )


@pytest.mark.skipif(os.name != "nt", reason=WINDOWS_REASON)
def test_tampered_actual_process_record_is_rejected_before_signal(tracked_processes, tmp_path):
    """A live handle cannot bypass the durable ownership identity."""
    process = _start_child(tmp_path, tracked_processes)
    record = _record(process, tmp_path, run_id="task6-tampered")
    tampered = type(record)(**{
        **record.to_dict(),
        "command": [sys.executable, "--not-the-registered-command"],
    })

    result = WindowsProcessController().request_safe_stop(tampered, process=process)
    assert result.state == "SIGNAL_FAILED"
    assert result.error_type == "ProcessOwnershipError"
    assert process.poll() is None, "tampered record must not signal the child"


@pytest.mark.skipif(os.name != "nt", reason=WINDOWS_REASON)
def test_real_ctrl_break_reports_signal_marker_and_exit(tracked_processes, tmp_path):
    process = _start_child(tmp_path, tracked_processes)
    record = _record(process, tmp_path, run_id="task6-signal")

    result = WindowsProcessController().request_safe_stop(record, process=process)
    assert result.state == "SIGNAL_SENT", result

    stopped = tmp_path / "stopped.json"
    deadline = time.monotonic() + 10
    while not stopped.is_file() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert stopped.is_file(), "CTRL_BREAK handler marker was not written"
    marker = None
    while time.monotonic() < deadline:
        try:
            marker = json.loads(stopped.read_text(encoding="utf-8"))
            break
        except (OSError, json.JSONDecodeError):
            time.sleep(0.02)
    assert marker and marker["state"] == "STOPPED"
    assert process.wait(timeout=10) == 0


@pytest.mark.skipif(os.name != "nt", reason=WINDOWS_REASON)
def test_wrong_pid_and_already_exited_are_structured(tracked_processes, tmp_path):
    process = _start_child(tmp_path / "wrong", tracked_processes)
    record = _record(process, tmp_path / "wrong", run_id="task6-wrong")
    wrong = type(record)(**{**record.to_dict(), "pid": record.pid + 100000})
    failed = WindowsProcessController().request_safe_stop(wrong)
    assert failed.state == "SIGNAL_FAILED"
    assert failed.error_type in {"ProcessLookupError", "NoSuchProcess", "OSError"}
    assert process.poll() is None

    exited_root = tmp_path / "exited"
    exited = _start_child(exited_root, tracked_processes)
    exited_record = _record(exited, exited_root, run_id="task6-exited")
    exited.send_signal(signal.CTRL_BREAK_EVENT)
    assert exited.wait(timeout=10) == 0
    result = WindowsProcessController().request_safe_stop(exited_record, process=exited)
    assert result.state == "PROCESS_EXITED"


@pytest.mark.skipif(os.name != "nt", reason=WINDOWS_REASON)
def test_safe_timeout_does_not_force_and_explicit_force_is_scoped(
    tracked_processes, tmp_path,
):
    root = tmp_path / "timeout"
    run_id = "task6-timeout"
    project_id = project_id_for_root(root)
    store = RuntimeStateStore(root, run_id, project_id)
    runner = CommandRunner(
        root / "logs",
        stop_file=stop_request_path(root),
        run_id=run_id,
        project_id=project_id,
        runtime_store=store,
    )
    runner.safe_stop_grace_default = 0.2
    outcome: dict[str, object] = {}
    def run_command() -> None:
        try:
            outcome["result"] = runner.run(
                _child_command(root, ignore=True), cwd=root, allow_failure=True,
            )
        except BaseException as exc:  # surfaced below with process cleanup
            outcome["error"] = exc
    thread = threading.Thread(target=run_command, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not runner._runtime_records and time.monotonic() < deadline:
        time.sleep(0.02)
    assert runner._runtime_records, "runner did not publish a registered child"
    record = next(iter(runner._runtime_records.values()))
    process = psutil.Process(record.pid)
    tracked_processes.append(process)
    started = None
    while time.monotonic() < deadline and process.is_running():
        try:
            started = json.loads((root / 'started.json').read_text(encoding='utf-8'))
            if started.get('state') == 'STARTED' and started.get('pid') == record.pid:
                break
        except (OSError, json.JSONDecodeError):
            pass
        time.sleep(0.02)
    assert started and started.get('state') == 'STARTED' and started.get('pid') == record.pid, (
        'registered child did not publish matching handler readiness')
    request_stop(root, run_id=run_id, project_id=project_id)
    thread.join(timeout=20)
    assert not thread.is_alive(), "runner did not return after bounded safe-stop timeout"
    assert "error" not in outcome, outcome.get("error")
    result = outcome["result"]
    assert result.returncode == 130
    assert read_runtime_state(root)["workflow_state"] == "SAFE_STOP_TIMEOUT"
    assert process.is_running(), "SAFE timeout unexpectedly terminated the child"
    stopped = json.loads((root / 'stopped.json').read_text(encoding='utf-8'))
    assert stopped['state'] == 'IGNORED' and stopped['pid'] == record.pid

    forced = WindowsProcessController().force_stop(record, process=process)
    assert forced.state == "STOPPED_FORCE"
    process.wait(timeout=10)


@pytest.mark.skipif(os.name != "nt", reason=WINDOWS_REASON)
def test_real_force_only_terminates_project_a_tree(tracked_processes, tmp_path):
    project_a = tmp_path / "project-a"
    project_b = tmp_path / "project-b"
    process_a = _start_child(project_a, tracked_processes, spawn=True)
    process_b = _start_child(project_b, tracked_processes, spawn=True)
    controller = WindowsProcessController()
    record_a = _record(process_a, project_a, run_id="task6-a")
    record_b = _record(process_b, project_b, run_id="task6-b")

    forced = controller.force_stop(record_a, process=process_a)
    assert forced.state == "STOPPED_FORCE"
    assert process_a.wait(timeout=10) is not None
    assert process_b.poll() is None, "force on Project A affected Project B"
    assert (project_b / "started.json").is_file()
    controller.force_stop(record_b, process=process_b)
    assert process_b.wait(timeout=10) is not None


def _checkpoint_step(text: str) -> int | None:
    match = re.search(r"\bstep\s*[=:]\s*(\d+)", text, re.IGNORECASE)
    return int(match.group(1)) if match else None


@pytest.mark.skipif(os.name != "nt", reason=WINDOWS_REASON)
def test_real_gromacs_safe_stop_checkpoint_and_cpi_resume(tracked_processes, tmp_path):
    executable = resolve_gromacs()
    if executable is None:
        pytest.skip("GROMACS unavailable: set AUTOGMX_GMX or provide gmx on PATH")

    gro, top, mdp = write_neutral_system(tmp_path)
    grompp = run_gromacs(
        executable,
        ["grompp", "-f", str(mdp), "-c", str(gro), "-p", str(top), "-o", "safe.tpr"],
        cwd=tmp_path,
        timeout=120,
    )
    assert grompp.returncode == 0, grompp.stdout[-4000:]

    process = subprocess.Popen(
        [executable, "mdrun", "-deffnm", "safe", "-s", "safe.tpr", "-nsteps", "200000", "-nt", "1"],
        cwd=str(tmp_path), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=WindowsProcessController.creation_flags(True),
    )
    tracked_processes.append(process)
    record = _record(process, tmp_path, run_id="task6-gmx")
    try:
        deadline = time.monotonic() + 60
        step_seen = False
        while process.poll() is None and time.monotonic() < deadline:
            log_path = tmp_path / "safe.log"
            if log_path.is_file():
                try:
                    step_seen = bool(re.search(r"\bstep\b", log_path.read_text(errors="replace"), re.IGNORECASE))
                except OSError:
                    pass
            if step_seen and (tmp_path / "safe.cpt").is_file():
                break
            time.sleep(0.1)
        assert process.poll() is None, "GROMACS exited before a checkpoint was created"
        assert step_seen, "GROMACS did not record a simulation step before stop"
        assert (tmp_path / "safe.cpt").stat().st_size > 0

        stop = WindowsProcessController().request_safe_stop(record, process=process)
        assert stop.state == "SIGNAL_SENT", stop
        process.wait(timeout=60)
        assert process.returncode is not None
        dump_before = run_gromacs(executable, ["dump", "-cp", "safe.cpt"], cwd=tmp_path, timeout=30)
        assert dump_before.returncode == 0, dump_before.stdout[-4000:]
        before_step = _checkpoint_step(dump_before.stdout)
        assert before_step is not None, "checkpoint dump did not expose a step"

        resumed = run_gromacs(
            executable,
            ["mdrun", "-deffnm", "safe", "-s", "safe.tpr", "-cpi", "safe.cpt", "-append", "-nsteps", str(before_step + 1000), "-nt", "1"],
            cwd=tmp_path,
            timeout=120,
        )
        assert resumed.returncode == 0, resumed.stdout[-4000:]
        dump_after = run_gromacs(executable, ["dump", "-cp", "safe.cpt"], cwd=tmp_path, timeout=30)
        assert dump_after.returncode == 0
        after_step = _checkpoint_step(dump_after.stdout)
        assert after_step is not None and after_step > before_step
        assert (tmp_path / "safe.xtc").is_file() or (tmp_path / "safe.trr").is_file()
    finally:
        if process.poll() is None:
            try:
                WindowsProcessController().force_stop(record, process=process)
            except Exception:
                pass
