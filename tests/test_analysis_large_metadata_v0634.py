"""Lossless ownership of large, repeated scientific metadata."""

import copy
from types import MappingProxyType

import pytest

from analysis.metadata_references import (
    MetadataReferenceError, compact_repeated_metadata, metadata_reference,
    resolve_metadata_references,
)
from analysis.provenance import digest_json
from analysis.runtime_metadata import normalize_runtime_metadata


def _leaf():
    return {"frames": list(range(5000)), "status": "VALID"}


def test_parent_child_compaction_round_trip():
    leaf = _leaf()
    roles = {"sasa_spatial_definition": leaf}
    payload = {
        "spatial_analysis": {"sasa_spatial_definition": leaf},
        "trajectory_roles": roles,
        "realized": {"trajectory_roles": roles},
    }
    original = copy.deepcopy(payload)
    stored = compact_repeated_metadata(payload, keys=("trajectory_roles", "sasa_spatial_definition"))
    assert resolve_metadata_references(stored, stored) == payload
    assert payload == original
    assert digest_json(resolve_metadata_references(stored, stored)) == digest_json(payload)
    assert stored["realized"]["trajectory_roles"]["$ref"] == "#/trajectory_roles"
    assert stored["trajectory_roles"]["sasa_spatial_definition"] == leaf


def test_default_candidates_compact_production_trajectory_roles():
    roles = {"frames": list(range(5000)), "status": "VALID"}
    payload = {
        "trajectory_roles": roles,
        "realized_analysis_definition": {"realized": {"trajectory_roles": roles}},
    }
    stored = compact_repeated_metadata(payload)
    assert stored["realized_analysis_definition"]["realized"]["trajectory_roles"]["$ref"] == (
        "#/trajectory_roles"
    )
    assert resolve_metadata_references(stored, stored) == payload


def test_different_parents_and_escaped_pointer_round_trip():
    leaf = _leaf()
    payload = {"a/b~c": {"metric_definitions": leaf}, "other": {"metric_definitions": leaf}}
    stored = compact_repeated_metadata(payload, keys=("metric_definitions",))
    assert stored["other"]["metric_definitions"]["$ref"] == "#/a~1b~0c/metric_definitions"
    assert resolve_metadata_references(stored, stored) == payload


def test_local_reference_and_existing_reference_are_preserved():
    leaf = _leaf()
    local = {"canonical_evidence": {"value": leaf}}
    local["selection"] = metadata_reference("#/canonical_evidence/value", leaf, scope="local")
    payload = {"figure_metadata": local, "one": {"metric_definitions": leaf},
               "two": {"metric_definitions": leaf}}
    stored = compact_repeated_metadata(payload, keys=("metric_definitions",))
    assert stored["figure_metadata"]["selection"] == local["selection"]
    assert resolve_metadata_references(stored, stored) == resolve_metadata_references(payload, payload)


def test_damaged_target_and_cycle_fail_closed():
    leaf = _leaf()
    payload = {"a": {"metric_definitions": leaf}, "b": {"metric_definitions": leaf}}
    stored = compact_repeated_metadata(payload, keys=("metric_definitions",))
    damaged = copy.deepcopy(stored)
    damaged["a"]["metric_definitions"]["frames"][0] = -1
    with pytest.raises(MetadataReferenceError, match="digest mismatch"):
        resolve_metadata_references(damaged)
    ref = metadata_reference("#/a", {"value": 1})
    with pytest.raises(MetadataReferenceError):
        resolve_metadata_references({"a": ref})


def test_unique_and_tiny_metadata_are_not_compacted():
    leaf = _leaf()
    unique = {"a": {"metric_definitions": leaf},
              "b": {"metric_definitions": {"frames": list(range(5000, 10000))}}}
    assert compact_repeated_metadata(unique, keys=("metric_definitions",)) == unique
    tiny = {"a": {"metric_definitions": {"x": 1}},
            "b": {"metric_definitions": {"x": 1}}}
    assert compact_repeated_metadata(tiny, keys=("metric_definitions",)) == tiny


@pytest.mark.parametrize("bad", [{1: "bad"}, {"x": float("nan")},
                                      {"x": float("inf")}, {"x": object()}])
def test_compaction_rejects_invalid_json(bad):
    with pytest.raises((TypeError, ValueError)):
        compact_repeated_metadata({"metric_definitions": bad})


def test_frozen_mapping_is_accepted_without_mutation():
    leaf = MappingProxyType({"frames": tuple(range(5000)), "status": "VALID"})
    payload = MappingProxyType({"a": MappingProxyType({"metric_definitions": leaf}),
                                "b": MappingProxyType({"metric_definitions": leaf})})
    stored = compact_repeated_metadata(payload, keys=("metric_definitions",))
    assert resolve_metadata_references(stored, stored) == {
        "a": {"metric_definitions": {"frames": list(range(5000)), "status": "VALID"}},
        "b": {"metric_definitions": {"frames": list(range(5000)), "status": "VALID"}},
    }


def test_summary_normalization_reuses_valid_unchanged_branches():
    raw = {"frames": list(range(10000)), "path": "relative/file.xtc"}
    normalized = normalize_runtime_metadata(raw, copy=False)
    assert normalized is raw
    assert normalized["frames"] is raw["frames"]
    with pytest.raises(TypeError):
        normalize_runtime_metadata({"x": {1: "bad"}}, copy=False)
