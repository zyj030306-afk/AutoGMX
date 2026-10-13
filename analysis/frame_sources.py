"""Descriptive, evidence-backed frame sources for Analysis reports.

This module does not change observable routing.  It reports the command's
effective trajectory and never substitutes an estimated frame count for one
measured from a materialized artifact.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence


_IMPORTANT = {
    "rmsd", "rmsf", "sasa", "hbond", "distance", "contacts", "pca",
    "clustering", "dccm", "residue_contact_matrix",
    "free_energy_landscape", "free_energy_basins",
}
_HEAVY = {"pca", "clustering", "dccm", "free_energy_landscape", "free_energy_basins"}
_GEOMETRY = {"hbond", "distance", "contacts", "residue_contact_matrix"}


def _path_key(value: object) -> str | None:
    if not value:
        return None
    return str(Path(str(value)).resolve())


def _actual_count(record: Mapping[str, Any]) -> int | None:
    if record.get("time_axis_status") != "OK":
        return None
    value = record.get("frame_count")
    return int(value) if type(value) is int and value >= 0 else None


def build_frame_sources(
    outcomes: Sequence[Mapping[str, Any]],
    trajectory_roles: Mapping[str, Any],
    heavy_sampling: Mapping[str, Any],
    *,
    projection_source: Path | None = None,
) -> list[dict[str, Any]]:
    """Describe important observable inputs using actual, not planned, frames."""
    known: dict[str, dict[str, Any]] = {}
    for role, raw in trajectory_roles.items():
        if not isinstance(raw, Mapping):
            continue
        key = _path_key(raw.get("path"))
        if key is not None:
            known[key] = {
                "role": str(role), "path": key, "sha256": raw.get("sha256"),
                "actual_frame_count": _actual_count(raw),
                "actual_reader_status": str(raw.get("time_axis_status") or "UNAVAILABLE"),
                "sampling_policy": "full_selected_interval",
            }
    heavy_key = _path_key(heavy_sampling.get("trajectory"))
    if heavy_key is not None:
        heavy_digest = known.get(heavy_key, {}).get("sha256")
        if heavy_digest is None and Path(heavy_key).is_file():
            from workflow.file_identity import exact_sha256

            heavy_digest = exact_sha256(Path(heavy_key))
        heavy_actual = heavy_sampling.get("actual_sampling")
        known[heavy_key] = {
            "role": "aligned", "path": heavy_key,
            "sha256": heavy_digest,
            "actual_frame_count": _actual_count(heavy_actual) if isinstance(heavy_actual, Mapping) else None,
            "actual_reader_status": (
                str(heavy_actual.get("time_axis_status") or "UNAVAILABLE")
                if isinstance(heavy_actual, Mapping) else "UNAVAILABLE"
            ),
            "sampling_policy": (
                "capped" if heavy_sampling.get("sampling_policy") == "capped"
                else "full_selected_interval"
            ),
        }
    role_paths = {
        role: _path_key(raw.get("path"))
        for role, raw in trajectory_roles.items() if isinstance(raw, Mapping)
    }
    rows: list[dict[str, Any]] = []
    for outcome in outcomes:
        analysis = str(outcome.get("analysis") or "")
        if analysis not in _IMPORTANT:
            continue
        provenance = outcome.get("provenance")
        provenance = provenance if isinstance(provenance, Mapping) else {}
        parameters = provenance.get("parameters")
        parameters = parameters if isinstance(parameters, Mapping) else {}
        policy = provenance.get("trajectory_policy")
        policy = policy if isinstance(policy, Mapping) else {}
        role = str(
            parameters.get("trajectory_role") or outcome.get("trajectory_role")
            or policy.get("metric_trajectory_role") or ""
        )
        if not role:
            role = "geometry" if analysis in _GEOMETRY else (
                "SASAAnalysisTrajectory" if analysis == "sasa" else "aligned"
            )
        path = _path_key(parameters.get("trajectory_path") or policy.get("metric_trajectory_path"))
        if analysis in _HEAVY and heavy_key is not None:
            path, role = heavy_key, "aligned"
        elif analysis in _GEOMETRY:
            path, role = role_paths.get("geometry") or path, "geometry"
        elif path is None:
            path = role_paths.get(role)
        evidence = known.get(path or "", {})
        rows.append({
            "outcome_id": str(outcome.get("id") or f"{analysis}:{outcome.get('target') or 'system'}"),
            "analysis": analysis,
            "target": str(outcome.get("target") or ""),
            "status": str(outcome.get("status") or "unknown"),
            "trajectory_role": role,
            "trajectory_path": path,
            "trajectory_sha256": (
                parameters.get("trajectory_sha256")
                if path == _path_key(parameters.get("trajectory_path"))
                else evidence.get("sha256")
            ) or evidence.get("sha256"),
            "actual_frame_count": evidence.get("actual_frame_count"),
            "actual_reader_status": evidence.get("actual_reader_status", "UNAVAILABLE"),
            "sampling_policy": evidence.get("sampling_policy", "unknown"),
            "derived_source": (
                str(projection_source) if analysis in {
                    "free_energy_landscape", "free_energy_basins",
                } and projection_source is not None else None
            ),
        })
    return rows
