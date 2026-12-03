"""Adjacent temperature-slot potential-energy overlap from native EDR files."""

import csv
import math

import numpy as np

from .provenance import hash_file_sha256
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import read_bundle


def run_exchange_energy(_method, inputs, params, folder, gmx, command):
    source = inputs["temperature"]
    manifest, files = read_bundle(source, DataType.REPLICA_EXCHANGE)
    metadata = manifest["metadata"]
    temperatures = metadata.get("temperatures_K")
    if (metadata.get("method") != "t_remd" or not isinstance(temperatures, list)
            or not 2 <= len(temperatures) <= 64
            or any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in temperatures)
            or any(a >= b for a, b in zip(temperatures, temperatures[1:]))):
        raise ValidationError("能量重叠需要已登记温度梯度的原生 T-REMD 结果。")
    begin, end = params["begin_ps"], params["end_ps"]
    if begin >= end:
        raise ValidationError("分析终点需要大于起点。")
    edrs = [files.get(f"replica-{slot:03d}/energy") for slot in range(len(temperatures))]
    if None in edrs or len(set(edrs)) != len(edrs):
        raise ValidationError("每个温度槽需要一个独立的原生 EDR。")

    outputs, series = {}, []
    for slot, edr in enumerate(edrs):
        role = f"potential-{slot:03d}"
        path = folder / f"{role}.xvg"
        command([gmx, "energy", "-f", str(edr), "-o", str(path), "-xvg", "none", "-dp"],
                stdin="Potential\n0\n", required_inputs=[edr], expected_outputs=[path])
        try:
            values = np.loadtxt(path, ndmin=2)
        except ValueError as exc:
            raise ValidationError(f"温度槽 {slot} 的势能输出无法读取。") from exc
        if values.shape[1] != 2 or not np.isfinite(values).all() or np.any(np.diff(values[:, 0]) <= 0):
            raise ValidationError(f"温度槽 {slot} 的势能需要两列有限数据和严格递增的时间。")
        time, potential = values.T
        selected = potential[(time >= begin) & (time <= end)]
        if len(selected) < 2:
            raise ValidationError(f"温度槽 {slot} 在所选时间内少于两条势能记录。")
        series.append(selected)
        outputs[role] = path

    low = min(values.min() for values in series)
    high = max(values.max() for values in series)
    edges = np.histogram_bin_edges([low, high], bins=params["bins"])
    counts = [np.histogram(values, bins=edges)[0] for values in series]
    mass = [number / len(values) for number, values in zip(counts, series)]
    adjacent = [min(1.0, float(np.minimum(a, b).sum())) for a, b in zip(mass, mass[1:])]

    histogram = folder / "potential-distributions.csv"
    overlap = folder / "adjacent-overlap.csv"
    with histogram.open("w", newline="", encoding="utf-8") as handle:
        rows = csv.writer(handle)
        rows.writerow(["slot", "temperature_K", "lower_kj_mol", "upper_kj_mol", "samples", "probability_mass"])
        for slot, temperature in enumerate(temperatures):
            rows.writerows((slot, temperature, left, right, count, probability) for left, right, count, probability
                           in zip(edges, edges[1:], counts[slot], mass[slot]))
    with overlap.open("w", newline="", encoding="utf-8") as handle:
        rows = csv.writer(handle)
        rows.writerow(["slot_low", "slot_high", "temperature_low_K", "temperature_high_K", "potential_overlap"])
        rows.writerows((i, i + 1, temperatures[i], temperatures[i + 1], value) for i, value in enumerate(adjacent))
    outputs.update(histogram=histogram, adjacent_overlap=overlap)
    return outputs, {"source_sha256": hash_file_sha256(source), "temperatures_K": temperatures,
                     "samples_by_slot": [len(values) for values in series], "adjacent_overlap": adjacent,
                     "interpretation": "Finite-sample potential-energy histogram overlap. It depends on binning and time range."}
