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


def test_local_rest2_heats_selected_copy_of_repeated_molecule(tmp_path):
    top, index = _fixture(tmp_path)
    top.write_text(top.read_text().replace("LIG 1\nENV 1", "LIG 3\nENV 1"))
    index.write_text(index.read_text() + "[ Copy2 ]\n3 4\n")
    output = tmp_path / "ready.top"
    assert build_rest2(top, index, "Copy2", .81, output, single_state=True, local_atoms=True) == (2, 8)
    text = output.read_text()
    assert "[ molecules ]\nLIG 1\nAGXREST_MOL_0001 1\nLIG 1\nENV 1" in text
    assert "1 AGXREST_X 1 LIG A1 1 0.09000000000000001 20" in text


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
        {"id": "demux", "method": "exchange_demux", "inputs": {"rest2": {"task": "rx"}}},
        {"id": "pick", "method": "sampling_conformation", "inputs": {"rest2": {"task": "rx"}}}]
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
    picked = run_plan(plan, ["pick"], root, gmx=gmx, emit=lambda _: None)
    frame, _ = read_bundle(picked["pick"], DataType.STRUCTURE)
    assert frame["metadata"]["rest2_scale"] == 1.0
    assert frame["metadata"]["slot_index"] == 0
    assert frame["metadata"]["frame_number"] == 21
    assert frame["metadata"]["atom_count"] == 4


@pytest.mark.integration
@pytest.mark.parametrize("pair_parameters", [".32 .35", ""], ids=["explicit-pair", "generated-pair"])
def test_native_local_rest2_pme_matches_energy_partition(tmp_path, pair_parameters):
    gmx = os.environ.get("AUTOGMX_TEST_GREX_GMX")
    mpi = os.environ.get("AUTOGMX_TEST_GREX_MPI")
    kernel = os.environ.get("AUTOGMX_TEST_GREX_KERNEL")
    if not all((gmx, mpi, kernel)):
        pytest.skip("Requires PLUMED-patched MPI GROMACS")
    _fixture(tmp_path)
    mdp = tmp_path / "base.mdp"
    mdp.write_text(mdp.read_text().replace("coulombtype = Cut-off", "coulombtype = PME") + "pme-order = 4\nfourierspacing = .14\n")
    positions = [(1., 1., 1.), (1.22, 1.0, 1.0), (1.40, 1.15, 1.), (1.60, 1.16, 1.1),
                 (1.30, 1.50, 1.11), (1.55, 1.55, 1.03)]
    atoms = [(1, "LIG", f"A{i}") for i in range(1, 5)] + [(2, "ENV", "E1"), (2, "ENV", "E2")]
    structure = "Local PME fixture\n6\n" + "".join(
        f"{res:5d}{mol:<5}{name:>5}{i:5d}{x:8.3f}{y:8.3f}{z:8.3f}\n"
        for i, ((res, mol, name), (x, y, z)) in enumerate(zip(atoms, positions), 1)
    ) + "4 4 4\n"
    (tmp_path / "a.gro").write_text(structure)
    (tmp_path / "index.ndx").write_text("[ System ]\n1 2 3 4 5 6\n[ Hot ]\n1 2\n")

    def topology(active):
        hot, cold = (active != part for part in ("cold", "hot"))
        pair = f" .32 {'.35' if hot and cold else '0'}" if pair_parameters else ""
        return f"""[ defaults ]
1 2 yes .5 .833333333333
[ atomtypes ]
HOT 20 0 A .3 {.15 if hot else 0}
COLD 20 0 A .33 {.3 if cold else 0}
[ moleculetype ]
LIG 3
[ atoms ]
1 HOT 1 LIG A1 1 {.11 if hot else 0} 20
2 HOT 1 LIG A2 2 {-.11 if hot else 0} 20
3 COLD 1 LIG A3 3 {.13 if cold else 0} 20
4 COLD 1 LIG A4 4 {-.13 if cold else 0} 20
[ bonds ]
1 2 1 .25 {200 if hot else 0}
2 3 1 .27 {300 if hot and cold else 0}
3 4 1 .25 {180 if cold else 0}
[ angles ]
1 2 3 1 140 {50 if hot and cold else 0}
[ dihedrals ]
1 2 3 4 9 10 {2 if hot and cold else 0} 2
[ pairs ]
1 4 1{pair}
[ moleculetype ]
ENV 0
[ atoms ]
1 COLD 1 ENV E1 1 {-.15 if cold else 0} 20
2 COLD 1 ENV E2 2 {.15 if cold else 0} 20
[ system ]
Local PME fixture
[ molecules ]
LIG 1
ENV 1
"""

    (tmp_path / "a.top").write_text(topology("full"))
    scales = [1., .85, .7]
    tasks = [{"id": "rx", "method": "rest2", "inputs": {"topology": "a.top", "structure": "a.gro",
        "mdp": "base.mdp", "index": "index.ndx", "mpi_launcher": mpi, "plumed_kernel": kernel},
        "parameters": {"steps": 120, "stride": 10, "exchange_steps": 10, "mpi_ranks": len(scales),
                       "temperature_K": 300, "hot_group": "Hot", "hot_scope": "local_atoms", "scales": scales}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    result = run_plan(plan, ["rx"], tmp_path / "runs", gmx=gmx, emit=lambda _: None)
    data, files = read_bundle(result["rx"], DataType.REST2_RUN)
    assert data["metadata"]["electrostatics"] == "pme"
    assert data["metadata"]["hot_atoms"] == 2
    assert all(row["accepted"] > 0 for row in data["metadata"]["adjacent_exchange"])
    assert all(data["metadata"]["grex_cross_hamiltonian_counts"])
    actual = [_potential(gmx, tmp_path, files[f"replica-{slot:03d}/energy"], f"sampled-{slot}") for slot in range(len(scales))]
    potential = {}
    for group in ("full", "hot", "cold"):
        (tmp_path / f"{group}.top").write_text(topology(group))
        _native(gmx, tmp_path, "grompp", "-f", "base.mdp", "-c", "a.gro", "-p", f"{group}.top", "-o", f"{group}.tpr")
        _native(gmx, tmp_path, "mdrun", "-s", f"{group}.tpr", "-rerun", "a.gro", "-deffnm", group, "-nb", "cpu", "-ntomp", 1)
        potential[group] = _potential(gmx, tmp_path, f"{group}.edr", f"expected-{group}")
    hh, cc = potential["hot"], potential["cold"]
    hc = potential["full"] - hh - cc
    assert min(map(abs, (hh, cc, hc))) > .01
    assert actual == pytest.approx([s * hh + math.sqrt(s) * hc + cc for s in scales], abs=5e-4)
