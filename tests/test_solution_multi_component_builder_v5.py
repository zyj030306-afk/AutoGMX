"""Methanol + NH4Cl reaches the real system builder via compiled execution."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from workflow.checkpoint import CheckpointStore
from workflow.system_builder import build_system
from workflow.errors import ValidationError
from workflow.pipeline import _dynamic_molecule_names

from test_methanol_nh4cl_combined_v5 import combined_config


def _gro(title, residues, box=("3.0", "3.0", "3.0")):
    rows = []
    for resid, resname, atom in residues:
        rows.append(f"{resid:5d}{resname:<5}{atom:>5}{len(rows)+1:5d}"
                    f"{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}")
    return f"{title}\n{len(rows)}\n" + "\n".join(rows) + "\n" + " ".join(box) + "\n"


class _FakeGmx:
    """Simulate editconf/solvate/insert-molecules/grompp/genion with residue math."""

    def __init__(self, project_root):
        self.project_root = Path(project_root)
        self.calls = []
        self._solvent = []          # current residue list carried between steps
        self._molecular = []        # methanol + NH4+ residues

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        self.calls.append([str(item) for item in command])
        cwd = Path(cwd)
        cwd.mkdir(parents=True, exist_ok=True)
        tool = command[1]
        for output in expected_outputs:
            path = Path(output)
            if path.suffix == ".gro":
                self._write_gro(path, tool, command)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"generated")
        return SimpleNamespace(command=tuple(map(str, command)), returncode=0,
                               stdout="", stderr="", cwd=cwd)

    def _write_gro(self, path, tool, command):
        path.parent.mkdir(parents=True, exist_ok=True)
        if tool == "editconf":
            content = _gro("boxed", [(1, "ALA", "CA")])
        elif tool == "solvate" and "water_reference" in str(path):
            # 100 accessible water molecules for the solvent-capacity estimate.
            content = _gro("reference", [(1, "ALA", "CA")] + [(i, "SOL", "OW") for i in range(2, 102)])
        elif tool == "insert-molecules":
            nmol = int(command[command.index("-nmol") + 1])
            source = Path(command[command.index("-ci") + 1])
            input_structure = Path(command[command.index("-f") + 1])
            residues = self._read_residues(input_structure)
            # Preserve the residue identity of each distinct molecular
            # component by reading its template, while carrying forward the
            # already-built input structure between insertion calls.
            template = self._read_residues(source)
            species = template[0][1]
            start = len(residues) + 1
            residues.extend((i, species, "C1") for i in range(start, start + nmol))
            content = _gro("solute", residues)
        elif tool == "solvate":
            # Preserve the solute plus any already-inserted molecular species,
            # then fill with water so the protected components survive.
            source = Path(command[command.index("-cp") + 1])
            residues = self._read_residues(source)
            dropped = getattr(self, "_drop_during_fill", None)
            if dropped:
                residues = [item for item in residues if item[1] != dropped]
            water_count = getattr(self, "_water_after_fill", 120)
            residues.extend((i, "SOL", "OW") for i in range(len(residues) + 1, len(residues) + 1 + water_count))
            content = _gro("mixed", residues)
        elif tool == "genion":
            nn = int(command[command.index("-nn") + 1]) if "-nn" in command else 0
            np_ = int(command[command.index("-np") + 1]) if "-np" in command else 0
            nion = nn + np_
            source = self.project_root / "04_solvation" / "mixed_solvent.gro"
            residues = self._read_residues(source)
            # Replace ``nion`` water residues with chloride, keep everything else.
            replaced = 0
            out = []
            for resid, resname, atom in residues:
                if resname in {"SOL", "WAT"} and replaced < nion:
                    out.append((resid, "CL", "CL"))
                    replaced += 1
                else:
                    out.append((resid, resname, atom))
            content = _gro("ionized", out)
            self._update_topology_after_genion(nion)
        else:
            content = _gro("generic", [(1, "ALA", "CA")])
        path.write_text(content, encoding="utf-8")

    def _update_topology_after_genion(self, nion):
        topol = self.project_root / "02_topology" / "topol.top"
        lines = topol.read_text(encoding="utf-8").splitlines()
        in_molecules = False
        out = []
        for line in lines:
            clean = line.split(";", 1)[0].strip()
            if clean.startswith("[") and clean.endswith("]"):
                in_molecules = clean.strip("[]").strip().lower() == "molecules"
                out.append(line)
                continue
            if in_molecules and clean:
                fields = clean.split()
                if fields and fields[0] == "SOL":
                    count = int(fields[1]) - nion
                    out.append(f"SOL {count}")
                    continue
            out.append(line)
        if not any(line.strip().startswith("CL ") for line in out):
            # append a CL row after the molecules section
            out.append("CL " + str(nion))
        topol.write_text("\n".join(out) + "\n", encoding="utf-8")

    def _read_residues(self, path):
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        residues = []
        for line in lines[2:-1]:
            if not line.strip():
                continue
            resid = int(line[0:5])
            resname = line[5:10].strip()
            atom = line[10:15].strip()
            residues.append((resid, resname, atom))
        return residues


def _setup(tmp_path, *, solvents=("methanol",)):
    root = tmp_path / "project"
    (root / "02_topology").mkdir(parents=True)
    (root / "config").mkdir(parents=True)
    (root / "config" / "mdp").mkdir(parents=True)
    (root / "02_topology" / "complex.gro").write_text(
        _gro("complex", [(1, "ALA", "CA")]), encoding="utf-8",
    )
    identities = {
        "methanol": ("cosolvent", "MEOH"),
        "ethanol": ("ethanol", "ETOH"),
        "DMSO": ("DMSO", "DMSO"),
    }
    (root / "02_topology" / "topol.top").write_text(
        "#include \"tip3p.itp\"\n"
        + "".join(f'#include "{identities[species][0]}.itp"\n' for species in solvents)
        + "#include \"molecular_ion.itp\"\n"
        "[ system ]\ntest\n[ molecules ]\nProtein 1\n"
        + "".join(f"{identities[species][1]} 0\n" for species in solvents)
        + "NH4 0\nSOL 0\n",
        encoding="utf-8",
    )
    # Installed solution molecular components, each with an independent
    # molecule/residue identity (the production path must retain all of them).
    components = [
        (identities[species][0], identities[species][1], identities[species][1], "organic-solvent", species)
        for species in solvents
    ] + [("molecular_ion", "NH4", "NH4", "molecular-ion", "NH4+")]
    for stem, molecule, residue, kind, species in components:
        (root / "02_topology" / f"{stem}.itp").write_text(
            f"[ moleculetype ]\n{molecule} 3\n[ atoms ]\n1 c3 1 {residue} C1 1 0.0 12.0\n",
            encoding="utf-8",
        )
        (root / "02_topology" / f"{stem}.gro").write_text(
            _gro(molecule, [(1, residue, "C1")]), encoding="utf-8",
        )
    metadata = {
        "component_charges": [{"component_id": "P1", "net_charge_e": 0.0}],
        "solution_topologies": [
            {"kind": "organic-solvent", "count_basis": "solvent_capacity",
             "species": species, "molecule_name": identities[species][1], "residue_name": identities[species][1],
             "atom_count": 1, "net_charge": 0.0, "itp": f"{identities[species][0]}.itp", "gro": f"{identities[species][0]}.gro"}
            for species in solvents
        ] + [
            {"kind": "molecular-ion", "count_basis": "cell_volume",
             "species": "NH4+", "molecule_name": "NH4", "residue_name": "NH4",
             "atom_count": 1, "net_charge": 1.0, "itp": "molecular_ion.itp", "gro": "molecular_ion.gro"},
        ],
    }
    (root / "02_topology" / "topology_components.json").write_text(
        json.dumps(metadata), encoding="utf-8",
    )
    return root


def _three_solvent_config():
    """Water + methanol + ethanol + DMSO + stoichiometric NH4Cl."""
    import copy
    config = combined_config()
    cosolvents = config["environment"]["solvents"]["cosolvents"]
    cosolvents.extend([
        {"id": "ethanol_1", "species": "ethanol",
         "target": {"value": 5.0, "unit": "% v/v"},
         "parameter_status": "generated"},
        {"id": "dmso_1", "species": "DMSO",
         "target": {"value": 5.0, "unit": "% v/v"},
         "parameter_status": "generated"},
    ])
    return copy.deepcopy(config)


def test_recovery_comparator_treats_all_solution_collection_rows_as_dynamic():
    old = {"solution_topologies": [
        {"molecule_name": "MEOH"}, {"molecule_name": "NH4"},
    ]}
    new = {"solution_topologies": [
        {"molecule_name": "MEOH"}, {"molecule_name": "NH4"},
    ]}
    names = _dynamic_molecule_names(old, new)
    assert {"MEOH", "NH4", "SOL", "CL"} <= names


def test_multi_component_builder_inserts_methanol_and_nh4_then_genion(tmp_path):
    config = combined_config()
    config["simulation"] = {"temperature_K": 300}
    config["box"] = {"distance_nm": 1.0, "type": "cubic"}
    root = _setup(tmp_path)
    runner = _FakeGmx(root)
    checkpoints = CheckpointStore(root, config)
    result = build_system(root, config, runner, "gmx", checkpoints)

    tools = [call[1] for call in runner.calls]
    assert "insert-molecules" in tools
    assert "solvate" in tools
    assert "genion" in tools
    # Methanol inserted molecularly, NH4+ inserted molecularly, Cl- via genion.
    insert_calls = [call for call in runner.calls if call[1] == "insert-molecules"]
    insert_species = [
        "cosolvent" if "cosolvent.gro" in call[call.index("-ci") + 1] else "molecular_ion"
        for call in insert_calls
    ]
    assert "cosolvent" in insert_species and "molecular_ion" in insert_species
    genion = next(call for call in runner.calls if call[1] == "genion")
    assert genion[genion.index("-nname") + 1] == "CL"
    final_check = runner.calls[-1]
    assert final_check[1] == "grompp"
    assert Path(final_check[final_check.index("-c") + 1]).name == "ionized.gro"
    assert Path(final_check[final_check.index("-o") + 1]).name == "final_system.tpr"
    assert result["topology"]


def test_multi_solvent_builder_keeps_every_component_before_genion(tmp_path):
    config = _three_solvent_config()
    config["simulation"] = {"temperature_K": 300}
    config["box"] = {"distance_nm": 1.0, "type": "cubic"}
    root = _setup(tmp_path, solvents=("methanol", "ethanol", "DMSO"))
    runner = _FakeGmx(root)

    build_system(root, config, runner, "gmx", CheckpointStore(root, config))

    calls = runner.calls
    insert_calls = [call for call in calls if call[1] == "insert-molecules"]
    inserted = [Path(call[call.index("-ci") + 1]).name for call in insert_calls]
    assert inserted == ["cosolvent.gro", "ethanol.gro", "DMSO.gro", "molecular_ion.gro"]
    solvate_index = next(i for i, call in enumerate(calls) if call[1] == "solvate" and "-p" in call)
    genion_index = next(i for i, call in enumerate(calls) if call[1] == "genion")
    assert all(calls.index(call) < solvate_index for call in insert_calls)
    assert solvate_index < genion_index
    genion = calls[genion_index]
    assert genion[genion.index("-nname") + 1] == "CL"

    composition = json.loads(
        (root / "04_solvation" / "mixed_solvent_composition.json").read_text(encoding="utf-8")
    )
    assert {item["species"] for item in composition["molecular_components"]} == {
        "methanol", "ethanol", "DMSO", "NH4+",
    }
    expected_cl_count = int(genion[genion.index("-nn") + 1])
    assert composition["monatomic_components"] == [
        {"species": "Cl-", "count": expected_cl_count, "charge_e": -1}
    ]
    topol = (root / "02_topology" / "topol_postion.top").read_text(encoding="utf-8")
    assert all(f"{name} " in topol for name in ("MEOH", "ETOH", "DMSO", "NH4", "CL"))


@pytest.mark.parametrize("water_count", [1, 2, 3])
def test_multi_solvent_builder_water_boundary(tmp_path, water_count):
    config = _three_solvent_config()
    config["simulation"] = {"temperature_K": 300}
    config["box"] = {"distance_nm": 0.1, "type": "cubic"}
    root = _setup(tmp_path, solvents=("methanol", "ethanol", "DMSO"))
    runner = _FakeGmx(root)
    # The 27 nm3 fixture requires two Cl- replacements.
    runner._water_after_fill = water_count
    checkpoints = CheckpointStore(root, config)
    if water_count < 2:
        with pytest.raises(ValidationError, match="Insufficient replaceable water"):
            build_system(root, config, runner, "gmx", checkpoints)
        assert not any(call[1] == "genion" for call in runner.calls)
    else:
        build_system(root, config, runner, "gmx", checkpoints)
        assert any(call[1] == "genion" for call in runner.calls)


def test_multi_solvent_builder_rejects_component_dropped_during_water_fill(tmp_path):
    config = _three_solvent_config()
    config["simulation"] = {"temperature_K": 300}
    config["box"] = {"distance_nm": 1.0, "type": "cubic"}
    root = _setup(tmp_path, solvents=("methanol", "ethanol", "DMSO"))
    runner = _FakeGmx(root)
    runner._drop_during_fill = "DMSO"

    with pytest.raises(ValidationError, match="DMSO count changed during water fill"):
        build_system(root, config, runner, "gmx", CheckpointStore(root, config))

    assert not any(call[1] == "genion" for call in runner.calls)


def test_failed_final_grompp_does_not_publish_ions_checkpoint(tmp_path):
    from workflow.errors import CommandExecutionError
    config = combined_config()
    config["simulation"] = {"temperature_K": 300}
    config["box"] = {"distance_nm": 1.0, "type": "cubic"}
    root = _setup(tmp_path)
    class FailingFinal(_FakeGmx):
        def run(self, command, **kwargs):
            if command[1] == "grompp" and Path(command[command.index("-o") + 1]).name == "final_system.tpr":
                raise CommandExecutionError("final grompp failed")
            return super().run(command, **kwargs)
    store = CheckpointStore(root, config)
    with pytest.raises(CommandExecutionError, match="final grompp failed"):
        build_system(root, config, FailingFinal(root), "gmx", store)
    assert not store.marker("ions").exists()


@pytest.mark.parametrize("change", ["methanol", "salt", "neutralization", "missing_marker", "itp", "gro", "charge_ledger"])
def test_invalid_base_checkpoint_never_adopts_postion_topology(tmp_path, change):
    import copy
    config = combined_config()
    config["simulation"] = {"temperature_K": 300}
    config["box"] = {"distance_nm": 1.0, "type": "cubic"}
    root = _setup(tmp_path)
    store = CheckpointStore(root, config)
    build_system(root, config, _FakeGmx(root), "gmx", store)
    base = root / "02_topology/topol_before_solvation.top"
    topol = root / "02_topology/topol.top"
    before = (base.read_bytes(), topol.read_bytes())
    changed = copy.deepcopy(config)
    if change == "methanol":
        changed["environment"]["solvents"]["cosolvents"][0]["target"]["value"] = 20
    elif change == "salt":
        changed["environment"]["salts"]["items"][0]["target"]["value"] = 300
    elif change == "neutralization":
        changed["environment"]["ions"]["neutralize"] = False
    elif change == "missing_marker":
        store.marker("topology_before_solvation").unlink()
    elif change in {"itp", "gro"}:
        target = root / "02_topology" / f"molecular_ion.{change}"
        target.write_bytes(target.read_bytes() + b"\n; changed\n")
    else:
        target = root / "02_topology/topology_components.json"
        data = json.loads(target.read_text(encoding="utf-8"))
        data["component_charges"][0]["net_charge_e"] = -2.0
        target.write_text(json.dumps(data), encoding="utf-8")
    runner = _FakeGmx(root)
    with pytest.raises(ValidationError, match="SOLUTION_BASE_TOPOLOGY_UNVERIFIED"):
        build_system(root, changed, runner, "gmx", CheckpointStore(root, changed))
    assert runner.calls == []
    assert (base.read_bytes(), topol.read_bytes()) == before


def test_unchanged_inputs_can_retry_without_replacing_base(tmp_path):
    config = combined_config()
    config["simulation"] = {"temperature_K": 300}
    config["box"] = {"distance_nm": 1.0, "type": "cubic"}
    root = _setup(tmp_path)
    store = CheckpointStore(root, config)
    build_system(root, config, _FakeGmx(root), "gmx", store)
    base = root / "02_topology/topol_before_solvation.top"
    original = base.read_bytes()
    build_system(root, config, _FakeGmx(root), "gmx", CheckpointStore(root, config))
    assert base.read_bytes() == original
    record = json.loads(store.marker("topology_before_solvation").read_text(encoding="utf-8"))
    names = {Path(item["path"]).name for item in record["inputs"]}
    assert {"complex.gro", "topology_components.json", "cosolvent.itp", "cosolvent.gro", "molecular_ion.itp", "molecular_ion.gro"} <= names
