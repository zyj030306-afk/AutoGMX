"""Reference geometry and water residence through the advanced analysis queue."""

import csv

import numpy as np
import pytest

from analysis.research_pocket_discovery import cavity_components
from analysis.research_spatial import geometric_clearance, grid_geometry, widest_grid_path, widest_grid_paths
from analysis.research_tunnel_series import assign_track, route_profile
from analysis.research_vmd import checked_scene_script
from test_research_transport_vibrations import _write_xtc
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _rows(path):
    with path.open(newline="", encoding="ascii") as handle:
        return list(csv.DictReader(handle))


def test_sphere_surface_clearance_uses_nearest_surface_not_nearest_center():
    positions = np.array([[.2, 0, 0], [.3, 0, 0]])
    grid = np.zeros((1, 1, 1, 3))
    assert geometric_clearance(grid, positions, np.array([.05, .25])).item() == pytest.approx(.05)


def test_widest_route_detours_to_opening_and_checks_edges():
    clearance = np.full((5, 5, 5), .4)
    clearance[2, :, :] = 0.
    clearance[2, 4, 2] = .3
    seed = (1, 2, 2)
    route, radius = widest_grid_path(clearance, seed, 0, True, .1, .2, lambda: None)
    assert route[0] == seed and route[-1][0] == 4 and (2, 4, 2) in route
    assert radius == pytest.approx(.3)
    assert widest_grid_path(clearance, seed, 0, True, .1, .31, lambda: None) == ([], None)
    # Adjacent open centers alone do not certify enough space along their edge.
    clearance = np.full((3, 1, 1), .14)
    assert widest_grid_path(clearance, (1, 0, 0), 0, True, .1, .12, lambda: None) == ([], None)


def test_multi_exit_search_matches_independent_widest_paths():
    distances = np.full((5, 5, 5), .5)
    distances[-1, :, :] = 0
    distances[:, 0, :] = np.minimum(distances[:, 0, :], .3)
    seed, faces = (2, 2, 2), ("x+", "x-", "y-", "z+")
    found = widest_grid_paths(distances, seed, faces, .1, .15, lambda: None)
    assert set(found) == {"x-", "y-", "z+"}
    assert {face: bound for face, (_, bound) in found.items()} == pytest.approx({"x-": .45, "y-": .3, "z+": .45})
    for face, (path, bound) in found.items():
        axis, positive = "xyz".index(face[0]), face[1] == "+"
        expected = widest_grid_path(distances, seed, axis, positive, .1, .15, lambda: None)
        assert (path, bound) == expected


def test_open_geometric_pocket_is_marked_exterior_connected():
    from itertools import product

    lattice = product(range(-3, 4), repeat=3)
    walls = np.array([p for p in lattice if max(map(abs, p)) == 3 and not (
        p[0] == 3 and abs(p[1]) <= 1 and abs(p[2]) <= 1
    )])*.2
    grid, seed = grid_geometry({"seed_nm": [0, 0, 0], "half_grid_steps": [15]*3, "grid_spacing_nm": .1})
    clearance = geometric_clearance(grid, walls, np.full(len(walls), .17))
    components, exterior = cavity_components(grid, clearance, walls, .1, .35, .1)
    assert components[seed] > 0 and exterior[seed]


def test_tracking_distinguishes_routes_with_same_source_and_exit():
    route_a = route_profile(np.array([[0, 0, 0], [.3, .3, 0], [.5, 0, 0]]))
    route_b = route_profile(np.array([[0, 0, 0], [.3, -.3, 0], [.5, 0, 0]]))
    tracks = []
    ids = [assign_track(tracks, i, float(i), path, .2, .15, 1) for i, path in enumerate((route_a, route_b, route_a), 1)]
    assert ids == [1, 2, 1]


def _inputs(tmp_path):
    source = tmp_path / "system.pdb"
    ndx = tmp_path / "groups.ndx"
    xyz = np.array([[.1, 1, 1], [3.9, 1, 1], [2, 1, 1], [2.5, 1, 1]])
    with source.open("w", encoding="ascii") as handle:
        handle.write("CRYST1   40.000   40.000   40.000  90.00  90.00  90.00 P 1           1\n")
        for i, (position, atom, residue, element) in enumerate(zip(xyz, ("C", "O", "O", "O"),
                                                                         ("ALA", "HOH", "HOH", "HOH"),
                                                                         ("C", "O", "O", "O")), 1):
            x, y, z = position * 10
            handle.write(f"ATOM  {i:5d} {atom:^4s} {residue:3s} A{i:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00          {element:>2s}\n")
        handle.write("END\n")
    ndx.write_text("[ Site ]\n1\n[ Water oxygen ]\n2 3 4\n", encoding="ascii")
    return {"structure": str(source), "index": str(ndx)}, xyz


