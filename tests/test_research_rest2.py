"""REST2 scaling checked against GROMACS energy partition and actual MPI swaps."""

import math
import os

import pytest

from test_research_hybrid_topology import _inputs, _native, _potential
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_rest2 import build_rest2
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _fixture(root):
    _inputs(root)
    top = root / "a.top"
    lowered = top.read_text().replace("LIG 1\n[ atoms ]", "LIG 0\n[ atoms ]").replace(".5 100", ".4 100")
    top.write_text(lowered)
    index = root / "index.ndx"
    index.write_text(index.read_text() + "[ Hot ]\n1 2\n[ Partial ]\n1\n")
    mdp = root / "base.mdp"
    mdp.write_text(mdp.read_text().replace("integrator = sd", "integrator = md\ntcoupl = v-rescale"))
    return top, index


def test_rest2_requires_complete_molecule_and_neutral_hot_group(tmp_path):
    top, index = _fixture(tmp_path)
    with pytest.raises(ValidationError, match="全部原子"):
        build_rest2(top, index, "Partial", .8, tmp_path / "hot.top")
    top.write_text(top.read_text().replace("A1 1 .1", "A1 1 .2"))
    with pytest.raises(ValidationError, match="中性"):
        build_rest2(top, index, "Hot", .8, tmp_path / "hot.top")


@pytest.mark.integration
@pytest.mark.parametrize("ladder", [False, True], ids=["native-two-state", "plumed-three-state"])
def test_native_rest2_matches_three_term_energy_partition_and_swaps(tmp_path, ladder):
    gmx = os.environ.get("AUTOGMX_TEST_GREX_GMX" if ladder else "AUTOGMX_TEST_GROMACS_MPI")
    mpi = os.environ.get("AUTOGMX_TEST_GREX_MPI" if ladder else "AUTOGMX_TEST_MPI_LAUNCHER")
    kernel = os.environ.get("AUTOGMX_TEST_GREX_KERNEL")
    if not gmx or not mpi or (ladder and not kernel):
        pytest.skip("Requires external MPI GROMACS and for a ladder, PLUMED GREX/HREX")
    top, _ = _fixture(tmp_path)
    scales = [1., .875, .75] if ladder else [1., .75]
    tasks = [{"id": "rx", "method": "rest2", "inputs": {"topology": "a.top", "structure": "a.gro",
        "mdp": "base.mdp", "index": "index.ndx", "mpi_launcher": mpi,
        **({"plumed_kernel": kernel} if ladder else {})}, "parameters": {
            "steps": 200, "stride": 10, "exchange_steps": 20, "mpi_ranks": len(scales),
            "temperature_K": 300, "hot_group": "Hot", **({"scales": scales} if ladder else {"scale": scales[-1]})}},
        {"id": "demux", "method": "exchange_demux", "inputs": {"rest2": {"task": "rx"}}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "runs"
    result = run_plan(plan, ["rx"], root, gmx=gmx, emit=lambda _: None)
    data, files = read_bundle(result["rx"], DataType.REST2_RUN)
    info = data["metadata"]
    if ladder:
        assert info["hot_effective_temperatures_K"] == pytest.approx([300 / scale for scale in scales])
        assert all(info["grex_cross_hamiltonian_counts"])
    else:
        assert info["hot_effective_temperature_K"] == 400
    assert all(row["accepted"] > 0 for row in info["adjacent_exchange"])
    actual = [_potential(gmx, tmp_path, files[f"replica-{slot:03d}/energy"], f"sampled-{slot:03d}")
              for slot in range(len(scales))]

    atoms = (tmp_path / "a.gro").read_text().splitlines()
    hamiltonian = []
    for label, chosen, bottom in (("total", atoms[2:6], "LIG 1\nENV 1"),
                                  ("solute", atoms[2:4], "LIG 1"), ("cold", atoms[4:6], "ENV 1")):
        (tmp_path / f"{label}.gro").write_text("\n".join(["Test", str(len(chosen)), *chosen, atoms[-1]]) + "\n")
        (tmp_path / f"{label}.top").write_text(top.read_text().split("[ molecules ]")[0] + f"[ molecules ]\n{bottom}\n")
        _native(gmx, tmp_path, "grompp", "-f", "base.mdp", "-c", f"{label}.gro", "-p", f"{label}.top",
                "-o", f"{label}.tpr")
        _native(gmx, tmp_path, "mdrun", "-s", f"{label}.tpr", "-rerun", f"{label}.gro", "-deffnm", label,
                "-nb", "cpu", "-ntomp", 1)
        hamiltonian.append(_potential(gmx, tmp_path, f"{label}.edr", f"expected-{label}"))
    full, solute, cold = hamiltonian
    cross = full - solute - cold
    assert min(map(abs, (solute, cold, cross))) > .01
    assert actual == pytest.approx([scale * solute + math.sqrt(scale) * cross + cold for scale in scales], abs=5e-4)
    run_plan(plan, ["demux"], root, gmx="", emit=lambda _: None)
