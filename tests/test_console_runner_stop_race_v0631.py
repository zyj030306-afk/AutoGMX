"""Deterministic ordering tests; no sleep-based probability of a stop race."""

import os
import subprocess
import threading
from unittest.mock import Mock

import pytest

from workflow import checkpoint_verifier
from workflow.process_control import SignalResult
from workflow.runner import CommandRunner
from workflow.errors import CommandExecutionError


class _ExitPipe:
    def __init__(self, exited, prior=b""):
        self.exited = exited
        self.prior = prior

    def read1(self, _size):
        if self.prior:
            prior, self.prior = self.prior, b""
            return prior
        assert self.exited.wait(5), "fixture process was not released"
        return b""

    def close(self):
        pass


class _Process:
    pid = 63101

    def __init__(self):
        self.returncode = None
        self.exited = threading.Event()
        self.stdout = _ExitPipe(self.exited)
        self.stderr = _ExitPipe(self.exited)
        self.kill = Mock()
        self.terminate = Mock()

    def poll(self):
        return self.returncode

    def set_output(self, stdout, stderr):
        self.stdout = _ExitPipe(self.exited, stdout.encode("utf-8"))
        self.stderr = _ExitPipe(self.exited, stderr.encode("utf-8"))

    def finish(self):
        self.returncode = 0
        self.exited.set()

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("fake-child", timeout)
        return self.returncode


@pytest.fixture
def stream_case(tmp_path, monkeypatch):
    process = _Process()
    entered = threading.Event()
    release = threading.Event()
    threads = []
    original_thread = threading.Thread
    options = {"delayed": True, "exits": True, "signal": "SIGNAL_SENT"}
    options["dispatch_entered"] = entered
    options["dispatch_release"] = release

    class JoinReleasedThread(original_thread):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.is_dispatcher = getattr(kwargs.get("target"), "__name__", "") == "dispatch_stop"
            threads.append(self)

        def start(self):
            super().start()
            if self.is_dispatcher:
                assert entered.wait(5), "dispatcher did not start"
                if not options["delayed"]:
                    # Force the opposite ordering: outcome assigned before poll.
                    super().join(timeout=5)
                    assert not self.is_alive()

        def join(self, timeout=None):
            if self.is_dispatcher:
                release.set()
            return super().join(timeout)

    class Backend:
        force_stop = Mock()

        def request_safe_stop(self, record, *, process=None):
            if options["exits"]:
                process.finish()
            entered.set()
            if options["delayed"]:
                assert release.wait(5), "main thread did not join dispatcher"
            return SignalResult(options["signal"], record.pid)

    backend = Backend()
    runner = CommandRunner(tmp_path / "logs", process_backend=backend)
    monkeypatch.setattr("workflow.runner.subprocess.Popen", lambda *args, **kwargs: process)
    monkeypatch.setattr("workflow.runner.threading.Thread", JoinReleasedThread)
    monkeypatch.setattr(runner, "_matching_stop_request", lambda _cwd: {"reason": "test stop"})
    original_verify = runner._verify_checkpoint
    verifications = []

    def verify_after_dispatch(record, **kwargs):
        dispatchers = [thread for thread in threads if thread.is_dispatcher]
        assert all(not thread.is_alive() for thread in dispatchers), "checkpoint verified before dispatcher completed"
        result = original_verify(record, **kwargs)
        verifications.append(result)
        return result

    monkeypatch.setattr(runner, "_verify_checkpoint", verify_after_dispatch)

    def run(paths=()):
        return runner._run_streaming(
            ("fake-child", "mdrun"), cwd=tmp_path, stdin=None,
            env=dict(os.environ), timeout=None, process_options={},
            on_output=lambda *_: None, checkpoint_paths=paths,
        )

    yield runner, process, backend, options, verifications, run
    release.set()
    process.finish()
    for thread in threads:
        original_thread.join(thread, timeout=5)
        assert not thread.is_alive(), "fixture leaked a thread"


