"""WHAM estimation with a separate, analysis-only PMF renderer."""

from __future__ import annotations

import csv
import hashlib
import math
import re
from pathlib import Path
from shutil import copyfile

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_pulling import numeric_xvg
from workflow.research_tasks import read_bundle


def inspect_umbrella_dump(dump: str, temperature: float) -> tuple[float, float, tuple]:
    """Check the supported native single-distance, zero-rate harmonic model."""
    settings = dump.partition("header:")[0]

    def field(key):
        lines = re.findall(rf"(?im)^\s*{re.escape(key)}\s*=\s*(\S.*?)\s*$", settings)
        if len(lines) != 1:
            raise ValidationError(f"无法从 TPR 唯一确认 {key}。")
        return lines[0].casefold()

    checks = {"pull": "true", "pull-ncoords": "1", "type": "umbrella", "geometry": "distance",
              "rate": "0", "start": "false", "pull-print-com": "false",
              "pull-print-ref-value": "false", "pull-print-components": "false",
              "pull-xout-average": "false", "awh": "false", "free-energy": "no", "rotation": "false"}
    if any(field(key) != value for key, value in checks.items()):
        raise ValidationError("WHAM 需要静态、独立、单距离谐和窗口及标准 pullx 输出。")
    dims = re.findall(r"(?m)^\s*dim\[(\d+)\]\s*=\s*(\d+)\s*$", settings)
    if dims != [("0", "1"), ("1", "1"), ("2", "1")]:
        raise ValidationError("当前 WHAM 仅支持三维质心距离。")
    if field("integrator") not in {"sd", "bd"} and field("tcoupl") not in {
        "v-rescale", "nose-hoover", "andersen", "andersen-massive",
    }:
        raise ValidationError("TPR 没有支持的恒温采样方式。")
    refs = re.findall(r"(?m)^\s*ref-t:\s*([^\r\n]+)$", settings)
    annealing = re.findall(r"(?m)^\s*annealing:\s*([^\r\n]+)$", settings)
    if len(refs) != 1 or len(annealing) != 1 or set(annealing[0].casefold().split()) != {"no"}:
        raise ValidationError("无法确认恒温窗口的参考温度，或窗口启用了退火。")
    temps = [float(value) for value in refs[0].split()]
    if not temps or any(not math.isclose(temp, temperature, abs_tol=0.01, rel_tol=0) for temp in temps):
        raise ValidationError("WHAM 温度必须与所有窗口 TPR 的恒温设置一致。")
    center, force, force_b = (float(field(key)) for key in ("init", "k", "kB"))
    if not all(math.isfinite(value) for value in (center, force, force_b)) or center < 0 or force <= 0 or force != force_b:
        raise ValidationError("不支持的窗口中心或力常数。")
    groups = re.findall(r"(?ms)^\s*pull-group (\d+):\s*(.*?)(?=^\s*pull-(?:group \d+:|ncoords\b))", settings)
    memberships = {index: " ".join(text.split()) for index, text in groups}
    pair = tuple(field(f"group[{i}]") for i in range(2))
    if len(set(pair)) != 2 or "0" in pair or not all(group in memberships for group in pair):
        raise ValidationError("无法确认两个窗口原子组的实际成员。")
    signature = tuple(memberships[group] for group in pair)
    ensemble = tuple(field(key) for key in ("integrator", "tcoupl", "pcoupl", "pbc", "dt",
                                                    "coulombtype", "coulomb-modifier", "rcoulomb",
                                                    "vdw-type", "vdw-modifier", "rvdw", "constraint-algorithm"))
    topology = re.search(r"(?ms)^topology:\s*\n(.*?)(?=^box \()", dump)
    if not topology:
        raise ValidationError("无法从 TPR 验证实际拓扑。")
    return center, force, (*signature, ensemble, hashlib.sha256(topology[1].encode()).hexdigest())


