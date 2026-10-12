"""Stop publication failures retain observations; ordering uses events only."""

import os
import queue
import subprocess
import threading
from unittest.mock import Mock

import pytest

from test_console_runner_stop_race_v0631 import stream_case  # noqa: F401
from workflow import checkpoint_verifier
from workflow.errors import CommandExecutionError
from workflow.runtime_state import RuntimeStateStore


@pytest.mark.parametrize("execution", ["stream-eof-first", "stream-dispatch-first", "interruptible"])
@pytest.mark.parametrize("sustained", [False, True])
@pytest.mark.parametrize("checkpoint", ["none", "valid", "missing", "empty", "unreadable"])
@pytest.mark.parametrize("boundary", [
    "STOP_REQUESTED", "SIGNAL_DISPATCHING", "SIGNAL_SENT", "PROCESS_EXITED",
    "CHECKPOINT_PENDING", "verdict", "terminal",
])
def test_stop_publication_failure_matrix(
    stream_case, tmp_path, monkeypatch, execution, sustained, checkpoint, boundary,
):
    if checkpoint == "none" and boundary in {"CHECKPOINT_PENDING", "verdict"}:
        pytest.skip("No checkpoint publication when none is configured")
    runner, process, backend, options, verifications, stream_run = stream_case
    streaming = execution != "interruptible"
    options["delayed"] = execution == "stream-eof-first"
    path = tmp_path / "md.cpt"
    if checkpoint in {"valid", "unreadable"}:
        path.write_bytes(b"synthetic checkpoint")
    elif checkpoint == "empty":
        path.write_bytes(b"")
    if checkpoint == "unreadable":
        monkeypatch.setattr(checkpoint_verifier, "_readable", lambda _: False)
    verdict = {
        "none": None, "valid": "CHECKPOINT_VALID", "missing": "CHECKPOINT_MISSING",
        "empty": "CHECKPOINT_EMPTY", "unreadable": "CHECKPOINT_UNREADABLE",
    }[checkpoint]
    target = verdict if boundary == "verdict" else (
        "STOPPED_SAFE" if checkpoint in {"none", "valid"} else verdict
    ) if boundary == "terminal" else boundary
    failure = PermissionError("first runtime failure")
    secondary = OSError("diagnostic publication also unavailable")
    publish = runner._publish_runtime
    states = []
    failed = False

    def injected(state, **kwargs):
        nonlocal failed
        states.append(state)
        # Invalid checkpoint verdict and terminal use the same state name;
        # identify terminal by its outcome rather than by occurrence count.
        matches = state == target
        if boundary == "terminal":
            matches = matches and kwargs.get("outcome") is not None
        elif boundary == "verdict":
            matches = matches and kwargs.get("checkpoint") is not None
        if matches and not failed:
            failed = True
            process.finish()
            options["dispatch_entered"].set()
            raise failure
        if failed and sustained:
            raise secondary
        return publish(state, **kwargs)

    monkeypatch.setattr(runner, "_publish_runtime", injected)

    def communicate(input=None, timeout=None):
        if process.poll() is None:
            raise subprocess.TimeoutExpired("fake-child", timeout)
        return "kept stdout", "kept stderr"

    process.communicate = communicate
    run = stream_run if streaming else lambda paths: runner._run_interruptible(
        ("fake-child", "mdrun"), cwd=tmp_path, stdin=None, env=dict(os.environ),
        timeout=None, process_options={}, checkpoint_paths=paths,
    )
    with pytest.raises(CommandExecutionError) as caught:
        run(() if checkpoint == "none" else (path,))
    error = caught.value
    assert failed and error.__cause__ is failure
    assert error.stop_diagnostics["state"] == "FAILED"
    assert error.stop_diagnostics["alive"] is False
    assert error.stop_diagnostics["exit_code"] == 0
    assert error.stop_diagnostics["checkpoint_configured"] == (checkpoint != "none")
    assert error.stop_diagnostics["checkpoint_verified"] == (checkpoint != "none")
    assert error.stop_diagnostics["checkpoint_state"] == verdict
    assert error.stop_diagnostics["observations_persisted"] is False
    assert runner._runtime_records[process.pid].state == "FAILED"
    assert states[-1] == "FAILED"
    if sustained:
        assert secondary in error.stop_diagnostics["secondary_errors"]
    if not streaming:
        assert error.stop_diagnostics["stdout"] == "kept stdout"
        assert error.stop_diagnostics["stderr"] == "kept stderr"
    process.kill.assert_not_called()
    process.terminate.assert_not_called()
    backend.force_stop.assert_not_called()


