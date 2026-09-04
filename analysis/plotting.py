"""XVG parsing and publication-quality, traceable plotting.

Every figure is written as editable SVG, PDF, 600-dpi TIFF and 300-dpi PNG.
The raw XVG is never modified; numerical CSV export is handled by
:mod:`analysis.standalone`.
"""

from __future__ import annotations

import json
import math
import re
import statistics
from pathlib import Path
from typing import Any

import numpy as np


# Restrained, colour-blind-safe family aligned with the nature-figure contract.
# Red/green are not the default categorical pair; they remain available for
# explicit negative/positive semantics.
COLORBLIND = ("#0F4D92", "#42949E", "#9A4D8E", "#767676", "#3775BA", "#B64342")


def split_nonmonotonic_x(
    x: object,
    *series: object,
) -> tuple[tuple[np.ndarray, ...], ...]:
    """Split source arrays before every reset or repeated x coordinate.

    Source order and values are preserved exactly: no sorting, interpolation,
    averaging, smoothing, or synthetic boundary point is permitted here.
    """

    arrays = tuple(np.asarray(values) for values in (x, *series))
    if not arrays or any(array.ndim != 1 for array in arrays):
        raise ValueError("x and every series must be one-dimensional")
    if any(array.shape != arrays[0].shape for array in arrays[1:]):
        raise ValueError("x and every series must have identical lengths")
    if arrays[0].size == 0:
        return ()
    boundaries = np.flatnonzero(arrays[0][1:] <= arrays[0][:-1]) + 1
    starts = (0, *(int(value) for value in boundaries))
    ends = (*(int(value) for value in boundaries), int(arrays[0].size))
    return tuple(
        tuple(array[start:end] for array in arrays)
        for start, end in zip(starts, ends)
    )


def read_xvg(path: Path) -> dict[str, Any]:
    """Read numeric XVG data and common metadata."""
    rows: list[list[float]] = []
    legends: dict[int, str] = {}
    xlabel, ylabel, title = "Time (ps)", "Value", path.stem
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("@"):
            legend = re.search(r"s(\d+)\s+legend\s+\"([^\"]+)\"", stripped)
            if legend:
                legends[int(legend.group(1))] = legend.group(2)
            for key, target in (("xaxis  label", "x"), ("yaxis  label", "y"), ("title", "title")):
                if key in stripped:
                    match = re.search(r'"([^\"]+)"', stripped)
                    if match:
                        if target == "x": xlabel = match.group(1)
                        elif target == "y": ylabel = match.group(1)
                        else: title = match.group(1)
            continue
        if stripped.startswith(("#", "&")):
            continue
        try:
            rows.append([float(item) for item in stripped.split()])
        except ValueError:
            continue
    if not rows:
        raise ValueError(f"No numeric data in {path}")
    width = max(len(row) for row in rows)
    columns = [[row[index] if index < len(row) else math.nan for row in rows] for index in range(width)]
    return {"columns": columns, "legends": legends, "xlabel": xlabel, "ylabel": ylabel, "title": title}


def _publication_style() -> None:
    """Apply a compact Nature-like style without requiring an extra package."""
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    selected_font = "DejaVu Sans"
    for family in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Arial Unicode MS"):
        try:
            font_manager.findfont(family, fallback_to_default=False)
        except ValueError:
            continue
        selected_font = family
        break

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": [
            selected_font, "Arial", "DejaVu Sans", "Liberation Sans",
        ],
        "font.size": 7,
        "axes.titlesize": 7,
        "axes.labelsize": 7,
        "axes.linewidth": 0.8,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "xtick.labelsize": 6,
        "ytick.labelsize": 6,
        "legend.fontsize": 6,
        "legend.frameon": False,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "savefig.bbox": "tight",
        "savefig.facecolor": "white",
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
    })


def _time_axis(values: list[float], label: str) -> tuple[list[float], str]:
    """Show GROMACS picosecond axes in nanoseconds while preserving raw XVG data."""
    if re.search(r"\bps\b|picosecond", label, re.IGNORECASE):
        return [value / 1000.0 for value in values], re.sub(
            r"\bps\b|picoseconds?", "ns", label, flags=re.IGNORECASE
        )
    return values, label


