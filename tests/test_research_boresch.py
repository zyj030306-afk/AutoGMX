"""Verify automatic ABFE restraint topologies against native endpoint energies."""

import csv
import os
from pathlib import Path

import pytest

from test_research_hybrid_topology import _native, _potential
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan


@pytest.mark.integration
@pytest.mark.parametrize("auto", [False, True], ids=["manual", "topology-selected"])
def test_native_boresch_topology_attachment_zero_and_off_center_energy(tmp_path, auto):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires native GROMACS")
    coords = [(1, 1, 1), (1, 1.2, 1), (1, 1.2, 1.2), (1.4, 1, 1), (1.4, 1, 1.2), (1.4, 1.2, 1.2)]
    write_coords = lambda values: "Test\n6\n" + "".join(
        f"{1 + i//3:5d}{('REC' if i < 3 else 'LIG'):<5}{f'A{i+1}':>5}{i+1:5d}{x:8.3f}{y:8.3f}{z:8.3f}\n"
        for i, (x, y, z) in enumerate(values)
    ) + "4 4 4\n"
    (tmp_path / "start.gro").write_text(write_coords(coords))
    displaced = [*coords[:3], *((x + .1, y, z) for x, y, z in coords[3:])]
    (tmp_path / "displaced.gro").write_text(write_coords(displaced))
    top = "[ defaults ]\n1 2 no 1.0 1.0\n[ atomtypes ]\nX 20 0 A 0.30 0.001\n"
    for name, ids in (("REC", range(1, 4)), ("LIG", range(4, 7))):
        top += f"[ moleculetype ]\n{name} 1\n[ atoms ]\n"
        top += "".join(f"{local} X 1 {name} A{i} {local} 0 20\n" for local, i in enumerate(ids, 1))
        top += "[ bonds ]\n1 2 1 0.2 1000\n2 3 1 0.2 1000\n"
    (tmp_path / "base.top").write_text(top + "[ system ]\nToy\n[ molecules ]\nREC 1\nLIG 1\n")
    (tmp_path / "index.ndx").write_text("[ System ]\n1 2 3 4 5 6\n[ Receptor ]\n1 2 3\n[ Ligand ]\n4 5 6\n")
    mdp = Path(__file__).resolve().parents[1] / "examples/research/base.mdp"
    (tmp_path / "base.mdp").write_bytes(mdp.read_bytes())
    plan = compile_plan({"schema_version": 1, "tasks": [
        {"id": "prepare", "method": "boresch_topology", "inputs": {"topology": "base.top", "structure": "start.gro",
                                                               **({"index": "index.ndx"} if auto else {})},
         "parameters": {"ligand_molecule": "LIG", **({"anchor_mode": "covalent_geometry"} if auto else {
             "receptor_atoms": [1, 2, 3], "ligand_atoms": [4, 5, 6]}),
                        "anchors_reviewed": True, "k_distance": 100, "k_angle_1": 20, "k_angle_2": 20,
                        "k_torsion_1": 20, "k_torsion_2": 20, "k_torsion_3": 20}},
        {"id": "attach", "method": "fep_sampling", "inputs": {"boresch": {"task": "prepare"},
            "structure": "displaced.gro", "mdp": "base.mdp", "index": "index.ndx"},
         "parameters": {"steps": 40, "stride": 10, "temperature_K": 300, "lambda_schedule": [{"fep": 0}, {"fep": 1}]}},
        {"id": "decouple", "method": "abfe_decouple", "inputs": {"boresch": {"task": "prepare"},
            "structure": "displaced.gro", "mdp": "base.mdp", "index": "index.ndx"},
         "parameters": {"steps": 40, "stride": 10, "temperature_K": 300, "decouple_molecule": "LIG",
                        "lambda_schedule": [{"coul": 0, "vdw": 0}, {"coul": 1, "vdw": 1}]}},
    ]}, tmp_path)
    root = tmp_path / "work"
    results = run_plan(plan, ["prepare", "attach"], root, gmx=gmx, emit=lambda _: None)
    meta, prepared = read_bundle(results["prepare"], DataType.BORESCH_TOPOLOGY)
    assert set(meta["metadata"]["receptor_atoms"]) == {1, 2, 3}
    assert set(meta["metadata"]["ligand_atoms"]) == {4, 5, 6}
    _, files = read_bundle(results["attach"], DataType.LAMBDA_SAMPLING)
    with files["energy_matrix"].open() as handle:
        first = next(csv.DictReader(handle))
    energy = float(first["u_1_kT"]) * (0.00831446261815324 * 300)
    if auto:
        assert energy > .01
        assert meta["metadata"]["anchor_mode"] == "covalent_geometry"
    else:
        assert meta["metadata"]["distance_nm"] == pytest.approx(.4)
        assert energy == pytest.approx(.5, abs=1e-4)
    energies = []
    for name, topology, geometry in (("raw", tmp_path / "base.top", "start.gro"),
                                     ("restrained", prepared["restrained_topology"], "start.gro")):
        _native(gmx, tmp_path, "grompp", "-f", "base.mdp", "-c", geometry, "-p", topology, "-o", f"{name}.tpr")
        _native(gmx, tmp_path, "mdrun", "-s", f"{name}.tpr", "-rerun", geometry, "-deffnm", name, "-nb", "cpu", "-ntomp", 1)
        energies.append(_potential(gmx, tmp_path, f"{name}.edr", name))
    assert energies[0] == pytest.approx(energies[1], abs=1e-5)
    result = run_plan(plan, ["decouple"], root, gmx=gmx, emit=lambda _: None)
    read_bundle(result["decouple"], DataType.LAMBDA_SAMPLING)
