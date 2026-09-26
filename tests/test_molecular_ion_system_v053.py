from pathlib import Path
from copy import deepcopy

import pytest

from workflow.checkpoint import CheckpointStore
from workflow.config import default_config_path, load_yaml
from workflow.errors import ValidationError
from workflow.system_builder import (
    _validate_existing_ion_stage,
    build_system,
    gro_residue_counts,
)


def _gro(title: str, atom_lines: list[str], box: str = "2.00000 2.00000 2.00000") -> str:
    return f"{title}\n{len(atom_lines)}\n" + "\n".join(atom_lines) + f"\n{box}\n"


def _atoms(path: Path) -> tuple[list[str], str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    count = int(lines[1])
    return lines[2:2 + count], lines[2 + count]


class FakeGromacsRunner:
    """A coordinate/topology state double for molecular-ion orchestration."""

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(), **_kwargs):
        command = [str(item) for item in command]
        operation = command[1]

        def value(flag: str) -> Path:
            return Path(command[command.index(flag) + 1])

        if operation == "editconf":
            source, output = value("-f"), value("-o")
            atoms, _box = _atoms(source)
            output.write_text(_gro("boxed", atoms), encoding="utf-8")
        elif operation == "insert-molecules":
            source, molecule, output = value("-f"), value("-ci"), value("-o")
            count = int(command[command.index("-nmol") + 1])
            atoms, box = _atoms(source)
            molecule_atoms, _molecule_box = _atoms(molecule)
            combined = list(atoms)
            atom_index = len(combined)
            for copy_number in range(1, count + 1):
                for raw in molecule_atoms:
                    atom_index += 1
                    atom_name = raw[10:15]
                    combined.append(
                        f"{copy_number + 1:5d}{'NH4':<5}{atom_name}{atom_index:5d}"
                        f"{0.2 + copy_number * 0.01:8.3f}{0.2:8.3f}{0.2:8.3f}"
                    )
            output.write_text(_gro("with molecular ion", combined, box), encoding="utf-8")
        elif operation == "solvate":
            source, output, topology = value("-cp"), value("-o"), value("-p")
            atoms, box = _atoms(source)
            combined = list(atoms)
            first_residue = 100
            for number in range(12):
                combined.append(
                    f"{first_residue + number:5d}{'SOL':<5}{'OW':>5}{len(combined) + 1:5d}"
                    f"{0.5 + number * 0.01:8.3f}{0.5:8.3f}{0.5:8.3f}"
                )
            output.write_text(_gro("solvated", combined, box), encoding="utf-8")
            text = topology.read_text(encoding="utf-8")
            topology.write_text(text.rstrip() + "\nSOL                  12\n", encoding="utf-8")
        elif operation == "grompp":
            value("-o").write_bytes(b"fake tpr")
        elif operation == "genion":
            output, topology = value("-o"), value("-p")
            coordinate_input = (
                Path(cwd).parent / "04_solvation" / "molecular_ion_solution.gro"
                if "-nn" in command or "-np" in command
                else Path(cwd) / "counterionized.gro"
            )
            atoms, box = _atoms(coordinate_input)
            count = int(command[command.index("-nn") + 1]) if "-nn" in command else 0
            if count:
                replaced = 0
                for index in range(len(atoms) - 1, -1, -1):
                    if atoms[index][5:10].strip() == "SOL" and replaced < count:
                        raw = atoms[index]
                        atoms[index] = raw[:5] + f"{'CL':<5}{'CL':>5}" + raw[15:]
                        replaced += 1
                text = topology.read_text(encoding="utf-8")
                text = text.replace("SOL                  12", f"SOL                  {12 - count}")
                lines = [
                    line for line in text.splitlines()
                    if not line.split(";", 1)[0].strip().startswith("CL ")
                ]
                total_cl = sum(raw[5:10].strip() == "CL" for raw in atoms)
                if total_cl:
                    lines.append(f"CL                   {total_cl}")
                topology.write_text("\n".join(lines) + "\n", encoding="utf-8")
            output.write_text(_gro("ionized", atoms, box), encoding="utf-8")
        else:
            raise AssertionError(f"Unexpected fake GROMACS operation: {operation}")

        for output in expected_outputs:
            assert Path(output).is_file()
        return None


class NoCommandRunner:
    def run(self, *_args, **_kwargs):
        raise AssertionError("legacy recovery must not rerun a GROMACS command")


