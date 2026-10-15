"""Finite inherited pipes and deterministic post-exit drain boundaries."""

import json
import io
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import traceback
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from workflow.runner import CommandResult, CommandRunner, _CommandOutput
from workflow.errors import CommandExecutionError, DependencyError
from workflow.process_control import SignalResult
from workflow.runtime_state import RuntimeStateStore
from workflow.runner import _StopDispatch


def _release_and_join_output_readers(output, release, monotonic):
    output.discard()
    release.set()
    deadline = monotonic() + 3
    for reader in output.readers:
        reader.join(timeout=max(0.0, deadline - monotonic()))
    assert all(not reader.is_alive() for reader in output.readers)


@pytest.mark.parametrize("streaming", [False, True])
def test_normal_parent_exit_returns_before_released_descendant(tmp_path, monkeypatch, streaming):
    runner = CommandRunner(tmp_path / "logs", resume=True)
    real_monotonic = time.monotonic
    real_popen = subprocess.Popen
    real_output = _CommandOutput
    release = tmp_path / "descendant-release"
    finished = tmp_path / "descendant-finished"
    pid_path = tmp_path / "descendant-pid"
    child = ("import os,time;from pathlib import Path;"
             "Path('descendant-pid').write_text(str(os.getpid()));"
             "Path('descendant-ready').write_text('ready');"
             "deadline=time.monotonic()+15;"
             "\nwhile not Path('descendant-release').exists() and time.monotonic()<deadline: time.sleep(.01)"
             "\nPath('descendant-finished').write_text('released' if Path('descendant-release').exists() else 'safety-expired')")
    code = ("import subprocess,sys,time;from pathlib import Path;"
            f"subprocess.Popen([sys.executable,'-B','-c',{child!r}],stdout=sys.stdout,stderr=sys.stderr);"
            "deadline=time.monotonic()+5;"
            "\nwhile not Path('descendant-ready').exists() and time.monotonic()<deadline: time.sleep(.01)"
            "\nif not Path('descendant-ready').exists(): raise RuntimeError('descendant not ready')"
            "\nPath('result.dat').write_text('ok');print('descendant launched',flush=True)")
    process_refs = []
    outputs = []
    holder = {}
    timing = {"streaming": streaming}
    cleanup_errors = []
    primary = None

    class ObservedProcess:
        def __init__(self, process):
            self.process = process
            self.first_exit_observed = None

        def poll(self):
            result = self.process.poll()
            if result is not None and self.first_exit_observed is None:
                self.first_exit_observed = real_monotonic()
            return result

        def __getattr__(self, name):
            return getattr(self.process, name)

    def observed_popen(*args, **kwargs):
        process = ObservedProcess(real_popen(*args, **kwargs))
        process_refs.append(process)
        return process

    def capture_output(*args, **kwargs):
        output = real_output(*args, **kwargs)
        outputs.append(output)
        return output

    monkeypatch.setattr("workflow.runner.subprocess.Popen", observed_popen)
    monkeypatch.setattr("workflow.runner._CommandOutput", capture_output)

    def call_runner():
        try:
            result = runner.run([sys.executable, "-B", "-c", code], cwd=tmp_path,
                timeout=None, allow_failure=True, expected_outputs=[tmp_path / "result.dat"],
                on_output=(lambda *_: None) if streaming else None)
            holder["result"] = result
            holder["returned_at"] = real_monotonic()
            holder["return_snapshot"] = {
                "release_exists": release.exists(), "descendant_finished": finished.exists()}
        except BaseException as exc:
            holder["error"] = exc
            holder["traceback"] = traceback.format_exc()

    caller = threading.Thread(target=call_runner, name="inherited-pipe-runner")
    caller.start()
    try:
        caller.join(timeout=10)
        timing.update({"first_exit_observed": process_refs[0].first_exit_observed if process_refs else None,
            "returned_at": holder.get("returned_at"),
            "return_snapshot": holder.get("return_snapshot"),
            "caller_error": holder.get("traceback")})
        (tmp_path / "timing.json").write_text(json.dumps(timing), encoding="utf-8")
        assert not caller.is_alive(), "runner exceeded 10-second watchdog"
        assert "error" not in holder, holder.get("traceback")
        assert process_refs and process_refs[0].first_exit_observed is not None
        result = holder["result"]
        observed_at = process_refs[0].first_exit_observed
        returned_at = holder["returned_at"]
        return_snapshot = holder["return_snapshot"]
        assert returned_at - observed_at < 2.0
        assert result.returncode == 0
        assert result.stdout == "descendant launched\n"
        assert not return_snapshot["release_exists"]
        assert not return_snapshot["descendant_finished"]
        assert not result.output_complete
        assert result.output_incomplete_reason == "pipe_eof_timeout"
        assert (tmp_path / "result.dat").read_text() == "ok"
        record = json.loads(runner.command_log.read_text().splitlines()[-1])
        assert record["returncode"] == 0 and record["timed_out"] is False
        assert record["stdout"] == result.stdout
        assert record["output_complete"] is False
        assert record["output_incomplete_reason"] == "pipe_eof_timeout"
        assert "COMMAND_OUTPUT_INCOMPLETE" in record["diagnostics"]
        assert not list(runner.command_checkpoints.glob("*.json"))
    except BaseException as exc:
        primary = exc
    finally:
        try:
            release.write_text("release", encoding="utf-8")
        except OSError as exc:
            cleanup_errors.append(exc)
        timing["released_at"] = real_monotonic()
        caller.join(timeout=5)
        deadline = real_monotonic() + 3
        if primary is not None:
            for observed in process_refs:
                process = observed.process
                try:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=max(0.0, deadline - real_monotonic()))
                    if process.poll() is None:
                        cleanup_errors.append(AssertionError("owned parent remained alive"))
                except (OSError, subprocess.TimeoutExpired) as exc:
                    cleanup_errors.append(exc)
        if caller.is_alive():
            caller.join(timeout=max(0.0, deadline - real_monotonic()))
        if caller.is_alive():
            cleanup_errors.append(AssertionError("runner caller remained alive"))
        while not finished.exists() and real_monotonic() < deadline:
            time.sleep(.01)
        observed_finished_at = real_monotonic() if finished.exists() else None
        if not finished.exists():
            cleanup_errors.append(AssertionError("descendant did not report completion"))
        else:
            try:
                if finished.read_text() != "released":
                    cleanup_errors.append(AssertionError("descendant reached safety deadline"))
            except OSError as exc:
                cleanup_errors.append(exc)
        from workflow.process_control import psutil
        if psutil is not None:
            try:
                if not pid_path.is_file():
                    cleanup_errors.append(AssertionError("descendant PID marker missing"))
                else:
                    pid = int(pid_path.read_text())
                    while psutil.pid_exists(pid) and real_monotonic() < deadline:
                        time.sleep(.01)
                    if psutil.pid_exists(pid):
                        cleanup_errors.append(AssertionError("descendant PID remained alive"))
            except (OSError, ValueError) as exc:
                cleanup_errors.append(exc)
        for output in outputs:
            for reader in output.readers:
                reader.join(timeout=max(0.0, deadline - real_monotonic()))
                if reader.is_alive():
                    cleanup_errors.append(AssertionError("output reader remained alive"))
        try:
            finished_state = finished.read_text() if finished.exists() else None
        except OSError as exc:
            cleanup_errors.append(exc)
            finished_state = None
        timing.update({"finished_at": observed_finished_at,
            "release_after_return_seconds": (
                timing["released_at"] - timing["returned_at"]
                if timing.get("returned_at") is not None else None),
            "natural_finish_after_release_seconds": (
                observed_finished_at - timing["released_at"]
                if observed_finished_at is not None else None),
            "finished_state": finished_state,
            "cleanup_errors": [str(exc) for exc in cleanup_errors]})
        try:
            (tmp_path / "timing.json").write_text(json.dumps(timing), encoding="utf-8")
        except OSError as exc:
            cleanup_errors.append(exc)
    if primary is not None and cleanup_errors:
        raise BaseExceptionGroup("result and cleanup failures", [primary, *cleanup_errors])
    if primary is not None:
        raise primary
    if cleanup_errors:
        raise BaseExceptionGroup("cleanup failures", cleanup_errors)


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("scenario", ["before-deadline", "grace-exit", "killed"])
def test_controlled_parent_deadline_preserves_timeout_classification(
        tmp_path, monkeypatch, streaming, scenario):
    import workflow.runner as runner_module

    real_monotonic = time.monotonic
    real_output = _CommandOutput
    release = threading.Event()
    callbacks = []
    outputs = []
    actual_readers = []
    waits = []
    joins = []
    cleanup_errors = []
    primary = None

    class Clock:
        def __init__(self):
            self.now = 0.0
            self.sleeps = []

        def monotonic(self):
            return self.now

        def sleep(self, duration):
            self.sleeps.append(duration)
            self.now += duration

        def __getattr__(self, name):
            return getattr(time, name)

    clock = Clock()

    class Pipe:
        def __init__(self, early, late):
            self.early, self.late = early, late
            self.waiting = threading.Event()
            self.closed = threading.Event()
            self.late_reads = 0

        def read1(self, size):
            if self.early:
                early, self.early = self.early, b""
                return early
            self.waiting.set()
            assert release.wait(3)
            if self.late:
                late, self.late = self.late, b""
                self.late_reads += 1
                return late
            return b""

        def close(self):
            self.closed.set()

    class Process:
        def __init__(self):
            self.pid = 63540
            self.returncode = None
            self.first_exit_observed = None
            self.killed_at = None
            self.stdout = Pipe(b"early\n", b"late stdout\n")
            self.stderr = Pipe(b"", b"late stderr\n")
            self.kill = Mock(side_effect=self._kill)

        def poll(self):
            exit_at = .2 if scenario == "before-deadline" else .8 if scenario == "grace-exit" else None
            if self.returncode is None and exit_at is not None and clock.now >= exit_at:
                self.returncode = 0
            if self.returncode is not None and self.first_exit_observed is None:
                self.first_exit_observed = clock.now
            return self.returncode

        def _kill(self):
            self.killed_at = clock.now
            self.returncode = -9

    process = Process()

    class BudgetedReader:
        def __init__(self, reader):
            self.reader = reader

        def join(self, timeout):
            start = clock.monotonic()
            joins.append((start, timeout))
            clock.now += timeout

        def is_alive(self):
            return self.reader.is_alive()

    def capture_output(*args, **kwargs):
        output = real_output(*args, **kwargs)
        outputs.append(output)
        actual_readers.extend(output.readers)
        for pipe in (process.stdout, process.stderr):
            assert pipe.waiting.wait(3)
        output.take(0)
        assert output.collected["stdout"] == ["early\n"]
        original_get = output.messages.get

        def budgeted_get(block=True, timeout=None):
            start = clock.monotonic()
            try:
                return original_get(block=False)
            finally:
                duration = 0.0 if timeout is None else timeout
                waits.append((start, duration))
                clock.now += duration

        monkeypatch.setattr(output.messages, "get", budgeted_get)
        output.readers = [BudgetedReader(reader) for reader in actual_readers]
        return output

    runner = CommandRunner(tmp_path / "logs", resume=True)
    expected_output = tmp_path / "result.dat"
    expected_output.write_text("ok", encoding="utf-8")
    command = (sys.executable,)
    effective_env = runner._effective_environment(None)
    checkpoint_path, checkpoint_identity = runner._command_checkpoint(
        command, tmp_path, None, [], [expected_output], effective_env,
        runner._environment_identity(effective_env))
    assert Path(command[0]).is_absolute()
    assert expected_output.is_file() and expected_output.stat().st_size > 0
    assert runner._has_execution_evidence(checkpoint_identity)
    assert checkpoint_identity["executable"]["sha256"]
    monkeypatch.setattr(runner_module, "time", clock)
    monkeypatch.setattr(runner_module.subprocess, "Popen", lambda *_args, **_kwargs: process)
    monkeypatch.setattr(runner_module, "_CommandOutput", capture_output)
    evidence = {"scenario": scenario, "streaming": streaming,
                "checkpoint_eligible": True}
    try:
        result = runner.run(command, cwd=tmp_path, timeout=.7,
            allow_failure=True, expected_outputs=[expected_output],
            on_output=(lambda name, text: callbacks.append((name, text))) if streaming else None)
        record_text = runner.command_log.read_text(encoding="utf-8")
        record = json.loads(record_text.splitlines()[-1])
        runtime = runner._runtime_records[process.pid]
        events = [json.loads(line) for line in
                  (tmp_path / "logs" / "safe_stop.jsonl").read_text(encoding="utf-8").splitlines()]
        terminal_events = [event for event in events if event["state"] == "PROCESS_EXITED"]
        evidence.update({"clock_at_return": clock.now, "sleeps": clock.sleeps,
            "waits": waits, "joins": joins, "actual_exit_code": runtime.exit_code,
            "first_exit_observed_clock": process.first_exit_observed,
            "killed_at_clock": process.killed_at,
            "persisted_exit_codes": [event["process"]["exit_code"] for event in terminal_events],
            "command_returncode": result.returncode, "timed_out": record["timed_out"]})
        (tmp_path / "clock.json").write_text(json.dumps(evidence), encoding="utf-8")
        expected_code = 0 if scenario == "before-deadline" else 124
        assert result.returncode == expected_code
        assert record["timed_out"] is (scenario != "before-deadline")
        assert process.kill.call_count == int(scenario == "killed")
        assert clock.sleeps == ([] if scenario == "before-deadline" else [.25])
        assert record["returncode"] == expected_code
        assert runtime.exit_code == (-9 if scenario == "killed" else 0)
        if scenario == "killed":
            assert process.killed_at == pytest.approx(.95)
            assert process.first_exit_observed == pytest.approx(1.45)
        else:
            assert process.killed_at is None
            assert process.first_exit_observed == pytest.approx(
                .2 if scenario == "before-deadline" else .95)
        assert terminal_events and all(event["process"]["exit_code"] == runtime.exit_code
                                       for event in terminal_events)
        assert not result.output_complete
        assert result.output_incomplete_reason == "pipe_eof_timeout"
        assert result.stdout == record["stdout"] == "early\n"
        assert result.stderr == record["stderr"] == ""
        assert record["output_complete"] is False
        assert record["output_incomplete_reason"] == "pipe_eof_timeout"
        assert "COMMAND_OUTPUT_INCOMPLETE" in record["diagnostics"]
        assert not checkpoint_path.exists()
        assert not list(runner.command_checkpoints.glob("*.json"))
        assert all(not pipe.closed.is_set() and pipe.late_reads == 0
                   for pipe in (process.stdout, process.stderr))
        assert outputs[0].discard_event.is_set() and outputs[0].messages.empty()
        assert outputs[0].collected == {"stdout": [], "stderr": []}
        assert outputs[0].callback is None
        drain_start = .2 if scenario == "before-deadline" else .95
        assert clock.now == pytest.approx(drain_start + .5)
        drain_operations = [(start, duration) for start, duration in [*waits, *joins]
                            if start >= drain_start]
        assert drain_operations and sum(duration for _, duration in drain_operations) == pytest.approx(.5)
        assert all(start + duration <= drain_start + .5 + 1e-9
                   for start, duration in drain_operations)
        returned = (result.returncode, result.stdout, result.stderr,
                    result.output_complete, result.output_incomplete_reason)
        returned_callbacks = tuple(callbacks)
        release.set()
        deadline = real_monotonic() + 3
        for reader in actual_readers:
            reader.join(timeout=max(0.0, deadline - real_monotonic()))
        assert all(not reader.is_alive() for reader in actual_readers)
        assert all(pipe.closed.is_set() and pipe.late_reads == 1
                   for pipe in (process.stdout, process.stderr))
        assert (result.returncode, result.stdout, result.stderr,
                result.output_complete, result.output_incomplete_reason) == returned
        assert runner.command_log.read_text(encoding="utf-8") == record_text
        assert tuple(callbacks) == returned_callbacks
        assert outputs[0].messages.empty() and outputs[0].callback is None
        assert outputs[0].collected == {"stdout": [], "stderr": []}
    except BaseException as exc:
        primary = exc
    finally:
        release.set()
        deadline = real_monotonic() + 3
        for reader in actual_readers:
            reader.join(timeout=max(0.0, deadline - real_monotonic()))
            if reader.is_alive():
                cleanup_errors.append(AssertionError("controlled output reader remained alive"))
        evidence["cleanup_errors"] = [str(exc) for exc in cleanup_errors]
        try:
            (tmp_path / "clock.json").write_text(json.dumps(evidence), encoding="utf-8")
        except OSError as exc:
            cleanup_errors.append(exc)
    if primary is not None and cleanup_errors:
        raise BaseExceptionGroup("result and cleanup failures", [primary, *cleanup_errors])
    if primary is not None:
        raise primary
    if cleanup_errors:
        raise BaseExceptionGroup("cleanup failures", cleanup_errors)


