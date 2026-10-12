"""Deterministic, Qt-free run identity and full-file input provenance."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, fields
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from uuid import uuid4



# These names are intentionally separate from the historical run/result
# identity.  A scientific definition changes when an observable or its
# preprocessing changes; execution and presentation are orthogonal layers.
AnalysisDefinitionDigest = str
ExecutionDigest = str
PresentationDigest = str


@dataclass(frozen=True)
class PlannedAnalysisDefinition:
    """Scientific request known before any analysis command is executed.

    The payload is deliberately kept as JSON-compatible data so the existing
    provenance/result architecture remains the single source of truth.  A
    separate wrapper prevents a requested option from being confused with an
    observed command or trajectory property.
    """

    payload: Mapping[str, object]
    schema_version: int = 1

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": int(self.schema_version),
            "kind": "PlannedAnalysisDefinition",
            "payload": dict(self.payload),
        }


@dataclass(frozen=True)
class RealizedAnalysisDefinition:
    """Scientific identity observed after preprocessing and command execution."""

    payload: Mapping[str, object]
    schema_version: int = 1

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": int(self.schema_version),
            "kind": "RealizedAnalysisDefinition",
            "payload": dict(self.payload),
        }


def planned_analysis_definition_digest(
    definition: PlannedAnalysisDefinition | Mapping[str, object],
) -> AnalysisDefinitionDigest:
    """Digest a planned scientific definition before expensive execution."""

    value = definition.to_dict() if isinstance(definition, PlannedAnalysisDefinition) else {
        "schema_version": 1,
        "kind": "PlannedAnalysisDefinition",
        "payload": dict(definition),
    }
    return analysis_definition_digest(value)


def realized_analysis_definition_digest(
    definition: RealizedAnalysisDefinition | Mapping[str, object],
) -> AnalysisDefinitionDigest:
    """Digest realized command/trajectory evidence bound to numeric outputs."""

    value = definition.to_dict() if isinstance(definition, RealizedAnalysisDefinition) else {
        "schema_version": 1,
        "kind": "RealizedAnalysisDefinition",
        "payload": dict(definition),
    }
    return analysis_definition_digest(value)


def _canonical_shape(value: object) -> tuple[bool, int]:
    """Strictly validate without copying and estimate a safe whole-string bound."""
    active: set[int] = set()
    estimated_bytes = 0

    def add_estimate(amount: int) -> None:
        nonlocal estimated_bytes
        if estimated_bytes <= 1_000_000:
            estimated_bytes += amount

    def validate(item: object) -> bool:
        """Validate without copying; report whether stdlib iterencode can handle it."""
        if isinstance(item, Mapping):
            if id(item) in active:
                raise ValueError("Cyclic JSON value")
            active.add(id(item))
            if any(not isinstance(key, str) for key in item):
                raise TypeError("JSON object keys must be strings")
            add_estimate(2 + len(item))
            standard = isinstance(item, dict)
            for key, child in item.items():
                add_estimate(6 * len(key) + 3)
                standard = validate(child) and standard
            active.remove(id(item))
            return standard
        if isinstance(item, (list, tuple)):
            if id(item) in active:
                raise ValueError("Cyclic JSON value")
            active.add(id(item))
            add_estimate(2 + len(item))
            standard = True
            for child in item:
                standard = validate(child) and standard
            active.remove(id(item))
            return standard
        if item is None or type(item) in (str, bool, int):
            if type(item) is str:
                add_estimate(6 * len(item) + 2)
            elif item is None:
                add_estimate(4)
            elif type(item) is bool:
                add_estimate(5)
            elif estimated_bytes <= 1_000_000:
                add_estimate(len(str(item)))
            return True
        if type(item) is float:
            if not math.isfinite(item):
                raise ValueError("JSON numbers must be finite")
            add_estimate(25)
            return True
        raise TypeError(f"Unsupported JSON value: {type(item).__name__}")

    standard = validate(value)
    return standard, estimated_bytes


def iter_canonical_json(value: object) -> Iterator[str]:
    """Yield legacy canonical JSON in bounded text chunks without copying the tree.

    Mappings (including frozen mappings), lists and tuples are validated before
    encoding; keys must be strings and leaves exact JSON scalar types. Non-finite
    floats, cycles and unsupported objects fail. Chunks use legacy sorted-key,
    compact encoding; UTF-8 errors surface when callers encode the text.
    """
    def emit(text: str) -> Iterator[str]:
        for offset in range(0, len(text), 65536):
            yield text[offset:offset + 65536]

    standard, estimated_bytes = _canonical_shape(value)
    active: set[int] = set()

    def encode(item: object) -> Iterator[str]:
        if isinstance(item, Mapping):
            if id(item) in active:
                raise ValueError("Cyclic JSON value")
            active.add(id(item))
            if any(not isinstance(key, str) for key in item):
                raise TypeError("JSON object keys must be strings")
            yield "{"
            for index, key in enumerate(sorted(item)):
                if index:
                    yield ","
                yield from emit(json.dumps(key, ensure_ascii=False))
                yield ":"
                yield from encode(item[key])
            yield "}"
            active.remove(id(item))
        elif isinstance(item, (list, tuple)):
            if id(item) in active:
                raise ValueError("Cyclic JSON value")
            active.add(id(item))
            yield "["
            for index, child in enumerate(item):
                if index:
                    yield ","
                yield from encode(child)
            yield "]"
            active.remove(id(item))
        elif item is None or type(item) in (str, bool, int):
            yield from emit(json.dumps(item, ensure_ascii=False, allow_nan=False))
        elif type(item) is float:
            if not math.isfinite(item):
                raise ValueError("JSON numbers must be finite")
            yield json.dumps(item, allow_nan=False)
        else:
            raise TypeError(f"Unsupported JSON value: {type(item).__name__}")

    parts: list[str] = []
    size = 0
    encoder = json.JSONEncoder(sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False, allow_nan=False)
    # The C encoder is faster for modest built-in trees; the one-megabyte
    # conservative bound keeps its whole-string allocation controlled.
    fragments = ([encoder.encode(value)] if standard and estimated_bytes <= 1_000_000
                 else encoder.iterencode(value) if standard else encode(value))
    for fragment in fragments:
        for bounded in emit(fragment):
            if size + len(bounded) > 65536 and parts:
                yield "".join(parts)
                parts.clear()
                size = 0
            parts.append(bounded)
            size += len(bounded)
    if parts:
        yield "".join(parts)


def canonical_json(value: object) -> str:
    """Return exactly the legacy canonical JSON string for strict JSON data."""
    return "".join(iter_canonical_json(value))


def digest_json(value: object) -> str:
    hasher = hashlib.sha256()
    for chunk in iter_canonical_json(value):
        hasher.update(chunk.encode("utf-8"))
    return hasher.hexdigest()


def analysis_definition_digest(payload: object) -> AnalysisDefinitionDigest:
    """Digest only scientific inputs, selections, policies, and observables."""
    return digest_json({
        "digest_schema": 1,
        "kind": "AnalysisDefinitionDigest",
        "payload": payload,
    })


def execution_digest(payload: object) -> ExecutionDigest:
    """Digest executable/build/backend/resource identity used for execution."""
    return digest_json({
        "digest_schema": 1,
        "kind": "ExecutionDigest",
        "payload": payload,
    })


def presentation_digest(payload: object) -> PresentationDigest:
    """Digest report/figure presentation settings only."""
    return digest_json({
        "digest_schema": 1,
        "kind": "PresentationDigest",
        "payload": payload,
    })


@dataclass(frozen=True)
class AnalysisDigestSet:
    """The three identity layers persisted with an analysis publication."""

    analysis_definition_digest: AnalysisDefinitionDigest
    execution_digest: ExecutionDigest
    presentation_digest: PresentationDigest

    def to_dict(self) -> dict[str, str]:
        return {
            "analysis_definition_digest": self.analysis_definition_digest,
            "execution_digest": self.execution_digest,
            "presentation_digest": self.presentation_digest,
        }


def hash_file_sha256(path: Path) -> str:
    """Hash every byte, including large-file interiors, in 1 MiB chunks."""
    from workflow.file_identity import exact_sha256

    return exact_sha256(Path(path))


def normalize_relative_path(root: Path, path: Path) -> str:
    """Resolve root-relative inputs and symlinks; reject root escapes."""
    root = Path(root).resolve()
    path = Path(path)
    resolved = (path if path.is_absolute() else root / path).resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError(f"Path is outside provenance root: {path}") from exc


def build_run_id(*, identity_schema_version: int = 1, tpr_sha256: str,
                 source_trajectory_sha256: str, analysis_trajectory_sha256: str,
                 start_ps: float | None, end_ps: float | None,
                 system_atom_count: int, object_registry_digest: str) -> str:
    """Hash exactly the identity contract, never paths or execution metadata."""
    return digest_json({
        "identity_schema_version": identity_schema_version,
        "tpr_sha256": tpr_sha256,
        "source_trajectory_sha256": source_trajectory_sha256,
        "analysis_trajectory_sha256": analysis_trajectory_sha256,
        "start_ps": start_ps,
        "end_ps": end_ps,
        "system_atom_count": system_atom_count,
        "object_registry_digest": object_registry_digest,
    })


@dataclass(frozen=True)
class FileProvenance:
    """A file identity plus a safe, role-scoped location hint.

    The original three positional fields remain in their historical order so
    schema-1 callers can still construct root-scoped records directly.
    """

    relative_path: str | None
    sha256: str
    size: int
    path_scope: str = "root"
    logical_path: str | None = None

    def __post_init__(self):
        if self.path_scope not in {"root", "external_input"}:
            raise ValueError(f"Unknown file provenance path scope: {self.path_scope}")
        if not isinstance(self.sha256, str) or re.fullmatch(r"[0-9a-f]{64}", self.sha256) is None:
            raise ValueError("File provenance sha256 must be a lowercase SHA-256 digest")
        if type(self.size) is not int or self.size < 0:
            raise ValueError("File provenance size must be a non-negative integer")
        if self.path_scope == "root":
            if not isinstance(self.relative_path, str) or not self.relative_path:
                raise ValueError("Root-scoped provenance requires a relative_path")
            _validate_safe_relative_path(self.relative_path)
            if self.logical_path is not None:
                raise ValueError("Root-scoped provenance cannot carry logical_path")
        else:
            if self.relative_path is not None:
                raise ValueError("External input provenance cannot carry relative_path")
            _validate_logical_basename(self.logical_path)

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> "FileProvenance":
        """Read schema-1 records as root-scoped and reject unknown scopes."""
        data = dict(value)
        data.setdefault("path_scope", "root")
        data.setdefault("relative_path", None)
        data.setdefault("logical_path", None)
        return cls(**data)

    def to_dict(self) -> dict[str, object]:
        value: dict[str, object] = {
            "path_scope": self.path_scope,
            "sha256": self.sha256,
            "size": self.size,
        }
        if self.path_scope == "root":
            value["relative_path"] = self.relative_path
        else:
            value["logical_path"] = self.logical_path
        return value


@dataclass(frozen=True)
class RunProvenance:
    schema_version: int
    run_id: str
    project_id: str
    workflow_version: str
    analysis_version: str
    input_structure: FileProvenance | None
    tpr: FileProvenance
    source_trajectory: FileProvenance
    analysis_trajectory: FileProvenance
    system_atom_count: int
    trajectory_frames: int | None
    start_ps: float | None
    end_ps: float | None
    object_registry_digest: str
    execution_id: str
    generation_timestamp: str
    energy: FileProvenance | None = None
    user_index: FileProvenance | None = None

    def __post_init__(self):
        if self.schema_version not in {1, 2, 3}:
            raise ValueError(f"Unsupported run provenance schema version: {self.schema_version}")
        for name in ("input_structure", "tpr", "source_trajectory", "analysis_trajectory", "energy", "user_index"):
            value = getattr(self, name)
            if value is None and name in {"tpr", "source_trajectory", "analysis_trajectory"}:
                raise ValueError(f"{name} provenance is required")
            if value is not None and not isinstance(value, FileProvenance):
                if not isinstance(value, Mapping):
                    raise TypeError(f"{name} must be FileProvenance or a mapping")
                object.__setattr__(self, name, FileProvenance.from_dict(value))
        if self.schema_version == 1 and any(
            record is not None and record.path_scope != "root"
            for record in (self.input_structure, self.tpr, self.source_trajectory, self.analysis_trajectory)
        ):
            raise ValueError("Schema-1 run provenance cannot contain external input scope")
        if self.analysis_trajectory.path_scope != "root":
            raise ValueError("analysis_trajectory provenance must be root-scoped")
        if self.schema_version < 3 and (self.energy is not None or self.user_index is not None):
            raise ValueError("Energy/user index provenance requires schema 3")

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> "RunProvenance":
        return cls(**dict(value))

    def to_dict(self) -> dict[str, object]:
        value = {field.name: getattr(self, field.name) for field in fields(self)}
        for name in ("input_structure", "tpr", "source_trajectory", "analysis_trajectory", "energy", "user_index"):
            record = value[name]
            value[name] = None if record is None else record.to_dict()
        if self.schema_version < 3:
            value.pop("energy")
            value.pop("user_index")
        return value


def _validate_safe_relative_path(value: str) -> None:
    parts = value.split("/")
    if (value.startswith("/") or "\\" in value or ":" in value
            or any(part in ("", ".", "..") for part in parts)):
        raise ValueError(f"Unsafe root-relative provenance path: {value}")


def _validate_logical_basename(value: object) -> None:
    if (not isinstance(value, str) or not value or value in {".", ".."}
            or "/" in value or "\\" in value or ":" in value
            or any(ord(char) < 32 for char in value)):
        raise ValueError("External input logical_path must be a sanitized basename")


def _snapshot_file(resolved: Path, *, relative: str | None) -> FileProvenance:
    from workflow.file_identity import _stamp

    before = _stamp(resolved)
    digest = hash_file_sha256(resolved)
    after = _stamp(resolved)
    if before != after:
        raise OSError(f"File changed during provenance hashing: {resolved}")
    if relative is None:
        return FileProvenance(None, digest, after[3], path_scope="external_input",
                              logical_path=resolved.name)
    return FileProvenance(relative, digest, after[3])


def build_external_scientific_input_provenance(root: Path, path: Path) -> FileProvenance:
    """Content identity of a selected source; its location is only a hint."""
    root = Path(root).resolve()
    path = Path(path)
    resolved = (path if path.is_absolute() else root / path).resolve()
    # Keep historical root hints when possible, without requiring containment.
    try:
        relative = resolved.relative_to(root).as_posix()
    except ValueError:
        relative = None
    return _snapshot_file(resolved, relative=relative)


def build_root_scoped_artifact_provenance(root: Path, path: Path) -> FileProvenance:
    """Generated artifacts never share the external scientific input policy."""
    from .artifact_manifest import _root, _safe_path

    root = _root(root)
    resolved = _safe_path(root, path)
    return _snapshot_file(resolved, relative=normalize_relative_path(root, resolved))


def build_run_provenance(*, root: Path, project_id: str, workflow_version: str,
                         analysis_version: str, tpr: Path, source_trajectory: Path,
                         analysis_trajectory: Path, system_atom_count: int,
                         object_registry: Mapping, input_structure: Path | None = None,
                         trajectory_frames: int | None = None,
                         start_ps: float | None = None, end_ps: float | None = None,
                         execution_id: str | None = None,
                         generated_at: str | None = None,
                         energy: Path | None = None, user_index: Path | None = None) -> RunProvenance:
    """Snapshot existing inputs; callers must keep files stable during hashing.

    Paths may be absolute or relative to root. Execution overrides are preserved
    verbatim for reproducible tests; defaults identify this particular execution.
    """
    # Do not resolve away generated-root symlinks before the strict builder.
    root = Path(root).absolute()

    structure_file = build_external_scientific_input_provenance(root, input_structure) if input_structure is not None else None
    tpr_file = build_external_scientific_input_provenance(root, tpr)
    source_file = build_external_scientific_input_provenance(root, source_trajectory)
    analysis_file = build_root_scoped_artifact_provenance(root, analysis_trajectory)
    registry_digest = digest_json(object_registry)
    run_id = build_run_id(
        identity_schema_version=1, tpr_sha256=tpr_file.sha256,
        source_trajectory_sha256=source_file.sha256,
        analysis_trajectory_sha256=analysis_file.sha256,
        start_ps=start_ps, end_ps=end_ps, system_atom_count=system_atom_count,
        object_registry_digest=registry_digest,
    )
    return RunProvenance(
        schema_version=3, run_id=run_id, project_id=project_id,
        workflow_version=workflow_version, analysis_version=analysis_version,
        input_structure=structure_file, tpr=tpr_file, source_trajectory=source_file,
        analysis_trajectory=analysis_file, system_atom_count=system_atom_count,
        trajectory_frames=trajectory_frames, start_ps=start_ps, end_ps=end_ps,
        object_registry_digest=registry_digest,
        execution_id=str(uuid4()) if execution_id is None else execution_id,
        generation_timestamp=datetime.now(timezone.utc).isoformat() if generated_at is None else generated_at,
        energy=build_external_scientific_input_provenance(root, energy) if energy is not None else None,
        user_index=build_external_scientific_input_provenance(root, user_index) if user_index is not None else None,
    )
