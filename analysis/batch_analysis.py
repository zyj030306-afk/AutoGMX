"""Qt-free state and durable summaries for serial analysis batches."""

from __future__ import annotations

import html
import json
import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import quote


class BatchItemStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class BatchRunItem:
    dataset_id: str
    label: str
    output_dir: Path


@dataclass(frozen=True)
class BatchRunRecord:
    dataset_id: str
    label: str
    output_dir: Path
    status: BatchItemStatus
    started_at: str | None
    finished_at: str | None
    message: str = ""


@dataclass
class AnalysisBatchState:
    items: tuple[BatchRunItem, ...]
    records: list[BatchRunRecord]
    current_index: int = -1
    stop_requested: bool = False

    @classmethod
    def create(cls, items: Sequence[BatchRunItem]) -> AnalysisBatchState:
        """Create a pending queue while preserving the caller's item order."""
        frozen_items = tuple(items)
        dataset_ids: set[str] = set()
        output_dirs: set[Path] = set()
        for item in frozen_items:
            if item.dataset_id in dataset_ids:
                raise ValueError(f"duplicate dataset ID: {item.dataset_id}")
            dataset_ids.add(item.dataset_id)

            resolved_output = Path(item.output_dir).resolve(strict=False)
            if resolved_output in output_dirs:
                raise ValueError(
                    f"duplicate resolved output directory: {resolved_output}",
                )
            output_dirs.add(resolved_output)

        records = [
            BatchRunRecord(
                dataset_id=item.dataset_id,
                label=item.label,
                output_dir=Path(item.output_dir),
                status=BatchItemStatus.PENDING,
                started_at=None,
                finished_at=None,
            )
            for item in frozen_items
        ]
        return cls(items=frozen_items, records=records)

    def begin_next(self) -> BatchRunItem | None:
        """Start exactly the next pending item, or return ``None`` when done."""
        if self.stop_requested:
            return None
        if any(record.status is BatchItemStatus.RUNNING for record in self.records):
            raise RuntimeError("a batch item is already running")

        for index, record in enumerate(self.records):
            if record.status is not BatchItemStatus.PENDING:
                continue
            self.records[index] = replace(
                record,
                status=BatchItemStatus.RUNNING,
                started_at=_now_iso(),
            )
            self.current_index = index
            return self.items[index]
        return None

    def finish_current(
        self,
        status: BatchItemStatus,
        message: str = "",
    ) -> None:
        """Finish the running item with one of the allowed terminal states."""
        allowed = {
            BatchItemStatus.SUCCEEDED,
            BatchItemStatus.FAILED,
            BatchItemStatus.CANCELLED,
        }
        if not isinstance(status, BatchItemStatus) or status not in allowed:
            raise ValueError("finish_current requires a terminal item status")
        if not 0 <= self.current_index < len(self.records):
            raise RuntimeError("there is no running batch item")

        record = self.records[self.current_index]
        if record.status is not BatchItemStatus.RUNNING:
            raise RuntimeError("there is no running batch item")
        self.records[self.current_index] = replace(
            record,
            status=status,
            finished_at=_now_iso(),
            message=str(message),
        )

    def request_stop(self) -> None:
        """Prevent future starts and mark every not-yet-started item skipped."""
        self.stop_requested = True
        stopped_at = _now_iso()
        for index, record in enumerate(self.records):
            if record.status is BatchItemStatus.PENDING:
                self.records[index] = replace(
                    record,
                    status=BatchItemStatus.SKIPPED,
                    finished_at=stopped_at,
                )

    @property
    def skipped_dataset_ids(self) -> tuple[str, ...]:
        return tuple(
            record.dataset_id
            for record in self.records
            if record.status is BatchItemStatus.SKIPPED
        )


