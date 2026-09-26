"""Deterministic, Qt-free run identity and full-file input provenance."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from analysis.result_model import freeze_json, thaw_json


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


def canonical_json(value: object) -> str:
    """Encode JSON values deterministically, rejecting lossy/non-finite values."""
    return json.dumps(thaw_json(freeze_json(value)), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def digest_json(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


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
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
    relative_path: str
    sha256: str
    size: int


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


def build_run_provenance(*, root: Path, project_id: str, workflow_version: str,
                         analysis_version: str, tpr: Path, source_trajectory: Path,
                         analysis_trajectory: Path, system_atom_count: int,
                         object_registry: Mapping, input_structure: Path | None = None,
                         trajectory_frames: int | None = None,
                         start_ps: float | None = None, end_ps: float | None = None,
                         execution_id: str | None = None,
                         generated_at: str | None = None) -> RunProvenance:
    """Snapshot existing inputs; callers must keep files stable during hashing.

    Paths may be absolute or relative to root. Execution overrides are preserved
    verbatim for reproducible tests; defaults identify this particular execution.
    """
    root = Path(root).resolve()

    def file_provenance(path: Path) -> FileProvenance:
        relative = normalize_relative_path(root, path)
        resolved = root / relative
        return FileProvenance(relative, hash_file_sha256(resolved), resolved.stat().st_size)

    structure_file = file_provenance(input_structure) if input_structure is not None else None
    tpr_file = file_provenance(tpr)
    source_file = file_provenance(source_trajectory)
    analysis_file = file_provenance(analysis_trajectory)
    registry_digest = digest_json(object_registry)
    run_id = build_run_id(
        identity_schema_version=1, tpr_sha256=tpr_file.sha256,
        source_trajectory_sha256=source_file.sha256,
        analysis_trajectory_sha256=analysis_file.sha256,
        start_ps=start_ps, end_ps=end_ps, system_atom_count=system_atom_count,
        object_registry_digest=registry_digest,
    )
    return RunProvenance(
        schema_version=1, run_id=run_id, project_id=project_id,
        workflow_version=workflow_version, analysis_version=analysis_version,
        input_structure=structure_file, tpr=tpr_file, source_trajectory=source_file,
        analysis_trajectory=analysis_file, system_atom_count=system_atom_count,
        trajectory_frames=trajectory_frames, start_ps=start_ps, end_ps=end_ps,
        object_registry_digest=registry_digest,
        execution_id=str(uuid4()) if execution_id is None else execution_id,
        generation_timestamp=datetime.now(timezone.utc).isoformat() if generated_at is None else generated_at,
    )
