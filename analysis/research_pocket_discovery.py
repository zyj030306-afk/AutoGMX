"""Detect candidate cavities with two geometric probe sizes on a receptor grid."""

import csv

import numpy as np
from scipy.ndimage import distance_transform_edt, find_objects, label
from scipy.spatial import ConvexHull, QhullError, cKDTree

from workflow.errors import ValidationError

from .research_spatial import (_obstacle_radii, _write_obstacles, geometric_clearance, grid_geometry,
                               selected_group, structure_universe)


def _boundary_components(labels):
    ids = np.unique(np.concatenate([labels.take((0, -1), axis=axis).ravel() for axis in range(3)]))
    return np.isin(labels, ids[ids != 0])


def cavity_components(grid, clearance, obstacle_positions, small, large, spacing):
    outside_large = _boundary_components(label(clearance >= large)[0])
    if not outside_large.any():
        raise ValidationError("大探针没有可访问的网格外部，请扩大搜索区域。")
    # Large probe centers must connect to the exterior. Remove the region
    # swept by this exterior component after shrinking the probe to small.
    to_exterior = distance_transform_edt(~outside_large, sampling=spacing)
    small_mask = clearance >= small
    exterior = _boundary_components(label(small_mask)[0])
    candidates = small_mask & (to_exterior > large-small+spacing/2)
    # Bound open pockets to the receptor envelope. Otherwise discretized
    # points just above a broad exposed face could be reported as a cavity.
    try:
        hull = ConvexHull(obstacle_positions)
    except QhullError as exc:
        raise ValidationError("自动口袋搜索需要至少四个构成三维受体包络的障碍原子。") from exc
    points = np.flatnonzero((candidates & exterior).ravel())
    coordinates = grid.reshape(-1, 3)[points]
    keep = np.ones(len(points), dtype=bool)
    for plane in hull.equations:
        keep &= (coordinates @ plane[:3] + plane[3] <= 1e-8)
        if not keep.any():
            break
    candidates.flat[points[~keep]] = False
    return label(candidates)[0], exterior


def run_pocket_discovery(_method, inputs, params, folder, _gmx, command):
    if not params["geometry_reviewed"]:
        raise ValidationError("请确认受体完整、已拼合，障碍组选择了完整口袋壁。")
    universe = structure_universe(inputs["structure"])
    atoms = selected_group(universe, inputs["index"], params["obstacle_group"])
    positions = atoms.positions.astype(float)/10
    if not np.isfinite(positions).all():
        raise ValidationError("障碍组存在非有限坐标。")
    radii, _ = _obstacle_radii(atoms, params["element_radii_nm"])
    small, large, spacing = (params[key] for key in ("small_probe_nm", "large_probe_nm", "grid_spacing_nm"))
    if large-small < spacing:
        raise ValidationError("两种探针半径至少应相差一个网格间距。")
    lo, hi = positions.min(axis=0), positions.max(axis=0)
    center = (lo+hi)/2
    half = np.ceil(((hi-lo)/2 + radii.max()+large+2*spacing)/spacing).astype(int)
    grid, _ = grid_geometry({"seed_nm": center.tolist(), "half_grid_steps": half.tolist(), "grid_spacing_nm": spacing})
    clearance = geometric_clearance(grid, positions, radii)
    components, open_small = cavity_components(grid, clearance, positions, small, large, spacing)
    volumes = np.bincount(components.ravel())
    slices = find_objects(components)
    candidates = [i for i in range(1, len(volumes)) if volumes[i] >= 2 and volumes[i]*spacing**3 >= params["min_volume_nm3"]]
    candidates.sort(key=lambda i: (-volumes[i], i))
    paths = {"obstacles": _write_obstacles(folder / "reference-obstacles.csv", atoms.indices, positions, radii)}
    table, lining, seeds = folder / "pocket-candidates.csv", folder / "pocket-lining.csv", []
    with table.open("w", newline="", encoding="ascii") as handle, lining.open("w", newline="", encoding="ascii") as wall:
        writer = csv.writer(handle)
        walls = csv.writer(wall)
        writer.writerow(("rank", "volume_nm3", "voxels", "seed_x_nm", "seed_y_nm", "seed_z_nm",
                         "seed_clearance_nm", "small_probe_connected_to_exterior"))
        walls.writerow(("rank", "atom_index", "residue_index", "residue_id", "residue_name", "nearest_surface_distance_nm"))
        for rank, i in enumerate(candidates[:params["max_candidates"]], 1):
            command.runner.raise_if_cancelled()
            block = slices[i-1]
            mask = components[block] == i
            points = grid[block][mask]
            local_clearance = clearance[block][mask]
            seed_index = int(local_clearance.argmax())
            seed = points[seed_index]
            writer.writerow((rank, volumes[i]*spacing**3, int(volumes[i]), *seed, local_clearance[seed_index],
                             int(open_small[block][mask].any())))
            seeds.append(seed.tolist())
            distances = cKDTree(points).query(positions)[0]-radii
            for j in np.flatnonzero(distances <= small+1.5*spacing):
                atom = atoms[int(j)]
                walls.writerow((rank, atom.index+1, atom.resindex+1, atom.resid, atom.resname, distances[j]))
            field = folder / f"candidate-{rank:02d}.csv"
            with field.open("w", newline="", encoding="ascii") as grid_out:
                rows = csv.writer(grid_out)
                rows.writerow(("x_nm", "y_nm", "z_nm", "frame_fraction"))
                rows.writerows((*point, 1.) for point in points)
            paths[f"candidate-{rank:02d}"] = field
    return {**paths, "catalog": table, "lining": lining}, {"quantity": "two_probe_geometric_pocket_candidates",
        "candidates": len(seeds), "qualifying_candidates": len(candidates), "candidate_seeds_nm": seeds,
        "small_probe_nm": small, "large_probe_nm": large, "grid_shape": list(grid.shape[:3]), "grid_spacing_nm": spacing}