def write_batch_summary_atomic(
    root: Path,
    state: AnalysisBatchState,
    item_details: Mapping[str, Mapping[str, object]],
) -> Path:
    """Atomically write the machine-readable summary for every planned item."""
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": _now_iso(),
        "stop_requested": state.stop_requested,
        "counts": _status_counts(state),
        "items": [],
    }
    rows: list[dict[str, Any]] = payload["items"]
    for record in state.records:
        details = _json_safe(item_details.get(record.dataset_id, {}))
        row = dict(details) if isinstance(details, dict) else {}
        row.update(
            {
                "dataset_id": record.dataset_id,
                "label": record.label,
                "output_dir": _portable_output_path(root_path, record.output_dir),
                "status": record.status.value,
                "started_at": record.started_at,
                "finished_at": record.finished_at,
                "message": record.message,
            },
        )
        rows.append(row)

    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return _write_text_atomic(
        root_path / "batch_analysis_summary.json",
        text,
    )


def write_batch_report_atomic(
    root: Path,
    state: AnalysisBatchState,
    item_details: Mapping[str, Mapping[str, object]],
    comparison: Mapping[str, object] | None = None,
) -> Path:
    """Atomically render a movable, local-only HTML summary for the batch."""
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    root_resolved = root_path.resolve(strict=False)
    counts = _status_counts(state)
    rows: list[str] = []

    for record in state.records:
        details = item_details.get(record.dataset_id, {})
        inputs = details.get("inputs", {})
        selected_keys = details.get("selected_keys", ())
        report_path = _safe_item_report_path(
            root_path,
            record.output_dir,
            details.get("report_html"),
        )
        link = "—"
        if report_path is not None:
            href = _root_relative_href(root_resolved, report_path)
            link = f'<a href="{href}">打开组合报告</a>'
        big_thesis = _format_big_thesis_details(
            root_path,
            record.output_dir,
            details,
        )

        rows.append(
            "<tr>"
            f"<td>{_escaped_text(record.dataset_id, root_resolved)}</td>"
            f"<td>{_escaped_text(record.label, root_resolved)}</td>"
            f"<td>{_escaped_text(_status_label(record.status), root_resolved)}</td>"
            f"<td>{_escaped_text(_portable_output_path(root_path, record.output_dir), root_resolved)}</td>"
            f"<td>{_format_inputs(inputs, root_resolved)}</td>"
            f"<td>{_format_selected_keys(selected_keys, root_resolved)}</td>"
            f"<td>{_format_multimer_details(details, root_resolved)}</td>"
            f"<td>{_escaped_text(record.message or '—', root_resolved)}</td>"
            f"<td>{link}</td>"
            f"<td>{big_thesis}</td>"
            "</tr>"
        )

    comparison_section = (
        _format_comparison_details(root_path, comparison)
        if isinstance(comparison, Mapping) and comparison else ""
    )
    document = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>批量分析汇总报告</title>
