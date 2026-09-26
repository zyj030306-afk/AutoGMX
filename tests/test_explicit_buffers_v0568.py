"""End-to-end reviewed explicit-buffer regressions for AutoGMX 0.5.68."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from workflow.checkpoint import CheckpointStore
from workflow.components import identify_components
from workflow.errors import ConfigurationError
from workflow.explicit_buffer import (
    explicit_buffer_counts,
    explicit_buffer_definition,
    prepare_explicit_buffer,
    validate_explicit_buffer_config,
)
from workflow.system_builder import build_system, gro_residue_counts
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
    charges = [float(charge), 0.0, 0.0]
    rows = "\n".join(
        f"{index} b{index} 1 {residue} {name} {index} {atom_charge:.1f} 12.0"
        for index, (name, atom_charge) in enumerate(zip(["C1", "N1", "O1"], charges), 1)
    )
    path.write_text(
        f"[ moleculetype ]\n{molecule} 3\n\n[ atoms ]\n{rows}\n",
        encoding="utf-8",
    )
    return path


def _config(tmp_path: Path, concentration: float = 400.0) -> dict:
    acid_itp = _itp(tmp_path / "acid.itp", "BUF", "BFA", 0)
    acid_gro = _gro(tmp_path / "acid.gro", "BFA", ["C1", "N1", "O1"])
    base_itp = _itp(tmp_path / "base.itp", "BUF", "BFB", -1)
    base_gro = _gro(tmp_path / "base.gro", "BFB", ["C1", "N1", "O1"])
    return {
        "forcefield": {"protein": "amber99sb-ildn", "ligand": "user-amber", "water": "tip3p"},
        "environment": {
            "ph": 7.48, "system_type": "protein",
            "buffer": {
                "name": "HEPES", "concentration_mM": concentration, "explicit": True,
                "explicit_model": {
                    "parameterization": "import",
                    "ratio_mode": "target-ph", "pka": 7.48,
                    "counter_cation": "NA", "counter_anion": "CL",
                    "forcefield_family": "amber", "confirmed": True,
                    "forms": [
                        {"enabled": True, "form_id": "acid", "label": "HEPES-H",
                         "formal_charge": 0, "fraction": 0.5,
                         "itp": str(acid_itp), "gro": str(acid_gro), "prm": None},
                        {"enabled": True, "form_id": "base", "label": "HEPES-",
                         "formal_charge": -1, "fraction": 0.5,
                         "itp": str(base_itp), "gro": str(base_gro), "prm": None},
                    ],
                },
            },
            "salt": {"component": "NaCl", "amount_mM": 0, "neutralize": True},
            "solution": {"category": "ion", "component": "NaCl", "amount": 0,
                         "unit": "mM", "incorporation": "automatic"},
            "protonation": {"manual_overrides": {}, "allow_default_protonation": True},
        },
        "components": {"selected": ["component_1"], "proteins": ["component_1"],
                       "ligands": [], "protein": "component_1", "ligand": None},
        "box": {"type": "cubic", "distance_nm": 1.0},
        "simulation": {"temperature_K": 300, "pressure_bar": 1, "timestep_fs": 2,
                       "nvt_time_ps": 100, "npt_time_ps": 100,
                       "production_time_ns": 1, "replicas": 1, "constraints": "h-bonds"},
    }


def test_two_form_buffer_validates_prepares_and_computes_counterions(tmp_path: Path) -> None:
    config = _config(tmp_path)
    definition = validate_explicit_buffer_config(config)
    assert definition is not None
    assert [item["fraction"] for item in definition["forms"]] == pytest.approx([0.5, 0.5])
    prepared = prepare_explicit_buffer(config, tmp_path / "prepared")
    assert [item.files.molecule_name for item in prepared] == ["BF1", "BF2"]
    assert [item.files.net_charge for item in prepared] == [0.0, -1.0]
    counts = explicit_buffer_counts(8.0, definition)
    assert [item["count"] for item in counts["forms"]] == [1, 1]
    assert counts["buffer_charge_e"] == -1
    assert counts["counterion"] == "NA"
    assert counts["counterion_count"] == 1


def test_manual_four_form_mixture_allocates_exact_total_and_charge(tmp_path: Path) -> None:
    config = _config(tmp_path, concentration=1000)
    model = config["environment"]["buffer"]["explicit_model"]
    model["ratio_mode"] = "manual"
    template = dict(model["forms"][1])
    model["forms"] = []
    for index, (fraction, charge) in enumerate(((0.4, 0), (0.3, -1), (0.2, -1), (0.1, -2)), 1):
        itp = _itp(tmp_path / f"f{index}.itp", f"M{index}", f"F{index}", charge)
        gro = _gro(tmp_path / f"f{index}.gro", f"F{index}", ["C1", "N1", "O1"])
        model["forms"].append({**template, "form_id": f"f{index}", "label": f"F{index}",
                               "fraction": fraction, "formal_charge": charge,
                               "itp": str(itp), "gro": str(gro)})
    definition = validate_explicit_buffer_config(config)
    plan = explicit_buffer_counts(8.0, definition)
    assert plan["total"] == 5
    assert sum(item["count"] for item in plan["forms"]) == 5
    assert plan["counterion_count"] == abs(plan["buffer_charge_e"])


def test_positive_buffer_forms_request_chloride_counterions(tmp_path: Path) -> None:
    definition = explicit_buffer_definition(_config(tmp_path))
    definition["forms"][0]["formal_charge"] = 1
    definition["forms"][1]["formal_charge"] = 0
    plan = explicit_buffer_counts(8.0, definition)
    assert plan["buffer_charge_e"] == 1
    assert plan["counterion"] == "CL"
    assert plan["counterion_count"] == 1


def test_unconfirmed_or_wrong_target_ph_charge_relation_is_blocked(tmp_path: Path) -> None:
    config = _config(tmp_path)
    config["environment"]["buffer"]["explicit_model"]["confirmed"] = False
    with pytest.raises(ConfigurationError, match="requires confirmation"):
        validate_explicit_buffer_config(config)
    config["environment"]["buffer"]["explicit_model"]["confirmed"] = True
    config["environment"]["buffer"]["explicit_model"]["forms"][1]["formal_charge"] = 0
    with pytest.raises(ConfigurationError, match="form1-1"):
        validate_explicit_buffer_config(config)


def test_topology_installs_every_explicit_buffer_form(tmp_path: Path) -> None:
    config = _config(tmp_path)
    source = tmp_path / "protein.pdb"
    source.write_text(
        "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \nEND\n",
        encoding="utf-8",
    )
    _atoms, selected = identify_components(source)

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
                "1 c3 1 ALA CA 1 0.0 12.0\n\n[ system ]\ntest\n\n"
                "[ molecules ]\nProtein_chain_A 1\n",
                encoding="utf-8",
            )

    result = build_topology(
        source, selected, config, tmp_path / "topology", tmp_path / "reports",
        TopologyRunner(), "gmx",
    )
    records = [item for item in result["buffer_topologies"] if item["kind"] == "explicit-buffer-form"]
    assert [item["molecule_name"] for item in records] == ["BF1", "BF2"]
    topol = (tmp_path / "topology" / "topol.top").read_text(encoding="utf-8")
    assert "BF1                  0" in topol and "BF2                  0" in topol


class _Runner:
    def run(self, command, *, cwd, expected_outputs=(), **_kwargs):
        command = [str(item) for item in command]
        operation = command[1]

        def value(flag: str) -> Path:
            return Path(command[command.index(flag) + 1])

        if operation == "editconf":
            lines = value("-f").read_text(encoding="utf-8").splitlines()
            lines[-1] = "2 2 2"
            value("-o").write_text("\n".join(lines) + "\n", encoding="utf-8")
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
            topology.write_text(topology.read_text(encoding="utf-8").rstrip() + "\nSOL 20\n", encoding="utf-8")
        elif operation == "grompp":
            value("-o").write_bytes(b"fake tpr")
        elif operation == "genion":
            output, topology = value("-o"), value("-p")
            source = Path(cwd).parent / "04_solvation" / "explicit_buffer_solution.gro"
            lines = source.read_text(encoding="utf-8").splitlines()
            atoms = lines[2:2 + int(lines[1])]
            count = int(command[command.index("-np") + 1])
            ion = command[command.index("-pname") + 1]
            replaced = 0
            for index in range(len(atoms) - 1, -1, -1):
                if atoms[index][5:10].strip() == "SOL" and replaced < count:
                    atoms[index] = atoms[index][:5] + f"{ion:<5}{ion:>5}" + atoms[index][15:]
                    replaced += 1
            output.write_text(
                f"counterionized\n{len(atoms)}\n" + "\n".join(atoms) + f"\n{lines[-1]}\n",
                encoding="utf-8",
            )
            text = topology.read_text(encoding="utf-8").replace("SOL 20", f"SOL {20 - count}")
            topology.write_text(text.rstrip() + f"\n{ion} {count}\n", encoding="utf-8")
        else:
            raise AssertionError(operation)
        for output in expected_outputs:
            assert Path(output).is_file()


def test_explicit_buffer_forms_and_counterions_reach_final_md_system(tmp_path: Path) -> None:
    config = _config(tmp_path)
    root = tmp_path / "project"
    topology_dir = root / "02_topology"
    topology_dir.mkdir(parents=True)
    _gro(topology_dir / "complex.gro", "ALA", ["CA"], box="2 2 2")
    prepared = prepare_explicit_buffer(config, topology_dir)
    (topology_dir / "topol.top").write_text(
        '#include "amber99sb-ildn.ff/forcefield.itp"\n'
        '#include "explicit_buffer_form_1.itp"\n#include "explicit_buffer_form_2.itp"\n\n'
        "[ system ]\ntest\n\n[ molecules ]\nProtein 1\nBF1 0\nBF2 0\n",
        encoding="utf-8",
    )
    records = [{
        "kind": "explicit-buffer-form", "form_id": item.form_id, "label": item.label,
        "fraction": item.fraction, "formal_charge": item.formal_charge,
        "molecule_name": item.files.molecule_name, "residue_name": item.files.residue_name,
        "net_charge": item.files.net_charge, "itp": item.files.itp.name, "gro": item.files.gro.name,
    } for item in prepared]
    (topology_dir / "topology_components.json").write_text(json.dumps({
        "component_charges": [{"component_id": "component_1", "atom_start": 1,
                               "atom_end": 1, "net_charge_e": 0}],
        "solution_topology": None, "buffer_topologies": records,
    }), encoding="utf-8")
    config["project"] = {"output_directory": str(root)}
    result = build_system(root, config, _Runner(), "gmx", CheckpointStore(root, config))
    counts = gro_residue_counts(Path(result["coordinates"]))
    assert counts["BFA"] == 1 and counts["BFB"] == 1
    assert counts["NA"] == 1
    summary = result["summary"]["explicit_buffer"]
    assert summary["total_buffer_count"] == 2
    assert summary["stoichiometric_counterion"] == "NA"
    assert summary["stoichiometric_counterion_count"] == 1
    assert result["groups"]["Experimental_buffer"] is not None
    resumed = build_system(root, config, _Runner(), "gmx", CheckpointStore(root, config))
    assert gro_residue_counts(Path(resumed["coordinates"])) == counts
