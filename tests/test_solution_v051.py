from pathlib import Path

import pytest

from workflow.config import (
    default_config_path,
    load_yaml,
    solution_definition,
    target_ionic_strength_molar,
    validate_config,
)
from workflow.errors import ConfigurationError


def _config(*, protein_only: bool = False) -> dict:
    config = load_yaml(default_config_path())
    selected = ["component_1"] if protein_only else ["component_1", "component_2"]
    config["components"].update({
        "selected": selected,
        "proteins": ["component_1"],
        "ligands": [] if protein_only else ["component_2"],
        "protein": "component_1",
        "ligand": None if protein_only else "component_2",
        "mode": "protein-only" if protein_only else "protein-ligand",
        "component_1": "component_1",
        "component_2": None if protein_only else "component_2",
    })
    return config


def test_protein_only_and_protein_ligand_are_supported() -> None:
    validate_config(_config(protein_only=True), require_files=False)
    validate_config(_config(), require_files=False)


@pytest.mark.parametrize(
    "selected",
    [[], ["component_1", "component_1"]],
)
def test_selection_rejects_missing_or_duplicate_component(selected: list[str]) -> None:
    config = _config()
    config["components"]["selected"] = selected
    if not selected:
        config["components"].update({
            "proteins": [], "ligands": [],
            "protein": None, "ligand": None,
            "component_1": None, "component_2": None,
        })
    with pytest.raises(ConfigurationError):
        validate_config(config, require_files=False)


def test_three_components_with_explicit_multi_roles_are_supported() -> None:
    config = _config()
    config["components"].update({
        "selected": ["component_1", "component_2", "component_3"],
        "proteins": ["component_1", "component_2"],
        "ligands": ["component_3"],
        "primary_ligand": "component_3",
    })
    validate_config(config, require_files=False)


def test_kcl_and_record_only_organic_solution() -> None:
    config = _config()
    config["environment"]["solution"].update({"component": "KCl", "amount": 250})
    validate_config(config, require_files=False)
    assert solution_definition(config)["component"] == "KCl"
    config["environment"]["solution"] = {
        "category": "organic-solvent", "component": "DMSO", "amount": 5,
        "unit": "% v/v", "incorporation": "record-only", "neutralize": True,
    }
    with pytest.raises(ConfigurationError, match="record-only"):
        validate_config(config, require_files=False)


def test_reviewed_nh4cl_configuration(tmp_path: Path) -> None:
    itp = tmp_path / "nh4.itp"
    gro = tmp_path / "nh4.gro"
    itp.write_text("reviewed", encoding="utf-8")
    gro.write_text("reviewed", encoding="utf-8")
    config = _config(protein_only=True)
    config["environment"]["solution"] = {
        "category": "ion",
        "component": "NH4Cl",
        "amount": 150,
        "unit": "mM",
        "incorporation": "automatic-reviewed",
        "neutralize": True,
        "itp": str(itp),
        "gro": str(gro),
        "prm": None,
        "forcefield_family": "amber",
        "molecular_ion_charge": 1,
        "counterion": "CL",
        "counterion_charge": -1,
    }
    validate_config(config, require_files=False)
    assert solution_definition(config)["molecular_ion_charge"] == 1
    # 150 mM reviewed NH4Cl plus an independent 150 mM NaCl bulk salt.
    assert target_ionic_strength_molar(config) == pytest.approx(0.30)
    config["environment"]["salt"]["amount_mM"] = 0
    assert target_ionic_strength_molar(config) == pytest.approx(0.15)


def test_molecular_ion_rejects_wrong_counterion_charge(tmp_path: Path) -> None:
    config = _config(protein_only=True)
    config["environment"]["solution"] = {
        "category": "ion", "component": "NH4Cl", "amount": 10, "unit": "mM",
        "incorporation": "automatic-reviewed", "neutralize": True,
        "itp": str(tmp_path / "missing.itp"), "gro": str(tmp_path / "missing.gro"),
        "forcefield_family": "amber", "molecular_ion_charge": 1,
        "counterion": "CL", "counterion_charge": 1,
    }
    with pytest.raises(ConfigurationError, match="opposite sign"):
        validate_config(config, require_files=False)
