"""Fail-closed crash-recovery classification for orphaned topology output."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from workflow.crash_recovery import (
    RecoveryClassification,
    classify_topology_recovery,
    write_topology_recovery_report,
)


def _multi_component_metadata(root: Path, *, methanol_count: int = 40) -> dict:
    return {
        "schema_version": 6,
        "topology_dependencies": ["protein.itp", "methanol.itp", "nh4.itp", "topol.top"],
        "solution_topologies": [
            {
                "component_id": "methanol",
                "component_label": "Methanol",
                "molecule_name": "MEOH",
                "molecule_count": methanol_count,
                "itp": str(root / "methanol.itp"),
                "status": "parameterized",
            },
            {
                "component_id": "ammonium",
                "component_label": "NH4+",
                "molecule_name": "NH4",
                "molecule_count": 12,
                "net_charge": 1,
                "itp": str(root / "nh4.itp"),
                "status": "parameterized",
            },
        ],
        "ions": {"chloride_count": 12, "chloride_molecule_name": "CL"},
        "run_id": "old-run",
        "generated_at_utc": "2026-09-16T01:02:03+00:00",
    }


def test_identical_multi_component_topology_with_runtime_metadata_is_recoverable(
    tmp_path: Path,
) -> None:
    actual_root = tmp_path / "project" / "02_topology"
    rebuilt_root = tmp_path / "project" / ".staging" / "topology"
    actual = _multi_component_metadata(actual_root)
    rebuilt = _multi_component_metadata(rebuilt_root)
    rebuilt.update({
        "schema_version": 7,
        "run_id": "new-run",
        "generated_at_utc": "2026-09-16T02:03:04+00:00",
    })
    actual["artifact_scientific_identity"] = {"digest": "old-staging-provenance"}
    rebuilt["artifact_scientific_identity"] = {"digest": "rebuilt-staging-provenance"}
    rebuilt["solution_topologies"][0]["component_label"] = "Methanol (rebuilt)"

    before = (json.dumps(actual, sort_keys=True), json.dumps(rebuilt, sort_keys=True))
    decision = classify_topology_recovery(
        actual,
        rebuilt,
        actual_topology_root=actual_root,
        rebuilt_topology_root=rebuilt_root,
    )

    assert decision.classification is RecoveryClassification.METADATA_ONLY
    assert decision.recoverable is True
    assert before == (json.dumps(actual, sort_keys=True), json.dumps(rebuilt, sort_keys=True))
    assert not actual_root.exists()
    assert not rebuilt_root.exists()

    report = write_topology_recovery_report(
        tmp_path / "project" / "reports" / "topology_recovery_classification.json",
        decision,
    )
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["classification"] == "METADATA_ONLY"
    assert payload["recoverable"] is True
    assert not list(report.parent.glob(".*.tmp"))


def test_scientific_solvent_count_difference_blocks_recovery(tmp_path: Path) -> None:
    actual_root = tmp_path / "project" / "02_topology"
    rebuilt_root = tmp_path / "project" / ".staging" / "topology"
    decision = classify_topology_recovery(
        _multi_component_metadata(actual_root, methanol_count=40),
        _multi_component_metadata(rebuilt_root, methanol_count=41),
        actual_topology_root=actual_root,
        rebuilt_topology_root=rebuilt_root,
    )

    assert decision.classification is RecoveryClassification.SCIENTIFIC_DIFFERENCE
    assert decision.recoverable is False
    assert decision.first_scientific_difference == {
        "path": "$.solution_topologies.[0].molecule_count",
        "actual": 40,
        "rebuilt": 41,
    }


def test_topology_without_extra_solution_component_can_resume(tmp_path: Path) -> None:
    actual = tmp_path / "project" / "02_topology"
    rebuilt = tmp_path / "project" / ".staging" / "topology"
    metadata = {"topology_dependencies": ["topol.top"], "solution_topology": None,
                "solution_topologies": [], "buffer_topologies": [], "ligands": []}
    result = classify_topology_recovery(
        metadata, dict(metadata), actual_topology_root=actual, rebuilt_topology_root=rebuilt,
    )
    assert result.recoverable is True


@pytest.mark.parametrize(
    "actual",
    [
        ["not", "a", "mapping"],
        {
            "schema_version": 6,
            "topology_dependencies": ["topol.top"],
            "solution_topologies": "not-a-list",
        },
    ],
)
def test_malformed_or_incomplete_metadata_is_unresolved_and_blocks(
    tmp_path: Path,
    actual: object,
) -> None:
    root = tmp_path / "project" / "02_topology"
    rebuilt = _multi_component_metadata(tmp_path / "project" / ".staging" / "topology")
    decision = classify_topology_recovery(
        actual,
        rebuilt,
        actual_topology_root=root,
        rebuilt_topology_root=tmp_path / "project" / ".staging" / "topology",
    )

    assert decision.classification is RecoveryClassification.UNRESOLVED
    assert decision.recoverable is False
    assert decision.error


def test_recovery_report_cannot_be_written_into_production_topology(
    tmp_path: Path,
) -> None:
    actual_root = tmp_path / "project" / "02_topology"
    rebuilt_root = tmp_path / "project" / ".staging" / "topology"
    decision = classify_topology_recovery(
        _multi_component_metadata(actual_root),
        _multi_component_metadata(rebuilt_root),
        actual_topology_root=actual_root,
        rebuilt_topology_root=rebuilt_root,
    )

    with pytest.raises(ValueError, match="must not be written inside"):
        write_topology_recovery_report(actual_root / "recovery.json", decision)
    assert not (actual_root / "recovery.json").exists()
