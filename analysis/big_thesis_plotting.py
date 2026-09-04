"""Core contracts and scientific rendering for big-thesis plots.

This module intentionally contains no Qt integration and does not mutate the
existing plotting style.  Standard RMSD/RMSF figures are rendered directly
from their scientific XVG files without smoothing or modifying those files.
"""

from __future__ import annotations

from contextlib import contextmanager
import csv
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Callable, Iterator, Literal, Mapping, Sequence

import numpy as np
from matplotlib import font_manager

from analysis.plotting import read_xvg, split_nonmonotonic_x
from workflow.checkpoint import output_fingerprints
from workflow.errors import ValidationError, WorkflowCancelled


BIG_THESIS_SCHEMA_VERSION = 1
BIG_THESIS_RENDERER_REVISION = "big-thesis-v2"
BIG_THESIS_FORMATS = (".png", ".tiff", ".pdf", ".svg")
BIG_THESIS_COLORS = (
    "#111111",
    "#D62728",
    "#1F77B4",
    "#2CA02C",
    "#9467BD",
    "#FF7F0E",
)

UnitMode = Literal["angstrom", "nm", "both"]
OutputUnit = Literal["angstrom", "nm"]
SamplingMethod = Literal["all_points", "minmax_envelope"]
StandardMetric = Literal["rmsd", "rmsf"]
StandardSourceMap = Mapping[StandardMetric, tuple[Path, ...]]
SelectedMetric = Literal["rmsd", "rmsf"]

_SELECTED_REUSABLE_STATUSES = frozenset(
    {"complete", "numeric_complete_plots_partial"}
)
_SELECTED_IDENTITY_COLUMNS = {
    "residue_key",
    "chain_label",
    "resname",
    "resid",
}
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
    }
)


def _normalize_max_points(value: object) -> int:
    if isinstance(value, bool):
        raise ValidationError("最大绘图点数必须是大于或等于 2 的整数。")
    try:
        normalized = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValidationError("最大绘图点数必须是大于或等于 2 的整数。") from exc
    if isinstance(value, float) and not value.is_integer():
        raise ValidationError("最大绘图点数必须是大于或等于 2 的整数。")
    if normalized < 2:
        raise ValidationError("最大绘图点数必须是大于或等于 2 的整数。")
    return normalized


