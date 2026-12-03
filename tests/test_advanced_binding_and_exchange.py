"""Analytical and real-backend checks for alchemical cycles and replica exchange."""

import csv
import math
import os
from pathlib import Path

import numpy as np
import pytest

from analysis.research_binding import AVOGADRO, boresch_attach_kj_mol
from analysis.research_reweighting import R
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan, write_bundle


def _cycle_leg(task_id, csv_path, role, a="A", b="B"):
    return {"id": task_id, "method": "ti", "inputs": {"derivatives": str(csv_path)},
            "parameters": {"temperature_K": 300, "ensemble_reviewed": True, "leg_role": role,
                           "ligand_a": a, "ligand_b": b, "receptor_id": "R", "restraint_id": "boresch1"}}


def _constant_derivatives(folder, name, derivative):
    file = folder / f"{name}.csv"
    file.write_text("lambda,time_ps,dhdl_kj_mol\n" + "".join(
        f"{state},{time},{derivative}\n" for state in (0, 1) for time in range(12)
    ), encoding="ascii")
    return file


def _plan(tasks, root):
    return compile_plan({"schema_version": 1, "tasks": tasks}, root)


def test_boresch_matches_stiff_rrho_reference_and_concentration_sign():
    rt, r = R*300, 0.45
    constants = [3000] * 6
    theta1, theta2 = map(math.radians, (90, 85))
    volume = 1e24/AVOGADRO
    gaussian = (2*math.pi*rt)**3/math.sqrt(math.prod(constants))
    analytic = -rt*math.log(r*r*math.sin(theta1)*math.sin(theta2)*gaussian/(8*math.pi**2*volume))
    calculated = boresch_attach_kj_mol(300, 1, r, (90, 85), constants)
    assert calculated == pytest.approx(analytic, abs=0.02)
    assert boresch_attach_kj_mol(300, 0.1, r, (90, 85), constants) - calculated == pytest.approx(rt*math.log(10))


def test_abfe_complete_cycle_signs_and_temperature_validation(tmp_path):
    attach = _constant_derivatives(tmp_path, "attach", 5)
    solvent = _constant_derivatives(tmp_path, "solvent", 32)
    complex_ = _constant_derivatives(tmp_path, "complex", 68)
    tasks = [_cycle_leg("attach", attach, "abfe_complex_attach_restraints", b="none"),
             _cycle_leg("solvent", solvent, "abfe_solution_decouple", b="none"),
             _cycle_leg("complex", complex_, "abfe_complex_decouple_restrained", b="none"),
             {"id": "abfe", "method": "abfe_cycle", "inputs": {
                 "solvent_decouple": {"task": "solvent"}, "bound_decouple": {"task": "complex"},
                 "bound_attach": {"task": "attach"}},
              "parameters": {"temperature_K": 300, "cycle_reviewed": True, "distance_nm": 0.5,
                             "angle_1_deg": 90, "angle_2_deg": 86, "k_distance": 3000, "k_angle_1": 3000,
                             "k_angle_2": 3000, "k_torsion_1": 3000, "k_torsion_2": 3000, "k_torsion_3": 3000}}]
    out = tmp_path / "abfe"
    with pytest.raises(ValidationError, match="需要"):
        run_plan(_plan(tasks, tmp_path), ["abfe"], out, gmx="", emit=lambda _: None)
    assert not (out / "tasks" / "solvent").exists()
    results = run_plan(_plan(tasks, tmp_path), [task["id"] for task in tasks], out, gmx="", emit=lambda _: None)
    result, files = read_bundle(results["abfe"], DataType.BINDING_ESTIMATE)
    standard = boresch_attach_kj_mol(300, 1, 0.5, (90, 86), [3000]*6)
    assert result["metadata"]["delta_g_kj_mol"] == pytest.approx(32 + standard - 68 - 5)
    assert result["metadata"]["reported_standard_error_kj_mol"] is None
    assert "decoupled_standard_restraint_attach" in files["cycle_table"].read_text()
    tasks[-1]["parameters"]["temperature_K"] = 310
    with pytest.raises(ValidationError, match="温度"):
        run_plan(_plan(tasks, tmp_path), ["abfe"], out, gmx="", emit=lambda _: None)


