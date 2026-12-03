"""Time-lagged analysis of reviewed, regularly sampled unbiased trajectories."""

from __future__ import annotations

import csv

import numpy as np
from scipy.linalg import eigh
from scipy.sparse.csgraph import connected_components

from workflow.errors import ValidationError


def _lagged_rows(path, params, *, states):
    if params["time_semantics"] != "unbiased_continuous":
        raise ValidationError("动力学分析要求无偏、连续、时间有序的轨迹。交换、偏置、重排或来源未知的轨迹不适用。")
    if not params["stationarity_reviewed"]:
        raise ValidationError("请确认各轨迹段来自同一平衡条件，且已经剔除未平衡区间。")
    segments = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
        suffix = header[2:]
        if header[:2] != ["segment", "time_ps"] or (states and suffix != ["state"]) or (
            not states and (not suffix or len(suffix) > 128 or len(set(suffix)) != len(suffix))
        ):
            kind = "state" if states else "feature_1,feature_2,..."
            raise ValidationError(f"需要 CSV 列 segment,time_ps,{kind}。")
        for row_index, row in enumerate(reader, 2):
            if len(row) != len(header) or not row[0].strip():
                raise ValidationError(f"第 {row_index} 行缺少分段 ID 或数据。")
            try:
                observation = tuple(float(value) for value in row[1:])
            except ValueError as exc:
                raise ValidationError(f"第 {row_index} 行数据无效。") from exc
            if not np.isfinite(observation).all():
                raise ValidationError(f"第 {row_index} 行包含非有限数值。")
            segments.setdefault(row[0], []).append(observation)
    lag = params["lag_frames"]
    interval = params["frame_interval_ps"]
    if not segments or any(len(rows) < 2 for rows in segments.values()):
        raise ValidationError("需要非空轨迹，每段至少包含两个时间点。")
    usable = []
    for name, rows in segments.items():
        array = np.asarray(rows, dtype=float)
        if not np.allclose(np.diff(array[:, 0]), interval, atol=max(interval * 1e-5, 1e-8), rtol=0):
            raise ValidationError(f"轨迹段 {name} 的时间未严格按指定帧间隔递增。")
        if len(array) > lag:
            usable.append(array[:, 1:])
    if not usable:
        raise ValidationError("时滞必须小于至少一条轨迹段的帧数。")
    return suffix, usable


def run_tica(_method, inputs, params, folder, _gmx, _command):
    features, series = _lagged_rows(inputs["features"], params, states=False)
    lag = params["lag_frames"]
    left = np.concatenate([arr[:-lag] for arr in series])
    right = np.concatenate([arr[lag:] for arr in series])
    if len(left) < len(features) + 1:
        raise ValidationError("有效的时滞样本对不足，无法构造特征协方差。")
    mean = (left.mean(axis=0) + right.mean(axis=0)) / 2
    left -= mean
    right -= mean
    c0 = (left.T @ left + right.T @ right) / (2 * len(left))
    ct = (left.T @ right + right.T @ left) / (2 * len(left))
    values, eigenvectors = eigh(c0)
    keep = values > max(values[-1] * params["rank_rtol"], np.finfo(float).tiny)
    if np.count_nonzero(keep) < params["components"]:
        raise ValidationError("保留秩低于请求的 tICA 维数，请减少维数或去除共线特征。")
    whitener = eigenvectors[:, keep] / np.sqrt(values[keep])
    spectrum, basis = eigh(whitener.T @ ct @ whitener)
    order = np.argsort(-spectrum)[:params["components"]]
    basis = whitener @ basis[:, order]
    eigval = spectrum[order]
    if np.any(abs(eigval) > 1.00001):
        raise ValidationError("tICA 特征值超出有效范围，请检查矩阵条件。")
    transform = folder / "tica-transform.csv"
    with transform.open("w", encoding="utf-8", newline="") as handle:
        table = csv.writer(handle)
        table.writerow(["feature", "center", *[f"tIC{i+1}" for i in range(len(order))]])
        table.writerows([name, average, *row] for name, average, row in zip(features, mean, basis))
    eigenvalue = folder / "tica-spectrum.csv"
    np.savetxt(eigenvalue, np.column_stack((np.arange(1, len(eigval) + 1), eigval)),
               delimiter=",", header="component,eigenvalue", comments="")
    return {"transform": transform, "spectrum": eigenvalue}, {
        "estimator": "reversible_tica", "lag_ps": lag * params["frame_interval_ps"],
        "valid_pairs": len(left), "interpretation": "Feature model at a specified lag; no sampling convergence claim.",
    }


def _whiten(features, rank_rtol):
    centered = features - features.mean(axis=0)
    eigenvalues, eigenvectors = eigh(centered.T @ centered / len(centered))
    keep = eigenvalues > max(eigenvalues[-1] * rank_rtol, np.finfo(float).tiny)
    return centered, eigenvectors[:, keep] / np.sqrt(eigenvalues[keep])


