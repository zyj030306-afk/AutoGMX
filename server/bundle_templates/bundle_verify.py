#!/usr/bin/env python3
"""Small target-side verifier for a thin AutoGMX execution bundle."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import signal
import shutil
import socket
import subprocess
import sys
import threading
import uuid
from itertools import islice
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
WINDOWS_ABSOLUTE = re.compile(r"^[A-Za-z]:[\\/]")
UNC = re.compile(r"^(?:\\\\|//)")
_SECRET_KEY_NAMES = frozenset({
    "password", "passwd", "pwd", "passcode", "token", "secret", "cookie",
    "apikey", "accesstoken", "accesskey", "clientsecret", "privatekey",
    "authorization", "credential", "credentials", "connectionstring",
    "session", "sessionid", "sessioncookie",
})
SECRET_VALUE = re.compile(
    r"(?:\b(?:Bearer|Basic)\s+[A-Za-z0-9+/_.=-]+|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?:[A-Za-z][A-Za-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@|"
    r"(?:password|passwd|pwd|token|secret|api[-_]?key|client[-_]?secret|authorization|"
    r"private[-_]?key|credentials?|cookies?|session(?:id|cookie)?|connection[-_]?string)\s*[:=]|"
    r"(?:jdbc:|odbc:|driver=|server=)[^\r\n]*(?:pwd|password|user\s*id|uid|credentials?)\s*=|"
    r"--(?:password|passwd|token|secret|api[-_]?key)(?:=|\s+))",
    re.IGNORECASE,
)
_MAX_PROVENANCE_BYTES = 128 * 1024
_MAX_PROBE_BYTES = 64 * 1024
_MAX_PROBE_DIAGNOSTIC_CHARS = 500
_CAPABILITY_BASE_TEXT = r"[A-Za-z0-9](?:[A-Za-z0-9_.:+-]*[A-Za-z0-9])?"
_DOTTED_VERSION_TEXT = r"[0-9]+(?:\.[0-9]+)*"
_CAPABILITY_NAME = re.compile(
    rf"{_CAPABILITY_BASE_TEXT}(?:>={_DOTTED_VERSION_TEXT})?"
)
_CAPABILITY_FLOOR = re.compile(
    rf"(?P<name>{_CAPABILITY_BASE_TEXT})>=(?P<version>{_DOTTED_VERSION_TEXT})"
)
_RAW_JSON_KEY = re.compile(r'"(?:\\.|[^"\\])*"\s*:')


def _normalized_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _is_secret_key(value: Any) -> bool:
    """Use one decoded-key policy for raw mappings and parsed JSON keys."""

    normalized = _normalized_key(value)
    return any(name in normalized for name in _SECRET_KEY_NAMES)


def _safe_name(value: Any) -> bool:
    return _is_secret_key(value)


def _safe_scalar(value: Any, *, budget: list[int], label: str) -> Any:
    if budget[0] <= 0 or budget[1] <= 0:
        raise RuntimeError("runtime provenance exceeds collection budget")
    budget[0] -= 1
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if not isinstance(value, (str, os.PathLike)):
        raise RuntimeError(f"runtime provenance {label} has an unsupported type")
    text = str(value)
    if len(text) > 2048:
        raise RuntimeError(f"runtime provenance {label} exceeds string limit")
    budget[1] -= len(text.encode("utf-8"))
    if budget[1] < 0:
        raise RuntimeError("runtime provenance exceeds byte budget")
    if SECRET_VALUE.search(text):
        return "[REDACTED]"
    return text


def _allow_mapping(source: Any, fields: tuple[str, ...], *, budget: list[int], label: str) -> dict[str, Any]:
    if not isinstance(source, Mapping):
        raise RuntimeError(f"runtime provenance {label} must be a mapping")
    # Iteration is bounded even for hostile/custom Mapping implementations.
    observed: dict[str, Any] = {}
    for key, value in islice(iter(source.items()), len(fields) + 129):
        name = str(key)
        if name in fields and not _safe_name(name):
            observed[name] = value
    return {name: _safe_scalar(observed.get(name), budget=budget, label=f"{label}.{name}") for name in fields if name in observed}


def _contains_secret_data(value: Any) -> bool:
    """Inspect bounded JSON-compatible data for secret-looking keys/values."""

    pending = [value]
    observed = 0
    while pending:
        observed += 1
        if observed > 4096:
            # Hostile/deep probe JSON is not safe evidence.
            return True
        current = pending.pop()
        if isinstance(current, Mapping):
            for key, item in islice(iter(current.items()), 4097):
                if _is_secret_key(key):
                    return True
                pending.append(item)
        elif isinstance(current, (list, tuple, set)):
            pending.extend(islice(iter(current), 4097))
        elif isinstance(current, str):
            stripped = current.strip()
            if SECRET_VALUE.search(stripped) or _safe_name(stripped):
                return True
    return False


def _secret_bearing_output(output: str) -> bool:
    text = str(output or "")
    if SECRET_VALUE.search(text):
        return True
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        # Probe output may have a warning prefix or be truncated at the hard
        # capture limit. Inspect every complete JSON string immediately before
        # a colon, decode escapes with the JSON parser, and apply the exact
        # same normalized key policy used for parsed mappings.
        for index, match in enumerate(islice(_RAW_JSON_KEY.finditer(text), 4097)):
            if index >= 4096:
                # More keys than the bounded scanner can inspect is not safe
                # evidence. Fail closed instead of ignoring a later secret.
                return True
            token = match.group(0).rsplit(":", 1)[0].rstrip()
            try:
                decoded = json.loads(token)
            except (json.JSONDecodeError, RecursionError):
                continue
            if isinstance(decoded, str) and _is_secret_key(decoded):
                return True
        return False
    return _contains_secret_data(parsed)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def confined_path(
    relative: str | Path, *, expected: str = "file", root: Path | None = None,
) -> Path:
    """Resolve one extracted-bundle path without lexical or symlink escape."""

    bundle_root = Path(root if root is not None else ROOT).resolve(strict=True)
    raw = str(relative)
    normalized = raw.replace("\\", "/")
    parts = normalized.split("/")
    portable = PurePosixPath(normalized)
    windows = PureWindowsPath(raw)
    if (
        not raw or portable.is_absolute() or windows.is_absolute() or windows.drive
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise RuntimeError(f"unsafe bundle-relative path: {relative}")
    try:
        candidate = (bundle_root / Path(*portable.parts)).resolve(strict=True)
        candidate.relative_to(bundle_root)
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError(f"bundle path is missing or escapes root: {relative}") from exc
    if expected == "file" and not candidate.is_file():
        raise RuntimeError(f"bundle path is not a file: {relative}")
    if expected == "directory" and not candidate.is_dir():
        raise RuntimeError(f"bundle path is not a directory: {relative}")
    if expected not in {"file", "directory"}:
        raise RuntimeError(f"unsupported bundle path type: {expected}")
    return candidate


def load_confined_json(relative: str | Path, *, root: Path | None = None) -> dict[str, Any]:
    path = confined_path(relative, root=root)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"JSON top-level value is not a mapping: {relative}")
    return payload


def load_confined_yaml(relative: str | Path, *, root: Path | None = None) -> dict[str, Any]:
    path = confined_path(relative, root=root)
    return _yaml(path)


def _yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except Exception as exc:
        raise RuntimeError("PyYAML is required by the target AutoGMX environment") from exc
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise RuntimeError(f"YAML top-level value is not a mapping: {path}")
    return payload


def _absolute_paths(value: Any, path: tuple[str, ...] = ()) -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            found.extend(_absolute_paths(item, (*path, str(key))))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_absolute_paths(item, (*path, str(index))))
    elif isinstance(value, str) and (WINDOWS_ABSOLUTE.match(value.strip()) or UNC.match(value.strip()) or value.startswith("/")):
        found.append(".".join(path))
    return found


def verify_checksums() -> list[str]:
    failures: list[str] = []
    try:
        checksum_file = confined_path("SHA256SUMS")
    except RuntimeError:
        return ["SHA256SUMS missing"]
    listed: set[str] = set()
    for line in checksum_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, separator, relative = line.partition("  ")
        if not separator or not relative or relative == "SHA256SUMS" or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
            failures.append(line)
            continue
        if relative in listed:
            failures.append(relative + " (duplicate checksum entry)")
            continue
        listed.add(relative)
        try:
            candidate = confined_path(relative)
        except RuntimeError:
            failures.append(relative)
            continue
        if not candidate.is_file():
            failures.append(relative)
            continue
        if _sha256(candidate).lower() != expected.lower():
            failures.append(relative + " (hash mismatch)")
    return failures


def _assign_windows_kill_job(process: subprocess.Popen[Any]) -> int | None:
    """Best-effort kill-on-close Job Object for a Windows probe tree."""

    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
            )]

        class _ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimits),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
        configured = kernel32.SetInformationJobObject(
            job, 9, ctypes.byref(limits), ctypes.sizeof(limits),
        )
        assigned = configured and kernel32.AssignProcessToJobObject(
            job, wintypes.HANDLE(int(process._handle)),  # type: ignore[attr-defined]
        )
        if not assigned:
            kernel32.CloseHandle(job)
            return None
        return int(job)
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def _close_windows_job(handle: int | None) -> None:
    if os.name != "nt" or handle is None:
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(wintypes.HANDLE(handle))
    except (AttributeError, OSError, TypeError, ValueError):
        pass


def _resume_windows_process(process: subprocess.Popen[Any]) -> bool:
    """Resume a probe created suspended only after Job Object containment."""

    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        # ``subprocess.Popen`` closes the primary thread handle before it
        # returns, so ResumeThread is unavailable. NtResumeProcess operates on
        # the retained process handle and resumes every suspended thread.
        ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
        ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
        ntdll.NtResumeProcess.restype = ctypes.c_long
        return ntdll.NtResumeProcess(
            wintypes.HANDLE(int(process._handle)),  # type: ignore[attr-defined]
        ) == 0
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def _abort_suspended_windows_probe(
    process: subprocess.Popen[Any], job: int | None,
) -> tuple[int, str]:
    """Abort before user code runs when Windows containment is unavailable."""

    _close_windows_job(job)
    try:
        process.kill()
    except OSError:
        pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass
    if process.stdout is not None:
        try:
            process.stdout.close()
        except OSError:
            pass
    return 125, "[probe containment unavailable]"


def _close_probe_stdout(process: subprocess.Popen[Any]) -> None:
    """Close the parent side of a probe pipe without waiting indefinitely."""

    if process.stdout is None:
        return
    try:
        raw = getattr(process.stdout, "raw", None)
        (raw if raw is not None else process.stdout).close()
    except (OSError, ValueError):
        pass


def run_probe(
    command: list[str], *, timeout: int = 20, cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[int, str]:
    """Run a read-only probe without ever buffering unbounded process output."""

    probe_env = dict(os.environ if env is None else env)
    # A check/dry-run probe may import the source checkout.  The parent
    # runner's ``sys.dont_write_bytecode`` does not cross an exec boundary,
    # so make the read-only contract explicit for every descendant process.
    probe_env["PYTHONDONTWRITEBYTECODE"] = "1"
    probe_env["PYTHONNOUSERSITE"] = "1"
    popen_options: dict[str, Any] = {}
    if os.name == "nt":
        popen_options["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_SUSPENDED", 0x00000004)
            | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
        )
    else:
        popen_options["start_new_session"] = True
    try:
        process = subprocess.Popen(
            command, cwd=str(cwd or ROOT), env=probe_env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False,
            **popen_options,
        )
    except OSError as exc:
        return 127, str(exc)
    windows_job = _assign_windows_kill_job(process)
    if os.name == "nt":
        if windows_job is None:
            return _abort_suspended_windows_probe(process, None)
        if not _resume_windows_process(process):
            return _abort_suspended_windows_probe(process, windows_job)
    captured = bytearray()
    exceeded = threading.Event()
    termination_lock = threading.Lock()
    terminated = threading.Event()
    cleanup_required = threading.Event()

    def terminate_tree() -> None:
        """Best-effort bounded termination of the probe and its descendants."""

        nonlocal windows_job
        with termination_lock:
            if terminated.is_set():
                return
            terminated.set()
            cleanup_required.set()
            if os.name == "nt":
                _close_windows_job(windows_job)
                windows_job = None
                try:
                    subprocess.run(
                        ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=5, check=False,
                        shell=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
                if process.poll() is None:
                    try:
                        process.kill()
                    except OSError:
                        pass

                return
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                if process.poll() is None:
                    try:
                        process.kill()
                    except OSError:
                        pass

    def process_group_alive() -> bool:
        if os.name == "nt":
            return process.poll() is None
        try:
            os.killpg(process.pid, 0)
        except (ProcessLookupError, PermissionError, OSError):
            return False
        return True

    def drain() -> None:
        assert process.stdout is not None
        try:
            for chunk in iter(lambda: process.stdout.read(8192), b""):
                remaining = _MAX_PROBE_BYTES - len(captured)
                if remaining > 0:
                    captured.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    exceeded.set()
                    terminate_tree()
                    break
        except (OSError, ValueError):
            # The parent closes its pipe after bounded cleanup if a descendant
            # still inherited the writer. The cleanup latch keeps this path
            # fail-closed even when the forced close releases the reader.
            pass

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    try:
        return_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        terminate_tree()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        reader.join(timeout=2)
        if reader.is_alive():
            _close_probe_stdout(process)
            reader.join(timeout=2)
        output = captured.decode("utf-8", errors="replace").strip()
        if _secret_bearing_output(output):
            output = "[REDACTED: secret-bearing probe output]"
        if reader.is_alive() or process.poll() is None:
            return 125, output + "\n[probe termination incomplete]"
        return 124, output + "\n[probe timed out]"
    reader.join(timeout=2)
    if reader.is_alive():
        terminate_tree()
        reader.join(timeout=2)
        if reader.is_alive():
            _close_probe_stdout(process)
            reader.join(timeout=2)
    output = captured.decode("utf-8", errors="replace").strip()
    if reader.is_alive():
        if _secret_bearing_output(output):
            output = "[REDACTED: secret-bearing probe output]"
        return 125, output + "\n[probe output incomplete]"
    if exceeded.is_set():
        if _secret_bearing_output(output):
            output = "[REDACTED: secret-bearing probe output]"
        return 125, output + "\n[probe output limit exceeded]"
    if cleanup_required.is_set():
        if _secret_bearing_output(output):
            output = "[REDACTED: secret-bearing probe output]"
        suffix = "[probe cleanup required]"
        if process_group_alive():
            suffix += "\n[probe process group still exists]"
        return 125, output + "\n" + suffix
    if _secret_bearing_output(output):
        _close_windows_job(windows_job)
        return 126, "[REDACTED: secret-bearing probe output]"
    _close_windows_job(windows_job)
    return return_code, output


def _run(command: list[str], *, timeout: int = 20) -> tuple[int, str]:
    return run_probe(command, timeout=timeout)


def probe_diagnostic(output: str) -> str:
    text = str(output or "").strip()
    if not text:
        return "no output"
    if _secret_bearing_output(text) or text.startswith("[REDACTED:"):
        return "[REDACTED]"
    return text[-_MAX_PROBE_DIAGNOSTIC_CHARS:]


def _valid_gromacs_version_output(output: str) -> bool:
    """Recognize the bounded semantic minimum of real ``gmx --version``."""

    text = str(output or "")
    return bool(
        re.search(r"(?i)\bGROMACS\b", text)
        and re.search(r"(?<![A-Za-z0-9])\d+(?:\.\d+)+(?![A-Za-z0-9])", text)
    )


def _valid_mcpb_help_output(output: str) -> bool:
    """Require recognizable argparse-style MCPB help, not exit status alone."""

    text = str(output or "")
    return bool(
        re.search(r"(?i)\bMCPB(?:\.py)?\b", text)
        and re.search(r"(?im)^\s*usage\s*:", text)
    )


def detect_python(profile: Mapping[str, Any]) -> tuple[str | None, dict[str, Any]]:
    configured = profile.get("python", {}) if isinstance(profile.get("python"), Mapping) else {}
    requested = str(configured.get("executable") or "auto")
    candidates = [requested] if requested != "auto" else [os.environ.get("AUTOGMX_PYTHON", ""), "python3", "python"]
    errors: list[str] = []
    for candidate in candidates:
        if not candidate:
            continue
        executable = shutil.which(candidate) or candidate
        executable_path = Path(executable)
        if executable_path.exists() and not executable_path.is_file():
            errors.append(f"{executable}: not an executable file")
            continue
        code, output = _run([executable, "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"])
        if code == 0:
            try:
                major, minor = (int(part) for part in output.split(".", 1))
            except ValueError:
                continue
            if (major, minor) >= (3, 10):
                return executable, {"version": output}
            return None, {"detected": output, "required": ">=3.10"}
        errors.append(f"{executable}: {probe_diagnostic(output)}")
    return None, {"detected": None, "required": ">=3.10", "errors": errors}


def detect_gromacs(profile: Mapping[str, Any]) -> tuple[str | None, dict[str, Any]]:
    configured = profile.get("gromacs", {}) if isinstance(profile.get("gromacs"), Mapping) else {}
    requested = str(configured.get("executable") or "auto")
    candidates = [requested] if requested != "auto" else [os.environ.get("AUTOGMX_GMX", ""), "gmx", "gmx_mpi", "gmx_d"]
    errors: list[str] = []
    for candidate in candidates:
        if not candidate:
            continue
        executable = shutil.which(candidate) or candidate
        code, output = _run([executable, "--version"])
        if code == 0 and _valid_gromacs_version_output(output):
            return executable, {"version_output": output}
        diagnostic = (
            "malformed GROMACS --version output"
            if code == 0 else probe_diagnostic(output)
        )
        errors.append(f"{executable}: {diagnostic}")
    return None, {"errors": errors}


def detect_scheduler(profile: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    requested = str(profile.get("scheduler") or "auto").lower()
    slurm_tools = all(shutil.which(name) for name in ("sbatch", "squeue", "scancel"))
    if requested == "slurm" and not slurm_tools:
        return "slurm", {"status": "REQUIRED/MISSING", "missing": [name for name in ("sbatch", "squeue", "scancel") if not shutil.which(name)]}
    if requested == "slurm" or (requested == "auto" and slurm_tools):
        return "slurm", {"status": "REQUIRED/PASS"}
    if requested not in {"auto", "local"}:
        return requested, {"status": "REQUIRED/MISSING", "diagnostic": "unsupported scheduler"}
    return "local", {"status": "REQUIRED/PASS"}


def query_autogmx_capabilities(
    command: list[str], python_executable: str, *,
    project_config: str | Path | None = None,
) -> dict[str, Any]:
    """Query the target AutoGMX capability registry without starting a run."""

    config_args = ["--config", str(project_config)] if project_config is not None else []
    candidates = [
        [*command, "capabilities", "--json", *config_args],
        [*command, "capabilities", *config_args],
    ]
    last: dict[str, Any] = {"status": "REQUIRED/MISSING", "capabilities": []}
    for candidate in candidates:
        code, output = _run(candidate)
        if code != 0:
            last = {
                "status": "REQUIRED/MISSING", "capabilities": [],
                "diagnostic": probe_diagnostic(output),
            }
            if code == 126:
                return last
            continue
        if _secret_bearing_output(output):
            return {
                "status": "REQUIRED/MISSING", "capabilities": [],
                "diagnostic": "[REDACTED]",
            }
        try:
            parsed = json.loads(output)
        except json.JSONDecodeError:
            values = [item.strip() for item in output.splitlines() if item.strip()]
            if values and all(_CAPABILITY_NAME.fullmatch(item) for item in values):
                return {"status": "REQUIRED/PASS", "capabilities": values, "source": "text"}
            last = {
                "status": "REQUIRED/MISSING", "capabilities": [],
                "diagnostic": "malformed capability output",
            }
            continue
        if isinstance(parsed, Mapping):
            values = parsed.get("capabilities", [])
            if isinstance(values, Mapping):
                values = [key for key, enabled in values.items() if enabled is True]
            if isinstance(values, (list, tuple, set)):
                normalized = [str(item) for item in values]
                if normalized and all(_CAPABILITY_NAME.fullmatch(item) for item in normalized):
                    return {"status": "REQUIRED/PASS", "capabilities": normalized, "source": "json"}
        last = {
            "status": "REQUIRED/MISSING", "capabilities": [],
            "diagnostic": "malformed capability output",
        }
    return last


def _version_tuple(value: str) -> tuple[int, ...] | None:
    text = str(value)
    if not re.fullmatch(_DOTTED_VERSION_TEXT, text):
        return None
    return tuple(int(item) for item in text.split("."))


def _version_at_least(available: tuple[int, ...], required: tuple[int, ...]) -> bool:
    width = max(len(available), len(required))
    return available + (0,) * (width - len(available)) >= required + (0,) * (width - len(required))


def _capability_satisfies(required: str, available: str) -> bool:
    """Return whether one advertised capability satisfies a requirement.

    Capability names are the compatibility contract, not the AutoGMX version
    string.  Exact names remain valid, while a target may advertise a newer
    semantic generation (``foo_v0618`` satisfies ``foo_v0617``) or a newer
    numeric floor (``python>=3.14`` satisfies ``python>=3.10``).
    """

    required = str(required).strip()
    available = str(available).strip()
    if not _CAPABILITY_NAME.fullmatch(required) or not _CAPABILITY_NAME.fullmatch(available):
        return False
    if required == available:
        return True
    match = _CAPABILITY_FLOOR.fullmatch(required)
    if match:
        required_base = match.group("name")
        required_version = match.group("version")
        available_match = _CAPABILITY_FLOOR.fullmatch(available)
        if available_match and available_match.group("name") == required_base:
            left = _version_tuple(required_version)
            right = _version_tuple(available_match.group("version"))
            return bool(left is not None and right is not None and _version_at_least(right, left))
        return False
    generation = re.fullmatch(r"(.+)_v(\d+)$", required)
    if generation:
        prefix, number = generation.groups()
        candidate = re.fullmatch(rf"{re.escape(prefix)}_v(\d+)$", available)
        return bool(candidate and int(candidate.group(1)) >= int(number))
    return False


def capability_status(required: Mapping[str, Any] | list[Any] | tuple[Any, ...], available: Mapping[str, Any]) -> list[dict[str, str]]:
    """Return semantic capability gates, independent of AutoGMX version text."""

    requested = required.get("required_capabilities", []) if isinstance(required, Mapping) else required
    values = available.get("capabilities", []) if isinstance(available, Mapping) else []
    available_set = {str(item) for item in values}
    rows: list[dict[str, str]] = []
    for item in requested or []:
        name = str(item)
        satisfied = any(_capability_satisfies(name, candidate) for candidate in available_set)
        rows.append({"name": name, "status": "REQUIRED/PASS" if satisfied else "REQUIRED/MISSING"})
    return rows


def dependency_status(manifest: Mapping[str, Any], *, gromacs_executable: str | None = None) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for requirement in manifest.get("dependency_plan", []):
        name = str(requirement.get("name"))
        expected = str(requirement.get("status", "REQUIRED"))
        if expected == "NOT_APPLICABLE":
            rows.append({"name": name, "status": expected})
            continue
        if name == "GROMACS":
            executable = gromacs_executable or next((shutil.which(item) for item in ("gmx", "gmx_mpi", "gmx_d") if shutil.which(item)), None)
            code, output = _run([executable, "--version"]) if executable else (127, "")
            passed = code == 0 and _valid_gromacs_version_output(output)
            rows.append({"name": name, "status": "REQUIRED/PASS" if passed else "REQUIRED/MISSING"})
            continue
        if name == "MCPB.py":
            executable = shutil.which("MCPB.py")
            if executable:
                code, output = _run([executable, "-h"])
                passed = code == 0 and _valid_mcpb_help_output(output)
                rows.append({"name": name, "status": "REQUIRED/PASS" if passed else "REQUIRED/MISSING"})
            else:
                rows.append({"name": name, "status": "REQUIRED/MISSING"})
            continue
        command = {"ParmEd": "parmed", "AmberTools": "antechamber", "tleap": "tleap", "antechamber": "antechamber", "parmchk2": "parmchk2", "sqm": "sqm", "ACPYPE": "acpype", "Open Babel": "obabel", "CP2K": "cp2k"}.get(name, name)
        rows.append({"name": name, "status": "REQUIRED/PASS" if shutil.which(command) else "REQUIRED/MISSING"})
    return rows


def runtime_provenance(
    python_executable: str | None,
    python_info: Mapping[str, Any],
    gromacs_executable: str | None,
    gromacs_info: Mapping[str, Any],
    scheduler: str,
    scheduler_info: Mapping[str, Any],
    dependency_rows: list[dict[str, str]],
    *,
    autogmx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    uname = platform.uname()
    budget = [1024, _MAX_PROVENANCE_BYTES]
    python_payload = _allow_mapping(
        {"version": python_info.get("version"), "executable": python_executable},
        ("version", "executable"), budget=budget, label="python",
    )
    autogmx_payload = _allow_mapping(
        autogmx or {"version": None, "status": "NOT_AVAILABLE"},
        ("version", "status", "source", "error", "probe_output"), budget=budget, label="autogmx",
    )
    gromacs_payload = _allow_mapping(
        {"version": gromacs_info.get("version_output"), "executable": gromacs_executable},
        ("version", "executable"), budget=budget, label="gromacs",
    )
    scheduler_payload = {"kind": _safe_scalar(scheduler, budget=budget, label="scheduler.kind")}
    scheduler_payload.update(_allow_mapping(
        scheduler_info, ("status", "diagnostic"), budget=budget, label="scheduler",
    ))
    dependencies: list[dict[str, Any]] = []
    for row in islice(iter(dependency_rows), 128):
        dependencies.append(_allow_mapping(row, ("name", "status"), budget=budget, label="dependency"))
    modules_raw = os.environ.get("LOADEDMODULES", "")[:8192]
    modules = [
        _safe_scalar(item, budget=budget, label="module")
        for item in islice((part for part in modules_raw.split(":") if part), 128)
    ]
    payload = {
        "hostname": _safe_scalar(socket.gethostname(), budget=budget, label="hostname"),
        "os": _safe_scalar(platform.platform(), budget=budget, label="os"),
        "architecture": _safe_scalar(platform.machine(), budget=budget, label="architecture"),
        "glibc": _safe_scalar(platform.libc_ver()[1] or None, budget=budget, label="glibc"),
        "python": python_payload,
        "autogmx": autogmx_payload,
        "gromacs": gromacs_payload,
        "mpi": {"slurm_job_id": _safe_scalar(os.environ.get("SLURM_JOB_ID"), budget=budget, label="mpi.slurm_job_id")},
        "openmp": {"threads": _safe_scalar(os.environ.get("OMP_NUM_THREADS"), budget=budget, label="openmp.threads")},
        "gpu_support": bool(os.environ.get("CUDA_VISIBLE_DEVICES")),
        "cuda_runtime": _safe_scalar(os.environ.get("CUDA_VERSION"), budget=budget, label="cuda_runtime"),
        "scheduler": scheduler_payload,
        "gpu_model": None,
        "required_dependency_status": dependencies,
        "modules": modules,
        "timestamp": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(encoded) > _MAX_PROVENANCE_BYTES:
        raise RuntimeError("runtime provenance exceeds size limit")
    return payload


def _validated_execution_records(
    root: Path, execution_instance_id: str, *, historical: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Reuse the execution authorities instead of maintaining weaker copies."""

    try:
        from server.execution import read_authoritative_execution
        from server.portable_bundle import load_effective_execution_snapshot
    except (ImportError, ModuleNotFoundError) as exc:
        raise RuntimeError("target AutoGMX validation API is unavailable") from exc
    snapshot = load_effective_execution_snapshot(root, execution_instance_id)
    authority = read_authoritative_execution(root, check_local_liveness=not historical)
    if snapshot is None or authority is None:
        raise RuntimeError("runtime provenance has no persisted snapshot/authority")
    return snapshot, authority