@pytest.mark.parametrize("streaming", [False, True])
def test_normal_running_output_exceeds_post_exit_limit(tmp_path, streaming):
    runner = CommandRunner(tmp_path / "logs")
    runner.post_stop_output_limit = 1024
    result = runner.run([sys.executable, "-B", "-c",
        "import sys,time;sys.stdout.write('x'*2000000);sys.stdout.flush();time.sleep(.3)"],
        cwd=tmp_path, on_output=(lambda *_: None) if streaming else None)
    assert result.output_complete
    assert result.stdout == "x" * 2000000


def test_command_result_trailing_defaults_keep_positional_contract(tmp_path):
    result = CommandResult(("tool",), 0, "out", "err", tmp_path, False)
    assert result.diagnostics_available is False
    assert result.output_complete is True and result.output_incomplete_reason is None


def test_bounded_drain_joins_share_monotonic_deadline(tmp_path, monkeypatch):
    runner = CommandRunner(tmp_path / "logs")
    clock = [10.0]
    monkeypatch.setattr("workflow.runner.time.monotonic", lambda: clock[0])
    waits = []

    class Worker:
        def join(self, timeout):
            waits.append(timeout)
            clock[0] += timeout

        def is_alive(self):
            return True

    # EOF is already available; every join consumes only
    # the original remaining budget, never a per-thread timeout.
    output = Mock()
    output.closed = 2
    output.incomplete_reason = None
    output.messages.empty.return_value = True
    output.discard = Mock()
    output.result.return_value = ("early", "", False, "pipe_eof_timeout")
    runner._bounded_output_drain(output, [Worker(), Worker(), Worker()], 10.5)
    assert waits == [.5, 0.0, 0.0]
    assert clock[0] == 10.5
    output.discard.assert_called_once()


