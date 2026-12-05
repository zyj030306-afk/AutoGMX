"""PLUMED path contracts and opt-in integration with a real GROMACS kernel."""

import math
import os
from pathlib import Path

import pytest

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_path_metad import build_path_metadynamics, read_path_frames
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _make_structure(base):
    coordinates = [(1.0, 1.0, 1.0), (1.4, 1.0, 1.0), (1.0, 1.4, 1.0), (1.0, 1.0, 1.4)]
    for name, shift in (("start", 0), ("target", 0.06)):
        with (base/f"{name}.gro").open("w", encoding="ascii") as handle:
            handle.write(f"{name} tetrahedron\n4\n")
            for i, (x,y,z) in enumerate(coordinates, 1):
                handle.write(f"{1:5d}{'TET':<5}{f'A{i}':>5}{i:5d}{x+(shift if i==4 else 0):8.3f}{y:8.3f}{z:8.3f}\n")
            handle.write("   4.00000   4.00000   4.00000\n")
    topology = """[ defaults ]
1 2 no 1.0 1.0
[ atomtypes ]
X 20.0 0.0 A 0.3 0.0
[ moleculetype ]
TET 1
[ atoms ]
"""
    topology += "".join(f"{i} X 1 TET A{i} {i} 0 20\n" for i in range(1,5))
    topology += "[ bonds ]\n"
    for i in range(4):
        for j in range(i):
            topology += f"{i+1} {j+1} 1 {math.dist(coordinates[i],coordinates[j]):.8f} 150\n"
    topology += "[ system ]\nTetrahedron\n[ molecules ]\nTET 1\n"
    (base/"system.top").write_text(topology, encoding="ascii")
    (base/"index.ndx").write_text("[ System ]\n1 2 3 4\n[ Fit ]\n1 2 3\n[ Measure ]\n1 2 3 4\n", encoding="ascii")
    example = Path(__file__).resolve().parents[1] / "examples" / "research" / "base.mdp"
    (base/"system.mdp").write_bytes(example.read_bytes())
    return {"structure": str(base/"start.gro"), "topology": str(base/"system.top"),
            "mdp": str(base/"system.mdp"), "index": str(base/"index.ndx")}


def _write_reference(path):
    with path.open("w", encoding="ascii") as handle:
        for shift in (0.0, 0.8, 1.6):
            points = [(10,10,10),(14,10,10),(10,14,10),(10+shift,10,14)]
            for i,(x,y,z) in enumerate(points,1):
                handle.write(f"ATOM  {i:5d}  C   UNK A   1    {x:8.3f}{y:8.3f}{z:8.3f}{float(i<4):6.2f}{1:6.2f}\n")
            handle.write("END\n")