def test_molecular_ion_build_sequence_and_summary(tmp_path: Path) -> None:
    root = tmp_path / "project"
    topology_dir = root / "02_topology"
    topology_dir.mkdir(parents=True)
    protein_atom = "    1ALA     CA    1   0.100   0.100   0.100"
    (topology_dir / "complex.gro").write_text(_gro("protein", [protein_atom]), encoding="utf-8")
    (topology_dir / "molecular_ion.gro").write_text(
        _gro("ammonium", [
            "    1NH4      N    1   0.100   0.100   0.100",
            "    1NH4     H1    2   0.110   0.100   0.100",
            "    1NH4     H2    3   0.090   0.100   0.100",
            "    1NH4     H3    4   0.100   0.110   0.100",
            "    1NH4     H4    5   0.100   0.090   0.100",
        ], "0 0 0"),
        encoding="utf-8",
    )
    (topology_dir / "molecular_ion.itp").write_text("[ moleculetype ]\nNH4 3\n", encoding="utf-8")
    (topology_dir / "topol.top").write_text(
        '#include "amber99sb-ildn.ff/forcefield.itp"\n'
        '#include "molecular_ion.itp"\n\n'
        "[ system ]\ntest\n\n[ molecules ]\nProtein              1\nNH4                  0\n",
        encoding="utf-8",
    )
    (topology_dir / "topology_components.json").write_text(
        '{"component_charges":[{"component_id":"component_1","atom_start":1,"atom_end":1}],'
        '"solution_topology":{"kind":"molecular-ion","molecule_name":"NH4",'
        '"residue_name":"NH4","net_charge":1.0,"itp":"molecular_ion.itp",'
        '"gro":"molecular_ion.gro","prm":null}}',
        encoding="utf-8",
    )
    config = load_yaml(default_config_path())
    config["project"]["output_directory"] = str(root)
    config["components"].update({
        "selected": ["component_1"], "protein": "component_1", "ligand": None,
        "mode": "protein-only", "component_1": "component_1", "component_2": None,
    })
    config["environment"]["solution"] = {
        "category": "ion", "component": "NH4Cl", "amount": 150, "unit": "mM",
        "incorporation": "automatic-reviewed", "neutralize": True,
        "itp": str(topology_dir / "molecular_ion.itp"),
        "gro": str(topology_dir / "molecular_ion.gro"), "prm": None,
        "forcefield_family": "amber", "molecular_ion_charge": 1,
        "counterion": "CL", "counterion_charge": -1,
    }
    result = build_system(
        root, config, FakeGromacsRunner(), "gmx", CheckpointStore(root, config),
    )
    final = Path(result["coordinates"])
    counts = gro_residue_counts(final)
    assert counts["NH4"] == 1
    assert counts["CL"] == 1
    assert result["summary"]["molecular_ion"]["molecule_count"] == 1
    assert result["groups"]["Molecular_ion"] is not None

    changed = deepcopy(config)
    changed["environment"]["salt"].update({
        "enabled": False, "component": None, "amount_mM": 0,
    })
    with pytest.raises(ValidationError, match="rebuild 05_ions"):
        build_system(
            root, changed, NoCommandRunner(), "gmx", CheckpointStore(root, changed),
        )


@pytest.mark.parametrize(
    "missing_snapshot_names",
    [
        ("topol_before_solvation.top", "topol_preion.top", "topol_postion.top"),
        ("topol_preion.top",),
        ("topol_postion.top",),
    ],
)
def test_completed_legacy_ion_system_recovers_missing_topology_snapshots(
    tmp_path: Path, missing_snapshot_names: tuple[str, ...],
) -> None:
    root = tmp_path / "project"
    topology_dir = root / "02_topology"
    topology_dir.mkdir(parents=True)
    protein_atom = "    1ALA     CA    1   0.100   0.100   0.100"
    (topology_dir / "complex.gro").write_text(
        _gro("protein", [protein_atom]), encoding="utf-8",
    )
    (topology_dir / "molecular_ion.gro").write_text(
        _gro("ammonium", [
            "    1NH4      N    1   0.100   0.100   0.100",
            "    1NH4     H1    2   0.110   0.100   0.100",
            "    1NH4     H2    3   0.090   0.100   0.100",
            "    1NH4     H3    4   0.100   0.110   0.100",
            "    1NH4     H4    5   0.100   0.090   0.100",
        ], "0 0 0"),
        encoding="utf-8",
    )
    (topology_dir / "molecular_ion.itp").write_text(
        "[ moleculetype ]\nNH4 3\n", encoding="utf-8",
    )
    topol = topology_dir / "topol.top"
    topol.write_text(
        '#include "amber99sb-ildn.ff/forcefield.itp"\n'
        '#include "molecular_ion.itp"\n\n'
        "[ system ]\ntest\n\n[ molecules ]\nProtein 1\nNH4 0\n",
        encoding="utf-8",
    )
    metadata = topology_dir / "topology_components.json"
    metadata.write_text(
        '{"component_charges":[{"component_id":"component_1",'
        '"atom_start":1,"atom_end":1}],"solution_topology":'
        '{"kind":"molecular-ion","molecule_name":"NH4",'
        '"residue_name":"NH4","net_charge":1.0,'
        '"itp":"molecular_ion.itp","gro":"molecular_ion.gro","prm":null}}',
        encoding="utf-8",
    )
    config = load_yaml(default_config_path())
    config["project"]["output_directory"] = str(root)
    config["components"].update({
        "selected": ["component_1"], "protein": "component_1", "ligand": None,
        "mode": "protein-only", "component_1": "component_1", "component_2": None,
    })
    config["environment"]["solution"] = {
        "category": "ion", "component": "NH4Cl", "amount": 150, "unit": "mM",
        "incorporation": "automatic-reviewed", "neutralize": True,
        "itp": str(topology_dir / "molecular_ion.itp"),
        "gro": str(topology_dir / "molecular_ion.gro"), "prm": None,
        "forcefield_family": "amber", "molecular_ion_charge": 1,
        "counterion": "CL", "counterion_charge": -1,
    }
    store = CheckpointStore(root, config)
    build_system(root, config, FakeGromacsRunner(), "gmx", store)
    store.adopt_existing(
        "topology",
        [topol, topology_dir / "complex.gro", metadata],
        validated_by="scientifically equivalent staged topology rebuild",
    )
    for name in missing_snapshot_names:
        path = topology_dir / name
        if path.exists():
            path.unlink()
    removed_steps = {"ions"}
    if "topol_before_solvation.top" in missing_snapshot_names:
        removed_steps.add("topology_before_solvation")
    if "topol_preion.top" in missing_snapshot_names:
        removed_steps.add("preion_topology")
    for step in removed_steps:
        marker = store.marker(step)
        if marker.exists():
            marker.unlink()

    recovered = build_system(root, config, NoCommandRunner(), "gmx", CheckpointStore(root, config))

    assert Path(recovered["coordinates"]).name == "ionized.gro"
    assert (topology_dir / "topol_before_solvation.top").is_file()
    assert (topology_dir / "topol_preion.top").is_file()
    assert (topology_dir / "topol_postion.top").is_file()
    recovered_store = CheckpointStore(root, config)
    assert recovered_store.is_complete(
        "ions",
        [
            root / "05_ions" / "ionized.gro",
            root / "05_ions" / "ions.tpr",
            topology_dir / "topol_postion.top",
        ],
        inputs=[
            topology_dir / "topol_preion.top",
            root / "04_solvation" / "molecular_ion_solution.gro",
        ],
    )