def test_rbfe_closure_reverses_edge_sign_and_validates_endpoints(tmp_path):
    bound = _constant_derivatives(tmp_path, "bound", -7)
    solution = _constant_derivatives(tmp_path, "solution", -2)
    tasks = [_cycle_leg("bound", bound, "rbfe_complex_a_to_b"),
             _cycle_leg("solution", solution, "rbfe_solution_a_to_b"),
             {"id":"rbfe", "method":"rbfe_cycle",
              "inputs":{"complex":{"task":"bound"},"solution":{"task":"solution"}},
              "parameters": {"temperature_K":300, "cycle_reviewed":True}}]
    result = run_plan(_plan(tasks, tmp_path), ("bound", "solution", "rbfe"), tmp_path/"rbfe", gmx="", emit=lambda _: None)
    data, _ = read_bundle(result["rbfe"], DataType.BINDING_ESTIMATE)
    assert data["metadata"]["delta_g_kj_mol"] == pytest.approx(-5)
    extra_edges = {}
    for directory, a, b, energy in (("bc", "B", "C", 7.0), ("ac", "A", "C", 2.0)):
        root = tmp_path / directory
        root.mkdir()
        evidence = root / "leg.csv"
        evidence.write_text("term,kj_mol\nsynthetic_reference," + str(energy) + "\n")
        extra_edges[directory] = str(write_bundle(root/"result.json", DataType.BINDING_ESTIMATE, {"evidence":evidence},
            {"estimator":"rbfe_two_leg_cycle", "temperature_K":300, "delta_g_kj_mol":energy,
             "cycle_identity":{"ligand_a":a, "ligand_b":b, "receptor_id":"R"}}))
    closure = [{"id":"closure", "method":"rbfe_closure", "inputs":{"edge_ab":str(result["rbfe"]),
                "edge_bc":extra_edges["bc"], "edge_ca":extra_edges["ac"]},
                "parameters":{"ligand_a":"A","ligand_b":"B","ligand_c":"C"}}]
    outcome = run_plan(_plan(closure, tmp_path), ["closure"], tmp_path/"close", gmx="", emit=lambda _: None)
    manifest, _ = read_bundle(outcome["closure"], DataType.CYCLE_CLOSURE)
    assert manifest["metadata"]["closure_error_kj_mol"] == pytest.approx(0)
    tasks[2]["parameters"]["net_charge_change_e"] = 1
    with pytest.raises(ValidationError, match="修正"):
        run_plan(_plan(tasks, tmp_path), ["rbfe"], tmp_path/"rbfe", gmx="", emit=lambda _: None)


def test_exact_vector_ti_integrates_component_increments(tmp_path):
    source = tmp_path/"vector.csv"
    with source.open("w", encoding="ascii", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("state", "time_ps", "lambda_coul", "lambda_vdw", "dhdl_coul_kj_mol", "dhdl_vdw_kj_mol"))
        for i, (coul, vdw) in enumerate(((0, 0), (1, 0), (1, 1))):
            writer.writerows((i, time, coul, vdw, 2*coul+3, 4*vdw+1) for time in range(10))
    task = _cycle_leg("vector", source, "unassigned")
    result = run_plan(_plan([task], tmp_path), ["vector"], tmp_path/"ti", gmx="", emit=lambda _: None)
    data, _ = read_bundle(result["vector"], DataType.ALCHEMICAL_ESTIMATE)
    assert data["metadata"]["estimator"] == "ti_vector"
    assert data["metadata"]["delta_g_kj_mol"] == pytest.approx(7)


def _molecular_inputs(base, *, exchange=False, alchemical=False):
    examples = Path(__file__).resolve().parents[1] / "examples" / "research"
    for name in ("system.gro", "index.ndx"):
        (base / name).write_bytes((examples / name).read_bytes())
    top = (examples/"system.top").read_text()
    if alchemical:
        top = (top.replace("DIM 1", "DIM 0", 1).replace("1 2 1 0.5 100", "1 2 1 0.5 100 0.5 200")
               .replace("1 X 1 DIM A1 1 0 20", "1 X 1 DIM A1 1 0.02 20 X 0.04 20")
               .replace("2 X 1 DIM A2 2 0 20", "2 X 1 DIM A2 2 -0.02 20 X -0.04 20"))
    (base/"system.top").write_text(top)
    mdp = (examples/"base.mdp").read_text()
    if exchange:
        mdp = mdp.replace("integrator = sd", "integrator = md\ntcoupl = v-rescale\nnstcalcenergy = 10")
    (base/"basic.mdp").write_text(mdp)
    return {"topology":"system.top", "index":"index.ndx", "structure":"system.gro", "mdp":"basic.mdp"}


_VECTOR = [{"coul":0,"bonded":0},{"coul":1,"bonded":0},{"coul":1,"bonded":1}]