def test_output_wait_consumes_same_clock_budget_as_worker_joins(tmp_path, monkeypatch):
    runner = CommandRunner(tmp_path / "logs")
    clock = [4.0]
    monkeypatch.setattr("workflow.runner.time.monotonic", lambda: clock[0])
    output = Mock()
    output.closed = 0
    output.incomplete_reason = None
    output.messages.empty.return_value = True
    output.take.side_effect = lambda duration: clock.__setitem__(0, clock[0] + duration)
    workers = [Mock(), Mock()]
    runner._bounded_output_drain(output, workers, 4.5)
    assert clock[0] == pytest.approx(4.5)
    assert output.incomplete_reason == "pipe_eof_timeout"
    for worker in workers:
        worker.join.assert_called_once_with(timeout=0.0)


@pytest.mark.parametrize("chunk", [b"x" * 8192, b"\xff" * 8192], ids=["ascii", "invalid-utf8"])
def test_post_exit_capacity_discards_backpressure_with_bounded_queue(tmp_path, chunk):
    runner = CommandRunner(tmp_path / "logs")
    release = threading.Event()

    class Pipe:
        def __init__(self, prior):
            self.prior = prior
            self.remaining = 512
            self.waiting = threading.Event()
            self.closed = threading.Event()

        def read1(self, size):
            if self.prior:
                prior, self.prior = self.prior, b""
                return prior
            self.waiting.set()
            assert release.wait(3)
            if self.remaining:
                self.remaining -= 1
                return chunk
            return b""

        def close(self):
            self.closed.set()

    process = SimpleNamespace(stdout=Pipe(b"early\n"), stderr=Pipe(b""))
    output = _CommandOutput(process, None, None, 4096)
    try:
        for pipe in (process.stdout, process.stderr):
            assert pipe.waiting.wait(3)
        output.take(0)
        assert output.collected["stdout"] == ["early\n"]
        output.post_exit.set()
        release.set()
        assert output.discard_event.wait(3)
        assert output.incomplete_reason == "output_retention_limit"
        stdout, stderr, complete, reason = runner._bounded_output_drain(
            output, output.readers, time.monotonic() + .5)
        assert stdout.startswith("early\n")
        assert len(stdout.removeprefix("early\n").encode("utf-8")) <= 4096
        assert len(stderr.encode("utf-8")) <= 4096
        assert not complete and reason == "output_retention_limit"
        assert output.messages.maxsize == 128 and output.messages.empty()
        assert output.collected == {"stdout": [], "stderr": []}
        assert output.callback is None
    finally:
        _release_and_join_output_readers(output, release, time.monotonic)
    assert all(pipe.closed.is_set() and pipe.remaining == 0
               for pipe in (process.stdout, process.stderr))