def _moving_average(values: list[float]) -> tuple[list[float], list[float]]:
    """Return centered moving-average x offsets and values for sufficiently long data."""
    import numpy as np

    array = np.asarray(values, dtype=float)
    finite = np.isfinite(array)
    if array.size < 15 or finite.sum() < 15:
        return [], []
    if not finite.all():
        replacement = float(np.nanmedian(array[finite]))
        array = np.where(finite, array, replacement)
    window = max(5, min(101, (array.size // 30) | 1))
    kernel = np.ones(window, dtype=float) / window
    smooth = np.convolve(array, kernel, mode="valid")
    offset = list(range(window // 2, window // 2 + smooth.size))
    return [int(item) for item in offset], [float(item) for item in smooth]


def _save_figure(fig: Any, output_base: Path) -> list[Path]:
    output_base.parent.mkdir(parents=True, exist_ok=True)
    outputs = [
        output_base.with_suffix(".svg"),
        output_base.with_suffix(".pdf"),
        output_base.with_suffix(".tiff"),
        output_base.with_suffix(".png"),
    ]
    fig.savefig(outputs[0])
    fig.savefig(outputs[1])
    fig.savefig(outputs[2], dpi=600, pil_kwargs={"compression": "tiff_lzw"})
    fig.savefig(outputs[3], dpi=300)
    return outputs


def derive_figure_insight(path: Path) -> dict[str, Any]:
    """Derive descriptive, non-causal statistics for one XVG figure."""
    data = read_xvg(path)
    x = [value for value in data["columns"][0] if math.isfinite(value)]
    series: list[dict[str, Any]] = []
    for index, values in enumerate(data["columns"][1:]):
        pairs = [
            (float(x_value), float(y_value))
            for x_value, y_value in zip(data["columns"][0], values)
            if math.isfinite(x_value) and math.isfinite(y_value)
        ]
        if not pairs:
            continue
        x_values = [item[0] for item in pairs]
        y_values = [item[1] for item in pairs]
        mean = statistics.fmean(y_values)
        sd = statistics.stdev(y_values) if len(y_values) > 1 else 0.0
        x_mean = statistics.fmean(x_values)
        denominator = sum((value - x_mean) ** 2 for value in x_values)
        slope = (
            sum(
                (x_value - x_mean) * (y_value - mean)
                for x_value, y_value in pairs
            ) / denominator
            if denominator > 0
            else 0.0
        )
        span_change = slope * (max(x_values) - min(x_values))
        threshold = max(abs(sd) * 0.25, abs(mean) * 0.01, 1e-12)
        trend = (
            "increasing" if span_change > threshold
            else "decreasing" if span_change < -threshold
            else "flat"
        )
        series.append({
            "name": data["legends"].get(index, f"Series {index + 1}"),
            "n": len(y_values),
            "mean": mean,
            "median": statistics.median(y_values),
            "standard_deviation": sd,
            "minimum": min(y_values),
            "maximum": max(y_values),
            "first": y_values[0],
            "last": y_values[-1],
            "linear_slope_per_x_unit": slope,
            "fitted_change_across_range": span_change,
            "trend": trend,
        })
    if not series:
        raise ValueError(f"No finite Y series in {path}")

    primary = series[0]
    trend_zh = {
        "increasing": "随横轴总体上升",
        "decreasing": "随横轴总体下降",
        "flat": "整体趋势较平缓",
    }[primary["trend"]]
    stem = str(path).casefold()
    if "rmsf" in stem:
        interpretation = (
            f"最高波动值为 {primary['maximum']:.4g}；"
            "高峰提示相对灵活区域，需结合残基编号和重复模拟判断。"
        )
    elif "rmsd" in stem:
        interpretation = (
            f"平均 RMSD 为 {primary['mean']:.4g}，标准差 "
            f"{primary['standard_deviation']:.4g}，{trend_zh}；"
            "这描述构象偏移，不能单独证明已收敛。"
        )
    elif "distance" in stem or "mindist" in stem:
        interpretation = (
            f"平均距离为 {primary['mean']:.4g}，最小值 "
            f"{primary['minimum']:.4g}，{trend_zh}；"
            "距离变化仅表征几何接近程度，不等同于结合自由能。"
        )
    elif "contact" in stem or "hbond" in stem:
        interpretation = (
            f"平均计数为 {primary['mean']:.4g}，范围 "
            f"{primary['minimum']:.4g}–{primary['maximum']:.4g}，{trend_zh}；"
            "计数受选择组和阈值定义影响。"
        )
    else:
        interpretation = (
            f"均值 {primary['mean']:.4g} ± "
            f"{primary['standard_deviation']:.4g}（SD，n={primary['n']}），"
            f"{trend_zh}；该结论为描述性统计，不作因果推断。"
        )
    return {
        "schema_version": 1,
        "source": str(path),
        "title": data["title"],
        "x_label": data["xlabel"],
        "y_label": data["ylabel"],
        "x_points": len(x),
        "series": series,
        "key_result": interpretation,
        "interpretation_scope": (
            "Descriptive analysis of the plotted XVG series; convergence, "
            "causality and binding affinity require independent evidence."
        ),
        "statistics_definition": {
            "n_definition": "finite trajectory frames in the plotted series",
            "biological_replicates": 1,
            "technical_replicates": 0,
            "center_statistic": "arithmetic mean and median",
            "spread_interval": "sample standard deviation and observed range",
            "test": "not performed",
            "multiple_comparison_correction": "not applicable",
            "p_value_display": "not applicable",
            "source_data_file": str(path),
        },
    }


def write_figure_insight(
    source: Path,
    output_base: Path,
    *,
    insight: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Write same-name JSON and Markdown interpretation sidecars."""
    payload = insight or derive_figure_insight(source)
    json_path = output_base.with_suffix(".analysis.json")
    markdown_path = output_base.with_suffix(".analysis.md")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    rows = [
        f"# {payload.get('title') or output_base.name}：结果解读",
        "",
        f"- 原始数据：`{payload.get('source', source)}`",
        f"- 横轴：{payload.get('x_label', '')}",
        f"- 纵轴：{payload.get('y_label', '')}",
        f"- 关键结果：{payload.get('key_result', '')}",
        "- n 定义：图中该序列的有限数值轨迹帧",
        "- 重复：当前文件按 1 条轨迹描述；未把逐帧点当作独立生物学重复",
        "- 统计检验：未执行；多重比较校正和 p 值不适用",
        "",
        "## 描述性统计",
        "",
        "| 序列 | n | 均值 | SD | 中位数 | 最小值 | 最大值 | 趋势 |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for item in payload.get("series", []):
        rows.append(
            f"| {item['name']} | {item['n']} | {item['mean']:.6g} | "
            f"{item['standard_deviation']:.6g} | {item['median']:.6g} | "
            f"{item['minimum']:.6g} | {item['maximum']:.6g} | "
            f"{item['trend']} |"
        )
    rows.extend([
        "",
        "> 说明：以上为图中数据的描述性分析。不能仅凭单张曲线断言体系收敛、"
        "因果机制或绝对结合强度；应结合重复模拟、误差估计及其他结构指标。",
        "",
    ])
    markdown_path.write_text("\n".join(rows), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(markdown_path)}


def plot_xvg(path: Path, output_base: Path, *, title: str | None = None) -> list[Path]:
    """Save an XVG curve with visible key statistics and traceable sidecars."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    _publication_style()
    data = read_xvg(path)
    insight = derive_figure_insight(path)
    columns = data["columns"]
    x_values, xlabel = _time_axis(columns[0], data["xlabel"])
    is_rmsd = (
        "rmsd" in {part.casefold() for part in path.parts}
        or "rmsd" in path.stem.casefold()
        or "rmsd" in data["ylabel"].casefold()
    )
    fig, ax = plt.subplots(figsize=(7.2047, 4.65), constrained_layout=True)
    for index, values in enumerate(columns[1:]):
        label = (
            "RMSD (nm)" if is_rmsd and len(columns) == 2
            else data["legends"].get(index, f"Series {index + 1}")
            if len(columns) > 2 else None
        )
        color = COLORBLIND[index % len(COLORBLIND)]
        segments = split_nonmonotonic_x(x_values, values)
        for segment_index, (segment_x, segment_y) in enumerate(segments):
            ax.plot(
                segment_x,
                segment_y,
                linewidth=1.05,
                alpha=0.72,
                color=color,
                label=label if segment_index == 0 else None,
            )
        if not is_rmsd:
            finite = np.asarray(values, dtype=float)
            finite = finite[np.isfinite(finite)]
            if finite.size:
                mean_label = f"{label} mean" if label else "Mean"
                ax.axhline(float(finite.mean()), color=color, linewidth=0.85, linestyle="--",
                           alpha=0.85, label=mean_label if len(columns) <= 3 else None)
            indices, smooth = _moving_average(values)
            if smooth and len(segments) == 1:
                smooth_x = [x_values[item] for item in indices if item < len(x_values)]
                smooth = smooth[:len(smooth_x)]
                ax.plot(smooth_x, smooth, linewidth=1.65, color=color,
                        label=f"{label or 'Series'} moving average")
    if is_rmsd:
        ax.set_xlabel("Time (ns)")
        ax.set_ylabel("RMSD (nm)")
        ax.set_title("RMSD")
        ax.legend(loc="upper left", frameon=False, fontsize=6)
    else:
        ax.set_xlabel(xlabel)
        ax.set_ylabel(data["ylabel"])
        ax.set_title(title or data["title"])
        primary = insight["series"][0]
        ax.text(
            0.99,
            0.02,
            "Key result\n"
            f"n={primary['n']}; mean ± SD = "
            f"{primary['mean']:.3g} ± {primary['standard_deviation']:.3g}\n"
            f"descriptive trend: {primary['trend']}",
            transform=ax.transAxes,
            ha="right",
            va="bottom",
            fontsize=6,
            color="#263238",
            bbox={
                "boxstyle": "round,pad=0.3",
                "facecolor": "white",
                "edgecolor": "#B0BEC5",
                "alpha": 0.9,
                "linewidth": 0.6,
            },
        )
        ax.legend(frameon=False, fontsize=6)
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    write_figure_insight(path, output_base, insight=insight)
    return outputs


def plot_distribution(path: Path, output_base: Path, *, title: str | None = None) -> list[Path]:
    """Render probability-density histograms for each numeric XVG series."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    _publication_style()
    data = read_xvg(path)
    columns = data["columns"]
    fig, ax = plt.subplots(figsize=(7.2047, 4.65), constrained_layout=True)
    rendered = 0
    for index, values in enumerate(columns[1:]):
        array = np.asarray(values, dtype=float)
        array = array[np.isfinite(array)]
        if array.size < 3:
            continue
        bins = max(8, min(50, int(round(array.size ** 0.5))))
        label = data["legends"].get(index, f"Series {index + 1}") if len(columns) > 2 else None
        ax.hist(
            array, bins=bins, density=True, histtype="stepfilled", alpha=0.28,
            linewidth=1.2, edgecolor=COLORBLIND[index % len(COLORBLIND)],
            color=COLORBLIND[index % len(COLORBLIND)], label=label,
        )
        ax.axvline(float(np.mean(array)), color=COLORBLIND[index % len(COLORBLIND)],
                   linestyle="--", linewidth=1.0)
        rendered += 1
    if not rendered:
        plt.close(fig)
        return []
    ax.set_xlabel(data["ylabel"])
    ax.set_ylabel("Probability density")
    ax.set_title(title or f"{data['title']} distribution")
    if len(columns) > 2:
        ax.legend(frameon=False)
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    return outputs


def plot_pca_projection(path: Path, output_base: Path) -> list[Path]:
    """Plot PC1/PC2 as a time-coloured projection instead of a misleading line."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    _publication_style()
    data = read_xvg(path)
    if len(data["columns"]) < 3:
        raise ValueError("PCA projection requires time, PC1 and PC2 columns")
    time, pc1, pc2 = (np.asarray(column, dtype=float) for column in data["columns"][:3])
    time_ns = time / 1000.0 if re.search(r"\bps\b", data["xlabel"], re.IGNORECASE) else time
    fig, ax = plt.subplots(figsize=(7.2047, 4.65), constrained_layout=True)
    points = ax.scatter(pc1, pc2, c=time_ns, s=10, alpha=0.72, cmap="viridis",
                        edgecolors="none", rasterized=True)
    ax.set_xlabel("PC1 projection")
    ax.set_ylabel("PC2 projection")
    ax.set_title("Conformational space sampled along PC1 and PC2")
    fig.colorbar(points, ax=ax).set_label("Simulation time (ns)")
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    return outputs


def free_energy_landscape(pc_xvg: Path, output_base: Path, temperature_K: float) -> list[Path]:
    """Estimate a relative probability free-energy surface on PC1/PC2."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    _publication_style()
    data = read_xvg(pc_xvg)
    if len(data["columns"]) < 3:
        raise ValueError("PC projection requires time, PC1 and PC2 columns")
    x, y = np.asarray(data["columns"][1]), np.asarray(data["columns"][2])
    hist, xedges, yedges = np.histogram2d(x, y, bins=60, density=True)
    positive = hist[hist > 0]
    if not positive.size:
        raise ValueError("PC histogram contains no populated bins")
    probability = np.where(hist > 0, hist, positive.min() * 0.1)
    gas_constant_kj = 0.008314462618
    free_energy = -gas_constant_kj * float(temperature_K) * np.log(probability / probability.max())
    fig, ax = plt.subplots(figsize=(7.2047, 4.65), constrained_layout=True)
    mesh = ax.pcolormesh(xedges, yedges, free_energy.T, shading="auto", cmap="viridis")
    ax.set_xlabel("PC1 projection")
    ax.set_ylabel("PC2 projection")
    ax.set_title("Relative conformational free-energy landscape")
    colorbar = fig.colorbar(mesh, ax=ax)
    colorbar.set_label(r"$\Delta G = -RT\ln P$ (kJ mol$^{-1}$)")
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    table = output_base.with_suffix(".npz")
    np.savez_compressed(table, free_energy=free_energy, xedges=xedges, yedges=yedges)
    return [*outputs, table]