@pytest.mark.integration
def test_native_vector_fep_to_mbar_and_ti(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires thread-MPI GROMACS for independent sampling")
    native = _molecular_inputs(tmp_path, alchemical=True)
    tasks = [{"id":"fep","method":"fep_sampling","inputs":native,
              "parameters":{"steps":300,"temperature_K":300,"lambda_schedule":_VECTOR}},
             {"id":"ti","method":"ti","inputs":{"sampling":{"task":"fep"}},"parameters":{"ensemble_reviewed":True}},
             {"id":"mbar","method":"mbar","inputs":{"sampling":{"task":"fep"}},
              "parameters":{"ensemble_reviewed":True,"temperature_K":300,"states":3}}]
    result = run_plan(_plan(tasks, tmp_path), ["fep","ti","mbar"], tmp_path/"md",gmx=gmx,emit=lambda _:None)
    info, files = read_bundle(result["fep"], DataType.LAMBDA_SAMPLING)
    assert info["metadata"]["lambda_axes"] == ["coul","bonded"]
    assert "dhdl_bonded_kj_mol" in files["lambda_derivatives"].read_text().splitlines()[0]
    estimates = [read_bundle(result[key], DataType.ALCHEMICAL_ESTIMATE)[0]["metadata"] for key in ("ti","mbar")]
    assert math.isfinite(estimates[0]["delta_g_kj_mol"])
    assert math.isfinite(estimates[1]["end_to_end_delta_g_kj_mol"])


@pytest.mark.parametrize("method", ["t_remd","h_remd","reus"])
@pytest.mark.integration
def test_mpi_exchange_registers_actual_swaps_and_reuses_results(tmp_path, method):
    gmx = os.environ.get("AUTOGMX_TEST_GROMACS_MPI")
    mpi = os.environ.get("AUTOGMX_TEST_MPI_LAUNCHER")
    if not gmx or not mpi:
        pytest.skip("Requires MPI GROMACS and the corresponding mpirun")
    native = _molecular_inputs(tmp_path, exchange=True, alchemical=method=="h_remd")
    stages = {"steps":400, "stride":10, "exchange_steps":20, "mpi_ranks":3}
    if method=="t_remd":
        stages.update(ladder="manual", temperatures_K=[300,305,310], target_K=300)
        kind = DataType.REPLICA_EXCHANGE
    elif method=="h_remd":
        stages.update(temperature_K=300, lambda_schedule=_VECTOR, target_state=1)
        kind = DataType.LAMBDA_SAMPLING
    else:
        stages.update(temperature_K=300, centers_nm=[0.48,0.50,0.52],
                      force_constant=120.0, reference_group="A", mobile_group="B")
        kind = DataType.REUS_RUN
    tasks = [{"id":"rx","method":method,"inputs":{**native,"mpi_launcher":mpi}, "parameters":stages}]
    if method=="reus":
        tasks.append({"id":"pmf","method":"reus_mbar","inputs":{"sampling":{"task":"rx"}},"parameters":{"bins":3}})
    elif method=="h_remd":
        tasks.append({"id":"pmf","method":"mbar","inputs":{"sampling":{"task":"rx"}},
                      "parameters":{"temperature_K":300,"ensemble_reviewed":True,"states":3}})
    plan = _plan(tasks,tmp_path)
    root = tmp_path/"mpi"
    result = run_plan(plan, ["rx"], root, gmx=gmx, emit=lambda _: None)
    data, paths = read_bundle(result["rx"], kind)
    report = data["metadata"]
    assert sum(edge["attempts"] for edge in report["adjacent_exchange"]) > 10
    assert sum(edge["accepted"] for edge in report["adjacent_exchange"]) > 0
    matrix = np.asarray(report["slot_transition_counts"])
    assert matrix.shape == (3,3)
    assert matrix.sum() > np.trace(matrix)
    assert paths["exchange_history"].read_text().splitlines()[0].startswith("step,time_ps,walker,slot,")
    if len(tasks)>1:
        result = run_plan(plan, ["pmf"], root, gmx="", emit=lambda _: None)
        output_type = DataType.PMF if method=="reus" else DataType.ALCHEMICAL_ESTIMATE
        data, _ = read_bundle(result["pmf"], output_type)
        assert data["metadata"]["estimator"] in {"reus_mbar","mbar"}
    assert len(list((root/"tasks"/"rx").glob("attempt-*"))) == 1



def test_windows_research_mapping_keeps_linux_paths_and_cross_backend_inputs(tmp_path):
    from workflow.research_wsl import linux_binding

    assert linux_binding(r"D:\Research Projects\s.gro", "Ubuntu") == "/mnt/d/Research Projects/s.gro"
    assert linux_binding(r"\\wsl.localhost\Ubuntu\home\lab\tools\mpirun", "Ubuntu") == "/home/lab/tools/mpirun"
    assert linux_binding("wsl:/opt/openmpi/bin/mpirun", "Ubuntu") == "/opt/openmpi/bin/mpirun"
    with pytest.raises(ValidationError, match="发行版"):
        linux_binding(r"\\wsl.localhost\Debian\home\lab\mpirun", "Ubuntu")
    task = {"id":"x", "method":"tica", "inputs":{"features":"wsl:/home/lab/features.csv"},
            "parameters":{"frame_interval_ps":1, "lag_frames":1}}
    result = _plan([task], tmp_path)
    assert result.node("x").params["inputs"]["features"] == "wsl:/home/lab/features.csv"


def test_scalar_fep_rejects_perturbed_masses(tmp_path):
    from workflow.research_fep import LambdaPath, _check_perturbed_atoms

    topology = tmp_path / "mass.top"
    topology.write_text("[ atoms ]\n1 X 1 DIM A1 1 0 20 Y 0 12\n", encoding="ascii")
    path = LambdaPath(("fep",), ((0.0,), (1.0,)))
    with pytest.raises(ValidationError, match="质量"):
        _check_perturbed_atoms(topology,path)
