"""Spatial distribution and displacement analysis of existing trajectories."""

import csv
import math
import re

import numpy as np

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_pulling import numeric_xvg
from workflow.research_tasks import read_bundle
from workflow.system_builder import read_index_atom_groups


def analysis_arguments(inputs, params):
    if params["end_ps"] <= params["begin_ps"]:
        raise ValidationError("分析终点必须晚于起点。")
    args = ["-s", inputs["tpr"], "-f", inputs["trajectory"], "-b", params["begin_ps"], "-tu", "ps"]
    if params["end_ps"] != 1e20:
        args.extend(("-e", params["end_ps"]))
    return args


def analysis_index(source, path, group_names):
    groups = read_index_atom_groups(source)
    sizes = {}
    with path.open("w", encoding="ascii") as handle:
        for name, group in group_names.items():
            ids = groups.get(group, ())
            if not ids or min(ids) <= 0 or len(set(ids)) != len(ids):
                raise ValidationError(f"NDX 缺少有效的原子组 {group!r}。")
            handle.write(f"[ {name} ]\n")
            for start in range(0, len(ids), 15):
                handle.write(" ".join(map(str, ids[start:start+15])) + "\n")
            sizes[name] = len(ids)
    return sizes


def native_table(path, output, header):
    rows = numeric_xvg(path, columns=len(header))
    if any(row[0] < 0 or row[1] < 0 for row in rows):
        raise ValidationError(f"{path.name} 含负距离、时间或统计值。")
    with output.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return rows


def run_rdf(_method, inputs, params, folder, gmx, command):
    args = analysis_arguments(inputs, params)
    if params["max_radius_nm"] and params["max_radius_nm"] < 2*params["bin_width_nm"]:
        raise ValidationError("RDF 最大距离至少需要覆盖两个分箱。")
    index = folder / "analysis.ndx"
    analysis_index(inputs["index"], index, {"RdfReference": params["reference_group"], "RdfTarget": params["target_group"]})
    rdf, count = folder / "rdf.xvg", folder / "coordination.xvg"
    command([gmx, "rdf", *args, "-n", index, "-ref", 'group "RdfReference"', "-sel", 'group "RdfTarget"',
             "-norm", "rdf", "-pbc", "-bin", params["bin_width_nm"], "-rmax", params["max_radius_nm"],
             "-o", rdf, "-cn", count])
    rdf_csv, count_csv = folder / "rdf.csv", folder / "coordination.csv"
    native_table(rdf, rdf_csv, ("distance_nm", "g_r"))
    cumulative = native_table(count, count_csv, ("distance_nm", "mean_atoms_within_radius"))
    if any(a[1] > b[1] for a, b in zip(cumulative, cumulative[1:])):
        raise ValidationError("原生 RDF 累计配位数不单调。")
    return {"rdf": rdf_csv, "coordination": count_csv, "rdf_native": rdf, "coordination_native": count,
            "index": index}, {"quantity": "atom_pair_radial_distribution", "periodic_distances": True}


