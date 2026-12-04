"""Adjacent replica overlap from native GROMACS energies."""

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


def run_hamiltonian_overlap(_method, inputs, params, folder, _gmx, command):
    from workflow.research_fep import AXES, LambdaPath, lambda_path, parse_dhdl
    from workflow.research_methods import EXCHANGE_SOURCES

    begin, end = params["begin_ps"], params["end_ps"]
    if begin >= end:
        raise ValidationError("分析终点需要大于起点。")
    role, source = next(iter(inputs.items()))
    kind, method, _ = EXCHANGE_SOURCES[role]
    manifest, files = read_bundle(source, kind)
    meta = manifest["metadata"]
    if meta.get("method") != method:
        raise ValidationError("请选择带有外来状态能量的原生 H-REMD 或 REUS 结果。")
    temperature = meta.get("temperature_K")
    if type(temperature) not in (int, float) or not math.isfinite(temperature) or temperature <= 0:
        raise ValidationError("交换清单缺少已验证的共同采样温度。")
    if method == "h_remd":
        axes = meta.get("lambda_axes")
        labels = meta.get("lambda_states")
        if (not isinstance(labels, list) or not 2 <= len(labels) <= 64 or not isinstance(axes, list) or not axes
                or any(axis not in AXES for axis in axes) or len(set(axes)) != len(axes)):
            raise ValidationError("H-REMD 清单缺少可识别的 λ 状态表。")
        scalar = axes == ["fep"]
        if not scalar and any(not isinstance(value, list) or len(value) != len(axes) for value in labels):
            raise ValidationError("H-REMD 清单的 λ 分量数与声明不一致。")
        protocol = lambda_path({}, [dict(zip(axes, [value] if scalar else value)) for value in labels])
    else:
        labels = meta.get("centers_nm")
        if (meta.get("bias_model") != "linear_interpolation_of_two_harmonic_distances"
                or not isinstance(labels, list) or not 2 <= len(labels) <= 64
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in labels)
                or any(right <= left for left, right in zip(labels, labels[1:]))):
            raise ValidationError("REUS 清单缺少已验证的距离窗口和约束模型。")
        low, high = labels[0], labels[-1]
        protocol = LambdaPath(("restraint",), tuple(((center - low) / (high - low),) for center in labels))
    paths = [files.get(f"replica-{state:03d}/dhdl") for state in range(len(labels))]
    if any(path is None for path in paths) or len(set(paths)) != len(labels):
        raise ValidationError("每个哈密顿量槽需要独立的原生 DHDL 序列。")

    def neighboring_samples(state):
        command.runner.raise_if_cancelled()
        return np.asarray([(time, *energy[max(0, state-1):state+2]) for time, _, energy in
                           parse_dhdl(paths[state], protocol, state, temperature) if begin <= time <= end])

    trace = folder / "neighbor-energy-gaps.csv"
    histogram = folder / "gap-histograms.csv"
    overlap = folder / "adjacent-overlap.csv"
    evidence = []
    with trace.open("w", newline="", encoding="ascii") as series, histogram.open("w", newline="", encoding="ascii") as hist:
        time_rows, hist_rows = csv.writer(series), csv.writer(hist)
        time_rows.writerow(["slot_low", "slot_high", "sampled_slot", "time_ps", "u_high_minus_u_low_kT"])
        hist_rows.writerow(["slot_low", "slot_high", "sampled_slot", "lower_kT", "upper_kT", "samples", "probability_mass"])
        lower = neighboring_samples(0)
        for i in range(len(labels) - 1):
            upper = neighboring_samples(i + 1)
            if min(len(lower), len(upper)) < 2:
                raise ValidationError(f"相邻槽 {i}、{i + 1} 在所选时间内各需至少两条外来能量样本。")
            left, right = np.diff(lower[:, -2:], axis=1).ravel(), upper[:, 2] - upper[:, 1]
            edges = np.histogram_bin_edges([min(left.min(), right.min()), max(left.max(), right.max())], bins=params["bins"])
            masses = []
            for slot, times, values in ((i, lower[:, 0], left), (i+1, upper[:, 0], right)):
                counts = np.histogram(values, bins=edges)[0]
                mass = counts / len(values)
                masses.append(mass)
                time_rows.writerows((i, i+1, slot, time, value) for time, value in zip(times, values))
                hist_rows.writerows((i, i+1, slot, lo, hi, count, p) for lo, hi, count, p
                                     in zip(edges, edges[1:], counts, mass))
            evidence.append({"slot_low": i, "slot_high": i+1, "label_low": labels[i], "label_high": labels[i+1],
                             "samples_low": len(left), "samples_high": len(right),
                             "mean_low_kT": float(left.mean()), "mean_high_kT": float(right.mean()),
                             "histogram_overlap": min(1., float(np.minimum(*masses).sum()))})
            lower = upper
    with overlap.open("w", newline="", encoding="utf-8") as handle:
        rows = csv.DictWriter(handle, fieldnames=list(evidence[0]))
        rows.writeheader()
        rows.writerows(evidence)
    return {"energy_gaps": trace, "histogram": histogram, "adjacent_overlap": overlap}, {
        "source_sha256": hash_file_sha256(source), "source_method": method, "temperature_K": temperature,
        "gap_unit": "kT", "adjacent_pairs": evidence,
        "interpretation": "Common-sign reduced energy gap histograms depend on sampling, time range and binning.",
    }
