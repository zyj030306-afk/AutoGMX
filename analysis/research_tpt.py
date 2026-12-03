"""Discrete-time transition path theory on a registered stationary MSM."""

from __future__ import annotations

import csv
import math

import numpy as np

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import read_bundle


def _load_model(files):
    with files["transition_probabilities"].open(encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream)
        header = next(rows, [])
        if not header or header[0] != "from_state":
            raise ValidationError("MSM 矩阵缺少 from_state 列。")
        states = [int(value) for value in header[1:]]
        if not 2 <= len(states) <= 250 or len(set(states)) != len(states):
            raise ValidationError("MSM 状态编号缺失或重复。")
        data = list(rows)
    if len(data) != len(states) or any(
        len(row) != len(states)+1 or int(row[0]) != state for row, state in zip(data, states)
    ):
        raise ValidationError("MSM 矩阵行列的状态编号不一致。")
    p = np.asarray([row[1:] for row in data], dtype=float)
    pop = np.loadtxt(files["stationary"], delimiter=",", skiprows=1, ndmin=2)
    if (pop.shape != (len(states), 2) or pop[:, 0].tolist() != states or not np.isfinite(pop).all()
            or not np.isfinite(p).all() or np.any(p < 0) or np.any(pop[:, 1] <= 0)
            or not np.allclose(p.sum(axis=1), 1) or not np.isclose(pop[:, 1].sum(), 1)
            or not np.allclose(pop[:, 1] @ p, pop[:, 1], atol=1e-10, rtol=1e-7)):
        raise ValidationError("MSM 转移概率与平稳分布不一致。")
    return states, p, pop[:, 1]


def _set_indices(values, states):
    if not values or any(type(i) is not int or i not in states for i in values) or len(set(values)) != len(values):
        raise ValidationError("起点和终点集合须提供不重复的已有状态整数编号。")
    return np.asarray([states.index(i) for i in values], dtype=int)


def _committor(p, end, interior):
    values = np.zeros(len(p))
    values[end] = 1.0
    if len(interior):
        xx = p[np.ix_(interior, interior)]
        boundary = p[np.ix_(interior, end)].sum(axis=1)
        try:
            values[interior] = np.linalg.solve(np.eye(len(xx)) - xx, boundary)
        except np.linalg.LinAlgError as exc:
            raise ValidationError("内部状态中存在无法到达起点或终点的封闭分量。") from exc
    if (np.any(values < -1e-8) or np.any(values > 1 + 1e-8)
            or not np.allclose(values[interior], (p @ values)[interior], atol=1e-9)):
        raise ValidationError("到达概率没有得到有效的边界条件解。")
    return np.clip(values, 0, 1)


def run_tpt(_method, inputs, params, folder, _gmx, _command):
    if not params["msm_reviewed"]:
        raise ValidationError("请先核对所选 MSM 的时滞及马尔科夫近似。")
    bundle, files = read_bundle(inputs["msm"], DataType.KINETIC_MODEL)
    info = bundle["metadata"]
    lag = info.get("lag_ps")
    if (info.get("estimator") != "nonreversible_row_normalized_msm" or type(lag) not in (int, float)
            or not math.isfinite(lag) or lag <= 0 or not {"stationary", "transition_probabilities"} <= files.keys()):
        raise ValidationError("TPT 需要已登记的平稳 MSM 和明确的时滞。")
    states, p, pi = _load_model(files)
    a, b = (_set_indices(params[key], states) for key in ("source_states", "target_states"))
    if set(a) & set(b):
        raise ValidationError("起点与终点状态集必须互斥。")
    interior = np.asarray(sorted(set(range(len(states))) - set(a) - set(b)), dtype=int)
    q_plus = _committor(p, b, interior)
    reversed_p = p.T * pi[None, :] / pi[:, None]
    q_minus = _committor(reversed_p, a, interior)
    reactive = pi[:, None] * q_minus[:, None] * p * q_plus[None, :]
    np.fill_diagonal(reactive, 0)
    net = np.maximum(reactive - reactive.T, 0.0)
    flux = float(net[a, :].sum())
    if not math.isclose(flux, float(net[:, b].sum()), rel_tol=1e-7, abs_tol=1e-10):
        raise ValidationError("TPT 的源与汇净通量不守恒。")
    committors = folder / "committors.csv"
    edges = folder / "reactive-flux.csv"
    with committors.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["state", "stationary_probability", "forward_committor", "backward_committor", "reactive_probability"])
        writer.writerows(zip(states, pi, q_plus, q_minus, pi*q_plus*q_minus))
    with edges.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["from_state", "to_state", "gross_flux_per_lag", "net_flux_per_lag"])
        writer.writerows((states[i], states[j], reactive[i, j], net[i, j]) for i, j in zip(*np.nonzero(reactive)))
    return {"committors": committors, "flux": edges}, {
        "estimator": "discrete_stationary_tpt", "lag_ps": lag,
        "reactive_flux_per_lag": flux, "reactive_flux_per_ps": flux/lag,
        "interpretation": "Flux and committors are conditional on the fitted MSM, lag, and state partition.",
    }