def histogram_overlaps(rows: list[tuple[float, ...]], windows: int) -> list[float]:
    if any(len(row) != windows + 1 or any(value < 0 for value in row[1:]) for row in rows):
        raise ValidationError("WHAM 直方图的窗口数或计数不匹配。")
    counts = tuple(zip(*(row[1:] for row in rows)))
    totals = tuple(math.fsum(column) for column in counts)
    if any(total <= 0 for total in totals):
        raise ValidationError("至少一个窗口在分析范围内没有样本。")
    return [
        math.fsum(min(x / left, y / right) for x, y in zip(a, b))
        for a, b, left, right in zip(counts, counts[1:], totals, totals[1:])
    ]


def inspect_windows(inputs, params, gmx, command):
    data, files = read_bundle(inputs["windows"], DataType.WINDOWS)
    metadata = data.get("metadata")
    if not isinstance(metadata, dict):
        raise ValidationError("请在窗口清单记录成对 TPR 与 pullx 的来源。")
    windows = metadata.get("windows")
    if not isinstance(windows, list) or len(windows) < 2:
        raise ValidationError("至少需要两个已配对的静态窗口。")
    if (metadata.get("method") not in {"umbrella", "umbrella_extend"}
            and metadata.get("paired_same_system_reviewed") is not True):
        raise ValidationError("外部窗口需要确认 TPR/pullx 逐一配对且使用同一体系和哈密顿量。")
    if params["end_ps"] <= params["begin_ps"]:
        raise ValidationError("分析终点必须晚于起点。")
    pairs = []
    signatures = set()
    for row in windows:
        try:
            tpr, pullx = files[row["tpr"]], files[row["pullx"]]
        except (KeyError, TypeError) as exc:
            raise ValidationError("窗口清单中的 TPR 与 pullx 引用无效。") from exc
        if tpr.suffix.lower() != ".tpr" or pullx.suffix.lower() != ".xvg":
            raise ValidationError("窗口需配对使用 TPR 和拉伸坐标 XVG。")
        raw = numeric_xvg(pullx, columns=2)
        if sum(params["begin_ps"] <= time <= params["end_ps"] for time, _ in raw) < 2:
            raise ValidationError(f"{pullx.name} 在指定时间范围内至少需要两个样本。")
        result = command([gmx, "dump", "-s", str(tpr)], required_inputs=[tpr], echo_output=False)
        center, force, signature = inspect_umbrella_dump(result.stdout, params["temperature_K"])
        signatures.add(signature)
        pairs.append((center, tpr, pullx, force, raw))
    pairs.sort(key=lambda entry: entry[0])
    if len(signatures) != 1 or len({row[0] for row in pairs}) != len(pairs):
        raise ValidationError("窗口中心必须唯一，并使用同一距离定义与热力学系综。")
    for role in (1, 2):
        if len({row[role] for row in pairs}) != len(pairs):
            raise ValidationError("每个窗口需要独立的 TPR 及拉伸序列。")
    return pairs


def stage_windows(pairs, folder):
    staged = []
    for i, (_, tpr, pullx, _, _) in enumerate(pairs, 1):
        # GROMACS parses list files as paths. Stage constant ASCII basenames
        # so spaces, Unicode or platform-specific quoting never change pairing.
        local_tpr = folder / f"window-{i:03d}.tpr"
        local_pullx = folder / f"window-{i:03d}-pullx.xvg"
        copyfile(tpr, local_tpr)
        copyfile(pullx, local_pullx)
        staged.append((local_tpr, local_pullx))
    return staged


