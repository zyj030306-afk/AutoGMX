"""Automatic GAFF2/AM1-BCC solvent and molecular-ion parameterization (0.5.5+)."""

from __future__ import annotations

import shutil as _shutil
from pathlib import Path

import pytest

from workflow.config import (
    MOLECULAR_ION_PRESETS, ORGANIC_SOLVENT_PRESETS, default_config_path,
    load_yaml, solution_definition, validate_config,
)
from workflow.cosolvent import prepare_organic_solvent
from workflow.errors import ConfigurationError, DependencyError
from workflow.molecular_ions import prepare_molecular_ion


def _write_mock_acpype_output(acpype_dir: Path, basename: str, atoms) -> None:
    """Write a minimal single-residue GAFF2 ITP/GRO like ACPYPE would."""
    acpype_dir.mkdir(parents=True, exist_ok=True)
    itp = ["[ moleculetype ]", "; name  nrexcl", f"{basename} 3", "", "[ atoms ]"]
    for index, (name, atom_type, charge) in enumerate(atoms, 1):
        itp.append(f"{index} {atom_type} 1 {basename} {name} 1 {charge:.4f} 12.000")
    (acpype_dir / f"{basename}_GMX.itp").write_text("\n".join(itp) + "\n", encoding="utf-8")
    gro = ["mock GAFF2 single molecule", str(len(atoms))]
    for index, (name, _type, _charge) in enumerate(atoms, 1):
        gro.append(
            f"{1:>5}{basename:<5}{name:>5}{index:>5}"
            f"{0.1 * index:8.3f}{0.0:8.3f}{0.0:8.3f}"
        )
    gro.append("   1.00000   1.00000   1.00000")
    (acpype_dir / f"{basename}_GMX.gro").write_text("\n".join(gro) + "\n", encoding="utf-8")


_NEUTRAL_ATOMS = [("C1", "c3", 0.100), ("O1", "o", -0.200), ("S1", "s6", 0.100)]
_CATION_ATOMS = [
    ("N1", "n4", -0.800), ("H1", "hn", 0.450), ("H2", "hn", 0.450),
    ("H3", "hn", 0.450), ("H4", "hn", 0.450),
]


