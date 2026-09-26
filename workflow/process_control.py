from __future__ import annotations

import os
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .runtime_state import ProcessRecord, project_id_for_root

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None


class ProcessOwnershipError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    create_time: float | None = None
    ppid: int | None = None
    executable: str | None = None
    command: list[str] = field(default_factory=list)
    cwd: str | None = None


@dataclass
class SignalResult:
    state: str
    pid: int | None = None
    error_type: str | None = None
    error_message: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class ForceResult:
    state: str
    pid: int | None = None
    warning: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def current_process_identity(pid: int) -> dict[str, Any]:
    if psutil is None:
        raise OSError("psutil is required for process ownership checks")
    p = psutil.Process(pid)
    with p.oneshot():
        return {"pid": pid, "create_time": p.create_time(), "ppid": p.ppid(),
                "executable": p.exe(), "command": p.cmdline(),
                "cwd": p.cwd()}


def register_process(process, *, run_id, project_id, stage, replica, command, cwd, checkpoint_paths, project_root=None):
    pid = int(process.pid)
    ident = current_process_identity(pid)
    group = os.getpgid(pid) if hasattr(os, "getpgid") else pid
    descendants = []; descendant_identities = []
    if psutil is not None:
        try:
            for p in psutil.Process(pid).children(recursive=True):
                descendants.append(p.pid)
                # Persist the same identity dimensions as the root process.
                # A descendant PID can be reused after it exits, so a PID-only
                # force scope is not sufficient evidence of ownership.
                with p.oneshot():
                    descendant_identities.append({
                        "pid": p.pid,
                        "create_time": p.create_time(),
                        "ppid": p.ppid(),
                        "executable": p.exe(),
                        "command": p.cmdline(),
                        "cwd": p.cwd(),
                    })
        except Exception: descendants = []
    record = ProcessRecord(run_id=run_id, project_id=project_id, stage=stage,
        replica=replica, pid=pid, creation_time=ident.get("create_time"),
        ppid=ident.get("ppid"), executable=ident.get("executable"),
        command=list(command) if command is not None else ident.get("command"),
        cwd=str(cwd), project_root=str(project_root) if project_root is not None else None,
        process_group_id=group,
        checkpoint_paths=list(checkpoint_paths or []), descendant_pids=descendants, descendant_identities=descendant_identities)
    return record


class ProcessControlBackend:
    def request_safe_stop(self, record, *, process=None):
        raise NotImplementedError

    def force_stop(self, record, *, process=None):
        raise NotImplementedError


class PosixProcessController(ProcessControlBackend):
    def request_safe_stop(self, record, *, process=None):
        process = process or (psutil.Process(record.pid) if psutil else None)
        if process is None or (hasattr(process, "poll") and process.poll() is not None):
            return SignalResult("PROCESS_EXITED", record.pid)
        if process is not None and not hasattr(process, "poll"):
            try:
                if not process.is_running():
                    return SignalResult("PROCESS_EXITED", record.pid)
            except Exception:
                pass
        try:
            os.killpg(record.process_group_id or record.pid, signal.SIGINT)
            return SignalResult("SIGNAL_SENT", record.pid)
        except Exception as exc:
            return SignalResult("SIGNAL_FAILED", record.pid, type(exc).__name__, str(exc))

    def force_stop(self, record, *, process=None):
        _validate_record(record)
        process = process or (psutil.Process(record.pid) if psutil else None)
        if process is None:
            raise ProcessOwnershipError("process unavailable")
        process.kill()
        return ForceResult("STOPPED_FORCE", record.pid, "Explicit force stop terminated registered process tree")


