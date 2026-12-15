"""Logged, validated subprocess execution."""

from __future__ import annotations

import json
import codecs
import queue
import hashlib
import logging
import os
import shlex
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional, Sequence

from .checkpoint import _same_output_content
from .file_identity import (
    BoundedFileFingerprintRegistry, invalidate_current_exact,
    current_exact_analysis_command_scope, exact_sha256, _stamp,
)
from .control import (
    read_stop_request,
    stop_requested,
    update_stop_request_status,
)
from .errors import CommandExecutionError, ValidationError, WorkflowCancelled
from .file_access import open_text_log
from . import checkpoint_verifier
from .process_control import (
    PosixProcessController,
    WindowsProcessController,
    register_process as register_owned_process,
)
from .runtime_state import (
    ProcessRecord,
    RuntimeStateStore,
    append_safe_stop_event,
    aggregate_stop_state,
    project_id_for_root,
    read_matching_stop_request,
)
from version import __version__

# Set only inside an explicitly requested console workflow process. Shared
# across its production threads; ordinary GUI and CLI callers stay unchanged.
CONSOLE_OUTPUT: Callable[[str, str], None] | None = None


def replace_outcome_state(
    outcome: ProcessStopOutcome, state: str,
) -> ProcessStopOutcome:
    """Keep observed signal details while assigning the aggregate terminal state."""
    return replace(outcome, state=state)


@dataclass(frozen=True)
class CommandResult:
    """Serializable result of an external command."""

    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    cwd: Path
    diagnostics_available: bool = True
    output_complete: bool = True
    output_incomplete_reason: str | None = None


@dataclass(frozen=True)
class CheckpointInspection:
    """Read-only verdict for command-checkpoint evidence."""

    reusable: bool
    checkpoint_id: str | None
    source_path: Path | None
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True)
class ProcessStopOutcome:
    """Observed process-stop transition; safe stop never aliases force stop."""

    state: str
    pid: int | None = None
    signal_name: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    exit_code: int | None = None
    alive: bool | None = None
    checkpoint_state: str | None = None

    def details(self) -> dict[str, object]:
        return {
            key: value for key, value in {
                "pid": self.pid,
                "signal": self.signal_name,
                "error_type": self.error_type,
                "error_message": self.error_message,
                "exit_code": self.exit_code,
                "alive": self.alive,
                "checkpoint_state": self.checkpoint_state,
            }.items() if value is not None
        }


@dataclass
class _CheckpointObservation:
    """Per-command verifier result, independent of publication success."""

    verified: bool = False
    result: object | None = None


class _StopDispatch:
    """One command's memory-only handoff; runtime writes belong to its caller."""

    def __init__(self):
        self.completed = threading.Event()
        self._lock = threading.Lock()
        self._closed = False
        self._events = []
        self.outcome = None
        self.error = None

    def publish(self, outcome):
        # The worker emits at most a signal result and a wait result. This
        # lock never surrounds backend calls, process waits or publication I/O.
        with self._lock:
            if not self._closed:
                self._events.append(outcome)

    def finish(self, outcome=None, error=None):
        with self._lock:
            if not self._closed:
                self.outcome, self.error = outcome, error
                self.completed.set()

    def take(self):
        with self._lock:
            events, self._events = self._events, []
            return events

    def close(self):
        with self._lock:
            self._closed = True
            events, self._events = self._events, []
            return events, self.outcome, self.error


class _CommandOutput:
    """Pipe owners drain in daemon threads; only the caller retains text."""

    def __init__(self, process, stdin, on_output, limit):
        self.messages = queue.Queue(maxsize=128)
        self.discard_event = threading.Event()
        self.post_exit = threading.Event()
        self.limit = max(0, int(limit))
        self.closed = 0
        self.incomplete_reason = None
        self.collected = {"stdout": [], "stderr": []}
        self.callback = on_output
        self.callback_error = None
        self.readers = []

        def enqueue(name, text):
            while not self.discard_event.is_set():
                try:
                    self.messages.put((name, text), timeout=.05)
                    return
                except queue.Full:
                    pass

        def reader(name, pipe):
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            retained = 0

            def retain(text):
                nonlocal retained
                overflow = False
                if self.post_exit.is_set():
                    encoded = text.encode("utf-8")
                    available = max(0, self.limit - retained)
                    overflow = len(encoded) > available
                    text = encoded[:available].decode("utf-8", errors="ignore")
                    retained += len(text.encode("utf-8"))
                if text:
                    enqueue(name, text)
                if overflow:
                    self.incomplete_reason = "output_retention_limit"
                    self.discard_event.set()

            try:
                while chunk := pipe.read1(8192):
                    if self.discard_event.is_set():
                        continue
                    retain(decoder.decode(chunk))
                final = decoder.decode(b"", final=True)
                if final:
                    retain(final)
            finally:
                # A reader owns its pipe lock. Never close this from the caller.
                pipe.close()
                enqueue(name, None)

        for name in ("stdout", "stderr"):
            pipe = getattr(process, name, None)
            thread = threading.Thread(target=reader, args=(name, pipe), daemon=True)
            self.readers.append(thread)
            thread.start()
        self.writer = None
        if stdin is not None:
            def write_input():
                try:
                    process.stdin.write(stdin.encode("utf-8"))
                    process.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass
                finally:
                    process.stdin.close()
            self.writer = threading.Thread(target=write_input, daemon=True)
            self.writer.start()

    def take(self, timeout):
        try:
            name, text = self.messages.get(timeout=max(0.0, timeout))
        except queue.Empty:
            return
        if text is None:
            self.closed += 1
        else:
            self.collected[name].append(text)
            if self.callback is not None and self.callback_error is None:
                try:
                    self.callback(name, text)
                except Exception as exc:
                    self.callback_error = exc

    def discard(self):
        self.discard_event.set()

    def result(self):
        result = (
            "".join(self.collected["stdout"]).replace("\r\n", "\n").replace("\r", "\n"),
            "".join(self.collected["stderr"]).replace("\r\n", "\n").replace("\r", "\n"),
            self.incomplete_reason is None, self.incomplete_reason,
        )
        # Readers may outlive this return. Do not let their closures retain the
        # entire normal-running output or the user's callback indefinitely.
        self.collected = {"stdout": [], "stderr": []}
        self.callback = None
        return result


