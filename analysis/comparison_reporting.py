"""Self-contained, path-safe HTML reporting for comparison outputs."""

from __future__ import annotations

import html
import json
import math
import os
import re
import stat
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from analysis.comparison import COMPARISON_REPORT_PATH, ComparisonCancelled, ComparisonResult


def _check_cancelled(cancelled: Callable[[], object] | None) -> None:
    if cancelled is not None and cancelled():
        raise ComparisonCancelled("comparison report cancelled")


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _is_link_or_reparse(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction) and is_junction():
        return True
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _has_link_component(path: Path, root: Path) -> bool:
    candidate = Path(os.path.abspath(path))
    boundary = Path(os.path.abspath(root))
    while True:
        if candidate.exists() and _is_link_or_reparse(candidate):
            return True
        if candidate == boundary:
            return False
        if candidate.parent == candidate or not _inside(candidate, boundary):
            return True
        candidate = candidate.parent


def _safe_plot_path(raw: object, output_root: Path) -> Path | None:
    if not isinstance(raw, (str, os.PathLike)):
        return None
    text = os.fspath(raw).strip()
    if not text:
        return None
    relative = Path(text)
    lexical = Path(os.path.abspath(relative if relative.is_absolute() else output_root / relative))
    root = Path(os.path.abspath(output_root))
    resolved_root = root.resolve(strict=False)
    resolved = lexical.resolve(strict=False)
    if (
        not _inside(resolved, resolved_root)
        or _has_link_component(lexical, root)
        or not resolved.is_file()
        or resolved.suffix.casefold() not in {".png", ".svg", ".pdf", ".tiff", ".csv"}
    ):
        return None
    try:
        if not stat.S_ISREG(resolved.stat().st_mode):
            return None
    except OSError:
        return None
    return resolved


def _manifest_paths(value: object) -> list[object]:
    if isinstance(value, Mapping):
        paths: list[object] = []
        for child in value.values():
            paths.extend(_manifest_paths(child))
        return paths
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        paths = []
        for child in value:
            paths.extend(_manifest_paths(child))
        return paths
    return [value]


def _redact_text(value: object, output_root: Path) -> str:
    text = str(value if value is not None else "")
    roots = {
        str(Path(output_root).resolve(strict=False)),
        str(Path(output_root).parent.resolve(strict=False)),
    }
    for root in sorted(roots, key=len, reverse=True):
        for form in {
            root,
            root.replace("\\", "/"),
            root.replace("\\", "\\\\"),
        }:
            text = text.replace(form, "[local output]")
    text = re.sub(r"https?://\S+", "[external URL omitted]", text, flags=re.IGNORECASE)
    text = re.sub(r"\bbetter\s*/\s*worse\b", "value ranking", text, flags=re.IGNORECASE)
    return html.escape(text, quote=True)