def test_late_post_exit_data_cannot_change_deadline_result(tmp_path, monkeypatch):
    runner = CommandRunner(tmp_path / "logs")
    release = threading.Event()
    callbacks = []

    class Pipe:
        def __init__(self, prior, late):
            self.prior, self.late = prior, late
            self.waiting = threading.Event()
            self.closed = threading.Event()
            self.late_reads = 0

        def read1(self, size):
            if self.prior:
                prior, self.prior = self.prior, b""
                return prior
            self.waiting.set()
            assert release.wait(3)
            if self.late:
                late, self.late = self.late, b""
                self.late_reads += 1
                return late
            return b""

        def close(self):
            self.closed.set()

    process = SimpleNamespace(stdout=Pipe(b"early\n", b"x" * 8192),
                              stderr=Pipe(b"", b"y" * 8192))
    output = _CommandOutput(process, None,
                            lambda name, text: callbacks.append((name, text)), 4096)
    real_monotonic = time.monotonic
    clock = [10.0]
    deadline = 10.5
    waits = []
    original_get = output.messages.get

    def timed_get(block=True, timeout=None):
        assert timeout is not None and timeout >= 0
        try:
            return original_get(block=block, timeout=0)
        finally:
            clock[0] += timeout

    class BudgetedWorker:
        def __init__(self, reader):
            self.reader = reader

        def join(self, timeout):
            waits.append(timeout)
            assert timeout >= 0 and clock[0] + timeout <= deadline
            self.reader.join(timeout=timeout)
            clock[0] += timeout

        def is_alive(self):
            return self.reader.is_alive()

    try:
        for pipe in (process.stdout, process.stderr):
            assert pipe.waiting.wait(3)
        output.take(0)
        assert output.collected["stdout"] == ["early\n"]
        output.post_exit.set()
        with monkeypatch.context() as patch:
            patch.setattr("workflow.runner.time.monotonic", lambda: clock[0])
            patch.setattr(output.messages, "get", timed_get)
            result = runner._bounded_output_drain(output,
                [BudgetedWorker(reader) for reader in output.readers], deadline)
            assert clock[0] == pytest.approx(deadline)
            assert clock[0] <= deadline
            assert waits == [0.0, 0.0]
        assert result == ("early\n", "", False, "pipe_eof_timeout")
        assert all(pipe.late_reads == 0 and not pipe.closed.is_set()
                   for pipe in (process.stdout, process.stderr))
        assert output.discard_event.is_set() and output.messages.empty()
        assert output.collected == {"stdout": [], "stderr": []}
        assert output.callback is None
        returned = result
        returned_callbacks = tuple(callbacks)
        assert returned_callbacks == (("stdout", "early\n"),)
        release.set()  # Only now can late bytes and EOF arrive.
        _release_and_join_output_readers(output, release, real_monotonic)
        assert result == returned == ("early\n", "", False, "pipe_eof_timeout")
        assert output.incomplete_reason == "pipe_eof_timeout"
        assert output.messages.empty()
        assert output.collected == {"stdout": [], "stderr": []}
        assert output.callback is None
        assert tuple(callbacks) == returned_callbacks
        assert all(pipe.late_reads == 1 and pipe.closed.is_set()
                   for pipe in (process.stdout, process.stderr))
    finally:
        _release_and_join_output_readers(output, release, real_monotonic)