@pytest.mark.parametrize("delayed", [True, False])
@pytest.mark.parametrize("checkpoint", ["none", "valid", "missing", "empty", "unreadable"])
def test_exit_before_or_after_dispatcher_preserves_checkpoint_gate(
    stream_case, tmp_path, monkeypatch, delayed, checkpoint,
):
    runner, process, backend, options, verifications, run = stream_case
    options["delayed"] = delayed
    path = tmp_path / "md.cpt"
    if checkpoint in {"valid", "unreadable"}:
        path.write_bytes(b"synthetic checkpoint")
    elif checkpoint == "empty":
        path.write_bytes(b"")
    if checkpoint == "unreadable":
        monkeypatch.setattr(checkpoint_verifier, "_readable", lambda _path: False)

    result, timed_out, cancelled, outcome = run(() if checkpoint == "none" else (path,))

    terminal = {
        "none": "STOPPED_SAFE", "valid": "STOPPED_SAFE",
        "missing": "CHECKPOINT_MISSING", "empty": "CHECKPOINT_EMPTY",
        "unreadable": "CHECKPOINT_UNREADABLE",
    }[checkpoint]
    assert outcome.state == terminal
    assert result.returncode == 130 and cancelled and not timed_out
    assert len(verifications) == 1
    if checkpoint == "none":
        assert verifications == [None]
    else:
        assert verifications[0].valid == (checkpoint == "valid")
        assert verifications[0].before[0].path == path
    record = runner._runtime_records[process.pid]
    assert record.state == terminal and record.alive is False
    process.kill.assert_not_called()
    process.terminate.assert_not_called()
    backend.force_stop.assert_not_called()


@pytest.mark.parametrize("signal,terminal", [
    ("SIGNAL_FAILED", "SIGNAL_FAILED"),
    ("SIGNAL_SENT", "SAFE_STOP_TIMEOUT"),
])
def test_unresolved_live_process_returns_without_force_or_checkpoint(
    stream_case, signal, terminal,
):
    runner, process, backend, options, verifications, run = stream_case
    options.update(delayed=False, exits=False, signal=signal)
    result, timed_out, cancelled, outcome = run()
    assert outcome.state == terminal
    assert result.returncode == 130 and cancelled and not timed_out
    assert process.poll() is None
    assert runner._runtime_records[process.pid].alive is True
    assert not verifications
    process.kill.assert_not_called()
    process.terminate.assert_not_called()
    backend.force_stop.assert_not_called()


def test_natural_exit_verifies_checkpoint_without_stop_dispatch(stream_case, tmp_path):
    runner, process, backend, _options, verifications, run = stream_case
    path = tmp_path / "md.cpt"
    path.write_bytes(b"synthetic checkpoint")
    process.finish()
    result, timed_out, cancelled, outcome = run((path,))
    assert outcome.state == "PROCESS_EXITED"
    assert outcome.checkpoint_state == "CHECKPOINT_VALID"
    assert result.returncode == 0 and not timed_out and not cancelled
    assert len(verifications) == 1 and verifications[0].valid
    process.kill.assert_not_called()
    process.terminate.assert_not_called()
    backend.force_stop.assert_not_called()


@pytest.mark.parametrize("delayed", [True, False])
def test_dispatch_persistence_failure_retains_missing_checkpoint(
    stream_case, tmp_path, monkeypatch, delayed,
):
    runner, process, backend, options, verifications, run = stream_case
    failure = PermissionError("runtime unavailable")
    options["delayed"] = delayed
    publish = runner._publish_runtime

    def fail_dispatch(state, **kwargs):
        if state == "SIGNAL_DISPATCHING":
            # Drive EOF before the dispatcher returns, using the fixture's
            # process event and dispatcher-entry handshake.
            process.finish()
            options["dispatch_entered"].set()
            # SIGNAL_DISPATCHING now belongs to the caller, before worker
            # startup. A failed durable dispatch must never start that worker.
            raise failure
        return publish(state, **kwargs)

    monkeypatch.setattr(runner, "_publish_runtime", fail_dispatch)
    with pytest.raises(CommandExecutionError) as caught:
        run((tmp_path / "missing.cpt",))
    assert caught.value.__cause__ is failure
    assert caught.value.stop_diagnostics["alive"] is False
    assert caught.value.stop_diagnostics["exit_code"] == 0
    assert caught.value.stop_diagnostics["checkpoint_state"] == "CHECKPOINT_MISSING"
    assert len(verifications) == 1 and verifications[0].valid is False
    assert runner._runtime_records[process.pid].state == "FAILED"
    process.kill.assert_not_called()
    process.terminate.assert_not_called()
    backend.force_stop.assert_not_called()