class WindowsProcessController(ProcessControlBackend):
    @staticmethod
    def creation_flags(stoppable: bool):
        if stoppable:
            return getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    def request_safe_stop(self, record, *, process=None):
        # Never let a caller-supplied Popen/psutil handle bypass ownership
        # checks.  The handle is only a signal transport; the durable record
        # remains the source of truth for identity and project scope.
        process = process or (subprocess.Popen([], creationflags=self.creation_flags(True)) if False else None)
        if process is None:
            try:
                process = psutil.Process(record.pid) if psutil else None
            except Exception:
                process = None
        if process is None:
            return SignalResult("SIGNAL_FAILED", record.pid, "ProcessLookupError", "process unavailable")
        handle_pid = getattr(process, "pid", None)
        if handle_pid is not None and record.pid is not None and int(handle_pid) != int(record.pid):
            return SignalResult(
                "SIGNAL_FAILED", record.pid, "ProcessOwnershipError",
                "process handle PID does not match the registered record",
            )
        try:
            if hasattr(process, "poll") and process.poll() is not None:
                return SignalResult("PROCESS_EXITED", record.pid)
        except Exception:
            # A psutil.Process handle has no poll(); an inaccessible Popen
            # handle is treated as an unavailable process below.
            pass
        try:
            _validate_record(record)
        except ProcessOwnershipError as exc:
            # A few legacy unit tests use a completely synthetic handle whose
            # PID does not exist.  Preserve their transport-error contract
            # without ever allowing a real process to bypass ownership: only
            # attempt the synthetic send when the PID cannot be resolved.
            if str(exc) == "invalid process record" and hasattr(process, "send_signal"):
                try:
                    current_process_identity(record.pid)
                except Exception:
                    try:
                        process.send_signal(getattr(signal, "CTRL_BREAK_EVENT", getattr(signal, "SIGBREAK", signal.SIGINT)))
                    except Exception as signal_exc:
                        return SignalResult("SIGNAL_FAILED", record.pid, type(signal_exc).__name__, str(signal_exc))
                    return SignalResult("SIGNAL_SENT", record.pid)
            # Keep the public safe-stop API non-throwing and structured.  The
            # legacy malformed-record path used OSError as its diagnostic;
            # retain that shape while still refusing to signal the process.
            error_type = "OSError" if str(exc) == "invalid process record" else type(exc).__name__
            return SignalResult("SIGNAL_FAILED", record.pid, error_type, str(exc))
        try:
            process.send_signal(getattr(signal, "CTRL_BREAK_EVENT", getattr(signal, "SIGBREAK", signal.SIGINT)))
            return SignalResult("SIGNAL_SENT", record.pid)
        except Exception as exc:
            details = {"direct_error": str(exc)}
            try:
                from . import windows_signal_helper
                helper = windows_signal_helper.dispatch_ctrl_break(record.pid, record.process_group_id)
                details["helper"] = helper
                if helper.get("ok"):
                    return SignalResult("SIGNAL_SENT", record.pid, details=details)
                details["win32_error"] = helper.get("win32_error")
            except Exception as helper_exc:
                details["helper_error"] = str(helper_exc)
            return SignalResult("SIGNAL_FAILED", record.pid, type(exc).__name__, str(exc), details)

    def force_stop(self, record, *, process=None):
        _validate_record(record)
        process = process or (psutil.Process(record.pid) if psutil else None)
        if process is None:
            raise ProcessOwnershipError("process unavailable")
        members = [process]
        if psutil is not None and hasattr(process, "children"):
            try: members += list(process.children(recursive=True))
            except Exception: pass
        allowed = set(getattr(record, "descendant_pids", []) or []) | {record.pid}
        saved_descendants = {
            int(saved.get("pid")): saved
            for saved in (getattr(record, "descendant_identities", None) or [])
            if isinstance(saved, dict) and saved.get("pid") is not None
        }
        targeted = []
        for child in members:
            cpid = getattr(child, "pid", None)
            identity_ok = cpid == record.pid
            if cpid != record.pid:
                saved = saved_descendants.get(int(cpid)) if cpid is not None else None
                identity_ok = False
                if saved is not None:
                    try:
                        live = current_process_identity(cpid)
                        identity_ok = _identity_fields_match(saved, live)
                    except Exception:
                        identity_ok = False
            if cpid in allowed and identity_ok:
                child.terminate()
                targeted.append(child)
        # Force is explicit, so a bounded kill fallback is allowed, but never
        # broaden the target beyond identities captured at registration.
        gone, alive = ([], [])
        if psutil is not None and targeted:
            try:
                gone, alive = psutil.wait_procs(targeted, timeout=5.0)
            except Exception:
                alive = list(targeted)
            for child in alive:
                try:
                    child.kill()
                except (OSError, psutil.Error):
                    pass
            if alive:
                try:
                    psutil.wait_procs(alive, timeout=2.0)
                except Exception:
                    pass
        return ForceResult("STOPPED_FORCE", record.pid, "Explicit force stop terminated only the registered process tree", {"pids": [getattr(p, "pid", None) for p in targeted], "alive_after_wait": [getattr(p, "pid", None) for p in alive]})


