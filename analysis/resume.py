"""Durable, Qt-free requests and read-only evidence inspection for analysis."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import errno
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import threading
from types import MappingProxyType
from typing import BinaryIO

from analysis.artifact_manifest import atomic_write_json
from analysis.scientific_identity import ANALYSIS_IMPLEMENTATION_GENERATION


_REQUEST_FILENAME = "request.json"
_STATE_FILENAME = "state.json"
_REQUEST_KEYS = frozenset({
    "schema_version", "mode", "created_at", "software", "analysis_generation",
    "output_dir", "inputs", "request", "request_digest",
})
_STATE_REQUIRED_KEYS = frozenset({"schema_version", "request_digest", "state", "history"})
_STATE_OPTIONAL_KEYS = frozenset({"approved_relocations", "resume_count", "resume_history", "migration_provenance"})
_STATE_KEYS = _STATE_REQUIRED_KEYS | _STATE_OPTIONAL_KEYS
_RESUME_STATES = frozenset({
    "created", "preparing_environment", "running", "completed", "failed", "cancelled",
})
_STATE_TRANSITIONS = {
    "created": frozenset({"preparing_environment"}),
    "preparing_environment": frozenset({"running", "failed", "cancelled"}),
    "running": frozenset({"completed", "failed", "cancelled"}),
    "completed": frozenset(),
    "failed": frozenset(),
    # A confirmed resume is the one legal transition out of a safe stop.
    # Validation accepts the durable history edge; the transition API still
    # requires ``confirmed_resume=True`` before publishing it.
    "cancelled": frozenset({"running"}),
}


class ResumeStatus(str, Enum):
    RESUMABLE_EXACT = "resumable_exact"
    RESUMABLE_RELOCATED_INPUTS = "resumable_relocated_inputs"
    COMPLETED = "completed"
    PUBLISHED_RESULTS_AVAILABLE = "published_results_available"
    INPUT_MISSING = "input_missing"
    INPUT_CHANGED = "input_changed"
    SCIENTIFIC_MISMATCH = "scientific_mismatch"
    LEGACY_RECOVERY_POSSIBLE = "legacy_recovery_possible"
    LEGACY_INSUFFICIENT_INFORMATION = "legacy_insufficient_information"
    CORRUPT_RESUME_MANIFEST = "corrupt_resume_manifest"
    UNTRUSTED_OUTPUT_DIRECTORY = "untrusted_output_directory"
    ACTIVE_OUTPUT_LOCK = "active_output_lock"
    AMBIGUOUS_OUTPUT_OWNER = "ambiguous_output_owner"


class ResumeCancelled(RuntimeError):
    """Raised when cancellable input identity work is stopped."""


class ResumeInputRaceError(RuntimeError):
    """Raised when an input is replaced or modified while it is hashed."""

    def __init__(self, path: Path):
        self.path = Path(path)
        super().__init__(self.path)


class OutputLeaseError(RuntimeError):
    """Raised when exclusive ownership of an analysis output is unsafe."""

    def __init__(self, status: ResumeStatus, message: str):
        self.status = status
        super().__init__(message)


# Task 11 owns evidence reconstruction.  Task 8 exposes only this narrow
# integration seam and refuses legacy adoption when that builder is absent.
LEGACY_RESUME_BUILDER = None


@dataclass(frozen=True)
class InputIdentity:
    role: str
    original_path: str
    resolved_path: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class InputCheck:
    role: str
    status: str
    expected_sha256: str
    actual_sha256: str | None
    matched_path: Path | None


@dataclass(frozen=True)
class ResumeInspection:
    status: ResumeStatus
    request: Mapping[str, object] | None
    state: Mapping[str, object] | None
    input_checks: tuple[InputCheck, ...]
    verified_checkpoint_ids: tuple[str, ...]
    pending_work: tuple[str, ...]
    message: str
    checkpoint_evidence: tuple[str, ...] = ()
    _confirmation: object = field(default=None, init=False, repr=False, compare=False)


class _ConfirmedResumeCapability:
    """Single-use authority tied to one lease and one revalidated snapshot."""

    def __init__(self, lease, root, inspection, request, state):
        self.lease = lease
        self.root = root
        self.inspection = inspection
        self.request_bytes = _canonical_bytes(request)
        self.inspection_state_bytes = _canonical_bytes(inspection.state)
        self.state_bytes = _canonical_bytes(state)
        self.input_checks = inspection.input_checks
        self.checkpoint_evidence = inspection.checkpoint_evidence
        self.pending_work = inspection.pending_work
        self.status = inspection.status
        self.used = False
        self.persisted = False


def _require_confirmation_capability(inspection, lease, root, request_digest):
    capability = getattr(inspection, "_confirmation", None)
    if not isinstance(capability, _ConfirmedResumeCapability) or capability.inspection is not inspection:
        raise ValueError("confirmed resume requires a lease-held revalidation proof")
    if capability.used or capability.lease is not lease or capability.root != root:
        raise ValueError("resume revalidation proof is used or belongs to another lease/output")
    _require_active_lease(lease, root, request_digest)
    if _canonical_bytes(read_frozen_request(root)) != capability.request_bytes:
        raise ValueError("request changed after locked revalidation")
    if (_canonical_bytes(inspection.request) != capability.request_bytes
            or _canonical_bytes(inspection.state) != capability.inspection_state_bytes
            or inspection.status is not capability.status
            or inspection.pending_work != capability.pending_work):
        raise ValueError("confirmation snapshot changed after locked revalidation")
    if inspection.input_checks != capability.input_checks or inspection.checkpoint_evidence != capability.checkpoint_evidence:
        raise ValueError("resume evidence changed after locked revalidation")
    return capability


_INPUT_CHUNK_BYTES = 1024 * 1024
_INPUT_EXACT = "exact"
_INPUT_MISSING = "missing"
_INPUT_CHANGED = "changed"
_INPUT_RELOCATED = "relocated"


@dataclass(frozen=True)
class _CachedInput:
    identity: InputIdentity
    stat_identity: tuple


def _input_stat_identity(info: os.stat_result) -> tuple[int, int, int, int]:
    """Return enough stable metadata to detect a replaced input file."""
    return info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino


def _validated_input_path(path: Path) -> tuple[str, os.stat_result]:
    """Resolve a regular input only while confirming it has no links.

    The second check closes the cache-key race where ``resolve()`` could have
    followed a path that was swapped for a symlink or reparse point.
    """
    path = Path(path)
    _no_links(path)
    before = path.stat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"Input must be a regular file: {path}")
    resolved_path = str(path.resolve())
    _no_links(path)
    after = path.stat()
    if _input_stat_identity(after) != _input_stat_identity(before):
        raise ResumeInputRaceError(path)
    return resolved_path, after


def hash_input(
    role: str,
    path: Path,
    *,
    cancel_event: threading.Event | None = None,
    progress: Callable[[Path, int, int], None] | None = None,
) -> InputIdentity:
    """Freeze one regular input file's exact byte identity.

    The caller receives no identity if the file changes during hashing.  This
    intentionally validates links before both observations so a replacement
    with a link/reparse point also fails closed.
    """
    path = Path(path)
    resolved_before, before = _validated_input_path(path)
    initial_size = before.st_size
    from workflow.file_identity import _stamp, exact_sha256
    initial_stamp = _stamp(path)

    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise ResumeCancelled("input identity hashing cancelled")

    try:
        digest = exact_sha256(path, cancel_check=check_cancel,
            progress_callback=(lambda done, total: progress(path, done, total)) if progress else None)
    except FileNotFoundError as exc:
        raise ResumeInputRaceError(path) from exc
    except OSError as exc:
        try:
            if _stamp(path) != initial_stamp:
                raise ResumeInputRaceError(path) from exc
        except FileNotFoundError:
            raise ResumeInputRaceError(path) from exc
        raise ValueError(f"Unable to read input file: {path}") from exc
    try:
        resolved_after, after = _validated_input_path(path)
    except FileNotFoundError as exc:
        raise ResumeInputRaceError(path) from exc
    if (
        _stamp(path) != initial_stamp
        or resolved_after != resolved_before
        or _input_stat_identity(after) != _input_stat_identity(before)
    ):
        raise ResumeInputRaceError(path)
    return InputIdentity(role, str(path), resolved_after, initial_size, digest)


def _cached_hash_input(
    role: str,
    path: Path,
    *,
    cancel_event: threading.Event | None,
    progress: Callable[[Path, int, int], None] | None,
    cached: dict[str, _CachedInput],
) -> InputIdentity:
    """Return a cached digest only after revalidating the caller's path."""
    path = Path(path)
    resolved_path, observed = _validated_input_path(path)
    from workflow.file_identity import _stamp
    observed_stamp = _stamp(path)
    entry = cached.get(resolved_path)
    if entry is not None:
        if entry.stat_identity != observed_stamp:
            raise ResumeInputRaceError(path)
        return entry.identity
    identity = hash_input(role, path, cancel_event=cancel_event, progress=progress)
    final_path, final_stat = _validated_input_path(path)
    if final_path != resolved_path or _stamp(path) != observed_stamp:
        raise ResumeInputRaceError(path)
    cached[resolved_path] = _CachedInput(identity, observed_stamp)
    return identity


