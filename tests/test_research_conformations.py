"""Exercise ranked poses and native cluster representatives through the task registry."""

import os
from pathlib import Path

import numpy as np
import pytest

from test_research_hybrid_topology import _native
from test_research_plumed_paths import _make_structure
from analysis.energy_landscape import analyze_energy_landscape, LandscapeError
from analysis.fel_frames import read_projection_frames, select_fel_frame
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan
from workflow.system_builder import parse_gro


def test_vina_rank_picks_mapped_ligand_and_keeps_full_template(tmp_path):
    inputs = _make_structure(tmp_path)
    index = Path(inputs["index"])
    index.write_text(index.read_text() + "[ Ligand ]\n4\n")
    poses = tmp_path / "poses.pdbqt"
    poses.write_text("".join(f"MODEL {i:8d}\nREMARK VINA RESULT: {score} 0.0 0.0\n"
                             f"ATOM  {17:5d}  C1  LIG A   1    {x:8.3f}{10:8.3f}{14:8.3f}  0.00  0.00    0.000 C\nENDMDL\n"
                             for i, (score, x) in enumerate(((-7, 10), (-6, 11.5)), 1)), encoding="ascii")
    atom_map = tmp_path / "map.csv"
    atom_map.write_text("pose_atom,system_atom\n17,4\n", encoding="ascii")
    task = {"id": "pose", "method": "vina_conformation", "inputs": {
        "poses": str(poses), "structure": inputs["structure"], "index": inputs["index"], "atom_map": str(atom_map),
    }, "parameters": {"pose_rank": 2, "mapping_reviewed": True}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    result = run_plan(plan, ["pose"], tmp_path / "valid", gmx="", emit=lambda _: None)
    info, files = read_bundle(result["pose"], DataType.STRUCTURE)
    assert info["metadata"]["affinity_kcal_mol"] == -6
    draft, box = parse_gro(Path(inputs["structure"]))
    chosen, new_box = parse_gro(files["structure"])
    assert new_box == box and chosen[:3] == draft[:3]
    assert chosen[-1]["x"] == pytest.approx(1.15)
    atom_map.write_text("pose_atom,system_atom\n17,1\n", encoding="ascii")
    with pytest.raises(ValidationError, match="覆盖"):
        run_plan(plan, ["pose"], tmp_path / "invalid", gmx="", emit=lambda _: None)


@pytest.mark.integration
def test_native_cluster_representative_uses_full_trajectory(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires native GROMACS")
    native = _make_structure(tmp_path)
    mdp = Path(native["mdp"])
    mdp.write_text(mdp.read_text() + "nsteps = 100\nnstxout-compressed = 10\n")
    _native(gmx, tmp_path, "grompp", "-f", mdp, "-c", native["structure"], "-p", native["topology"], "-o", "sample.tpr")
    _native(gmx, tmp_path, "mdrun", "-s", "sample.tpr", "-deffnm", "sample", "-nb", "cpu", "-ntomp", 1)
    _native(gmx, tmp_path, "cluster", "-s", "sample.tpr", "-f", "sample.xtc", "-n", native["index"],
            "-method", "gromos", "-cutoff", ".025", "-g", "cluster.log", "-cl", "rep.pdb", stdin="1\n1\n")
    task = {"id": "representative", "method": "cluster_conformation", "inputs": {
        "tpr": "sample.tpr", "trajectory": "sample.xtc", "cluster_log": "cluster.log",
    }, "parameters": {"mapping_reviewed": True}}
    labels = tmp_path / "states.csv"
    labels.write_text("segment,time_ps,state\nA,0,0\nA,0.04,1\nB,0.02,1\nA,0.08,1\nA,0.16,1\n", encoding="ascii")
    state = {"id": "state", "method": "state_conformation", "inputs": {
        "tpr": "sample.tpr", "trajectory": "sample.xtc", "assignments": labels.name,
    }, "parameters": {"segment": "A", "state_id": 1, "mapping_reviewed": True}}
    plan = compile_plan({"schema_version": 1, "tasks": [task, state]}, tmp_path)
    result = run_plan(plan, ["representative", "state"], tmp_path / "selected", gmx=gmx, emit=lambda _: None)
    info, files = read_bundle(result["representative"], DataType.STRUCTURE)
    assert info["metadata"]["atom_count"] == 4
    assert info["metadata"]["members"] > 0
    assert parse_gro(files["structure"])[0][-1]["name"] == "A4"
    state_data, state_files = read_bundle(result["state"], DataType.STRUCTURE)
    assert state_data["metadata"]["frame_number"] == 5 and state_data["metadata"]["state_samples"] == 3
    _native(gmx, tmp_path, "trjconv", "-s", "sample.tpr", "-f", "sample.xtc", "-dump", ".08",
            "-o", "state-expected.gro", stdin="0\n")
    assert parse_gro(state_files["structure"]) == parse_gro(tmp_path / "state-expected.gro")
    labels.write_text(labels.read_text(encoding="ascii").replace("A,0.08,1", "A,0.09,1"), encoding="ascii")
    with pytest.raises(ValidationError, match="唯一对应"):
        run_plan(plan, ["state"], tmp_path / "invalid-assignment", gmx=gmx, emit=lambda _: None)


def test_fel_selection_respects_replica_region_and_histogram_edges(tmp_path):
    projection = tmp_path / "projections.csv"
    projection.write_text("combined_frame,replica,replica_frame,original_time_ps,display_time_ps,pc1,pc2\n"
                          "0,1,3,60,0,0.10,0.10\n1,1,5,100,20,0.25,0.25\n"
                          "2,2,10,200,40,1.00,1.00\n3,2,11,220,60,0.05,0.05\n", encoding="ascii")
    frames = read_projection_frames(projection)
    grid = np.array([[0, np.nan], [np.nan, 3]])
    edges = np.array([0, 0.5, 1])
    selected, energy, cell, count = select_fel_frame(frames, grid, edges, edges, replica=1, bounds=None, max_energy=None)
    assert (selected.time_ps, selected.frame_index, energy, cell, count) == (100, 5, 0, (0, 0), 2)
    selected, energy, cell, count = select_fel_frame(frames, grid, edges, edges, replica=2,
                                                     bounds=(0.75, 1, 0.75, 1), max_energy=3)
    assert (selected.time_ps, selected.frame_index, energy, cell, count) == (200, 10, 3, (1, 1), 1)
    with pytest.raises(LandscapeError, match="没有真实采样帧"):
        select_fel_frame(frames, grid, edges, edges, replica=2, bounds=(0.75, 1, 0.75, 1), max_energy=2)
    with pytest.raises(LandscapeError, match="占用箱"):
        select_fel_frame(frames, grid.T[::-1], edges, edges, replica=2, bounds=None, max_energy=None)
    with pytest.raises(LandscapeError, match="校验值"):
        select_fel_frame(frames, grid, edges, edges, replica=2, bounds=None, max_energy=None,
                         coordinate_digest="0" * 64)


@pytest.mark.integration
def test_native_pca_fel_extracts_real_frame_and_binds_path(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires native GROMACS")
    native = _make_structure(tmp_path)
    mdp = Path(native["mdp"])
    mdp.write_text(mdp.read_text() + "nsteps = 100\nnstxout-compressed = 10\n")
    _native(gmx, tmp_path, "grompp", "-f", mdp, "-c", native["structure"], "-p", native["topology"], "-o", "sample.tpr")
    _native(gmx, tmp_path, "mdrun", "-s", "sample.tpr", "-deffnm", "sample", "-nb", "cpu", "-ntomp", 1)
    _native(gmx, tmp_path, "trjconv", "-s", "sample.tpr", "-f", "sample.xtc", "-b", ".04", "-e", ".18",
            "-dt", ".04", "-o", "sampled.xtc", stdin="0\n")
    from analysis.standard import run_standard_analyses
    from analysis.standalone import ALL_ANALYSES
    from workflow.runner import CommandRunner

    analysis_root = tmp_path / "analysis"
    pca_index = tmp_path / "pca.ndx"
    pca_index.write_text("[ System ]\n1 2 3 4\n[ Backbone ]\n1 2 3 4\n", encoding="ascii")
    options = dict.fromkeys(ALL_ANALYSES, False)
    options.update(pca=True, trajectory_preprocessed_time_range=True, analysis_cpu_threads=1)
    result = run_standard_analyses(
        gmx, tmp_path / "sample.tpr", tmp_path / "sampled.xtc", tmp_path / "sample.edr", pca_index,
        analysis_root, {"System": 0, "Backbone": 1}, options, CommandRunner(tmp_path / "logs"),
    )
    pair = analysis_root / "pca" / "pc1_pc2.xvg"
    projection = analysis_root / "pca" / "projection_frames.csv"
    assert projection.is_file(), result.get("warnings")
    frames = read_projection_frames(projection)
    assert [frame.time_ps for frame in frames] == pytest.approx([.04, .08, .12, .16])
    analyze_energy_landscape(pair, tmp_path / "surface", temperature_K=300, bins=3)
    selected = frames[-1]
    neighbor_distance = min(max(abs(frame.x - selected.x), abs(frame.y - selected.y)) for frame in frames[:-1])
    assert neighbor_distance > 0
    half_width = neighbor_distance / 4
    task = {"id": "representative", "method": "fel_conformation", "inputs": {
        "tpr": "sample.tpr", "trajectory": "sample.xtc", "landscape": "surface.npz", "projection": str(projection),
    }, "parameters": {"mapping_reviewed": True, "selection": "region", "x_min": selected.x - half_width,
                       "x_max": selected.x + half_width, "y_min": selected.y - half_width,
                       "y_max": selected.y + half_width}}
    path_task = {"id": "path", "method": "interpolate_path", "inputs": {
        "structure": native["structure"], "target": {"task": "representative"}, "index": native["index"],
        "topology": native["topology"],
    }, "parameters": {"align_group": "Fit", "measure_group": "Measure", "frames_reviewed": True}}
    preview_task = {"id": "preview", "method": "structure_view", "inputs": {"structure": {"task": "representative"}}}
    plan = compile_plan({"schema_version": 1, "tasks": [task, path_task, preview_task]}, tmp_path)
    results = run_plan(plan, ["representative", "path", "preview"], tmp_path / "valid", gmx=gmx, emit=lambda _: None)
    info, files = read_bundle(results["representative"], DataType.STRUCTURE)
    assert info["metadata"]["frame_number"] == 9
    assert info["metadata"]["time_ps"] == pytest.approx(.16)
    assert info["metadata"]["atom_count"] == 4
    assert info["metadata"]["energy_unit"] == "kJ/mol"
    assert files["selection_report"].is_file()
    _native(gmx, tmp_path, "trjconv", "-s", "sample.tpr", "-f", "sample.xtc", "-dump", ".16", "-o", "expected.gro", stdin="0\n")
    assert parse_gro(files["structure"]) == parse_gro(tmp_path / "expected.gro")
    read_bundle(results["path"], DataType.PATH_REFERENCE)
    _, view = read_bundle(results["preview"], DataType.SPATIAL_VIEW)
    assert view["vmd_script"].is_file() and view["html"].is_file()

    projection.write_text(projection.read_text().replace("0.16,", "0.17,"), encoding="ascii")
    with pytest.raises(ValidationError, match="唯一对应"):
        run_plan(plan, ["representative"], tmp_path / "bad-time", gmx=gmx, emit=lambda _: None)