@pytest.mark.parametrize("boundary", ["STOP_REQUESTED", "SIGNAL_DISPATCHING"])
@pytest.mark.parametrize("already_blocked", [False, True])
def test_live_stop_failure_drains_beyond_queue_capacity_after_return(
    stream_case, tmp_path, monkeypatch, boundary, already_blocked,
):
    runner, process, backend, options, _verifications, _run = stream_case
    options.update(delayed=False, exits=False)
    release_output = threading.Event()
    prior_seen = threading.Event()
    queue_full = threading.Event()
    queues = []
    original_queue = queue.Queue

    class ObservedQueue(original_queue):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            queues.append(self)

        def put(self, item, *args, **kwargs):
            if self.full():
                queue_full.set()
            return super().put(item, *args, **kwargs)

    class OutputPipe:
        def __init__(self, prior=b""):
            self.prior = prior
            self.remaining = 512
            self.closed = threading.Event()

        def read1(self, _size):
            if self.prior:
                prior, self.prior = self.prior, b""
                return prior
            assert release_output.wait(5), "post-return output was not released"
            if self.remaining:
                self.remaining -= 1
                return b"later output\n"
            return b""

        def close(self):
            self.closed.set()

    process.stdout = OutputPipe(b"prior output\n")
    process.stderr = OutputPipe()
    monkeypatch.setattr("workflow.runner.queue.Queue", ObservedQueue)
    monkeypatch.setattr(runner, "_matching_stop_request", lambda _cwd: (
        {"reason": "test stop"} if prior_seen.is_set() else None
    ))
    publish = runner._publish_runtime
    primary = PermissionError("pre-signal persistence failed")
    signal = Mock(wraps=backend.request_safe_stop)
    monkeypatch.setattr(backend, "request_safe_stop", signal)

    def fail_dispatch(state, **kwargs):
        if state == boundary:
            if already_blocked:
                # Main is inside publication/start; fill the bounded queue
                # before it resumes, placing readers in an outstanding put.
                release_output.set()
                assert queue_full.wait(5), "fixture queue did not fill"
            options["dispatch_entered"].set()
            raise primary
        return publish(state, **kwargs)

    monkeypatch.setattr(runner, "_publish_runtime", fail_dispatch)
    with pytest.raises(CommandExecutionError) as caught:
        runner._run_streaming(
            ("fake-child", "mdrun"), cwd=tmp_path, stdin=None,
            env=dict(os.environ), timeout=None, process_options={},
            on_output=lambda *_args: prior_seen.set(),
        )
    assert caught.value.__cause__ is primary
    assert caught.value.stop_diagnostics["stdout"] == "prior output\n"
    assert caught.value.stop_diagnostics["alive"] is True
    assert runner._runtime_records[process.pid].alive is True
    assert process.poll() is None
    assert len(queues) == 1 and queues[0].maxsize == 128
    release_output.set()
    try:
        assert process.stdout.closed.wait(5), "stdout reader blocked after return"
        assert process.stderr.closed.wait(5), "stderr reader blocked after return"
        assert process.stdout.remaining == process.stderr.remaining == 0
        assert process.poll() is None, "reader drain required ending the owned child"
        signal.assert_not_called()
        backend.force_stop.assert_not_called()
        process.kill.assert_not_called()
        process.terminate.assert_not_called()
    finally:
        # The unfixed RED path needs a test-only consumer to release blocked
        # readers. This cleanup is never used to satisfy the drain assertions.
        process.finish()
        while not (process.stdout.closed.is_set() and process.stderr.closed.is_set()):
            queues[0].get(timeout=5)
        while not queues[0].empty():
            queues[0].get_nowait()


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("surface", ["runtime", "safe_stop_log", "stop_request", "command_log"])
def test_actual_persistence_surfaces_keep_original_failure(
    stream_case, tmp_path, monkeypatch, streaming, surface,
):
    runner, process, backend, options, _verifications, stream_run = stream_case
    options["delayed"] = False
    monkeypatch.setattr(runner, "raise_if_cancelled", lambda: None)
    failure = PermissionError(f"{surface} unavailable")

    def refuse(*args, **kwargs):
        process.finish()
        options["dispatch_entered"].set()
        raise failure

    if surface == "runtime":
        runner.runtime_store = RuntimeStateStore(tmp_path, "test-run", "test-project")
        transition = runner.runtime_store.transition

        def fail_transition(state, **kwargs):
            if state != "RUNNING":
                return refuse()
            return transition(state, **kwargs)

        monkeypatch.setattr(runner.runtime_store, "transition", fail_transition)
    elif surface == "safe_stop_log":
        from workflow.runner import append_safe_stop_event

        def fail_log(root, event):
            if event["state"] != "RUNNING":
                return refuse()
            return append_safe_stop_event(root, event)

        monkeypatch.setattr("workflow.runner.append_safe_stop_event", fail_log)
    elif surface == "stop_request":
        monkeypatch.setattr("workflow.runner.update_stop_request_status", refuse)
    else:
        monkeypatch.setattr(runner, "_append_command_record", refuse)

    def communicate(input=None, timeout=None):
        if process.poll() is None:
            raise subprocess.TimeoutExpired("fake-child", timeout)
        return "output preserved", "error preserved"

    process.communicate = communicate
    with pytest.raises(CommandExecutionError) as caught:
        runner.run(
            ("fake-child", "mdrun"), cwd=tmp_path,
            checkpoint_paths=(tmp_path / "missing.cpt",),
            on_output=(lambda *_: None) if streaming else None,
        )
    assert caught.value.__cause__ is failure
    assert caught.value.stop_diagnostics["checkpoint_state"] == "CHECKPOINT_MISSING"
    assert caught.value.stop_diagnostics["alive"] is False
    assert runner._runtime_records[process.pid].state == "FAILED"
    process.kill.assert_not_called()
    process.terminate.assert_not_called()
    backend.force_stop.assert_not_called()


