"""Automatic fixed-form buffer parameterization regressions for 0.5.69."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.gui.explicit_buffer_panel import ExplicitBufferPanel
from app.gui.phosphate_buffer_panel import PhosphateBufferPanel
from PySide6.QtWidgets import QApplication
from workflow import explicit_buffer, phosphate_buffer
from workflow.buffer_library import BUFFER_FORM_LIBRARY, buffer_form_template
from workflow.errors import ConfigurationError
from workflow.explicit_buffer import prepare_explicit_buffer, validate_explicit_buffer_config
from workflow.phosphate_buffer import prepare_phosphate_buffer, validate_phosphate_buffer_config
from workflow.project_requirements import project_environment_requirements
from workflow.solvent_selection import BUFFER_NAMES


def _write_pair(output_dir: Path, stem: str, molecule: str, charge: int, *, phosphate=False):
    residue = ({"BF1": "B01", "BF2": "B02", "PB1": "P1A", "PB2": "P2A"})[molecule]
    atoms = ["P", "O1", "O2", "O3", "O4"] if phosphate else ["C1", "N1", "O1"]
    charges = [float(charge), *([0.0] * (len(atoms) - 1))]
    itp = output_dir / f"{stem}.itp"
    gro = output_dir / f"{stem}.gro"
    itp.write_text(
        "[ moleculetype ]\n" + f"{molecule} 3\n\n[ atoms ]\n" + "\n".join(
            f"{index} x{index} 1 {residue} {name} {index} {atom_charge:.1f} 12.0"
            for index, (name, atom_charge) in enumerate(zip(atoms, charges), 1)
        ) + "\n",
        encoding="utf-8",
    )
    gro.write_text(
        f"{residue}\n{len(atoms)}\n" + "\n".join(
            f"{1:5d}{residue:<5}{name:>5}{index:5d}{0.1 * index:8.3f}{0.1:8.3f}{0.1:8.3f}"
            for index, name in enumerate(atoms, 1)
        ) + "\n0 0 0\n",
        encoding="utf-8",
    )
    return itp, gro


def _generic_config() -> dict:
    template = buffer_form_template("HEPES")
    assert template is not None
    return {
        "forcefield": {"protein": "amber99sb-ildn", "ligand": "gaff2"},
        "environment": {"ph": 7.48, "buffer": {
            "name": "HEPES", "concentration_mM": 25, "explicit": True,
            "explicit_model": {
                "parameterization": "acpype", "ratio_mode": "target-ph",
                "pka": template["pka"], "counter_cation": "NA", "counter_anion": "CL",
                "forcefield_family": "amber", "confirmed": True,
                "forms": [
                    {"enabled": True, "form_id": f"form_{index}", "fraction": 0.5, **item}
                    for index, item in enumerate(template["forms"], 1)
                ],
            },
        }},
    }


def _phosphate_config() -> dict:
    return {
        "forcefield": {"protein": "amber99sb-ildn", "ligand": "gaff2"},
        "environment": {"ph": 7.2, "buffer": {
            "name": "phosphate", "concentration_mM": 25, "explicit": True,
            "parameterization": "acpype", "ratio_mode": "target-ph", "pka2": 7.2,
            "manual_k2hpo4_fraction": 0.5, "forcefield_family": "amber", "confirmed": True,
            "forms": {
                "KH2PO4": {"smiles": "O=P(O)(O)[O-]"},
                "K2HPO4": {"smiles": "O=P(O)([O-])[O-]"},
            },
        }},
    }


def test_library_covers_every_visible_buffer_and_has_fixed_form_evidence() -> None:
    assert set(BUFFER_NAMES) - {"none"} == set(BUFFER_FORM_LIBRARY)
    for name, record in BUFFER_FORM_LIBRARY.items():
        assert 1 <= len(record["forms"]) <= 4, name
        for item in record["forms"]:
            assert item["label"] and item["smiles"]
            assert isinstance(item["formal_charge"], int)
        if record.get("ratio_mode", "target-ph") == "target-ph":
            assert len(record["forms"]) == 2
            assert record["forms"][1]["formal_charge"] == record["forms"][0]["formal_charge"] - 1
    assert len(BUFFER_FORM_LIBRARY["citrate-phosphate"]["forms"]) == 4


def test_multi_pka_buffers_choose_the_pair_nearest_target_ph() -> None:
    assert buffer_form_template("glycine", 2.5)["pka"] == 2.35
    assert buffer_form_template("glycine", 9.5)["pka"] == 9.78
    assert [item["formal_charge"] for item in buffer_form_template("succinate", 4.0)["forms"]] == [0, -1]
    assert [item["formal_charge"] for item in buffer_form_template("bicarbonate", 10.0)["forms"]] == [-1, -2]
    assert buffer_form_template("citrate", 3.0)["pka"] == 3.13
    assert buffer_form_template("citrate", 6.2)["pka"] == 6.40


def test_generic_auto_route_needs_no_import_files_and_blocks_non_amber() -> None:
    config = _generic_config()
    assert validate_explicit_buffer_config(config)["parameterization"] == "acpype"
    config["forcefield"]["protein"] = "charmm36-jul2022"
    with pytest.raises(ConfigurationError, match="requires an AMBER"):
        validate_explicit_buffer_config(config)


def test_generic_auto_route_generates_and_validates_every_form(tmp_path: Path, monkeypatch) -> None:
    calls = []

    def fake(smiles, output_dir, runner, *, file_stem, molecule_basename, net_charge, config):
        calls.append((smiles, molecule_basename, net_charge, runner))
        return _write_pair(Path(output_dir), file_stem, molecule_basename, net_charge)

    monkeypatch.setattr(explicit_buffer, "generate_gaff2_topology_from_smiles", fake)
    runner = object()
    prepared = prepare_explicit_buffer(_generic_config(), tmp_path, runner)
    assert [item.files.molecule_name for item in prepared] == ["BF1", "BF2"]
    assert [item[1:3] for item in calls] == [("BF1", 0), ("BF2", -1)]
    assert all(item[3] is runner for item in calls)


def test_phosphate_auto_route_generates_both_fixed_forms(tmp_path: Path, monkeypatch) -> None:
    calls = []

    def fake(smiles, output_dir, runner, *, file_stem, molecule_basename, net_charge, config):
        calls.append((smiles, molecule_basename, net_charge))
        return _write_pair(
            Path(output_dir), file_stem, molecule_basename, net_charge, phosphate=True,
        )

    monkeypatch.setattr(phosphate_buffer, "generate_gaff2_topology_from_smiles", fake)
    assert validate_phosphate_buffer_config(_phosphate_config())["parameterization"] == "acpype"
    prepared = prepare_phosphate_buffer(_phosphate_config(), tmp_path, object())
    assert [item.molecule_name for item in prepared] == ["PB1", "PB2"]
    assert [item[1:] for item in calls] == [("PB1", -1), ("PB2", -2)]


def test_auto_buffer_requests_same_repairable_ligand_toolchain() -> None:
    generic = project_environment_requirements(_generic_config())
    phosphate = project_environment_requirements(_phosphate_config())
    assert generic.reasons == ("显式缓冲液 HEPES",)
    assert phosphate.reasons == ("显式缓冲液 phosphate",)
    imported = _generic_config()
    imported["environment"]["buffer"]["explicit_model"]["parameterization"] = "import"
    assert not project_environment_requirements(imported).needs_ligand_toolchain


def test_gui_populates_smiles_and_defaults_to_automatic() -> None:
    app = QApplication.instance() or QApplication([])
    panel = ExplicitBufferPanel()
    panel.set_active(True)
    panel.set_buffer("HEPES", 7.48)
    config = panel.configuration("amber")
    assert config["parameterization"] == "acpype"
    assert [item["smiles"] for item in config["forms"][:2]] == [
        item["smiles"] for item in BUFFER_FORM_LIBRARY["HEPES"]["forms"]
    ]
    assert not config["forms"][0]["itp"]

    phosphate = PhosphateBufferPanel()
    phosphate.set_active(True)
    phosphate_config = phosphate.configuration("amber")
    assert phosphate_config["parameterization"] == "acpype"
    assert phosphate_config["forms"]["KH2PO4"]["smiles"]
    panel.deleteLater()
    phosphate.deleteLater()
    app.processEvents()
