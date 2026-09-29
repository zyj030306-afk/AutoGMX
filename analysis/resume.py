"""Durable, Qt-free request metadata for interrupted analysis runs.

This module intentionally records execution requests without interpreting
scientific results or command checkpoints.  Later resume stages build on this
small, fail-closed persistence boundary.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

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
    """Raised by future cancellable input inspection work."""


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
