from __future__ import annotations

import signal
from pathlib import Path
from types import SimpleNamespace

from workflow import runner
from workflow.control import read_stop_request, request_stop, stop_request_path


class _Process:
    pid = 18432

    def __init__(self):
        self.signals = []
        self.returncode = None

    def poll(self):
        return self.returncode

    def send_signal(self, value):
        self.signals.append(value)

    def wait(self, timeout=None):
        self.returncode = 130
        return self.returncode


def test_safe_signal_failure_is_structured_and_never_forces(monkeypatch):
    process = _Process()
    process.send_signal = lambda _value: (_ for _ in ()).throw(OSError("console unavailable"))
    process.terminate = lambda: (_ for _ in ()).throw(AssertionError("safe stop must not force"))
    outcome = runner.CommandRunner._request_process_stop(
        process, mdrun=True, allow_force=False,
    )
    assert outcome.state == "SIGNAL_FAILED"
    assert outcome.pid == 18432
    assert outcome.error_type == "OSError"
    assert "console unavailable" in outcome.error_message


def test_stop_request_status_records_pid_and_command(tmp_path, monkeypatch):
    process = _Process()
    runner_instance = runner.CommandRunner(
        tmp_path / "logs", stop_file=stop_request_path(tmp_path),
    )
    request_stop(tmp_path, confirm_force=True)
    monkeypatch.setattr(runner_instance, "_request_process_stop", lambda *a, **k: runner.ProcessStopOutcome(
        "SIGNAL_SENT", pid=process.pid, signal_name="CTRL_BREAK_EVENT",
    ))
    outcome = runner_instance._request_process_stop(process, mdrun=True, allow_force=False)
    runner.update_stop_request_status(
        runner_instance.stop_file,
        outcome.state,
        details=outcome.details() | {"command": ["gmx", "mdrun"], "cwd": str(tmp_path)},
    )
    payload = read_stop_request(runner_instance.stop_file)
    assert payload["status"] == "SIGNAL_SENT"
    assert payload["details"]["pid"] == process.pid
    assert payload["details"]["command"] == ["gmx", "mdrun"]


def test_windows_stop_creation_uses_process_group_without_new_console(monkeypatch, tmp_path):
    captured = {}

    class FakePopen:
        pid = 9
        returncode = 0
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
        def communicate(self, input=None, timeout=None):
            return "", ""
        def poll(self):
            return 0

    monkeypatch.setattr(runner.os, "name", "nt")
    monkeypatch.setattr(runner.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(runner.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(runner.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200, raising=False)
    stop_file = stop_request_path(tmp_path)
    result = runner.CommandRunner(tmp_path / "logs", stop_file=stop_file, dry_run=False).run(
        ["gmx", "mdrun"], cwd=tmp_path, allow_failure=True,
    )
    assert result.returncode == 0
    assert captured["creationflags"] == runner.subprocess.CREATE_NEW_PROCESS_GROUP
