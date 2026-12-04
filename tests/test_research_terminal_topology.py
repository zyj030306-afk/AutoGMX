"""Native endpoint checks for a simultaneous terminal deletion and addition."""

import os
from pathlib import Path

import pytest

from test_research_hybrid_topology import _native, _potential
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _terminal_inputs(root):
    prefix = "[ defaults ]\n1 2 no 1.0 1.0\n[ atomtypes ]\nX 20 0 A .32 .65\n[ moleculetype ]\nLIG 3\n[ atoms ]\n"
    suffix = "[ moleculetype ]\nENV 0\n[ atoms ]\n1 X 1 ENV E1 1 0 20\n[ system ]\nTest\n[ molecules ]\nLIG 1\nENV 1\n"
    positions = {"C1": (1., 1., 1.), "C2": (1.3, 1., 1.), "TA": (1., 1.2, 1.), "TB": (1.3, .8, 1.),
                 "TB2": (1.3, 1., 1.2), "E1": (1.2, 1.30, 1.25)}
    for which, names in (("a", ["C1", "C2", "TA"]), ("b", ["C1", "C2", "TB", "TB2"])):
        top = prefix + "".join(f"{i} X 1 LIG {name} 1 0 20\n" for i, name in enumerate(names, 1))
        top += "[ bonds ]\n1 2 1 .31 300\n" + ("1 3 1 .2 600\n" if which == "a" else "2 3 1 .2 500\n2 4 1 .2 600\n")
        (root / f"{which}.top").write_text(top + suffix, encoding="ascii")
        lines = []
        for i, name in enumerate([*names, "E1"], 1):
            resid, resname = (1, "LIG") if name != "E1" else (2, "ENV")
            x, y, z = positions[name]
            lines.append(f"{resid:5d}{resname:<5}{name:>5}{i:5d}{x:8.3f}{y:8.3f}{z:8.3f}\n")
        (root / f"{which}.gro").write_text(f"Test\n{len(lines)}\n" + "".join(lines) + "4 4 4\n", encoding="ascii")
    source = Path(__file__).resolve().parents[1] / "examples/research/base.mdp"
    (root / "base.mdp").write_bytes(source.read_bytes())
    return {"id": "hybrid", "method": "terminal_topology", "inputs": {
        "state_a": "a.top", "state_b": "b.top", "structure_a": "a.gro", "structure_b": "b.gro",
    }, "parameters": {"molecule_a": "LIG", "molecule_b": "LIG", "endpoints_reviewed": True}}


def test_terminal_topology_blocks_additional_dummy_coupling(tmp_path):
    task = _terminal_inputs(tmp_path)
    top = tmp_path / "b.top"
    top.write_text(top.read_text().replace("[ moleculetype ]\nENV", "[ angles ]\n1 2 3 1 90 50\n[ moleculetype ]\nENV"))
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    with pytest.raises(ValidationError, match="额外角"):
        run_plan(plan, ["hybrid"], tmp_path / "invalid", gmx="", emit=lambda _: None)


@pytest.mark.integration
@pytest.mark.parametrize("exchange", [False, True], ids=["independent-fep", "mpi-hremd"])
def test_native_terminal_topology_matches_both_physical_endpoints(tmp_path, exchange):
    gmx = os.environ.get("AUTOGMX_TEST_GROMACS_MPI" if exchange else "AUTOGMX_RESEARCH_TEST_GMX")
    mpi = os.environ.get("AUTOGMX_TEST_MPI_LAUNCHER")
    if not gmx or (exchange and not mpi):
        pytest.skip("Requires native GROMACS")
    task = _terminal_inputs(tmp_path)
    fep = {"id": "fep", "method": "fep_sampling", "inputs": {"hybrid": {"task": "hybrid"}, "mdp": "base.mdp"},
           "parameters": {"steps": 30, "stride": 5, "temperature_K": 300, "lambda_schedule": [{"vdw": 0}, {"vdw": .5}, {"vdw": 1}]}}
    if exchange:
        mdp = tmp_path / "base.mdp"
        mdp.write_text(mdp.read_text().replace("integrator = sd", "integrator = md\ntcoupl = v-rescale"))
        fep["method"] = "h_remd"
        fep["inputs"]["mpi_launcher"] = mpi
        fep["parameters"].update(steps=100, exchange_steps=10, mpi_ranks=3)
    plan = compile_plan({"schema_version": 1, "tasks": [task, fep]}, tmp_path)
    root = tmp_path / "native"
    result = run_plan(plan, ["hybrid", "fep"], root, gmx=gmx, emit=lambda _: None)
    data, _ = read_bundle(result["hybrid"], DataType.ALCHEMICAL_TOPOLOGY)
    assert (data["metadata"]["added_atoms"], data["metadata"]["removed_atoms"]) == (2, 1)
    sampled, files = read_bundle(result["fep"], DataType.LAMBDA_SAMPLING)
    if exchange:
        assert sum(pair["accepted"] for pair in sampled["metadata"]["adjacent_exchange"]) > 0
    slot = "replica" if exchange else "lambda"
    actual = [_potential(gmx, tmp_path, files[f"{slot}-{i:03d}/energy"], f"union-{i}") for i in (0, 2)]
    expected = []
    for name in ("a", "b"):
        _native(gmx, tmp_path, "grompp", "-f", "base.mdp", "-c", f"{name}.gro", "-p", f"{name}.top", "-o", f"{name}.tpr")
        _native(gmx, tmp_path, "mdrun", "-s", f"{name}.tpr", "-rerun", f"{name}.gro", "-deffnm", name, "-nb", "cpu", "-ntomp", 1)
        expected.append(_potential(gmx, tmp_path, f"{name}.edr", name))
    assert abs(expected[0]-expected[1]) > .01
    assert actual == pytest.approx(expected, abs=1e-4)
