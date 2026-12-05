"""Research workflow contracts and opt-in real GROMACS integration."""

import json
import os
from pathlib import Path

import pytest
import numpy as np

from workflow.errors import DependencyError, ValidationError, WorkflowError
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, import_window_catalog, read_bundle, run_plan, sampling_attempt


def _inputs(base):
    (base / "system.gro").write_text(
        "Harmonic dimer\n2\n"
        "    1DIM     A1    1   1.000   1.000   1.000\n"
        "    1DIM     A2    2   1.500   1.000   1.000\n"
        "   4.00000   4.00000   4.00000\n", encoding="ascii",
    )
    (base / "system.top").write_text(
        "[ defaults ]\n1 2 no 1.0 1.0\n"
        "[ atomtypes ]\nX 20.0 0.0 A 0.3 0.0\n"
        "[ moleculetype ]\nDIM 1\n"
        "[ atoms ]\n1 X 1 DIM A1 1 0 20\n2 X 1 DIM A2 2 0 20\n"
        "[ bonds ]\n1 2 1 0.5 100\n"
        "[ system ]\nHarmonic dimer\n[ molecules ]\nDIM 1\n", encoding="ascii",
    )
    (base / "index.ndx").write_text("[ System ]\n1 2\n[ A ]\n1\n[ B ]\n2\n", encoding="ascii")
    (base / "base.mdp").write_text(
        "integrator = sd\n"
        "dt = 0.002\n"
        "coulombtype = Cut-off\n"
        "vdwtype = Cut-off\n"
        "rlist = 1.0\n"
        "rcoulomb = 1.0\n"
        "rvdw = 1.0\n"
        "tc-grps = System\n"
        "tau-t = 1.0\n"
        "ref-t = 300\n"
        "gen-vel = yes\n"
        "gen-temp = 300\n"
        "gen-seed = 456\n"
        "ld-seed = 781\n"
        "nstenergy = 10\n", encoding="ascii",
    )
    return {"topology": "system.top", "index": "index.ndx", "mdp": "base.mdp"}


def _plan(base):
    inputs = _inputs(base)
    params = {"reference_group": "A", "mobile_group": "B", "force_constant": 300, "stride": 10}
    return {"schema_version": 1, "tasks": [
        {"id": "smd", "method": "smd", "inputs": {**inputs, "structure": "system.gro"},
         "parameters": {**params, "rate_nm_ps": 0.01, "steps": 500}},
        {"id": "us", "method": "umbrella", "inputs": {**inputs, "path": {"task": "smd"}},
         "parameters": {**params, "steps": 2000, "equilibration_steps": 100,
                        "windows": [{"center_nm": 0.48, "structure": "system.gro", "force_constant": 150},
                                    {"center_nm": 0.53, "steps": 2200}]}},
        {"id": "wham", "method": "wham", "inputs": {"windows": {"task": "us"}},
         "parameters": {"temperature_K": 300, "bins": 20}},
        {"id": "plot", "method": "pmf_plot", "inputs": {"pmf": {"task": "wham"}}},
    ]}


def test_research_type_check_and_no_implicit_simulation(tmp_path):
    raw = _plan(tmp_path)
    definition = compile_plan(raw, tmp_path)
    assert definition.node("wham").depends_on == ("us",)
    assert definition.node("us").params["parameters"]["windows"][1]["steps"] == 2200
    raw["tasks"][2]["inputs"] = {"windows": {"task": "smd"}}
    with pytest.raises(ValidationError, match="输出类型不同"):
        compile_plan(raw, tmp_path)