@dataclass(frozen=True)
class BigThesisPlotRequest:
    """Immutable, path-normalized request passed to plotting workers."""

    output_dir: Path
    standard_root: Path | None
    selected_residue_root: Path | None
    plot_standard_rmsd: bool = False
    plot_standard_rmsf: bool = False
    plot_selected_rmsd: bool = False
    plot_selected_rmsf: bool = False
    unit_mode: UnitMode = "angstrom"
    max_render_points: int = 100_000

    def __post_init__(self) -> None:
        if self.output_dir is None:
            raise ValidationError("大论文图缺少输出目录。")
        for field_name in ("output_dir", "standard_root", "selected_residue_root"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(
                    self,
                    field_name,
                    Path(value).expanduser().resolve(strict=False),
                )

        metric_fields = (
            "plot_standard_rmsd",
            "plot_standard_rmsf",
            "plot_selected_rmsd",
            "plot_selected_rmsf",
        )
        for field_name in metric_fields:
            object.__setattr__(self, field_name, bool(getattr(self, field_name)))

        if not any(getattr(self, field_name) for field_name in metric_fields):
            raise ValidationError("请至少选择一种大论文 RMSD/RMSF 图。")
        if (
            self.plot_standard_rmsd or self.plot_standard_rmsf
        ) and self.standard_root is None:
            raise ValidationError("普通 RMSD/RMSF 大论文图缺少标准分析数值目录。")
        if (
            self.plot_selected_rmsd or self.plot_selected_rmsf
        ) and self.selected_residue_root is None:
            raise ValidationError("所选氨基酸大论文图缺少残基结果目录。")
        if self.unit_mode not in {"angstrom", "nm", "both"}:
            raise ValidationError("大论文图单位必须是 angstrom、nm 或 both。")
        object.__setattr__(
            self,
            "max_render_points",
            _normalize_max_points(self.max_render_points),
        )


@dataclass(frozen=True)
class RenderPointRecord:
    """Auditable evidence describing how a curve was selected for rendering."""

    source_point_count: int
    rendered_point_count: int
    sampling_method: SamplingMethod


def unit_variants(unit_mode: UnitMode) -> tuple[OutputUnit, ...]:
    """Expand one UI unit mode into its exact output variants."""

    variants: dict[str, tuple[OutputUnit, ...]] = {
        "angstrom": ("angstrom",),
        "nm": ("nm",),
        "both": ("angstrom", "nm"),
    }
    try:
        return variants[unit_mode]
    except KeyError as exc:
        raise ValidationError("大论文图单位必须是 angstrom、nm 或 both。") from exc


def select_render_points(
    x: object,
    y: object,
    max_points: int,
) -> tuple[np.ndarray, np.ndarray, RenderPointRecord]:
    """Keep all finite points or apply deterministic min/max-envelope sampling.

    Sampling retains only original coordinate pairs.  It never averages,
    smooths, or synthesizes a y value.
    """

    point_limit = _normalize_max_points(max_points)
    x_values = np.asarray(x, dtype=float)
    y_values = np.asarray(y, dtype=float)
    if x_values.ndim != 1 or y_values.ndim != 1:
        raise ValidationError("大论文图曲线必须是一维数组。")
    if x_values.shape != y_values.shape:
        raise ValidationError("大论文图横纵坐标长度不一致。")

    finite = np.isfinite(x_values) & np.isfinite(y_values)
    x_values = x_values[finite]
    y_values = y_values[finite]
    source_count = int(x_values.size)
    if source_count == 0:
        raise ValidationError("大论文图曲线没有有限数据点。")
    if source_count <= point_limit:
        return (
            x_values,
            y_values,
            RenderPointRecord(source_count, source_count, "all_points"),
        )

    interior = np.arange(1, source_count - 1, dtype=np.int64)
    pair_budget = max(0, (point_limit - 2) // 2)
    bins = np.array_split(interior, pair_budget) if pair_budget else []
    selected = [0, source_count - 1]
    for bucket in bins:
        if bucket.size == 0:
            continue
        selected.extend(
            (
                int(bucket[np.argmin(y_values[bucket])]),
                int(bucket[np.argmax(y_values[bucket])]),
            )
        )

    indices = np.asarray(sorted(set(selected)), dtype=np.int64)
    if indices.size < point_limit:
        remaining = np.setdiff1d(
            np.arange(source_count, dtype=np.int64),
            indices,
            assume_unique=True,
        )
        needed = min(point_limit - indices.size, remaining.size)
        if needed:
            fill = remaining[
                np.linspace(0, remaining.size - 1, needed, dtype=np.int64)
            ]
            indices = np.asarray(
                sorted(set(indices.tolist()) | set(fill.tolist())),
                dtype=np.int64,
            )

    if indices.size > point_limit:
        indices = indices[:point_limit]
        indices[-1] = source_count - 1
        indices = np.unique(indices)

    return (
        x_values[indices],
        y_values[indices],
        RenderPointRecord(
            source_count,
            int(indices.size),
            "minmax_envelope",
        ),
    )


def _resolve_serif_font(warnings: list[str] | None) -> str:
    for family in ("Times New Roman", "Times", "DejaVu Serif"):
        try:
            font_manager.findfont(family, fallback_to_default=False)
        except ValueError:
            continue
        if family != "Times New Roman" and warnings is not None:
            warnings.append(
                f"系统未安装 Times New Roman；大论文图已回退为 {family}。"
            )
        return family
    if warnings is not None:
        warnings.append(
            "系统未安装 Times New Roman/Times/DejaVu Serif；"
            "大论文图已回退为 Matplotlib 默认衬线字体。"
        )
    return "serif"


@contextmanager
def big_thesis_style(warnings: list[str] | None = None) -> Iterator[None]:
    """Apply the independent serif plot style without leaking global rcParams."""

    import matplotlib as mpl

    family = _resolve_serif_font(warnings)
    style = {
        "font.family": "serif",
        "font.serif": [family, "Times New Roman", "Times", "DejaVu Serif"],
        "font.weight": "bold",
        "axes.labelweight": "bold",
        "axes.titleweight": "bold",
        "axes.edgecolor": "black",
        "axes.linewidth": 1.6,
        "axes.spines.left": True,
        "axes.spines.bottom": True,
        "axes.spines.top": True,
        "axes.spines.right": True,
        "axes.grid": False,
        "legend.frameon": False,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
    }
    with mpl.rc_context(style):
        yield


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise WorkflowCancelled("大论文图生成已取消。")


def _discover_standard_sources(
    request: BigThesisPlotRequest,
) -> tuple[tuple[StandardMetric, Path], ...]:
    """Discover XVGs for direct renderer use when no run-owned map is given."""

    root = request.standard_root
    if root is None:
        return ()
    requested = (
        ("rmsd", request.plot_standard_rmsd),
        ("rmsf", request.plot_standard_rmsf),
    )
    return tuple(
        (metric, path.resolve(strict=False))
        for metric, enabled in requested
        if enabled
        for path in sorted((root / metric).rglob("*.xvg"))
        if path.is_file()
    )


def _normalize_standard_sources(
    request: BigThesisPlotRequest,
    standard_sources: StandardSourceMap | None,
) -> tuple[tuple[StandardMetric, Path], ...]:
    """Use the explicit current-run boundary without falling back to scanning."""

    if standard_sources is None:
        return _discover_standard_sources(request)

    requested = (
        ("rmsd", request.plot_standard_rmsd),
        ("rmsf", request.plot_standard_rmsf),
    )
    normalized: list[tuple[StandardMetric, Path]] = []
    seen: set[tuple[str, str]] = set()
    for metric, enabled in requested:
        if not enabled:
            continue
        for raw_path in standard_sources.get(metric, ()):
            path = Path(raw_path).expanduser().resolve(strict=False)
            identity = (metric, str(path).casefold())
            if identity in seen:
                continue
            seen.add(identity)
            normalized.append((metric, path))
    return tuple(normalized)


def _standard_arrays(
    path: Path,
    metric: StandardMetric,
    unit: OutputUnit,
    *,
    prepared: tuple[dict[str, object], tuple[np.ndarray, ...]] | None = None,
) -> tuple[
    dict[str, object],
    np.ndarray,
    tuple[np.ndarray, ...],
    str,
    str,
]:
    """Read canonical-nm XVG arrays and derive one requested output unit."""

    if prepared is None:
        parsed, columns = _read_standard_xvg(path)
    else:
        parsed, columns = prepared

    x_values = columns[0]
    if metric == "rmsd" and re.search(
        r"\bps\b|picoseconds?", str(parsed.get("xlabel", "")), re.IGNORECASE
    ):
        x_values = x_values / 1000.0

    factor = 10.0 if unit == "angstrom" else 1.0
    y_series = tuple(values * factor for values in columns[1:])
    unit_symbol = "Å" if unit == "angstrom" else "nm"
    x_label = (
        "Time (ns)"
        if metric == "rmsd"
        else _normalize_rmsf_x_label(str(parsed.get("xlabel", "")))
    )
    y_label = f"{metric.upper()} ({unit_symbol})"
    return parsed, x_values, y_series, x_label, y_label


def _normalize_rmsf_x_label(label: str) -> str:
    """Normalize common GROMACS RMSF axes without inventing x coordinates."""

    normalized = " ".join(label.strip().split())
    if re.search(r"\bresid(?:ue)?s?\b", normalized, re.IGNORECASE):
        return "Residue"
    if re.search(r"\batoms?\b|\bpositions?\b|\bindexes?\b|\bindices\b", normalized, re.IGNORECASE):
        return "Atom index"
    if (
        normalized
        and normalized.isascii()
        and re.search(r"[A-Za-z]", normalized)
        and not re.search(r"\btime\b", normalized, re.IGNORECASE)
    ):
        return normalized
    return "Index"


def _read_standard_xvg(
    path: Path,
) -> tuple[dict[str, object], tuple[np.ndarray, ...]]:
    """Parse and validate a source once before independent unit rendering."""

    parsed = read_xvg(path)
    columns = tuple(np.asarray(column, dtype=float) for column in parsed["columns"])
    if len(columns) < 2:
        raise ValidationError(f"{path} 没有可绘制的纵坐标列。")
    return parsed, columns


def _save_big_thesis_formats(
    fig: object,
    output_base: Path,
    warnings: list[str],
    failed_outputs: list[dict[str, str]],
    cancelled: Callable[[], bool] | None,
) -> list[Path]:
    """Save each format independently, including a TIFF compression fallback."""

    outputs: list[Path] = []
    output_base.parent.mkdir(parents=True, exist_ok=True)
    for suffix in BIG_THESIS_FORMATS:
        _check_cancelled(cancelled)
        path = output_base.parent / f"{output_base.name}{suffix}"
        try:
            common = {"facecolor": "white", "bbox_inches": "tight"}
            if suffix == ".png":
                fig.savefig(path, dpi=600, **common)
            elif suffix == ".tiff":
                try:
                    fig.savefig(
                        path,
                        dpi=600,
                        pil_kwargs={"compression": "tiff_lzw"},
                        **common,
                    )
                except Exception as compressed_error:
                    path.unlink(missing_ok=True)
                    try:
                        fig.savefig(path, dpi=600, **common)
                    except Exception as fallback_error:
                        raise OSError(
                            f"LZW TIFF save failed: {compressed_error}; "
                            f"uncompressed fallback failed: {fallback_error}"
                        ) from fallback_error
            else:
                fig.savefig(path, **common)
        except Exception as exc:
            path.unlink(missing_ok=True)
            failed_outputs.append({"path": str(path), "error": str(exc)})
            warnings.append(f"大论文图 {path.name} 保存失败：{exc}")
        else:
            outputs.append(path)
    return outputs


def _standard_output_base(
    request: BigThesisPlotRequest,
    metric: StandardMetric,
    unit: OutputUnit,
    source: Path,
) -> Path:
    output_root = (
        request.output_dir
        / "big_thesis_plots"
        / "standard"
        / metric
        / unit
    )
    if request.standard_root is None:
        raise ValidationError("普通 RMSD/RMSF 大论文图缺少标准分析数值目录。")
    metric_root = (request.standard_root / metric).resolve(strict=False)
    resolved_source = source.resolve(strict=False)
    try:
        relative = resolved_source.relative_to(metric_root).with_suffix("")
    except ValueError:
        identity = str(resolved_source).casefold().encode("utf-8")
        digest = hashlib.sha256(identity).hexdigest()[:10]
        relative = Path(f"{source.stem}_{digest}")
    return output_root / relative


def _render_standard_source(
    request: BigThesisPlotRequest,
    metric: StandardMetric,
    source: Path,
    unit: OutputUnit,
    warnings: list[str],
    failed_outputs: list[dict[str, str]],
    cancelled: Callable[[], bool] | None,
    prepared: tuple[dict[str, object], tuple[np.ndarray, ...]] | None = None,
) -> tuple[list[Path], list[dict[str, object]]]:
    """Render one scientific XVG as one figure with all of its y columns."""

    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    parsed, x_values, y_series, x_label, y_label = _standard_arrays(
        source, metric, unit, prepared=prepared
    )
    legends = parsed.get("legends", {})
    has_named_series = any(
        bool(str(legends.get(index, "")).strip())
        for index in range(len(y_series))
    )
    point_records: list[dict[str, object]] = []
    with big_thesis_style(warnings):
        fig = Figure(figsize=(5.0, 3.6), facecolor="white")
        FigureCanvasAgg(fig)
        try:
            axes = fig.subplots()
            for index, y_values in enumerate(y_series):
                source_segments = split_nonmonotonic_x(x_values, y_values)
                rendered_segments: list[
                    tuple[np.ndarray, np.ndarray, RenderPointRecord]
                ] = []
                segment_limit = max(
                    2,
                    request.max_render_points // max(1, len(source_segments)),
                )
                for segment_x, segment_y in source_segments:
                    try:
                        rendered_segments.append(
                            select_render_points(
                                segment_x, segment_y, segment_limit
                            )
                        )
                    except ValidationError:
                        continue
                if not rendered_segments:
                    warnings.append(
                        f"大论文图 {source.name} 的第 {index + 1} 条曲线"
                        "没有可绘制的有限数值，已跳过。"
                    )
                    continue
                raw_name = str(legends.get(index, "")).strip()
                series_name = raw_name or f"Series {index + 1}"
                for segment_index, (render_x, render_y, _record) in enumerate(
                    rendered_segments
                ):
                    axes.plot(
                        render_x,
                        render_y,
                        color=BIG_THESIS_COLORS[index % len(BIG_THESIS_COLORS)],
                        linewidth=0.8,
                        label=(
                            series_name
                            if has_named_series and segment_index == 0
                            else None
                        ),
                    )
                source_point_count = sum(
                    record.source_point_count
                    for _x, _y, record in rendered_segments
                )
                rendered_point_count = sum(
                    record.rendered_point_count
                    for _x, _y, record in rendered_segments
                )
                sampling_method = (
                    "minmax_envelope"
                    if any(
                        record.sampling_method == "minmax_envelope"
                        for _x, _y, record in rendered_segments
                    )
                    else "all_points"
                )
                point_records.append(
                    {
                        "source": str(source),
                        "metric": metric,
                        "unit": unit,
                        "series_index": index,
                        "series_name": series_name,
                        "x_label": x_label,
                        "y_label": y_label,
                        "source_point_count": source_point_count,
                        "rendered_point_count": rendered_point_count,
                        "sampling_method": sampling_method,
                        "segment_count": len(rendered_segments),
                    }
                )

            if not point_records:
                raise ValidationError(f"{source} 没有可绘制的有限纵坐标数据。")

            axes.set_title(str(parsed.get("title") or source.stem), fontweight="bold")
            axes.set_xlabel(x_label, fontweight="bold")
            axes.set_ylabel(y_label, fontweight="bold")
            axes.grid(False)
            for spine in axes.spines.values():
                spine.set_visible(True)
                spine.set_color("black")
                spine.set_linewidth(1.6)
            for label in (*axes.get_xticklabels(), *axes.get_yticklabels()):
                label.set_fontweight("bold")
            if has_named_series:
                legend = axes.legend(loc="best", frameon=False)
                if legend is not None:
                    for text_item in legend.get_texts():
                        text_item.set_fontweight("bold")
            fig.tight_layout()
            outputs = _save_big_thesis_formats(
                fig,
                _standard_output_base(request, metric, unit, source),
                warnings,
                failed_outputs,
                cancelled,
            )
            return outputs, point_records
        finally:
            fig.clear()


def render_standard_big_thesis(
    request: BigThesisPlotRequest,
    *,
    standard_sources: StandardSourceMap | None = None,
    warnings: list[str],
    failed_outputs: list[dict[str, str]],
    cancelled: Callable[[], bool] | None = None,
) -> tuple[list[Path], list[dict[str, object]]]:
    """Render requested standard RMSD/RMSF XVGs.

    ``standard_sources`` is the authoritative current-run source boundary when
    supplied, even when it is empty.  Directory discovery exists only as a
    convenience for direct calls and focused unit tests.
    """

    outputs: list[Path] = []
    point_records: list[dict[str, object]] = []
    for metric, source in _normalize_standard_sources(request, standard_sources):
        _check_cancelled(cancelled)
        try:
            prepared = _read_standard_xvg(source)
        except Exception as exc:
            failed_outputs.append({"path": str(source), "error": str(exc)})
            warnings.append(f"大论文图数据源 {source.name} 处理失败：{exc}")
            continue

        for unit in unit_variants(request.unit_mode):
            try:
                source_outputs, source_records = _render_standard_source(
                    request,
                    metric,
                    source,
                    unit,
                    warnings,
                    failed_outputs,
                    cancelled,
                    prepared=prepared,
                )
                outputs.extend(source_outputs)
                point_records.extend(source_records)
            except WorkflowCancelled:
                raise
            except Exception as exc:
                output_base = _standard_output_base(
                    request, metric, unit, source
                )
                failed_outputs.append(
                    {"path": str(output_base), "error": str(exc)}
                )
                warnings.append(
                    f"大论文图 {output_base.name}（{unit}）绘制失败：{exc}"
                )
    return outputs, point_records


def _read_selected_rows(
    path: Path,
    required: set[str],
) -> list[dict[str, str]]:
    """Read one canonical selected-residue CSV without mutating it."""

    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = set(reader.fieldnames or ())
            missing = sorted(required - fields)
            if missing:
                raise ValidationError(
                    f"{path.name} 缺少列：{', '.join(missing)}"
                )
            return [dict(row) for row in reader]
    except ValidationError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise ValidationError(f"所选氨基酸数据不可读：{path}") from exc


def _manifest_metric_values(manifest: Mapping[str, object], name: str) -> tuple[str, ...]:
    raw = manifest.get(name)
    if not isinstance(raw, list):
        raise ValidationError(f"所选氨基酸清单的 {name} 字段无效。")
    return tuple(str(value).strip().lower() for value in raw)


def _selected_contract(root: Path, metric: SelectedMetric) -> tuple[str, ...]:
    """Validate the promoted residue manifest and return its ordered keys."""

    # Lazy import keeps this plotting module independent at import time while
    # binding reuse validation to the exact schema produced by residue dynamics.
    from analysis import residue_dynamics as residue_dynamics_module

    manifest_path = root / "selection_manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"所选氨基酸清单不可读：{manifest_path}") from exc
    if not isinstance(manifest, dict):
        raise ValidationError("所选氨基酸清单必须是 JSON 对象。")

    expected_schema = residue_dynamics_module._OUTPUT_SCHEMA_VERSION
    expected_revision = residue_dynamics_module.RESIDUE_DYNAMICS_REVISION
    if manifest.get("schema_version") != expected_schema:
        raise ValidationError(
            "所选氨基酸清单 schema_version 不兼容："
            f"需要 {expected_schema}。"
        )
    if manifest.get("analysis_revision") != expected_revision:
        raise ValidationError(
            "所选氨基酸清单 analysis_revision 不兼容："
            f"需要 {expected_revision}。"
        )

    status = str(manifest.get("status", "")).strip().lower()
    if status not in _SELECTED_REUSABLE_STATUSES:
        raise ValidationError("所选氨基酸数值清单不是可复用的完成状态。")
    requested = _manifest_metric_values(manifest, "requested_metrics")
    successful = _manifest_metric_values(manifest, "successful_metrics")
    if metric not in requested:
        raise ValidationError(
            f"所选氨基酸清单没有请求 {metric.upper()} 数值。"
        )
    if metric not in successful:
        raise ValidationError(
            f"所选氨基酸清单没有成功的 {metric.upper()} 数值。"
        )

    raw_keys = manifest.get("selected_keys")
    if not isinstance(raw_keys, list):
        raise ValidationError("所选氨基酸清单必须包含 1–50 个唯一残基键。")
    keys = tuple(str(value).strip() for value in raw_keys)
    if (
        not 1 <= len(keys) <= 50
        or len(set(keys)) != len(keys)
        or any(not key for key in keys)
    ):
        raise ValidationError("所选氨基酸清单必须包含 1–50 个唯一残基键。")
    return keys


def _row_identity(row: Mapping[str, str], path: Path) -> tuple[str, str, int]:
    chain = str(row.get("chain_label", "")).strip()
    resname = str(row.get("resname", "")).strip()
    raw_resid = str(row.get("resid", "")).strip()
    if not chain or not resname or not raw_resid:
        raise ValidationError(f"{path.name} 包含不完整的残基身份。")
    try:
        resid_number = float(raw_resid)
    except ValueError as exc:
        raise ValidationError(f"{path.name} 包含无效 resid：{raw_resid}") from exc
    if not np.isfinite(resid_number) or not resid_number.is_integer():
        raise ValidationError(f"{path.name} 包含无效 resid：{raw_resid}")
    return chain, resname, int(resid_number)


def _finite_row_pair(
    row: Mapping[str, str],
    x_column: str,
    y_column: str,
) -> tuple[float, float] | None:
    try:
        x_value = float(row[x_column])
        y_value = float(row[y_column])
    except (KeyError, TypeError, ValueError):
        return None
    if not np.isfinite(x_value) or not np.isfinite(y_value):
        return None
    return x_value, y_value


def _group_selected_rows(
    rows: Sequence[Mapping[str, str]],
    *,
    path: Path,
    metric: SelectedMetric,
    selected_keys: tuple[str, ...],
) -> tuple[
    dict[str, tuple[np.ndarray, np.ndarray]],
    dict[str, str],
]:
    """Group only manifest-selected finite rows in manifest order."""

    allowed = set(selected_keys)
    pairs: dict[str, list[tuple[float, float]]] = {
        key: [] for key in selected_keys
    }
    identities: dict[str, tuple[str, str, int]] = {}
    x_column = "time_ns" if metric == "rmsd" else "atom_index"
    y_column = f"{metric}_nm"

    for row in rows:
        key = str(row.get("residue_key", "")).strip()
        if key not in allowed:
            continue
        if metric == "rmsf" and str(row.get("row_type", "")).strip() != "atom":
            continue

        identity = _row_identity(row, path)
        previous_identity = identities.setdefault(key, identity)
        if previous_identity != identity:
            raise ValidationError(
                f"{path.name} 中残基键 {key} 的身份列不一致。"
            )
        pair = _finite_row_pair(row, x_column, y_column)
        if pair is None:
            continue
        if metric == "rmsf" and (pair[0] < 0 or not pair[0].is_integer()):
            raise ValidationError(
                f"{path.name} 中残基键 {key} 的 atom_index 无效。"
            )
        pairs[key].append(pair)

    missing = [key for key in selected_keys if not pairs[key]]
    if missing:
        raise ValidationError(
            f"所选氨基酸 {metric.upper()} 缺少有限残基数据："
            f"{', '.join(missing)}"
        )

    arrays = {
        key: (
            np.asarray([value[0] for value in pairs[key]], dtype=float),
            np.asarray([value[1] for value in pairs[key]], dtype=float),
        )
        for key in selected_keys
    }
    labels = {
        key: f"{identities[key][0]} {identities[key][1]}{identities[key][2]}"
        for key in selected_keys
    }
    return arrays, labels


def _safe_residue_key(value: str) -> str:
    """Convert a manifest key into one portable, traversal-safe path part."""

    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip()).strip("._")
    if not cleaned:
        raise ValidationError("所选氨基酸键无法生成安全目录名。")
    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}_residue"
    if len(cleaned) > 80:
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:10]
        cleaned = f"{cleaned[:69]}_{digest}"
    return cleaned


