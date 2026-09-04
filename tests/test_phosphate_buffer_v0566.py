"""Explicit K2HPO4/KH2PO4 buffer regressions for 0.5.66."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from PySide6.QtWidgets import QApplication

from app.gui.phosphate_buffer_panel import PhosphateBufferPanel
from workflow.checkpoint import CheckpointStore
from workflow.config import load_config
from workflow.errors import ConfigurationError
from workflow.phosphate_buffer import (
    phosphate_buffer_counts,
    prepare_phosphate_buffer,
    validate_phosphate_buffer_config,
)
from workflow.system_builder import build_system, gro_residue_counts, planned_bulk_ion_counts
from workflow.components import identify_components
from workflow.solvent_selection import recommend_solvent_plan
from workflow.topology import build_topology


def _gro(path: Path, residue: str, atoms: list[str], box: str = "0 0 0") -> Path:
    rows = [
        f"{1:5d}{residue:<5}{name:>5}{index:5d}"
        f"{0.1 * index:8.3f}{0.1:8.3f}{0.1:8.3f}"
        for index, name in enumerate(atoms, 1)
    ]
    path.write_text(
        f"{residue}\n{len(rows)}\n" + "\n".join(rows) + f"\n{box}\n",
        encoding="utf-8",
    )
    return path


def _itp(path: Path, molecule: str, residue: str, charge: int) -> Path:
    charges = [float(charge), 0.0, 0.0, 0.0, 0.0]
    rows = "\n".join(
        f"{index} p{index} 1 {residue} {name} {index} {atom_charge:.1f} 16.0"
        for index, (name, atom_charge) in enumerate(
            zip(["P", "O1", "O2", "O3", "O4"], charges), 1,
        )
    )
    path.write_text(
        f"[ moleculetype ]\n{molecule} 3\n\n[ atoms ]\n{rows}\n",
        encoding="utf-8",
    )
    return path


def _config(tmp_path: Path, *, concentration: float = 400.0) -> dict:
    acid_itp = _itp(tmp_path / "acid.itp", "PHO", "P1A", -1)
    acid_gro = _gro(tmp_path / "acid.gro", "P1A", ["P", "O1", "O2", "O3", "O4"])
    base_itp = _itp(tmp_path / "base.itp", "PHO", "P2A", -2)
    base_gro = _gro(tmp_path / "base.gro", "P2A", ["P", "O1", "O2", "O3", "O4"])
    return {
        "forcefield": {"protein": "amber99sb-ildn", "water": "tip3p"},
        "environment": {
            "ph": 7.2,
            "buffer": {
                "name": "phosphate", "concentration_mM": concentration,
                "parameterization": "import",
                "explicit": True, "ratio_mode": "target-ph", "pka2": 7.2,
                "manual_k2hpo4_fraction": 0.5, "forcefield_family": "amber",
                "confirmed": True,
                "forms": {
                    "KH2PO4": {"itp": str(acid_itp), "gro": str(acid_gro), "prm": None},
                    "K2HPO4": {"itp": str(base_itp), "gro": str(base_gro), "prm": None},
                },
            },
            "salt": {"component": "NaCl", "amount_mM": 0, "neutralize": True},
            "solution": {
                "category": "ion", "component": "NaCl", "amount": 0,
                "unit": "mM", "incorporation": "automatic",
            },
        },
        "components": {
            "selected": ["component_1"], "proteins": ["component_1"],
            "ligands": [], "protein": "component_1", "ligand": None,
        },
        "box": {"type": "cubic", "distance_nm": 1.0},
        "simulation": {
            "temperature_K": 300, "pressure_bar": 1,
            "timestep_fs": 2, "nvt_time_ps": 100, "npt_time_ps": 100,
            "production_time_ns": 1, "replicas": 1, "constraints": "h-bonds",
        },
    }


def test_reviewed_pair_validates_and_is_renamed_without_touching_sources(tmp_path: Path) -> None:
    config = _config(tmp_path)
    definition = validate_phosphate_buffer_config(config)
    assert definition is not None
    assert definition["kh2po4_fraction"] == pytest.approx(0.5)
    source = Path(config["environment"]["buffer"]["forms"]["K2HPO4"]["itp"])
    original = source.read_text(encoding="utf-8")
    prepared = prepare_phosphate_buffer(config, tmp_path / "topology")
    assert [item.molecule_name for item in prepared] == ["PB1", "PB2"]
    assert [item.net_charge for item in prepared] == [-1.0, -2.0]
    assert source.read_text(encoding="utf-8") == original


def test_target_ph_ratio_and_integer_stoichiometry() -> None:
    counts = phosphate_buffer_counts(8.0, 400.0, 0.5)
    assert counts["total"] == 2
    assert counts["KH2PO4"] == 1
    assert counts["K2HPO4"] == 1
    assert counts["potassium_counterions"] == 3


def test_unconfirmed_or_out_of_range_two_form_model_is_blocked(tmp_path: Path) -> None:
    config = _config(tmp_path)
    config["environment"]["buffer"]["confirmed"] = False
    with pytest.raises(ConfigurationError, match="requires confirmation"):
        validate_phosphate_buffer_config(config)
    config["environment"]["buffer"]["confirmed"] = True
    config["environment"]["ph"] = 3.0
    with pytest.raises(ConfigurationError, match="pH 5.5 to 9.5"):
        validate_phosphate_buffer_config(config)


def test_relative_buffer_parameter_paths_are_resolved_from_project_yaml(tmp_path: Path) -> None:
    config = _config(tmp_path)
    input_structure = tmp_path / "protein.pdb"
    input_structure.write_text(
        "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \nEND\n",
        encoding="utf-8",
    )
    config["project"] = {
        "input_structure": input_structure.name,
        "output_directory": "output",
    }
    for form in config["environment"]["buffer"]["forms"].values():
        for key in ("itp", "gro"):
            form[key] = Path(form[key]).name
    project_yaml = tmp_path / "project.yaml"
    project_yaml.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")

    loaded = load_config(project_yaml)
    forms = loaded["environment"]["buffer"]["forms"]
    assert Path(forms["KH2PO4"]["itp"]) == (tmp_path / "acid.itp").resolve()
    assert Path(forms["K2HPO4"]["gro"]) == (tmp_path / "base.gro").resolve()


def test_explicit_phosphate_blocks_a_second_molecular_additive(tmp_path: Path) -> None:
    config = _config(tmp_path)
    config["environment"]["solution"] = {
        "category": "organic-solvent",
        "component": "methanol",
        "amount": 5,
        "unit": "% v/v",
        "incorporation": "automatic-reviewed",
    }
    plan = recommend_solvent_plan(config)
    assert any("暂不能与额外分子离子或有机共溶剂" in item for item in plan["blocking"])


def test_reserved_buffer_potassium_does_not_reduce_requested_bulk_kcl(tmp_path: Path) -> None:
    coordinates = _gro(
        tmp_path / "ions.gro", "K", ["K", "K", "K"], box="2 2 2",
    )
    plan = planned_bulk_ion_counts(
        coordinates, cation="K", anion="CL", target_mM=400,
        neutralize=False, current_net_charge_e=0,
        reserved_ion_counts={"K": 3},
    )
    assert plan["existing_cations"] == 0
    assert plan["reserved_ion_counts"] == {"K": 3}
    assert plan["add_cations"] == plan["target_pairs"]


def test_gui_panel_exposes_safe_default_and_ph_ratio() -> None:
    app = QApplication.instance() or QApplication([])
    panel = PhosphateBufferPanel()
    panel.set_active(True)
    panel.set_target_ph(7.2)
    config = panel.configuration("amber")
    assert config["ratio_mode"] == "target-ph"
    assert config["manual_k2hpo4_fraction"] == pytest.approx(0.5)
    assert config["confirmed"] is False
    assert "50.00%" in panel.ratio_summary.text()
    panel.close()
    app.processEvents()


def test_topology_installs_both_buffer_forms_with_unique_molecule_names(tmp_path: Path) -> None:
    config = _config(tmp_path)
    config["environment"]["protonation"] = {
        "manual_overrides": {}, "allow_default_protonation": True,
    }
    config["forcefield"]["ligand"] = "user-amber"
    source = tmp_path / "protein.pdb"
    source.write_text(
        "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \nEND\n",
        encoding="utf-8",
    )
    _atoms_found, selected = identify_components(source)

    class TopologyRunner:
        def run(self, command, *, cwd, **_kwargs):
            output = Path(cwd) / command[command.index("-o") + 1]
            output.write_text(
                "protein\n1\n    1ALA     CA    1   0.100   0.100   0.100\n0 0 0\n",
                encoding="utf-8",
            )
            top = Path(cwd) / command[command.index("-p") + 1]
            top.write_text(
                '#include "amber99sb-ildn.ff/forcefield.itp"\n\n'
                "[ moleculetype ]\nProtein_chain_A 3\n\n[ atoms ]\n"
                "1 c3 1 ALA CA 1 0.0 12.0\n\n"
                "[ system ]\ntest\n\n[ molecules ]\nProtein_chain_A 1\n",
                encoding="utf-8",
            )

    result = build_topology(
        source, selected, config, tmp_path / "built_topology",
        tmp_path / "reports", TopologyRunner(), "gmx",
    )
    assert [item["molecule_name"] for item in result["buffer_topologies"]] == ["PB1", "PB2"]
    topol = (tmp_path / "built_topology" / "topol.top").read_text(encoding="utf-8")
    assert "PB1                  0" in topol
    assert "PB2                  0" in topol
    assert '#include "phosphate_h2po4.itp"' in topol
    assert '#include "phosphate_hpo4.itp"' in topol


class _Runner:
    def run(self, command, *, cwd, expected_outputs=(), **_kwargs):
        command = [str(item) for item in command]
        operation = command[1]

        def value(flag: str) -> Path:
            return Path(command[command.index(flag) + 1])

        if operation == "editconf":
            source, output = value("-f"), value("-o")
            lines = source.read_text(encoding="utf-8").splitlines()
            lines[-1] = "2 2 2"
            output.write_text("\n".join(lines) + "\n", encoding="utf-8")
        elif operation == "insert-molecules":
            source, molecule, output = value("-f"), value("-ci"), value("-o")
            count = int(command[command.index("-nmol") + 1])
            source_lines = source.read_text(encoding="utf-8").splitlines()
            molecule_lines = molecule.read_text(encoding="utf-8").splitlines()
            atoms = source_lines[2:2 + int(source_lines[1])]
            template = molecule_lines[2:2 + int(molecule_lines[1])]
            residue = template[0][5:10].strip()
            for copy in range(count):
                for raw in template:
                    atoms.append(
                        f"{copy + 10:5d}{residue:<5}{raw[10:15]}{len(atoms) + 1:5d}"
                        f"{0.2 + copy * 0.05:8.3f}{0.2:8.3f}{0.2:8.3f}"
                    )
            output.write_text(
                f"inserted\n{len(atoms)}\n" + "\n".join(atoms) + f"\n{source_lines[-1]}\n",
                encoding="utf-8",
            )
        elif operation == "solvate":
            source, output, topology = value("-cp"), value("-o"), value("-p")
            lines = source.read_text(encoding="utf-8").splitlines()
            atoms = lines[2:2 + int(lines[1])]
            for number in range(20):
                atoms.append(
                    f"{100 + number:5d}{'SOL':<5}{'OW':>5}{len(atoms) + 1:5d}"
                    f"{0.5:8.3f}{0.5:8.3f}{0.5:8.3f}"
                )
            output.write_text(
                f"solvated\n{len(atoms)}\n" + "\n".join(atoms) + f"\n{lines[-1]}\n",
                encoding="utf-8",
            )
            text = topology.read_text(encoding="utf-8")
            topology.write_text(text.rstrip() + "\nSOL                  20\n", encoding="utf-8")
        elif operation == "grompp":
            value("-o").write_bytes(b"fake tpr")
        elif operation == "genion":
            output, topology = value("-o"), value("-p")
            source = Path(cwd).parent / "04_solvation" / "phosphate_buffer_solution.gro"
            lines = source.read_text(encoding="utf-8").splitlines()
            atoms = lines[2:2 + int(lines[1])]
            count = int(command[command.index("-np") + 1])
            replaced = 0
            for index in range(len(atoms) - 1, -1, -1):
                if atoms[index][5:10].strip() == "SOL" and replaced < count:
                    atoms[index] = atoms[index][:5] + f"{'K':<5}{'K':>5}" + atoms[index][15:]
                    replaced += 1
            output.write_text(
                f"potassiumized\n{len(atoms)}\n" + "\n".join(atoms) + f"\n{lines[-1]}\n",
                encoding="utf-8",
            )
            text = topology.read_text(encoding="utf-8")
            text = text.replace("SOL                  20", f"SOL                  {20 - count}")
            topology.write_text(text.rstrip() + f"\nK                    {count}\n", encoding="utf-8")
        else:
            raise AssertionError(operation)
        for output in expected_outputs:
            assert Path(output).is_file()


def test_explicit_phosphate_builds_two_forms_and_stoichiometric_k(tmp_path: Path) -> None:
    config = _config(tmp_path)
    root = tmp_path / "project"
    topology_dir = root / "02_topology"
    topology_dir.mkdir(parents=True)
    _gro(topology_dir / "complex.gro", "ALA", ["CA"], box="2 2 2")
    prepared = prepare_phosphate_buffer(config, topology_dir)
    (topology_dir / "topol.top").write_text(
        '#include "amber99sb-ildn.ff/forcefield.itp"\n'
        '#include "phosphate_h2po4.itp"\n#include "phosphate_hpo4.itp"\n\n'
        "[ system ]\ntest\n\n[ molecules ]\nProtein 1\nPB1 0\nPB2 0\n",
        encoding="utf-8",
    )
    buffer_topologies = [
        {
            "kind": "phosphate-buffer-form", "formula": formula, "species": species,
            "molecule_name": item.molecule_name, "residue_name": item.residue_name,
            "net_charge": item.net_charge, "itp": item.itp.name, "gro": item.gro.name,
        }
        for (formula, species), item in zip(
            (("KH2PO4", "H2PO4-"), ("K2HPO4", "HPO4^2-")), prepared,
        )
    ]
    (topology_dir / "topology_components.json").write_text(json.dumps({
        "component_charges": [{
            "component_id": "component_1", "atom_start": 1, "atom_end": 1,
            "net_charge_e": 0,
        }],
        "solution_topology": None,
        "buffer_topologies": buffer_topologies,
    }), encoding="utf-8")
    config["project"] = {"output_directory": str(root)}
    result = build_system(root, config, _Runner(), "gmx", CheckpointStore(root, config))
    counts = gro_residue_counts(Path(result["coordinates"]))
    assert counts["P1A"] == 1
    assert counts["P2A"] == 1
    assert counts["K"] == 3
    summary = result["summary"]["phosphate_buffer"]
    assert summary["KH2PO4_count"] == 1
    assert summary["K2HPO4_count"] == 1
    assert summary["stoichiometric_K_count"] == 3
    assert result["groups"]["Phosphate_buffer"] is not None