@pytest.mark.parametrize("streaming", [False, True])
def test_finite_descendant_flood_after_exit_is_bounded(tmp_path, streaming):
    runner = CommandRunner(tmp_path / "logs", resume=True)
    runner.post_stop_output_limit = 4096
    child = ("import os,time;from pathlib import Path;"
             "Path('flood-pid').write_text(str(os.getpid()));time.sleep(.15);"
             "os.write(1,b'x'*2000000);os.write(2,b'y'*2000000);"
             "Path('flood-finished').write_text('natural exit')")
    code = ("import subprocess,sys;from pathlib import Path;"
            f"subprocess.Popen([sys.executable,'-B','-c',{child!r}],stdout=sys.stdout,stderr=sys.stderr);"
            "Path('result.dat').write_text('ok');print('early',flush=True)")
    started = time.monotonic()
    try:
        result = runner.run([sys.executable, "-B", "-c", code], cwd=tmp_path,
            allow_failure=True, expected_outputs=[tmp_path / "result.dat"],
            on_output=(lambda *_: None) if streaming else None)
        elapsed = time.monotonic() - started
        (tmp_path / "timing.json").write_text(json.dumps({
            "streaming": streaming, "elapsed": elapsed,
            "returncode": result.returncode, "output_complete": result.output_complete,
            "reason": result.output_incomplete_reason,
        }), encoding="utf-8")
        assert result.returncode == 0 and result.stdout.startswith("early\n")
        assert result.output_incomplete_reason in {
            "output_retention_limit", "pipe_eof_timeout"}
        assert not result.output_complete
        assert len(result.stdout.removeprefix("early\n").encode("utf-8")) <= 4096
        assert len(result.stderr.encode("utf-8")) <= 4096
        assert elapsed < 2
        record = json.loads(runner.command_log.read_text(encoding="utf-8").splitlines()[-1])
        assert record["returncode"] == 0 and not record["timed_out"]
        assert record["output_complete"] is False
        assert record["output_incomplete_reason"] == result.output_incomplete_reason
        assert "COMMAND_OUTPUT_INCOMPLETE" in record["diagnostics"]
        assert (tmp_path / "result.dat").read_text() == "ok"
        assert not list(runner.command_checkpoints.glob("*.json"))
    finally:
        limit = started + 6
        while not (tmp_path / "flood-finished").exists() and time.monotonic() < limit:
            time.sleep(.02)
        assert (tmp_path / "flood-finished").read_text() == "natural exit"
        from workflow.process_control import psutil
        if psutil is not None:
            pid = int((tmp_path / "flood-pid").read_text())
            limit = time.monotonic() + 2
            while psutil.pid_exists(pid) and time.monotonic() < limit:
                time.sleep(.02)
            assert not psutil.pid_exists(pid)
        (tmp_path / "cleanup.json").write_text(json.dumps({"natural_completion": True,
            "elapsed": time.monotonic() - started}))