class MockRunner:
    """Emulate Open Babel (--gen3d) and ACPYPE (-c bcc) file production."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        command = [str(item) for item in command]
        self.commands.append(command)
        cwd = Path(cwd)
        exe = Path(command[0]).name
        if "obabel" in exe:
            out = Path(command[command.index("-O") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            charge = 1.0 if "[NH4+]" in " ".join(command) else 0.0
            # Synthetic transport fixture, not molecular identity evidence:
            # neutral O and N+ both have even electron counts.
            element = "N" if charge else "O"
            out.write_text(
                "@<TRIPOS>MOLECULE\nmock\n1 0 1 0 0\nSMALL\nUSER_CHARGES\n\n"
                "@<TRIPOS>ATOM\n"
                f"1 {element}1 0.0 0.0 0.0 {element}.3 1 MIO {charge:.1f}\n"
                "@<TRIPOS>BOND\n@<TRIPOS>SUBSTRUCTURE\n1 MIO 1\n",
                encoding="utf-8",
            )
        elif "acpype" in exe:
            basename = command[command.index("-b") + 1]
            charge = int(command[command.index("-n") + 1])
            atoms = _CATION_ATOMS if charge != 0 else _NEUTRAL_ATOMS
            _write_mock_acpype_output(cwd / f"{basename}.acpype", basename, atoms)
        for output in expected_outputs:
            assert Path(output).is_file(), f"expected output missing: {output}"
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()


def _grant_tools(monkeypatch):
    monkeypatch.setattr(
        _shutil, "which",
        lambda name: f"/usr/bin/{name}" if name in {"acpype", "obabel", "antechamber"} else None,
    )


def test_solution_definition_carries_parameterization_and_smiles():
    auto = solution_definition({"environment": {"solution": {
        "category": "organic-solvent", "component": "DMSO", "amount": 5,
        "unit": "% v/v", "incorporation": "automatic-reviewed", "parameterization": "acpype",
    }}})
    assert auto["parameterization"] == "acpype"
    # SMILES falls back to the built-in preset when not given.
    assert auto["smiles"] == ORGANIC_SOLVENT_PRESETS["DMSO"]["smiles"]
    default = solution_definition({"environment": {"solution": {
        "category": "organic-solvent", "component": "DMSO", "amount": 5, "unit": "% v/v",
    }}})
    assert default["parameterization"] == "import"


def _base_validation_config() -> dict:
    config = load_yaml(default_config_path())
    config["components"].update({
        "selected": ["component_1"],
        "proteins": ["component_1"],
        "ligands": [],
        "protein": "component_1",
        "ligand": None,
    })
    return config


def test_validation_allows_auto_molecular_ion_without_prebuilt_files():
    config = _base_validation_config()
    config["environment"]["solution"] = {
        "category": "ion", "component": "NH4Cl", "amount": 150, "unit": "mM",
        "incorporation": "automatic-reviewed", "parameterization": "acpype",
        "smiles": "[NH4+]", "forcefield_family": "amber",
        "molecular_ion_charge": 1, "counterion": "CL", "counterion_charge": -1,
        "itp": None, "gro": None, "prm": None,
    }
    validate_config(config, require_files=False)


def test_validation_still_requires_files_for_imported_molecular_ion():
    config = _base_validation_config()
    config["environment"]["solution"] = {
        "category": "ion", "component": "NH4Cl", "amount": 150, "unit": "mM",
        "incorporation": "automatic-reviewed", "parameterization": "import",
        "forcefield_family": "amber", "molecular_ion_charge": 1,
        "counterion": "CL", "counterion_charge": -1,
        "itp": None, "gro": None, "prm": None,
    }
    with pytest.raises(ConfigurationError, match="solution.itp"):
        validate_config(config, require_files=False)


@pytest.mark.parametrize("component", sorted(ORGANIC_SOLVENT_PRESETS))
def test_auto_common_cosolvents_generate_and_validate(component, tmp_path, monkeypatch):
    _grant_tools(monkeypatch)
    config = {
        "forcefield": {"protein": "amber99sb-ildn"},
        "environment": {"solution": {
            "category": "organic-solvent", "component": component, "amount": 5, "unit": "% v/v",
            "incorporation": "automatic-reviewed", "parameterization": "acpype",
        }},
    }
    runner = MockRunner()
    result = prepare_organic_solvent(config, tmp_path, runner)
    assert result is not None
    assert abs(result.net_charge) < 1e-3
    assert any("obabel" in Path(cmd[0]).name for cmd in runner.commands)
    assert any("acpype" in Path(cmd[0]).name for cmd in runner.commands)
    assert any(
        ORGANIC_SOLVENT_PRESETS[component]["smiles"] in " ".join(cmd)
        for cmd in runner.commands
    )
    assert (tmp_path / "cosolvent.itp").is_file() and (tmp_path / "cosolvent.gro").is_file()


def test_auto_molecular_ion_uses_preset_smiles(tmp_path, monkeypatch):
    _grant_tools(monkeypatch)
    config = {
        "forcefield": {"protein": "amber14sb"},
        "environment": {"solution": {
            "category": "ion", "component": "NH4Cl", "amount": 150, "unit": "mM",
            "incorporation": "automatic-reviewed", "parameterization": "acpype",
            "molecular_ion_charge": 1, "counterion": "CL", "counterion_charge": -1,
        }},
    }
    result = prepare_molecular_ion(config, tmp_path, MockRunner())
    assert result is not None
    assert abs(result.net_charge - 1.0) < 1e-3
    assert MOLECULAR_ION_PRESETS["NH4Cl"]["smiles"] == "[NH4+]"


def test_auto_route_requires_amber(tmp_path, monkeypatch):
    _grant_tools(monkeypatch)
    config = {
        "forcefield": {"protein": "charmm36-jul2022"},
        "environment": {"solution": {
            "category": "organic-solvent", "component": "DMSO", "amount": 5, "unit": "% v/v",
            "incorporation": "automatic-reviewed", "parameterization": "acpype", "smiles": "CS(C)=O",
        }},
    }
    with pytest.raises(ConfigurationError):
        prepare_organic_solvent(config, tmp_path, MockRunner())


def test_auto_route_requires_runner(tmp_path):
    config = {
        "forcefield": {"protein": "amber99sb-ildn"},
        "environment": {"solution": {
            "category": "organic-solvent", "component": "DMSO", "amount": 5, "unit": "% v/v",
            "incorporation": "automatic-reviewed", "parameterization": "acpype", "smiles": "CS(C)=O",
        }},
    }
    with pytest.raises(ConfigurationError):
        prepare_organic_solvent(config, tmp_path, None)


def test_auto_route_missing_tools_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(_shutil, "which", lambda name: None)
    config = {
        "forcefield": {"protein": "amber99sb-ildn"},
        "environment": {"solution": {
            "category": "organic-solvent", "component": "DMSO", "amount": 5, "unit": "% v/v",
            "incorporation": "automatic-reviewed", "parameterization": "acpype", "smiles": "CS(C)=O",
        }},
    }
    with pytest.raises(DependencyError):
        prepare_organic_solvent(config, tmp_path, MockRunner())


def test_import_route_unchanged_default(tmp_path, monkeypatch):
    # With no parameterization set, a co-solvent still requires reviewed ITP/GRO.
    _grant_tools(monkeypatch)
    config = {
        "forcefield": {"protein": "amber99sb-ildn"},
        "environment": {"solution": {
            "category": "organic-solvent", "component": "DMSO", "amount": 5, "unit": "% v/v",
            "incorporation": "automatic-reviewed",
        }},
    }
    with pytest.raises(ConfigurationError):
        prepare_organic_solvent(config, tmp_path, MockRunner())
