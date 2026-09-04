"""Validated, per-combination big-thesis plot records for reports and the GUI.

The renderer manifest is the only plot inventory accepted here.  In
particular, this module never scans neighbouring batch combinations, so a
report cannot accidentally inherit plots from another analysis result.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Mapping, Sequence


REPORT_FORMATS = ("png", "pdf", "svg", "tiff")
REPORT_STATUSES = {"complete", "partial", "failed", "not_requested"}


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _sequence(value: Any) -> list[Any]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return list(value)
    return []


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _has_link_component(path: Path, *, stop: Path) -> bool:
    """Reject symlinks, junctions, and Windows reparse components."""

    candidate = Path(path).absolute()
    boundary = Path(stop).absolute()
    while True:
        if candidate.is_symlink():
            return True
        is_junction = getattr(candidate, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        try:
            attributes = getattr(candidate.lstat(), "st_file_attributes", 0)
        except OSError:
            attributes = 0
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if attributes & reparse:
            return True
        if candidate == boundary:
            return False
        if candidate.parent == candidate:
            return True
        candidate = candidate.parent


def _safe_manifest_path(
    raw: Any, *, output_root: Path, plot_root: Path
) -> Path | None:
    """Resolve one manifest entry while rejecting absolute/traversal paths."""

    text = str(raw or "").strip()
    if not text:
        return None
    relative = Path(text)
    if relative.is_absolute():
        return None
    lexical = Path(os.path.abspath(output_root / relative))
    candidate = lexical.resolve(strict=False)
    if not _inside(candidate, plot_root):
        # Older focused callers may have stored paths relative to the plot root.
        lexical = Path(os.path.abspath(plot_root / relative))
        candidate = lexical.resolve(strict=False)
    if (
        not _inside(candidate, plot_root)
        or _has_link_component(lexical, stop=plot_root)
    ):
        return None
    if candidate.suffix.lower().lstrip(".") not in REPORT_FORMATS:
        return None
    if not candidate.is_file():
        return None
    return candidate


def _path_metadata(path: Path, plot_root: Path) -> dict[str, str]:
    relative = path.relative_to(plot_root)
    parts = relative.parts
    family = parts[0] if parts else "unknown"
    metric = parts[1] if len(parts) > 1 else "unknown"
    unit = parts[2] if len(parts) > 2 else "unknown"
    return {"family": family, "metric": metric, "unit": unit}


def _point_evidence(
    png: Path,
    plot_root: Path,
    point_records: Sequence[Any],
) -> dict[str, Any]:
    metadata = _path_metadata(png, plot_root)
    candidates: list[dict[str, Any]] = []
    for raw in point_records:
        record = _mapping(raw)
        if str(record.get("metric", "")).casefold() != metadata["metric"].casefold():
            continue
        if str(record.get("unit", "")).casefold() != metadata["unit"].casefold():
            continue
        candidates.append(record)
    source_stem = png.stem.casefold()
    exact = [
        item for item in candidates
        if Path(str(item.get("source", ""))).stem.casefold() == source_stem
    ]
    selected = exact or candidates
    if not selected:
        return {}
    # A multi-series source has several point records.  Summing records would
    # falsely multiply the source length, so preserve the largest audited count.
    result: dict[str, Any] = {}
    for key in ("source_point_count", "rendered_point_count"):
        numeric = [item.get(key) for item in selected if item.get(key) is not None]
        if numeric:
            try:
                result[key] = max(int(value) for value in numeric)
            except (TypeError, ValueError):
                pass
    methods = sorted(
        {str(item.get("sampling_method", "")).strip() for item in selected}
        - {""}
    )
    if methods:
        result["sampling_method"] = ", ".join(methods)
    sources = sorted(
        {str(item.get("source", "")).strip() for item in selected} - {""},
        key=str.casefold,
    )
    if sources:
        result["sources"] = sources
    return result


def collect_big_thesis_report(
    output_root: Path,
    summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return report-ready plots validated against this combination's manifest.

    ``summary`` may carry a failed stage result before/without a readable
    manifest.  Successful plot paths are always taken from the manifest on
    disk, never trusted directly from that summary.
    """

    output_root = Path(output_root).resolve(strict=False)
    plot_root = (output_root / "big_thesis_plots").resolve(strict=False)
    manifest_path = plot_root / "big_thesis_plot_manifest.json"
    stage = _mapping(summary)
    requested = bool(stage) or manifest_path.is_file()
    result: dict[str, Any] = {
        "status": "not_requested" if not requested else "failed",
        "plot_count": 0,
        "plots": [],
        "manifest": str(manifest_path) if manifest_path.is_file() else None,
        "directory": str(plot_root) if plot_root.is_dir() else None,
        "failed_outputs": _sequence(stage.get("failed_outputs")),
        "warnings": [str(item) for item in _sequence(stage.get("warnings"))],
    }
    if not manifest_path.is_file():
        raw_status = str(stage.get("status", "")).strip().lower()
        if raw_status in {"complete", "partial"}:
            result["warnings"].append(
                "大论文图阶段返回成功状态，但当前组合缺少可校验的清单。"
            )
        elif raw_status in REPORT_STATUSES:
            result["status"] = raw_status
        return result

    try:
        manifest_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        result["warnings"].append(f"大论文图清单不可读：{exc}")
        return result
    if not isinstance(manifest_raw, Mapping):
        result["warnings"].append("大论文图清单不是有效对象。")
        return result
    manifest = dict(manifest_raw)
    raw_status = str(manifest.get("status", stage.get("status", "failed"))).lower()
    result["status"] = raw_status if raw_status in REPORT_STATUSES else "failed"
    result["failed_outputs"] = _sequence(manifest.get("failed_outputs"))
    result["warnings"].extend(
        str(item) for item in _sequence(manifest.get("warnings"))
        if str(item) not in result["warnings"]
    )

    paths: list[Path] = []
    invalid_count = 0
    for raw in _sequence(manifest.get("plot_paths")):
        path = _safe_manifest_path(raw, output_root=output_root, plot_root=plot_root)
        if path is None:
            invalid_count += 1
            continue
        if path not in paths:
            paths.append(path)
    if invalid_count:
        result["warnings"].append(
            f"已忽略 {invalid_count} 个不属于当前组合、缺失或格式无效的大论文图路径。"
        )

    grouped: dict[Path, dict[str, Path]] = {}
    for path in paths:
        grouped.setdefault(path.with_suffix(""), {})[
            path.suffix.lower().lstrip(".")
        ] = path
    point_records = _sequence(manifest.get("point_records"))
    plots: list[dict[str, Any]] = []
    for base, formats in sorted(grouped.items(), key=lambda item: str(item[0]).casefold()):
        png = formats.get("png")
        if png is None:
            continue
        metadata = _path_metadata(png, plot_root)
        plots.append({
            "title": base.name,
            "png": str(png),
            "formats": {name: str(path) for name, path in sorted(formats.items())},
            "relative_path": png.relative_to(plot_root).as_posix(),
            **metadata,
            "evidence": _point_evidence(png, plot_root, point_records),
        })
    result["plots"] = plots
    result["plot_count"] = len(plots)
    if not plots and result["status"] in {"complete", "partial"}:
        result["status"] = "failed"
        result["warnings"].append("大论文图清单没有可验证的 PNG 预览。")
    return result