def test_native_trajectory_pocket_tunnel_and_offline_preview(tmp_path):
    pytest.importorskip("MDAnalysis")
    pytest.importorskip("plotly")
    inputs, reference = _inputs(tmp_path)
    trajectory = tmp_path / "pocket.xtc"
    shift = np.zeros_like(reference)
    shift[0, 0] = 2
    _write_xtc(trajectory, [reference, reference+shift])
    group = {"geometry_reviewed": True, "obstacle_group": "Site", "grid_spacing_nm": .1,
             "half_grid_steps": [2, 2, 2], "probe_radius_nm": .1}
    tasks = [
        {"id": "pocket", "method": "pocket_volume", "inputs": {**inputs, "trajectory": str(trajectory)},
         "parameters": {**group, "seed_nm": [.1, 1, 1]}},
        {"id": "tube", "method": "tunnel", "inputs": inputs,
         "parameters": {**group, "seed_nm": [1.1, 1, 1], "exit_face": "x+"}},
        {"id": "view_pocket", "method": "spatial_view", "inputs": {"pocket": {"task": "pocket"}}},
        {"id": "view_tube", "method": "spatial_view", "inputs": {"tunnel": {"task": "tube"}}},
        {"id": "view_structure", "method": "structure_view", "inputs": {"structure": inputs["structure"]}},
    ]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "results"
    done = run_plan(plan, ["pocket", "tube"], root, gmx="", emit=lambda _: None)
    pocket, files = read_bundle(done["pocket"], DataType.POCKET_VOLUME)
    assert [int(row["connected_voxels"]) for row in _rows(files["volume"])] == [0, 125]
    assert pocket["metadata"]["mean_volume_nm3"] == pytest.approx(.0625)
    assert all(float(row["frame_fraction"]) == .5 for row in _rows(files["occupancy"]))
    tunnel, paths = read_bundle(done["tube"], DataType.TUNNEL)
    assert tunnel["metadata"]["path_found"] and tunnel["metadata"]["bottleneck_radius_lower_bound_nm"] == pytest.approx(.83)
    assert float(_rows(paths["centerline"])[-1]["x_nm"]) == pytest.approx(1.3)
    renders = run_plan(plan, ["view_pocket", "view_tube", "view_structure"], root, gmx="", emit=lambda _: None)
    for task in renders:
        _, report = read_bundle(renders[task], DataType.SPATIAL_VIEW)
        page = report["html"].read_text(encoding="utf-8")
        assert "Plotly.newPlot" in page and '"type":"scatter3d"' in page
        assert '<script src="https://' not in page
        assert checked_scene_script(renders[task]) == report["vmd_script"]
        if task == "view_tube":
            xyz = report["vmd_coordinates"].read_text().splitlines()
            assert float(xyz[-2].split()[1]) == pytest.approx(13.)
    assert not list(tmp_path.glob(".*_offsets.*"))