@pytest.mark.integration
@pytest.mark.parametrize("method", ["bias_exchange_metad", "parallel_tempering_metad"])
def test_native_bias_aware_metad_replica_exchange(tmp_path, method):
    gmx = os.environ.get("AUTOGMX_TEST_GREX_GMX")
    launcher = os.environ.get("AUTOGMX_TEST_GREX_MPI")
    kernel = os.environ.get("AUTOGMX_TEST_GREX_KERNEL")
    plumed = os.environ.get("AUTOGMX_TEST_GREX_PLUMED")
    if not all((gmx, launcher, kernel, plumed)):
        pytest.skip("Requires PLUMED-patched external-MPI GROMACS and PLUMED CLI")
    inputs = {**_make_structure(tmp_path), "mpi_launcher": launcher, "plumed_kernel": kernel}
    mdp = Path(inputs["mdp"])
    mdp.write_text(mdp.read_text().replace("integrator = sd", "integrator = md\ntcoupl = v-rescale"), encoding="ascii")
    bias_exchange = method == "bias_exchange_metad"
    cvs = [{"kind": "distance", "atoms": [1, 4], "sigma": 0.05}]
    if bias_exchange:
        cvs.append({"kind": "distance", "atoms": [1, 2], "sigma": 0.06})
    task = {"id": "run", "method": method, "inputs": inputs, "parameters": {
        "steps": 400, "stride": 10, "colvar_stride": 10, "exchange_steps": 20,
        "mpi_ranks": 2 if bias_exchange else 3, "pace": 10, "height_kj_mol": 0.05, "bias_factor": 8, "cvs": cvs,
        **({"temperature_K": 300} if bias_exchange else {"temperatures_K": [300, 305, 310]}),
    }}
    fes = {"id": "fes", "method": "exchange_metad_fes", "inputs": {"sampling": {"task": "run"}, "plumed": plumed},
           "parameters": {"slot": 1, "bins": 20}}
    demux = {"id": "demux", "method": "exchange_demux", "inputs": {
        "bias_metad" if bias_exchange else "pt_metad": {"task": "run"},
    }}
    pick = {"id": "pick", "method": "fes_conformation",
            "inputs": {"fes": {"task": "fes"}, "exchange_sampling": {"task": "run"}}}
    plan = compile_plan({"schema_version": 1, "tasks": [task, fes, demux, pick]}, tmp_path)
    root = tmp_path / "run-exchange"
    result = run_plan(plan, ["run"], root, gmx=gmx, emit=lambda _: None)
    bundle, files = read_bundle(result["run"], DataType.METAD_EXCHANGE_RUN)
    info = bundle["metadata"]
    assert all(pair["accepted"] > 0 for pair in info["adjacent_exchange"])
    assert all(row["nonzero_bias_terms"] > 0 for row in info["grex_bias_evidence"])
    assert all(files[f"replica-{i:03d}/hills"].stat().st_size > 0 for i in range(task["parameters"]["mpi_ranks"]))
    result = run_plan(plan, ["fes", "demux", "pick"], root, gmx=gmx, emit=lambda _: None)
    out, artifacts = read_bundle(result["fes"], DataType.FES)
    assert out["metadata"]["grid_rows"] >= 20
    assert artifacts["fes"].stat().st_size > 0
    read_bundle(result["demux"], DataType.WALKER_TRAJECTORIES)
    picked, structures = read_bundle(result["pick"], DataType.STRUCTURE)
    selection = picked["metadata"]
    assert selection["source_slot"] == 1 and selection["atom_count"] == 4
    _check_picked_distance(structures["structure"], selection["cv_values"]["cv1"], 2 if bias_exchange else 4)


