from __future__ import annotations

import copy
import json
from pathlib import Path

from workflow.checkpoint import CheckpointStore
from workflow.scientific_identity import (
    scientific_identity_for_stage,
    topology_scientific_identity,
)


_GENERIC_SCIENTIFIC_REASON = (
    "checkpoint scientific identity did not match the current canonical stage inputs"
)


def _config_with_validated_p450(tmp_path: Path) -> dict[str, object]:
    template = tmp_path / "heme-template.ff"
    template.write_text("validated-template-v1\n", encoding="utf-8")
    output_project = tmp_path / "output-project"
    output_project.mkdir()
    return {
        "project": {"output_directory": str(output_project)},
        "p450": {
            "mechanistic_class": "CONVENTIONAL_MONOOXYGENASE",
            "catalytic_mode": "FIXED_STATE",
            "redox": {
                "electron_donor": {
                    "kind": "CPR", "name": "CPR", "confirmed": True,
                    "provenance": "reviewed donor assignment",
                },
                "oxidant_source": {
                    "kind": "MOLECULAR_OXYGEN", "name": "O2", "confirmed": True,
                    "provenance": "reviewed oxidant assignment",
                },
                "peroxide_shunt": False,
                "provenance": "review-001",
            },
            "catalytic_state": {
                "state": "FERRIC_RESTING", "oxidation_state": "Fe3+",
                "spin_state": "high", "multiplicity": 6,
                "coordination_number": 5, "proximal_ligand": "cysteinate",
                "distal_ligand": "water", "reactive_oxygen_species": None,
                "oxygen_protonation_state": None,
                "parameter_source": "validated-template", "validated": True,
                "electronic_state": "S=5/2",
            },
            "parameter_source": "reviewed-template",
            "template_directory": str(template),
            "qm": {"input": str(template)},
        },
    }


def _only_invalidation_audit(tmp_path: Path) -> dict[str, object]:
    audits = list((tmp_path / ".checkpoints" / "invalidated").rglob("invalidation.json"))
    assert len(audits) == 1
    return json.loads(audits[0].read_text(encoding="utf-8"))


def test_p450_change_archives_topology_and_downstream_markers(tmp_path):
    config = _config_with_validated_p450(tmp_path)
    output = tmp_path / "topol.top"
    output.write_text("topology\n", encoding="utf-8")
    store = CheckpointStore(tmp_path, config)
    topology = topology_scientific_identity(config)
    store.complete("topology", [output], scientific_identity=topology)
    downstream_outputs = []
    for step in ("system", "md_production"):
        marker_output = tmp_path / f"{step}.out"
        marker_output.write_text(step, encoding="utf-8")
        downstream_outputs.append(marker_output)
        store.complete(
            step,
            [marker_output],
            scientific_identity=scientific_identity_for_stage(config, step),
        )

    changed = copy.deepcopy(config)
    changed["p450"]["redox"]["oxidant_source"]["name"] = "O2-review-2"
    changed_store = CheckpointStore(tmp_path, changed)
    assert not changed_store.is_complete("topology", [output])
    assert not changed_store.marker("topology").exists()
    evidence = _only_invalidation_audit(tmp_path)
    assert evidence["comparison"] == "SCIENTIFIC_DIFFERENCE"
    assert evidence["reason"] == "P450_SCIENTIFIC_DIFFERENCE"
    assert {"topology.json", "system.json", "md_production.json"}.issubset(
        set(evidence["markers"])
    )
    assert output.is_file()
    assert all(path.is_file() for path in downstream_outputs)


def test_unknown_p450_identity_fails_closed_and_is_archived(tmp_path: Path) -> None:
    config = {"p450": {"mechanistic_class": "UNKNOWN"}}
    output = tmp_path / "topol.top"
    output.write_text("topology\n", encoding="utf-8")
    store = CheckpointStore(tmp_path, config)
    unknown = topology_scientific_identity(config)
    store.complete("topology", [output], scientific_identity=unknown)

    assert not store.is_complete("topology", [output])
    evidence = _only_invalidation_audit(tmp_path)
    assert evidence["comparison"] == "UNRESOLVED_DIFFERENCE"
    assert evidence["reason"] == "P450_SCIENTIFIC_DIFFERENCE"
    assert evidence["markers"] == ["topology.json"]
    assert output.is_file()


def test_unknown_catalytic_mode_invalidates_valid_checkpoint(tmp_path: Path) -> None:
    config = _config_with_validated_p450(tmp_path)
    output = tmp_path / "topol.top"
    output.write_text("topology\n", encoding="utf-8")
    store = CheckpointStore(tmp_path, config)
    store.complete(
        "topology", [output], scientific_identity=topology_scientific_identity(config),
    )

    changed = copy.deepcopy(config)
    changed["p450"]["catalytic_mode"] = "UNKNOWN"
    changed_store = CheckpointStore(tmp_path, changed)
    assert not changed_store.is_complete("topology", [output])
    evidence = _only_invalidation_audit(tmp_path)
    assert evidence["comparison"] == "UNRESOLVED_DIFFERENCE"
    assert evidence["reason"] == "P450_SCIENTIFIC_DIFFERENCE"
    assert output.is_file()


def test_marker_without_identity_is_not_reused_for_p450_config(
    tmp_path: Path, monkeypatch,
) -> None:
    config = _config_with_validated_p450(tmp_path)
    output = tmp_path / "topol.top"
    output.write_text("topology\n", encoding="utf-8")
    legacy_store = CheckpointStore(tmp_path, config)
    monkeypatch.setattr(legacy_store, "scientific_identity", lambda _step: None)
    legacy_store.complete("topology", [output])

    store = CheckpointStore(tmp_path, config)
    assert not store.is_complete("topology", [output])
    evidence = _only_invalidation_audit(tmp_path)
    assert evidence["comparison"] == "UNKNOWN"
    assert evidence["reason"] == _GENERIC_SCIENTIFIC_REASON
    assert evidence["markers"] == ["topology.json"]
    assert evidence["recorded_scientific_identity"] is None
    assert output.is_file()


def test_non_p450_config_retains_generic_invalidation_reason(tmp_path: Path) -> None:
    config = {"forcefield": {"protein": "amber14sb"}}
    output = tmp_path / "topol.top"
    output.write_text("topology\n", encoding="utf-8")
    store = CheckpointStore(tmp_path, config)
    store.complete(
        "topology", [output], scientific_identity=topology_scientific_identity(config),
    )

    changed = copy.deepcopy(config)
    changed["forcefield"]["protein"] = "oplsaa"
    changed_store = CheckpointStore(tmp_path, changed)
    assert not changed_store.is_complete("topology", [output])
    evidence = _only_invalidation_audit(tmp_path)
    assert evidence["comparison"] == "SCIENTIFIC_DIFFERENCE"
    assert evidence["reason"] == _GENERIC_SCIENTIFIC_REASON
    assert evidence["markers"] == ["topology.json"]
    assert output.is_file()
