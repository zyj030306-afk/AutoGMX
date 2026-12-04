"""Receptor-aligned number density with a VMD-compatible OpenDX grid."""

import csv
from itertools import product

import numpy as np
from scipy.spatial.transform import Rotation

from workflow.errors import ValidationError

from .research_spatial import grid_geometry, selected_frames, selected_group, structure_universe
from .research_vmd import density_scene
from .research_water import periodic_box


def write_opendx(path, density, origin_angstrom, spacing_angstrom):
    nx, ny, nz = density.shape
    shape = f"{nx} {ny} {nz}"
    with path.open("w", encoding="ascii", newline="\n") as handle:
        handle.write("# AutoGMX solvent marker number density in atoms/nm^3; positions in angstroms\n")
        handle.write(f"object 1 class gridpositions counts {shape}\n")
        handle.write("origin " + " ".join(f"{value:.10g}" for value in origin_angstrom) + "\n")
        for axis in np.eye(3)*spacing_angstrom:
            handle.write("delta " + " ".join(f"{value:.10g}" for value in axis) + "\n")
        handle.write(f"object 2 class gridconnections counts {shape}\n")
        handle.write(f"object 3 class array type double rank 0 items {density.size} data follows\n")
        flat = density.ravel(order="C")
        for i in range(0, len(flat), 3):
            handle.write(" ".join(f"{value:.10g}" for value in flat[i:i+3]) + "\n")
        handle.write('attribute "dep" string "positions"\nobject "density" class field\n'
                     'component "positions" value 1\ncomponent "connections" value 2\ncomponent "data" value 3\n')


def _centered(positions):
    if not np.isfinite(positions).all():
        raise ValidationError("溶剂密度的拟合坐标存在非有限值。")
    center = positions.mean(axis=0)
    centered = positions - center
    if np.linalg.matrix_rank(centered, tol=1e-5) < 2:
        raise ValidationError("溶剂密度对齐需要至少三个非共线的受体原子。")
    return center, centered


def run_solvent_density(_method, inputs, params, folder, _gmx, command):
    from MDAnalysis.lib.distances import minimize_vectors

    if not params["geometry_reviewed"]:
        raise ValidationError("请确认参考结构与轨迹同序，受体拟合组在每帧已按周期边界拼合。")
    universe = structure_universe(inputs["structure"])
    index = inputs["index"]
    fit = selected_group(universe, index, params["fit_group"])
    markers = selected_group(universe, index, params["solvent_group"])
    if len(fit) < 3 or set(fit.indices) & set(markers.indices):
        raise ValidationError("受体拟合组至少三个原子，且必须与溶剂标记组分开。")
    reference_center, reference_fit = _centered(fit.positions.astype(float)/10)
    grid, _ = grid_geometry({**params, "seed_nm": params["center_nm"]})
    shape, spacing = grid.shape[:3], params["grid_spacing_nm"]
    first, last = grid[0, 0, 0], grid[-1, -1, -1]
    edges = [lo + spacing*(np.arange(n+1)-.5) for lo, n in zip(first, shape)]
    corners = np.asarray(list(product(*zip(first-spacing/2, last+spacing/2))))
    required_radius = np.linalg.norm(corners-reference_center, axis=1).max()
    hist = np.zeros(shape, dtype=np.int64)
    frame_table = folder / "density-frames.csv"
    count = total_inside = 0
    with frame_table.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("frame", "time_ps", "fit_rmsd_nm", "markers_inside_grid", "periodic_safe_radius_nm"))
        for selected, (i, time, xyz, matrix) in enumerate(selected_frames(inputs["trajectory"], len(universe.atoms), params)):
            command.runner.raise_if_cancelled()
            if selected % params["frame_stride"]:
                continue
            box = periodic_box(matrix)
            area = np.linalg.norm(np.cross(matrix, np.roll(matrix, 1, axis=0)), axis=1)
            safe_radius = float(np.linalg.det(matrix)/area.max()/2)
            if required_radius >= safe_radius:
                raise ValidationError(f"第 {i} 帧的网格超出拟合中心附近的唯一周期像范围，请缩小网格或调整网格中心。")
            mobile_center, mobile_fit = _centered(xyz[fit.indices].astype(float))
            if np.linalg.matrix_rank(mobile_fit.T @ reference_fit, tol=1e-10) < 2:
                raise ValidationError(f"第 {i} 帧的受体拟合无法确定唯一旋转。")
            # Solve a proper rotation from the mobile frame to the reference.
            rotation, _ = Rotation.align_vectors(reference_fit, mobile_fit)
            fit_rmsd = np.sqrt(np.sum((rotation.apply(mobile_fit)-reference_fit)**2)/len(fit))
            positions = xyz[markers.indices].astype(float)
            if not np.isfinite(positions).all():
                raise ValidationError("溶剂标记坐标存在非有限值。")
            imaged = minimize_vectors(positions-mobile_center, box)
            aligned = rotation.apply(imaged) + reference_center
            hits, _ = np.histogramdd(aligned, bins=edges)
            hist += hits.astype(np.int64)
            inside = int(hits.sum())
            total_inside += inside
            count += 1
            writer.writerow((i, time, float(fit_rmsd), inside, safe_radius))
    if not count:
        raise ValidationError("给定时间范围没有可分析的帧。")
    density = hist/(count*spacing**3)
    output = folder / "density.dx"
    write_opendx(output, density, 10*first, 10*spacing)
    level = params["isosurface_nm3"]
    peak = float(density.max())
    displayed = (level or .25*peak) if 0 < peak and level < peak else 0.
    files = density_scene(folder, inputs["structure"], output, displayed)
    return {**files, "frames": frame_table}, {"quantity": "receptor_aligned_solvent_marker_number_density",
        "units": "atoms/nm^3", "opendx_coordinate_units": "angstrom", "grid_spacing_nm": spacing,
        "grid_shape": list(shape), "grid_origin_nm": first.tolist(), "frames": count, "solvent_markers": len(markers),
        "mean_markers_inside_grid": total_inside/count, "peak_atoms_per_nm3": peak, "view_isosurface_nm3": displayed,
    }
