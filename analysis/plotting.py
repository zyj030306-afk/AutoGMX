"""XVG parsing and publication-quality, traceable plotting.

Every figure is written as editable SVG, PDF, 600-dpi TIFF and 300-dpi PNG.
The raw XVG is never modified; numerical CSV export is handled by
:mod:`analysis.standalone`.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import copy
import json
import math
import os
import re
import statistics
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterator
import warnings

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


class ParsedXVGRegistry:
    """Cache parsed immutable file state and return independent consumer copies."""

    def __init__(self) -> None:
        self._entries: dict[tuple[object, ...], dict[str, Any]] = {}
        self.requests = 0
        self.actual_parses = 0
        self.cache_hits = 0

    def read(self, path: Path) -> dict[str, Any]:
        from workflow.file_identity import _stamp

        path = Path(path)
        self.requests += 1
        before = _stamp(path)
        cacheable = before[-1] is not None
        cached = self._entries.get(before) if cacheable else None
        if cached is not None:
            self.cache_hits += 1
            return copy.deepcopy(cached)
        parsed = read_xvg_text(
            path.read_text(encoding="utf-8", errors="replace"), source=path,
        )
        self.actual_parses += 1
        if _stamp(path) != before:
            raise OSError(f"XVG changed while parsing: {path}")
        if cacheable:
            self._entries[before] = copy.deepcopy(parsed)
        return parsed


_XVG_REGISTRY: ContextVar[ParsedXVGRegistry | None] = ContextVar(
    "autogmx_parsed_xvg_registry", default=None,
)


@contextmanager
def parsed_xvg_scope() -> Iterator[ParsedXVGRegistry]:
    registry = ParsedXVGRegistry()
    token = _XVG_REGISTRY.set(registry)
    try:
        yield registry
    finally:
        _XVG_REGISTRY.reset(token)


def current_xvg_registry() -> ParsedXVGRegistry | None:
    return _XVG_REGISTRY.get()


def read_xvg(path: Path) -> dict[str, Any]:
    """Read numeric XVG data and common metadata."""
    registry = current_xvg_registry()
    if registry is not None:
        return registry.read(path)
    return read_xvg_text(path.read_text(encoding="utf-8", errors="replace"), source=path)


def xvg_time_axis_label(label: str) -> bool:
    """Recognize a declared time axis, not a projection/index coordinate."""
    return bool(re.search(
        r"\btime\b|\b(?:fs|ps|ns|us|μs|µs|ms)\b"
        r"|\b(?:femto|pico|nano|micro|milli)seconds?\b|\bseconds\b"
        r"|\(\s*(?:s|second)\s*\)",
        label, re.IGNORECASE,
    ))


def _xvg_axis_diagnostics(
    diagnostics: dict[str, Any], columns: list[list[float]],
    *, semantics: str, source: str,
) -> None:
    diagnostics["x_axis_semantics"] = semantics
    diagnostics["axis_semantics_source"] = source
    diagnostics["duplicate_timestamps"] = []
    if semantics == "NON_TEMPORAL":
        diagnostics["time_axis_status"] = "NOT_APPLICABLE"
        return
    times = columns[0] if columns else []
    deltas = [b - a for a, b in zip(times, times[1:])]
    diagnostics["duplicate_timestamps"] = [
        times[index] for index, delta in enumerate(deltas) if delta == 0
    ]
    if not all(math.isfinite(value) for value in times):
        diagnostics["time_axis_status"] = "NONFINITE_TIME_AXIS"
    elif any(delta < 0 for delta in deltas):
        diagnostics["time_axis_status"] = "NON_MONOTONIC_TIME_AXIS"
    elif diagnostics["duplicate_timestamps"]:
        diagnostics["time_axis_status"] = "DUPLICATE_TIMESTAMPS"
    else:
        diagnostics["time_axis_status"] = "STRICTLY_INCREASING"


def pca_projection_data(data: dict[str, Any]) -> dict[str, Any]:
    """Apply the known PC-pair/time-PC-pair layout to an independent view.

    A missing two-column label does not establish simulation timestamps.
    Explicit time labels remain strict; three-column projections always
    validate column zero as time, even if the header is mislabeled.
    """
    view = copy.deepcopy(data)
    columns = view["columns"]
    diagnostics = view["diagnostics"]
    if len(columns) == 2 and diagnostics.get("axis_semantics_source") != "xaxis_label":
        _xvg_axis_diagnostics(
            diagnostics, columns, semantics="NON_TEMPORAL",
            source="pca_projection_columns",
        )
        view["xlabel"], view["ylabel"] = "PC1", "PC2"
    elif len(columns) >= 3:
        _xvg_axis_diagnostics(
            diagnostics, columns, semantics="TIME",
            source="pca_projection_columns",
        )
    return view


def read_xvg_text(text: str, *, source: Path) -> dict[str, Any]:
    """Parse already-read XVG content using the same numerical parser."""
    path = source
    rows: list[list[float]] = []
    diagnostics: dict[str, Any] = {
        "parsed_rows": 0,
        "rejected_rows": [],
        "rejected_row_count": 0,
        "expected_columns": None,
        "ragged_rows": [],
        "nonfinite_values": [],
        "time_axis_status": "UNKNOWN",
        "duplicate_timestamps": [],
    }
    legends: dict[int, str] = {}
    xlabel, ylabel, title = "Time (ps)", "Value", path.stem
    declared_xlabel = False
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("@"):
            legend = re.search(r"s(\d+)\s+legend\s+\"([^\"]+)\"", stripped)
            if legend:
                legends[int(legend.group(1))] = legend.group(2)
            match = re.match(r'@\s*(xaxis\s+label|yaxis\s+label|title)\s+"([^"]*)"', stripped)
            if match:
                key = match.group(1).split()[0]
                if key == "xaxis":
                    xlabel = match.group(2)
                    declared_xlabel = bool(xlabel.strip())
                elif key == "yaxis":
                    ylabel = match.group(2)
                else:
                    title = match.group(2)
            continue
        if stripped.startswith(("#", "&")):
            continue
        fields = stripped.split()
        try:
            parsed = [float(item) for item in fields]
        except ValueError:
            diagnostics["rejected_rows"].append({
                "line": line_number, "reason": "MALFORMED_XVG_ROW", "text": stripped,
            })
            continue
        expected = diagnostics["expected_columns"]
        if expected is None:
            diagnostics["expected_columns"] = len(parsed)
        elif len(parsed) != expected:
            diagnostics["ragged_rows"].append({
                "line": line_number, "expected_columns": expected,
                "actual_columns": len(parsed), "text": stripped,
            })
            diagnostics["rejected_rows"].append({
                "line": line_number, "reason": "RAGGED_XVG_COLUMNS", "text": stripped,
            })
            continue
        for index, value in enumerate(parsed):
            if not math.isfinite(value):
                diagnostics["nonfinite_values"].append({
                    "line": line_number, "column": index, "value": repr(value),
                })
        rows.append(parsed)
        diagnostics["parsed_rows"] += 1
    diagnostics["rejected_row_count"] = len(diagnostics["rejected_rows"])
    if not rows:
        raise ValueError(f"No numeric data in {path}")
    width = int(diagnostics["expected_columns"] or 0)
    columns = [[row[index] for row in rows] for index in range(width)]
    _xvg_axis_diagnostics(
        diagnostics, columns,
        semantics=("TIME" if xvg_time_axis_label(xlabel) else "NON_TEMPORAL")
        if declared_xlabel else "IMPLICIT_TIME",
        source="xaxis_label" if declared_xlabel else "legacy_unlabelled_default",
    )
    return {
        "columns": columns, "legends": legends, "xlabel": xlabel,
        "ylabel": ylabel, "title": title, "diagnostics": diagnostics,
    }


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


@contextmanager
def publication_style() -> Iterator[None]:
    """Apply the existing publication style without leaking global rcParams.

    The private ``_publication_style`` function intentionally keeps its legacy
    mutation semantics for existing callers.  New rendering code should use
    this context manager instead.
    """
    import matplotlib as mpl

    with mpl.rc_context():
        _publication_style()
        yield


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


def save_figure_formats(
    fig: Any,
    output_base: Path,
    *,
    before_save: Callable[[], None] | None = None,
    before_publish: Callable[[Path], None] | None = None,
    warning_messages: list[str] | None = None,
) -> list[Path]:
    """Save a figure in the public comparison format set.

    Unlike the legacy private helper, this additive wrapper isolates a TIFF
    encoder failure so PNG/SVG/PDF remain usable.  Each format is first
    written to a unique ordinary file in the destination directory, then
    atomically published with :func:`os.replace`.  This avoids opening a
    pre-existing final filename that could be a symlink or reparse point.
    ``before_save`` is invoked immediately before every format and lets
    long-running consumers implement their own cancellation exception without
    coupling this module to them.  ``before_publish`` can revalidate a
    consumer-specific safe directory chain immediately before publication.
    """
    output_base = Path(output_base)
    output_base.parent.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    formats = (
        (".png", {"dpi": 300}),
        (".svg", {}),
        (".pdf", {}),
        (".tiff", {"dpi": 600, "pil_kwargs": {"compression": "tiff_lzw"}}),
    )
    with publication_style():
        for suffix, options in formats:
            if before_save is not None:
                before_save()
            path = output_base.with_suffix(suffix)
            temporary: str | None = None
            try:
                if before_publish is not None:
                    before_publish(path.parent)
                with tempfile.NamedTemporaryFile(
                    dir=path.parent,
                    prefix=f".{path.stem}.",
                    suffix=f".tmp{suffix}",
                    delete=False,
                ) as handle:
                    temporary = handle.name
                temporary_path = Path(temporary)
                try:
                    fig.savefig(temporary_path, format=suffix.lstrip("."), **options)
                except Exception as exc:
                    if suffix != ".tiff":
                        raise
                    message = f"TIFF LZW output was omitted for {output_base.name}: {exc}"
                    if warning_messages is not None:
                        warning_messages.append(message)
                    warnings.warn(message, RuntimeWarning, stacklevel=2)
                    continue
                if before_save is not None:
                    before_save()
                if before_publish is not None:
                    before_publish(path.parent)
                os.replace(temporary_path, path)
                temporary = None
            finally:
                if temporary is not None:
                    try:
                        os.unlink(temporary)
                    except OSError:
                        pass
            saved.append(path)
    return saved


def derive_figure_insight(path: Path) -> dict[str, Any]:
    """Derive descriptive, non-causal statistics for one XVG figure."""
    data = read_xvg(path)
    if Path(path).name == 'pc1_pc2.xvg' and len(data['columns']) == 2:
        series = []
        for name, column in zip(('PC1', 'PC2'), data['columns']):
            values = [float(value) for value in column if math.isfinite(value)]
            if not values:
                raise ValueError(f'No finite {name} values in {path}')
            series.append({
                'name': name, 'n': len(values), 'mean': statistics.fmean(values),
                'median': statistics.median(values),
                'standard_deviation': statistics.stdev(values) if len(values) > 1 else 0.0,
                'minimum': min(values), 'maximum': max(values),
                'trend': 'not evaluated (no time column)',
            })
        return {
            'schema_version': 1, 'source': str(path), 'title': data['title'],
            'x_label': 'PC1', 'y_label': 'PC2', 'x_points': len(data['columns'][0]),
            'series': series,
            'key_result': 'PC1–PC2 构象空间投影；文件没有时间列，不据此判断时间趋势或收敛。',
            'interpretation_scope': 'Coordinate distributions only; no simulation time supplied.',
        }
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
        sd = statistics.stdev(y_values) if len(y_values) > 1 else None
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
        threshold = max(abs(sd or 0.0) * 0.25, abs(mean) * 0.01, 1e-12)
        trend = (
            "not_applicable" if len(y_values) == 1 else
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
    if any(item["n"] == 1 for item in series) and any(item["n"] > 1 for item in series):
        return {
            "schema_version": 1,
            "source": str(path), "title": data["title"],
            "x_label": data["xlabel"], "y_label": data["ylabel"],
            "x_points": len(x), "series": series,
            "temporal_semantics": "MIXED_SERIES_LENGTHS",
            "key_result": "各序列有效点数不同；单点序列只报告数值，不判断其时间趋势或波动。",
            "interpretation_scope": "Per-series sample counts differ; one-point series have no temporal statistics.",
        }
    if primary["n"] == 1:
        return {
            "schema_version": 1,
            "source": str(path), "title": data["title"],
            "x_label": data["xlabel"], "y_label": data["ylabel"],
            "x_points": len(x), "series": series,
            "temporal_semantics": "SNAPSHOT" if re.search(r"\btime\b|\bps\b|\bns\b", data["xlabel"], re.I) else "SINGLE_POINT",
            "key_result": f"单点结构描述值 {primary['first']:.4g}（n=1）；没有时间趋势或波动统计。",
            "interpretation_scope": "One observed value only; temporal statistics, trend and stability are not applicable.",
        }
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
    ]
    if payload.get("temporal_semantics") in {"SNAPSHOT", "SINGLE_POINT"}:
        rows.extend(["", "## 单点数值", "", "| 序列 | n | 数值 | 时间统计 |", "|---|---:|---:|---|"])
        for item in payload.get("series", []):
            rows.append(f"| {item['name']} | {item['n']} | {item['first']:.6g} | 不适用 |")
    else:
        rows.extend(["", "## 描述性统计", "", "| 序列 | n | 均值 | SD | 中位数 | 最小值 | 最大值 | 趋势 |", "|---|---:|---:|---:|---:|---:|---:|---|"])
        for item in payload.get("series", []):
            sd = item["standard_deviation"]
            sd_text = f"{sd:.6g}" if sd is not None else "不适用"
            rows.append(
                f"| {item['name']} | {item['n']} | {item['mean']:.6g} | "
                f"{sd_text} | {item['median']:.6g} | "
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


def render_series(ax: Any, x_values: list[float], values: list[float], *,
                  color: str, label: str | None = None) -> int:
    """Render only observed finite samples: none, marker, or line."""
    import numpy as np

    rendered = 0
    labelled = False
    for segment_x, segment_y in split_nonmonotonic_x(x_values, values):
        finite_mask = np.isfinite(segment_x) & np.isfinite(segment_y)
        starts = np.flatnonzero(finite_mask & ~np.r_[False, finite_mask[:-1]])
        ends = np.flatnonzero(finite_mask & ~np.r_[finite_mask[1:], False]) + 1
        for start, end in zip(starts, ends):
            valid_x, valid_y = segment_x[start:end], segment_y[start:end]
            rendered += int(valid_x.size)
            legend = label if not labelled else None
            labelled = True
            if valid_x.size == 1:
                ax.scatter(valid_x, valid_y, s=38, marker="o", color=color,
                           zorder=4, label=legend)
            else:
                ax.plot(valid_x, valid_y, linewidth=1.05, alpha=0.72,
                        color=color, label=legend)
    return rendered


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
    rendered_points = 0
    for index, values in enumerate(columns[1:]):
        label = (
            "RMSD (nm)" if is_rmsd and len(columns) == 2
            else data["legends"].get(index, f"Series {index + 1}")
            if len(columns) > 2 else None
        )
        color = COLORBLIND[index % len(COLORBLIND)]
        segments = split_nonmonotonic_x(x_values, values)
        rendered_points += render_series(ax, x_values, values, color=color, label=label)
        if not is_rmsd:
            finite = np.asarray(values, dtype=float)
            finite = finite[np.isfinite(finite)]
            if finite.size > 1:
                mean_label = f"{label} mean" if label else "Mean"
                ax.axhline(float(finite.mean()), color=color, linewidth=0.85, linestyle="--",
                           alpha=0.85, label=mean_label if len(columns) <= 3 else None)
            indices, smooth = _moving_average(values)
            if smooth and len(segments) == 1:
                smooth_x = [x_values[item] for item in indices if item < len(x_values)]
                smooth = smooth[:len(smooth_x)]
                ax.plot(smooth_x, smooth, linewidth=1.65, color=color,
                        label=f"{label or 'Series'} moving average")
    if not rendered_points:
        plt.close(fig)
        raise ValueError(f"No valid data points in {path}")
    snapshot = insight.get("temporal_semantics") in {"SNAPSHOT", "SINGLE_POINT"}
    mixed = insight.get("temporal_semantics") == "MIXED_SERIES_LENGTHS"
    if snapshot or mixed:
        ax.text(0.02, 0.98, "Mixed series; one-point values marked" if mixed else
                "Single-frame result (n=1)" if snapshot and insight.get("temporal_semantics") == "SNAPSHOT" else
                "Single-point result (n=1)",
                transform=ax.transAxes, ha="left", va="top", fontsize=7,
                bbox={"facecolor": "white", "edgecolor": "#B0BEC5", "alpha": 0.9})
    if is_rmsd:
        ax.set_xlabel("Time (ns)")
        ax.set_ylabel("RMSD (nm)")
        ax.set_title("RMSD")
        if ax.get_legend_handles_labels()[1]:
            ax.legend(loc="upper left", frameon=False, fontsize=6)
    else:
        ax.set_xlabel(xlabel)
        ax.set_ylabel(data["ylabel"])
        ax.set_title(title or data["title"])
        primary = insight["series"][0]
        ax.text(
            0.99,
            0.02,
            (
                f"Single value = {primary['first']:.3g}; n=1\nTemporal statistics: N/A"
                if snapshot else
                "Mixed series lengths; see per-series sample counts" if mixed else
                "Key result\n"
                f"n={primary['n']}; mean ± SD = "
                f"{primary['mean']:.3g} ± {primary['standard_deviation']:.3g}\n"
                f"descriptive trend: {primary['trend']}"
            ),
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
        if ax.get_legend_handles_labels()[1]:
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
    """Plot PC1/PC2 as a projection, tolerating GROMACS two-column output.

    ``gmx anaeig -2d`` writes either ``time PC1 PC2`` or just ``PC1 PC2``
    depending on the GROMACS release.  For the latter, frame indices are used
    only for in-memory colour ordering; the raw XVG is never rewritten.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    _publication_style()
    data = pca_projection_data(read_xvg(path))
    columns = data["columns"]
    if len(columns) == 2:
        pc1, pc2 = (np.asarray(column, dtype=float) for column in columns)
        time_ns = np.arange(pc1.size, dtype=float)
        time_label = "Frame index"
    elif len(columns) >= 3:
        time, pc1, pc2 = (np.asarray(column, dtype=float) for column in columns[:3])
        time_ns = time / 1000.0 if re.search(r"\bps\b", data["xlabel"], re.IGNORECASE) else time
        time_label = "Simulation time (ns)"
    else:
        raise ValueError("PCA projection requires PC1 and PC2 columns")
    fig, ax = plt.subplots(figsize=(7.2047, 4.65), constrained_layout=True)
    points = ax.scatter(pc1, pc2, c=time_ns, s=10, alpha=0.72, cmap="viridis",
                        edgecolors="none", rasterized=True)
    ax.set_xlabel("PC1 projection")
    ax.set_ylabel("PC2 projection")
    ax.set_title("Conformational space sampled along PC1 and PC2")
    fig.colorbar(points, ax=ax).set_label(time_label)
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    return outputs