def _safe_residue_names(keys: Sequence[str]) -> dict[str, str]:
    names: dict[str, str] = {}
    used: set[str] = set()
    for key in keys:
        base = _safe_residue_key(key)
        candidate = base
        if candidate.casefold() in used:
            digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]
            candidate = f"{base}_{digest}"
        if candidate.casefold() in used:
            raise ValidationError(f"所选氨基酸键无法生成唯一安全目录名：{key}")
        used.add(candidate.casefold())
        names[key] = candidate
    return names


def _selected_output_bases(
    root: Path,
    metric: SelectedMetric,
    unit: OutputUnit,
    keys: tuple[str, ...],
) -> Iterator[tuple[Path, tuple[str, ...], Literal["combined", "residue"]]]:
    safe_names = _safe_residue_names(keys)
    yield (
        root / "selected_residues" / metric / unit / "combined" / metric,
        keys,
        "combined",
    )
    for key in keys:
        yield (
            root
            / "selected_residues"
            / metric
            / unit
            / "by_residue"
            / safe_names[key]
            / metric,
            (key,),
            "residue",
        )


def _render_selected_output(
    request: BigThesisPlotRequest,
    *,
    metric: SelectedMetric,
    unit: OutputUnit,
    source: Path,
    output_base: Path,
    keys: tuple[str, ...],
    scope: Literal["combined", "residue"],
    arrays: Mapping[str, tuple[np.ndarray, np.ndarray]],
    labels: Mapping[str, str],
    warnings: list[str],
    failed_outputs: list[dict[str, str]],
    cancelled: Callable[[], bool] | None,
) -> tuple[list[Path], list[dict[str, object]]]:
    """Render one combined or per-residue selected-residue figure."""

    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    _check_cancelled(cancelled)
    factor = 10.0 if unit == "angstrom" else 1.0
    unit_symbol = "Å" if unit == "angstrom" else "nm"
    x_label = "Time (ns)" if metric == "rmsd" else "Atom index"
    y_label = f"{metric.upper()} ({unit_symbol})"
    records: list[dict[str, object]] = []

    with big_thesis_style(warnings):
        fig = Figure(figsize=(5.0, 3.6), facecolor="white")
        FigureCanvasAgg(fig)
        try:
            axes = fig.subplots()
            for index, key in enumerate(keys):
                x_values, canonical_nm = arrays[key]
                render_x, render_y, point_record = select_render_points(
                    x_values,
                    canonical_nm * factor,
                    request.max_render_points,
                )
                axes.plot(
                    render_x,
                    render_y,
                    color=BIG_THESIS_COLORS[index % len(BIG_THESIS_COLORS)],
                    linewidth=0.8,
                    label=labels[key] if len(keys) > 1 else None,
                )
                records.append(
                    {
                        "source": str(source),
                        "metric": metric,
                        "unit": unit,
                        "scope": scope,
                        "residue_key": key,
                        "series_index": index,
                        "series_name": labels[key],
                        "x_label": x_label,
                        "y_label": y_label,
                        "source_point_count": point_record.source_point_count,
                        "rendered_point_count": point_record.rendered_point_count,
                        "sampling_method": point_record.sampling_method,
                    }
                )

            title = (
                f"Selected-residue {metric.upper()}"
                if scope == "combined"
                else f"{labels[keys[0]]} {metric.upper()}"
            )
            axes.set_title(title, fontweight="bold")
            axes.set_xlabel(x_label, fontweight="bold")
            axes.set_ylabel(y_label, fontweight="bold")
            axes.grid(False)
            for spine in axes.spines.values():
                spine.set_visible(True)
                spine.set_color("black")
                spine.set_linewidth(1.6)
            for label in (*axes.get_xticklabels(), *axes.get_yticklabels()):
                label.set_fontweight("bold")
            if len(keys) > 1:
                legend = axes.legend(loc="best", frameon=False)
                if legend is not None:
                    for text_item in legend.get_texts():
                        text_item.set_fontweight("bold")
            fig.tight_layout()
            outputs = _save_big_thesis_formats(
                fig,
                output_base,
                warnings,
                failed_outputs,
                cancelled,
            )
            return outputs, records
        finally:
            fig.clear()