@pytest.mark.parametrize("streaming", [False, True])
def test_eof_while_parent_alive_does_not_add_unbounded_stdin_join(tmp_path, monkeypatch, streaming):
    release = threading.Event()

    class Input:
        def write(self, payload):
            assert release.wait(3)

        def flush(self):
            pass

        def close(self):
            pass

    process = SimpleNamespace(pid=63501, returncode=None,
        stdout=io.BufferedReader(io.BytesIO(b"early\n")),
        stderr=io.BufferedReader(io.BytesIO()), stdin=Input())
    process.poll = lambda: process.returncode
    process.kill = lambda: setattr(process, "returncode", -9)
    runner = CommandRunner(tmp_path / "logs")
    monkeypatch.setattr("workflow.runner.subprocess.Popen", lambda *_args, **_kwargs: process)
    started = time.monotonic()
    try:
        result = runner.run(["fake"], cwd=tmp_path, stdin="payload", timeout=.05,
            allow_failure=True, on_output=(lambda *_: None) if streaming else None)
        assert result.returncode == 124 and result.stdout == "early\n"
        assert time.monotonic() - started < 1.5
    finally:
        release.set()


def test_unfinished_dispatcher_cannot_publish_safe_checkpoint(tmp_path, monkeypatch):
    from workflow.process_control import SignalResult
    release = threading.Event()
    entered = threading.Event()
    process = SimpleNamespace(pid=63502, returncode=None,
        stdout=io.BufferedReader(io.BytesIO()), stderr=io.BufferedReader(io.BytesIO()))
    process.poll = lambda: process.returncode
    process.wait = lambda **kwargs: process.returncode
    threads = []
    original_thread = threading.Thread

    class RecordedThread(original_thread):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            threads.append(self)

    monkeypatch.setattr("workflow.runner.threading.Thread", RecordedThread)
    monkeypatch.setattr("workflow.runner.subprocess.Popen", lambda *_args, **_kwargs: process)

    def delayed(record, **kwargs):
        process.returncode = 0
        entered.set()
        assert release.wait(3)
        return SignalResult("PROCESS_EXITED", process.pid)

    runner = CommandRunner(tmp_path / "logs", process_backend=SimpleNamespace(request_safe_stop=delayed))
    monkeypatch.setattr(runner, "_matching_stop_request", lambda _: {"reason": "test"})
    started = time.monotonic()
    try:
        with pytest.raises(CommandExecutionError) as caught:
            runner._run_streaming(("fake",), cwd=tmp_path, stdin=None, env=dict(os.environ),
                timeout=None, process_options={}, on_output=lambda *_: None)
        assert entered.is_set() and isinstance(caught.value.__cause__, TimeoutError)
        assert time.monotonic() - started < 1.5
        assert runner._runtime_records[process.pid].state == "FAILED"
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=3)
            assert not thread.is_alive()
        assert runner._runtime_records[process.pid].state == "FAILED"


