"""Canonical evidence references preserve provenance without JSON fan-out."""

import copy
import json
from pathlib import Path

import pytest

from analysis.metadata_references import (
    MetadataReferenceError,
    compact_repeated_metadata,
    metadata_reference,
    resolve_metadata_references,
    resolve_result_details,
)
from analysis.provenance import digest_json
from analysis.plan import write_analysis_plan
from analysis.scientific_report import analyze_figure


def _record(path: Path) -> dict:
    risk = {
        "minimum_image_step": 0.4,
        "sampling_interval": 10.0,
        "lattice_tie_frames": list(range(3000)),
        "risk_frames": list(range(1000, 4000)),
        "velocity_evidence_available": True,
        "velocity_evidence_used": False,
        "predictive_evidence_available": True,
        "heuristic": "test evidence",
    }
    return {
        "source": str(path),
        "provenance": {"parameters": {
            "ligand_image_definition": {
                "mapping_policy": "continuous_minimum_image",
                "policy": "nearest_image_temporal_continuity",
                "assumption": "test",
                "temporal_unwrap_assessment": {"status": "SUSPECT", **risk},
                "component_image_reference": {"mode": "center_of_geometry", "version": 1},
                "image_anchor": "Receptor",
                "pocket_tether": False,
            },
        }},
    }


def test_large_temporal_risk_evidence_has_one_canonical_owner(tmp_path):
    path = tmp_path / "ligand_rmsd.xvg"
    path.write_text(
        '@ xaxis label "Time (ps)"\n@ yaxis label "RMSD (nm)"\n'
        '0 0.1\n10 0.2\n20 0.15\n', encoding="utf-8",
    )
    report = analyze_figure(_record(path))
    metadata = report["figure_metadata"]
    canonical = metadata["canonical_evidence"]
    evidence = canonical["ligand_temporal_risk_evidence"]
    reference = metadata["selections"]["ligand_temporal_risk_evidence"]

    assert reference["$ref"] == "#/canonical_evidence/ligand_temporal_risk_evidence"
    assert reference["source"] == reference["$ref"]
    assert reference["sha256"] == digest_json(evidence)
    assert metadata["canonical_evidence_sha256"] == digest_json(canonical)
    assert len(report["caption"]) < 5000
    assert "3000" not in report["caption"]
    expanded = resolve_metadata_references(metadata, metadata)
    assert expanded["selections"]["ligand_temporal_risk_evidence"] == evidence


def test_result_source_reference_round_trips_and_tampering_fails():
    canonical = {
        "stats": {"mean": 1.0},
        "figure_metadata": {"canonical_evidence": {"proof": {"frames": [1, 2, 3]}}},
    }
    details = {
        "figure_analysis": canonical,
        "figure_analyses_by_source": {
            "rmsd/a.xvg": metadata_reference("#/figure_analysis", canonical),
        },
    }
    resolved = resolve_result_details(details)
    assert resolved["figure_analyses_by_source"]["rmsd/a.xvg"] == canonical
    assert resolved["figure_analysis"] == canonical

    damaged = copy.deepcopy(details)
    damaged["figure_analyses_by_source"]["rmsd/a.xvg"]["sha256"] = "0" * 64
    with pytest.raises(MetadataReferenceError, match="digest mismatch"):
        resolve_result_details(damaged)


def test_repeated_large_definition_is_compacted_and_losslessly_read():
    definition = {"status": "SUSPECT", "risk_frames": list(range(5000))}
    payload = {
        "canonical": {"ligand_image_definition": definition},
        "duplicate": {"ligand_image_definition": definition},
    }
    compacted = compact_repeated_metadata(payload, min_bytes=1024)
    reference = compacted["duplicate"]["ligand_image_definition"]
    assert reference["$ref"] == "#/canonical/ligand_image_definition"
    assert resolve_metadata_references(compacted, compacted) == payload


def test_plan_writer_persists_compact_reference_without_changing_reader_value(tmp_path):
    definition = {"status": "VALID", "risk_frames": list(range(2500))}
    plan = {
        "scientific_definition": {"ligand_image_definition": definition},
        "realized_analysis_definition": {
            "realized": {"metric_definitions": {"ligand_image_definition": definition}},
        },
    }
    path = write_analysis_plan(tmp_path / "analysis_plan.json", plan)
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(
        stored["realized_analysis_definition"]["realized"]["metric_definitions"]["ligand_image_definition"],
        dict,
    )
    assert stored["realized_analysis_definition"]["realized"]["metric_definitions"]["ligand_image_definition"]["$ref"]
    assert resolve_metadata_references(stored, stored) == plan


@pytest.mark.parametrize("damage", [
    {"source": "#/missing"},
    {"$ref": "#/missing"},
    {"source": "#/other"},
])
def test_reference_pointer_source_damage_is_invalid(damage):
    value = {"canonical": {"value": 1}}
    reference = metadata_reference("#/canonical", value["canonical"])
    reference.update(damage)
    with pytest.raises(MetadataReferenceError):
        resolve_metadata_references({"canonical": value["canonical"], "ref": reference})