def run_wham(_method, inputs, params, folder: Path, gmx: str, command):
    pairs = inspect_windows(inputs, params, gmx, command)
    staged = stage_windows(pairs, folder)
    tpr_list, pullx_list = folder / "tpr-files.dat", folder / "pullx-files.dat"
    tpr_list.write_text("".join(tpr.name + "\n" for tpr, _ in staged), encoding="ascii")
    pullx_list.write_text("".join(pullx.name + "\n" for _, pullx in staged), encoding="ascii")
    profile, hist = folder / "pmf.xvg", folder / "histogram.xvg"
    args = [gmx, "wham", "-it", tpr_list.name, "-ix", pullx_list.name, "-o", profile.name, "-hist", hist.name,
            "-unit", "kJ", "-temp", str(params["temperature_K"]), "-bins", str(params["bins"]),
            "-b", str(params["begin_ps"]), "-e", str(params["end_ps"])]
    command(args + ["-histonly"], required_inputs=[tpr_list, pullx_list, *(file for pair in staged for file in pair)],
            expected_outputs=[hist])
    overlaps = histogram_overlaps(numeric_xvg(hist, columns=len(pairs) + 1), len(pairs))
    if min(overlaps) < params["min_overlap"]:
        raise ValidationError(f"相邻窗口重叠不足（最小 {min(overlaps):.3g}）。请补充重叠区的窗口或采样。")
    output = {"pmf": profile, "histogram": hist, "tpr_list": tpr_list, "pullx_list": pullx_list}
    if params["autocorrelation"]:
        output["autocorrelation"] = folder / "iact.xvg"
        args.extend(["-ac", "-oiact", output["autocorrelation"].name])
    if params["bootstrap"]:
        output["bootstrap"] = folder / "bootstrap.xvg"
        output["bootstrap_profiles"] = folder / "bootstrap-profiles.xvg"
        args.extend(["-nBootstrap", str(params["bootstrap"]), "-bs-seed", str(params["seed"]),
                     "-bs-method", "b-hist", "-bsres", output["bootstrap"].name,
                     "-bsprof", output["bootstrap_profiles"].name])
    command(args, required_inputs=[tpr_list, pullx_list], expected_outputs=list(output.values()))
    points = numeric_xvg(profile, columns=2)
    output["csv"] = folder / "pmf.csv"
    with output["csv"].open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["distance_nm", "pmf_kj_mol"])
        writer.writerows(points)
    output.update({f"source-{i}/tpr": tpr for i, (tpr, _) in enumerate(staged, 1)})
    output.update({f"source-{i}/pullx": pullx for i, (_, pullx) in enumerate(staged, 1)})
    return output, {"estimator": "gmx_wham", "units": {"coordinate": "nm", "pmf": "kJ/mol"},
                    "quantity": "relative_pmf", "window_centers_nm": [row[0] for row in pairs],
                    "adjacent_histogram_overlap": overlaps,
                    "interpretation": "Relative one-dimensional PMF; no standard-state or geometric correction applied."}


def run_pmf_plot(_method, inputs, params, folder: Path, _gmx, _command):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import is_color_like
    from matplotlib.figure import Figure

    bundle, files = read_bundle(inputs["pmf"], DataType.PMF)
    metadata = bundle.get("metadata", {})
    estimator = metadata.get("estimator")
    if estimator not in {"gmx_wham", "umbrella_mbar", "gmx_awh", "reus_mbar", "path_umbrella_mbar"} or metadata.get("quantity") != "relative_pmf":
        raise ValidationError("PMF 绘图需要明确的 WHAM、MBAR 或 AWH 重构来源。")
    if not is_color_like(params["color"]):
        raise ValidationError("曲线颜色需要有效的 Matplotlib 颜色值。")
    points = numeric_xvg(files["pmf"], columns=2)
    figure = Figure(figsize=(7, 4.5), layout="constrained")
    FigureCanvasAgg(figure)
    axis = figure.subplots()
    axis.plot(*zip(*points), color=params["color"])
    coordinate = "Path progress s (dimensionless)" if estimator == "path_umbrella_mbar" else "Distance (nm)"
    axis.set(xlabel=coordinate, ylabel="Relative PMF (kJ/mol)", title=params["title"])
    outputs = {ext: folder / f"pmf.{ext}" for ext in ("png", "svg", "pdf")}
    for path in outputs.values():
        figure.savefig(path, dpi=params["dpi"])
    return outputs, {"source_estimator": estimator, "points": len(points)}
