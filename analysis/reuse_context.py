"""Observed run-local reuse counters; no extrapolated performance claims."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .artifact_manifest import atomic_write_json
from .fel_surface import current_fel_surface_registry
from .plotting import current_xvg_registry
from .scientific_validation import current_sasa_spatial_memo
from workflow.file_identity import current_strong_file_identity
from workflow.system_builder import current_index_registry


def collect_reuse_counters(runner: object, standard: Mapping[str, Any]) -> dict[str, Any]:
    """Return physical counters only when their instrumented owner exists."""
    exact = current_strong_file_identity()
    command_runner = getattr(runner, "runner", runner)
    bounded = getattr(command_runner, "bounded_fingerprint_registry", None)
    spatial = current_sasa_spatial_memo()
    index = current_index_registry()
    xvg = current_xvg_registry()
    fel = current_fel_surface_registry()
    rmsd = standard.get("rmsd_reuse_counters") or {}
    component = standard.get("component_whole_counters") or {}
    return {
        "schema_version": 1,
        "counter_scope": "current_analysis_invocation_through_report_render",
        "exact_sha_requests": getattr(exact, "requests", None),
        "exact_sha_actual_full_reads": getattr(exact, "actual_full_reads", None),
        "exact_sha_cache_hits": getattr(exact, "cache_hits", None),
        "exact_sha_bytes_read": getattr(exact, "bytes_read", None),
        "bounded_fingerprint_requests": getattr(bounded, "requests", None),
        "bounded_fingerprint_actual_reads": getattr(bounded, "actual_reads", None),
        "bounded_fingerprint_cache_hits": getattr(bounded, "cache_hits", None),
        "bounded_fingerprint_bytes_read": getattr(bounded, "bytes_read", None),
        "trajectory_metadata_requests": None,  # Not instrumented in V14.
        "trajectory_metadata_actual_scans": None,
        "trajectory_metadata_cache_hits": None,
        "trajectory_metadata_full_scans": None,
        "sasa_spatial_validation_requests": getattr(spatial, "requests", None),
        "sasa_spatial_validation_actual_runs": getattr(spatial, "actual_runs", None),
        "sasa_spatial_validation_cache_hits": getattr(spatial, "cache_hits", None),
        "sasa_common_geometry_requests": getattr(spatial, "common_geometry_requests", None),
        "sasa_common_geometry_actual_runs": getattr(spatial, "common_geometry_actual_runs", None),
        "sasa_common_geometry_cache_hits": getattr(spatial, "common_geometry_cache_hits", None),
        "sasa_frame_evidence_requests": getattr(spatial, "frame_evidence_requests", None),
        "sasa_frame_evidence_actual_runs": getattr(spatial, "frame_evidence_actual_runs", None),
        "sasa_frame_evidence_cache_hits": getattr(spatial, "frame_evidence_cache_hits", None),
        # Compatibility alias retained for early v0.6.25 development builds.
        "sasa_compactness_actual_runs": getattr(spatial, "actual_runs", None),
        "rmsd_requested_series": rmsd.get("rmsd_requested_series"),
        "rmsd_trajectory_passes": rmsd.get("rmsd_trajectory_passes"),
        "rmsd_shared_fit_transform_count": rmsd.get("rmsd_shared_fit_transform_count"),
        "component_whole_requested_components": component.get("component_whole_requested_components"),
        "component_whole_geometry_passes": component.get("component_whole_geometry_passes"),
        "ndx_parse_requests": getattr(index, "requests", None),
        "ndx_actual_parses": getattr(index, "actual_parses", None),
        "ndx_cache_hits": getattr(index, "cache_hits", None),
        # Compatibility aliases retained for early v0.6.25 development builds.
        "index_parse_requests": getattr(index, "requests", None),
        "index_actual_parses": getattr(index, "actual_parses", None),
        "xvg_parse_requests": getattr(xvg, "requests", None),
        "xvg_actual_parses": getattr(xvg, "actual_parses", None),
        "xvg_cache_hits": getattr(xvg, "cache_hits", None),
        "fel_surface_requests": getattr(fel, "requests", None),
        "fel_surface_actual_computations": getattr(fel, "actual_computations", None),
        "fel_surface_cache_hits": getattr(fel, "cache_hits", None),
        "command_invocations": getattr(command_runner, "command_invocations", None),
        "external_command_launches": getattr(command_runner, "external_command_launches", None),
        "command_checkpoint_hits": getattr(command_runner, "command_checkpoint_hits", None),
        "complete_analysis_cache_hit": bool(standard.get("complete_analysis_cache_hit", False)),
    }


def write_reuse_summary(
    output_root: Path, runner: object, standard: Mapping[str, Any],
) -> tuple[Path, dict[str, Any]]:
    """Persist descriptive counters beside other report tables."""
    path = Path(output_root) / "tables" / "analysis_reuse_summary.json"
    counters = collect_reuse_counters(runner, standard)
    atomic_write_json(path, counters)
    return path, counters
