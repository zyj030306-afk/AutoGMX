"""Seeded pocket volume and conservative grid paths through molecular geometry."""

import csv
import math
from heapq import heappop, heappush

import numpy as np
from scipy.ndimage import label
from scipy.spatial import cKDTree

from workflow.errors import DependencyError, ValidationError
from workflow.system_builder import read_index_atom_groups

from .residue_interactions import _normalized_element


_RADII_NM = {"H": .12, "C": .17, "N": .155, "O": .152, "F": .147, "P": .18, "S": .18,
             "CL": .175, "BR": .185, "I": .198}


def structure_universe(structure):
    try:
        import MDAnalysis as mda
    except ImportError as exc:
        raise DependencyError("此分析需要当前 Python 环境中的 MDAnalysis。") from exc
    try:
        universe = mda.Universe(str(structure))
    except (OSError, ValueError) as exc:
        raise ValidationError(f"无法读取结构中的原子记录：{exc}") from exc
    if len(universe.trajectory) != 1:
        raise ValidationError("结构输入只接受单帧，时间序列请在轨迹输入中指定。")
    return universe


def selected_group(universe, path, name):
    values = read_index_atom_groups(path).get(name, ())
    if not values or min(values) < 1 or max(values) > len(universe.atoms) or len(set(values)) != len(values):
        raise ValidationError(f"NDX 原子组 {name!r} 为空、重复或超出完整结构的原子范围。")
    return universe.atoms[np.asarray(values) - 1]


def selected_frames(path, atom_count, params):
    """Read native nm/ps XDR frames sequentially without sidecar files."""
    from MDAnalysis.lib.formats.libmdaxdr import TRRFile, XTCFile

    start, end = params["begin_ps"], params["end_ps"]
    if end <= start:
        raise ValidationError("分析终点必须晚于起点。")
    previous = -math.inf
    reader = XTCFile if path.suffix.casefold() == ".xtc" else TRRFile
    try:
        with reader(str(path)) as trajectory:
            if trajectory.n_atoms != atom_count:
                raise ValidationError("轨迹原子数与输入结构不一致。")
            for index, frame in enumerate(trajectory, 1):
                time = float(frame.time)
                if not math.isfinite(time) or time <= previous:
                    raise ValidationError("轨迹时间必须是有限、严格递增的 ps。")
                if time > end:
                    break
                if time >= start:
                    if not getattr(frame, "hasx", True):
                        raise ValidationError("所选时间内有 TRR 帧缺少坐标。")
                    yield index, time, frame.x, frame.box
                previous = time
    except OSError as exc:
        raise ValidationError(f"读取原生轨迹帧失败：{exc}") from exc


def _obstacle_radii(atoms, overrides):
    table = dict(_RADII_NM)
    used = set()
    for item in overrides:
        if not isinstance(item, dict) or set(item) != {"element", "radius_nm"} or not isinstance(item["element"], str):
            raise ValidationError('半径覆盖需要 [{"element":"ZN","radius_nm":0.15}] 格式。')
        element, radius = item["element"].strip().upper(), item["radius_nm"]
        if not element.isascii() or not element.isalpha() or len(element) > 2 or element in used or (
            type(radius) not in (int, float) or not .01 <= radius <= 1
        ):
            raise ValidationError("元素半径覆盖必须唯一，半径为 0.01–1 nm 的有限数。")
        table[element] = radius
        used.add(element)
    elements = [_normalized_element(value, name) for value, name in zip(
        getattr(atoms, "elements", [None]*len(atoms)), atoms.names,
    )]
    missing = sorted(set(elements) - table.keys())
    if missing:
        raise ValidationError(f"障碍组存在未赋半径的元素 {', '.join(missing)}。请给出 PDB 元素列和半径覆盖。")
    return np.asarray([table[element] for element in elements]), {element: table[element] for element in sorted(set(elements))}