@pytest.mark.parametrize("submitted", [False, True], ids=["late-submit", "queued-before-cutoff"])
def test_inflight_dispatch_publication_cannot_overwrite_failed(tmp_path, monkeypatch, submitted):
    release = threading.Event()
    entered = threading.Event()
    threads = []
    process = SimpleNamespace(pid=63592, returncode=None,
        stdout=io.BufferedReader(io.BytesIO()), stderr=io.BufferedReader(io.BytesIO()))
    process.poll = lambda: process.returncode
    process.wait = lambda **kwargs: process.returncode
    original_thread = threading.Thread

    class RecordedThread(original_thread):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            threads.append(self)

    monkeypatch.setattr("workflow.runner.threading.Thread", RecordedThread)
    monkeypatch.setattr("workflow.runner.subprocess.Popen", lambda *a, **kw: process)

    def stop(record, **kwargs):
        process.returncode = 0
        return SignalResult("PROCESS_EXITED", process.pid)

    runner = CommandRunner(tmp_path / "logs", run_id="race-run", project_id="race-project",
        runtime_store=RuntimeStateStore(tmp_path, "race-run", "race-project"),
        process_backend=SimpleNamespace(request_safe_stop=stop))
    monkeypatch.setattr(runner, "_matching_stop_request", lambda _: {"reason": "review"})
    publish = _StopDispatch.publish

    def delayed_publish(dispatch, outcome):
        if outcome.state == "PROCESS_EXITED" and not entered.is_set():
            if submitted:
                publish(dispatch, outcome)
            entered.set()
            assert release.wait(5), "review fixture release was not issued"
            if submitted:
                return
        return publish(dispatch, outcome)

    monkeypatch.setattr(_StopDispatch, "publish", delayed_publish)
    started = time.monotonic()
    try:
        with pytest.raises(CommandExecutionError) as caught:
            runner._run_streaming(("fake",), cwd=tmp_path, stdin=None,
                env=dict(os.environ), timeout=None, process_options={},
                on_output=lambda *_: None)
        assert entered.is_set() and isinstance(caught.value.__cause__, TimeoutError)
        assert time.monotonic() - started < 1.5
        assert runner._runtime_records[process.pid].state == "FAILED"
        log_on_return = (tmp_path / "logs" / "safe_stop.jsonl").read_text(encoding="utf-8")
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=5)
            assert not thread.is_alive()
    assert runner._runtime_records[process.pid].state == "FAILED"
    log_after_release = (tmp_path / "logs" / "safe_stop.jsonl").read_text(encoding="utf-8")
    assert log_after_release == log_on_return
    events = log_after_release.splitlines()
    assert json.loads(events[-1])["state"] == "FAILED"
    runtime = json.loads((tmp_path / ".autogmx-control" / "runtime.json").read_text(encoding="utf-8"))
    assert runtime["state"] == runtime["processes"][-1]["state"] == "FAILED"
    commands = (tmp_path / "logs" / "commands.log").read_text(encoding="utf-8").splitlines()
    assert json.loads(commands[-1])["stop_state"] == "FAILED"


def test_abandoned_dispatch_does_not_block_reused_pid_generation(tmp_path, monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    threads = []
    original_thread = threading.Thread

    class RecordedThread(original_thread):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            threads.append(self)

    def process():
        child = SimpleNamespace(pid=63593, returncode=None,
            stdout=io.BufferedReader(io.BytesIO()), stderr=io.BufferedReader(io.BytesIO()))
        child.poll = lambda: child.returncode
        child.wait = lambda **kwargs: child.returncode
        return child

    old, new = process(), process()
    children = iter([old, new])
    monkeypatch.setattr("workflow.runner.threading.Thread", RecordedThread)
    monkeypatch.setattr("workflow.runner.subprocess.Popen", lambda *a, **kw: next(children))
    old_records = []

    def stop(record, *, process):
        process.returncode = 0
        if process is old:
            old_records.append(record)
            entered.set()
            assert release.wait(5)
        else:
            # Release the abandoned generation while the new command owns
            # this PID. Its submission cannot touch the new record or logs.
            release.set()
            for thread in threads:
                if thread is not threading.current_thread():
                    thread.join(timeout=2)
        return SignalResult("PROCESS_EXITED", process.pid)

    runner = CommandRunner(tmp_path / "logs", process_backend=SimpleNamespace(request_safe_stop=stop))
    monkeypatch.setattr(runner, "_matching_stop_request", lambda _: {"reason": "test"})
    args = dict(cwd=tmp_path, stdin=None, env=dict(os.environ), timeout=None,
        process_options={}, on_output=lambda *_: None)
    try:
        with pytest.raises(CommandExecutionError) as caught:
            runner._run_streaming(("old",), **args)
        assert entered.is_set() and isinstance(caught.value.__cause__, TimeoutError)
        failed_record = runner._runtime_records[old.pid]
        assert failed_record.state == "FAILED"
        result, _, cancelled, outcome = runner._run_streaming(("new",), **args)
        new_record = runner._runtime_records[new.pid]
        assert result.returncode == 130 and cancelled and outcome.state == "STOPPED_SAFE"
        assert new_record is not failed_record and new_record.state == "STOPPED_SAFE"
        assert old_records[0] is not failed_record
        assert failed_record.state == "FAILED"
        events = (tmp_path / "logs" / "safe_stop.jsonl").read_text(encoding="utf-8").splitlines()
        assert json.loads(events[-1])["state"] == "STOPPED_SAFE"
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=3)
            assert not thread.is_alive()