def test_existing_ion_stage_rejects_moved_protected_solute_atom(tmp_path: Path) -> None:
    preion = tmp_path / "preion.gro"
    ionized = tmp_path / "ionized.gro"
    topology = tmp_path / "postion.top"
    preion.write_text(_gro("pre", [
        "    1ALA     CA    1   0.100   0.100   0.100",
        "    2SOL     OW    2   0.500   0.500   0.500",
    ]), encoding="utf-8")
    ionized.write_text(_gro("final", [
        "    1ALA     CA    1   0.200   0.100   0.100",
        "    2CL      CL    2   0.500   0.500   0.500",
    ]), encoding="utf-8")
    topology.write_text(
        "[ molecules ]\nProtein 1\nSOL 0\nCL 1\n", encoding="utf-8",
    )

    with pytest.raises(ValidationError, match="moved a protected atom"):
        _validate_existing_ion_stage(preion, ionized, topology)


def test_existing_ion_stage_accepts_gromacs_residue_renumbering(tmp_path: Path) -> None:
    preion = tmp_path / "preion.gro"
    ionized = tmp_path / "ionized.gro"
    topology = tmp_path / "postion.top"
    preion.write_text(_gro("pre", [
        "  290MET      N    1   0.100   0.100   0.100",
        "  291SOL     OW    2   0.500   0.500   0.500",
    ]), encoding="utf-8")
    ionized.write_text(_gro("final", [
        "    1MET      N    1   0.100   0.100   0.100",
        "    2CL      CL    2   0.500   0.500   0.500",
    ]), encoding="utf-8")
    topology.write_text(
        "[ molecules ]\nProtein 1\nSOL 0\nCL 1\n", encoding="utf-8",
    )

    evidence = _validate_existing_ion_stage(preion, ionized, topology)

    assert evidence["preion_atoms"] == evidence["ionized_atoms"] == 2
    assert evidence["ion_counts"] == {"CL": 1}


def test_existing_ion_stage_rejects_duplicate_molecule_rows(tmp_path: Path) -> None:
    preion = tmp_path / "preion.gro"
    ionized = tmp_path / "ionized.gro"
    topology = tmp_path / "postion.top"
    preion.write_text(_gro("pre", [
        "    1ALA     CA    1   0.100   0.100   0.100",
        "    2SOL     OW    2   0.500   0.500   0.500",
    ]), encoding="utf-8")
    ionized.write_text(_gro("final", [
        "    1ALA     CA    1   0.100   0.100   0.100",
        "    2CL      CL    2   0.500   0.500   0.500",
    ]), encoding="utf-8")
    topology.write_text(
        "[ molecules ]\nProtein 1\nSOL 0\nCL 1\nCL 1\n", encoding="utf-8",
    )

    with pytest.raises(ValidationError, match="duplicate"):
        _validate_existing_ion_stage(preion, ionized, topology)