def freeze_input_records(
    role_paths: Mapping[str, Sequence[Path]],
    *,
    cancel_event: threading.Event | None = None,
    progress: Callable[[Path, int, int], None] | None = None,
) -> tuple[InputIdentity, ...]:
    """Freeze every role/path pair, hashing each resolved file only once."""
    cached: dict[str, _CachedInput] = {}
    records: list[InputIdentity] = []
    for role, paths in role_paths.items():
        for raw_path in paths:
            path = Path(raw_path)
            identity = _cached_hash_input(
                role, path, cancel_event=cancel_event, progress=progress, cached=cached,
            )
            records.append(InputIdentity(
                role, str(path), identity.resolved_path, identity.size_bytes, identity.sha256,
            ))
    return tuple(records)


def _check_input_identity(
    record: InputIdentity,
    path: Path,
    *,
    relocated: bool,
    cancel_event: threading.Event | None,
    progress: Callable[[Path, int, int], None] | None,
    cached: dict[str, _CachedInput],
) -> InputCheck:
    path = Path(path)
    actual = _cached_hash_input(
        record.role, path, cancel_event=cancel_event, progress=progress, cached=cached,
    )
    if actual.size_bytes == record.size_bytes and actual.sha256 == record.sha256:
        return InputCheck(
            record.role, _INPUT_RELOCATED if relocated else _INPUT_EXACT,
            record.sha256, actual.sha256, Path(actual.resolved_path),
        )
    return InputCheck(record.role, _INPUT_CHANGED, record.sha256, actual.sha256, Path(actual.resolved_path))


def inspect_input_records(
    records: Sequence[InputIdentity],
    *,
    proposed_relocations: Mapping[str, Path] | None = None,
    cancel_event: threading.Event | None = None,
    progress: Callable[[Path, int, int], None] | None = None,
) -> tuple[InputCheck, ...]:
    """Read-only comparison of frozen input identities with current files.

    A proposed path is considered only when the frozen original is absent;
    it is never persisted or substituted into the frozen request.
    """
    relocations = proposed_relocations or {}
    cached: dict[str, _CachedInput] = {}
    checks: list[InputCheck] = []
    role_counts = {record.role: sum(item.role == record.role for item in records) for record in records}
    for record in records:
        original = Path(record.original_path)
        try:
            checks.append(_check_input_identity(
                record, original, relocated=False,
                cancel_event=cancel_event, progress=progress, cached=cached,
            ))
        except FileNotFoundError:
            proposed = relocations.get(input_relocation_key(record))
            # Compatibility for single-valued roles; ambiguous role aliases
            # never apply one candidate to multiple support files.
            if proposed is None and role_counts[record.role] == 1:
                proposed = relocations.get(record.role)
            if proposed is None:
                checks.append(InputCheck(record.role, _INPUT_MISSING, record.sha256, None, None))
                continue
            try:
                checks.append(_check_input_identity(
                    record, Path(proposed), relocated=True,
                    cancel_event=cancel_event, progress=progress, cached=cached,
                ))
            except FileNotFoundError:
                checks.append(InputCheck(record.role, _INPUT_MISSING, record.sha256, None, None))
    return tuple(checks)


def input_relocation_key(record: InputIdentity) -> str:
    """Stable per-record key, independent of UI ordering and candidate location."""
    return json.dumps([record.role, record.original_path], ensure_ascii=False)