def render_selected_residue_big_thesis(
    request: BigThesisPlotRequest,
    *,
    warnings: list[str],
    failed_outputs: list[dict[str, str]],
    cancelled: Callable[[], bool] | None = None,
) -> tuple[list[Path], list[dict[str, object]]]:
    """Render manifest-selected RMSD/RMSF from canonical residue CSVs."""

    root = request.selected_residue_root
    if root is None:
        if request.plot_selected_rmsd or request.plot_selected_rmsf:
            raise ValidationError("所选氨基酸大论文图缺少残基结果目录。")
        return [], []

    requested: tuple[tuple[SelectedMetric, bool, str, set[str]], ...] = (
        (
            "rmsd",
            request.plot_selected_rmsd,
            "selected_residue_timeseries.csv",
            _SELECTED_IDENTITY_COLUMNS | {"time_ns", "rmsd_nm"},
        ),
        (
            "rmsf",
            request.plot_selected_rmsf,
            "selected_residue_rmsf.csv",
            _SELECTED_IDENTITY_COLUMNS
            | {"atom_index", "row_type", "rmsf_nm"},
        ),
    )
    output_root = request.output_dir / "big_thesis_plots"
    outputs: list[Path] = []
    point_records: list[dict[str, object]] = []

    for metric, enabled, filename, required in requested:
        if not enabled:
            continue
        _check_cancelled(cancelled)
        source = root / "data" / filename
        try:
            selected_keys = _selected_contract(root, metric)
            rows = _read_selected_rows(source, required)
            arrays, labels = _group_selected_rows(
                rows,
                path=source,
                metric=metric,
                selected_keys=selected_keys,
            )
            # Validate safe names before any output directory is created.
            _safe_residue_names(selected_keys)
        except WorkflowCancelled:
            raise
        except Exception as exc:
            failed_outputs.append({"path": str(source), "error": str(exc)})
            warnings.append(
                f"所选氨基酸 {metric.upper()} 大论文图数据处理失败：{exc}"
            )
            continue

        for unit in unit_variants(request.unit_mode):
            for output_base, keys, scope in _selected_output_bases(
                output_root, metric, unit, selected_keys
            ):
                _check_cancelled(cancelled)
                try:
                    figure_outputs, figure_records = _render_selected_output(
                        request,
                        metric=metric,
                        unit=unit,
                        source=source,
                        output_base=output_base,
                        keys=keys,
                        scope=scope,
                        arrays=arrays,
                        labels=labels,
                        warnings=warnings,
                        failed_outputs=failed_outputs,
                        cancelled=cancelled,
                    )
                    outputs.extend(figure_outputs)
                    point_records.extend(figure_records)
                except WorkflowCancelled:
                    raise
                except Exception as exc:
                    failed_outputs.append(
                        {"path": str(output_base), "error": str(exc)}
                    )
                    warnings.append(
                        f"所选氨基酸 {metric.upper()} 大论文图 "
                        f"{output_base} 绘制失败：{exc}"
                    )
    return outputs, point_records


