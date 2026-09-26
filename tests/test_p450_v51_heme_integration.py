from pathlib import Path
import json

from tests.test_heme_workflow_v0565 import _configured, _heme_pdb, _template
from workflow import heme as heme_module
from workflow.components import identify_components
from workflow.heme import evaluate_heme_workflow, inspect_heme_centers
from workflow.scientific_identity import p450_projection_digest


def test_unresolved_p450_redox_blocks_existing_heme_route(tmp_path: Path):
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    config = _configured(center, _template(tmp_path / "reviewed.ff"))
    config["p450"] = {
        "mechanistic_class": "CONVENTIONAL_MONOOXYGENASE",
        "catalytic_mode": "FIXED_STATE",
        "redox": {"electron_donor": {"kind": "CPR"}, "oxidant_source": {"kind": "MOLECULAR_OXYGEN"}},
    }
    report = evaluate_heme_workflow(config, pdb, atoms, components, tmp_path / "reports")
    assert any("REDOX_INPUT_UNRESOLVED" in item for item in report["blocking"])
    assert report["classical_md_allowed"] is False
    assert report["p450_identity"]["configured"] is True
    assert report["p450_identity"]["normalization_error"]
    assert report["p450_validation"]
    report_json = json.loads((tmp_path / "reports" / "heme_workflow.json").read_text(encoding="utf-8"))
    assert report_json["p450_identity"] == report["p450_identity"]
    assert report_json["p450_identity_digest"] == report["p450_identity_digest"]


def test_validated_p450_redox_does_not_block_template_route(tmp_path: Path):
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    config = _configured(center, _template(tmp_path / "reviewed.ff"))
    config["p450"] = {
        "mechanistic_class": "CONVENTIONAL_MONOOXYGENASE",
        "catalytic_mode": "FIXED_STATE",
        "redox": {"electron_donor": {"kind": "CPR", "confirmed": True}, "oxidant_source": {"kind": "MOLECULAR_OXYGEN", "confirmed": True}},
        "catalytic_state": {"state": "FERRIC_RESTING", "oxidation_state": "Fe3+", "spin_state": "low", "multiplicity": 1, "coordination_number": 5, "proximal_ligand": "cysteinate", "parameter_source": "validated", "validated": True},
    }
    report = evaluate_heme_workflow(config, pdb, atoms, components, tmp_path / "reports")
    assert report["blocking"] == []
    assert report["classical_md_allowed"] is True
    assert report["p450_identity"]["redox"]["electron_donor"]["kind"] == "CPR"
    assert report["p450_identity"]["redox"]["oxidant_source"]["kind"] == "MOLECULAR_OXYGEN"
    assert report["p450_identity_digest"]
    report_json = json.loads((tmp_path / "reports" / "heme_workflow.json").read_text(encoding="utf-8"))
    assert report_json["p450_identity"] == report["p450_identity"]
    assert report_json["p450_identity_digest"] == report["p450_identity_digest"]


def test_unknown_catalytic_mode_blocks_heme_workflow(tmp_path: Path):
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    config = _configured(center, _template(tmp_path / "reviewed.ff"))
    config["p450"] = {
        "mechanistic_class": "CONVENTIONAL_MONOOXYGENASE",
        "catalytic_mode": "UNKNOWN",
        "redox": {
            "electron_donor": {"kind": "CPR", "confirmed": True},
            "oxidant_source": {"kind": "MOLECULAR_OXYGEN", "confirmed": True},
        },
        "catalytic_state": {
            "state": "FERRIC_RESTING", "oxidation_state": "Fe3+",
            "spin_state": "low", "multiplicity": 1, "coordination_number": 5,
            "proximal_ligand": "cysteinate", "parameter_source": "validated",
            "validated": True,
        },
    }
    report = evaluate_heme_workflow(config, pdb, atoms, components, tmp_path / "reports")
    assert any("P450_IDENTITY_UNRESOLVED" in item for item in report["blocking"])
    assert report["classical_md_allowed"] is False


def test_heme_digest_covers_exact_stored_projection_snapshot(tmp_path: Path, monkeypatch):
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    config = _configured(center, _template(tmp_path / "reviewed.ff"))
    template = tmp_path / "p450-template.ff"
    template.write_text("snapshot-v1\n", encoding="utf-8")
    config["p450"] = {
        "mechanistic_class": "CONVENTIONAL_MONOOXYGENASE",
        "catalytic_mode": "FIXED_STATE",
        "redox": {
            "electron_donor": {"kind": "CPR", "confirmed": True},
            "oxidant_source": {"kind": "MOLECULAR_OXYGEN", "confirmed": True},
        },
        "catalytic_state": {
            "state": "FERRIC_RESTING", "oxidation_state": "Fe3+",
            "spin_state": "low", "multiplicity": 1, "coordination_number": 5,
            "proximal_ligand": "cysteinate", "parameter_source": "validated",
            "validated": True,
        },
        "template_directory": str(template),
    }
    real_projection = heme_module.p450_identity_projection

    def project_then_change(value):
        projection = real_projection(value)
        template.write_text("snapshot-v2\n", encoding="utf-8")
        return projection

    monkeypatch.setattr(heme_module, "p450_identity_projection", project_then_change)
    report = heme_module.evaluate_heme_workflow(
        config, pdb, atoms, components, tmp_path / "reports",
    )
    assert report["p450_identity_digest"] == p450_projection_digest(
        report["p450_identity"],
    )