@pytest.mark.integration
def test_native_path_umbrella_and_independent_mbar(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    if not all((gmx, kernel)):
        pytest.skip("Requires GROMACS with a loadable PLUMED kernel")
    reference = tmp_path / "path.pdb"
    _write_reference(reference)
    inputs = {**_make_structure(tmp_path), "plumed_kernel": kernel, "references": str(reference)}
    plan = compile_plan({"schema_version": 1, "tasks": [
        {"id": "windows", "method": "path_umbrella", "inputs": inputs, "parameters": {
            "steps": 400, "stride": 20, "colvar_stride": 10, "temperature_K": 300,
            "frames_reviewed": True, "smoothing_nm_minus2": 100, "centers_s": [1.4, 1.7, 2.0],
            "force_constant": 5.0,
        }},
        {"id": "mbar", "method": "path_umbrella_mbar", "inputs": {"sampling": {"task": "windows"}},
         "parameters": {"begin_ps": .1, "bins": 4, "equilibrium_ensemble_reviewed": True}},
        {"id": "plot", "method": "pmf_plot", "inputs": {"pmf": {"task": "mbar"}}},
    ]}, tmp_path)
    root = tmp_path / "path-umbrella"
    result = run_plan(plan, ["windows"], root, gmx=gmx, emit=lambda _: None)
    bundle, _ = read_bundle(result["windows"], DataType.PATH_WINDOWS)
    assert [row["frames"] for row in bundle["metadata"]["windows"]] == [41] * 3
    result = run_plan(plan, ["mbar", "plot"], root, gmx="", emit=lambda _: None)
    info, files = read_bundle(result["mbar"], DataType.PMF)
    assert info["metadata"]["units"]["coordinate"] == "dimensionless"
    assert files["csv"].read_text().startswith("path_progress_s,pmf_kj_mol\n")
    _, plots = read_bundle(result["plot"], DataType.REPORT)
    assert "Path progress s" in plots["svg"].read_text(encoding="utf-8")


def test_interpolate_path_produces_mapped_equally_spaced_milestones(tmp_path):
    structure = _make_structure(tmp_path)
    inputs = {key: value for key, value in structure.items() if key != "mdp"}
    plan = compile_plan({"schema_version": 1, "tasks": [{"id": "nodes", "method": "interpolate_path",
        "inputs": {**inputs, "target": str(tmp_path / "target.gro")}, "parameters": {
            "align_group": "Fit", "measure_group": "Measure", "milestones": 4, "frames_reviewed": True,
        }}]}, tmp_path)
    result = run_plan(plan, ["nodes"], tmp_path / "interpolated", gmx="", emit=lambda _: None)
    info, files = read_bundle(result["nodes"], DataType.PATH_REFERENCE)
    frames, weights = read_path_frames(files["path_reference"], 4)
    assert info["metadata"]["milestones"] == 4
    assert weights[-1] == (4, 0, 1)
    assert [rows[3][3][0] for rows in frames] == pytest.approx([10, 10.2, 10.4, 10.6])


@pytest.mark.integration
def test_native_trajectory_frame_selects_by_time_and_number_as_typed_coordinates(tmp_path):
    from test_research_hybrid_topology import _native

    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires native GROMACS")
    native = _make_structure(tmp_path)
    mdp = Path(native["mdp"])
    mdp.write_text(mdp.read_text() + "nsteps = 40\nnstxout-compressed = 10\n")
    _native(gmx, tmp_path, "grompp", "-f", mdp, "-c", native["structure"], "-p", native["topology"], "-o", "sample.tpr")
    _native(gmx, tmp_path, "mdrun", "-s", "sample.tpr", "-deffnm", "sample", "-nb", "cpu", "-ntomp", 1)
    tasks = [{"id": key, "method": "trajectory_frame", "inputs": {"tpr": "sample.tpr", "trajectory": "sample.xtc"},
              "parameters": {"mapping_reviewed": True, **params}}
             for key, params in (("first", {"time_ps": 0}), ("middle_time", {"time_ps": .04}),
                                 ("middle_frame", {"selection": "frame", "frame_number": 3}))]
    tasks.append({"id": "nodes", "method": "interpolate_path", "inputs": {"structure": {"task": "first"},
        "target": {"task": "middle_frame"}, "topology": native["topology"], "index": native["index"]},
        "parameters": {"align_group": "Fit", "measure_group": "Measure", "frames_reviewed": True}})
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "selected-frames"
    result = run_plan(plan, ["first", "middle_time", "middle_frame"], root, gmx=gmx, emit=lambda _: None)
    structures = []
    for key in ("middle_time", "middle_frame"):
        info, files = read_bundle(result[key], DataType.STRUCTURE)
        assert info["metadata"]["time_ps"] == pytest.approx(.04)
        structures.append(files["structure"].read_bytes())
    assert structures[0] == structures[1]
    result = run_plan(plan, ["nodes"], root, gmx="", emit=lambda _: None)
    info, _ = read_bundle(result["nodes"], DataType.PATH_REFERENCE)
    assert set(info["metadata"]["input_bundle_sha256"]) == {"structure", "target"}


@pytest.mark.integration
@pytest.mark.parametrize("bias_deviation", [False, True], ids=["progress", "progress-and-deviation"])
def test_native_adaptive_path_moves_interior_and_exports_frozen_reference(tmp_path, bias_deviation):
    gmx = os.environ.get("AUTOGMX_TEST_ADAPTIVE_PATH_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_ADAPTIVE_PATH_KERNEL")
    if not all((gmx, kernel)):
        pytest.skip("Requires PLUMED mapping module in the GROMACS runtime")
    reference = tmp_path / "path.pdb"
    _write_reference(reference)
    inputs = {**_make_structure(tmp_path), "plumed_kernel": kernel, "references": str(reference)}
    coordinates = Path(inputs["structure"])
    rows = coordinates.read_text().splitlines()
    rows[5] = rows[5][:20] + f"{1.08:8.3f}{1.03:8.3f}{1.4:8.3f}"
    coordinates.write_text("\n".join(rows) + "\n", encoding="ascii")
    steps = 120
    plan = compile_plan({"schema_version": 1, "tasks": [
        {"id": "adapt", "method": "adaptive_path_metad", "inputs": inputs, "parameters": {
            "steps": steps, "stride": 10, "colvar_stride": 5, "temperature_K": 300, "frames_reviewed": True,
            "path_update_steps": 20, "pace": 10, "height_kj_mol": .03, "bias_factor": 8, "sigma_s": .1,
            "bias_path_deviation": bias_deviation,
        }},
        {"id": "freeze", "method": "freeze_adaptive_path", "inputs": {"sampling": {"task": "adapt"}},
         "parameters": {"frames_reviewed": True}},
    ]}, tmp_path)
    root = tmp_path / "adaptive"
    result = run_plan(plan, ["adapt"], root, gmx=gmx, emit=lambda _: None)
    bundle, files = read_bundle(result["adapt"], DataType.ADAPTIVE_PATH_RUN)
    assert bundle["metadata"]["final_path_step"] == steps
    assert bundle["metadata"]["interior_nodes_moved"] > 0
    assert max(bundle["metadata"]["fixed_endpoint_max_shift_nm"]) <= 3e-4
    assert bundle["metadata"]["deposited_hills"] >= 2
    assert ("path.z" in files["hills"].read_text().splitlines()[0]) == bias_deviation
    assert files["colvar"].read_text().splitlines()[0] == "#! FIELDS time path.s path.z meta.bias"
    result = run_plan(plan, ["freeze"], root, gmx="", emit=lambda _: None)
    _, frozen = read_bundle(result["freeze"], DataType.PATH_REFERENCE)
    assert frozen["path_reference"].read_bytes() == files["adapted_path"].read_bytes()
    staged = tmp_path / "fixed-input"
    staged.mkdir()
    definition, _, details = build_path_metadynamics(
        {"path": result["freeze"], "topology": Path(inputs["topology"]), "structure": Path(inputs["structure"])},
        {"frames_reviewed": True, "smoothing_nm_minus2": 100, "pace": 10, "steps": 120, "sigma_s": .1,
         "height_kj_mol": .03, "temperature_K": 300, "bias_factor": 8, "colvar_stride": 5,
         "bias_path_deviation": False}, staged,
    )
    assert "PATHMSD REFERENCE=path-reference.pdb" in definition
    assert details["path_milestones"] == 3


def test_path_metad_builder_binds_mapping_and_plumed_physical_units(tmp_path):
    inputs = {key:Path(val) for key,val in _make_structure(tmp_path).items()}
    references = tmp_path/"three.pdb"
    inputs["references"] = references
    _write_reference(references)
    params = {"frames_reviewed":True, "bias_path_deviation":True, "sigma_s":0.1, "sigma_z_nm2":0.005,
              "steps":100, "pace":10, "temperature_K":300, "bias_factor":8, "height_kj_mol":1,
              "smoothing_nm_minus2":100, "colvar_stride":5}
    text, local, info = build_path_metadynamics(inputs, params, tmp_path)
    assert "PATHMSD REFERENCE=path-reference.pdb LAMBDA=100 NOPBC" in text
    assert "METAD ARG=path.sss,path.zzz SIGMA=0.1,0.005 HEIGHT=1 PACE=10" in text
    assert info["cv_units"] == ["dimensionless","nm²"]
    assert len(read_path_frames(local,4)[0]) == 3
    lines = references.read_text().splitlines()
    lines[8] = lines[8][:54] + "  1.00" + lines[8][60:]
    references.write_text("\n".join(lines)+"\n")
    with pytest.raises(ValidationError, match="权重"):
        build_path_metadynamics(inputs, params, tmp_path)


@pytest.mark.integration
def test_native_plumed_metad_tmd_path_and_fes(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    plumed = os.environ.get("AUTOGMX_TEST_PLUMED_EXE")
    if not all((gmx,kernel,plumed)):
        pytest.skip("Requires local GROMACS with a loadable PLUMED kernel and CLI")
    inputs = {**_make_structure(tmp_path), "plumed_kernel":kernel}
    domain = {"steps":160,"stride":10,"colvar_stride":10}
    metad = {**domain,"height_kj_mol":0.25,"pace":20,
             "cvs":[{"kind":"distance","atoms":[1,4],"sigma":0.03}]}
    path = {**domain,"height_kj_mol":0.25,"pace":20,"temperature_K":300,"bias_factor":8,
            "smoothing_nm_minus2":100,"sigma_s":0.1,"frames_reviewed":True,
            "bias_path_deviation":True,"sigma_z_nm2":0.02}
    tasks = [
        {"id":"meta","method":"metad","inputs":inputs,"parameters":{
            **metad, "cvs": [{"kind": "linear", "sigma": .03, "terms": [
                {"kind": "distance", "atoms": [1, 2], "coefficient": 1},
                {"kind": "distance", "atoms": [1, 4], "coefficient": -2},
            ]}]}},
        {"id":"wt","method":"wt_metad","inputs":inputs,"parameters":{
            **metad,"temperature_K":300,"bias_factor":8,
            "cvs":[{"kind":"coordination","groups":[[1, 2], [3, 4]],"sigma":.1,"r0_nm":.4}]}},
        {"id":"target","method":"tmd","inputs":{**inputs,"target": str(tmp_path/"target.gro")},
         "parameters":{**domain, "initial_rmsd_nm":0.05, "force_constant":300, "align_group":"Fit",
                       "measure_group":"Measure","target_mapping_reviewed":True}},
        {"id":"nodes","method":"tmd_path","inputs":{"sampling":{"task":"target"}},
         "parameters":{"milestones":4,"frames_reviewed":True}},
        {"id":"path","method":"path_metad","inputs":{**inputs,"path":{"task":"nodes"}},"parameters":path},
        {"id":"fes","method":"metad_fes","inputs":{"sampling":{"task":"path"},"plumed":plumed},
         "parameters":{"bins":20}},
        {"id":"pick","method":"fes_conformation","inputs":{"sampling":{"task":"path"},"fes":{"task":"fes"}}},
    ]
    plan=compile_plan({"schema_version":1,"tasks":tasks},tmp_path)
    out=run_plan(plan,[task["id"] for task in tasks],tmp_path/"real-plumed",gmx=gmx,emit=lambda _:None)
    for key in ("meta","wt","path"):
        info, files=read_bundle(out[key],DataType.BIASED)
        assert info["metadata"]["deposited_hills"] > 2
        assert files["colvar"].is_file()
    linear_info, linear_files = read_bundle(out["meta"], DataType.BIASED)
    first = next(line for line in linear_files["colvar"].read_text().splitlines() if not line.startswith("#"))
    assert float(first.split()[1]) == pytest.approx(-.4, abs=.001)
    assert linear_info["metadata"]["cv_units"] == ["nm"]
    wt_info, wt_files = read_bundle(out["wt"], DataType.BIASED)
    initial = next(row for row in wt_files["colvar"].read_text().splitlines() if not row.startswith("#"))
    expected = 2 / (1 + 1**6) + 2 / (1 + math.sqrt(2)**6)
    assert wt_info["metadata"]["cv_units"] == ["dimensionless"]
    assert float(initial.split()[1]) == pytest.approx(expected, abs=.001)
    path_data, _=read_bundle(out["nodes"],DataType.PATH_REFERENCE)
    assert len(path_data["metadata"]["times_ps"])==4
    data, _=read_bundle(out["fes"],DataType.FES)
    assert data["metadata"]["grid_rows"]>100
    assert data["metadata"]["cv_units"] == ["dimensionless", "nm²"]
    picked, files = read_bundle(out["pick"], DataType.STRUCTURE)
    assert picked["metadata"]["atom_count"] == 4
    assert len(picked["metadata"]["cv_values"]) == 2
    assert files["selection_report"].is_file()
    bad = {"id": "bad", "method": "fes_conformation", "inputs": {"fes": str(out["fes"]), "sampling": str(out["meta"])}}
    invalid = compile_plan({"schema_version": 1, "tasks": [bad]}, tmp_path)
    with pytest.raises(ValidationError, match="同一份"):
        run_plan(invalid, ["bad"], tmp_path / "wrong-source", gmx=gmx, emit=lambda _: None)


def _check_picked_distance(structure, cv_value, other):
    from workflow.system_builder import parse_gro

    atoms, box = parse_gro(structure)
    delta = [atoms[0][key] - atoms[other - 1][key] for key in ("x", "y", "z")]
    distance = math.sqrt(sum((value - length * round(value / length)) ** 2 for value, length in zip(delta, box)))
    assert distance == pytest.approx(cv_value, abs=.003)



@pytest.mark.integration
def test_native_multiple_walkers_exchange_hills_and_reconstruct_fes(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    plumed = os.environ.get("AUTOGMX_TEST_PLUMED_EXE")
    if not all((gmx, kernel, plumed)):
        pytest.skip("Requires local GROMACS with a loadable PLUMED kernel and CLI")
    inputs = {**_make_structure(tmp_path), "plumed_kernel": kernel}
    tasks = [
        {"id": "walk", "method": "mw_metad", "inputs": inputs, "parameters": {
            "steps": 4000, "stride": 40, "colvar_stride": 20, "height_kj_mol": 0.02,
            "pace": 20, "walker_read_stride": 20, "temperature_K": 300, "bias_factor": 8,
            "cvs": [{"kind": "distance", "atoms": [1, 4], "sigma": 0.05}]}},
        {"id": "fes", "method": "metad_fes", "inputs": {"sampling": {"task": "walk"}, "plumed": plumed},
         "parameters": {"bins": 20}},
        {"id": "pick", "method": "fes_conformation", "inputs": {"fes": {"task": "fes"}, "sampling": {"task": "walk"}},
         "parameters": {"walker_index": 1}},
    ]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "walkers"
    result = run_plan(plan, ["walk"], root, gmx=gmx, emit=lambda _: None)
    info, artifacts = read_bundle(result["walk"], DataType.BIASED)
    peers = info["metadata"]["peer_hills_read"]
    assert peers[0][1] > 0 and peers[1][0] > 0
    assert artifacts["walker-000/hills"] != artifacts["walker-001/hills"]
    result = run_plan(plan, ["fes", "pick"], root, gmx=gmx, emit=lambda _: None)
    info, artifacts = read_bundle(result["fes"], DataType.FES)
    assert info["metadata"]["hills_files"] == 2
    assert info["metadata"]["grid_rows"] > 10
    assert {"HILLS.0", "HILLS.1", "fes"} <= artifacts.keys()
    assert len(list((root / "tasks" / "walk").glob("attempt-*"))) == 1
    picked, structures = read_bundle(result["pick"], DataType.STRUCTURE)
    selection = picked["metadata"]
    assert selection["walker_index"] == 1 and selection["matched_frames"] == 101
    _check_picked_distance(structures["structure"], selection["cv_values"]["cv1"], 4)


@pytest.mark.integration
def test_native_bpmd_recovers_ligand_displacement_in_protein_frame(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    if not all((gmx, kernel)):
        pytest.skip("Requires GROMACS with a loadable PLUMED kernel")
    inputs = {**_make_structure(tmp_path), "plumed_kernel": kernel, "reference": str(tmp_path / "target.gro")}
    index = Path(inputs["index"])
    index.write_text(index.read_text() + "[ Ligand ]\n4\n")
    params = {"pose_label": "tetrahedron-shift", "steps": 160, "stride": 20, "colvar_stride": 10,
              "height_kj_mol": .05, "sigma_nm": .03, "pace": 20, "temperature_K": 300, "replicates": 2,
              "align_group": "Fit", "measure_group": "Ligand", "anchor_atom": 1, "target_mapping_reviewed": True,
              "contacts": [{"kind": "contact", "atoms": [1, 4]}, {"kind": "hbond", "atoms": [1, 2, 4]}]}
    tasks = [{"id": "pose", "method": "bpmd", "inputs": inputs, "parameters": params},
             {"id": "score", "method": "bpmd_score", "inputs": {"sampling": {"task": "pose"}},
              "parameters": {"begin_ps": .02, "contact_distance_nm": 1.5, "hbond_distance_nm": 1.5,
                             "hbond_angle_deg": 0}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "native-bpmd"
    result = run_plan(plan, ["pose"], root, gmx=gmx, emit=lambda _: None)
    info, files = read_bundle(result["pose"], DataType.BPMD_RUN)
    for role in info["metadata"]["colvar_roles"]:
        fields, first, *_ = files[role].read_text().splitlines()
        assert {"pose", "d1", "d2", "a2"} <= set(fields.split())
        assert float(first.split()[1]) == pytest.approx(.06, abs=1e-6)
    result = run_plan(plan, ["score"], root, gmx="", emit=lambda _: None)
    data, artifacts = read_bundle(result["score"], DataType.BPMD_SCORE)
    assert data["metadata"]["mean_replicate_baseline_contact_persistence"] == pytest.approx(1)
    assert data["metadata"]["mean_replicate_rmsd_nm"] > 0
    assert len(artifacts["contact_metrics"].read_text().splitlines()) == 5



@pytest.mark.parametrize("dims", [1, 2])
def test_fes_plot_reuses_existing_grid_without_plumed(tmp_path, dims):
    from workflow.research_tasks import write_bundle
    source = tmp_path / "grid.dat"
    header = "#! FIELDS x file.free der_x" if dims == 1 else "#! FIELDS x y file.free der_x der_y"
    data = "0 1 0\n1 0 0" if dims == 1 else "1 1 3 0 0\n0 0 0 0 0\n0 1 1 0 0\n1 0 2 0 0"
    source.write_text(header + "\n" + data + "\n", encoding="ascii")
    bundle = write_bundle(tmp_path / "result.json", DataType.FES, {"fes": source}, {
        "estimator": "plumed_sum_hills", "quantity": "relative_fes", "energy_unit": "kJ/mol",
        "cv_units": ["nm"] * dims, "source_method": "metad"})
    task = {"id": "fig", "method": "fes_plot", "inputs": {"fes": str(bundle)}}
    root = tmp_path / "render"
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    result = run_plan(plan, ["fig"], root, gmx="", emit=lambda _: None)
    data, files = read_bundle(result["fig"], DataType.FES_FIGURE)
    assert data["metadata"]["grid_shape"] == [2] * dims
    assert files["png"].read_bytes().startswith(b"\x89PNG")
    assert files["pdf"].read_bytes().startswith(b"%PDF")


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["observe", "first"])
def test_native_tmd_compound_target_evidence(tmp_path, mode):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    if not (gmx and kernel):
        pytest.skip("Requires a patched local GROMACS and PLUMED kernel")
    inputs = {**_make_structure(tmp_path), "plumed_kernel": kernel, "target": str(tmp_path / "target.gro")}
    task = {"id": "tmd", "method": "tmd", "inputs": inputs, "parameters": {
        "steps": 500, "stride": 1, "colvar_stride": 10, "target_check_stride": 1, "target_mode": mode,
        "target_rule": "first" if mode == "first" else "hold", "target_duration_ps": .006,
        "initial_rmsd_nm": .05, "force_constant": 300, "align_group": "Fit", "measure_group": "Measure",
        "target_mapping_reviewed": True, "target_logic": "and",
        "target_conditions": [{"kind": "rmsd", "upper": .1},
                              {"kind": "distance", "atoms": [1, 2], "lower": .3, "upper": .5}],
    }}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    bundles = run_plan(plan, ["tmd"], tmp_path / mode, gmx=gmx, emit=lambda _: None)
    result, files = read_bundle(bundles["tmd"], DataType.BIASED)
    metadata = result["metadata"]
    assert metadata["target_first_hit_ps"] == 0
    assert metadata["target_entries"] >= 1
    assert files["target_trace"].is_file()
    if mode == "first":
        assert metadata["termination_reason"] == "target_reached"
        assert metadata["final_integration_step"] < 500
        assert "COMMITTED TO BASIN 1" in files["target_events"].read_text(encoding="utf-8")
    else:
        assert metadata["termination_reason"] == "step_limit"
        assert metadata["final_integration_step"] == 500
        assert metadata["target_rule_satisfied_ps"] == pytest.approx(.006)
        assert "target_events" not in files
    assert files["structure"].is_file()