def grid_geometry(params):
    center, steps, spacing = params["seed_nm"], params["half_grid_steps"], params["grid_spacing_nm"]
    if len(center) != 3 or any(type(value) not in (int, float) or not -1e5 <= value <= 1e5 for value in center):
        raise ValidationError("网格种子需要三个有限坐标 [x,y,z]，单位 nm。")
    if len(steps) != 3 or any(type(value) is not int or not 1 <= value <= 125 for value in steps):
        raise ValidationError("各轴从种子向两边的网格步数必须为 1–125 的整数。")
    shape = tuple(2*value+1 for value in steps)
    if math.prod(shape) > 250000:
        raise ValidationError("网格体素数超过 250000。请缩小区域或加大网格间隔并减少步数。")
    axes = [origin + spacing*np.arange(-half, half+1) for origin, half in zip(center, steps)]
    return np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1), tuple(steps)


def geometric_clearance(grid, atom_positions, radii):
    """Minimum signed clearance from the atom spheres at each grid center."""
    if atom_positions.shape != (len(radii), 3) or not len(radii) or not np.isfinite(atom_positions).all():
        raise ValidationError("障碍组坐标缺失或存在非有限数值。")
    points = grid.reshape(-1, 3)
    clearance = np.full(len(points), np.inf)
    for radius in np.unique(radii):
        distances, _ = cKDTree(atom_positions[radii == radius]).query(points)
        np.minimum(clearance, distances-radius, out=clearance)
    return clearance.reshape(grid.shape[:3])


def _geometry_setup(inputs, params):
    if not params["geometry_reviewed"]:
        raise ValidationError("请核对结构与网格同一坐标系，输入已拼合周期像并对齐。")
    grid, seed = grid_geometry(params)
    universe = structure_universe(inputs["structure"])
    atoms = selected_group(universe, inputs["index"], params["obstacle_group"])
    radii, radii_table = _obstacle_radii(atoms, params["element_radii_nm"])
    metadata = {"grid_shape": list(grid.shape[:3]), "seed_nm": list(params["seed_nm"]),
                "grid_spacing_nm": params["grid_spacing_nm"], "atom_radii_nm": radii_table,
                "obstacle_atoms": len(atoms), "periodic_images": "provided_by_input"}
    return grid, seed, universe, atoms, radii, metadata


def _write_obstacles(path, indices, positions, radii):
    with path.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("atom_index", "x_nm", "y_nm", "z_nm", "radius_nm"))
        writer.writerows((int(index)+1, *point, radius) for index, point, radius in zip(indices, positions, radii))
    return path


def run_pocket_volume(_method, inputs, params, folder, _gmx, command):
    grid, seed, universe, atoms, radii, info = _geometry_setup(inputs, params)
    table, occupancy = folder / "pocket-volume.csv", folder / "pocket-occupancy.csv"
    counts = np.zeros(grid.shape[:3], dtype=np.int64)
    voxel_volume = params["grid_spacing_nm"]**3
    probe = params["probe_radius_nm"]
    n_frames = n_open = 0
    total, maximum = 0., 0.
    obstacles = folder / "reference-obstacles.csv"
    with table.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("frame", "time_ps", "connected_voxels", "volume_nm3", "seed_clearance_nm", "touches_grid_boundary"))
        frames = (selected_frames(inputs["trajectory"], len(universe.atoms), params) if "trajectory" in inputs else
                  ((1, None, universe.atoms.positions.astype(float)/10, None),))
        for selected, (frame_number, time, positions, _) in enumerate(frames):
            if selected % params["frame_stride"]:
                continue
            command.runner.raise_if_cancelled()
            obstacle_positions = positions[atoms.indices]
            clearance = geometric_clearance(grid, obstacle_positions, radii)
            if n_frames == 0:
                _write_obstacles(obstacles, atoms.indices, obstacle_positions, radii)
            components, _ = label(clearance >= probe)
            component = components[seed]
            connected = (components == component) if component else np.zeros_like(components, dtype=bool)
            counts += connected
            voxels = int(connected.sum())
            volume = voxels * voxel_volume
            boundary = any(connected.take((0, -1), axis=axis).any() for axis in range(3))
            writer.writerow((frame_number, time, voxels, volume,
                             clearance[seed], int(boundary)))
            n_frames += 1
            n_open += int(voxels > 0)
            total += volume
            maximum = max(maximum, volume)
    if not n_frames:
        raise ValidationError("给定分析区间没有可用的轨迹帧。")
    mask = counts > 0
    with occupancy.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("x_nm", "y_nm", "z_nm", "occupied_frames", "frame_fraction"))
        writer.writerows((*xyz, int(count), count/n_frames) for xyz, count in zip(grid[mask], counts[mask]))
    return {"volume": table, "occupancy": occupancy, "obstacles": obstacles}, {**info, "quantity": "seed_connected_probe_center_volume",
        "frames": n_frames, "frames_with_open_seed": n_open, "probe_radius_nm": probe,
        "mean_volume_nm3": total/n_frames, "max_volume_nm3": maximum}


