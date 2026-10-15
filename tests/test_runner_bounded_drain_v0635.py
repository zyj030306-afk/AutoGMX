"""Finite inherited pipes and deterministic post-exit drain boundaries."""

import json
import io
import os
import sys
import threading
import time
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
@pytest.mark.parametrize("parent_exit", [False, True])
def test_inherited_pipes_return_before_finite_descendant(tmp_path, streaming, parent_exit):
    runner = CommandRunner(tmp_path / "logs", resume=True)
    child = ("import time,os;from pathlib import Path;Path('descendant-pid').write_text(str(os.getpid()));time.sleep(3);"
             "Path('descendant-finished').write_text('natural exit')")
    code = ("import subprocess,sys,time;from pathlib import Path;"
            f"subprocess.Popen([sys.executable,'-B','-c',{child!r}],stdout=sys.stdout,stderr=sys.stderr);"
            "Path('result.dat').write_text('ok');print('descendant launched',flush=True);"
            + ("" if parent_exit else "time.sleep(10)"))
    started = time.monotonic()
    try:
        result = runner.run([sys.executable, "-B", "-c", code], cwd=tmp_path,
            timeout=.7, allow_failure=True, expected_outputs=[tmp_path / "result.dat"],
            on_output=(lambda *_: None) if streaming else None)
        elapsed = time.monotonic() - started
        (tmp_path / "timing.json").write_text(json.dumps({"streaming": streaming,
            "parent_exit": parent_exit, "elapsed": elapsed, "returncode": result.returncode}))
        assert result.returncode == (0 if parent_exit else 124)
        assert elapsed < 2.0, f"inherited pipe drain waited {elapsed:.3f}s"
        assert "descendant launched" in result.stdout
        assert result.output_complete is False
        assert result.output_incomplete_reason == "pipe_eof_timeout"
        record = json.loads(runner.command_log.read_text().splitlines()[-1])
        assert record["output_complete"] is False
        assert record["output_incomplete_reason"] == "pipe_eof_timeout"
        assert "COMMAND_OUTPUT_INCOMPLETE" in record["diagnostics"]
        assert not list(runner.command_checkpoints.glob("*.json"))
    finally:
        # Natural completion is proof that no descendant was killed for EOF.
        limit = started + 6
        while not (tmp_path / "descendant-finished").exists() and time.monotonic() < limit:
            time.sleep(.05)
        assert (tmp_path / "descendant-finished").read_text() == "natural exit"
        from workflow.process_control import psutil
        if psutil is not None:
            pid = int((tmp_path / "descendant-pid").read_text())
            limit = time.monotonic() + 2
            while psutil.pid_exists(pid) and time.monotonic() < limit:
                time.sleep(.02)
            assert not psutil.pid_exists(pid), "finite descendant remained alive"
        (tmp_path / "cleanup.json").write_text(json.dumps({"natural_completion": True,
            "elapsed": time.monotonic() - started}))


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
