"""Canonical machine-readable scientific identities for Analysis.

These values are deliberately small and dependency-free.  Planning, execution,
provenance, cache and comparison code import them instead of carrying subtly
different free strings for the same scientific definition.
"""

from __future__ import annotations

from types import MappingProxyType


ANALYSIS_IMPLEMENTATION_GENERATION = "v0.6.23-analysis-scientific-correctness-v12"

SASA_IMAGE_POLICY_PER_FRAME_NEAREST_IMAGE = "PER_FRAME_NEAREST_IMAGE_ASSEMBLY"
SASA_IMAGE_POLICY_ID = SASA_IMAGE_POLICY_PER_FRAME_NEAREST_IMAGE
SASA_MAPPING_DESCRIPTION = "per-frame nearest-image assembly relative to receptor anchor"
SASA_COMPONENT_IMAGE_REFERENCE = MappingProxyType({"mode": "center_of_geometry", "version": 1})

GEOMETRY_UNFITTED_METRICS = frozenset({
    "distance",
    "contacts",
    "hbond",
    "secondary_structure",
    "residue_contact_matrix",
})


def canonical_hbond_backend_family(backend: object) -> str | None:
    """Normalize recognized command backends to effective H-bond semantics."""

    value = str(backend or "").strip().casefold()
    # ``unprobed`` is an absence of semantic evidence, not a backend family.
    # Treating it as modern would allow comparisons whose effective command
    # semantics have never been established.
    if value in {"modern-selection", "modern-gmx-hbond"}:
        return "modern-selection"
    if value in {
        "legacy-gmx-hbond", "legacy-subcommand", "legacy-hbond", "hbond-legacy",
    }:
        return "legacy-hbond"
    return None


__all__ = [
    "ANALYSIS_IMPLEMENTATION_GENERATION",
    "SASA_IMAGE_POLICY_PER_FRAME_NEAREST_IMAGE",
    "SASA_IMAGE_POLICY_ID",
    "SASA_MAPPING_DESCRIPTION",
    "SASA_COMPONENT_IMAGE_REFERENCE",
    "GEOMETRY_UNFITTED_METRICS",
    "canonical_hbond_backend_family",
]