def _summary_mapping(summary: object) -> dict[str, object]:
    if isinstance(summary, (str, os.PathLike)):
        try:
            loaded = json.loads(Path(summary).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return {"warnings": ["Comparison summary could not be read."], "metrics": {}}
        return dict(loaded) if isinstance(loaded, Mapping) else {"metrics": {}}
    if isinstance(summary, Mapping):
        return dict(summary)
    if isinstance(summary, Sequence) and not isinstance(summary, (str, bytes, bytearray)):
        results = [item for item in summary if isinstance(item, ComparisonResult)]
        grouped: dict[str, list[dict[str, object]]] = {}
        for result in results:
            grouped.setdefault(result.key.identity, []).append({
                "metric": result.key.metric,
                "target": result.key.target,
                "output_kind": result.key.output_kind,
                "unit": result.key.unit,
                "reference_dataset": result.reference_dataset_id,
                "comparator_dataset": result.comparator_dataset_id,
                "reference_mean": result.reference_mean,
                "comparator_mean": result.comparator_mean,
                "percentage_change": result.percentage_change,
                "status": result.status,
                "warning": result.warning,
                "metadata": result.metadata,
            })
        reference = results[0].reference_dataset_id if results else ""
        comparators = list(dict.fromkeys(item.comparator_dataset_id for item in results))
        return {
            "request": {
                "reference_dataset_id": reference,
                "comparator_dataset_ids": comparators,
            },
            "reference": {"dataset_id": reference},
            "comparators": [{"dataset_id": value} for value in comparators],
            "metrics": grouped,
            "warnings": list(dict.fromkeys(item.warning for item in results if item.warning)),
            "limitations": [
                "描述性比较不构成显著性检验。",
                "差异方向不作优劣或结合亲和力结论。",
            ],
        }
    return {"metrics": {}, "warnings": ["Comparison summary is unavailable."]}


def _mapping(value: object) -> dict[str, object]:
    return dict(value) if isinstance(value, Mapping) else {}


def _sequence(value: object) -> list[object]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return list(value)
    return []


def _metric_rows(summary: Mapping[str, object]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    metrics = _mapping(summary.get("metrics"))
    for identity, raw_rows in metrics.items():
        for raw in _sequence(raw_rows):
            row = _mapping(raw)
            row.setdefault("identity", identity)
            rows.append(row)
    return rows


def _number(value: object) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return "—"
    return f"{number:.6g}" if math.isfinite(number) else "—"


def _direction(row: Mapping[str, object]) -> str:
    if str(row.get("status", "")) != "ok":
        return "—"
    try:
        change = float(row.get("percentage_change"))
    except (TypeError, ValueError, OverflowError):
        return "接近 Reference" if row.get("reference_mean") == row.get("comparator_mean") else "—"
    if not math.isfinite(change):
        return "—"
    if change > 0:
        return "高于 Reference"
    if change < 0:
        return "低于 Reference"
    return "接近 Reference"


def _dataset_name(value: object, output_root: Path) -> str:
    item = _mapping(value)
    label = item.get("label") or item.get("dataset_id") or "unavailable"
    status = item.get("status")
    suffix = f" ({status})" if status else ""
    return _redact_text(f"{label}{suffix}", output_root)


def _sampling_text(row: Mapping[str, object], output_root: Path) -> str:
    metadata = _mapping(row.get("metadata"))
    sampling = _mapping(metadata.get("sampling"))
    if not sampling:
        return "not recorded"
    selected = {
        key: sampling.get(key)
        for key in ("status", "reference", "comparator", "warning", "reason")
        if key in sampling
    }
    try:
        text = json.dumps(selected, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        text = str(selected)
    return _redact_text(text, output_root)


def _render_html(
    output_root: Path,
    summary: Mapping[str, object],
    safe_plots: Sequence[Path],
) -> str:
    request = _mapping(summary.get("request"))
    reference = _mapping(summary.get("reference")) or {
        "dataset_id": request.get("reference_dataset_id", "unavailable")
    }
    comparators = [_mapping(item) for item in _sequence(summary.get("comparators"))]
    if not comparators:
        comparators = [
            {"dataset_id": item}
            for item in _sequence(request.get("comparator_dataset_ids"))
        ]
    rows = _metric_rows(summary)
    report_dir = output_root / "report"
    plot_items = []
    for path in safe_plots:
        href = Path(os.path.relpath(path, report_dir)).as_posix()
        plot_items.append(
            f'<li><a href="{html.escape(href, quote=True)}">'
            f'{_redact_text(path.stem, output_root)}</a></li>'
        )
    table_rows = []
    sampling_rows = []
    provenance_rows = []
    for row in rows:
        provenance = _mapping(_mapping(row.get("metadata")).get("provenance"))
        if provenance:
            provenance_rows.append(
                "<li><code>" + _redact_text(
                    json.dumps(provenance, ensure_ascii=False, sort_keys=True, default=str),
                    output_root,
                ) + "</code></li>"
            )
        cells = (
            row.get("metric", row.get("identity", "")),
            row.get("target", ""),
            row.get("comparator_dataset", ""),
            _number(row.get("reference_mean")),
            _number(row.get("comparator_mean")),
            _number(row.get("percentage_change")),
            row.get("status", "unavailable"),
            _direction(row),
            row.get("warning") or "",
        )
        table_rows.append(
            "<tr>" + "".join(f"<td>{_redact_text(cell, output_root)}</td>" for cell in cells) + "</tr>"
        )
        sampling_rows.append(
            "<li><strong>"
            + _redact_text(
                f"{row.get('metric', row.get('identity', 'metric'))} / "
                f"{row.get('target', '')} / {row.get('comparator_dataset', '')}",
                output_root,
            )
            + ":</strong> "
            + _sampling_text(row, output_root)
            + "</li>"
        )
    warnings = [_redact_text(item, output_root) for item in _sequence(summary.get("warnings"))]
    for row in rows:
        if row.get("warning"):
            escaped = _redact_text(row["warning"], output_root)
            if escaped not in warnings:
                warnings.append(escaped)
    limitations = [_redact_text(item, output_root) for item in _sequence(summary.get("limitations"))]
    if not limitations:
        limitations = [
            "描述性比较不构成显著性检验。",
            "差异方向不作优劣或结合亲和力结论。",
        ]
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>比较报告 / Comparison report</title>
<style>body{font-family:Arial,"Microsoft YaHei",sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#222}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccc;padding:.45rem;text-align:left;vertical-align:top}th{background:#f2f2f2}code{white-space:pre-wrap;word-break:break-word}.status{font-weight:600}li{margin:.3rem 0}</style></head><body>
<h1>比较报告 / Comparison report</h1>
<h2>参考数据集 / Reference</h2><p>""" + _dataset_name(reference, output_root) + """</p>
<h2>比较数据集 / Comparators</h2><ul>""" + "".join(f"<li>{_dataset_name(item, output_root)}</li>" for item in comparators) + """</ul>
<h2>指标结果 / Metric results</h2><table><thead><tr><th>指标 / Metric</th><th>目标 / Target</th><th>比较数据集 / Comparator</th><th>Reference 均值</th><th>Comparator 均值</th><th>变化 (%)</th><th>状态 / Status</th><th>方向 / Direction</th><th>警告 / Warning</th></tr></thead><tbody>""" + "".join(table_rows) + """</tbody></table>
<h2>采样信息 / Sampling</h2><ul>""" + ("".join(sampling_rows) or "<li>未记录 / not recorded</li>") + """</ul>
<h2>来源记录 / Source provenance</h2><ul>""" + ("".join(provenance_rows) or "<li>未记录 / not recorded</li>") + """</ul>
<h2>图形 / Plots</h2><ul>""" + ("".join(plot_items) or "<li>没有可验证的图形文件。</li>") + """</ul>
<h2>警告 / Warnings</h2><ul>""" + ("".join(f"<li>{item}</li>" for item in warnings) or "<li>无已记录警告。</li>") + """</ul>
<h2>局限性 / Limitations</h2><ul>""" + "".join(f"<li>{item}</li>" for item in limitations) + """</ul>
</body></html>
"""


def write_comparison_report(
    output_root: Path,
    summary: object,
    plot_manifest: object,
    *,
    cancelled: Callable[[], object] | None = None,
) -> Path:
    """Write ``comparison/report/comparison_report.html`` without unsafe links."""
    _check_cancelled(cancelled)
    requested_root = Path(output_root)
    root = Path(os.path.abspath(requested_root))
    if root.exists() and _is_link_or_reparse(root):
        raise ValueError("comparison output root must not be a link or reparse point")
    payload = _summary_mapping(summary)
    _check_cancelled(cancelled)
    safe_plots: list[Path] = []
    for raw in _manifest_paths(plot_manifest):
        _check_cancelled(cancelled)
        candidate = _safe_plot_path(raw, root)
        if candidate is not None and candidate not in safe_plots:
            safe_plots.append(candidate)
    safe_plots.sort(key=lambda path: path.relative_to(root.resolve(strict=False)).as_posix().casefold())
    target = Path(COMPARISON_REPORT_PATH)
    report_dir = root / target.parent
    if _has_link_component(report_dir, root):
        raise ValueError("comparison report directory is unsafe")
    _check_cancelled(cancelled)
    report_dir.mkdir(parents=True, exist_ok=True)
    if _has_link_component(report_dir, root):
        raise ValueError("comparison report directory contains a link or reparse point")
    document = _render_html(root, payload, safe_plots)
    _check_cancelled(cancelled)
    path = root / target
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=report_dir,
            prefix=".comparison_report.", suffix=".tmp", delete=False,
        ) as handle:
            temporary = handle.name
            handle.write(document)
            handle.flush()
            os.fsync(handle.fileno())
        _check_cancelled(cancelled)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return requested_root / target