def run_vamp(_method, inputs, params, folder, _gmx, _command):
    names, segments = _lagged_rows(inputs["features"], params, states=False)
    lag = params["lag_frames"]
    before = np.concatenate([segment[:-lag] for segment in segments])
    after = np.concatenate([segment[lag:] for segment in segments])
    if len(before) < 3:
        raise ValidationError("VAMP 至少需要三个有效时滞样本对。")
    left, left_map = _whiten(before, params["rank_rtol"])
    right, right_map = _whiten(after, params["rank_rtol"])
    components = params["components"]
    if min(left_map.shape[1], right_map.shape[1]) < components:
        raise ValidationError("一侧协方差的有效秩低于请求的 VAMP 维数。")
    covariance = (left @ left_map).T @ (right @ right_map) / len(left)
    u, values, vh = np.linalg.svd(covariance, full_matrices=False)
    if np.any(values > 1 + 1e-7):
        raise ValidationError("VAMP 奇异值超出可行范围。")
    values = np.minimum(values[:components], 1.0)
    files = {"spectrum": folder / "vamp-spectrum.csv"}
    np.savetxt(files["spectrum"], np.column_stack((np.arange(1, components+1), values)),
               delimiter=",", header="component,singular_value", comments="")
    for role, mean, basis in (
        ("left", before.mean(axis=0), left_map @ u[:, :components]),
        ("right", after.mean(axis=0), right_map @ vh.T[:, :components]),
    ):
        file = files[role] = folder / f"vamp-{role}.csv"
        with file.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["feature", "mean", *(f"component_{i+1}" for i in range(components))])
            writer.writerows([name, center, *row] for name, center, row in zip(names, mean, basis))
    return files, {"estimator": "linear_vamp", "lag_ps": lag*params["frame_interval_ps"],
                   "valid_pairs": len(left), "centered_training_vamp2": float(values @ values),
                   "interpretation": "In-sample score on centered features, excluding the constant mode."}


def run_msm(_method, inputs, params, folder, _gmx, _command):
    _, series = _lagged_rows(inputs["assignments"], params, states=True)
    lag = params["lag_frames"]
    raw = [arr[:, 0] for arr in series]
    if any(np.any(np.floor(block) != block) or np.any(block < 0) or np.any(block > 10**7) for block in raw):
        raise ValidationError("状态标签必须为 0–10000000 的整数。")
    labels = np.unique(np.concatenate(raw)).astype(int)
    if not 2 <= len(labels) <= 250:
        raise ValidationError("MSM 支持 2–250 个状态。")
    counts = np.zeros((len(labels), len(labels)), dtype=int)
    for block in raw:
        indices = np.searchsorted(labels, block)
        np.add.at(counts, (indices[:-lag], indices[lag:]), 1)
    if connected_components(counts, directed=True, connection="strong", return_labels=False) != 1:
        raise ValidationError("在给定时滞下状态转移图不强连通，需要更多独立采样或更粗的状态定义。")
    transitions = counts / counts.sum(axis=1, keepdims=True)
    equations = np.eye(len(labels)) - transitions.T
    equations[-1] = 1
    rhs = np.zeros(len(labels))
    rhs[-1] = 1
    pi = np.linalg.solve(equations, rhs)
    if not np.allclose(pi @ transitions, pi) or np.any(pi <= 0):
        raise ValidationError("未得到有效平稳分布。")
    files = {}
    for name, matrix in (("transition_counts", counts), ("transition_probabilities", transitions)):
        file = folder / f"{name}.csv"
        with file.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["from_state", *labels])
            writer.writerows([state, *row] for state, row in zip(labels, matrix))
        files[name] = file
    equilibrium = folder / "stationary-distribution.csv"
    np.savetxt(equilibrium, np.column_stack((labels, pi)), delimiter=",", header="state,probability", comments="")
    files["stationary"] = equilibrium
    step = lag * params["frame_interval_ps"]
    if params["mfpt_target_state"] != -1:
        target = params["mfpt_target_state"]
        if target not in labels:
            raise ValidationError("MFPT 的目标状态未出现在轨迹中。")
        other = labels != target
        remaining = transitions[other, :][:, other]
        times = np.zeros(len(labels))
        times[other] = step * np.linalg.solve(np.eye(len(remaining)) - remaining, np.ones(len(remaining)))
        mfpt = folder / "mfpt.csv"
        np.savetxt(mfpt, np.column_stack((labels, times)), delimiter=",", header="from_state,mfpt_ps", comments="")
        files["mfpt"] = mfpt
    return files, {"estimator": "nonreversible_row_normalized_msm", "lag_ps": step,
                   "transition_pairs": int(counts.sum()), "mfpt_target_state": params["mfpt_target_state"],
                   "interpretation": "Rates and passage times depend on the Markov approximation and lag-time validation."}
