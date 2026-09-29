"""Durable, Qt-free request metadata for interrupted analysis runs.

This module intentionally records execution requests without interpreting
scientific results or command checkpoints.  Later resume stages build on this
small, fail-closed persistence boundary.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import threading

from analysis.artifact_manifest import atomic_write_json
from analysis.scientific_identity import ANALYSIS_IMPLEMENTATION_GENERATION


_REQUEST_FILENAME = "request.json"
_STATE_FILENAME = "state.json"
_REQUEST_KEYS = frozenset({
    "schema_version", "mode", "created_at", "software", "analysis_generation",
    "output_dir", "inputs", "request", "request_digest",
})
_STATE_KEYS = frozenset({"schema_version", "request_digest", "state"})


class ResumeStatus(str, Enum):
    RESUMABLE_EXACT = "resumable_exact"
    RESUMABLE_RELOCATED_INPUTS = "resumable_relocated_inputs"
    COMPLETED = "completed"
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


_INPUT_CHUNK_BYTES = 1024 * 1024
_INPUT_EXACT = "exact"
_INPUT_MISSING = "missing"
_INPUT_CHANGED = "changed"
_INPUT_RELOCATED = "relocated"


@dataclass(frozen=True)
class _CachedInput:
    identity: InputIdentity
    stat_identity: tuple[int, int, int, int]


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
    digest = hashlib.sha256()
    bytes_read = 0
    try:
        with path.open("rb") as source:
            while True:
                # Check before the next read, so cancellation never consumes
                # another bounded chunk after a callback asks us to stop.
                if cancel_event is not None and cancel_event.is_set():
                    raise ResumeCancelled("input identity hashing cancelled")
                chunk = source.read(_INPUT_CHUNK_BYTES)
                if not chunk:
                    break
                digest.update(chunk)
                bytes_read += len(chunk)
                if progress is not None:
                    progress(path, bytes_read, initial_size)
    except FileNotFoundError as exc:
        raise ResumeInputRaceError(path) from exc
    except OSError as exc:
        raise ValueError(f"Unable to read input file: {path}") from exc
    try:
        resolved_after, after = _validated_input_path(path)
    except FileNotFoundError as exc:
        raise ResumeInputRaceError(path) from exc
    if (
        bytes_read != initial_size
        or resolved_after != resolved_before
        or _input_stat_identity(after) != _input_stat_identity(before)
    ):
        raise ResumeInputRaceError(path)
    return InputIdentity(role, str(path), resolved_after, bytes_read, digest.hexdigest())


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
    entry = cached.get(resolved_path)
    if entry is not None:
        if entry.stat_identity != _input_stat_identity(observed):
            raise ResumeInputRaceError(path)
        return entry.identity
    identity = hash_input(role, path, cancel_event=cancel_event, progress=progress)
    final_path, final_stat = _validated_input_path(path)
    if final_path != resolved_path or _input_stat_identity(final_stat) != _input_stat_identity(observed):
        raise ResumeInputRaceError(path)
    cached[resolved_path] = _CachedInput(identity, _input_stat_identity(final_stat))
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
    for record in records:
        original = Path(record.original_path)
        try:
            checks.append(_check_input_identity(
                record, original, relocated=False,
                cancel_event=cancel_event, progress=progress, cached=cached,
            ))
        except FileNotFoundError:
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
    if set(value) != _STATE_KEYS or type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("Unsupported resume state schema")
    _digest(value["request_digest"], "state request_digest")
    if value["request_digest"] != request["request_digest"]:
        raise ValueError("state request_digest does not match request")
    _nonblank(value["state"], "state")
    return dict(value)


def initial_resume_state(request):
    request = _validate_request(request)
    return {"schema_version": 1, "request_digest": request["request_digest"], "state": "prepared"}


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


def write_resume_state(output_dir, state) -> None:
    root = _trusted_output_dir(output_dir)
    request = read_frozen_request(root)
    state = _validate_state(state, request)
    atomic_write_json(_metadata_path(root, _STATE_FILENAME), state)


def _inspection(status: ResumeStatus, message: str, *, request=None, state=None) -> ResumeInspection:
    return ResumeInspection(status, request, state, (), (), (), message)


def inspect_resume(output_dir, *, proposed_relocations=None, progress=None, cancel_event=None) -> ResumeInspection:
    """Inspect only persisted resume metadata; never write or acquire a lock."""
    del proposed_relocations, progress, cancel_event  # consumed by later input-inspection stages
    try:
        request = read_frozen_request(output_dir)
    except (FileNotFoundError, OSError, TypeError, ValueError) as exc:
        status = ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY if "Symlink or reparse" in str(exc) or "Output directory" in str(exc) else ResumeStatus.CORRUPT_RESUME_MANIFEST
        return _inspection(status, str(exc))
    if request["analysis_generation"] != ANALYSIS_IMPLEMENTATION_GENERATION:
        return _inspection(ResumeStatus.SCIENTIFIC_MISMATCH, "Analysis implementation generation differs", request=request)
    root = _trusted_output_dir(output_dir)
    path = _metadata_path(root, _STATE_FILENAME)
    if not path.exists():
        return _inspection(ResumeStatus.RESUMABLE_EXACT, "Frozen request is valid", request=request)
    try:
        state = _validate_state(json.loads(path.read_text(encoding="utf-8")), request)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _inspection(ResumeStatus.CORRUPT_RESUME_MANIFEST, str(exc), request=request)
    if state["state"] == "completed":
        return _inspection(ResumeStatus.COMPLETED, "Analysis is already completed", request=request, state=state)
    return _inspection(ResumeStatus.RESUMABLE_EXACT, "Frozen request is valid", request=request, state=state)