def _json_value(value: object) -> None:
    """Reject Python values that would be silently coerced by ``json``."""
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("JSON values must be finite")
        return
    if isinstance(value, list):
        for item in value:
            _json_value(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("JSON object keys must be strings")
            _json_value(item)
        return
    raise TypeError(f"Value is not JSON-safe: {type(value).__name__}")


def _canonical_bytes(value: object) -> bytes:
    _json_value(value)
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def canonical_request_digest(payload):
    """Return the SHA-256 of the request excluding only its digest field."""
    if not isinstance(payload, Mapping):
        raise TypeError("request payload must be a mapping")
    unsigned = dict(payload)
    unsigned.pop("request_digest", None)
    return hashlib.sha256(_canonical_bytes(unsigned)).hexdigest()


def _no_links(path: Path) -> None:
    """Reject symlinks and Windows reparse points without following either."""
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Symlink or reparse point is not allowed: {part}")


def _trusted_output_dir(output_dir: str | Path) -> Path:
    root = Path(output_dir).absolute()
    _no_links(root)
    if not root.is_dir():
        raise ValueError("Output directory must be an existing directory")
    return root.resolve()


def _metadata_path(root: Path, name: str) -> Path:
    path = root / name
    _no_links(path)
    if path.parent != root or path.name != name:  # defensive, fixed names today
        raise ValueError("Unsafe resume metadata path")
    return path


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _process_creation_identity() -> float | None:
    """Return a PID-reuse-resistant identity when the runtime can provide one."""
    try:
        import psutil
    except ImportError:
        return None
    try:
        return float(psutil.Process().create_time())
    except (psutil.Error, OSError, ValueError):
        return None


def unlock_and_close(handle: BinaryIO) -> None:
    """Release the platform lock before closing its descriptor."""
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _owner_paths(root: Path) -> tuple[Path, Path]:
    resume_dir = root / ".analysis_cache" / "resume"
    lock_path = resume_dir / "writer.lock"
    owner_path = resume_dir / "owner.json"
    _no_links(resume_dir)
    resume_dir.mkdir(parents=True, exist_ok=True)
    _no_links(resume_dir)
    _no_links(lock_path)
    _no_links(owner_path)
    return lock_path, owner_path


def _validate_previous_owner(value: object, hostname: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("writer metadata is not an object")
    required = {
        "pid", "process_created_at", "hostname", "request_digest", "state", "acquired_at",
    }
    allowed = required | {"released_at"}
    if not required.issubset(value) or not set(value).issubset(allowed):
        raise ValueError("writer metadata has an unsupported schema")
    if type(value["pid"]) is not int or value["pid"] <= 0:
        raise ValueError("writer pid is invalid")
    created = value["process_created_at"]
    if created is not None and not isinstance(created, (int, float)):
        raise ValueError("writer process creation identity is invalid")
    if not isinstance(value["hostname"], str) or not value["hostname"]:
        raise ValueError("writer hostname is invalid")
    if value["hostname"] != hostname:
        raise ValueError("writer metadata belongs to another host")
    if value["state"] not in {"running", "released"}:
        raise ValueError("writer state is unknown")
    _nonblank(value["acquired_at"], "writer acquired_at")
    if value["state"] == "released":
        _nonblank(value.get("released_at"), "writer released_at")
    if value["request_digest"] is None:
        raise ValueError("writer metadata has no bound request digest")
    _digest(value["request_digest"], "writer request_digest")
    return dict(value)


class AnalysisOutputLease:
    """One live OS-backed writer lease for an analysis output directory."""

    def __init__(
        self,
        handle: BinaryIO,
        root: Path,
        owner_path: Path,
        owner: Mapping[str, object],
        *,
        stale: bool,
    ) -> None:
        self._handle: BinaryIO | None = handle
        self._root = root
        self._owner_path = owner_path
        self._owner = dict(owner)
        self._state_lock = threading.RLock()
        self.stale = stale

    @property
    def owner(self) -> Mapping[str, object]:
        """Return an immutable snapshot of the published owner metadata."""
        return MappingProxyType(dict(self._owner))

    @property
    def request_digest(self) -> str | None:
        value = self._owner["request_digest"]
        return value if isinstance(value, str) else None

    def bind_request_digest(self, request_digest: str) -> None:
        """Bind a fresh lease once, publishing the final digest under lock."""
        with self._state_lock:
            if self._handle is None:
                raise RuntimeError("output lease is closed")
            request_digest = _digest(request_digest, "request_digest")
            current = self.request_digest
            if current is not None:
                if current != request_digest:
                    raise OutputLeaseError(
                        ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY,
                        "output lease is already bound to another request digest",
                    )
                return
            request_path = _metadata_path(self._root, _REQUEST_FILENAME)
            if request_path.exists():
                raise OutputLeaseError(
                    ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY,
                    "an unbound fresh lease cannot adopt an existing request",
                )
            self._owner["request_digest"] = request_digest
            atomic_write_json(self._owner_path, self._owner)

    def close(self) -> None:
        with self._state_lock:
            if self._handle is None:
                return
            handle, self._handle = self._handle, None
            self._owner["state"] = "released" if self.request_digest is not None else "abandoned_unbound"
            self._owner["released_at"] = _utc_now()
            try:
                atomic_write_json(self._owner_path, self._owner)
            finally:
                unlock_and_close(handle)

    def __enter__(self) -> AnalysisOutputLease:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()


def acquire_output_lease(
    output_dir: str | Path,
    request_digest: str | None,
) -> AnalysisOutputLease:
    """Acquire exclusive writer ownership, optionally fresh and unbound.

    ``None`` is accepted only for an output with no request or ownership
    history.  The fresh caller must bind the final digest before publishing
    its frozen request.
    """
    try:
        root = _trusted_output_dir(output_dir)
        if request_digest is not None:
            request_digest = _digest(request_digest, "request_digest")
        lock_path, owner_path = _owner_paths(root)
    except (OSError, TypeError, ValueError) as exc:
        raise OutputLeaseError(ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY, str(exc)) from exc

    try:
        handle = lock_path.open("a+b")
    except OSError as exc:
        raise OutputLeaseError(ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY, str(exc)) from exc
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        contention_errors = {errno.EACCES, errno.EAGAIN}
        status = (
            ResumeStatus.ACTIVE_OUTPUT_LOCK
            if isinstance(exc, BlockingIOError) or exc.errno in contention_errors
            else ResumeStatus.AMBIGUOUS_OUTPUT_OWNER
        )
        raise OutputLeaseError(status, str(exc)) from exc

    try:
        try:
            raw_previous = json.loads(owner_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            previous_owner = None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OutputLeaseError(ResumeStatus.AMBIGUOUS_OUTPUT_OWNER, str(exc)) from exc
        else:
            try:
                if request_digest is None and isinstance(raw_previous, dict) and raw_previous.get("state") == "abandoned_unbound":
                    previous_owner = None
                else:
                    previous_owner = _validate_previous_owner(raw_previous, socket.gethostname())
            except (TypeError, ValueError) as exc:
                raise OutputLeaseError(ResumeStatus.AMBIGUOUS_OUTPUT_OWNER, str(exc)) from exc

        request_path = _metadata_path(root, _REQUEST_FILENAME)
        if request_digest is None:
            if previous_owner is not None or request_path.exists():
                raise OutputLeaseError(
                    ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY,
                    "an unbound lease is permitted only for a fresh output",
                )
        else:
            if previous_owner is not None and previous_owner["request_digest"] != request_digest:
                raise OutputLeaseError(
                    ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY,
                    "output ownership is bound to another request digest",
                )
            if not request_path.exists():
                raise OutputLeaseError(
                    ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY,
                    "a concrete-digest lease requires a frozen request",
                )
            try:
                persisted = read_frozen_request(root)
            except (OSError, TypeError, ValueError) as exc:
                raise OutputLeaseError(ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY, str(exc)) from exc
            if persisted["request_digest"] != request_digest:
                raise OutputLeaseError(
                    ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY,
                    "frozen request is bound to another request digest",
                )

        owner = {
            "pid": os.getpid(),
            "process_created_at": _process_creation_identity(),
            "hostname": socket.gethostname(),
            "request_digest": request_digest,
            "state": "running",
            "acquired_at": _utc_now(),
        }
        atomic_write_json(owner_path, owner)
        return AnalysisOutputLease(
            handle, root, owner_path, owner,
            stale=bool(previous_owner and previous_owner["state"] == "running"),
        )
    except BaseException:
        unlock_and_close(handle)
        raise


def _nonblank(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")
    return value


def _digest(value: object, name: str) -> str:
    value = _nonblank(value, name)
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{name} must be a lowercase SHA-256 digest")
    return value


def _validate_request(value: object, *, output_dir: Path | None = None) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("resume request must be a JSON object")
    _json_value(value)
    if set(value) != _REQUEST_KEYS:
        raise ValueError("Unsupported resume request schema")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("Unsupported resume request schema version")
    if value["mode"] not in {"single", "batch"}:
        raise ValueError("resume request mode must be single or batch")
    _nonblank(value["created_at"], "created_at")
    software = value["software"]
    if not isinstance(software, dict) or set(software) != {"name", "version"}:
        raise ValueError("software must contain exactly name and version")
    if software["name"] != "AutoGMX":
        raise ValueError("software name must be AutoGMX")
    _nonblank(software["version"], "software.version")
    _nonblank(value["analysis_generation"], "analysis_generation")
    _nonblank(value["output_dir"], "output_dir")
    if not isinstance(value["inputs"], list):
        raise TypeError("inputs must be a JSON array")
    if not isinstance(value["request"], dict):
        raise TypeError("request must be a JSON object")
    expected = canonical_request_digest(value)
    if _digest(value["request_digest"], "request_digest") != expected:
        raise ValueError("request_digest does not match request")
    if output_dir is not None:
        bound = Path(value["output_dir"])
        if not bound.is_absolute():
            raise ValueError("output_dir binding must be absolute")
        _no_links(bound)
        if bound.resolve() != output_dir:
            raise ValueError("request output_dir does not match the output directory")
    return dict(value)


def _validate_state(value: object, request: Mapping[str, object]) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("resume state must be a JSON object")
    _json_value(value)
    if not _STATE_REQUIRED_KEYS.issubset(value) or not set(value).issubset(_STATE_KEYS) or type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("Unsupported resume state schema")
    _digest(value["request_digest"], "state request_digest")
    if value["request_digest"] != request["request_digest"]:
        raise ValueError("state request_digest does not match request")
    state_name = _nonblank(value["state"], "state")
    if state_name not in _RESUME_STATES:
        raise ValueError("Unsupported resume state")
    history = value["history"]
    if not isinstance(history, list) or not history:
        raise ValueError("resume state history must be a non-empty array")
    for entry in history:
        if not isinstance(entry, dict) or set(entry) != {"state", "at"}:
            raise ValueError("resume state history entry is invalid")
        if entry["state"] not in _RESUME_STATES:
            raise ValueError("resume state history contains an unsupported state")
        _nonblank(entry["at"], "resume state history timestamp")
    if history[0]["state"] != "created" or any(
        later["state"] not in _STATE_TRANSITIONS[earlier["state"]]
        for earlier, later in zip(history, history[1:])
    ):
        raise ValueError("resume state history contains an invalid transition")
    if history[-1]["state"] != state_name:
        raise ValueError("resume state history does not end at current state")
    normalized = dict(value)
    relocations = normalized.setdefault("approved_relocations", {})
    if not isinstance(relocations, dict):
        raise ValueError("approved_relocations must be an object")
    for key, path in relocations.items():
        _nonblank(key, "approved relocation key")
        _nonblank(path, "approved relocation path")
        if not Path(path).is_absolute():
            raise ValueError("approved relocation path must be absolute")
    count = normalized.setdefault("resume_count", 0)
    if type(count) is not int or count < 0:
        raise ValueError("resume_count must be a non-negative integer")
    resume_history = normalized.setdefault("resume_history", [])
    if not isinstance(resume_history, list) or any(not isinstance(item, dict) for item in resume_history):
        raise ValueError("resume_history must be an array of objects")
    provenance = normalized.get("migration_provenance")
    if provenance is not None and not isinstance(provenance, dict):
        raise ValueError("migration_provenance must be an object")
    return normalized


def initial_resume_state(request):
    request = _validate_request(request)
    return {
        "schema_version": 1,
        "request_digest": request["request_digest"],
        "state": "created",
        "history": [{"state": "created", "at": request["created_at"]}],
        "approved_relocations": {},
        "resume_count": 0,
        "resume_history": [],
    }


def write_frozen_request(output_dir, request) -> None:
    root = _trusted_output_dir(output_dir)
    request = _validate_request(request, output_dir=root)
    path = _metadata_path(root, _REQUEST_FILENAME)
    payload = _canonical_bytes(request)
    # Write a complete same-directory staging file with the shared atomic JSON
    # writer, then publish it with an exclusive hard-link creation.  ``link``
    # is atomic: competing writers get FileExistsError and cannot replace the
    # established immutable request.  Readers therefore see no request or a
    # complete canonical JSON file, never a streamed partial file.
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{_REQUEST_FILENAME}.", suffix=".tmp", dir=root,
    )
    os.close(descriptor)
    staging = Path(temporary)
    try:
        atomic_write_json(staging, request)
        try:
            os.link(staging, path)
        except FileExistsError:
            _no_links(path)
            if not path.is_file() or path.read_bytes() != payload:
                raise ValueError("Existing frozen request conflicts with this output directory")
    finally:
        staging.unlink(missing_ok=True)


def read_frozen_request(output_dir):
    root = _trusted_output_dir(output_dir)
    path = _metadata_path(root, _REQUEST_FILENAME)
    if not path.is_file():
        raise FileNotFoundError(path)
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid frozen request JSON") from exc
    return _validate_request(request, output_dir=root)


def _require_active_lease(
    lease: AnalysisOutputLease,
    root: Path,
    request_digest: str,
) -> None:
    if not isinstance(lease, AnalysisOutputLease):
        raise TypeError("mutable resume state requires an AnalysisOutputLease")
    if lease._handle is None:
        raise OutputLeaseError(ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY, "output lease is closed")
    if lease._root != root or lease.request_digest != request_digest:
        raise OutputLeaseError(
            ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY,
            "output lease does not match the resume state request",
        )


def read_resume_state(output_dir):
    """Read validated execution metadata only, without hashing scientific inputs."""
    root = _trusted_output_dir(output_dir)
    request = read_frozen_request(root)
    return _validate_state(json.loads(_metadata_path(root, _STATE_FILENAME).read_text(encoding="utf-8")), request)


def _write_resume_state_locked(root: Path, request: Mapping[str, object], state: object) -> None:
    state = _validate_state(state, request)
    path = _metadata_path(root, _STATE_FILENAME)
    if path.exists():
        try:
            previous = _validate_state(json.loads(path.read_text(encoding="utf-8")), request)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid resume state JSON") from exc
        if state == previous:
            return
        previous_history = previous["history"]
        history = state["history"]
        metadata_only = history == previous_history and state["state"] == previous["state"]
        if not metadata_only and (
            len(history) != len(previous_history) + 1
            or history[:-1] != previous_history
            or state["state"] not in _STATE_TRANSITIONS[previous["state"]]
        ):
            raise ValueError("resume state update does not preserve valid execution history")
    elif state["state"] != "created" or len(state["history"]) != 1:
        raise ValueError("initial resume state must be created")
    atomic_write_json(path, state)


def write_resume_state(output_dir, state, *, lease: AnalysisOutputLease) -> None:
    root = _trusted_output_dir(output_dir)
    if not isinstance(state, Mapping):
        raise TypeError("resume state must be a mapping")
    request_digest = _digest(state.get("request_digest"), "state request_digest")
    if not isinstance(lease, AnalysisOutputLease):
        raise TypeError("mutable resume state requires an AnalysisOutputLease")
    with lease._state_lock:
        _require_active_lease(lease, root, request_digest)
        request = read_frozen_request(root)
        _write_resume_state_locked(root, request, state)


def transition_resume_state(
    output_dir,
    target: str,
    *,
    request_digest: str,
    lease: AnalysisOutputLease,
) -> dict[str, object]:
    """Atomically publish one valid state transition without losing history."""
    return _transition_resume_state(
        output_dir, target, request_digest=request_digest, lease=lease,
        confirmation=None,
    )


def _transition_resume_state(
    output_dir, target, *, request_digest, lease, confirmation,
) -> dict[str, object]:
    root = _trusted_output_dir(output_dir)
    request_digest = _digest(request_digest, "request_digest")
    if not isinstance(lease, AnalysisOutputLease):
        raise TypeError("mutable resume state requires an AnalysisOutputLease")
    with lease._state_lock:
        _require_active_lease(lease, root, request_digest)
        request = read_frozen_request(root)
        if request["request_digest"] != request_digest:
            raise ValueError("state request_digest does not match request")
        path = _metadata_path(root, _STATE_FILENAME)
        try:
            current = _validate_state(json.loads(path.read_text(encoding="utf-8")), request)
        except FileNotFoundError as exc:
            raise ValueError("initial resume state is missing") from exc
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid resume state JSON") from exc
        target = _nonblank(target, "target state")
        if current["state"] == "cancelled" and target == "running":
            if not isinstance(confirmation, _ConfirmedResumeCapability) or not confirmation.persisted or confirmation.used:
                raise ValueError("cancelled -> running requires confirmed resume")
            if confirmation.lease is not lease or confirmation.root != root or _canonical_bytes(current) != confirmation.state_bytes:
                raise ValueError("cancelled -> running requires current locked revalidation")
        elif target not in _STATE_TRANSITIONS[current["state"]]:
            raise ValueError(f"Invalid resume state transition: {current['state']} -> {target}")
        updated = {
            "schema_version": 1,
            "request_digest": request_digest,
            "state": target,
            "history": [*current["history"], {"state": target, "at": _utc_now()}],
            "approved_relocations": dict(current.get("approved_relocations", {})),
            "resume_count": int(current.get("resume_count", 0)),
            "resume_history": list(current.get("resume_history", [])),
            "migration_provenance": current.get("migration_provenance"),
        }
        _write_resume_state_locked(root, request, updated)
        return updated


def confirm_resume_state(
    output_dir: str | Path, *, request_digest: str, lease: AnalysisOutputLease,
    proof: ResumeInspection,
) -> dict[str, object]:
    """Publish a running state only after confirmed resume preparation."""
    if not isinstance(proof, ResumeInspection) or proof.status not in {
        ResumeStatus.RESUMABLE_EXACT, ResumeStatus.RESUMABLE_RELOCATED_INPUTS,
    }:
        raise ValueError("confirmed resume requires a successful revalidation proof")
    if proof.request is None or proof.request.get("request_digest") != request_digest:
        raise ValueError("resume proof does not match request digest")
    root = _trusted_output_dir(output_dir)
    with lease._state_lock:
        capability = _require_confirmation_capability(proof, lease, root, request_digest)
        if not capability.persisted or _canonical_bytes(read_resume_state(root)) != capability.state_bytes:
            raise ValueError("resume proof state is stale or was not persisted")
        if read_resume_state(root)["state"] == "created":
            _transition_resume_state(
                root, "preparing_environment", request_digest=request_digest,
                lease=lease, confirmation=capability,
            )
        result = _transition_resume_state(
            root, "running", request_digest=request_digest, lease=lease,
            confirmation=capability,
        )
        capability.used = True
        return result


def _check_preparation_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise ResumeCancelled("analysis preparation cancelled")


def revalidate_confirmed_resume(
    output_dir: str | Path,
    inspection: ResumeInspection,
    *,
    proposed_relocations: Mapping[str, Path] | None,
    lease: AnalysisOutputLease,
    cancel_event: threading.Event | None = None,
    progress=None,
) -> ResumeInspection:
    """Re-read every resume identity while the caller owns the output lease."""
    _check_preparation_cancel(cancel_event)
    if inspection.status not in {
        ResumeStatus.RESUMABLE_EXACT, ResumeStatus.RESUMABLE_RELOCATED_INPUTS,
    } or inspection.request is None or inspection.state is None:
        raise ValueError("resume confirmation requires a resumable preview")
    root = _trusted_output_dir(output_dir)
    if not isinstance(lease, AnalysisOutputLease):
        raise TypeError("confirmed resume requires an AnalysisOutputLease")
    with lease._state_lock:
        _check_preparation_cancel(cancel_event)
        request = read_frozen_request(root)
        _require_active_lease(lease, root, request["request_digest"])
        state = read_resume_state(root)
        if _canonical_bytes(inspection.request) != _canonical_bytes(request):
            raise ValueError("request changed after preview")
        if _canonical_bytes(inspection.state) != _canonical_bytes(state):
            raise ValueError("state changed after preview")
        _check_preparation_cancel(cancel_event)
        current = inspect_resume(root, proposed_relocations=proposed_relocations,
                                 cancel_event=cancel_event, progress=progress)
        _check_preparation_cancel(cancel_event)
        if current.status not in {ResumeStatus.RESUMABLE_EXACT, ResumeStatus.RESUMABLE_RELOCATED_INPUTS}:
            raise ValueError(f"resume evidence changed after preview: {current.status.value}")
        if current.request is None or current.request["request_digest"] != request["request_digest"]:
            raise ValueError("request digest changed after preview")
        if current.state is None or _canonical_bytes(current.state) != _canonical_bytes(state):
            raise ValueError("state changed after preview")
        capability = _ConfirmedResumeCapability(lease, root, current, request, state)
        _check_preparation_cancel(cancel_event)
        object.__setattr__(current, "_confirmation", capability)
        return current


def adopt_legacy_resume_under_lease(
    output_dir: str | Path,
    inspection: ResumeInspection,
    *,
    lease: AnalysisOutputLease,
    builder=None,
    prepare_request=None,
) -> dict[str, object]:
    """Adopt legacy evidence only through the dedicated Task 11 builder."""
    if inspection.status is not ResumeStatus.LEGACY_RECOVERY_POSSIBLE:
        raise ValueError("legacy adoption requires LEGACY_RECOVERY_POSSIBLE")
    adopter = builder if builder is not None else LEGACY_RESUME_BUILDER
    if adopter is None:
        try:
            from analysis.legacy_resume import build_confirmed_legacy_resume
        except (ImportError, AttributeError) as exc:
            raise ValueError("legacy evidence builder is unavailable; resume is blocked") from exc
        adopter = build_confirmed_legacy_resume
    if not callable(adopter):
        raise ValueError("legacy evidence builder is unavailable; resume is blocked")
    # The builder owns legacy evidence reconstruction.  Passing ``fresh=True``
    # requires it to inspect the historical evidence while this lease is held;
    # the preview object is never treated as execution authority.
    result = adopter(Path(output_dir), inspection=None, lease=lease, fresh=True)
    if not isinstance(result, Mapping):
        raise ValueError("legacy evidence builder returned no request")
    request = result.get("request")
    provenance = result.get("migration_provenance")
    if not isinstance(request, Mapping) or not isinstance(provenance, Mapping):
        raise ValueError("legacy evidence builder returned incomplete migration data")
    source_version = provenance.get("source_version")
    omissions = provenance.get("presentation_only_omissions")
    if not isinstance(source_version, str) or not source_version.strip():
        raise ValueError("legacy migration source_version is required")
    if not isinstance(omissions, list) or any(
        not isinstance(item, Mapping) or item.get("confirmed") is not True
        for item in omissions
    ):
        raise ValueError("legacy migration omissions require explicit confirmation")
    request = dict(request)
    root = _trusted_output_dir(output_dir)
    request["output_dir"] = str(root)
    request["request_digest"] = canonical_request_digest(request)
    if prepare_request is not None:
        prepare_request(request)
    lease.bind_request_digest(request["request_digest"])
    adoption_marker = root / ".analysis_cache" / "resume" / "adoption.pending"
    atomic_write_json(adoption_marker, {"request_digest": request["request_digest"]})
    try:
        write_frozen_request(root, request)
        state = initial_resume_state(request)
        state["migration_provenance"] = dict(provenance)
        write_resume_state(root, state, lease=lease)
    finally:
        adoption_marker.unlink(missing_ok=True)
    return request


def confirmed_resume_relocations(
    inspection: ResumeInspection, *, proposed_relocations: Mapping[str, Path] | None,
) -> dict[str, str]:
    """Project the exact verified execution paths without mutating resume state.

    Both worker preparation and persistence use this projection; neither may
    accumulate mappings from an earlier resume or accept key-only matches.
    The caller obtains the inspection through lease-held revalidation.
    """
    request = inspection.request
    if request is None:
        raise ValueError("resume relocation projection requires a frozen request")
    relocations = {str(key): str(Path(value).resolve()) for key, value in (proposed_relocations or {}).items()}
    checks = {input_relocation_key(InputIdentity(**raw)): check for raw, check in zip(request["inputs"], inspection.input_checks, strict=True)}
    for key, path in relocations.items():
        if key not in checks or checks[key].status not in {_INPUT_RELOCATED, _INPUT_EXACT}:
            raise ValueError("unverified input relocation")
        if checks[key].matched_path is None or Path(checks[key].matched_path).resolve() != Path(path).resolve():
            raise ValueError("relocation changed after input verification")
    return {key: path for key, path in relocations.items() if checks[key].status == _INPUT_RELOCATED}


def persist_confirmed_resume(
    output_dir: str | Path,
    inspection: ResumeInspection,
    *,
    proposed_relocations: Mapping[str, Path] | None,
    lease: AnalysisOutputLease,
) -> dict[str, object]:
    """Persist only approved presentation relocations and resume provenance."""
    root = _trusted_output_dir(output_dir)
    if not isinstance(lease, AnalysisOutputLease):
        raise TypeError("confirmed resume requires an AnalysisOutputLease")
    with lease._state_lock:
        request = read_frozen_request(root)
        capability = _require_confirmation_capability(
            inspection, lease, root, request["request_digest"],
        )
        if _canonical_bytes(read_resume_state(root)) != capability.state_bytes:
            raise ValueError("resume state changed after locked revalidation")
        state = read_resume_state(root)
        relocations = {str(key): str(Path(value).resolve()) for key, value in (proposed_relocations or {}).items()}
        updated = dict(state)
        # Persist only paths validated by this confirmation.  A prior relocation
        # is deliberately pruned when the original path becomes valid again.
        updated["approved_relocations"] = confirmed_resume_relocations(
            inspection, proposed_relocations=proposed_relocations,
        )
        updated["resume_history"] = [*updated.get("resume_history", []), {
            "at": _utc_now(), "request_digest": request["request_digest"],
            "relocations": dict(relocations),
            "verified_checkpoint_count": len(inspection.checkpoint_evidence),
            "pending_operation_count": len(inspection.pending_work),
        }]
        updated["resume_count"] = int(updated.get("resume_count", 0)) + 1
        write_resume_state(root, updated, lease=lease)
        capability.state_bytes = _canonical_bytes(updated)
        capability.persisted = True
        return updated


def _inspection(status: ResumeStatus, message: str, *, request=None, state=None) -> ResumeInspection:
    return ResumeInspection(status, request, state, (), (), (), message)


def inspect_resume(output_dir, *, proposed_relocations=None, progress=None, cancel_event=None) -> ResumeInspection:
    """Read-only preview. State percentages/owner metadata are never authority."""
    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise ResumeCancelled("检查已取消；未修改分析目录。")

    check_cancel()
    try:
        root = _trusted_output_dir(output_dir)
        pending_adoption = root / ".analysis_cache" / "resume" / "adoption.pending"
        if pending_adoption.exists():
            return _inspection(
                ResumeStatus.CORRUPT_RESUME_MANIFEST,
                "legacy adoption is incomplete; remove the partial transaction and retry from evidence",
            )
        request = read_frozen_request(output_dir)
    except FileNotFoundError:
        legacy = (root / "analysis_summary.json").is_file() or (root / ".analysis_cache").is_dir()
        return _inspection(ResumeStatus.LEGACY_INSUFFICIENT_INFORMATION if legacy else ResumeStatus.CORRUPT_RESUME_MANIFEST,
                           "缺少不可变 request.json；请从原始输入复制为新分析，不能推断旧参数。")
    except (FileNotFoundError, OSError, TypeError, ValueError) as exc:
        status = ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY if "Symlink or reparse" in str(exc) or "Output directory" in str(exc) else ResumeStatus.CORRUPT_RESUME_MANIFEST
        return _inspection(status, str(exc))
    if request["analysis_generation"] != ANALYSIS_IMPLEMENTATION_GENERATION:
        return _inspection(ResumeStatus.SCIENTIFIC_MISMATCH, "Analysis implementation generation differs", request=request)
    try:
        path = _metadata_path(root, _STATE_FILENAME)
        state = _validate_state(json.loads(path.read_text(encoding="utf-8")), request)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _inspection(ResumeStatus.CORRUPT_RESUME_MANIFEST, str(exc), request=request)
    try:
        records = _inspection_input_records(request)
        checks = inspect_input_records(
            records, proposed_relocations=proposed_relocations, cancel_event=cancel_event,
            progress=lambda path, done, total: progress(
                f"校验输入：{path.name}", 100.0 * done / max(1, total)
            ) if progress else None,
        )
    except ResumeInputRaceError as exc:
        return _inspection(ResumeStatus.INPUT_CHANGED, f"输入在校验期间发生变化：{exc}；请停止修改后重新检查。", request=request, state=state)
    except (OSError, TypeError, ValueError) as exc:
        return _inspection(ResumeStatus.CORRUPT_RESUME_MANIFEST, f"输入身份无效：{exc}", request=request, state=state)
    if any(item.status == _INPUT_CHANGED for item in checks):
        return ResumeInspection(ResumeStatus.INPUT_CHANGED, request, state, checks, (), (),
                                "输入大小或 SHA-256 不匹配；不能以同名文件替代。请恢复原始内容。")
    if any(item.status == _INPUT_MISSING for item in checks):
        return ResumeInspection(ResumeStatus.INPUT_MISSING, request, state, checks, (), (),
                                "请选择缺失输入的新位置；只有大小和 SHA-256 完全一致才可继续。")
    check_cancel()
    try:
        pending = _reconstruct_preview_plan(request)
        from workflow.file_identity import (
            current_strong_file_identity, file_validation_scope, strong_file_identity_scope,
        )
        relocations = {Path(record.resolved_path): check.matched_path
                       for record, check in zip(records, checks, strict=True)
                       if check.status == _INPUT_RELOCATED}
        with strong_file_identity_scope(current_strong_file_identity()), file_validation_scope(check_cancel, lambda path, done, total: progress(
            f"校验输出证据：{path.name}", 100.0 * done / max(1, total)
        ) if progress else None):
            evidence = _inspect_checkpoint_evidence(root, check_cancel, progress, relocations)
            completed, published_results_available = _inspect_complete_cache(root, request, records, check_cancel)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        return ResumeInspection(ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY, request, state,
                                checks, (), (), f"无法验证输出：{exc}；请修复证据或选择新的空输出目录。")
    check_cancel()
    if completed:
        return ResumeInspection(ResumeStatus.COMPLETED, request, state, checks, (), (),
                                "完整缓存与产物信任验证通过。只能打开结果、重新运行或复制为新分析。", evidence)
    if published_results_available:
        return ResumeInspection(ResumeStatus.PUBLISHED_RESULTS_AVAILABLE, request, state, checks, (), pending,
                                "已提交的发布结果与冻结请求验证通过；这不代表全部可选分析已完成。可打开结果、重新运行或复制为新分析。", evidence)
    if state["state"] == "completed":
        return ResumeInspection(ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY, request, state,
                                checks, (), pending, "保存状态为 completed，但完整缓存/产物未通过验证；不能声明完成。", evidence)
    status = (ResumeStatus.RESUMABLE_RELOCATED_INPUTS if any(
        item.status == _INPUT_RELOCATED for item in checks
    ) else ResumeStatus.RESUMABLE_EXACT)
    return ResumeInspection(status, request, state, checks, (), pending,
                            "输入验证通过。检查点证据独立列出；当前计划尚未逐条匹配精确命令，已验证操作保守计为 0。"
                            "确认后仍须获取输出锁并重新校验；所有者元数据不代表进程存活。", evidence)


def _inspection_input_records(request):
    records = []
    for raw in request["inputs"]:
        if not isinstance(raw, dict) or set(raw) != {"role", "original_path", "resolved_path", "size_bytes", "sha256"}:
            raise ValueError("输入身份记录结构不受支持")
        for key in ("role", "original_path", "resolved_path"):
            _nonblank(raw[key], key)
        if type(raw["size_bytes"]) is not int or raw["size_bytes"] < 0:
            raise ValueError("输入大小无效")
        _digest(raw["sha256"], "input.sha256")
        if not Path(raw["original_path"]).is_absolute() or not Path(raw["resolved_path"]).is_absolute():
            raise ValueError("输入路径必须为绝对路径")
        records.append(InputIdentity(**raw))
    values = request["request"]
    snapshot = values.get("inputs_snapshot")
    if request["mode"] != "single" or not isinstance(snapshot, dict):
        raise ValueError("缺少可重建的输入快照；批量请求需逐项冻结后检查")
    expected = {(role, str(path)) for role in ("topology", "trajectory", "coordinates", "energy", "index")
                if (path := snapshot.get(role)) is not None}
    support = snapshot.get("support_files") or {}
    if not isinstance(support, dict):
        raise ValueError("支持文件快照无效")
    for role, paths in support.items():
        if not isinstance(paths, list):
            raise ValueError("支持文件路径必须是数组")
        expected.update((f"support:{role}", str(path)) for path in paths)
    actual = {(item.role, item.original_path) for item in records}
    if not records or actual != expected or not snapshot.get("topology") or not snapshot.get("trajectory"):
        raise ValueError("输入快照与冻结身份清单不一致或缺失")
    return tuple(records)


def _reconstruct_preview_plan(request):
    from analysis.standalone import AnalysisInputs, estimate_analysis_operation_plan
    values = request["request"]
    snapshot = values["inputs_snapshot"]
    inputs = AnalysisInputs(**{key: Path(snapshot[key]) if snapshot.get(key) else None
                              for key in ("topology", "trajectory", "coordinates", "energy", "index")},
                            ligand_resnames=list(snapshot.get("ligand_resnames", ())))
    selection = values.get("selection")
    if not isinstance(selection, list) or not all(isinstance(item, str) for item in selection):
        raise ValueError("缺少可重建的分析项目")
    plan = [] if values.get("big_thesis_only") else estimate_analysis_operation_plan(
        inputs, selection, generate_complex_only=bool(values.get("generate_complex_only")),
        multimer_mode=bool(values.get("multimer_mode")),
    )
    if values.get("residue_request"):
        plan.append("selected_residue_workflow")
    if values.get("big_thesis_request"):
        plan.append("big_thesis_plotting")
    return tuple([*plan, "postprocess"])


def _inspect_checkpoint_evidence(root, check_cancel, progress, relocations=None):
    from workflow.runner import CommandRunner
    # The constructor creates log directories: use the already-existing root,
    # resume=False so it never creates checkpoint directories.
    directory = root / ".analysis_cache" / "commands"
    _no_links(directory)
    runner = CommandRunner(root, resume=False, checkpoint_dir=directory)
    evidence = []
    for marker in sorted(directory.glob("*.json")):
        check_cancel()
        _no_links(marker)
        if progress:
            progress(f"校验检查点：{marker.name}", 0.0)
        payload = json.loads(marker.read_text(encoding="utf-8"))
        identity = payload["identity"]
        command = identity["command"]
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise ValueError(f"无效命令证据：{marker.name}")
        inputs = [Path(item["path"]) for item in identity["inputs"]]
        relocated_inputs = [(relocations or {}).get(path, path) for path in inputs]
        outputs = [Path(item) for item in identity["outputs"]]
        cwd = Path(identity["cwd"])
        for path in [cwd, *relocated_inputs, *outputs]:
            _no_links(path)
        if not cwd.resolve().is_relative_to(root) or any(not path.resolve().is_relative_to(root) for path in outputs):
            raise ValueError(f"检查点输出不属于当前目录：{marker.name}")
        scientific = identity.get("scientific_identity")
        if relocated_inputs != inputs and not isinstance(scientific, Mapping):
            from workflow.checkpoint import _same_output_content
            current_outputs = runner.bounded_fingerprint_registry.fingerprints(outputs)
            if not outputs or any(item.get("missing") or not item.get("size") for item in current_outputs) or not _same_output_content(
                payload.get("output_fingerprints"), current_outputs
            ):
                raise ValueError(f"重新定位输入的检查点输出未通过验证：{marker.name}")
        from contextlib import nullcontext
        from workflow.file_identity import exact_analysis_command_scope
        scope = nullcontext()
        if isinstance(scientific, Mapping):
            sources = {str(role): (relocations or {}).get(Path(path), Path(path))
                       for role, path in (identity.get("source_paths") or {}).items()}
            for path, projected in zip(relocated_inputs, scientific.get("inputs", []), strict=True):
                for role in projected.get("source_roles", []):
                    sources[str(role)] = path
            replacements = {str(old): str(new) for old, new in zip(inputs, relocated_inputs, strict=True)}
            replacements.update({str(old): str(new) for old, new in (relocations or {}).items()})
            command = [replacements.get(token, token) for token in command]
            scope = exact_analysis_command_scope(root, {}, sources)
        with scope:
            result = runner.inspect_resume_checkpoint(command, cwd=cwd, stdin=identity.get("stdin"),
                                                      required_inputs=relocated_inputs, expected_outputs=outputs)
        if not result.reusable:
            if relocated_inputs != inputs:
                # Paths participate in checkpoint identity. Exact input-byte
                # relocation does not authorize rewriting that identity or argv;
                # keep this evidence unverified and its work pending.
                continue
            raise ValueError(f"检查点未通过验证：{marker.name}: {', '.join(result.rejection_reasons)}")
        evidence.append(marker.stem)
    return tuple(evidence)


def _inspect_complete_cache(root, request, records, check_cancel=lambda: None):
    """Use the complete-cache validator only on an unrelocated trusted bundle.

    Its relocation compatibility branch writes metadata; never enter that branch.
    Auxiliary selected-residue/Big Thesis completeness is not proved by this cache.
    """
    from analysis.standalone import _load_complete_analysis_cache
    from analysis.combined_publication import capture_combined_publication
    values = request["request"]
    cache = root / ".analysis_cache" / "analysis_manifest.json"
    _no_links(cache)
    trust_paths = (root / "manifest/artifact_manifest.json", root / "manifest/run_manifest.json",
                   root / "results/analysis_results.json", root / "analysis_results.json",
                   root / "manifest/publication_transaction.json")
    publication = None
    if any(path.exists() for path in trust_paths):
        # Capture the verified committed generation once, including its immutable
        # run provenance. A saved completed state is never publication evidence.
        publication = capture_combined_publication(root)
    if not cache.exists():
        if publication is not None:
            _validate_published_request_binding(root, request, records, publication.provenance)
        return False, publication is not None
    for path in root.rglob("*"):
        check_cancel()
        _no_links(path)
    manifest = json.loads(cache.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("缓存清单必须为 JSON 对象")
    payload = manifest["signature_payload"]
    summary = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(summary, dict):
        raise ValueError("缓存签名或摘要结构无效")
    if Path(summary.get("output_root", "")).resolve() != root:
        raise ValueError("缓存输出根目录不匹配，预览不能迁移缓存")
    if values.get("residue_request") or values.get("big_thesis_request"):
        return False, False
    snapshot = values["inputs_snapshot"]
    cached_inputs = summary.get("inputs", {})
    if not isinstance(cached_inputs, dict):
        raise ValueError("缓存输入结构无效")
    for key in ("ligand_resnames", "primary_ligand_resname"):
        if snapshot.get(key) != cached_inputs.get(key):
            raise ValueError(f"缓存配体定义与冻结请求不一致：{key}")
    mappings = {"selection": "selected_analyses", "report_language": "language"}
    for key in ("selection", "start_ns", "end_ns", "max_analysis_frames", "rmsd_reference_mode",
                "multimer_mode", "generate_complex_only", "animation_max_frames", "animation_fps", "report_language"):
        if values.get(key) != payload.get(mappings.get(key, key)):
            raise ValueError(f"缓存与冻结请求参数不一致：{key}")
    definition = payload.get("analysis_definition", {})
    if not isinstance(definition, dict):
        raise ValueError("缓存科学定义结构无效")
    if definition.get("analysis_implementation_generation") != request["analysis_generation"]:
        raise ValueError("缓存科学实现版本不一致")
    expected = {(item.role, item.size_bytes, item.sha256) for item in records if not item.role.startswith("support:")}
    recorded = {(item["role"], item["size"], item["sha256"]) for item in payload["inputs"]}
    if expected != recorded:
        raise ValueError("缓存输入身份与冻结请求不一致")
    if publication is None:
        raise ValueError("产物信任验证失败")
    if _load_complete_analysis_cache(root, manifest["signature"], payload, read_only=True) is None:
        raise ValueError("完整缓存验证失败")
    return True, False


def _validate_published_request_binding(root, request, records, provenance):
    """Bind available standard publication metadata, without proving auxiliaries."""
    by_role = {item.role: item for item in records if not item.role.startswith("support:")}
    for role, field in (("topology", "tpr"), ("trajectory", "source_trajectory"),
                        ("coordinates", "input_structure"), ("energy", "energy"), ("index", "user_index")):
        expected = by_role.get(role)
        actual = getattr(provenance, field)
        if ((expected is None) != (actual is None) or
                (expected is not None and actual is not None and
                 (expected.size_bytes, expected.sha256) != (actual.size, actual.sha256))):
            raise ValueError(f"发布源输入与冻结请求不一致：{role}")
    # analysis_summary is a registered, hash-verified publication control.
    summary = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    values = request["request"]
    definition = summary["planned_analysis_definition"]["scientific_options"]
    if not isinstance(definition, Mapping) or not isinstance(summary["inputs"], Mapping):
        raise ValueError("发布科学定义或输入结构无效")
    expected_fields = {
        "analysis_implementation_generation": request["analysis_generation"],
        "selected_analyses": values["selection"],
        "time_window_ns": {"start": values["start_ns"], "end": values["end_ns"]},
        "heavy_analysis_max_frames": values["max_analysis_frames"],
        "rmsd_reference_mode": values["rmsd_reference_mode"],
        "multimer_policy": "aggregate" if values["multimer_mode"] else "monomer",
    }
    for key, expected in expected_fields.items():
        if definition.get(key) != expected:
            raise ValueError(f"发布科学定义与冻结请求不一致：{key}")
    for key in ("ligand_resnames", "primary_ligand_resname"):
        if summary["inputs"].get(key) != values["inputs_snapshot"].get(key):
            raise ValueError(f"发布配体定义与冻结请求不一致：{key}")


def copy_resume_request_as_new(
    inspection: ResumeInspection, output_dir, *, proposed_relocations=None,
    cancel_event: threading.Event | None = None, progress=None,
) -> dict[str, object]:
    """Explicit copy action, never part of inspection; source files stay immutable."""
    _check_preparation_cancel(cancel_event)
    if inspection.request is None or inspection.status not in {
        ResumeStatus.COMPLETED, ResumeStatus.PUBLISHED_RESULTS_AVAILABLE,
        ResumeStatus.RESUMABLE_EXACT, ResumeStatus.RESUMABLE_RELOCATED_INPUTS,
    }:
        raise ValueError("只有通过检查的请求可以复制")
    target = _trusted_output_dir(output_dir)
    source = Path(inspection.request["output_dir"]).resolve()
    if target == source or target.is_relative_to(source) or any(target.iterdir()):
        raise ValueError("复制为新分析必须选择不同的空输出目录")
    _check_preparation_cancel(cancel_event)
    current = inspect_resume(source, proposed_relocations=proposed_relocations,
                             cancel_event=cancel_event, progress=progress)
    _check_preparation_cancel(cancel_event)
    if (current.status not in {
        ResumeStatus.COMPLETED, ResumeStatus.PUBLISHED_RESULTS_AVAILABLE, ResumeStatus.RESUMABLE_EXACT,
        ResumeStatus.RESUMABLE_RELOCATED_INPUTS,
    } or current.request != inspection.request or current.state != inspection.state
            or current.input_checks != inspection.input_checks
            or current.checkpoint_evidence != inspection.checkpoint_evidence
            or current.pending_work != inspection.pending_work):
        raise ValueError("Source resume evidence changed after preview")
    relocations = confirmed_resume_relocations(
        current, proposed_relocations=proposed_relocations,
    )
    request = json.loads(_canonical_bytes(dict(inspection.request)))
    request["output_dir"] = str(target)
    request["created_at"] = _utc_now()
    # Preserve frozen content identities while making verified locations the
    # new request's original locations, including support input snapshots.
    replacements = {}
    for raw in request["inputs"]:
        key = input_relocation_key(InputIdentity(**raw))
        if key in relocations:
            path = relocations[key]
            replacements[raw["original_path"]] = path
            replacements[raw["resolved_path"]] = path
            raw["original_path"] = raw["resolved_path"] = path

    def rebind_inputs(value):
        if isinstance(value, dict):
            return {key: rebind_inputs(item) for key, item in value.items()}
        if isinstance(value, list):
            return [rebind_inputs(item) for item in value]
        return replacements.get(value, value) if isinstance(value, str) else value

    request["request"]["inputs_snapshot"] = rebind_inputs(request["request"]["inputs_snapshot"])
    residue = request["request"].get("residue_request")
    if isinstance(residue, dict):
        fingerprint = residue.get("topology_fingerprint")
        if isinstance(fingerprint, list) and len(fingerprint) == 3 and isinstance(fingerprint[0], str):
            # The strict auxiliary decoder binds the full fingerprint tuple.
            # Rebind only its approved location; content identity stays frozen.
            fingerprint[0] = replacements.get(fingerprint[0], fingerprint[0])
    # Only output-owned auxiliary paths are rebased.
    for key in ("residue_request", "big_thesis_request"):
        auxiliary = request["request"].get(key)
        if isinstance(auxiliary, dict):
            for field in ("output_dir", "standard_root", "selected_residue_root"):
                value = auxiliary.get(field)
                if value and Path(value).is_relative_to(source):
                    auxiliary[field] = str(target / Path(value).relative_to(source))
    request["request_digest"] = canonical_request_digest(request)
    _check_preparation_cancel(cancel_event)
    with acquire_output_lease(target, None) as lease:
        _check_preparation_cancel(cancel_event)
        # A writer can win between the empty-directory check and acquisition.
        # Only this fresh lease's own metadata may exist; never remove collisions.
        allowed = {
            target / ".analysis_cache", target / ".analysis_cache" / "resume",
            target / ".analysis_cache" / "resume" / "writer.lock",
            target / ".analysis_cache" / "resume" / "owner.json",
        }
        for path in target.rglob("*"):
            _check_preparation_cancel(cancel_event)
            _no_links(path)
            if path not in allowed:
                raise ValueError("Copy target changed during initialization")
        lease.bind_request_digest(request["request_digest"])
        _check_preparation_cancel(cancel_event)
        # Do not interrupt the request/created-state pair midway. Cancellation
        # after publication retains the matching pair; write errors retain all
        # partial evidence and propagate rather than claiming rollback.
        write_frozen_request(target, request)
        write_resume_state(target, initial_resume_state(request), lease=lease)
        _check_preparation_cancel(cancel_event)
        persisted = read_frozen_request(target)
        read_resume_state(target)
        _check_preparation_cancel(cancel_event)
    return persisted


# These adapters are deliberately Qt-free.  They are the durable boundary used
# by the GUI today and by the later batch-resume work; no QObject, callback,
# process, or display state may cross it.
_RESIDUE_REQUEST_KEYS = frozenset({
    "topology_fingerprint", "ligand_resnames", "selected_keys", "reference",
    "output_dir", "gmx", "multimer_mode", "detected_protein_chain_count",
    "multimer_detection_source", "metrics", "start_ns", "end_ns",
    "max_analysis_frames", "analyze_interactions", "contact_cutoff_nm",
    "hbond_distance_cutoff_nm", "hbond_angle_cutoff_deg",
})
_BIG_THESIS_REQUEST_KEYS = frozenset({
    "output_dir", "standard_root", "selected_residue_root", "plot_standard_rmsd",
    "plot_standard_rmsf", "plot_selected_rmsd", "plot_selected_rmsf", "unit_mode",
    "max_render_points",
})
_COMPARISON_REQUEST_KEYS = frozenset({
    "reference_dataset_id", "comparator_dataset_ids", "metrics", "output_root",
    "bootstrap_seed", "bootstrap_replicates", "block_length", "system_colors",
})


def selected_residue_request_json(request) -> dict[str, object]:
    """Serialize only stable selected-residue primitives.

    The catalog and VMD session are derived/runtime objects.  Saving either
    would allow stale atom indices or a dead process to masquerade as current
    scientific input, so they are intentionally absent.
    """
    from analysis.residue_interactions import (
        CONTACT_CUTOFF_NM, HBOND_DA_CUTOFF_NM, HBOND_DHA_ANGLE_DEG,
    )
    reference = request.reference
    return {
        "topology_fingerprint": list(request.topology_fingerprint),
        "ligand_resnames": list(request.ligand_resnames),
        "selected_keys": list(request.selected_keys),
        "reference": {"mode": reference.mode, "value": reference.value},
        "output_dir": str(request.output_dir), "gmx": request.gmx,
        "multimer_mode": request.multimer_mode,
        "detected_protein_chain_count": request.detected_protein_chain_count,
        "multimer_detection_source": request.multimer_detection_source,
        "metrics": list(request.metrics), "start_ns": request.start_ns,
        "end_ns": request.end_ns, "max_analysis_frames": request.max_analysis_frames,
        "analyze_interactions": request.analyze_interactions,
        "contact_cutoff_nm": CONTACT_CUTOFF_NM,
        "hbond_distance_cutoff_nm": HBOND_DA_CUTOFF_NM,
        "hbond_angle_cutoff_deg": HBOND_DHA_ANGLE_DEG,
    }


def big_thesis_request_json(request) -> dict[str, object]:
    return {
        "output_dir": str(request.output_dir),
        "standard_root": str(request.standard_root) if request.standard_root else None,
        "selected_residue_root": str(request.selected_residue_root) if request.selected_residue_root else None,
        "plot_standard_rmsd": request.plot_standard_rmsd,
        "plot_standard_rmsf": request.plot_standard_rmsf,
        "plot_selected_rmsd": request.plot_selected_rmsd,
        "plot_selected_rmsf": request.plot_selected_rmsf,
        "unit_mode": request.unit_mode, "max_render_points": request.max_render_points,
    }


def comparison_request_json(request) -> dict[str, object]:
    """Serialize comparison metadata outside any dataset scientific identity."""
    return {
        "reference_dataset_id": request.reference_dataset_id,
        "comparator_dataset_ids": list(request.comparator_dataset_ids),
        "metrics": list(request.metrics), "output_root": str(request.output_root),
        "bootstrap_seed": request.bootstrap_seed,
        "bootstrap_replicates": request.bootstrap_replicates,
        "block_length": request.block_length,
        "system_colors": [list(row) for row in request.system_colors],
    }


def _exact_json_object(value: object, keys: frozenset[str], name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or set(value) != keys:
        raise ValueError(f"frozen {name} schema is unsupported")
    _canonical_bytes(dict(value))
    return value


def decode_big_thesis_request(value):
    from analysis.big_thesis_plotting import BigThesisPlotRequest
    raw = _exact_json_object(value, _BIG_THESIS_REQUEST_KEYS, "Big Thesis request")
    return BigThesisPlotRequest(
        output_dir=Path(raw["output_dir"]),
        standard_root=Path(raw["standard_root"]) if raw["standard_root"] else None,
        selected_residue_root=Path(raw["selected_residue_root"]) if raw["selected_residue_root"] else None,
        plot_standard_rmsd=raw["plot_standard_rmsd"], plot_standard_rmsf=raw["plot_standard_rmsf"],
        plot_selected_rmsd=raw["plot_selected_rmsd"], plot_selected_rmsf=raw["plot_selected_rmsf"],
        unit_mode=raw["unit_mode"], max_render_points=raw["max_render_points"],
    )


def decode_comparison_request(value):
    from analysis.comparison import ComparisonRequest
    raw = _exact_json_object(value, _COMPARISON_REQUEST_KEYS, "comparison request")
    request = ComparisonRequest(
        reference_dataset_id=raw["reference_dataset_id"],
        comparator_dataset_ids=tuple(raw["comparator_dataset_ids"]), metrics=tuple(raw["metrics"]),
        output_root=Path(raw["output_root"]), bootstrap_seed=raw["bootstrap_seed"],
        bootstrap_replicates=raw["bootstrap_replicates"], block_length=raw["block_length"],
        system_colors=tuple(tuple(row) for row in raw["system_colors"]),
    )
    request.validate()
    return request


def decode_selected_residue_request(value, *, verified_topology: Path,
                                    verified_trajectory: Path, verified_coordinates: Path | None = None):
    """Reconstruct a request only from verified input paths and a fresh TPR catalog."""
    from analysis.residue_dynamics import ReferenceFrameRequest
    from analysis.residue_interactions import (
        CONTACT_CUTOFF_NM, HBOND_DA_CUTOFF_NM, HBOND_DHA_ANGLE_DEG,
    )
    from analysis.residue_selection import build_residue_catalog
    from analysis.residue_workflow import SelectedResidueWorkflowRequest
    from workflow.file_identity import _validation_checkpoint
    raw = _exact_json_object(value, _RESIDUE_REQUEST_KEYS, "selected-residue request")
    fingerprint = raw["topology_fingerprint"]
    if (not isinstance(fingerprint, list) or len(fingerprint) != 3
            or not all(isinstance(item, str) for item in (fingerprint[0], fingerprint[2]))
            or type(fingerprint[1]) is not int):
        raise ValueError("frozen selected-residue topology fingerprint is invalid")
    topology = Path(verified_topology).expanduser().resolve()
    before = hash_input("topology", topology)
    actual_fingerprint = (before.resolved_path, before.size_bytes, before.sha256)
    if tuple(fingerprint) != actual_fingerprint:
        raise ValueError("verified topology does not match frozen selected-residue fingerprint")
    _validation_checkpoint(topology)
    catalog = build_residue_catalog(topology)
    _validation_checkpoint(topology)
    if catalog.warning or not catalog.entries:
        raise ValueError("verified topology cannot reconstruct a trusted residue catalog")
    keys = raw["selected_keys"]
    if not isinstance(keys, list) or not keys or not all(isinstance(key, str) for key in keys) or len(set(keys)) != len(keys):
        raise ValueError("frozen selected-residue keys are invalid")
    by_key: dict[str, list[object]] = {}
    for entry in catalog.entries:
        by_key.setdefault(entry.key, []).append(entry)
    if any(len(by_key.get(key, ())) != 1 for key in keys):
        raise ValueError("frozen selected-residue key is missing or ambiguous in verified topology")
    after = hash_input("topology", topology)
    if (after.resolved_path, after.size_bytes, after.sha256) != actual_fingerprint:
        raise ResumeInputRaceError(topology)
    reference = raw["reference"]
    if not isinstance(reference, Mapping) or set(reference) != {"mode", "value"}:
        raise ValueError("frozen selected-residue reference is invalid")
    # Interaction cutoffs are frozen for auditability.  The current workflow
    # uses these module constants; a divergent stored value must not be ignored.
    if (raw["contact_cutoff_nm"] != CONTACT_CUTOFF_NM
            or raw["hbond_distance_cutoff_nm"] != HBOND_DA_CUTOFF_NM
            or raw["hbond_angle_cutoff_deg"] != HBOND_DHA_ANGLE_DEG):
        raise ValueError("frozen interaction thresholds are unsupported by this implementation")
    return SelectedResidueWorkflowRequest(
        topology=topology, trajectory=Path(verified_trajectory).expanduser().resolve(),
        coordinates=Path(verified_coordinates).expanduser().resolve() if verified_coordinates else None,
        ligand_resnames=tuple(raw["ligand_resnames"]), catalog=catalog, selected_keys=tuple(keys),
        reference=ReferenceFrameRequest(**dict(reference)), topology_fingerprint=actual_fingerprint,
        active_vmd_pid=None, active_vmd_mode=None, active_vmd_signature=None,
        active_vmd_manifest=None, active_vmd_topology_fingerprint=None,
        output_dir=Path(raw["output_dir"]), gmx=raw["gmx"], multimer_mode=raw["multimer_mode"],
        detected_protein_chain_count=raw["detected_protein_chain_count"],
        multimer_detection_source=raw["multimer_detection_source"], metrics=tuple(raw["metrics"]),
        start_ns=raw["start_ns"], end_ns=raw["end_ns"],
        max_analysis_frames=raw["max_analysis_frames"], analyze_interactions=raw["analyze_interactions"],
    )