def widest_grid_path(clearance, seed, axis, positive, spacing, probe, check_cancelled):
    """Widest six-neighbor route to one grid face, using lower-bounded edge clearance."""
    face = "xyz"[axis] + ("+" if positive else "-")
    return widest_grid_paths(clearance, seed, (face,), spacing, probe, check_cancelled).get(face, ([], None))


def widest_grid_paths(clearance, seed, faces, spacing, probe, check_cancelled):
    """Settle all requested faces with one maximum-bottleneck traversal."""
    shape = clearance.shape
    targets = {face: (axis, shape[axis]-1 if face[1] == "+" else 0)
               for face in faces for axis in ("xyz".index(face[0]),)}
    if clearance[seed] <= 0 or clearance[seed] < probe:
        return {}
    paths = {}
    best = np.full(shape, -np.inf)
    best[seed] = clearance[seed]
    predecessors = {}
    queue = [(-clearance[seed], seed)]
    visits = 0
    while queue:
        negative, point = heappop(queue)
        width = -negative
        if width < best[point]:
            continue
        reached = [face for face, (axis, limit) in targets.items() if point[axis] == limit]
        if reached:
            route, previous = [point], point
            while previous != seed:
                previous = predecessors[previous]
                route.append(previous)
            result = route[::-1], float(width)
            for face in reached:
                paths[face] = result
                del targets[face]
            if not targets:
                break
        visits += 1
        if visits % 2048 == 0:
            check_cancelled()
        for dimension in range(3):
            for step in (-1, 1):
                adjacent = point[dimension]+step
                if not 0 <= adjacent < shape[dimension]:
                    continue
                next_point = point[:dimension] + (adjacent,) + point[dimension+1:]
                a, b = clearance[point], clearance[next_point]
                # The signed distance is 1-Lipschitz. Its two cones provide a
                # conservative minimum along the entire axis-aligned edge.
                edge = min(a, b, (a+b-spacing)/2)
                candidate = min(width, edge)
                if candidate > 0 and candidate >= probe and candidate > best[next_point]:
                    best[next_point] = candidate
                    predecessors[next_point] = point
                    heappush(queue, (-candidate, next_point))
    return paths


def run_tunnel(_method, inputs, params, folder, _gmx, command):
    grid, seed, _universe, atoms, radii, info = _geometry_setup(inputs, params)
    positions = atoms.positions.astype(float)/10
    clearance = geometric_clearance(grid, positions, radii)
    spacing, probe, face = (params[key] for key in ("grid_spacing_nm", "probe_radius_nm", "exit_face"))
    seed_clearance = float(clearance[seed])
    route, radius = widest_grid_path(clearance, seed, "xyz".index(face[0]), face[1] == "+", spacing, probe,
                                     command.runner.raise_if_cancelled)
    table = folder / "tunnel-centerline.csv"
    with table.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("node", "length_nm", "x_nm", "y_nm", "z_nm", "center_clearance_nm"))
        writer.writerows((i, i*spacing, *grid[point], clearance[point]) for i, point in enumerate(route))
    obstacles = _write_obstacles(folder / "reference-obstacles.csv", atoms.indices, positions, radii)
    return {"centerline": table, "obstacles": obstacles}, {**info, "quantity": "conservative_grid_tunnel_to_requested_face",
        "path_found": bool(route), "exit_face": face, "probe_radius_nm": probe,
        "seed_clearance_nm": seed_clearance,
        "bottleneck_radius_lower_bound_nm": radius, "length_nm": (len(route)-1)*spacing if route else None}
