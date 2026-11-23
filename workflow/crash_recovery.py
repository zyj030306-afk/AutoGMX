"""Fail-closed topology recovery classification and durable evidence.

The classifier in this module is deliberately side-effect free.  Report
publication is a separate operation so callers can classify staged data
without touching either the staged or production topology trees.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from pathlib import Path
from typing import Any, Iterable, Mapping

from analysis.artifact_manifest import atomic_write_json


class RecoveryClassification(str, Enum):
    """Only ``METADATA_ONLY`` is safe to adopt as an orphaned topology."""

    METADATA_ONLY = "METADATA_ONLY"
    SCIENTIFIC_DIFFERENCE = "SCIENTIFIC_DIFFERENCE"
    UNRESOLVED = "UNRESOLVED"


_NONSCIENTIFIC_KEYS = {
    "component_label",
    "label",
    "warning",
    "warnings",
    "uncertainty_basis",
    "chemical_state_uncertainty",
    "source",
    "status",
    "buffer_parameterization_report",
    "schema_version",
    # Recovery compares the requested scientific identity and actual topology
    # files. This provenance digest also depends on transient staging paths
    # and raw GROMACS comments, which change on an equivalent rebuild.
    "artifact_scientific_identity",
    # Runtime identity and timing are evidence about one execution, not about
    # the installed molecular system.
    "run_id",
    "execution_id",
    "pid",
    "process_id",
    "host",
    "hostname",
    "cwd",
    "working_directory",
    "created_at",
    "created_at_utc",
    "generated_at",
    "generated_at_utc",
    "updated_at",
    "updated_at_utc",
    "timestamp",
    "timestamp_utc",
    "elapsed_seconds",
    "duration_seconds",
}


@dataclass(frozen=True)
class TopologyRecoveryDecision:
    """A complete, serializable decision about an orphaned topology tree."""

    classification: RecoveryClassification
    reason: str
    artifact_mismatches: tuple[str, ...] = ()
    first_scientific_difference: Mapping[str, Any] | None = None
    error: str | None = None
    actual_topology_root: str | None = None
    rebuilt_topology_root: str | None = None

    @property
    def recoverable(self) -> bool:
        return self.classification is RecoveryClassification.METADATA_ONLY

    def to_report(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "classification": self.classification.value,
            "recoverable": self.recoverable,
            "reason": self.reason,
            "artifact_mismatches": list(self.artifact_mismatches),
            "first_scientific_difference": self.first_scientific_difference,
            "error": self.error,
            "actual_topology_root": self.actual_topology_root,
            "rebuilt_topology_root": self.rebuilt_topology_root,
        }


def _validated_dependencies(value: Mapping[str, Any]) -> None:
    dependencies = value.get("topology_dependencies")
    if not isinstance(dependencies, list):
        raise ValueError("topology_dependencies must be a list")
    for item in dependencies:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("topology_dependencies entries must be non-empty strings")
        candidate = Path(item)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ValueError(f"unsafe topology dependency path: {item}")


def _validate_topology_shape(value: Mapping[str, Any]) -> None:
    _validated_dependencies(value)
    if value.get("solution_topology") is not None and not isinstance(value["solution_topology"], Mapping):
        raise ValueError("solution_topology must be a mapping or null")
    for key in ("solution_topologies", "buffer_topologies", "ligands"):
        if key not in value:
            continue
        collection = value[key]
        if not isinstance(collection, list) or any(
            not isinstance(item, Mapping) for item in collection
        ):
            raise ValueError(f"{key} must be a list of mappings")


def _validate_json_value(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"non-finite number at {path}")
        return
    if isinstance(value, Mapping):
        for key, child in value.items():
            if not isinstance(key, str):
                raise ValueError(f"non-string mapping key at {path}")
            _validate_json_value(child, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _validate_json_value(child, f"{path}[{index}]")
        return
    raise ValueError(f"unsupported metadata value at {path}: {type(value).__name__}")


def _normalize_paths(
    value: Any,
    *,
    topology_root: Path,
    project_root: Path,
) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _normalize_paths(
                child,
                topology_root=topology_root,
                project_root=project_root,
            )
            for key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [
            _normalize_paths(
                child,
                topology_root=topology_root,
                project_root=project_root,
            )
            for child in value
        ]
    if isinstance(value, str):
        text = value.replace("\\", "/")
        roots = (
            (str(topology_root.resolve()).replace("\\", "/"), "${TOPOLOGY}"),
            (str(project_root.resolve()).replace("\\", "/"), "${PROJECT}"),
        )
        for prefix, token in roots:
            if text == prefix or text.startswith(prefix + "/"):
                return token + text[len(prefix):]
        return text
    return value


def canonical_topology_metadata(
    value: Mapping[str, Any],
    *,
    topology_root: Path,
    project_root: Path,
    scientific_only: bool,
    require_dependencies: bool = False,
) -> Any:
    """Return deterministic metadata with run-local path prefixes removed."""
    if not isinstance(value, Mapping):
        raise ValueError("topology metadata must be a mapping")
    _validate_json_value(value)
    if require_dependencies:
        _validate_topology_shape(value)
    normalized = _normalize_paths(
        value,
        topology_root=Path(topology_root),
        project_root=Path(project_root),
    )

    def project(item: Any) -> Any:
        if isinstance(item, Mapping):
            return {
                key: project(item[key])
                for key in sorted(item)
                if not scientific_only or key not in _NONSCIENTIFIC_KEYS
            }
        if isinstance(item, list):
            return [project(child) for child in item]
        return item

    return project(normalized)


def first_value_difference(
    left: Any,
    right: Any,
    path: str = "$.",
) -> dict[str, Any] | None:
    """Return a bounded description of the first deterministic difference."""
    if type(left) is not type(right) and left != right:
        return {"path": path, "actual": left, "rebuilt": right}
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        for key in sorted(set(left) | set(right)):
            if key not in left or key not in right:
                return {
                    "path": f"{path}{key}",
                    "actual": left.get(key, "<missing>"),
                    "rebuilt": right.get(key, "<missing>"),
                }
            difference = first_value_difference(left[key], right[key], f"{path}{key}.")
            if difference:
                return difference
        return None
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        for index, (old, new) in enumerate(zip(left, right)):
            difference = first_value_difference(old, new, f"{path}[{index}].")
            if difference:
                return difference
        if len(left) != len(right):
            return {
                "path": path,
                "actual_length": len(left),
                "rebuilt_length": len(right),
                "actual_extra": list(left[len(right):len(right) + 8]),
                "rebuilt_extra": list(right[len(left):len(left) + 8]),
            }
        return None
    if left != right:
        return {"path": path.rstrip("."), "actual": left, "rebuilt": right}
    return None


def classify_topology_recovery(
    actual_metadata: Any,
    rebuilt_metadata: Any,
    *,
    actual_topology_root: Path,
    rebuilt_topology_root: Path,
    actual_project_root: Path | None = None,
    rebuilt_project_root: Path | None = None,
    artifact_mismatches: Iterable[str] = (),
    comparison_error: str | None = None,
) -> TopologyRecoveryDecision:
    """Classify staged topology evidence without changing any filesystem state."""
    actual_root = Path(actual_topology_root).resolve()
    rebuilt_root = Path(rebuilt_topology_root).resolve()
    mismatches = tuple(sorted({str(item) for item in artifact_mismatches}))
    if comparison_error:
        return TopologyRecoveryDecision(
            RecoveryClassification.UNRESOLVED,
            "Topology evidence could not be compared safely.",
            artifact_mismatches=mismatches,
            error=str(comparison_error),
            actual_topology_root=str(actual_root),
            rebuilt_topology_root=str(rebuilt_root),
        )
    try:
        actual = canonical_topology_metadata(
            actual_metadata,
            topology_root=actual_root,
            project_root=actual_project_root or actual_root.parent,
            scientific_only=True,
            require_dependencies=True,
        )
        rebuilt = canonical_topology_metadata(
            rebuilt_metadata,
            topology_root=rebuilt_root,
            project_root=rebuilt_project_root or rebuilt_root.parent,
            scientific_only=True,
            require_dependencies=True,
        )
    except (OSError, TypeError, ValueError) as exc:
        return TopologyRecoveryDecision(
            RecoveryClassification.UNRESOLVED,
            "Topology metadata is malformed or unsafe.",
            artifact_mismatches=mismatches,
            error=f"{type(exc).__name__}: {exc}",
            actual_topology_root=str(actual_root),
            rebuilt_topology_root=str(rebuilt_root),
        )
    difference = first_value_difference(actual, rebuilt)
    if mismatches or difference is not None:
        return TopologyRecoveryDecision(
            RecoveryClassification.SCIENTIFIC_DIFFERENCE,
            "Scientific topology content differs from the staged rebuild.",
            artifact_mismatches=mismatches,
            first_scientific_difference=difference,
            actual_topology_root=str(actual_root),
            rebuilt_topology_root=str(rebuilt_root),
        )
    return TopologyRecoveryDecision(
        RecoveryClassification.METADATA_ONLY,
        "Only runtime or presentation metadata differs; scientific topology content matches.",
        actual_topology_root=str(actual_root),
        rebuilt_topology_root=str(rebuilt_root),
    )


def write_topology_recovery_report(
    path: Path,
    decision: TopologyRecoveryDecision,
) -> Path:
    """Atomically publish a decision outside both compared topology trees."""
    output = Path(path).resolve()
    for raw_root in (decision.actual_topology_root, decision.rebuilt_topology_root):
        if raw_root and output.is_relative_to(Path(raw_root).resolve()):
            raise ValueError("recovery report must not be written inside a topology tree")
    atomic_write_json(output, decision.to_report())
    return output