def test_callback_error_precedes_runtime_error_and_keeps_output(
    stream_case, tmp_path, monkeypatch,
):
    runner, process, backend, options, _verifications, _run = stream_case
    options["delayed"] = False
    callback_failure = RuntimeError("callback boom")
    runtime_failure = PermissionError("runtime boom")
    publish = runner._publish_runtime

    class OutputPipe:
        sent = False

        def read1(self, _size):
            if not self.sent:
                self.sent = True
                return b"output before failure\n"
            assert process.exited.wait(5)
            return b""

        def close(self):
            pass

    process.stdout = OutputPipe()

    def injected(state, **kwargs):
        if state == "SIGNAL_DISPATCHING":
            process.finish()
            options["dispatch_entered"].set()
            raise runtime_failure
        return publish(state, **kwargs)

    def callback(*_args):
        raise callback_failure

    monkeypatch.setattr(runner, "_publish_runtime", injected)
    with pytest.raises(CommandExecutionError) as caught:
        runner._run_streaming(
            ("fake-child", "mdrun"), cwd=tmp_path, stdin=None,
            env=dict(os.environ), timeout=None, process_options={},
            checkpoint_paths=(tmp_path / "missing.cpt",), on_output=callback,
        )
    assert caught.value.__cause__ is callback_failure
    diagnostics = caught.value.stop_diagnostics
    assert runtime_failure in diagnostics["secondary_errors"]
    assert diagnostics["stdout"] == "output before failure\n"
    assert diagnostics["checkpoint_state"] == "CHECKPOINT_MISSING"
    assert diagnostics["alive"] is False
    backend.force_stop.assert_not_called()


def test_verifier_error_never_converts_configured_unverified_checkpoint_to_safe(
    stream_case, tmp_path, monkeypatch,
):
    runner, process, backend, options, _verifications, run = stream_case
    options["delayed"] = False
    failure = OSError("checkpoint observation unavailable")
    monkeypatch.setattr(checkpoint_verifier, "verify", Mock(side_effect=failure))
    with pytest.raises(CommandExecutionError) as caught:
        run((tmp_path / "md.cpt",))
    assert caught.value.__cause__ is failure
    assert caught.value.stop_diagnostics["checkpoint_configured"] is True
    assert caught.value.stop_diagnostics["checkpoint_verified"] is False
    assert caught.value.stop_diagnostics["checkpoint_state"] is None
    backend.force_stop.assert_not_called()
    process.kill.assert_not_called()
    process.terminate.assert_not_called()


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.parametrize("boundary", ["STOP_REQUESTED", "SIGNAL_DISPATCHING"])
def test_live_pre_dispatch_failure_completes_without_signalling(
    stream_case, tmp_path, monkeypatch, streaming, configured, boundary,
):
    runner, process, backend, options, verifications, stream_run = stream_case
    options.update(delayed=False, exits=False)
    failure = PermissionError("dispatch persistence refused")
    publish = runner._publish_runtime
    signal = Mock(wraps=backend.request_safe_stop)
    monkeypatch.setattr(backend, "request_safe_stop", signal)

    def injected(state, **kwargs):
        if state == boundary:
            options["dispatch_entered"].set()
            raise failure
        return publish(state, **kwargs)

    monkeypatch.setattr(runner, "_publish_runtime", injected)
    process.communicate = Mock(side_effect=subprocess.TimeoutExpired(
        "fake-child", .4, output=b"partial output", stderr=b"partial error",
    ))
    paths = (tmp_path / "not-yet-verified.cpt",) if configured else ()
    completed = threading.Event()
    errors = []

    def call():
        try:
            if streaming:
                stream_run(paths)
            else:
                runner._run_interruptible(
                    ("fake-child", "mdrun"), cwd=tmp_path, stdin=None,
                    env=dict(os.environ), timeout=None, process_options={},
                    checkpoint_paths=paths,
                )
        except Exception as exc:
            errors.append(exc)
        finally:
            completed.set()

    caller = threading.Thread(target=call, daemon=True)
    caller.start()
    assert completed.wait(5), "caller waited for an outcome that will never exist"
    caller.join(timeout=5)
    assert len(errors) == 1 and isinstance(errors[0], CommandExecutionError)
    assert errors[0].__cause__ is failure
    diagnostics = errors[0].stop_diagnostics
    assert diagnostics["alive"] is True and diagnostics["exit_code"] is None
    assert diagnostics["checkpoint_configured"] is configured
    assert diagnostics["checkpoint_verified"] is False
    assert diagnostics["checkpoint_state"] is None
    if not streaming:
        assert diagnostics["stdout"] == "partial output"
        assert diagnostics["stderr"] == "partial error"
    assert not verifications
    signal.assert_not_called()
    backend.force_stop.assert_not_called()
    process.kill.assert_not_called()
    process.terminate.assert_not_called()