class CommandRunner:
    """Run commands without a shell and preserve a complete audit trail."""

    post_stop_drain_seconds = 0.5
    post_stop_output_limit = 1_048_576

    def __init__(
        self,
        log_dir: Path,
        dry_run: bool = False,
        *,
        stop_file: Path | None = None,
        resume: bool = False,
        checkpoint_dir: Path | None = None,
        run_id: str | None = None,
        project_id: str | None = None,
        execution_id: str | None = None,
        runtime_store: RuntimeStateStore | None = None,
        process_backend: object | None = None,
    ) -> None:
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.command_log = self.log_dir / "commands.log"
        self.dry_run = dry_run
        self.stop_file = Path(stop_file) if stop_file is not None else None
        self.resume = bool(resume)
        # Identity is optional for callers outside a project-run lock.  The
        # simulation adapter carries it into each mdrun invocation.
        self.run_id = str(run_id) if run_id else None
        self.project_id = str(project_id) if project_id else None
        self.execution_id = str(execution_id) if execution_id else None
        self.runtime_store = runtime_store
        # Production runs must always go through the platform ownership and
        # signal boundary.  Tests may still inject a backend explicitly.
        self.process_backend = process_backend or (
            WindowsProcessController() if os.name == "nt" else PosixProcessController()
        )
        self.safe_stop_grace_mdrun = 60.0
        self.safe_stop_grace_default = 15.0
        self._runtime_records: dict[int, ProcessRecord] = {}
        self._runtime_lock = threading.RLock()
        self.command_checkpoints = (
            Path(checkpoint_dir)
            if checkpoint_dir is not None
            else self.log_dir / "command_checkpoints"
        )
        if self.resume:
            self.command_checkpoints.mkdir(parents=True, exist_ok=True)
        self.logger = logging.getLogger("autogmx.commands")
        self._command_log_lock = threading.Lock()
        self.bounded_fingerprint_registry = BoundedFileFingerprintRegistry()
        self.command_checkpoint_hits = 0
        self.command_invocations = 0
        self.external_command_launches = 0

    def _runtime_root(self, cwd: Path | None = None) -> Path | None:
        if self.runtime_store is not None:
            return Path(self.runtime_store.root)
        if self.stop_file is not None:
            try:
                return Path(self.stop_file).resolve().parent.parent
            except OSError:
                return Path(self.stop_file).parent.parent
        return Path(cwd).resolve() if cwd is not None else None

    def _matching_stop_request(self, cwd: Path | None = None) -> dict[str, object] | None:
        root = self._runtime_root(cwd)
        if root is None:
            return None
        if self.run_id is not None or self.project_id is not None:
            request = read_matching_stop_request(
                root, run_id=self.run_id, project_id=self.project_id,
            )
            if request is None or request.get("status") == "INVALID_REQUEST":
                return None
            return request
        request = read_stop_request(self.stop_file)
        if request is None or request.get("status") == "INVALID_REQUEST":
            return None
        return request

    def _publish_runtime(
        self,
        state: str,
        *,
        request: Mapping[str, object] | None = None,
        record: ProcessRecord | None = None,
        outcome: ProcessStopOutcome | None = None,
        cwd: Path | None = None,
        checkpoint: object | None = None,
        detail: str | None = None,
    ) -> None:
        """Publish one state and mirror it to the append-only safe-stop log."""
        if record is not None:
            record.state = state
            self._runtime_records[int(record.pid or 0)] = record
        root = self._runtime_root(cwd)
        if root is None and self.runtime_store is None:
            return
        extra: dict[str, object] = {
            "request_id": request.get("request_id") if request else None,
            "execution_id": self.execution_id,
            "processes": [
                item.to_dict() for item in self._runtime_records.values()
            ],
        }
        aggregate = self._aggregate_state(state)
        extra["workflow_state"] = aggregate
        if record is not None:
            extra["process"] = record.to_dict()
        if outcome is not None:
            extra["outcome"] = outcome.details()
        if checkpoint is not None:
            extra["checkpoint"] = checkpoint
        if detail:
            extra["detail"] = detail
        extra = {key: value for key, value in extra.items() if value is not None}
        published = None
        if self.runtime_store is not None:
            published = self.runtime_store.transition(state, **extra)
        elif self.run_id is not None and self.project_id is not None and root is not None:
            published = RuntimeStateStore(root, self.run_id, self.project_id).transition(
                state, **extra,
            )
        if isinstance(published, Mapping) and published.get("stale_generation"):
            self.logger.warning(
                "Ignoring stale runtime transition state=%s run_id=%s project_id=%s",
                state, self.run_id, self.project_id,
            )
            return
        if root is not None:
            event = {
                "run_id": self.run_id,
                "project_id": self.project_id,
                "state": state,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                **extra,
            }
            append_safe_stop_event(root, event)

    def _aggregate_state(self, fallback: str) -> str:
        records = list(self._runtime_records.values())
        if len(records) < 2:
            return fallback
        states = [str(record.state) for record in records]
        if all(state == "PROCESS_EXITED" for state in states):
            return "PROCESS_EXITED"
        if all(state in {"PROCESS_EXITED", "CHECKPOINT_VALID"} for state in states):
            return "CHECKPOINT_VALID"
        if all(state == "STOPPED_SAFE" for state in states):
            return "STOPPED_SAFE"
        aggregate = aggregate_stop_state(records)
        if aggregate != "STOP_REQUESTED":
            return aggregate
        if any(state in {"RUNNING", "SIGNAL_SENT", "SIGNAL_DISPATCHING"} for state in states):
            return fallback
        return aggregate

    @staticmethod
    def _is_mdrun(argv: Sequence[str]) -> bool:
        return any(Path(str(item)).name.lower() == "mdrun" for item in argv) or (
            len(argv) > 1 and str(argv[1]).lower() == "mdrun"
        )

    def _checkpoint_paths(
        self, expected_outputs: Sequence[Path], checkpoint_paths: Sequence[Path] | None,
    ) -> tuple[Path, ...]:
        if checkpoint_paths:
            return tuple(Path(path) for path in checkpoint_paths)
        return tuple(
            Path(path) for path in expected_outputs
            if Path(path).suffix.lower() == ".cpt"
        )

    def _register_process(
        self,
        process: object,
        *,
        argv: Sequence[str],
        cwd: Path,
        checkpoint_paths: Sequence[Path],
        stage: str | None = None,
        replica: int = 1,
    ) -> ProcessRecord:
        """Register a Popen handle immediately, tolerating test doubles/legacy use."""
        pid = int(getattr(process, "pid", 0) or 0)
        stage_name = stage or (
            "mdrun" if self._is_mdrun(argv) else (Path(argv[0]).name if argv else "")
        )
        record: ProcessRecord | None = None
        backend_register = getattr(self.process_backend, "register_process", None)
        try:
            if callable(backend_register):
                record = backend_register(
                    process, run_id=self.run_id, project_id=self.project_id,
                    stage=stage_name, replica=replica, command=list(argv),
                    cwd=cwd, checkpoint_paths=list(checkpoint_paths),
                    project_root=self._runtime_root(cwd),
                )
            elif self.run_id is not None and self.project_id is not None:
                record = register_owned_process(
                    process, run_id=self.run_id, project_id=self.project_id,
                    stage=stage_name, replica=replica, command=list(argv),
                    cwd=cwd, checkpoint_paths=list(checkpoint_paths),
                    project_root=self._runtime_root(cwd),
                )
        except Exception as exc:
            self.logger.debug("process identity registration unavailable: %s", exc)
        if record is None:
            record = ProcessRecord(
                run_id=self.run_id,
                project_id=self.project_id,
                stage=stage_name,
                replica=replica,
                pid=pid,
                command=list(argv),
                cwd=str(cwd),
                project_root=str(self._runtime_root(cwd)) if self._runtime_root(cwd) is not None else None,
                checkpoint_paths=[str(path) for path in checkpoint_paths],
            )
        record.alive = True
        record.state = "RUNNING"
        self._runtime_records[pid] = record
        self._publish_runtime("RUNNING", record=record, cwd=cwd)
        return record

    def _update_process_terminal(
        self,
        record: ProcessRecord,
        process: object,
        *,
        state: str,
        cwd: Path,
    ) -> None:
        try:
            code = getattr(process, "returncode", None)
            if code is None and hasattr(process, "poll"):
                code = process.poll()
            record.exit_code = int(code) if code is not None else None
        except (TypeError, ValueError):
            record.exit_code = None
        record.alive = bool(
            record.exit_code is None
            and hasattr(process, "poll")
            and process.poll() is None
        )
        record.identity = {
            "pid": record.pid,
            "creation_time": record.creation_time,
            "executable": record.executable,
            "cwd": record.cwd,
        }
        self._publish_runtime(state, record=record, cwd=cwd)

    def _stop_outcome(
        self,
        process: object,
        *,
        argv: Sequence[str],
        record: ProcessRecord,
        request: Mapping[str, object] | None,
        cwd: Path,
        dispatch: _StopDispatch,
    ) -> ProcessStopOutcome:
        """Dispatch/wait on a detached record; hand observations to the caller."""
        if self.process_backend is not None:
            try:
                result = self.process_backend.request_safe_stop(
                    record, process=process,
                )
                outcome = ProcessStopOutcome(
                    str(getattr(result, "state", "SIGNAL_FAILED")),
                    pid=getattr(result, "pid", getattr(process, "pid", None)),
                    error_type=getattr(result, "error_type", None),
                    error_message=getattr(result, "error_message", None),
                )
            except Exception as exc:
                outcome = ProcessStopOutcome(
                    "SIGNAL_FAILED", pid=getattr(process, "pid", None),
                    error_type=type(exc).__name__, error_message=str(exc),
                )
        else:
            outcome = self._request_process_stop(
                process, mdrun=self._is_mdrun(argv), allow_force=False,
            )
            if outcome is None:
                # Preserve the old test/double contract where a patched
                # signal helper only records dispatch and returns no value.
                outcome = ProcessStopOutcome(
                    "SIGNAL_SENT", pid=getattr(process, "pid", None), alive=True,
                )
        dispatch.publish(outcome)
        if outcome.state in {"SIGNAL_FAILED", "PROCESS_EXITED"}:
            return outcome
        grace = (
            self.safe_stop_grace_mdrun
            if self._is_mdrun(argv) else self.safe_stop_grace_default
        )
        try:
            process.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            timed_out = ProcessStopOutcome(
                "SAFE_STOP_TIMEOUT", pid=getattr(process, "pid", None),
                signal_name=outcome.signal_name, alive=True,
            )
            dispatch.publish(timed_out)
            return timed_out
        except (OSError, ValueError) as exc:
            failed = ProcessStopOutcome(
                "SIGNAL_FAILED", pid=getattr(process, "pid", None),
                error_type=type(exc).__name__, error_message=str(exc),
            )
            dispatch.publish(failed)
            return failed
        exited = ProcessStopOutcome(
            "PROCESS_EXITED", pid=getattr(process, "pid", None),
            signal_name=outcome.signal_name,
            exit_code=getattr(process, "returncode", None), alive=False,
        )
        dispatch.publish(exited)
        return exited

    def _verify_checkpoint(
        self,
        record: ProcessRecord,
        *,
        request: Mapping[str, object] | None,
        before: Sequence[checkpoint_verifier.CheckpointSnapshot],
        cwd: Path,
        observation: _CheckpointObservation | None = None,
    ) -> object | None:
        paths = [Path(path) for path in (record.checkpoint_paths or [])]
        if not paths:
            return None
        result = checkpoint_verifier.verify(
            paths, process_exited=not bool(record.alive), before=before,
        )
        if observation is not None:
            observation.result = result
            observation.verified = True
        self._publish_runtime(
            "CHECKPOINT_PENDING", request=request, record=record, cwd=cwd,
        )
        self._publish_runtime(
            result.status, request=request, record=record,
            checkpoint={
                "valid": result.valid,
                "status": result.status,
                "detail": result.detail,
                "paths": [str(path) for path in paths],
            },
            cwd=cwd,
        )
        return result

    def _complete_stop(
        self, record: ProcessRecord, process: object, *,
        before: Sequence[checkpoint_verifier.CheckpointSnapshot],
        request: Mapping[str, object] | None, cwd: Path,
        outcome: ProcessStopOutcome | None = None,
        failure: Exception | None = None, callback_error: Exception | None = None,
        stdout: str = "", stderr: str = "",
        output_complete: bool = True, output_incomplete_reason: str | None = None,
    ) -> ProcessStopOutcome:
        """Use observed exit/verifier facts for both execution paths.

        Once a protocol operation fails, subsequent publication is diagnostic
        only. It must not replace the first error or authorize a safe result.
        """
        secondary_errors = []

        def retain_error(exc):
            nonlocal failure
            if failure is None:
                failure = exc
            elif exc is not failure:
                secondary_errors.append(exc)

        code = process.poll()
        record.exit_code = code
        record.alive = code is None
        observation = _CheckpointObservation()
        if code is not None:
            if outcome is None:
                try:
                    self._update_process_terminal(
                        record, process, state="PROCESS_EXITED", cwd=cwd,
                    )
                except Exception as exc:
                    retain_error(exc)
            try:
                self._verify_checkpoint(
                    record, request=request, before=before, cwd=cwd,
                    observation=observation,
                )
            except Exception as exc:
                retain_error(exc)

        checkpoint_state = getattr(observation.result, "status", None)
        if outcome is None:
            outcome = ProcessStopOutcome("PROCESS_EXITED" if code is not None else "FAILED")
        outcome = replace(
            outcome, pid=record.pid, alive=record.alive, exit_code=code,
            checkpoint_state=checkpoint_state,
        )
        if code is not None:
            terminal = "PROCESS_EXITED"
            if request is not None:
                if not record.checkpoint_paths or (
                    observation.verified and bool(getattr(observation.result, "valid", False))
                ):
                    terminal = "STOPPED_SAFE"
                else:
                    terminal = checkpoint_state or "FAILED"
            outcome = replace_outcome_state(outcome, terminal)
            if failure is None and callback_error is None:
                try:
                    self._publish_runtime(
                        terminal, request=request, record=record,
                        outcome=outcome, cwd=cwd,
                    )
                except Exception as exc:
                    retain_error(exc)

        if failure is not None or callback_error is not None:
            primary = callback_error if callback_error is not None else failure
            if callback_error is not None and failure is not None:
                secondary_errors.insert(0, failure)
            message = f"控制台输出失败：{primary}" if callback_error is not None else f"停止协议失败：{primary}"
            self._raise_stop_failure(
                record, outcome, primary, request=request, cwd=cwd,
                stdout=stdout, stderr=stderr, secondary_errors=secondary_errors,
                observation=observation, message=message,
                output_complete=output_complete,
                output_incomplete_reason=output_incomplete_reason,
            )
        return outcome

    def _raise_stop_failure(
        self, record: ProcessRecord, outcome: ProcessStopOutcome,
        primary: Exception, *, request: Mapping[str, object] | None,
        cwd: Path, stdout: str, stderr: str,
        secondary_errors: list[Exception] | None = None,
        observation: _CheckpointObservation | None = None,
        message: str | None = None,
        output_complete: bool = True, output_incomplete_reason: str | None = None,
    ) -> None:
        failed = replace_outcome_state(outcome, "FAILED")
        secondary_errors = secondary_errors if secondary_errors is not None else []
        # A diagnostic write can fail after partially writing state/logs.
        # Memory observations never assert that those writes reached disk.
        diagnostics = {
            "state": "FAILED", **failed.details(),
            "checkpoint_state": failed.checkpoint_state,
            "exit_code": failed.exit_code, "alive": failed.alive,
            "checkpoint_configured": bool(record.checkpoint_paths),
            "checkpoint_verified": observation.verified if observation is not None else failed.checkpoint_state is not None,
            "checkpoint": observation.result if observation is not None else None,
            "observations_persisted": False,
            "secondary_errors": secondary_errors,
            "stdout": stdout, "stderr": stderr,
            "output_complete": output_complete,
            "output_incomplete_reason": output_incomplete_reason,
        }
        record.state = "FAILED"
        try:
            self._publish_runtime(
                "FAILED", request=request, record=record, outcome=failed,
                cwd=cwd, detail=f"停止协议失败：{primary}",
            )
        except Exception as exc:
            secondary_errors.append(exc)
        try:
            self._append_command_record({
                "command": list(record.command or []), "cwd": str(cwd),
                "returncode": failed.exit_code, "stdout": stdout, "stderr": stderr,
                "stop_state": "FAILED", "observations_persisted": False,
                "alive": failed.alive, "checkpoint_state": failed.checkpoint_state,
                "error_type": type(primary).__name__, "error_message": str(primary),
                "output_complete": output_complete,
                "output_incomplete_reason": output_incomplete_reason,
                "diagnostics": [] if output_complete else ["COMMAND_OUTPUT_INCOMPLETE"],
            })
        except Exception as exc:
            secondary_errors.append(exc)
        raise CommandExecutionError(
            message or f"停止协议失败：{primary}", stop_diagnostics=diagnostics,
        ) from primary

    def _finalize_exited(
        self,
        record: ProcessRecord,
        process: object,
        *,
        before: Sequence[checkpoint_verifier.CheckpointSnapshot],
        request: Mapping[str, object] | None,
        cwd: Path,
        stdout: str = "",
        stderr: str = "",
    ) -> ProcessStopOutcome:
        return self._complete_stop(
            record, process, before=before, request=request, cwd=cwd,
            stdout=stdout, stderr=stderr,
        )

    @staticmethod
    def _cancel_message(
        state: str,
        reason: str,
        *,
        detail: str | None = None,
    ) -> str:
        suffix = f" {detail}" if detail else ""
        if state == "STOPPED_SAFE":
            return (
                f"任务已安全停止（状态={state}）：{reason}。"
                "已完成输出和检查点均已保留，可从断点继续。"
            )
        if state == "SIGNAL_FAILED":
            return (
                f"任务停止未完成（状态={state}）：{reason}。"
                "请重试停止，或显式选择强制结束当前项目进程树。"
                + suffix
            )
        if state == "SAFE_STOP_TIMEOUT":
            return (
                f"任务停止等待超时（状态={state}）：{reason}。"
                "目标进程仍由系统保留；可继续等待、重试停止，或显式选择强制结束。"
                + suffix
            )
        if state == "STOPPED_FORCE":
            return (
                f"任务已强制结束（状态={state}）：{reason}。"
                "最新检查点可能早于强制结束时刻；请检查输出后再继续。" + suffix
            )
        return f"任务已停止（状态={state}）：{reason}。" + suffix

    @staticmethod
    def _display(command: Sequence[str]) -> str:
        return " ".join(shlex.quote(str(item)) for item in command)

    def raise_if_cancelled(self) -> None:
        request = self._matching_stop_request()
        if request is None:
            return
        reason = str(request.get("reason") or "用户请求停止")
        raise WorkflowCancelled(
            self._cancel_message("STOP_REQUESTED", reason)
        )

    def _input_identity(self, paths: Sequence[Path]) -> list[dict[str, object]]:
        if current_exact_analysis_command_scope() is not None:
            records = []
            for raw in paths:
                path = Path(raw).expanduser().resolve()
                if not path.is_file():
                    records.append({"path": str(path), "missing": True})
                    continue
                info = path.stat()
                records.append({"path": str(path), "size": info.st_size,
                                "mtime_ns": info.st_mtime_ns, "sha256": exact_sha256(path), "strategy": "full"})
            return records
        # Reuse the bounded full/sample hash strategy used by workflow
        # checkpoints.  Size+mtime alone can incorrectly reuse a result after
        # a same-size file replacement with a preserved timestamp.
        return self.bounded_fingerprint_registry.fingerprints(
            [Path(raw).expanduser().resolve() for raw in paths]
        )

    def _executable_identity(
        self, argv0: str, cwd: Path, environment: Mapping[str, str],
    ) -> dict[str, object]:
        """Fingerprint only a file selected by the actual shell=False launcher.

        Windows CreateProcess search does not use the child's PATH/cwd. Bare,
        relative, extension-completed and indirect batch launches are therefore
        unproven here. POSIX exec uses the command cwd and effective PATH.
        Neither platform expands '~' in argv, and execution is left unchanged.
        """
        unknown = {"path": argv0, "unresolved": True}
        try:
            candidate = Path(argv0)
            if os.name == "nt":
                if not candidate.is_absolute() or candidate.suffix.lower() != ".exe":
                    return unknown
            elif "/" in argv0:
                candidate = candidate if candidate.is_absolute() else cwd / candidate
            else:
                candidate = next((
                    cwd / directory / argv0
                    for directory in os.get_exec_path(environment)
                    if (cwd / directory / argv0).is_file()
                    and os.access(cwd / directory / argv0, os.X_OK)
                ), None)
                if candidate is None:
                    return unknown
            if not candidate.is_file() or (os.name != "nt" and not os.access(candidate, os.X_OK)):
                return unknown
            records = (self._input_identity([candidate]) if current_exact_analysis_command_scope() is not None
                       else self.bounded_fingerprint_registry.fingerprints([candidate]))
            return records[0] if records else unknown
        except (OSError, ValueError):
            # An unreadable/ambiguous executable must not prevent execution or
            # create reusable evidence based on a guessed backend.
            return unknown

    def _output_identity(self, paths: Sequence[Path]) -> list[dict[str, object]]:
        if current_exact_analysis_command_scope() is not None:
            return self._input_identity(paths)
        return self.bounded_fingerprint_registry.fingerprints(paths)

    @staticmethod
    def _effective_environment(
        environment: Mapping[str, str] | None, command: Sequence[str] = (),
    ) -> dict[str, str]:
        """Return the exact environment passed to the child process.

        Windows environment names are case-insensitive at the process-launch
        boundary, so explicit overrides replace inherited names case-foldedly.
        POSIX retains its normal case-sensitive mapping semantics.
        """
        effective = {str(key): str(value) for key, value in os.environ.items()}
        # Windows GROMACS builds may load OpenBLAS even for help and trjconv.
        # Apply this before explicit overrides and checkpoint fingerprinting.
        if os.name == "nt" and command and Path(command[0]).stem.lower() in {
            "gmx", "gmx_mpi", "gmx_d", "gmx_mpi_d",
        }:
            effective.setdefault("OPENBLAS_NUM_THREADS", "1")
        if environment is None:
            return effective
        if os.name == "nt":
            positions = {key.casefold(): key for key in effective}
            for raw_key, raw_value in environment.items():
                key, value = str(raw_key), str(raw_value)
                existing = positions.get(key.casefold())
                if existing is not None:
                    del effective[existing]
                effective[key] = value
                positions[key.casefold()] = key
        else:
            effective.update({str(key): str(value) for key, value in environment.items()})
        return effective

    @staticmethod
    def _environment_identity(environment: Mapping[str, str]) -> dict[str, object]:
        if os.name == "nt":
            items = sorted(((str(key).casefold(), str(value)) for key, value in environment.items()))
        else:
            items = sorted((str(key), str(value)) for key, value in environment.items())
        canonical = json.dumps(items, ensure_ascii=False, separators=(",", ":"), sort_keys=False).encode("utf-8")
        return {"schema_version": 1, "sha256": hashlib.sha256(canonical).hexdigest()}

    def _command_checkpoint(
        self,
        argv: Sequence[str],
        cwd: Path,
        stdin: str | None,
        required_inputs: Sequence[Path],
        expected_outputs: Sequence[Path],
        effective_environment: Mapping[str, str] | None = None,
        environment_identity: Mapping[str, object] | None = None,
    ) -> tuple[Path, dict[str, object]]:
        if effective_environment is None:
            effective_environment = self._effective_environment(None, argv)
        if environment_identity is None:
            environment_identity = self._environment_identity(effective_environment)
        identity: dict[str, object] = {
            "schema_version": 2,
            "autogmx_version": __version__,
            "command": list(argv),
            "executable": self._executable_identity(str(argv[0]), cwd, effective_environment),
            "cwd": str(cwd.resolve()),
            "stdin": stdin,
            "inputs": self._input_identity(required_inputs),
            "outputs": [str(Path(path).expanduser().resolve()) for path in expected_outputs],
            "environment_identity": dict(environment_identity),
        }
        scope = current_exact_analysis_command_scope()
        if scope is not None:
            sources = scope["source_paths"]
            root = scope["root"]

            def role_path(raw):
                path = Path(raw).expanduser()
                path = (path if path.is_absolute() else cwd / path).resolve()
                roles = sorted(role for role, source in sources.items() if source == path)
                if roles:
                    return {"source_roles": roles}
                try:
                    return {"generated": path.relative_to(root).as_posix()}
                except ValueError as exc:
                    raise ValidationError(f"Analysis command input outside binding: {path}") from exc

            known = {str(Path(raw).resolve()): role_path(raw)
                     for raw in [*required_inputs, *expected_outputs]}
            known.update({str(path): {"source_roles": sorted(name for name, other in sources.items() if other == path)}
                          for path in sources.values()})
            normalized = ["$executable"]
            for token in argv[1:]:
                try:
                    path = Path(token)
                    candidate = (path if path.is_absolute() else cwd / path).resolve()
                except (OSError, ValueError):
                    normalized.append(token)
                    continue
                if str(candidate) in known:
                    normalized.append(known[str(candidate)])
                elif path.is_absolute() and candidate.is_relative_to(root):
                    normalized.append(role_path(candidate))
                else:
                    normalized.append(token)
            identity["schema_version"] = 3
            # Keep the whole frozen source lineage even for a command which
            # consumes only a derived file. Locations remain diagnostic; exact
            # reads share the live registry rather than accepting stored SHA.
            identity["source_paths"] = {role: str(path) for role, path in sources.items()}
            source_records = self._input_identity(list(sources.values()))
            identity["scientific_identity"] = {
                "schema_version": 1, "command": normalized, "stdin": stdin,
                "sources": {role: {key: value for key, value in record.items()
                                   if key not in {"path", "mtime_ns"}}
                            for role, record in zip(sources, source_records, strict=True)},
                "backend": {key: value for key, value in identity["executable"].items()
                            if key not in {"path", "mtime_ns"}},
                "inputs": [{**role_path(item["path"]),
                            **{key: value for key, value in item.items() if key not in {"path", "mtime_ns"}}}
                           for item in identity["inputs"]],
                "outputs": [role_path(path) for path in expected_outputs],
                "environment_identity": dict(environment_identity),
            }
        encoded = json.dumps(
            identity.get("scientific_identity", identity), sort_keys=True, ensure_ascii=False,
        ).encode("utf-8")
        key = hashlib.sha256(encoded).hexdigest()
        return self.command_checkpoints / f"{key}.json", identity

    @staticmethod
    def _portable_command_identity(value: object) -> object:
        """Drop timestamps/app version while retaining command, paths and hashes."""
        if isinstance(value, dict):
            if "scientific_identity" in value:
                return value["scientific_identity"]
            return {
                key: CommandRunner._portable_command_identity(item)
                for key, item in value.items()
                if key not in {"autogmx_version", "mtime_ns"}
            }
        if isinstance(value, list):
            return [CommandRunner._portable_command_identity(item) for item in value]
        return value

    @staticmethod
    def _has_execution_evidence(identity: object) -> bool:
        """Require supported, digest-only environment and verified backend evidence."""
        def valid_sha256(value):
            return (isinstance(value, str) and len(value) == 64
                    and all(character in "0123456789abcdef" for character in value))

        def valid_environment(value):
            return (isinstance(value, Mapping) and set(value) == {"schema_version", "sha256"}
                    and type(value["schema_version"]) is int and value["schema_version"] == 1
                    and valid_sha256(value["sha256"]))

        if not isinstance(identity, Mapping) or not valid_environment(identity.get("environment_identity")):
            return False
        executable = identity.get("executable")
        if (not isinstance(executable, Mapping) or executable.get("missing") or executable.get("unresolved")
                or not valid_sha256(executable.get("sha256"))):
            return False
        if "scientific_identity" in identity:
            scientific = identity["scientific_identity"]
            return (isinstance(scientific, Mapping)
                    and valid_environment(scientific.get("environment_identity"))
                    and scientific["environment_identity"] == identity["environment_identity"]
                    and scientific.get("backend") == {key: value for key, value in executable.items()
                                                       if key not in {"path", "mtime_ns"}})
        return True

    @staticmethod
    def _command_identities_match(recorded, current) -> bool:
        if not (CommandRunner._has_execution_evidence(recorded)
                and CommandRunner._has_execution_evidence(current)):
            return False
        if (isinstance(current, Mapping) and "scientific_identity" in current
                and "scientific_identity" not in recorded):
            # Legacy reuse is location-exact and only admissible with full
            # required-input evidence. Sampled-only records are not promoted.
            inputs = recorded.get("inputs")
            if not isinstance(inputs, list) or not inputs or any(
                not isinstance(item, Mapping) or item.get("strategy") != "full"
                or not item.get("sha256") for item in inputs
            ):
                return False
            legacy_current = {key: value for key, value in current.items()
                              if key not in {"scientific_identity", "source_paths"}}
            legacy_current["schema_version"] = 2
            return CommandRunner._portable_command_identity(recorded) == CommandRunner._portable_command_identity(legacy_current)
        return CommandRunner._portable_command_identity(recorded) == CommandRunner._portable_command_identity(current)

    @staticmethod
    def _checkpoint_outputs_match(checkpoint, identity, current_outputs) -> bool:
        recorded = checkpoint.get("output_fingerprints")
        if (isinstance(identity, Mapping) and "scientific_identity" in identity
                and isinstance(checkpoint.get("identity"), Mapping)
                and "scientific_identity" in checkpoint["identity"]):
            # The scientific projection proves matching output roles. Current
            # output locations are separately materialized/root-admitted.
            return (isinstance(recorded, list) and len(recorded) == len(current_outputs)
                    and all(isinstance(old, Mapping) and all(old.get(key) == new.get(key)
                        for key in ("size", "sha256", "strategy", "missing"))
                        for old, new in zip(recorded, current_outputs)))
        return recorded == current_outputs or _same_output_content(recorded, current_outputs)

    def _command_checkpoint_evidence(
        self,
        checkpoint_path: Path,
        checkpoint_identity: Mapping[str, object],
        expected_paths: Sequence[Path],
    ) -> tuple[CheckpointInspection, Mapping[str, object] | None]:
        """Validate exact or portable checkpoint evidence without publishing it."""
        if not self._has_execution_evidence(checkpoint_identity):
            return CheckpointInspection(
                False, None, None, ("execution_identity_unverified",),
            ), None
        if not expected_paths:
            return CheckpointInspection(
                False, None, None, ("expected_outputs_required",),
            ), None

        current_outputs = self._output_identity(expected_paths)
        if any(
            item.get("missing") or int(item.get("size", 0)) <= 0
            for item in current_outputs
        ):
            return CheckpointInspection(
                False, None, None, ("expected_output_missing_or_empty",),
            ), None
        rejection_reasons: list[str] = []

        def matching_checkpoint(candidate: Path) -> Mapping[str, object] | None:
            if not candidate.is_file():
                return None
            try:
                checkpoint = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                rejection_reasons.append("checkpoint_unreadable")
                return None
            if not isinstance(checkpoint, Mapping):
                rejection_reasons.append("checkpoint_not_an_object")
                return None
            if not self._command_identities_match(checkpoint.get("identity"), checkpoint_identity):
                rejection_reasons.append("checkpoint_identity_mismatch")
                return None
            if not self._checkpoint_outputs_match(checkpoint, checkpoint_identity, current_outputs):
                rejection_reasons.append("checkpoint_output_fingerprint_mismatch")
                return None
            return checkpoint

        # The exact content-addressed checkpoint is the normal case.  Avoid a
        # directory scan unless it is absent or stale; history search exists
        # only for verified cross-version migration.
        checkpoint = matching_checkpoint(checkpoint_path)
        if checkpoint is not None:
            return CheckpointInspection(
                True, checkpoint_path.stem, checkpoint_path, (),
            ), checkpoint
        for candidate in self.command_checkpoints.glob("*.json"):
            if candidate == checkpoint_path:
                continue
            checkpoint = matching_checkpoint(candidate)
            if checkpoint is not None:
                return CheckpointInspection(
                    True, checkpoint_path.stem, candidate, (),
                ), checkpoint
        if not rejection_reasons:
            rejection_reasons.append("checkpoint_not_found")
        return CheckpointInspection(
            False, None, None, tuple(dict.fromkeys(rejection_reasons)),
        ), None

    def inspect_resume_checkpoint(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        required_inputs: Sequence[Path] = (),
        expected_outputs: Sequence[Path] = (),
        env: Mapping[str, str] | None = None,
    ) -> CheckpointInspection:
        """Inspect resume evidence without acquiring a lease or writing markers."""
        required = [Path(path) for path in required_inputs]
        expected = [Path(path) for path in expected_outputs]
        effective_environment = self._effective_environment(env, command)
        environment_identity = self._environment_identity(effective_environment)
        if any(not path.is_file() for path in required):
            return CheckpointInspection(
                False, None, None, ("required_input_missing",),
            )
        path, identity = self._command_checkpoint(
            tuple(str(item) for item in command), Path(cwd), stdin, required, expected,
            effective_environment, environment_identity,
        )
        inspection, _ = self._command_checkpoint_evidence(path, identity, expected)
        return inspection

    def can_resume(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        required_inputs: Iterable[Path] = (),
        expected_outputs: Iterable[Path] = (),
        env: Mapping[str, str] | None = None,
    ) -> bool:
        """Return whether verified command evidence can reuse current outputs."""
        if not self.resume:
            return False
        required = [Path(path) for path in required_inputs]
        expected = [Path(path) for path in expected_outputs]
        effective_environment = self._effective_environment(env, command)
        environment_identity = self._environment_identity(effective_environment)
        if any(not path.is_file() for path in required):
            return False
        path, identity = self._command_checkpoint(
            tuple(str(item) for item in command), Path(cwd), stdin, required, expected,
            effective_environment, environment_identity,
        )
        inspection, _ = self._command_checkpoint_evidence(path, identity, expected)
        return inspection.reusable

    @staticmethod
    def _write_json_atomic(path: Path, payload: Mapping[str, object]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(temporary, path)

    def _append_command_record(self, record: Mapping[str, object]) -> None:
        """Append one intact JSONL record when independent replicas finish together."""
        encoded = json.dumps(record, ensure_ascii=False) + "\n"
        with self._command_log_lock:
            with open_text_log(self.command_log) as handle:
                handle.write(encoded)

    @staticmethod
    def _audited_environment_overrides(
        environment: Mapping[str, str] | None,
    ) -> dict[str, str]:
        """Return only explicit environment overrides safe for command logs."""
        if environment is None or "GMX_CUDA_GRAPH" not in environment:
            return {}
        return {"GMX_CUDA_GRAPH": str(environment["GMX_CUDA_GRAPH"])}

    @staticmethod
    def _request_process_stop(
        process: subprocess.Popen[str], *, mdrun: bool, allow_force: bool = True,
    ) -> ProcessStopOutcome:
        """Dispatch a cooperative signal; never force from the SAFE path."""
        pid = getattr(process, "pid", None)
        if process.poll() is not None:
            return ProcessStopOutcome(
                "PROCESS_EXITED", pid=pid, alive=False,
                exit_code=getattr(process, "returncode", None),
            )
        signal_name = "CTRL_BREAK_EVENT" if os.name == "nt" and hasattr(signal, "CTRL_BREAK_EVENT") else "SIGINT"
        try:
            if os.name == "nt" and hasattr(signal, "CTRL_BREAK_EVENT"):
                process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                process.send_signal(signal.SIGINT)
        except (OSError, ValueError) as exc:
            failed = ProcessStopOutcome(
                "SIGNAL_FAILED", pid=pid, signal_name=signal_name,
                error_type=type(exc).__name__, error_message=str(exc),
            )
            return failed
        return ProcessStopOutcome(
            "SIGNAL_SENT", pid=pid, signal_name=signal_name, alive=True,
        )

    def _run_interruptible(
        self,
        argv: tuple[str, ...],
        *,
        cwd: Path,
        stdin: str | None,
        env: Mapping[str, str],
        timeout: float | None,
        process_options: Mapping[str, object],
        stage: str | None = None,
        replica: int = 1,
        checkpoint_paths: Sequence[Path] = (),
    ) -> tuple[CommandResult, bool, bool, ProcessStopOutcome | None]:
        """Use the same pipe owners and drain budget without an output callback."""
        return self._run_streaming(
            argv, cwd=cwd, stdin=stdin, env=env, timeout=timeout,
            process_options=process_options, on_output=None, stage=stage,
            replica=replica, checkpoint_paths=checkpoint_paths,
        )

    def _bounded_output_drain(self, output, workers, deadline):
        """All output/worker cleanup spends one monotonic remaining budget."""
        while output.closed < 2 and output.incomplete_reason is None:
            remaining = max(0.0, deadline - time.monotonic())
            if remaining <= 0:
                break
            output.take(min(.05, remaining))
        output.discard()
        # The queue is bounded and readers stop enqueueing on discard. Keep
        # already accepted text even if EOF or a capacity notice won the race.
        while not output.messages.empty():
            output.take(0)
        for worker in workers:
            worker.join(timeout=max(0.0, deadline - time.monotonic()))
        if output.closed < 2 and output.incomplete_reason is None:
            output.incomplete_reason = "pipe_eof_timeout"
        return output.result()

    def _run_streaming(
        self, argv, *, cwd, stdin, env, timeout, process_options, on_output,
        stage=None, replica=1, checkpoint_paths=(),
    ):
        """Drain both pipes while a cooperative stop is dispatched and bounded."""
        try:
            process = subprocess.Popen(argv, cwd=str(cwd), env=dict(env),
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **process_options)
        except FileNotFoundError as exc:
            raise CommandExecutionError(f'Executable not found: {argv[0]}') from exc
        checkpoint_paths = tuple(Path(path) for path in checkpoint_paths)
        record = self._register_process(
            process, argv=argv, cwd=cwd, checkpoint_paths=checkpoint_paths,
            stage=stage, replica=replica,
        )
        before = checkpoint_verifier.snapshot(checkpoint_paths)
        output = _CommandOutput(process, stdin, on_output, self.post_stop_output_limit)
        started = time.monotonic()
        timed_out = cancelled = False
        stop_thread = None
        stop_outcome = None
        stop_request = None
        dispatch_error = None
        dispatch = _StopDispatch()
        dispatch_failed = False
        drain_deadline = None

        def publish_observations(events):
            nonlocal dispatch_error
            for observed in events:
                if dispatch_error is not None:
                    break
                try:
                    if observed.state == "PROCESS_EXITED":
                        self._update_process_terminal(
                            record, process, state="PROCESS_EXITED", cwd=cwd,
                        )
                    self._publish_runtime(
                        observed.state, request=stop_request, record=record,
                        outcome=observed, cwd=cwd,
                    )
                except Exception as exc:
                    dispatch_error = exc

        while True:
            output.take(.05)
            publish_observations(dispatch.take())
            if stop_thread is None and not dispatch_failed and process.poll() is None:
                request = self._matching_stop_request(cwd)
                timed_out = timeout is not None and time.monotonic() - started >= timeout
                cancelled = request is not None
                if timed_out or cancelled or output.callback_error is not None:
                    stop_request = request
                    if timed_out and request is None and output.callback_error is None:
                        # A plain command timeout is not a safe-stop request.
                        # Kill directly, then let the reader threads drain so
                        # commands.log retains output emitted before expiry.
                        # Allow a short startup grace on Windows where process
                        # creation may outlive a sub-second command timeout.
                        time.sleep(0.25)
                        try:
                            if process.poll() is None:
                                process.kill()
                        except (OSError, ProcessLookupError):
                            pass
                        drain_deadline = time.monotonic() + self.post_stop_drain_seconds
                        output.post_exit.set()
                        break
                    try:
                        if request is not None:
                            self._publish_runtime(
                                "STOP_REQUESTED", request=request,
                                record=record, cwd=cwd,
                            )
                            update_stop_request_status(
                                self.stop_file, "STOP_REQUESTED",
                                details={"command": list(argv), "cwd": str(cwd)},
                            )
                        self._publish_runtime(
                            "SIGNAL_DISPATCHING", request=request,
                            record=record, cwd=cwd,
                        )
                    except Exception as exc:
                        dispatch_error = exc
                        dispatch_failed = True

                    def dispatch_stop() -> None:
                        try:
                            observed = self._stop_outcome(
                                process, argv=argv, record=dispatch_record,
                                request=stop_request, cwd=cwd,
                                dispatch=dispatch,
                            )
                        except Exception as exc:
                            dispatch.finish(error=exc)
                        else:
                            dispatch.finish(outcome=observed)
                    if not dispatch_failed:
                        dispatch_record = replace(record)
                        stop_thread = threading.Thread(target=dispatch_stop, daemon=True)
                        stop_thread.start()
            process_exited = process.poll() is not None
            if process_exited or dispatch.completed.is_set() or dispatch_error is not None:
                drain_deadline = time.monotonic() + self.post_stop_drain_seconds
                output.post_exit.set()
                break
        # Observe dispatcher completion before assigning checkpoint/stop state,
        # even when EOF arrives first. Its join shares the output budget.
        if stop_thread is not None:
            stop_thread.join(timeout=max(0.0, drain_deadline - time.monotonic()))
            if stop_thread.is_alive() and dispatch_error is None:
                dispatch_error = TimeoutError("Stop dispatcher did not complete within drain budget")
        # Closing this command's mailbox is atomic with worker submission.
        # No worker can mutate records/logs, including one paused mid-submit.
        events, stop_outcome, worker_error = dispatch.close()
        if dispatch_error is None:
            dispatch_error = worker_error
        publish_observations(events)
        if dispatch_error is not None and process.poll() is None and on_output is not None:
            # Preserve the callback path's pre-dispatch failure contract: the
            # unresolved owned process drains in discard mode after failure.
            output.discard()
            while not output.messages.empty():
                output.messages.get_nowait()
            output.incomplete_reason = "pipe_eof_timeout"
        workers = [*output.readers, *([output.writer] if output.writer else [])]
        stdout, stderr, complete, reason = self._bounded_output_drain(output, workers, drain_deadline)
        code = 130 if cancelled else 124 if timed_out else process.returncode
        result = CommandResult(argv, code, stdout, stderr, cwd,
            output_complete=complete, output_incomplete_reason=reason)
        stop_outcome = self._complete_stop(
            record, process, before=before,
            request=stop_request if not timed_out else None, cwd=cwd,
            outcome=stop_outcome, failure=dispatch_error,
            callback_error=output.callback_error, stdout=result.stdout, stderr=result.stderr,
            output_complete=complete, output_incomplete_reason=reason,
        )
        return result, timed_out, cancelled, stop_outcome

    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        stdin: Optional[str] = None,
        required_inputs: Iterable[Path] = (),
        expected_outputs: Iterable[Path] = (),
        env: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
        allow_failure: bool = False,
        on_output: Callable[[str, str], None] | None = None,
        stage: str | None = None,
        replica: int = 1,
        checkpoint_paths: Iterable[Path] = (),
    ) -> CommandResult:
        """Execute one command, checking its inputs, status and outputs."""
        cwd = Path(cwd)
        cwd.mkdir(parents=True, exist_ok=True)
        required_paths = [Path(path) for path in required_inputs]
        expected_paths = [Path(path) for path in expected_outputs]
        missing = [str(path) for path in required_paths if not path.is_file()]
        if missing:
            raise ValidationError("Missing command input file(s): " + ", ".join(missing))

        analysis_scope = current_exact_analysis_command_scope()
        observed_inputs = {}
        if analysis_scope is not None:
            observed_inputs = {path: _stamp(path) for path in set(
                [*required_paths, *analysis_scope["source_paths"].values()]
            )}

        def verify_analysis_inputs():
            for path, before in observed_inputs.items():
                try:
                    unchanged = _stamp(path) == before
                except OSError:
                    unchanged = False
                if not unchanged:
                    raise ValidationError(f"INPUT_CHANGED_DURING_RUN: command input: {path}")

        argv = tuple(str(item) for item in command)
        with self._runtime_lock:
            self.command_invocations += 1
        display = self._display(argv)
        stamp = datetime.now(timezone.utc).isoformat()
        environment_overrides = self._audited_environment_overrides(env)
        process_env = self._effective_environment(env, argv)
        environment_identity = self._environment_identity(process_env)
        self.logger.info("RUN cwd=%s command=%s", cwd, display)
        self.raise_if_cancelled()

        checkpoint_path: Path | None = None
        checkpoint_identity: dict[str, object] | None = None
        if self.resume and expected_paths:
            checkpoint_path, checkpoint_identity = self._command_checkpoint(
                argv, cwd, stdin, required_paths, expected_paths,
                process_env, environment_identity,
            )
            inspection, checkpoint = self._command_checkpoint_evidence(
                checkpoint_path, checkpoint_identity, expected_paths,
            )
            if inspection.reusable and checkpoint is not None:
                current_outputs = self._output_identity(expected_paths)
                if (
                    self._command_identities_match(checkpoint.get("identity"), checkpoint_identity)
                    and self._checkpoint_outputs_match(checkpoint, checkpoint_identity, current_outputs)
                    and all(
                        not item.get("missing") and int(item.get("size", 0)) > 0
                        for item in current_outputs
                    )
                ):
                    self.command_checkpoint_hits += 1
                    diagnostics_available = (
                        isinstance(checkpoint.get("stdout"), str)
                        and isinstance(checkpoint.get("stderr"), str)
                    )
                    original_stdout = checkpoint["stdout"] if diagnostics_available else ""
                    original_stderr = checkpoint["stderr"] if diagnostics_available else ""
                    resume_notice = "[AutoGMX] 已从命令断点复用已验证输出。"
                    if not diagnostics_available:
                        resume_notice += "\n[AutoGMX] COMMAND_DIAGNOSTICS_UNAVAILABLE"
                    recorded_identity = checkpoint.get("identity")
                    recorded_version = (
                        recorded_identity.get("autogmx_version")
                        if isinstance(recorded_identity, Mapping) else None
                    )
                    current_version = checkpoint_identity.get("autogmx_version")
                    if (
                        checkpoint_path is not None
                        and checkpoint_identity is not None
                        and inspection.source_path is not None
                        and inspection.source_path != checkpoint_path
                        and isinstance(recorded_version, str)
                        and isinstance(current_version, str)
                        and recorded_version != current_version
                    ):
                        # Preserve same-version legacy markers byte-for-byte;
                        # only an actual version transition creates a new
                        # content-addressed marker for the current version.
                        migrated_checkpoint: dict[str, object] = {
                            "schema_version": 2,
                            "completed_utc": checkpoint.get("completed_utc")
                            or datetime.now(timezone.utc).isoformat(),
                            "identity": checkpoint_identity,
                            "output_fingerprints": current_outputs,
                            "migrated_from": str(inspection.source_path),
                        }
                        for field in ("stdout", "stderr"):
                            value = checkpoint.get(field)
                            if isinstance(value, str):
                                migrated_checkpoint[field] = value
                        self._write_json_atomic(checkpoint_path, migrated_checkpoint)
                    result = CommandResult(
                        argv, 0, f"{resume_notice}\n{original_stdout}", original_stderr, cwd,
                        diagnostics_available=diagnostics_available,
                    )
                    verify_analysis_inputs()
                    record = {
                        "timestamp_utc": stamp,
                        "cwd": str(cwd),
                        "command": list(argv),
                        "stdin": stdin,
                        "returncode": 0,
                        "stdout": result.stdout,
                        "stderr": result.stderr,
                        "checkpoint_diagnostics_available": diagnostics_available,
                        "output_complete": result.output_complete,
                        "output_incomplete_reason": result.output_incomplete_reason,
                        "diagnostics": [],
                        "timed_out": False,
                        "cancelled": False,
                        "resumed": True,
                        "timeout_seconds": timeout,
                        "environment_overrides": environment_overrides,
                    }
                    self._append_command_record(record)
                    return result

        timed_out = False
        cancelled = False
        stop_outcome: ProcessStopOutcome | None = None
        checkpoint_paths = tuple(Path(path) for path in checkpoint_paths)
        if not checkpoint_paths:
            checkpoint_paths = self._checkpoint_paths(expected_paths, None)
        if self.dry_run:
            result = CommandResult(argv, 0, "[dry-run]", "", cwd)
        else:
            with self._runtime_lock:
                self.external_command_launches += 1
            process_options: dict[str, object] = {}
            if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
                # The GUI already captures stdout/stderr into its log panel.
                # Stoppable tasks need a real (hidden) console/process group so
                # CTRL_BREAK reaches native GROMACS and lets it write a fresh
                # checkpoint. Non-stoppable helpers use CREATE_NO_WINDOW.
                if (
                    self.stop_file is not None
                    and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP")
                ):
                    # CREATE_NEW_CONSOLE causes CREATE_NEW_PROCESS_GROUP to be
                    # ignored on Windows.  Keep the process-group contract
                    # valid; hiding the window is secondary to signalability.
                    process_options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
                else:
                    process_options["creationflags"] = subprocess.CREATE_NO_WINDOW
            callback = on_output or CONSOLE_OUTPUT
            execute = self._run_streaming if callback else self._run_interruptible
            result, timed_out, cancelled, stop_outcome = execute(
                argv,
                cwd=cwd,
                stdin=stdin,
                env=process_env,
                timeout=timeout,
                process_options=process_options,
                stage=stage,
                replica=replica,
                checkpoint_paths=checkpoint_paths,
                **({'on_output': callback} if callback else {}),
            )

        # The command may have replaced an expected path even if it later
        # reports failure.  No earlier digest for that path may survive.
        self.bounded_fingerprint_registry.invalidate(expected_paths)
        invalidate_current_exact(expected_paths)

        record = {
            "timestamp_utc": stamp,
            "cwd": str(cwd),
            "command": list(argv),
            "stdin": stdin,
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "output_complete": result.output_complete,
            "output_incomplete_reason": result.output_incomplete_reason,
            "diagnostics": [] if result.output_complete else ["COMMAND_OUTPUT_INCOMPLETE"],
            "timed_out": timed_out,
            "cancelled": cancelled,
            "stop_state": stop_outcome.state if stop_outcome else None,
            "resumed": False,
            "timeout_seconds": timeout,
            "environment_overrides": environment_overrides,
        }
        try:
            self._append_command_record(record)
        except Exception as exc:
            if cancelled and stop_outcome is not None:
                process_record = self._runtime_records[int(stop_outcome.pid or 0)]
                self._raise_stop_failure(
                    process_record, stop_outcome, exc, request=None, cwd=cwd,
                    stdout=result.stdout, stderr=result.stderr,
                    output_complete=result.output_complete,
                    output_incomplete_reason=result.output_incomplete_reason,
                )
            raise

        combined = f"{result.stdout}\n{result.stderr}"
        # A command which observed changing sources must never leave a trusted
        # numerical marker for a later retry, even if publication is aborted.
        verify_analysis_inputs()
        if cancelled:
            request = self._matching_stop_request(cwd) or {}
            reason = str(request.get("reason") or "用户请求停止")
            state = (
                self._aggregate_state(stop_outcome.state)
                if stop_outcome is not None else "STOP_REQUESTED"
            )
            if state == "SAFE_STOP_TIMEOUT" and allow_failure:
                return result
            if state == "SIGNAL_FAILED" and allow_failure:
                return result
            raise WorkflowCancelled(self._cancel_message(state, reason))
        if timed_out and not allow_failure:
            tail = combined[-4000:].strip()
            detail = f"\n{tail}" if tail else ""
            raise CommandExecutionError(
                f"命令在 {float(timeout or 0):g} 秒后超时，已停止：{display}{detail}"
            )
        if timed_out:
            return result
        if not result.output_complete and not allow_failure:
            raise CommandExecutionError(
                f"COMMAND_OUTPUT_INCOMPLETE ({result.output_incomplete_reason}): {display}"
            )
        fatal_tokens = ("Fatal error", "Particle coordinate is nan")
        if (result.returncode != 0 or any(t in combined for t in fatal_tokens)) and not allow_failure:
            tail = combined[-4000:].strip()
            raise CommandExecutionError(
                f"Command failed (exit {result.returncode}): {display}\n{tail}"
            )

        if not self.dry_run:
            missing_outputs = [
                str(Path(p))
                for p in expected_paths
                if not Path(p).is_file() or Path(p).stat().st_size == 0
            ]
            if missing_outputs and not allow_failure:
                raise ValidationError(
                    "Command completed but expected output is absent/empty: "
                    + ", ".join(missing_outputs)
                )
        if (
            self.resume
            and checkpoint_path is not None
            and checkpoint_identity is not None
            and self._has_execution_evidence(checkpoint_identity)
            and expected_paths
            and not self.dry_run
            and result.returncode == 0
            and result.output_complete
        ):
            self._write_json_atomic(checkpoint_path, {
                "schema_version": 2,
                "completed_utc": datetime.now(timezone.utc).isoformat(),
                "identity": checkpoint_identity,
                "output_fingerprints": self._output_identity(expected_paths),
                "stdout": result.stdout,
                "stderr": result.stderr,
            })
        return result
