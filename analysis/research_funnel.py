"""Funnel-restrained axial PMF and conditional standard-state correction."""

import json
import math
from shutil import copyfile

import numpy as np
from scipy.special import logsumexp

from .provenance import hash_file_sha256
from .research_binding import AVOGADRO
from .research_fes_plot import read_fes_grid
from .research_reweighting import R
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_plumed import finite_number
from workflow.research_plumed_repeats import native_columns
from workflow.research_tasks import read_bundle


def _region(values, label):
    if not isinstance(values, list) or len(values) != 2:
        raise ValidationError(f"{label}需要两个递增的轴向坐标。")
    low, high = (finite_number(value, label) for value in values)
    if low >= high:
        raise ValidationError(f"{label}下界须小于上界。")
    return low, high


def run_funnel_pmf(_method, inputs, params, folder, _gmx, command):
    source = inputs["sampling"]
    manifest, files = read_bundle(source, DataType.FUNNEL_RUN)
    info = manifest["metadata"]
    if info.get("method") != "funnel_metad" or not {"hills", "colvar"} <= files.keys():
        raise ValidationError("请选择带完整 HILLS 和 COLVAR 的漏斗元动力学结果。")
    zmin, zcc, zmax = (finite_number(info.get(key), key) for key in ("z_min_nm", "switch_nm", "z_max_nm"))
    bound = _region(params["bound_region_nm"], "结合区")
    bulk = _region(params["bulk_region_nm"], "体相区")
    if not zmin <= bound[0] < bound[1] <= zcc < bulk[0] < bulk[1] <= zmax:
        raise ValidationError("结合区须在锥体内，体相区须在圆柱内，两区均须位于轴向壁之间。")

    counts, last_state, changes = [0, 0], None, 0
    for i, (z,) in enumerate(native_columns(files["colvar"], ("axial",))):
        if i % 4096 == 0:
            command.runner.raise_if_cancelled()
        if bound[0] <= z <= bound[1]:
            state = 0
        elif bulk[0] <= z <= bulk[1]:
            state = 1
        else:
            continue
        counts[state] += 1
        changes += last_state is not None and state != last_state
        last_state = state
    hills, output = folder / "HILLS", folder / "funnel-pmf.dat"
    copyfile(files["hills"], hills)
    plumed = inputs["plumed"]
    command([str(plumed), "sum_hills", "--hills", hills.name, "--outfile", output.name, "--min", str(zmin),
             "--max", str(zmax), "--bin", str(params["bins"]), "--mintozero"], cwd=folder,
            required_inputs=[plumed, hills], expected_outputs=[output])
    names, coords = read_fes_grid(output, 1)
    if names != ("axial",) or np.any(np.diff(coords[:, 0]) <= 0):
        raise ValidationError("需获得按轴向坐标递增排列的漏斗 PMF。")
    return {"fes": output, "HILLS": hills}, {
        "estimator": "plumed_sum_hills", "quantity": "relative_fes", "source_method": "funnel_metad",
        "ensemble": "funnel_restrained", "energy_unit": "kJ/mol", "cv_units": ["nm"], "grid_rows": len(coords),
        "source_sha256": hash_file_sha256(source), "bound_region_nm": list(bound), "bulk_region_nm": list(bulk),
        "bound_frames": counts[0], "bulk_frames": counts[1], "between_region_transitions": changes,
        **{key: info[key] for key in ("radius_nm", "radial_kappa", "temperature_K", "restraint")},
    }


def effective_radial_area(radius, kappa, rt):
    """Integrate 2πr exp[-kappa * max(0, r - radius)^2 / RT] over r ≥ 0."""
    thermal_length = math.sqrt(rt / kappa)
    return math.pi * (radius**2 + radius * math.sqrt(math.pi) * thermal_length + thermal_length**2)


def _slice_grid(grid, region):
    x, y = grid.T
    low, high = region
    inside = (x > low) & (x < high)
    if low < x[0] - 1e-9 or high > x[-1] + 1e-9 or np.count_nonzero(inside) < 2:
        raise ValidationError("所选结合区或体相区超出 PMF，或网格分辨率不足。")
    z = np.r_[low, x[inside], high]
    return z, np.interp(z, x, y)


def run_funnel_binding(_method, inputs, params, folder, _gmx, _command):
    source = inputs["pmf"]
    manifest, files = read_bundle(source, DataType.FES)
    meta = manifest["metadata"]
    if (meta.get("source_method") != "funnel_metad" or meta.get("ensemble") != "funnel_restrained"
            or meta.get("restraint") != "analytic_radial_kappa_times_squared_excess" or "fes" not in files):
        raise ValidationError("标准态修正需要本程序登记的漏斗 PMF。")
    if not params["assumptions_reviewed"]:
        raise ValidationError("请确认 PMF 已做独立收敛检查，结合区未受漏斗限制，圆柱体相区与受体无相互作用。")
    if (any(type(meta.get(key)) is not int or meta[key] < params["min_region_frames"]
            for key in ("bound_frames", "bulk_frames")) or type(meta.get("between_region_transitions")) is not int
            or meta["between_region_transitions"] < params["min_transitions"]):
        raise ValidationError("结合区、体相区或往返采样不足，暂不能计算标准态结合自由能。")
    names, grid = read_fes_grid(files["fes"], 1)
    if names != ("axial",) or np.any(np.diff(grid[:, 0]) <= 0):
        raise ValidationError("轴向 PMF 坐标必须严格递增。")
    bound = _region(meta.get("bound_region_nm"), "结合区")
    bulk = _region(meta.get("bulk_region_nm"), "体相区")
    z, w = _slice_grid(grid, bound)
    bulk_z, bulk_w = _slice_grid(grid, bulk)
    spread = float(np.ptp(bulk_w))
    if spread > params["bulk_flatness_kj_mol"]:
        raise ValidationError("圆柱体相区 PMF 的起伏超过所设平台容差。")
    baseline = float(np.sum(np.diff(bulk_z) * (bulk_w[1:] + bulk_w[:-1]) / 2) / (bulk[1] - bulk[0]))
    rt = R * finite_number(meta.get("temperature_K"), "采样温度", positive=True)
    radius = finite_number(meta.get("radius_nm"), "圆柱半径", positive=True)
    kappa = finite_number(meta.get("radial_kappa"), "径向壁系数", positive=True)
    log_weight = (baseline - w) / rt
    log_length = logsumexp(np.log(np.diff(z) / 2) + np.logaddexp(log_weight[1:], log_weight[:-1]))
    area = effective_radial_area(radius, kappa, rt)
    standard_number_density = params["concentration_M"] * AVOGADRO / 1e24
    energy = float(-rt * (math.log(standard_number_density * area) + log_length))
    if not math.isfinite(energy):
        raise ValidationError("标准态修正超出数值范围。")
    values = {"standard_binding_kj_mol": energy, "effective_area_nm2": area, "bulk_reference_kj_mol": baseline,
              "bulk_span_kj_mol": spread, "concentration_M": params["concentration_M"],
              "source_sha256": hash_file_sha256(source),
              "interpretation": "Conditional on a converged axial PMF and a restraint-free bound basin."}
    path = folder / "funnel-binding.json"
    path.write_text(json.dumps(values, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return {"binding_energy": path}, values