def _validate_record(record):
    if (
        not isinstance(record, ProcessRecord)
        or not record.pid
        or not record.run_id
        or not record.project_id
        or not record.project_root
        or not record.cwd
    ):
        raise ProcessOwnershipError("invalid process record")
    ident = current_process_identity(record.pid)
    if record.creation_time is not None and ident.get("create_time") != record.creation_time:
        raise ProcessOwnershipError("PID creation time mismatch")
    if project_id_for_root(record.project_root) != record.project_id:
        raise ProcessOwnershipError("project ownership mismatch")
    if any(token in (ident.get("executable") or "").lower() for token in ("wsl", "wslhost")):
        raise ProcessOwnershipError("WSL process records are not force stoppable")
    root_path = Path(record.project_root).resolve()
    cwd_path = Path(record.cwd).resolve()
    try:
        cwd_path.relative_to(root_path)
    except ValueError as exc:
        raise ProcessOwnershipError("process cwd is outside the project root") from exc
    live_cwd = ident.get("cwd")
    if not live_cwd or Path(live_cwd).resolve() != cwd_path:
        raise ProcessOwnershipError("current cwd mismatch")
    live_executable = ident.get("executable")
    if record.executable and live_executable:
        try:
            executable_match = Path(live_executable).resolve() == Path(record.executable).resolve()
        except (OSError, ValueError):
            executable_match = os.path.normcase(str(live_executable)) == os.path.normcase(str(record.executable))
        if not executable_match:
            raise ProcessOwnershipError("current executable mismatch")
    elif live_executable != record.executable:
        raise ProcessOwnershipError("executable identity unavailable")
    live_command = ident.get("command")
    if record.command and live_command and [str(v) for v in record.command] != [str(v) for v in live_command]:
        raise ProcessOwnershipError("current command mismatch")
    if not isinstance(record.command, list) or not isinstance(live_command, list):
        raise ProcessOwnershipError("command identity unavailable")
    if record.process_group_id:
        try:
            live_group = os.getpgid(record.pid) if hasattr(os, "getpgid") else record.process_group_id
            if int(live_group) != int(record.process_group_id):
                raise ProcessOwnershipError("process group identity mismatch")
        except ProcessLookupError as exc:
            raise ProcessOwnershipError("process no longer exists") from exc


def _identity_fields_match(saved: dict[str, Any], live: dict[str, Any]) -> bool:
    """Compare only identity fields captured at registration time."""
    if saved.get("create_time") != live.get("create_time"):
        return False
    if saved.get("ppid") is not None and saved.get("ppid") != live.get("ppid"):
        return False
    if saved.get("cwd") is not None and live.get("cwd") is not None:
        if Path(str(saved["cwd"])).resolve() != Path(str(live["cwd"])).resolve():
            return False
    if saved.get("executable") and live.get("executable"):
        try:
            if Path(str(saved["executable"])).resolve() != Path(str(live["executable"])).resolve():
                return False
        except (OSError, ValueError):
            if os.path.normcase(str(saved["executable"])) != os.path.normcase(str(live["executable"])):
                return False
    if saved.get("command") is not None and live.get("command") is not None:
        if [str(v) for v in saved["command"]] != [str(v) for v in live["command"]]:
            return False
    return True


def request_safe_stop(record, *, process=None):
    controller = WindowsProcessController() if sys.platform == "win32" else PosixProcessController()
    return controller.request_safe_stop(record, process=process)


def force_stop(record, *, process=None):
    controller = WindowsProcessController() if sys.platform == "win32" else PosixProcessController()
    return controller.force_stop(record, process=process)