def _atomic_json(path: Path, payload: Mapping[str, object]) -> None:
    """Atomically replace one UTF-8 JSON file in its final directory."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _source_paths(
    request: BigThesisPlotRequest,
    standard_sources: StandardSourceMap | None,
) -> tuple[Path, ...]:
    """Return the canonical, ordered numeric inputs owned by this request."""

    paths = [
        path
        for _metric, path in _normalize_standard_sources(
            request, standard_sources
        )
    ]
    selected_root = request.selected_residue_root
    if selected_root is not None and (
        request.plot_selected_rmsd or request.plot_selected_rmsf
    ):
        paths.append(selected_root / "selection_manifest.json")
        if request.plot_selected_rmsd:
            paths.append(
                selected_root / "data" / "selected_residue_timeseries.csv"
            )
        if request.plot_selected_rmsf:
            paths.append(
                selected_root / "data" / "selected_residue_rmsf.csv"
            )
    unique: dict[str, Path] = {}
    for raw_path in paths:
        path = Path(raw_path).expanduser().resolve(strict=False)
        unique.setdefault(str(path).casefold(), path)
    return tuple(sorted(unique.values(), key=lambda item: str(item).casefold()))


def _request_signature(
    request: BigThesisPlotRequest,
    input_records: Sequence[Mapping[str, object]],
) -> tuple[str, dict[str, object]]:
    payload: dict[str, object] = {
        "schema_version": BIG_THESIS_SCHEMA_VERSION,
        "renderer_revision": BIG_THESIS_RENDERER_REVISION,
        "plot_standard_rmsd": request.plot_standard_rmsd,
        "plot_standard_rmsf": request.plot_standard_rmsf,
        "plot_selected_rmsd": request.plot_selected_rmsd,
        "plot_selected_rmsf": request.plot_selected_rmsf,
        "unit_mode": request.unit_mode,
        "max_render_points": request.max_render_points,
        "inputs": list(input_records),
    }
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest(), payload


def _relative_to_output(path: Path, output_dir: Path) -> str:
    resolved = Path(path).expanduser().resolve(strict=False)
    try:
        return resolved.relative_to(output_dir).as_posix()
    except ValueError:
        return str(resolved)


def _relative_fingerprints(
    paths: Sequence[Path], output_dir: Path
) -> list[dict[str, object]]:
    records = output_fingerprints(paths)
    normalized: list[dict[str, object]] = []
    for record in records:
        clean = dict(record)
        clean["path"] = _relative_to_output(
            Path(str(record["path"])), output_dir
        )
        normalized.append(clean)
    return normalized


def _absolute_output_paths(
    records: object, output_dir: Path
) -> list[Path] | None:
    if not isinstance(records, list):
        return None
    paths: list[Path] = []
    for record in records:
        if not isinstance(record, Mapping) or not isinstance(
            record.get("path"), str
        ):
            return None
        raw = Path(str(record["path"]))
        path = raw if raw.is_absolute() else output_dir / raw
        resolved = path.expanduser().resolve(strict=False)
        if not resolved.is_relative_to(output_dir):
            return None
        paths.append(resolved)
    return paths


def _load_cached_manifest(
    manifest_path: Path,
    *,
    signature: str,
    output_dir: Path,
) -> dict[str, object] | None:
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        if payload.get("schema_version") != BIG_THESIS_SCHEMA_VERSION:
            return None
        if payload.get("renderer_revision") != BIG_THESIS_RENDERER_REVISION:
            return None
        if payload.get("signature") != signature:
            return None
        # Failed/partial saves are deliberately retried on the next run.
        if payload.get("status") != "complete":
            return None
        recorded = payload.get("output_fingerprints")
        paths = _absolute_output_paths(recorded, output_dir)
        if paths is None or not paths:
            return None
        current = _relative_fingerprints(paths, output_dir)
        if current != recorded:
            return None
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return None
    cached = dict(payload)
    cached["cache_hit"] = True
    cached["manifest"] = str(manifest_path.resolve(strict=False))
    return cached


def _validated_big_thesis_root(request: BigThesisPlotRequest) -> Path:
    """Resolve and validate the one fixed root this workflow may publish."""

    output_dir = request.output_dir.resolve(strict=False)
    root = (output_dir / "big_thesis_plots").resolve(strict=False)
    if root != (request.output_dir / "big_thesis_plots").resolve(strict=False):
        raise ValidationError("大论文图输出根目录校验失败。")
    if not root.is_relative_to(output_dir) or root == output_dir:
        raise ValidationError("大论文图输出根目录不安全。")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _remove_owned_path(path: Path) -> None:
    """Remove one already-validated fixed owned entry, file or directory."""

    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _publish_staged_outputs(
    request: BigThesisPlotRequest,
    *,
    staging_output_dir: Path,
    manifest_path: Path,
    payload: Mapping[str, object],
) -> None:
    """Transactionally replace fixed owned entries, rolling back on failure."""

    root = _validated_big_thesis_root(request)
    if manifest_path.resolve(strict=False) != (
        root / "big_thesis_plot_manifest.json"
    ).resolve(strict=False):
        raise ValidationError("大论文图清单路径校验失败。")
    staged_root = (
        staging_output_dir / "big_thesis_plots"
    ).resolve(strict=False)
    if not staged_root.is_relative_to(staging_output_dir):
        raise ValidationError("大论文图 staging 路径校验失败。")

    names = ("standard", "selected_residues")
    final_entries = {
        name: (root / name).resolve(strict=False) for name in names
    }
    staged_entries = {
        name: (staged_root / name).resolve(strict=False) for name in names
    }
    if any(path.parent != root for path in final_entries.values()):
        raise ValidationError("大论文图正式目录校验失败。")
    if any(path.parent != staged_root for path in staged_entries.values()):
        raise ValidationError("大论文图 staging 子目录校验失败。")

    backup_dir = Path(
        tempfile.mkdtemp(prefix=".backup-", dir=root)
    ).resolve(strict=False)
    if backup_dir.parent != root or not backup_dir.name.startswith(".backup-"):
        shutil.rmtree(backup_dir, ignore_errors=True)
        raise ValidationError("大论文图备份目录校验失败。")

    old_entries: list[tuple[Path, Path]] = []
    installed_entries: list[Path] = []
    manifest_write_attempted = False
    publish_succeeded = False
    try:
        for name in (*names, "big_thesis_plot_manifest.json"):
            final = (
                manifest_path
                if name == "big_thesis_plot_manifest.json"
                else final_entries[name]
            )
            if final.exists():
                backup = backup_dir / name
                os.replace(final, backup)
                old_entries.append((final, backup))

        for name in names:
            staged = staged_entries[name]
            if staged.is_dir():
                final = final_entries[name]
                os.replace(staged, final)
                installed_entries.append(final)

        manifest_write_attempted = True
        _atomic_json(manifest_path, payload)
        installed_entries.append(manifest_path)
        publish_succeeded = True
    except BaseException:
        # Remove only entries installed by this attempt before restoring the
        # exact prior fixed entries from the same-root backup directory.
        old_manifest_moved = any(
            final == manifest_path for final, _backup in old_entries
        )
        if manifest_write_attempted or old_manifest_moved:
            manifest_path.unlink(missing_ok=True)
        for installed in reversed(installed_entries):
            _remove_owned_path(installed)
        restore_errors: list[str] = []
        for final, backup in reversed(old_entries):
            try:
                if final.exists():
                    _remove_owned_path(final)
                os.replace(backup, final)
            except BaseException as restore_error:  # preserve backup evidence
                restore_errors.append(f"{backup} -> {final}: {restore_error}")
        if restore_errors:
            raise RuntimeError(
                "大论文图发布失败且旧结果恢复不完整；备份已保留："
                + "; ".join(restore_errors)
            )
        raise
    finally:
        if publish_succeeded or not any(backup_dir.iterdir()):
            shutil.rmtree(backup_dir, ignore_errors=True)


def _normalize_failed_outputs(
    failed_outputs: Sequence[Mapping[str, object]], output_dir: Path
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for item in failed_outputs:
        raw_path = Path(str(item.get("path", "")))
        path = _relative_to_output(raw_path, output_dir) if str(raw_path) else ""
        normalized.append({"path": path, "error": str(item.get("error", ""))})
    return normalized


def _remap_staged_path(
    raw: object, staging_output_dir: Path, final_output_dir: Path
) -> Path:
    path = Path(str(raw)).expanduser().resolve(strict=False)
    try:
        relative = path.relative_to(staging_output_dir)
    except ValueError:
        return path
    return (final_output_dir / relative).resolve(strict=False)


def _requested_family_failures(
    request: BigThesisPlotRequest,
    standard_sources: StandardSourceMap | None,
    outputs: Sequence[Path],
    failures: list[dict[str, str]],
    warnings: list[str],
) -> None:
    """Turn missing requested standard families into explicit failures."""

    normalized = _normalize_standard_sources(request, standard_sources)
    available = {metric for metric, _path in normalized}
    for metric, enabled in (
        ("rmsd", request.plot_standard_rmsd),
        ("rmsf", request.plot_standard_rmsf),
    ):
        if not enabled or metric in available:
            continue
        root = request.standard_root or request.output_dir / "analysis"
        path = root / metric
        message = f"没有当前运行产生的普通 {metric.upper()} XVG 数值源。"
        failures.append({"path": str(path), "error": message})
        warnings.append(message)

    if outputs or failures:
        return
    message = "请求的大论文图没有产生任何输出。"
    failures.append(
        {
            "path": str(request.output_dir / "big_thesis_plots"),
            "error": message,
        }
    )
    warnings.append(message)


def run_big_thesis_plots(
    request: BigThesisPlotRequest,
    *,
    standard_sources: StandardSourceMap | None = None,
    progress: Callable[[str, float], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, object]:
    """Render, fingerprint and atomically publish one big-thesis stage."""

    if not isinstance(request, BigThesisPlotRequest):
        raise TypeError("request 必须是 BigThesisPlotRequest。")
    output_dir = request.output_dir.resolve(strict=False)
    manifest_path = (
        output_dir / "big_thesis_plots" / "big_thesis_plot_manifest.json"
    )
    _check_cancelled(cancelled)
    sources = _source_paths(request, standard_sources)
    input_records = output_fingerprints(sources)
    signature, signature_payload = _request_signature(request, input_records)
    cached = _load_cached_manifest(
        manifest_path, signature=signature, output_dir=output_dir
    )
    if cached is not None:
        if progress is not None:
            progress("复用大论文图缓存。", 100.0)
        return cached

    final_root = manifest_path.parent
    final_root.mkdir(parents=True, exist_ok=True)
    staging_output_dir = Path(
        tempfile.mkdtemp(prefix=".staging-", dir=final_root)
    ).resolve(strict=False)
    staging_request = replace(request, output_dir=staging_output_dir)
    try:
        outputs: list[Path] = []
        point_records: list[dict[str, object]] = []
        failed_outputs: list[dict[str, str]] = []
        warnings: list[str] = []
        _check_cancelled(cancelled)
        if progress is not None:
            progress("生成普通 RMSD/RMSF 大论文图。", 5.0)
        standard_outputs, standard_records = render_standard_big_thesis(
            staging_request,
            standard_sources=standard_sources,
            warnings=warnings,
            failed_outputs=failed_outputs,
            cancelled=cancelled,
        )
        outputs.extend(standard_outputs)
        point_records.extend(standard_records)

        _check_cancelled(cancelled)
        if progress is not None:
            progress("生成所选氨基酸 RMSD/RMSF 大论文图。", 55.0)
        selected_outputs, selected_records = render_selected_residue_big_thesis(
            staging_request,
            warnings=warnings,
            failed_outputs=failed_outputs,
            cancelled=cancelled,
        )
        outputs.extend(selected_outputs)
        point_records.extend(selected_records)
        _requested_family_failures(
            staging_request,
            standard_sources,
            outputs,
            failed_outputs,
            warnings,
        )
        _check_cancelled(cancelled)

        staged_paths = sorted(
            {path.resolve(strict=False) for path in outputs if path.is_file()},
            key=lambda item: str(item).casefold(),
        )
        failed_outputs = [
            {
                "path": str(
                    _remap_staged_path(
                        item.get("path", ""), staging_output_dir, output_dir
                    )
                ),
                "error": str(item.get("error", "")),
            }
            for item in failed_outputs
        ]
        normalized_failures = _normalize_failed_outputs(
            failed_outputs, output_dir
        )
        status = (
            "partial"
            if staged_paths and normalized_failures
            else "complete"
            if staged_paths
            else "failed"
        )
        output_paths = sorted(
            {
                _remap_staged_path(path, staging_output_dir, output_dir)
                for path in staged_paths
            },
            key=lambda item: str(item).casefold(),
        )
        relative_paths = [
            _relative_to_output(path, output_dir) for path in output_paths
        ]
        payload: dict[str, object] = {
            "schema_version": BIG_THESIS_SCHEMA_VERSION,
            "renderer_revision": BIG_THESIS_RENDERER_REVISION,
            "signature": signature,
            "request": {
                key: value
                for key, value in signature_payload.items()
                if key != "inputs"
            },
            "input_fingerprints": input_records,
            "point_records": point_records,
            "plot_paths": relative_paths,
            # Staged and final trees have the same relative layout.  os.replace
            # preserves content and mtime, so these records remain exact after
            # the transaction installs the directories.
            "output_fingerprints": _relative_fingerprints(
                staged_paths, staging_output_dir
            ),
            "failed_outputs": normalized_failures,
            "warnings": warnings,
            "status": status,
            "cache_hit": False,
        }

        # The final cancellation check occurs before any old result is moved.
        _check_cancelled(cancelled)
        _publish_staged_outputs(
            request,
            staging_output_dir=staging_output_dir,
            manifest_path=manifest_path,
            payload=payload,
        )
        result = dict(payload)
        result["manifest"] = str(manifest_path.resolve(strict=False))
        if progress is not None:
            progress("大论文图清单已写入。", 100.0)
        return result
    finally:
        # Covers cancellation, rendering/validation/programming errors and all
        # publish failures.  Prior completed results live outside this tree.
        shutil.rmtree(staging_output_dir, ignore_errors=True)