@pytest.mark.integration
def test_real_gromacs_research_workflow(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Set AUTOGMX_RESEARCH_TEST_GMX to a thread-MPI GROMACS executable")
    from workflow.research_catalog import scan_conformations, verify_sampling_entry

    raw = _plan(tmp_path)
    if (getattr(os, "process_cpu_count", os.cpu_count)() or 1) > 1:
        raw["tasks"][1]["parameters"]["parallel_windows"] = 2
    raw["tasks"].append({"id": "window_frame", "method": "sampling_conformation",
                         "inputs": {"windows": {"task": "us"}},
                         "parameters": {"source_index": 2, "selection": "frame", "frame_number": 3}})
    raw["tasks"].append({"id": "extend", "method": "umbrella_extend", "inputs": {"windows": {"task": "us"}},
                         "parameters": {"window_index": 2, "additional_steps": 50}})
    raw["tasks"].append({"id": "wham_extended", "method": "wham", "inputs": {"windows": {"task": "extend"}},
                         "parameters": {"temperature_K": 300, "bins": 20}})
    definition = compile_plan(raw, tmp_path)
    root = tmp_path / "results with spaces"
    with pytest.raises(ValidationError, match="需要 us 的已验证结果"):
        run_plan(definition, ["wham"], root, gmx=gmx)
    assert not (root / "tasks" / "us").exists()
    bundles = run_plan(definition, ("smd", "us", "wham", "plot"), root, gmx=gmx)
    _, smd_files = read_bundle(bundles["smd"], DataType.SMD)
    assert smd_files["work"].read_text().startswith("time_ps,distance_nm,")
    windows, window_files = read_bundle(bundles["us"], DataType.WINDOWS)
    assert len(windows["metadata"]["windows"]) == 2
    assert windows["metadata"]["windows"][1]["source_time_ps"] is not None
    assert "pull-coord1-k = 150" in window_files["window-001/mdp"].read_text()
    assert "nsteps = 2200" in window_files["window-002/mdp"].read_text()
    picked = run_plan(definition, ["window_frame"], root, gmx=gmx)
    result, artifacts = read_bundle(picked["window_frame"], DataType.STRUCTURE)
    assert result["metadata"]["window_index"] == 2
    assert result["metadata"]["frame_number"] == 3
    assert result["metadata"]["time_ps"] == pytest.approx(.04)
    assert result["metadata"]["center_nm"] == pytest.approx(.53)
    assert len(artifacts["structure"].read_text().splitlines()) == 5
    assert windows["metadata"]["parallel_windows"] == raw["tasks"][1]["parameters"].get("parallel_windows", 1)
    entries = [item for item in scan_conformations([root], (".gro",)) if item.source_manifest == bundles["us"]]
    assert len(entries) == 2
    for entry in entries:
        verify_sampling_entry(entry, (".gro",))
    extended = run_plan(definition, ["extend", "wham_extended"], root, gmx=gmx)
    continuation, assets = read_bundle(extended["extend"], DataType.WINDOWS)
    assert continuation["metadata"]["initial_steps"] == 2200
    assert continuation["metadata"]["total_steps"] == 2250
    assert continuation["metadata"]["source_window_index"] == 2
    assert "nsteps = 2250" in assets["window-002/mdp"].read_text()
    assert assets["window-001/pullx"].read_bytes() == window_files["window-001/pullx"].read_bytes()
    assert read_bundle(extended["wham_extended"], DataType.PMF)[1]["csv"].is_file()
    read_bundle(bundles["us"], DataType.WINDOWS)
    pmf, pmf_files = read_bundle(bundles["wham"], DataType.PMF)
    assert pmf["metadata"]["adjacent_histogram_overlap"][0] > 0.01
    assert pmf_files["csv"].read_text().splitlines()[0] == "distance_nm,pmf_kj_mol"
    assert run_plan(definition, ["wham"], root, gmx=gmx)["wham"] == bundles["wham"]
    raw["tasks"][3]["parameters"] = {"title": "Updated plot"}
    edited = compile_plan(raw, tmp_path)
    updated = run_plan(edited, ["plot"], root, gmx="")
    assert updated["plot"] != bundles["plot"]
    assert len(list((root / "tasks" / "us").iterdir())) == 1
    assert len(list((root / "tasks" / "wham").iterdir())) == 1

    manifest = import_window_catalog(tmp_path / "imported.json", [
        (window_files["window-001/tpr"], window_files["window-001/pullx"]),
        (assets["window-002/tpr"], assets["window-002/pullx"]),
    ])
    reuse = {"schema_version": 1, "tasks": [
        {"id": "wham", "method": "wham", "inputs": {"windows": str(manifest)},
         "parameters": {"temperature_K": 300, "bins": 20}},
        {"id": "mbar", "method": "umbrella_mbar", "inputs": {"windows": str(manifest)},
         "parameters": {"temperature_K": 300, "bins": 5}},
    ]}
    results = run_plan(compile_plan(reuse, tmp_path), ["wham", "mbar"], tmp_path / "standalone", gmx=gmx)
    _, mbar_files = read_bundle(results["mbar"], DataType.PMF)
    assert mbar_files["overlap"].is_file()
    assert json.loads(results["wham"].read_text(encoding="utf-8"))["metadata"]["quantity"] == "relative_pmf"
    assert not (tmp_path / "standalone" / "tasks" / "us").exists()



def test_native_sampling_attempt_identity(tmp_path):
    attempt = sampling_attempt(tmp_path, {"mdp": "a"})
    assert sampling_attempt(tmp_path, {"mdp": "a"}) == attempt
    assert sampling_attempt(tmp_path, {"mdp": "b"}) != attempt


def test_alchemical_bar_mbar_estimates_and_rejects_disconnected_states(tmp_path):
    from analysis.research_reweighting import R, estimate_mbar

    matrix = tmp_path / "energy.csv"
    matrix.write_text("state,time_ps,u_0_kT,u_1_kT\n0,0,0,2\n0,1,1,3\n1,0,4,6\n1,1,5,7\n", encoding="ascii")
    task = {"id": "bar", "method": "bar", "inputs": {"matrix": "energy.csv"},
            "parameters": {"temperature_K": 300, "ensemble_reviewed": True}}
    definition = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    files = run_plan(definition, ["bar"], tmp_path / "analysis only", gmx="")
    data, _ = read_bundle(files["bar"], DataType.ALCHEMICAL_ESTIMATE)
    assert data["metadata"]["end_to_end_delta_g_kj_mol"] == pytest.approx(2 * R * 300)
    f, _, overlap = estimate_mbar(np.array([[0]*6, [2]*6, [-5]*6]), [2, 2, 2], overlap_min=0.01)
    assert f == pytest.approx([0, 2, -5], abs=1e-5)
    assert overlap.sum(axis=1) == pytest.approx([1, 1, 1], abs=1e-5)
    with pytest.raises(ValidationError, match="重叠不足"):
        estimate_mbar([[0, 0, 1000, 1000], [1000, 1000, 0, 0]], [2, 2], overlap_min=0.01)


def test_ti_exact_for_linear_derivative_and_checks_endpoints(tmp_path):
    data = tmp_path / "dhdl.csv"
    data.write_text("lambda,time_ps,dhdl_kj_mol\n" + "".join(
        f"{state},{time},{3 * state + 2}\n" for state in (0, 0.3, 0.8, 1) for time in range(10)
    ), encoding="ascii")
    raw = {"schema_version": 1, "tasks": [{"id": "ti", "method": "ti",
            "inputs": {"derivatives": data.name}, "parameters": {"ensemble_reviewed": True}}]}
    files = run_plan(compile_plan(raw, tmp_path), ["ti"], tmp_path / "analysis only", gmx="")
    manifest, _ = read_bundle(files["ti"], DataType.ALCHEMICAL_ESTIMATE)
    assert manifest["metadata"]["delta_g_kj_mol"] == pytest.approx(3.5)
    assert manifest["metadata"]["block_se_kj_mol"] == pytest.approx(0)


def test_remd_ladder_and_gromacs_exchange_diagnostics(tmp_path):
    from workflow.research_remd import summarize_exchange, temperature_ladder

    assert temperature_ladder("geometric", 300, 405, 3, []) == pytest.approx([300, np.sqrt(300*405), 405])
    with pytest.raises(ValidationError, match="严格递增"):
        temperature_ladder("manual", 0, 0, 2, [310, 300])
    log = tmp_path / "rex.log"
    log.write_text("Replica exchange at step 10 time 0.02\nRepl ex  0 x  1\n"
                   "Replica exchange at step 20 time 0.04\nRepl ex  0    1\n"
                   "Replica exchange at step 30 time 0.06\nRepl ex  0 x  1\n", encoding="ascii")
    report = summarize_exchange(log, tmp_path / "history.csv", [300, 312], 10)
    assert report["adjacent_exchange"][0]["accepted"] == report["adjacent_exchange"][0]["attempts"] == 2
    assert report["round_trips_by_walker"] == [1, 0]


def test_metadynamics_compiler_maps_gaussian_parameters_and_cv_units():
    from workflow.research_plumed import build_metadynamics

    cvs = [{"kind": "com_distance", "groups": ["A", "B"], "sigma": 0.05, "upper": 2.0, "wall_kappa": 75},
           {"kind": "torsion", "atoms": [1, 2, 3, 4], "sigma": 0.2}]
    params = {"steps": 10000, "pace": 500, "height_kj_mol": 1.2, "colvar_stride": 20,
              "temperature_K": 300, "bias_factor": 10}
    deck, units = build_metadynamics(cvs, {"A": [1, 2], "B": [3, 4]}, 4, params, well_tempered=True)
    assert units == ["nm", "rad"]
    assert "SIGMA=0.05,0.2 HEIGHT=1.2 PACE=500 FILE=HILLS TEMP=300 BIASFACTOR=10" in deck
    assert "UPPER_WALLS ARG=cv1 AT=2.0 KAPPA=75.0" in deck
    with pytest.raises(ValidationError, match="原子选择"):
        build_metadynamics(cvs, {"A": [1, 2], "B": [3, 5]}, 4, params, well_tempered=True)


@pytest.mark.integration
def test_research_capability_refuses_tmpi_and_missing_plumed_in_standard_build(tmp_path):
    from subprocess import run

    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires local GROMACS")
    result = run([gmx, "--version"], capture_output=True, text=True, check=True)
    text = result.stdout + result.stderr
    if "thread_mpi" not in text or "Plumed support:" not in text or "Plumed support:      disabled" not in text:
        pytest.skip("This negative capability test requires thread-MPI without PLUMED")
    inputs = {**_inputs(tmp_path), "structure": "system.gro"}
    tasks = [
        {"id": "remd", "method": "t_remd", "inputs": {**inputs, "mpi_launcher": gmx},
         "parameters": {"steps": 2000}},
        {"id": "metad", "method": "metad", "inputs": inputs, "parameters": {
            "steps": 500, "height_kj_mol": 1.2, "pace": 10, "cvs": [{"kind": "distance", "atoms": [1, 2], "sigma": 0.1}],
        }},
    ]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    with pytest.raises(DependencyError, match="外部 MPI"):
        run_plan(plan, ["remd"], tmp_path / "capabilities", gmx=gmx)
    with pytest.raises(DependencyError, match="PLUMED"):
        run_plan(plan, ["metad"], tmp_path / "capabilities", gmx=gmx)


def test_research_page_shows_single_method_backend_and_can_queue_analysis(qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from app.gui.research_page import ResearchPage

    page = ResearchPage()
    page.settings = QSettings(str(tmp_path / "gui.ini"), QSettings.IniFormat)
    page.search.setText("RMSD")
    assert page.method.count() == 1
    assert "处理已有数据" in page.method_summary.text()
    assert "steps" not in page.parameter_fields
    page.task_id.setText("rmsd_job")
    page.input_fields["tpr"].setText(str(tmp_path / "input.tpr"))
    page.input_fields["trajectory"].setText(str(tmp_path / "traj.xtc"))
    page._upsert()
    assert page._selected() == {"rmsd_job"}
    page.parameter_fields["begin_ps"].setText("999")
    page._restore_parameters()
    assert page.parameter_fields["begin_ps"].text() == "0.0"
    assert not page.busy()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])