def run_msd(_method, inputs, params, folder, gmx, command):
    if not params["continuous_trajectory_reviewed"]:
        raise ValidationError("请先核对已输入全原子顺序匹配的连续无偏轨迹、盒子及跨帧位移。")
    args = analysis_arguments(inputs, params)
    checked = command([gmx, "check", "-f", inputs["trajectory"]], echo_output=False)
    report = checked.stdout + "\n" + checked.stderr
    time_grid = re.search(r"(?m)^Time[ \t]+(\d+)[ \t]+([\d.eE+-]+)[ \t]*$", report)
    if not time_grid or int(time_grid[1]) < 4 or re.search(r"(?i)timesteps?.{0,90}(?:match|inconsisten)", report):
        raise ValidationError("MSD 需要至少四帧等间隔构象及可读取的原生时间轴。")
    interval = float(time_grid[2])
    origins = params["origin_interval_ps"]
    stride = origins / interval if interval > 0 else 0
    if stride < 1 or not math.isclose(stride, round(stride), abs_tol=1e-4, rel_tol=0):
        raise ValidationError(f"时间原点间隔必须为帧间距 {interval:g} ps 的整数倍。")
    if params["max_lag_ps"] < 3*interval:
        raise ValidationError("最大滞后时间至少需要覆盖三个帧间隔。")
    index = folder / "analysis.ndx"
    analysis_index(inputs["index"], index, {"MsdAtoms": params["atom_group"]})
    direction = params["direction"]
    directional = []
    if direction in ("x", "y", "z"):
        directional = ["-type", direction]
    elif direction != "xyz":
        directional = ["-lateral", {"xy": "z", "xz": "y", "yz": "x"}[direction]]
    msd = folder / "msd.xvg"
    command([gmx, "msd", *args, "-n", index, "-sel", 'group "MsdAtoms"', "-pbc", "-rmpbc", *directional,
             "-trestart", origins, "-maxtau", params["max_lag_ps"], "-o", msd])
    table = folder / "msd.csv"
    rows = native_table(msd, table, ("lag_ps", "msd_nm2"))
    if len(rows) < 4 or rows[0] != (0., 0.):
        raise ValidationError("所选时间区间未产生足够的 MSD 数据点。")
    return {"msd": table, "msd_native": msd, "index": index}, {
        "quantity": "atomic_mean_squared_displacement", "direction": direction, "dimensions": len(direction),
        "frame_interval_ps": interval, "observed_max_lag_ps": rows[-1][0], "points": len(rows),
    }


def fit_diffusion(_method, inputs, params, folder, _gmx, _command):
    bundle, files = read_bundle(inputs["msd"], DataType.MSD)
    start, end = params["fit_begin_ps"], params["fit_end_ps"]
    if end <= start:
        raise ValidationError("扩散拟合终点必须晚于起点。")
    if not params["diffusive_regime_reviewed"]:
        raise ValidationError("请先核对所选滞后区间处于 MSD 的线性扩散区域。")
    rows = numeric_xvg(files["msd_native"], columns=2)
    if start < rows[0][0] or end > rows[-1][0]:
        raise ValidationError("扩散拟合区间超出了已采样的滞后时间范围。")
    selected = [(time, value) for time, value in rows if start <= time <= end]
    if len(selected) < 4:
        raise ValidationError("扩散系数拟合至少需要四个区间内的数据点。")
    x, y = np.asarray(selected).T
    xc, yc = x - x.mean(), y - y.mean()
    slope = float(np.dot(xc, yc) / np.dot(xc, xc))
    if not math.isfinite(slope) or slope <= 0:
        raise ValidationError("该区间的 MSD 没有正的斜率。")
    intercept = float(y.mean() - slope*x.mean())
    predicted = slope*x + intercept
    r2 = float(1 - np.dot(y-predicted, y-predicted)/np.dot(yc, yc))
    direction = bundle["metadata"].get("direction")
    if direction not in ("x", "y", "z", "xy", "xz", "yz", "xyz"):
        raise ValidationError("MSD 清单的拟合维数无效。")
    dimensions = len(direction)
    coefficient = slope / (2*dimensions)
    table = folder / "diffusion-fit.csv"
    with table.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(["lag_ps", "msd_nm2", "fitted_msd_nm2"])
        writer.writerows(zip(x, y, predicted))
    return {"fit": table}, {"quantity": "self_diffusion_from_linear_msd", "direction": direction,
        "dimensions": dimensions, "slope_nm2_per_ps": slope, "intercept_nm2": intercept, "r_squared": r2,
        "diffusion_nm2_per_ps": coefficient, "diffusion_m2_per_s": coefficient * 1e-6,
        "fit_begin_ps": float(x[0]), "fit_end_ps": float(x[-1]), "points": len(x)}