def _write_runtime_provenance_locked(payload: Mapping[str, Any]) -> Path:
    if not isinstance(payload, Mapping):
        raise RuntimeError("runtime provenance must be an object")
    allowed_top = {
        "hostname", "os", "architecture", "glibc", "python", "autogmx", "gromacs",
        "mpi", "openmp", "gpu_support", "cuda_runtime", "scheduler", "gpu_model",
        "required_dependency_status", "modules", "timestamp", "execution_instance_id",
        "job_id", "snapshot",
    }
    if set(islice(iter(payload.keys()), len(allowed_top) + 129)) - allowed_top:
        raise RuntimeError("runtime provenance contains an unsupported field")
    budget = [1024, _MAX_PROVENANCE_BYTES]
    safe: dict[str, Any] = {}
    scalar_fields = (
        "hostname", "os", "architecture", "glibc", "gpu_support", "cuda_runtime",
        "gpu_model", "timestamp", "execution_instance_id", "job_id",
    )
    for name in scalar_fields:
        if name in payload:
            safe[name] = _safe_scalar(payload[name], budget=budget, label=name)
    nested_fields = {
        "python": ("version", "executable"),
        "autogmx": ("version", "status", "source", "error", "probe_output"),
        "gromacs": ("version", "executable"),
        "mpi": ("slurm_job_id",),
        "openmp": ("threads",),
        "scheduler": ("kind", "status", "diagnostic"),
        "snapshot": (
            "schema_version", "execution_instance_id", "project_id", "scheduler", "backend",
            "job_id", "execution_plan_digest", "job_spec_digest", "created_at",
        ),
    }
    for name, fields in nested_fields.items():
        if name in payload:
            safe[name] = _allow_mapping(payload[name], fields, budget=budget, label=name)
    if isinstance(payload.get("snapshot"), Mapping) and "resolved_resources" in payload["snapshot"]:
        safe.setdefault("snapshot", {})["resolved_resources"] = _allow_mapping(
            payload["snapshot"]["resolved_resources"],
            ("nodes", "mpi_ranks", "openmp_threads", "gpu_count", "cpu_cores", "memory_mb", "walltime_seconds"),
            budget=budget, label="snapshot.resolved_resources",
        )
    dependency_rows = payload.get("required_dependency_status", [])
    if not hasattr(dependency_rows, "__iter__") or isinstance(dependency_rows, (str, bytes, Mapping)):
        raise RuntimeError("runtime provenance dependencies must be a sequence")
    safe["required_dependency_status"] = []
    for row in islice(iter(dependency_rows), 128):
        safe["required_dependency_status"].append(_allow_mapping(row, ("name", "status"), budget=budget, label="dependency"))
    modules = payload.get("modules", [])
    if not hasattr(modules, "__iter__") or isinstance(modules, (str, bytes, Mapping)):
        raise RuntimeError("runtime provenance modules must be a sequence")
    safe["modules"] = []
    for item in islice(iter(modules), 128):
        safe["modules"].append(_safe_scalar(item, budget=budget, label="module"))
    execution_instance_id = str(safe.get("execution_instance_id") or "")
    job_id = str(safe.get("job_id") or "")
    snapshot_link = safe.get("snapshot")
    if not execution_instance_id or not job_id or not isinstance(snapshot_link, Mapping):
        raise RuntimeError("runtime provenance lacks execution/snapshot/job linkage")
    if not snapshot_link.get("execution_plan_digest") or not snapshot_link.get("job_spec_digest"):
        raise RuntimeError("runtime provenance snapshot linkage is incomplete")
    persisted, authority = _validated_execution_records(ROOT, execution_instance_id)
    scheduler = safe.get("scheduler") if isinstance(safe.get("scheduler"), Mapping) else {}
    accepted = authority.get("submission", {}).get("accepted_evidence", {})
    resource_keys = ("nodes", "mpi_ranks", "openmp_threads", "gpu_count", "cpu_cores", "memory_mb", "walltime_seconds")
    persisted_resources = {key: persisted.get("resolved_resources", {}).get(key) for key in resource_keys}
    payload_resources = {key: snapshot_link.get("resolved_resources", {}).get(key) for key in resource_keys}
    comparisons = (
        (persisted.get("schema_version"), snapshot_link.get("schema_version")),
        (persisted.get("execution_instance_id"), snapshot_link.get("execution_instance_id")),
        (persisted.get("project_id"), snapshot_link.get("project_id")),
        (persisted.get("scheduler"), snapshot_link.get("scheduler")),
        (persisted.get("backend"), snapshot_link.get("backend")),
        (persisted.get("job_id"), job_id),
        (persisted.get("job_id"), snapshot_link.get("job_id")),
        (persisted.get("backend"), scheduler.get("kind")),
        (persisted_resources, payload_resources),
        (persisted.get("execution_plan_digest"), snapshot_link.get("execution_plan_digest")),
        (persisted.get("job_spec_digest"), snapshot_link.get("job_spec_digest")),
        (persisted.get("created_at"), snapshot_link.get("created_at")),
        (authority.get("schema_version"), 2),
        (persisted.get("project_id"), authority.get("project_id")),
        (persisted.get("scheduler"), authority.get("scheduler")),
        (persisted.get("created_at"), authority.get("submission", {}).get("submitted_at")),
        (authority.get("execution_instance_id"), execution_instance_id),
        (authority.get("job_id"), job_id),
        (authority.get("backend"), persisted.get("backend")),
        (authority.get("execution_plan_digest"), persisted.get("execution_plan_digest")),
        (authority.get("job_spec_digest"), persisted.get("job_spec_digest")),
    )
    if any(left != right for left, right in comparisons):
        labels = (
            "snapshot.schema", "snapshot.instance", "snapshot.project", "snapshot.scheduler",
            "snapshot.backend", "job", "snapshot.job", "scheduler.backend", "resources",
            "plan.digest", "spec.digest", "snapshot.created", "authority.schema",
            "authority.project", "authority.scheduler", "authority.created", "authority.instance",
            "authority.job", "authority.backend", "authority.plan", "authority.spec",
        )
        failed = [label for label, (left, right) in zip(labels, comparisons) if left != right]
        raise RuntimeError("runtime provenance execution/snapshot/authority linkage mismatch: " + ",".join(failed))
    for key in (
        "schema_version", "execution_instance_id", "project_id", "scheduler",
        "resolved_resources", "job_spec", "execution_plan", "execution_plan_digest",
        "job_spec_digest", "profile_digest", "bootstrap_digest", "resolved_environment",
        "immutable",
    ):
        if accepted.get(key) != persisted.get(key):
            raise RuntimeError("runtime provenance accepted-evidence linkage mismatch")
    encoded = json.dumps(safe, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    if len(encoded) > _MAX_PROVENANCE_BYTES:
        raise RuntimeError("runtime provenance exceeds size limit")
    destination = ROOT / "reports" / "runtime_environment.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = destination.with_name(destination.name + ".lock")
    lock_id = uuid.uuid4().hex
    try:
        lock_descriptor = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise RuntimeError("runtime provenance is currently being published") from exc
    os.write(lock_descriptor, (json.dumps({"schema_version": 1, "lock_id": lock_id}) + "\n").encode("utf-8"))
    os.fsync(lock_descriptor)
    os.close(lock_descriptor)
    temporary = destination.with_name(destination.name + f".{uuid.uuid4().hex}.tmp")
    try:
        # Revalidate under ownership. A delayed publisher whose authority was
        # superseded cannot replace provenance belonging to the newer attempt.
        current_snapshot, current_authority = _validated_execution_records(ROOT, execution_instance_id)
        if current_snapshot != persisted or current_authority != authority:
            raise RuntimeError("authoritative execution changed during provenance publication")
        if destination.exists():
            if destination.stat().st_size > _MAX_PROVENANCE_BYTES:
                raise RuntimeError("existing runtime provenance exceeds size limit")
            with destination.open("rb") as handle:
                existing = handle.read(_MAX_PROVENANCE_BYTES + 1)
            if len(existing) > _MAX_PROVENANCE_BYTES:
                raise RuntimeError("existing runtime provenance exceeds size limit")
            if existing == encoded:
                return destination
            try:
                existing_payload = json.loads(existing.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError("existing runtime provenance is malformed") from exc
            if existing_payload.get("execution_instance_id") == execution_instance_id:
                raise RuntimeError("conflicting runtime provenance for current execution")
        with temporary.open("xb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        current_snapshot, current_authority = _validated_execution_records(ROOT, execution_instance_id)
        if current_snapshot != persisted or current_authority != authority:
            raise RuntimeError("authoritative execution changed during provenance publication")
        os.replace(temporary, destination)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        try:
            if lock.stat().st_size <= 4096:
                with lock.open("rb") as handle:
                    lock_payload = json.loads(handle.read(4097).decode("utf-8"))
                if isinstance(lock_payload, Mapping) and lock_payload.get("lock_id") == lock_id:
                    lock.unlink()
        except (FileNotFoundError, OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError):
            pass
    return destination


def write_runtime_provenance(payload: Mapping[str, Any], *, lock_held: bool = False) -> Path:
    """Publish provenance under the shared project admission lock.

    The runner already owns this lock during accepted-submit publication and
    passes ``lock_held=True`` to avoid self-deadlock. Standalone callers acquire
    the exact same lock before reading authority/snapshot and hold it through
    the final compare and atomic replace.
    """

    if lock_held:
        return _write_runtime_provenance_locked(payload)
    try:
        from server.execution import execution_submission_lock
    except (ImportError, ModuleNotFoundError) as exc:
        raise RuntimeError("shared execution admission lock is unavailable") from exc
    with execution_submission_lock(ROOT):
        return _write_runtime_provenance_locked(payload)


__all__ = [
    "ROOT", "dependency_status", "detect_gromacs", "detect_python", "detect_scheduler",
    "capability_status", "confined_path", "load_confined_json", "load_confined_yaml",
    "probe_diagnostic", "query_autogmx_capabilities", "run_probe", "runtime_provenance", "verify_checksums",
    "write_runtime_provenance",
]
