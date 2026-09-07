"""Logged, validated subprocess execution."""

from __future__ import annotations

import json
import codecs
import queue
import hashlib
import logging
import os
import shlex
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional, Sequence

from .checkpoint import _same_output_content, output_fingerprints
from .control import read_stop_request
from .errors import CommandExecutionError, ValidationError, WorkflowCancelled
from version import __version__

# Set only inside an explicitly requested console workflow process. Shared
# across its production threads; ordinary GUI and CLI callers stay unchanged.
CONSOLE_OUTPUT: Callable[[str, str], None] | None = None


@dataclass(frozen=True)
class CommandResult:
    """Serializable result of an external command."""

    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    cwd: Path


class CommandRunner:
    """Run commands without a shell and preserve a complete audit trail."""

    def __init__(
        self,
        log_dir: Path,
        dry_run: bool = False,
        *,
        stop_file: Path | None = None,
        resume: bool = False,
        checkpoint_dir: Path | None = None,
    ) -> None:
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.command_log = self.log_dir / "commands.log"
        self.dry_run = dry_run
        self.stop_file = Path(stop_file) if stop_file is not None else None
        self.resume = bool(resume)
        self.command_checkpoints = (
            Path(checkpoint_dir)
            if checkpoint_dir is not None
            else self.log_dir / "command_checkpoints"
        )
        if self.resume:
            self.command_checkpoints.mkdir(parents=True, exist_ok=True)
        self.logger = logging.getLogger("autogmx.commands")
        self._command_log_lock = threading.Lock()

    @staticmethod
    def _display(command: Sequence[str]) -> str:
        return " ".join(shlex.quote(str(item)) for item in command)

    def raise_if_cancelled(self) -> None:
        request = read_stop_request(self.stop_file)
        if request is None:
            return
        reason = str(request.get("reason") or "用户请求停止")
        raise WorkflowCancelled(
            f"任务已按请求安全停止：{reason}。已完成输出和 GROMACS 检查点均已保留，可从断点继续。"
        )

    @staticmethod
    def _input_identity(paths: Sequence[Path]) -> list[dict[str, object]]:
        # Reuse the bounded full/sample hash strategy used by workflow
        # checkpoints.  Size+mtime alone can incorrectly reuse a result after
        # a same-size file replacement with a preserved timestamp.
        return output_fingerprints(
            [Path(raw).expanduser().resolve() for raw in paths]
        )

    @staticmethod
    def _executable_identity(argv0: str) -> dict[str, object]:
        candidate = Path(argv0).expanduser()
        if not candidate.is_file():
            located = shutil.which(argv0)
            candidate = Path(located) if located else candidate
        records = output_fingerprints([candidate])
        return records[0] if records else {"path": str(candidate), "missing": True}

    def _command_checkpoint(
        self,
        argv: Sequence[str],
        cwd: Path,
        stdin: str | None,
        required_inputs: Sequence[Path],
        expected_outputs: Sequence[Path],
    ) -> tuple[Path, dict[str, object]]:
        identity: dict[str, object] = {
            "schema_version": 2,
            "autogmx_version": __version__,
            "command": list(argv),
            "executable": self._executable_identity(str(argv[0])),
            "cwd": str(cwd.resolve()),
            "stdin": stdin,
            "inputs": self._input_identity(required_inputs),
            "outputs": [str(Path(path).expanduser().resolve()) for path in expected_outputs],
        }
        encoded = json.dumps(
            identity, sort_keys=True, ensure_ascii=False,
        ).encode("utf-8")
        key = hashlib.sha256(encoded).hexdigest()
        return self.command_checkpoints / f"{key}.json", identity

    @staticmethod
    def _portable_command_identity(value: object) -> object:
        """Drop timestamps/app version while retaining command, paths and hashes."""
        if isinstance(value, dict):
            return {
                key: CommandRunner._portable_command_identity(item)
                for key, item in value.items()
                if key not in {"autogmx_version", "mtime_ns"}
            }
        if isinstance(value, list):
            return [CommandRunner._portable_command_identity(item) for item in value]
        return value

    def _reusable_command_checkpoint(
        self,
        checkpoint_path: Path,
        checkpoint_identity: Mapping[str, object],
        expected_paths: Sequence[Path],
        *,
        migrate: bool,
    ) -> bool:
        """Validate exact or older-version command evidence and migrate it."""
        if not self.resume or not expected_paths:
            return False
        candidates = [checkpoint_path]
        if migrate:
            candidates.extend(
                path for path in self.command_checkpoints.glob("*.json")
                if path != checkpoint_path
            )
        current_outputs = output_fingerprints(expected_paths)
        if any(
            item.get("missing") or int(item.get("size", 0)) <= 0
            for item in current_outputs
        ):
            return False
        portable_current = self._portable_command_identity(checkpoint_identity)
        for candidate in candidates:
            if not candidate.is_file():
                continue
            try:
                checkpoint = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if self._portable_command_identity(checkpoint.get("identity")) != portable_current:
                continue
            recorded = checkpoint.get("output_fingerprints")
            if recorded != current_outputs and not _same_output_content(recorded, current_outputs):
                continue
            if candidate != checkpoint_path or checkpoint.get("identity") != checkpoint_identity:
                self._write_json_atomic(checkpoint_path, {
                    "schema_version": 1,
                    "completed_utc": datetime.now(timezone.utc).isoformat(),
                    "identity": dict(checkpoint_identity),
                    "output_fingerprints": current_outputs,
                    "migrated_from": str(candidate),
                })
            return True
        return False

    def can_resume(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        stdin: str | None = None,
        required_inputs: Iterable[Path] = (),
        expected_outputs: Iterable[Path] = (),
    ) -> bool:
        """Return whether verified command evidence can reuse current outputs."""
        required = [Path(path) for path in required_inputs]
        expected = [Path(path) for path in expected_outputs]
        if any(not path.is_file() for path in required):
            return False
        path, identity = self._command_checkpoint(
            tuple(str(item) for item in command), Path(cwd), stdin, required, expected,
        )
        return self._reusable_command_checkpoint(
            path, identity, expected, migrate=True,
        )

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
            with self.command_log.open("a", encoding="utf-8") as handle:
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
    ) -> None:
        """Ask the command to stop; GROMACS handles interrupt by writing a checkpoint."""
        if process.poll() is not None:
            return
        try:
            if os.name == "nt" and hasattr(signal, "CTRL_BREAK_EVENT"):
                process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                process.send_signal(signal.SIGINT)
        except (OSError, ValueError):
            if not allow_force:
                return
            try:
                process.terminate()
            except OSError:
                return
        if not allow_force:
            return
        grace = 30.0 if mdrun else 8.0
        try:
            process.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            try:
                process.terminate()
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass

    def _run_interruptible(
        self,
        argv: tuple[str, ...],
        *,
        cwd: Path,
        stdin: str | None,
        env: Mapping[str, str],
        timeout: float | None,
        process_options: Mapping[str, object],
    ) -> tuple[CommandResult, bool, bool]:
        """Return ``(result, timed_out, cancelled)`` while polling stop requests."""
        try:
            process = subprocess.Popen(
                argv,
                cwd=str(cwd),
                stdin=subprocess.PIPE if stdin is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=dict(env),
                **process_options,
            )
        except FileNotFoundError as exc:
            raise CommandExecutionError(
                f"Executable not found: {argv[0]}. Check installation and PATH."
            ) from exc

        deadline = time.monotonic() + float(timeout) if timeout is not None else None
        input_payload = stdin
        while True:
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            wait_slice = 0.4 if remaining is None else min(0.4, remaining)
            if deadline is not None and remaining <= 0:
                self._request_process_stop(process, mdrun=False)
                stdout, stderr = process.communicate()
                return CommandResult(argv, 124, stdout or "", stderr or "", cwd), True, False
            try:
                stdout, stderr = process.communicate(
                    input=input_payload,
                    timeout=wait_slice,
                )
                return (
                    CommandResult(
                        argv, int(process.returncode or 0), stdout or "", stderr or "", cwd,
                    ),
                    False,
                    False,
                )
            except subprocess.TimeoutExpired:
                input_payload = None
                stop_request = read_stop_request(self.stop_file)
                if stop_request is not None:
                    is_mdrun = "mdrun" in {Path(item).name.lower() for item in argv} or (
                        len(argv) > 1 and argv[1].lower() == "mdrun"
                    )
                    if stop_request.get("confirm_force") is True:
                        self._request_process_stop(process, mdrun=is_mdrun, allow_force=False)
                    else:
                        self._request_process_stop(process, mdrun=is_mdrun)
                    stdout, stderr = process.communicate()
                    return (
                        CommandResult(
                            argv, 130, stdout or "", stderr or "", cwd,
                        ),
                        False,
                        True,
                    )

    def _run_streaming(
        self, argv, *, cwd, stdin, env, timeout, process_options, on_output,
    ):
        """Drain both binary pipes concurrently, preserving complete audit text."""
        try:
            process = subprocess.Popen(argv, cwd=str(cwd), env=dict(env),
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **process_options)
        except FileNotFoundError as exc:
            raise CommandExecutionError(f'Executable not found: {argv[0]}') from exc
        messages = queue.Queue(maxsize=128)
        def reader(name, pipe):
            decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
            try:
                while chunk := pipe.read1(8192):
                    text = decoder.decode(chunk)
                    if text:
                        messages.put((name, text))
                final = decoder.decode(b'', final=True)
                if final:
                    messages.put((name, final))
            finally:
                pipe.close()
                messages.put((name, None))
        readers = [threading.Thread(target=reader, args=(name, pipe), daemon=True)
                   for name, pipe in [('stdout', process.stdout), ('stderr', process.stderr)]]
        for thread in readers:
            thread.start()
        writer = None
        if stdin is not None:
            def write_input():
                try:
                    process.stdin.write(stdin.encode('utf-8'))
                    process.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass
                finally:
                    process.stdin.close()
            writer = threading.Thread(target=write_input, daemon=True)
            writer.start()
        collected = {'stdout': [], 'stderr': []}
        closed = 0
        started = time.monotonic()
        timed_out = cancelled = False
        stop_thread = None
        callback_error = None
        while closed < 2 or process.poll() is None:
            try:
                name, text = messages.get(timeout=.05)
                if text is None:
                    closed += 1
                else:
                    collected[name].append(text)
                    if callback_error is None:
                        try:
                            on_output(name, text)
                        except Exception as exc:
                            callback_error = exc
            except queue.Empty:
                pass
            if stop_thread is None and process.poll() is None:
                request = read_stop_request(self.stop_file)
                timed_out = timeout is not None and time.monotonic() - started >= timeout
                cancelled = request is not None
                if timed_out or cancelled or callback_error is not None:
                    # Keep draining while the existing stop handler waits for
                    # shutdown, otherwise a full stderr pipe can deadlock it.
                    stop_thread = threading.Thread(target=self._request_process_stop,
                        args=(process,), kwargs={'mdrun': 'mdrun' in argv,
                        'allow_force': not (request or {}).get('confirm_force', False)}, daemon=True)
                    stop_thread.start()
        for thread in readers:
            thread.join()
        if writer:
            writer.join()
        if stop_thread:
            stop_thread.join()
        if callback_error:
            raise CommandExecutionError(f'控制台输出失败：{callback_error}') from callback_error
        code = 130 if cancelled else 124 if timed_out else process.returncode
        return CommandResult(argv, code,
            ''.join(collected['stdout']).replace('\r\n', '\n').replace('\r', '\n'),
            ''.join(collected['stderr']).replace('\r\n', '\n').replace('\r', '\n'), cwd), timed_out, cancelled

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
    ) -> CommandResult:
        """Execute one command, checking its inputs, status and outputs."""
        cwd = Path(cwd)
        cwd.mkdir(parents=True, exist_ok=True)
        required_paths = [Path(path) for path in required_inputs]
        expected_paths = [Path(path) for path in expected_outputs]
        missing = [str(path) for path in required_paths if not path.is_file()]
        if missing:
            raise ValidationError("Missing command input file(s): " + ", ".join(missing))

        argv = tuple(str(item) for item in command)
        display = self._display(argv)
        stamp = datetime.now(timezone.utc).isoformat()
        environment_overrides = self._audited_environment_overrides(env)
        self.logger.info("RUN cwd=%s command=%s", cwd, display)
        self.raise_if_cancelled()

        checkpoint_path: Path | None = None
        checkpoint_identity: dict[str, object] | None = None
        if self.resume and expected_paths:
            checkpoint_path, checkpoint_identity = self._command_checkpoint(
                argv, cwd, stdin, required_paths, expected_paths,
            )
            if self._reusable_command_checkpoint(
                checkpoint_path, checkpoint_identity, expected_paths, migrate=True,
            ):
                try:
                    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
                except (OSError, ValueError, json.JSONDecodeError):
                    checkpoint = {}
                current_outputs = output_fingerprints(expected_paths)
                if (
                    checkpoint.get("identity") == checkpoint_identity
                    and checkpoint.get("output_fingerprints") == current_outputs
                    and all(
                        not item.get("missing") and int(item.get("size", 0)) > 0
                        for item in current_outputs
                    )
                ):
                    result = CommandResult(
                        argv, 0, "[AutoGMX] 已从命令断点复用已验证输出。", "", cwd,
                    )
                    record = {
                        "timestamp_utc": stamp,
                        "cwd": str(cwd),
                        "command": list(argv),
                        "stdin": stdin,
                        "returncode": 0,
                        "stdout": result.stdout,
                        "stderr": "",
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
        if self.dry_run:
            result = CommandResult(argv, 0, "[dry-run]", "", cwd)
        else:
            process_env = os.environ.copy()
            if env:
                process_env.update({str(k): str(v) for k, v in env.items()})
            process_options: dict[str, object] = {}
            if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
                # The GUI already captures stdout/stderr into its log panel.
                # Stoppable tasks need a real (hidden) console/process group so
                # CTRL_BREAK reaches native GROMACS and lets it write a fresh
                # checkpoint. Non-stoppable helpers use CREATE_NO_WINDOW.
                if (
                    self.stop_file is not None
                    and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP")
                    and hasattr(subprocess, "CREATE_NEW_CONSOLE")
                ):
                    process_options["creationflags"] = (
                        subprocess.CREATE_NEW_PROCESS_GROUP
                        | subprocess.CREATE_NEW_CONSOLE
                    )
                    startup = subprocess.STARTUPINFO()
                    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    startup.wShowWindow = subprocess.SW_HIDE
                    process_options["startupinfo"] = startup
                else:
                    process_options["creationflags"] = subprocess.CREATE_NO_WINDOW
            callback = on_output or CONSOLE_OUTPUT
            execute = self._run_streaming if callback else self._run_interruptible
            result, timed_out, cancelled = execute(
                argv,
                cwd=cwd,
                stdin=stdin,
                env=process_env,
                timeout=timeout,
                process_options=process_options,
                **({'on_output': callback} if callback else {}),
            )

        record = {
            "timestamp_utc": stamp,
            "cwd": str(cwd),
            "command": list(argv),
            "stdin": stdin,
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": timed_out,
            "cancelled": cancelled,
            "resumed": False,
            "timeout_seconds": timeout,
            "environment_overrides": environment_overrides,
        }
        self._append_command_record(record)

        combined = f"{result.stdout}\n{result.stderr}"
        if cancelled:
            request = read_stop_request(self.stop_file) or {}
            reason = str(request.get("reason") or "用户请求停止")
            raise WorkflowCancelled(
                f"任务已安全停止：{reason}。GROMACS 已收到中断请求；已有 .cpt、"
                "轨迹和分析输出均保留，可从断点继续。"
            )
        if timed_out and not allow_failure:
            tail = combined[-4000:].strip()
            detail = f"\n{tail}" if tail else ""
            raise CommandExecutionError(
                f"命令在 {float(timeout or 0):g} 秒后超时，已停止：{display}{detail}"
            )
        if timed_out:
            return result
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
            and expected_paths
            and not self.dry_run
            and result.returncode == 0
        ):
            self._write_json_atomic(checkpoint_path, {
                "schema_version": 1,
                "completed_utc": datetime.now(timezone.utc).isoformat(),
                "identity": checkpoint_identity,
                "output_fingerprints": output_fingerprints(expected_paths),
            })
        return result
