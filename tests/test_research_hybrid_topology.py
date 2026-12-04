"""Endpoint equivalence for an automatically mapped GROMACS A/B topology."""

import csv
import os
from pathlib import Path
import subprocess

import pytest

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _inputs(root):
    head = "[ defaults ]\n1 2 no 1 1\n[ atomtypes ]\nX 20.0 0 A .3 .2\n"
    ligand = "[ moleculetype ]\nLIG 1\n[ atoms ]\n"
    end = ("[ bonds ]\n1 2 1 .5 100\n[ moleculetype ]\nENV 1\n[ atoms ]\n"
           "1 X 1 ENV E1 1 .1 20\n2 X 1 ENV E2 1 -.1 20\n[ system ]\nDimer\n[ molecules ]\nLIG 1\nENV 1\n")
    (root / "a.top").write_text(head + ligand + "1 X 1 LIG A1 1 .1 20\n2 X 1 LIG A2 1 -.1 20\n" + end)
    (root / "b.top").write_text(head + "Y 20.0 0 A .34 .45\n" + ligand +
                                "1 Y 1 LIG A2 1 -.2 20\n2 Y 1 LIG A1 1 .2 20\n" + end)
    atoms = [(1, "LIG", "A1", 1.0, 1.0, 1.0), (1, "LIG", "A2", 1.5, 1.0, 1.0),
             (2, "ENV", "E1", 1.0, 1.5, 1.0), (2, "ENV", "E2", 1.5, 1.5, 1.0)]
    for name, ordered in (("a", atoms), ("b", [atoms[1], atoms[0], *atoms[2:]])):
        rows = [f"{res:5d}{resname:<5}{atom:>5}{i:5d}{x:8.3f}{y:8.3f}{z:8.3f}"
                for i, (res, resname, atom, x, y, z) in enumerate(ordered, 1)]
        (root / f"{name}.gro").write_text("Toy\n4\n" + "\n".join(rows) + "\n4 4 4\n")
    (root / "index.ndx").write_text("[ System ]\n1 2 3 4\n")
    fixture = Path(__file__).resolve().parents[1] / "examples" / "research" / "base.mdp"
    (root / "base.mdp").write_bytes(fixture.read_bytes())
    return {"id": "hybrid", "method": "hybrid_topology", "inputs": {"state_a": "a.top", "state_b": "b.top"},
            "parameters": {"molecule_a": "LIG", "molecule_b": "LIG"}}


def _native(gmx, root, *args, stdin=None):
    process = subprocess.run([gmx, *map(str, args)], cwd=root,
                             input=stdin, text=True, capture_output=True, timeout=35)
    assert process.returncode == 0, process.stdout + process.stderr


def _potential(gmx, root, energy, label):
    _native(gmx, root, "energy", "-f", energy, "-o", f"{label}.xvg", "-xvg", "none", "-dp", stdin="Potential\n0\n")
    first = (root / f"{label}.xvg").read_text().splitlines()[0]
    step, value = map(float, first.split())
    assert step == 0
    return value


@pytest.mark.parametrize("bad", [None, "non_ligand", "net_charge", "bonded"])
def test_preparation_maps_atom_order_and_rejects_incompatible_endpoints(tmp_path, bad):
    task = _inputs(tmp_path)
    target = tmp_path / "b.top"
    if bad:
        replacements = {"non_ligand": ("E1 1 .1", "E1 1 .2"),
                        "net_charge": ("A1 1 .2", "A1 1 .3"), "bonded": (".5 100", ".6 100")}
        target.write_text(target.read_text().replace(*replacements[bad]))
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    if bad:
        with pytest.raises(ValidationError):
            run_plan(plan, ["hybrid"], tmp_path / "out", gmx="", emit=lambda _: None)
        return
    results = run_plan(plan, ["hybrid"], tmp_path / "out", gmx="", emit=lambda _: None)
    data, files = read_bundle(results["hybrid"], DataType.ALCHEMICAL_TOPOLOGY)
    mappings = list(csv.DictReader(files["mapping"].read_text().splitlines()))
    assert [(row["atom_a"], row["atom_b"]) for row in mappings] == [("1", "2"), ("2", "1")]
    assert data["metadata"]["net_charge_change_e"] == 0
    assert "1 X 1 LIG A1 1 .1 20 Y .2 20" in files["topology"].read_text()


