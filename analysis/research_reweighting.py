"""Equilibrium MBAR/BAR estimators and static umbrella PMF reconstruction."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import read_bundle

from .research_estimators import inspect_windows, stage_windows


# Molar gas constant in kJ/(mol K). Reduced energies are dimensionless.
R = 0.00831446261815324
_MAX_MATRIX_ENTRIES = 8_000_000


def estimate_mbar(u_kn, counts, *, overlap_min):
    u = np.asarray(u_kn, dtype=float)
    counts = np.asarray(counts, dtype=int)
    if (u.ndim != 2 or len(counts) < 2 or u.shape[0] != len(counts) or u.shape[1] != counts.sum()
            or np.any(counts < 2) or not np.isfinite(u).all()):
        raise ValidationError("MBAR 需要至少两个平衡态，每态至少两个样本，并提供各样本在所有状态的有限约化能。")
    if u.size > _MAX_MATRIX_ENTRIES:
        raise ValidationError("能量矩阵过大。请先按自相关时间下采样。")
    log_n = np.log(counts)
    n = u.shape[1]

    def objective(free):
        f = np.r_[0.0, free]
        terms = (log_n + f)[:, None] - u
        z = logsumexp(terms, axis=0)
        fractions = np.exp(terms - z)
        return (z.sum() - f @ counts) / n, ((fractions.sum(axis=1) - counts) / n)[1:]

    result = minimize(objective, np.zeros(len(counts) - 1), jac=True, method="L-BFGS-B",
                      options={"gtol": 1e-10, "ftol": 1e-14, "maxiter": 10000})
    f = np.r_[0.0, result.x]
    normalizer = logsumexp((log_n + f)[:, None] - u, axis=0)
    state_weights = np.exp(f[:, None] - u - normalizer)
    if not np.allclose(state_weights.sum(axis=1), 1.0, rtol=0, atol=3e-6):
        raise ValidationError("MBAR 自洽方程未收敛。请检查输入及状态重叠。")
    overlap = (state_weights @ state_weights.T) * counts
    # An isolated group has an arbitrary free-energy offset even when the
    # optimization residual is small. Require connectivity in both directions.
    connected = {0}
    for _ in range(len(counts) - 1):
        connected |= {j for i in connected for j in range(len(counts))
                      if min(overlap[i, j], overlap[j, i]) >= overlap_min}
    if len(connected) != len(counts):
        raise ValidationError("MBAR 样本重叠不足，状态之间的相对自由能不可辨识。")
    return f, normalizer, overlap


def _number_rows(path, header):
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        if tuple(next(reader, ())) != header:
            raise ValidationError(f"{path.name} 需要 CSV 列 {', '.join(header)}。")
        for number, row in enumerate(reader, 2):
            try:
                values = [float(item) for item in row]
            except ValueError as exc:
                raise ValidationError(f"CSV 第 {number} 行不是数值记录。") from exc
            if len(values) != len(header) or not all(np.isfinite(values)):
                raise ValidationError(f"CSV 第 {number} 行列数无效或包含非有限数值。")
            yield values


def _write_overlap(folder, overlap):
    out = folder / "overlap.csv"
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["from_state", *[f"state_{i}" for i in range(len(overlap))]])
        writer.writerows([i, *row] for i, row in enumerate(overlap))
    return out


def run_umbrella_mbar(_method, inputs, params, folder, gmx, command):
    pairs = inspect_windows(inputs, params, gmx, command)
    blocks = [
        [value for time, value in raw if params["begin_ps"] <= time <= params["end_ps"]][::params["stride_frames"]]
        for _, _, _, _, raw in pairs
    ]
    files, info = distance_mbar(blocks, [row[0] for row in pairs], [row[3] for row in pairs],
                               params["temperature_K"], params, folder, "umbrella_mbar")
    for i, (tpr, pull) in enumerate(stage_windows(pairs, folder)):
        files.update({f"source-{i}/tpr": tpr, f"source-{i}/pullx": pull})
    return files, info


def distance_mbar(blocks, centers, kappa, temperature, params, folder, estimator, *, path_progress=False):
    counts = [len(block) for block in blocks]
    if len(blocks) < 2 or any(n < 2 for n in counts) or sum(counts) * len(blocks) > _MAX_MATRIX_ENTRIES:
        raise ValidationError("下采样后每窗口至少需要两个样本，且矩阵不得超过 800 万个元素。")
    x = np.concatenate(blocks)
    if np.ptp(x) <= 0 or np.any(x < 0):
        raise ValidationError("伞形窗口反应坐标需要非负且样本须跨越非零范围。")
    centers, kappa = np.asarray(centers), np.asarray(kappa)
    rt = R * temperature
    bias = kappa[:, None] * np.square(x - centers[:, None]) / (2.0 * rt)
    f, normalizer, overlap = estimate_mbar(bias, counts, overlap_min=params["min_overlap"])
    weights = np.exp(-normalizer - logsumexp(-normalizer))
    hist, edges = np.histogram(x, bins=params["bins"], weights=weights)
    if np.any(hist <= 0):
        raise ValidationError("PMF 直方图有未采样分箱。请减少分箱数或补充采样。")
    energy = -rt * np.log(hist / np.diff(edges))
    energy -= energy.min()
    rows = np.column_stack(((edges[:-1] + edges[1:]) / 2, energy))
    unit, column = ("dimensionless", "path_progress_s") if path_progress else ("nm", "distance_nm")
    profile = folder / "pmf.xvg"
    with profile.open("w", encoding="ascii") as handle:
        handle.write(f"# MBAR relative PMF ({unit}, kJ/mol)\n")
        np.savetxt(handle, rows)
    table = folder / "pmf.csv"
    np.savetxt(table, rows, delimiter=",", header=f"{column},pmf_kj_mol", comments="")
    files = {"pmf": profile, "csv": table, "overlap": _write_overlap(folder, overlap)}
    return files, {"estimator": estimator, "quantity": "relative_pmf", "units": {"coordinate": unit, "pmf": "kJ/mol"},
                   "window_free_energy_kT": f.tolist(), "samples_per_window": counts,
                   "kish_weight_effective_frames": float(1.0 / np.square(weights).sum()),
                   "interpretation": "Kish weight ESS does not correct for time correlation; no standard-state correction."}



def run_reus_mbar(_method, inputs, params, folder, _gmx, _command):
    if params["end_ps"] <= params["begin_ps"]:
        raise ValidationError("分析终点必须晚于起点。")
    bundle, files = read_bundle(inputs["sampling"], DataType.REUS_RUN)
    metadata = bundle["metadata"]
    if metadata.get("bias_model") != "linear_interpolation_of_two_harmonic_distances":
        raise ValidationError("REUS 重构需要已核对双谐和插值势的采样结果。")
    centers, k = metadata["centers_nm"], metadata["force_constant"]
    blocks = [[] for _ in centers]
    last_time = [-float("inf")] * len(centers)
    for slot, time, distance in _number_rows(files["coordinates"], ("slot", "time_ps", "distance_nm")):
        i = int(slot)
        if slot != i or not 0 <= i < len(centers) or time <= last_time[i]:
            raise ValidationError("REUS 距离表的槽编号或时间序列无效。")
        last_time[i] = time
        if params["begin_ps"] <= time <= params["end_ps"]:
            blocks[i].append(distance)
    blocks = [block[::params["stride_frames"]] for block in blocks]
    return distance_mbar(blocks, centers, [k]*len(centers), metadata["temperature_K"], params, folder, "reus_mbar")


def run_path_umbrella_mbar(_method, inputs, params, folder, _gmx, _command):
    from workflow.research_path_umbrella import read_path_umbrella_colvar

    if not params["equilibrium_ensemble_reviewed"] or params["end_ps"] <= params["begin_ps"]:
        raise ValidationError("请确认窗口已平衡，并选择有效的分析时间范围。")
    bundle, files = read_bundle(inputs["sampling"], DataType.PATH_WINDOWS)
    metadata = bundle["metadata"]
    if metadata.get("bias_model") != "harmonic_path_progress" or metadata.get("walls_applied") is not False:
        raise ValidationError("路径 PMF 需要同一恒温体系的静态谐和路径窗口。")
    centers, kappas, blocks = [], [], []
    for window in metadata["windows"]:
        center, kappa = window["center_s"], window["kappa_kj_mol"]
        rows = read_path_umbrella_colvar(files[window["colvar_role"]], center, kappa)
        centers.append(center)
        kappas.append(kappa)
        blocks.append([s for time, s, _, _ in rows if params["begin_ps"] <= time <= params["end_ps"]]
                      [::params["stride_frames"]])
    return distance_mbar(blocks, centers, kappas, metadata["temperature_K"], params, folder,
                         "path_umbrella_mbar", path_progress=True)


def leg_identity(params):
    return {"role": params["leg_role"], **{key: params[key]
            for key in ("ligand_a", "ligand_b", "receptor_id", "restraint_id")}}


def _alchemical_source(inputs, params, direct_role, result_role, state_count=None):
    if direct_role in inputs:
        return inputs[direct_role], {}
    manifest, files = read_bundle(inputs["sampling"], DataType.LAMBDA_SAMPLING)
    info = manifest["metadata"]
    if info.get("method_family") not in {"scalar_fep_lambdas", "vector_fep_lambdas"} or result_role not in files:
        raise ValidationError("请绑定相容的炼金采样结果。")
    if state_count is not None and (len(info.get("lambda_states", ())) != state_count
                                   or abs(params["temperature_K"] - info.get("temperature_K", -1)) > 0.01):
        raise ValidationError("自由能估计器的状态数与温度须匹配 FEP 采样。")
    return files[result_role], info


def run_alchemical_bar_mbar(method, inputs, params, folder: Path, _gmx, _command):
    if not params["ensemble_reviewed"]:
        raise ValidationError("请确认所有样本来自各状态的平衡系综，且能量在同温度下转换为 kT。")
    if params["end_ps"] <= params["begin_ps"]:
        raise ValidationError("分析终点必须晚于起点。")
    states = params.get("states", 2)
    energies = [[] for _ in range(states)]
    last_time = [-float("inf")] * states
    header = ("state", "time_ps", *(f"u_{i}_kT" for i in range(states)))
    source, _ = _alchemical_source(inputs, params, "matrix", "energy_matrix", states)
    for raw_state, time, *values in _number_rows(source, header):
        index = int(raw_state)
        if raw_state != index or not 0 <= index < states or time <= last_time[index]:
            raise ValidationError("状态编号须从 0 开始，且每状态时间严格递增。")
        last_time[index] = time
        if params["begin_ps"] <= time <= params["end_ps"]:
            energies[index].append(values)
    samples = [block[::params["stride_frames"]] for block in energies]
    if sum(map(len, samples)) * states > _MAX_MATRIX_ENTRIES:
        raise ValidationError("请增加抽帧间隔或缩短时间范围。")
    counts = [len(block) for block in samples]
    if min(counts) < 2:
        raise ValidationError("每个输入状态至少需要两个保留样本。")
    f, _, overlap = estimate_mbar(np.concatenate(samples).T, counts, overlap_min=params["min_overlap"])
    rt = R * params["temperature_K"]
    table = folder / "state-free-energies.csv"
    with table.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["state", "retained_frames", "relative_free_energy_kT", "relative_free_energy_kj_mol"])
        writer.writerows((i, count, v, v * rt) for i, (count, v) in enumerate(zip(counts, f)))
    return {"estimate": table, "overlap": _write_overlap(folder, overlap)}, {
        "estimator": method, "quantity": "relative_alchemical_leg", "temperature_K": params["temperature_K"],
        "end_to_end_delta_g_kj_mol": float(f[-1] * rt), "leg_identity": leg_identity(params),
        "interpretation": "Equilibrium leg estimate. No absolute binding, standard-state or uncertainty claim.",
    }


def run_ti(_method, inputs, params, folder, _gmx, _command):
    if not params["ensemble_reviewed"] or params["end_ps"] <= params["begin_ps"]:
        raise ValidationError("热力学积分需要已核对的平衡采样和有效时间区间。")
    states = {}
    source, info = _alchemical_source(inputs, params, "derivatives", "lambda_derivatives")
    temperature = info.get("temperature_K") or params["temperature_K"]
    if info and params["temperature_K"] and abs(temperature - params["temperature_K"]) > 0.01:
        raise ValidationError("TI 分支温度与已登记的采样温度不同。")
    with source.open(encoding="utf-8-sig", newline="") as handle:
        header = next(csv.reader(handle), [])
    if header[:2] == ["state", "time_ps"]:
        return _run_vector_ti(source, header, params, folder, temperature, info)
    for coupling, time, derivative in _number_rows(source, ("lambda", "time_ps", "dhdl_kj_mol")):
        times, measurements = states.setdefault(coupling, ([], []))
        if not 0 <= coupling <= 1 or (times and time <= times[-1]):
            raise ValidationError("λ 须在 0–1 内，且每态时间必须严格递增。")
        times.append(time)
        if params["begin_ps"] <= time <= params["end_ps"]:
            measurements.append(derivative)
    grid = sorted(states)
    if len(grid) < 2 or grid[0] != 0.0 or grid[-1] != 1.0:
        raise ValidationError("TI 输入须包含同一标量变换路径的两个端点 λ=0 和 λ=1。")
    blocks, rows = params["blocks"], []
    for state in grid:
        samples = np.array(states[state][1][::params["stride_frames"]])
        block_size = len(samples) // blocks
        if block_size < 2:
            raise ValidationError("每个 λ 至少需要两帧每统计块。")
        block_means = samples[:blocks * block_size].reshape(blocks, block_size).mean(axis=1)
        rows.append((state, len(samples), samples.mean(), block_means.std(ddof=1) / np.sqrt(blocks)))
    spacing = np.diff(grid) / 2
    weights = np.r_[spacing[0], spacing[1:] + spacing[:-1], spacing[-1]]
    means, errors = np.array(rows)[:, 2:].T
    estimate, uncertainty = float(means @ weights), float(np.linalg.norm(errors * weights))
    file = folder / "lambda-integration.csv"
    np.savetxt(file, rows, delimiter=",", header="lambda,frames,mean_dhdl_kj_mol,block_se_kj_mol", comments="")
    correlated = info.get("time_semantics") == "exchange_discontinuous_lambda_slot"
    return {"lambda_statistics": file}, {"estimator": "ti_trapezoid", "quantity": "relative_alchemical_leg",
                                         "delta_g_kj_mol": estimate,
                                         "block_se_kj_mol": None if correlated else uncertainty,
                                         "temperature_K": temperature or None, "leg_identity": leg_identity(params),
                                         "interpretation": "SE assumes independent states and blocks; exchanged slots "
                                                           "do not report a combined SE."}




def _run_vector_ti(source, header, params, folder, temperature, info):
    from workflow.research_fep import AXES

    dimensions, remainder = divmod(len(header) - 2, 2)
    axes = tuple(name.removeprefix("lambda_") for name in header[2:2+dimensions])
    if (remainder or not 1 <= dimensions <= len(AXES) or len(set(axes)) != dimensions
            or any(axis not in AXES for axis in axes)
            or header != ["state", "time_ps", *(f"lambda_{axis}" for axis in axes),
                         *(f"dhdl_{axis}_kj_mol" for axis in axes)]):
        raise ValidationError("多维 TI 要求逐状态的 λ 分量与相应导数 CSV 列。")
    by_state = {}
    for raw_id, time, *values in _number_rows(source, tuple(header)):
        state = int(raw_id)
        if not 0 <= state < 250 or state != raw_id:
            raise ValidationError("多维 TI 状态编号必须是从 0 开始的整数。")
        vector = tuple(values[:dimensions])
        entry = by_state.setdefault(state, {"vector": vector, "time": -float("inf"), "data": []})
        if vector != entry["vector"] or time <= entry["time"]:
            raise ValidationError("每状态应对应固定 λ 向量及严格递增的时间。")
        entry["time"] = time
        if params["begin_ps"] <= time <= params["end_ps"]:
            entry["data"].append(values[dimensions:])
    keys = sorted(by_state)
    if len(keys) < 2 or keys != list(range(len(keys))):
        raise ValidationError("多维 TI 状态必须连续编号并包含两端点。")
    grid = np.array([by_state[key]["vector"] for key in keys])
    delta = np.diff(grid, axis=0)
    if (np.any(grid[0] != 0) or np.any(grid[-1] != 1) or np.any(delta < 0)
            or np.any(~np.any(delta > 0, axis=1))):
        raise ValidationError("多维 TI 需要各分量单调、状态唯一的完整 0→1 路径。")
    weights = np.concatenate((delta[:1], delta[:-1] + delta[1:], delta[-1:])) / 2
    rows, contributions, estimates = [], [], []
    for index, weight in enumerate(weights):
        samples = np.array(by_state[index]["data"][::params["stride_frames"]])
        blocks = params["blocks"]
        width = len(samples) // blocks
        if width < 2:
            raise ValidationError("每个多维 λ 状态至少需要两帧每统计块。")
        projection = samples @ weight
        block_means = projection[:blocks * width].reshape(blocks, width).mean(axis=1)
        contribution = float(projection.mean())
        error = float(block_means.std(ddof=1) / np.sqrt(blocks))
        rows.append([index, *grid[index], *samples.mean(axis=0), contribution, error])
        contributions.append(contribution)
        estimates.append(error)
    output = folder / "path-integration.csv"
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["state", *(f"lambda_{axis}" for axis in axes), *(f"mean_dhdl_{axis}" for axis in axes),
                         "contribution_kj_mol", "block_se_kj_mol"])
        writer.writerows(rows)
    correlated = info.get("time_semantics") == "exchange_discontinuous_lambda_slot"
    return {"lambda_statistics": output}, {"estimator": "ti_vector", "quantity": "relative_alchemical_leg",
                                           "delta_g_kj_mol": float(sum(contributions)), "lambda_axes": list(axes),
                                           "block_se_kj_mol": None if correlated else float(np.linalg.norm(estimates)),
                                           "temperature_K": temperature or None, "leg_identity": leg_identity(params),
                                           "interpretation": "Line integral of component derivatives using trapezoidal quadrature."}