def free_energy_landscape(
    pc_xvg: Path, output_base: Path, temperature_K: float | None,
) -> list[Path]:
    """Estimate a relative PC1/PC2 landscape without fabricating empty bins.

    When ``temperature_K`` is unknown the output is the dimensionless
    ``-ln(P/Pmax)`` probability landscape.  It is deliberately not labelled
    as an energy surface and never assumes a default temperature.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    _publication_style()
    data = pca_projection_data(read_xvg(pc_xvg))
    columns = data["columns"]
    if len(columns) < 2:
        raise ValueError("PC projection requires PC1 and PC2 columns")
    diagnostics = data.get("diagnostics") or {}
    if diagnostics.get("rejected_row_count") or diagnostics.get("ragged_rows"):
        raise ValueError("MALFORMED_XVG_ROW or RAGGED_XVG_COLUMNS: FEL calculation is blocked")
    if diagnostics.get("nonfinite_values"):
        raise ValueError("NONFINITE_XVG_VALUE: FEL calculation is blocked")
    if diagnostics.get("time_axis_status") not in {"STRICTLY_INCREASING", "NOT_APPLICABLE"}:
        raise ValueError("NON_MONOTONIC_TIME_AXIS: FEL calculation is blocked")
    pair = columns[:2] if len(columns) == 2 else columns[1:3]
    x, y = (np.asarray(column) for column in pair)
    if x.size >= 2 and y.size >= 2:
        from .fel_surface import surface_from_coordinates

        surface = surface_from_coordinates(
            x, y, source=Path(pc_xvg),
            x_column=0 if len(columns) == 2 else 1,
            y_column=1 if len(columns) == 2 else 2,
            bins=60, temperature_K=temperature_K,
        )
        free_energy, xedges, yedges = (
            surface.free_energy, surface.xedges, surface.yedges,
        )
    else:
        # Preserve the historical one-frame plotting behavior.  Basin analysis
        # itself requires at least two frames and cannot share this surface.
        hist, xedges, yedges = np.histogram2d(x, y, bins=60, density=True)
        positive = hist[hist > 0]
        if not positive.size:
            raise ValueError("PC histogram contains no populated bins")
        probability = np.full(hist.shape, np.nan, dtype=float)
        populated = hist > 0
        probability[populated] = hist[populated] / hist[populated].max()
        free_energy = np.full(hist.shape, np.nan, dtype=float)
        if temperature_K is None:
            free_energy[populated] = -np.log(probability[populated])
        else:
            free_energy[populated] = -0.008314462618 * float(temperature_K) * np.log(
                probability[populated]
            )
    if temperature_K is None:
        title = "Relative sampled probability landscape"
        colorbar_label = r"$-\ln(P/P_{max})$ (dimensionless)"
    else:
        title = "Relative conformational free-energy landscape"
        colorbar_label = r"$\Delta G = -RT\ln P$ (kJ mol$^{-1}$)"
    fig, ax = plt.subplots(figsize=(7.2047, 4.65), constrained_layout=True)
    mesh = ax.pcolormesh(xedges, yedges, free_energy.T, shading="auto", cmap="viridis")
    ax.set_xlabel("PC1 projection")
    ax.set_ylabel("PC2 projection")
    ax.set_title(title)
    colorbar = fig.colorbar(mesh, ax=ax)
    colorbar.set_label(colorbar_label)
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    table = output_base.with_suffix(".npz")
    np.savez_compressed(table, free_energy=free_energy, xedges=xedges, yedges=yedges)
    return [*outputs, table]