@pytest.mark.integration
def test_native_hybrid_fep_preserves_both_endpoint_energies(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires native thread-MPI GROMACS")
    task = _inputs(tmp_path)
    fep = {"id": "fep", "method": "fep_sampling",
           "inputs": {"hybrid": {"task": "hybrid"}, "structure": "a.gro", "index": "index.ndx", "mdp": "base.mdp"},
           "parameters": {"temperature_K": 300, "steps": 80, "stride": 10,
                          "lambda_schedule": [{"fep": 0}, {"fep": 1}], "sc_alpha": .5}}
    plan = compile_plan({"schema_version": 1, "tasks": [task, fep]}, tmp_path)
    root = tmp_path / "out"
    run_plan(plan, ["hybrid"], root, gmx="", emit=lambda _: None)
    results = run_plan(plan, ["fep"], root, gmx=gmx, emit=lambda _: None)
    _, files = read_bundle(results["fep"], DataType.LAMBDA_SAMPLING)

    for slot, label in enumerate(("a", "b")):
        _native(gmx, tmp_path, "grompp", "-f", "base.mdp", "-c", f"{label}.gro", "-p", f"{label}.top", "-o", f"{label}.tpr")
        _native(gmx, tmp_path, "mdrun", "-s", f"{label}.tpr", "-rerun", f"{label}.gro", "-deffnm", f"endpoint-{label}",
                "-nb", "cpu", "-ntomp", 1)
        actual = _potential(gmx, tmp_path, files[f"lambda-{slot:03d}/energy"], f"sampled-{label}")
        expected = _potential(gmx, tmp_path, f"endpoint-{label}.edr", f"expected-{label}")
        assert actual == pytest.approx(expected, abs=4e-4)


@pytest.mark.integration
def test_native_abfe_decoupling_removes_only_ligand_environment_interactions(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires native GROMACS")
    _inputs(tmp_path)
    start = tmp_path / "a.top"
    coupled = start.read_text().replace(".5 100", ".4 100")
    start.write_text(coupled)
    off = coupled.replace("[ moleculetype ]\nLIG", "GHOST 20.0 0 A .3 0\n[ moleculetype ]\nLIG", 1)
    off = off.replace("1 X 1 LIG A1 1 .1 20", "1 GHOST 1 LIG A1 1 0 20")
    off = off.replace("2 X 1 LIG A2 1 -.1 20", "2 GHOST 1 LIG A2 1 0 20")
    (tmp_path / "off.top").write_text(off)
    sample = {"id": "decouple", "method": "abfe_decouple",
              "inputs": {"topology": "a.top", "structure": "a.gro", "mdp": "base.mdp", "index": "index.ndx"},
              "parameters": {"temperature_K": 300, "steps": 60, "stride": 10, "decouple_molecule": "LIG",
                             "lambda_schedule": [{"coul": 0, "vdw": 0}, {"coul": 1, "vdw": 0}, {"coul": 1, "vdw": 1}]}}
    plan = compile_plan({"schema_version": 1, "tasks": [sample]}, tmp_path)
    results = run_plan(plan, ["decouple"], tmp_path / "out", gmx=gmx, emit=lambda _: None)
    info, files = read_bundle(results["decouple"], DataType.LAMBDA_SAMPLING)
    assert info["metadata"]["intramolecular_interactions_retained"]
    for slot, label in ((0, "a"), (2, "off")):
        _native(gmx, tmp_path, "grompp", "-f", "base.mdp", "-c", "a.gro", "-p", f"{label}.top", "-o", f"{label}.tpr")
        _native(gmx, tmp_path, "mdrun", "-s", f"{label}.tpr", "-rerun", "a.gro", "-deffnm", f"endpoint-{label}",
                "-nb", "cpu", "-ntomp", 1)
        actual = _potential(gmx, tmp_path, files[f"lambda-{slot:03d}/energy"], f"sampled-{label}")
        expected = _potential(gmx, tmp_path, f"endpoint-{label}.edr", f"expected-{label}")
        assert actual == pytest.approx(expected, abs=4e-4)
