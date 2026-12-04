"""Trajectory geometry, density normalization, and VMD solvent outputs."""

import csv

import numpy as np
import pytest

from analysis.research_vmd import checked_scene_script
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _source(root, coordinates, labels):
    pdb = root / "mapped.pdb"
    with pdb.open("w", encoding="ascii") as handle:
        for i, ((x, y, z), (name, resname, resid, element)) in enumerate(zip(10*coordinates, labels), 1):
            handle.write(f"ATOM  {i:5d} {name:^4s} {resname:3s} A{resid:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00          {element:>2s}\n")
        handle.write("END\n")
    return pdb


def _trajectory(path, frames):
    from MDAnalysis.lib.formats.libmdaxdr import XTCFile

    with XTCFile(str(path), "w") as output:
        for i, frame in enumerate(frames):
            output.write(np.asarray(frame, np.float32), 4*np.eye(3, dtype=np.float32), i, i*.5, 1000.)


def _csv(path):
    with path.open(newline="", encoding="ascii") as handle:
        return list(csv.DictReader(handle))


def test_water_bridge_requires_same_water_and_uses_periodic_angles(tmp_path):
    pytest.importorskip("MDAnalysis")
    # Atom 1 donates to water 4 and water 4 donates to atom 3 across the box face.
    xyz = np.array([[.27, 1, 1], [.17, 1, 1], [3.77, 1, 1], [.02, 1, 1], [3.92, 1, 1], [.02, 1.1, 1],
                    [2, 2, 2], [2.1, 2, 2], [2, 2.1, 2]])
    others = xyz.copy()
    others[[1, 3, 4, 5, 6, 7, 8], 0] = [.37, .56, .66, .56, 3.55, 3.65, 3.55]
    others[6:, 1:] -= 1
    wrong_angle = xyz.copy()
    wrong_angle[4] = [.02, .9, 1]
    topology = _source(tmp_path, xyz, [("N", "ASN", 1, "N"), ("H", "ASN", 1, "H"), ("O", "ASP", 2, "O"),
        *((name, "HOH", res, element) for res in (3, 4) for name, element in (("O", "O"), ("H1", "H"), ("H2", "H")))])
    index, path = tmp_path / "groups.ndx", tmp_path / "water.xtc"
    index.write_text("[ left ]\n1 2\n[ right ]\n3\n[ water ]\n4 7\n", encoding="ascii")
    _trajectory(path, [xyz, others, wrong_angle])
    tasks = [{"id": "bridge", "method": "water_bridge", "inputs": {
        "structure": str(topology), "trajectory": str(path), "index": str(index)}, "parameters": {
        "site_a_group": "left", "site_b_group": "right", "water_oxygen_group": "water",
        "donor_bonds_a": [[1, 2]], "acceptors_b": [3], "chemistry_reviewed": True}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    result = run_plan(plan, ["bridge"], tmp_path / "results", gmx="", emit=lambda _: None)
    info, files = read_bundle(result["bridge"], DataType.WATER_BRIDGES)
    assert info["metadata"]["frames_with_bridge"] == 1
    assert [int(row["bridging_waters"]) for row in _csv(files["frames"])] == [1, 0, 0]
    event, = _csv(files["events"])
    assert [event[key] for key in ("site_a_atom", "water_oxygen_atom", "site_b_atom", "b_hydrogen")] == ["1", "4", "3", "5"]
    assert float(event["a_dha_deg"]) == pytest.approx(180.) and float(event["b_distance_nm"]) == pytest.approx(.25, abs=1e-5)
    pair, = _csv(files["occupancy"])
    assert float(pair["fraction_of_analyzed_frames"]) == pytest.approx(1/3)


def test_density_aligns_rotated_images_and_exports_dx_in_angstroms(tmp_path):
    pytest.importorskip("MDAnalysis")
    from gridData import Grid

    xyz = np.array([[1.9, 1.9, 2], [2.1, 1.9, 2], [2., 2.2, 2], [2.2, 2., 2.1], [3., 3., 3.]])
    topology = _source(tmp_path, xyz, [("CA", "ALA", i, "C") for i in (1, 2, 3)] + [("O", "HOH", i, "O") for i in (4, 5)])
    index, path = tmp_path / "groups.ndx", tmp_path / "water.xtc"
    index.write_text("[ fit ]\n1 2 3\n[ water ]\n4 5\n", encoding="ascii")
    transform = np.array([[0., 1., 0.], [-1., 0., 0.], [0., 0., 1.]])
    moved = (xyz-2.) @ transform + [2., 3.86, 2.]
    assert np.max(moved[:3, 1]) < 4 and moved[3, 1] > 4
    _trajectory(path, [xyz, moved % 4])
    tasks = [{"id": "density", "method": "solvent_density", "inputs": {
        "structure": str(topology), "trajectory": str(path), "index": str(index)}, "parameters": {
        "fit_group": "fit", "solvent_group": "water", "geometry_reviewed": True,
        "center_nm": [2, 2, 2], "half_grid_steps": [3, 2, 1], "grid_spacing_nm": .1}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    result = run_plan(plan, ["density"], tmp_path / "results", gmx="", emit=lambda _: None)
    info, files = read_bundle(result["density"], DataType.SOLVENT_DENSITY)
    grid = Grid(str(files["density_dx"]))
    assert grid.grid.shape == (7, 5, 3)
    assert grid.origin == pytest.approx([17., 18., 19.])
    assert grid.delta == pytest.approx([1., 1., 1.])
    assert grid.grid[5, 2, 2] == pytest.approx(1000.)
    assert grid.grid.sum()*.1**3 == pytest.approx(1.)
    assert info["metadata"]["mean_markers_inside_grid"] == 1.
    assert all(float(row["fit_rmsd_nm"]) < 1e-5 for row in _csv(files["frames"]))
    assert checked_scene_script(result["density"]) == files["vmd_script"]
