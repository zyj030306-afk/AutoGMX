"""Independent rendering for registered GROMACS replica-exchange results."""

from __future__ import annotations

import csv
import math

import numpy as np

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import read_bundle


_SOURCES = {"temperature": (DataType.REPLICA_EXCHANGE, "t_remd"),
            "hamiltonian": (DataType.LAMBDA_SAMPLING, "h_remd"),
            "umbrella": (DataType.REUS_RUN, "reus")}


def run_exchange_report(_method, inputs, params, folder, _gmx, _command):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    key, source = next(iter(inputs.items()))
    kind, method = _SOURCES[key]
    manifest, artifacts = read_bundle(source, kind)
    metadata = manifest["metadata"]
    if metadata.get("method") != method or "exchange_history" not in artifacts:
        raise ValidationError("此结果不包含所选方法的真实副本交换历史。")
    matrix = np.asarray(metadata.get("slot_transition_counts"))
    pairs = metadata.get("adjacent_exchange")
    if (not isinstance(pairs, list) or len(pairs) < 1 or matrix.shape != (len(pairs)+1,)*2
            or matrix.dtype.kind not in "iu" or np.any(matrix < 0) or np.any(matrix.sum(axis=1) <= 0)):
        raise ValidationError("副本转移计数或相邻交换信息无效。")
    count = len(matrix)
    traced = min(count, params["max_walkers"])
    traces = {i: ([], []) for i in range(traced)}
    with artifacts["exchange_history"].open(encoding="utf-8", newline="") as handle:
        for event in csv.DictReader(handle):
            try:
                time, walker, slot = float(event["time_ps"]), int(event["walker"]), int(event["slot"])
            except (KeyError, ValueError) as exc:
                raise ValidationError("副本轨迹行无效。") from exc
            if not math.isfinite(time) or not 0 <= slot < count or not 0 <= walker < count:
                raise ValidationError("副本轨迹包含无效的时间或状态编号。")
            if walker < traced:
                times, states = traces[walker]
                if times and time <= times[-1]:
                    raise ValidationError("追踪的副本时间需要严格递增。")
                times.append(time)
                states.append(slot)
    if any(not times for times, _ in traces.values()):
        raise ValidationError("副本历史缺少可绘制数据。")
    figure = Figure(figsize=(10, 7), layout="constrained")
    FigureCanvasAgg(figure)
    top, (left, right) = figure.subplots(2, 2)
    top[1].remove()
    top[0].set_subplotspec(top[0].get_subplotspec().get_gridspec()[0, :])
    for walker, (times, states) in traces.items():
        top[0].step(times, states, where="post", label=f"Walker {walker}")
    top[0].set(xlabel="Exchange time (ps)", ylabel="State slot", title=params["title"])
    if traced <= 12:
        top[0].legend(ncol=min(4, traced), fontsize="small")
    fraction = [row.get("acceptance_fraction") for row in pairs]
    if any(val is not None and (type(val) not in (int, float) or not 0 <= val <= 1) for val in fraction):
        raise ValidationError("相邻副本接受率不在 0–1 内。")
    tried = [i for i, value in enumerate(fraction) if value is not None]
    if not tried:
        raise ValidationError("没有可用于图表的相邻交换尝试。")
    left.bar(tried, [fraction[i] for i in tried], color="#175a77")
    left.set(xlabel="Lower slot of adjacent pair", ylabel="Acceptance fraction", ylim=(0, 1.05))
    colours = right.imshow(matrix / matrix.sum(axis=1)[:, None], vmin=0, vmax=1, cmap="Blues", aspect="auto")
    right.set(xlabel="Destination slot", ylabel="Source slot", title="Empirical slot transitions")
    figure.colorbar(colours, ax=right, fraction=0.055, pad=0.04)
    outputs = {ext: folder / f"exchange-report.{ext}" for ext in ("png","svg","pdf")}
    for file in outputs.values():
        figure.savefig(file, dpi=params["dpi"])
    return outputs, {"source_method": method, "tracked_walkers": traced, "slots": count,
                     "quantity": "replica_exchange_diagnostics",
                     "interpretation": "Exchange statistics measure mixing; the clock is unsuitable for physical kinetics."}