def test_failed_live_dispatch_retains_record_for_stop_retry(tmp_path, monkeypatch):
    process = SimpleNamespace(pid=63594, returncode=None,
        stdout=io.BufferedReader(io.BytesIO()), stderr=io.BufferedReader(io.BytesIO()))
    process.poll = lambda: process.returncode
    process.wait = lambda **kwargs: process.returncode
    monkeypatch.setattr("workflow.runner.subprocess.Popen", lambda *a, **kw: process)
    records = []

    def stop(record, **kwargs):
        records.append(record)
        process.returncode = 0
        return SignalResult("PROCESS_EXITED", process.pid)

    runner = CommandRunner(tmp_path / "logs", run_id="retry-run", project_id="retry-project",
        process_backend=SimpleNamespace(request_safe_stop=stop))
    monkeypatch.setattr(runner, "_matching_stop_request", lambda _: {"reason": "test"})
    publish = runner._publish_runtime
    failure = PermissionError("dispatch publication unavailable")

    def fail_dispatch(state, **kwargs):
        if state == "SIGNAL_DISPATCHING":
            raise failure
        return publish(state, **kwargs)

    monkeypatch.setattr(runner, "_publish_runtime", fail_dispatch)
    with pytest.raises(CommandExecutionError) as caught:
        runner._run_streaming(("fake",), cwd=tmp_path, stdin=None, env=dict(os.environ),
            timeout=None, process_options={}, on_output=lambda *_: None)
    assert caught.value.__cause__ is failure
    record = runner._runtime_records[process.pid]
    assert record.state == "FAILED" and record.alive and process.poll() is None
    assert record.run_id == "retry-run" and record.project_id == "retry-project"
    assert not records
    monkeypatch.setattr(runner, "_publish_runtime", publish)
    # Retry uses the retained owned record, rather than removing FAILED PIDs
    # from ownership or permanently fencing further safe-stop publications.
    publish("SIGNAL_DISPATCHING", record=record, cwd=tmp_path)
    dispatch = _StopDispatch()
    outcome = runner._stop_outcome(process, argv=("fake",), record=record,
        request={"reason": "retry"}, cwd=tmp_path, dispatch=dispatch)
    dispatch.close()
    final = runner._complete_stop(record, process, before=(), request={"reason": "retry"},
        cwd=tmp_path, outcome=outcome)
    assert records == [record] and final.state == record.state == "STOPPED_SAFE"
    assert record.alive is False
    events = (tmp_path / "logs" / "safe_stop.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(events[-1])["state"] == "STOPPED_SAFE"


@pytest.mark.parametrize("probe", ["environment-version", "environment-help", "capabilities-version", "capabilities-help", "free-energy"])
def test_incomplete_version_and_help_are_rejected(tmp_path, monkeypatch, probe):
    from workflow import environment
    from workflow.state_machine.capabilities import probe_gromacs_capabilities
    from analysis.free_energy import _reject_unsupported_mmpbsa_gromacs

    def run(command, **kwargs):
        complete = command[-1] == "--version" and probe.endswith("help")
        return CommandResult(tuple(command), 0, "GROMACS version: 2025.1\n", "", tmp_path,
            output_complete=complete, output_incomplete_reason=None if complete else "pipe_eof_timeout")

    runner = SimpleNamespace(run=run, log_dir=tmp_path)
    monkeypatch.setattr(environment, "find_gromacs", lambda _: "gmx")
    with pytest.raises(DependencyError, match="COMMAND_OUTPUT_INCOMPLETE"):
        if probe.startswith("environment"):
            environment.inspect_environment(runner)
        elif probe.startswith("capabilities"):
            probe_gromacs_capabilities(runner, "gmx")
        else:
            _reject_unsupported_mmpbsa_gromacs("gmx", tmp_path, runner)


def test_incomplete_ligand_stdout_not_used_as_smiles(tmp_path, monkeypatch):
    from workflow import ligand
    monkeypatch.setattr(ligand.shutil, "which", lambda _: "obabel")
    runner = SimpleNamespace(run=lambda *_args, **_kwargs: CommandResult(
        ("obabel",), 0, "CCO\n", "", tmp_path, output_complete=False,
        output_incomplete_reason="pipe_eof_timeout"))
    assert ligand._obabel_candidate_smiles(tmp_path / "source.mol2", tmp_path, runner,
        ph="7.4", config=None) is None


@pytest.mark.parametrize("incomplete_probe", ["smiles", "inchikey"])
def test_reverse_ligand_descriptor_rejects_incomplete_tokens(tmp_path, incomplete_probe):
    from workflow import ligand
    mol2 = tmp_path / "source.mol2"
    mol2.write_text("synthetic descriptor input")

    def run(command, **kwargs):
        smiles = command[-1] == "-ocan"
        complete = (incomplete_probe == "inchikey") if smiles else (incomplete_probe == "smiles")
        text = "CCO\n" if smiles else "LFQSCWFLJHTTHZ-UHFFFAOYSA-N\n"
        return CommandResult(tuple(command), 0, text, "", tmp_path, output_complete=complete,
            output_incomplete_reason=None if complete else "pipe_eof_timeout")

    path = ligand._write_obabel_descriptor_record(mol2, tmp_path, "ligand",
        SimpleNamespace(run=run), obabel_executable="obabel")
    payload = json.loads(path.read_text())
    if incomplete_probe == "smiles":
        assert payload["status"] == "UNAVAILABLE" and payload["canonical_smiles"] is None
    else:
        assert payload["status"] == "PASS" and payload["canonical_smiles"] == "CCO"
        assert payload["inchikey"] is None


@pytest.mark.parametrize("allow_failure", [False, True])
def test_incomplete_diagnostics_cannot_publish_command_success(tmp_path, monkeypatch, allow_failure):
    runner = CommandRunner(tmp_path / "logs", resume=True)
    output = tmp_path / "result.dat"
    output.write_text("valid file does not prove full diagnostics")
    partial = CommandResult((sys.executable,), 0, "partial successful diagnostics", "", tmp_path,
        output_complete=False, output_incomplete_reason="pipe_eof_timeout")
    monkeypatch.setattr(runner, "_run_interruptible", lambda *_args, **_kwargs: (partial, False, False, None))
    if allow_failure:
        assert runner.run([sys.executable], cwd=tmp_path, expected_outputs=[output],
            allow_failure=True) is partial
    else:
        with pytest.raises(CommandExecutionError, match="COMMAND_OUTPUT_INCOMPLETE"):
            runner.run([sys.executable], cwd=tmp_path, expected_outputs=[output])
    assert not list(runner.command_checkpoints.glob("*.json"))
