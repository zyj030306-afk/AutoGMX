import argparse
from pathlib import Path

from md_workflow import init_project
from workflow.config import load_yaml


def _arguments(source: Path, output: Path, **updates) -> argparse.Namespace:
    values = {
        "input": str(source), "output": str(output), "name": "roles",
        "components": "component_1,component_3", "protein_only": False,
        "ligand_method": "acpype", "ligand_itp": None, "ligand_gro": None,
        "ligand_prm": None, "ligand_forcefield_family": None,
        "solution_category": None, "solution_component": None, "solution_amount": None,
        "solution_unit": None, "solvent_itp": None, "solvent_gro": None,
        "solvent_prm": None, "solvent_forcefield_family": None,
        "molecular_ion_charge": None, "counterion": None, "counterion_charge": None,
        "non_interactive": True, "yes": True,
    }
    values.update(updates)
    return argparse.Namespace(**values)


def test_noninteractive_cli_preserves_protein_and_ligand_roles(tmp_path: Path) -> None:
    source = tmp_path / "complex.pdb"
    source.write_text(
        "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \n"
        "ATOM      2  CA  GLY B   1       4.000   0.000   0.000  1.00  0.00           C  \n"
        "HETATM    3  C1  LIG G   1       2.000   2.000   0.000  1.00  0.00           C  \n"
        "HETATM    4  C2  LIG G   1       3.000   2.000   0.000  1.00  0.00           C  \nEND\n",
        encoding="utf-8",
    )
    config_path = init_project(_arguments(source, tmp_path / "project"))
    config = load_yaml(config_path)
    assert config["components"]["selected"] == ["component_1", "component_3"]
    assert config["components"]["protein"] == "component_1"
    assert config["components"]["ligand"] == "component_3"
    assert config["components"]["mode"] == "protein-ligand"


def test_noninteractive_cli_supports_protein_only(tmp_path: Path) -> None:
    source = tmp_path / "protein.pdb"
    source.write_text(
        "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \nEND\n",
        encoding="utf-8",
    )
    config_path = init_project(_arguments(
        source, tmp_path / "protein_project", components="component_1", protein_only=True,
    ))
    config = load_yaml(config_path)
    assert config["components"]["selected"] == ["component_1"]
    assert config["components"]["ligand"] is None
    assert config["components"]["mode"] == "protein-only"