@pytest.mark.integration
def test_native_awh_sampling_and_independent_pmf(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires local GROMACS")
    inputs = _inputs(tmp_path)
    raw = {"schema_version": 1, "tasks": [
        {"id": "awh", "method": "awh", "inputs": {**inputs, "structure": "system.gro"},
         "parameters": {"reference_group": "A", "mobile_group": "B", "force_constant": 300,
                        "range_min_nm": 0.3, "range_max_nm": 0.7, "diffusion_nm2_ps": 0.001,
                        "steps": 1000, "bias_output_stride": 100}},
        {"id": "extract", "method": "awh_pmf", "inputs": {"sampling": {"task": "awh"}}},
    ]}
    plan = compile_plan(raw, tmp_path)
    root = tmp_path / "awh test"
    sampling = run_plan(plan, ["awh"], root, gmx=gmx)
    assert not (root / "tasks" / "extract").exists()
    assert read_bundle(sampling["awh"], DataType.AWH_RUN)[1]["energy"].exists()
    results = run_plan(plan, ["extract"], root, gmx=gmx)
    estimate, files = read_bundle(results["extract"], DataType.PMF)
    assert estimate["metadata"]["estimator"] == "gmx_awh"
    assert estimate["metadata"]["profile_times_ps"][-1] > 0
    assert files["pmf"].exists()
    assert len(list((root / "tasks" / "awh").glob("attempt-*"))) == 1



@pytest.mark.integration
def test_native_fep_dhdl_to_bar_and_ti(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires local GROMACS")
    inputs = _inputs(tmp_path)
    topology = tmp_path / "system.top"
    topology.write_text(topology.read_text().replace("1 2 1 0.5 100", "1 2 1 0.5 100 0.5 200"), encoding="ascii")
    mdp = tmp_path / "base.mdp"
    mdp.write_text(mdp.read_text() + "fep-lambdas = 0 1\n", encoding="ascii")
    raw = {"schema_version": 1, "tasks": [
        {"id": "fep", "method": "fep_sampling", "inputs": {**inputs, "structure": "system.gro"},
         "parameters": {"temperature_K": 300, "steps": 500}},
        {"id": "bar", "method": "bar", "inputs": {"sampling": {"task": "fep"}},
         "parameters": {"temperature_K": 300, "ensemble_reviewed": True}},
        {"id": "ti", "method": "ti", "inputs": {"sampling": {"task": "fep"}},
         "parameters": {"ensemble_reviewed": True}},
    ]}
    plan = compile_plan(raw, tmp_path)
    result = run_plan(plan, ["fep", "bar", "ti"], tmp_path / "fep test", gmx=gmx)
    sampling, sources = read_bundle(result["fep"], DataType.LAMBDA_SAMPLING)
    assert sampling["metadata"]["lambda_states"] == [0.0, 1.0]
    assert sources["energy_matrix"].read_text().splitlines()[0] == "state,time_ps,u_0_kT,u_1_kT"
    bar, _ = read_bundle(result["bar"], DataType.ALCHEMICAL_ESTIMATE)
    ti, _ = read_bundle(result["ti"], DataType.ALCHEMICAL_ESTIMATE)
    assert np.isfinite(bar["metadata"]["end_to_end_delta_g_kj_mol"])
    assert np.isfinite(ti["metadata"]["delta_g_kj_mol"])



def test_msm_refuses_exchange_time_and_does_not_count_between_segments(tmp_path):
    source = tmp_path / "states.csv"
    source.write_text("segment,time_ps,state\na,0,0\na,1,1\na,2,0\nb,0,1\nb,1,0\nb,2,1\n", encoding="ascii")
    params = {"time_semantics": "replica_exchange", "stationarity_reviewed": True,
              "frame_interval_ps": 1, "lag_frames": 1, "mfpt_target_state": 1}
    raw = {"schema_version": 1, "tasks": [{"id": "states", "method": "msm",
           "inputs": {"assignments": source.name}, "parameters": params}]}
    root = tmp_path / "kinetics"
    with pytest.raises(ValidationError, match="时间有序"):
        run_plan(compile_plan(raw, tmp_path), ["states"], root, gmx="")
    params["time_semantics"] = "unbiased_continuous"
    result = run_plan(compile_plan(raw, tmp_path), ["states"], root, gmx="")
    data, files = read_bundle(result["states"], DataType.KINETIC_MODEL)
    assert data["metadata"]["transition_pairs"] == 4
    pi = np.loadtxt(files["stationary"], delimiter=",", skiprows=1)
    assert pi[:, 1] == pytest.approx([0.5, 0.5])
    mfpt = np.loadtxt(files["mfpt"], delimiter=",", skiprows=1)
    assert mfpt[:, 1] == pytest.approx([1.0, 0.0])


def test_tica_recovers_known_lagged_anticorrelation(tmp_path):
    source = tmp_path / "features.csv"
    source.write_text("segment,time_ps,f1\n" + "".join(f"a,{i},{(-1)**i}\n" for i in range(20)), encoding="ascii")
    raw = {"schema_version": 1, "tasks": [{"id": "tica", "method": "tica",
           "inputs": {"features": source.name}, "parameters": {"time_semantics": "unbiased_continuous",
           "stationarity_reviewed": True, "frame_interval_ps": 1, "lag_frames": 1, "components": 1}}]}
    result = run_plan(compile_plan(raw, tmp_path), ["tica"], tmp_path / "kinetics", gmx="")
    _, files = read_bundle(result["tica"], DataType.KINETIC_MODEL)
    assert np.loadtxt(files["spectrum"], delimiter=",", skiprows=1)[1] == pytest.approx(-1.0)



def test_independent_analysis_completes_when_selected_gromacs_task_is_blocked(tmp_path):
    raw = _plan(tmp_path)
    ti = tmp_path / "ti.csv"
    ti.write_text("lambda,time_ps,dhdl_kj_mol\n" + "".join(
        f"{state},{t},1\n" for state in (0, 1) for t in range(10)
    ), encoding="ascii")
    raw["tasks"].append({"id": "ti", "method": "ti", "inputs": {"derivatives": ti.name},
                         "parameters": {"ensemble_reviewed": True}})
    root = tmp_path / "partial failure"
    with pytest.raises(WorkflowError, match="已完成 1 项"):
        run_plan(compile_plan(raw, tmp_path), ["smd", "ti"], root, gmx="")
    status = json.loads((root / "workflow_state.json").read_text(encoding="utf-8"))
    assert status["nodes"]["smd"]["status"] == "blocked"
    assert status["nodes"]["ti"]["status"] == "passed"