<style>
body {{ font-family: sans-serif; margin: 2rem; color: #202124; }}
h1 {{ margin-bottom: .5rem; }}
.counts {{ display: flex; gap: 1rem; flex-wrap: wrap; margin: 1rem 0; }}
.counts span {{ border: 1px solid #c9cdd3; border-radius: .35rem; padding: .4rem .7rem; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border: 1px solid #c9cdd3; padding: .5rem; text-align: left; vertical-align: top; }}
th {{ background: #f4f6f8; }}
ul {{ margin: 0; padding-left: 1.2rem; }}
</style>
</head>
<body>
<h1>批量分析汇总报告</h1>
<div class="counts">
<span>成功 {succeeded}</span>
<span>失败 {failed}</span>
<span>取消 {cancelled}</span>
<span>跳过 {skipped}</span>
</div>
<table>
<thead><tr><th>组合 ID</th><th>组合名称</th><th>状态</th><th>输出目录</th><th>输入文件</th><th>所选氨基酸</th><th>多聚体处理</th><th>错误摘要</th><th>图文报告</th><th>大论文图</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>
{comparison_section}
</body>
</html>
""".format(
        rows="\n".join(rows),
        comparison_section=comparison_section,
        **counts,
    )

    return _write_text_atomic(
        root_path / "batch_analysis_report.html",
        document,
    )


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _status_counts(state: AnalysisBatchState) -> dict[str, int]:
    return {
        "succeeded": sum(
            record.status is BatchItemStatus.SUCCEEDED for record in state.records
        ),
        "failed": sum(
            record.status is BatchItemStatus.FAILED for record in state.records
        ),
        "cancelled": sum(
            record.status is BatchItemStatus.CANCELLED for record in state.records
        ),
        "skipped": sum(
            record.status is BatchItemStatus.SKIPPED for record in state.records
        ),
    }


def _status_label(status: BatchItemStatus) -> str:
    return {
        BatchItemStatus.PENDING: "等待中",
        BatchItemStatus.RUNNING: "运行中",
        BatchItemStatus.SUCCEEDED: "成功",
        BatchItemStatus.FAILED: "失败",
        BatchItemStatus.CANCELLED: "取消",
        BatchItemStatus.SKIPPED: "跳过",
    }[status]


def _portable_output_path(root: Path, output_dir: Path) -> str:
    root_resolved = Path(root).resolve(strict=False)
    output_resolved = Path(output_dir).resolve(strict=False)
    try:
        relative = output_resolved.relative_to(root_resolved)
    except ValueError:
        return Path(output_dir).name or "[批量目录外]"
    text = relative.as_posix()
    return text if text != "." else "."


def _json_safe(value: object) -> object:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_safe(item) for item in value]
    return str(value)


def _format_inputs(value: object, root: Path) -> str:
    if isinstance(value, Mapping):
        if not value:
            return "—"
        items = "".join(
            "<li>"
            f"{_escaped_text(key, root)}：{_escaped_text(item, root)}"
            "</li>"
            for key, item in value.items()
        )
        return f"<ul>{items}</ul>"
    if value in (None, ""):
        return "—"
    return _escaped_text(value, root)


def _format_selected_keys(value: object, root: Path) -> str:
    if value in (None, ""):
        return "—"
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        if not value:
            return "—"
        items = "".join(
            f"<li>{_escaped_text(item, root)}</li>" for item in value
        )
        return f"<ul>{items}</ul>"
    return _escaped_text(value, root)


def _format_multimer_details(
    details: Mapping[str, object],
    root: Path,
) -> str:
    if details.get("multimer_mode") is not True:
        return "关闭"
    rows = (
        ("模式", "开启"),
        ("蛋白链数", details.get("detected_protein_chain_count", "未知")),
        ("检测来源", details.get("multimer_detection_source", "unavailable")),
        ("聚合组", details.get("aggregate_group", "Multimer_Aggregate")),
        (
            "聚合指纹",
            details.get("multimer_aggregate_fingerprint")
            or details.get("aggregate_fingerprint")
            or "未知",
        ),
        ("PBC 流程", details.get("pbc_pipeline", "未知")),
    )
    items = "".join(
        f"<li>{_escaped_text(label, root)}：{_escaped_text(value, root)}</li>"
        for label, value in rows
    )
    return f"<ul>{items}</ul>"


def _format_big_thesis_details(
    root: Path,
    item_output: Path,
    details: Mapping[str, object],
) -> str:
    """Render status/count and safe links without embedding batch images."""

    status = str(details.get("big_thesis_status") or "not_requested")
    try:
        count = max(0, int(details.get("big_thesis_plot_count") or 0))
    except (TypeError, ValueError, OverflowError):
        count = 0
    lines = [
        f"状态：{_escaped_text(status, Path(root))}",
        f"图数量：{count}；已验证图文件：{count}",
    ]
    directory = _safe_item_path(
        root,
        item_output,
        details.get("big_thesis_directory"),
        require_directory=True,
    )
    manifest = _safe_item_path(
        root,
        item_output,
        details.get("big_thesis_manifest"),
        require_directory=False,
    )
    links: list[str] = []
    if directory is not None:
        links.append(
            f'<a href="{_root_relative_href(root, directory)}">打开图目录</a>'
        )
    if manifest is not None:
        links.append(
            f'<a href="{_root_relative_href(root, manifest)}">打开图清单</a>'
        )
    if links:
        lines.append("｜".join(links))
    return "<br>".join(lines)


def _format_comparison_details(
    root: Path,
    comparison: Mapping[str, object],
) -> str:
    """Render caller-supplied Comparison metadata without inspecting results."""

    root_path = Path(root)
    status = _escaped_metadata_text(comparison.get("status", "—"), root_path)
    reference = _escaped_metadata_text(
        comparison.get("reference", "—"), root_path,
    )
    raw_comparators = comparison.get("comparators", ())
    if (
        isinstance(raw_comparators, Sequence)
        and not isinstance(raw_comparators, (str, bytes, bytearray))
    ):
        comparators = [
            _escaped_metadata_text(value, root_path)
            for value in raw_comparators
        ]
    elif raw_comparators in (None, ""):
        comparators = []
    else:
        comparators = [_escaped_metadata_text(raw_comparators, root_path)]
    comparator_text = "、".join(comparators) if comparators else "—"

    report = _safe_root_file_path(root_path, comparison.get("report_html"))
    report_link = ""
    if report is not None:
        report_link = (
            '<p><a href="'
            + _root_relative_href(root_path, report)
            + '">打开比较报告</a></p>'
        )
    return (
        '<section class="comparative-analysis">'
        "<h2>Comparative Analysis</h2>"
        "<dl>"
        f"<dt>Reference</dt><dd>{reference}</dd>"
        f"<dt>Comparators</dt><dd>{comparator_text}</dd>"
        f"<dt>status</dt><dd>{status}</dd>"
        "</dl>"
        f"{report_link}"
        "</section>"
    )


def _escaped_metadata_text(value: object, root: Path) -> str:
    """Escape display text while suppressing cross-platform paths and URIs."""

    text = str(value)
    root_resolved = Path(root).resolve(strict=False)
    for root_text in sorted(
        {str(root_resolved), root_resolved.as_posix()},
        key=len,
        reverse=True,
    ):
        if root_text:
            text = re.sub(
                re.escape(root_text),
                ".",
                text,
                flags=re.IGNORECASE if os.name == "nt" else 0,
            )
    text = _redact_metadata_references(text)
    return html.escape(text, quote=True)


_URI_REFERENCE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
_FILE_URI_REFERENCE = re.compile(r"(?i)file:(?=[\\/])")
_WINDOWS_DRIVE_REFERENCE = re.compile(r"(?i)[A-Za-z]:[\\/]")
_UNC_REFERENCE = re.compile(
    r"(?:\\\\[^\\/\s]+[\\/]|(?<![A-Za-z0-9_.-])//[^/\s]+/)"
)
_POSIX_ABSOLUTE_ROOTS = frozenset(
    {
        "applications",
        "bin",
        "boot",
        "data",
        "dev",
        "etc",
        "home",
        "lib",
        "lib64",
        "media",
        "mnt",
        "opt",
        "private",
        "proc",
        "root",
        "run",
        "sbin",
        "srv",
        "sys",
        "tmp",
        "usr",
        "users",
        "var",
        "volumes",
        "workspace",
    }
)
_POSIX_DELIMITERS = frozenset("\"'([{=:;,（【，：；")


def _is_cjk(character: str) -> bool:
    return (
        "\u3400" <= character <= "\u4dbf"
        or "\u4e00" <= character <= "\u9fff"
        or "\uf900" <= character <= "\ufaff"
    )


def _contains_metadata_reference(text: str) -> bool:
    """Return whether a free-text field contains a trusted URI/path signature."""

    if any(
        pattern.search(text)
        for pattern in (
            _URI_REFERENCE,
            _FILE_URI_REFERENCE,
            _WINDOWS_DRIVE_REFERENCE,
            _UNC_REFERENCE,
        )
    ):
        return True

    for index, character in enumerate(text):
        if character != "/" or text.startswith("//", index):
            continue
        following = text[index + 1] if index + 1 < len(text) else ""
        if not following or following.isspace() or following == ">":
            continue
        previous = text[index - 1] if index else ""
        if previous == "<":
            continue
        if (
            not previous
            or previous.isspace()
            or previous in _POSIX_DELIMITERS
            or _is_cjk(previous)
        ):
            return True

        component_match = re.match(r"[A-Za-z0-9._-]+", text[index + 1 :])
        if (
            component_match is not None
            and component_match.group(0).lower() in _POSIX_ABSOLUTE_ROOTS
        ):
            # An ASCII-adjacent slash is ambiguous with labels such as A/B/C.
            # Only well-known absolute filesystem roots are trusted here.
            return True
    return False


def _redact_metadata_references(text: str) -> str:
    """Conservatively redact a field containing an external URI or path.

    Free text cannot reliably delimit paths that contain spaces. Once a trusted
    absolute-reference signature is found, redacting the complete field avoids
    leaking a suffix or accidentally treating adjacent label text as a URI.
    """

    return "[redacted]" if _contains_metadata_reference(text) else text


def _root_relative_href(root: Path, target: Path) -> str:
    relative_url = target.resolve().relative_to(Path(root).resolve()).as_posix()
    return html.escape(quote(relative_url, safe="/"), quote=True)


def _escaped_text(value: object, root: Path) -> str:
    text = str(value)
    root_texts = {
        str(root.resolve(strict=False)),
        root.resolve(strict=False).as_posix(),
    }
    for root_text in sorted(root_texts, key=len, reverse=True):
        if not root_text:
            continue
        flags = re.IGNORECASE if os.name == "nt" else 0
        text = re.sub(re.escape(root_text), ".", text, flags=flags)
    return html.escape(text, quote=True)


def _safe_item_report_path(
    root: Path,
    output_dir: Path,
    raw_report: object,
) -> Path | None:
    return _safe_item_path(
        root,
        output_dir,
        raw_report,
        require_directory=False,
    )


def _safe_root_file_path(root: Path, raw_path: object) -> Path | None:
    """Validate an existing root-contained regular file without reparse links."""

    if not isinstance(raw_path, (str, os.PathLike)):
        return None
    try:
        target = Path(raw_path)
    except (OSError, TypeError, ValueError):
        return None
    if not target.is_absolute():
        target = Path(root) / target

    root_lexical = Path(os.path.abspath(root))
    target_lexical = Path(os.path.abspath(target))
    try:
        relative_target = target_lexical.relative_to(root_lexical)
    except ValueError:
        return None

    chain = [root_lexical]
    current = root_lexical
    for part in relative_target.parts:
        current = current / part
        chain.append(current)
    if any(_is_link_or_reparse(component) for component in chain):
        return None

    try:
        root_resolved = root_lexical.resolve(strict=True)
        target_resolved = target_lexical.resolve(strict=True)
        target_resolved.relative_to(root_resolved)
        target_stat = target_resolved.stat()
    except (OSError, RuntimeError, ValueError):
        return None
    if not stat.S_ISREG(target_stat.st_mode):
        return None
    return target_resolved


def _safe_item_path(
    root: Path,
    output_dir: Path,
    raw_path: object,
    *,
    require_directory: bool,
) -> Path | None:
    """Validate an existing item-owned file or directory without links."""

    if not isinstance(raw_path, (str, os.PathLike)):
        return None
    try:
        report = Path(raw_path)
    except (OSError, TypeError, ValueError):
        return None
    if not report.is_absolute():
        report = Path(root) / report

    root_lexical = Path(os.path.abspath(root))
    output_lexical = Path(os.path.abspath(output_dir))
    report_lexical = Path(os.path.abspath(report))
    try:
        relative_output = output_lexical.relative_to(root_lexical)
        relative_report = report_lexical.relative_to(output_lexical)
    except ValueError:
        return None

    chain = [root_lexical]
    current = root_lexical
    for part in relative_output.parts:
        current = current / part
        chain.append(current)
    for part in relative_report.parts:
        current = current / part
        chain.append(current)
    if any(_is_link_or_reparse(component) for component in chain):
        return None

    try:
        root_resolved = root_lexical.resolve(strict=True)
        output_resolved = output_lexical.resolve(strict=True)
        report_resolved = report_lexical.resolve(strict=True)
        output_resolved.relative_to(root_resolved)
        report_resolved.relative_to(output_resolved)
        report_stat = report_resolved.stat()
    except (OSError, RuntimeError, ValueError):
        return None
    if require_directory:
        if not stat.S_ISDIR(report_stat.st_mode):
            return None
    elif not stat.S_ISREG(report_stat.st_mode):
        return None
    return report_resolved


def _is_link_or_reparse(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        result = path.lstat()
    except (OSError, RuntimeError):
        return True
    attributes = getattr(result, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(reparse_flag and attributes & reparse_flag)


def _write_text_atomic(destination: Path, text: str) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
    return destination