@pytest.mark.parametrize("format", ["xtc", "trr"])
def test_water_identity_continuous_durations_and_censoring(tmp_path, format):
    pytest.importorskip("MDAnalysis")
    inputs, reference = _inputs(tmp_path)
    frames = []
    for x in ([3.9, 2., 2.5], [2., .2, 2.5], [2., .2, 2.5], [.2, .2, .3], [2., 2., .3]):
        frame = reference.copy()
        frame[1:, 0] = x
        frames.append(frame)
    trajectory = tmp_path / f"water.{format}"
    if format == "xtc":
        _write_xtc(trajectory, frames)
    else:
        from MDAnalysis.lib.formats.libmdaxdr import TRRFile

        with TRRFile(str(trajectory), "w") as stream:
            for step, frame in enumerate(frames):
                stream.write(frame.astype(np.float32), None, None, 4*np.eye(3, dtype=np.float32), step, step, 0., len(frame))
    task = {"id": "water", "method": "water_residence", "inputs": {**inputs, "trajectory": str(trajectory)},
            "parameters": {"site_group": "Site", "water_oxygen_group": "Water oxygen", "shell_radius_nm": .25,
                           "kinetics_reviewed": True}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    done = run_plan(plan, ["water"], tmp_path / "results", gmx="", emit=lambda _: None)
    bundle, files = read_bundle(done["water"], DataType.WATER_RESIDENCE)
    assert [int(row["water_count"]) for row in _rows(files["occupancy"])] == [1, 1, 1, 3, 1]
    episodes = {(int(r["water_atom_index"]), float(r["observed_duration_ps"]), r["left_censored"], r["right_censored"])
                for r in _rows(files["episodes"])}
    assert episodes == {(2, 1., "1", "0"), (2, 1., "0", "0"), (3, 3., "0", "0"), (4, 1., "0", "1")}
    assert bundle["metadata"]["estimated_median_residence_ps"] == 3.
    values = [float(row["survival"]) for row in _rows(files["survival"])]
    assert values == pytest.approx([1, 2/3, 0])
    assert not list(tmp_path.glob(".*_offsets.*"))


def test_automatic_pocket_finds_seed_and_lining_of_known_cage(tmp_path):
    pytest.importorskip("MDAnalysis")
    from itertools import product

    from test_research_solvent import _source

    lattice = np.array([p for p in product(range(-3, 4), repeat=3) if max(map(abs, p)) == 3])
    xyz = lattice*.2 + 2.
    topology = _source(tmp_path, xyz, [("C", "ALA", i+1, "C") for i in range(len(xyz))])
    index = tmp_path / "cage.ndx"
    index.write_text("[ wall ]\n" + " ".join(map(str, range(1, len(xyz)+1))) + "\n", encoding="ascii")
    tasks = [{"id": "cage", "method": "pocket_discovery", "inputs": {"structure": str(topology), "index": str(index)},
              "parameters": {"geometry_reviewed": True, "obstacle_group": "wall", "grid_spacing_nm": .1,
                             "small_probe_nm": .1, "large_probe_nm": .35, "min_volume_nm3": .04}},
             {"id": "view", "method": "spatial_view", "inputs": {"pocket_catalog": {"task": "cage"}}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    result = run_plan(plan, ["cage", "view"], tmp_path / "results", gmx="", emit=lambda _: None)
    info, files = read_bundle(result["cage"], DataType.POCKET_CATALOG)
    assert info["metadata"]["candidates"] == 1
    candidate, = _rows(files["catalog"])
    assert [float(candidate[f"seed_{axis}_nm"]) for axis in "xyz"] == pytest.approx([2., 2., 2.])
    assert float(candidate["seed_clearance_nm"]) == pytest.approx(.43, abs=1e-5)
    assert candidate["small_probe_connected_to_exterior"] == "0"
    assert len(_rows(files["lining"])) > 10
    assert len(_rows(files["candidate-01"])) == int(candidate["voxels"])
    assert checked_scene_script(result["view"]).is_file()


def test_tunnel_tracks_reopening_and_exports_first_open_preview(tmp_path):
    pytest.importorskip("MDAnalysis")
    inputs, reference = _inputs(tmp_path)
    trajectory = tmp_path / "gating.xtc"
    shut = reference.copy()
    shut[0, 0] = 1.1
    _write_xtc(trajectory, [reference, shut, reference])
    tasks = [{"id": "track", "method": "tunnel_tracking", "inputs": {**inputs, "trajectory": str(trajectory)},
              "parameters": {"geometry_reviewed": True, "obstacle_group": "Site", "seed_nm": [1.1, 1, 1],
                             "half_grid_steps": [2, 2, 2], "probe_radius_nm": .14, "exit_face": "x+"}},
             {"id": "view", "method": "spatial_view", "inputs": {"tunnel_series": {"task": "track"}}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    result = run_plan(plan, ["track", "view"], tmp_path / "results", gmx="", emit=lambda _: None)
    info, files = read_bundle(result["track"], DataType.TUNNEL_SERIES)
    assert info["metadata"]["open_fraction"] == pytest.approx(2/3)
    assert [row["track"] for row in _rows(files["frames"])] == ["1", "", "1"]
    assert _rows(files["tracks"])[0]["observed_frames"] == "2"
    assert float(_rows(files["tracks"])[0]["min_bottleneck_nm"]) == pytest.approx(.83)
    assert checked_scene_script(result["view"]).is_file()


def test_per_exit_open_counts_and_selected_opengl_preview(tmp_path):
    pytest.importorskip("MDAnalysis")
    inputs, reference = _inputs(tmp_path)
    trajectory = tmp_path / "gate.xtc"
    shut = reference.copy()
    shut[0, 0] = 1.5
    _write_xtc(trajectory, [reference, shut, reference])
    tasks = [{"id": "track", "method": "tunnel_tracking", "inputs": {**inputs, "trajectory": str(trajectory)},
              "parameters": {"geometry_reviewed": True, "obstacle_group": "Site", "seed_nm": [1.1, 1, 1],
                             "half_grid_steps": [4, 1, 1], "probe_radius_nm": .14, "exit_face": "x+", "extra_exit_faces": ["x-"]}},
             {"id": "view", "method": "spatial_view", "inputs": {"tunnel_series": {"task": "track"}},
              "parameters": {"tunnel_exit": "x-"}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    result = run_plan(plan, ["track", "view"], tmp_path / "results", gmx="", emit=lambda _: None)
    info, files = read_bundle(result["track"], DataType.TUNNEL_SERIES)
    assert info["metadata"]["open_fraction"] == 1.0
    assert {row["exit_face"]: int(row["open_frames"]) for row in _rows(files["exits"])} == {"x+": 2, "x-": 3}
    assert {row["exit_face"]: int(row["track"]) for row in _rows(files["tracks"])} == {"x+": 1, "x-": 1}
    assert float(_rows(files["centerline/x-"])[-1]["x_nm"]) == pytest.approx(.7)
    preview, _ = read_bundle(result["view"], DataType.SPATIAL_VIEW)
    assert preview["metadata"]["exit_face"] == "x-"
    assert checked_scene_script(result["view"]).is_file()
