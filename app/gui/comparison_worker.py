"""Qt wrapper for the Qt-free comparison engine."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from analysis.comparison import (
    COMPARISON_COMPLETION_PATH, COMPARISON_REPORT_PATH, ComparisonCancelled,
    ComparisonDatasetResult, ComparisonEngine, comparison_output_lock,
    verify_comparison_dataset,
)
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.result_model import AnalysisStatus
from analysis.resume import comparison_request_json, decode_comparison_request


@dataclass(frozen=True)
class ComparisonRestoreDecision:
    state: str  # pending, runnable, reused
    request: object
    message: str
    publications: dict | None = None


def restore_comparison_request(payload, datasets, *, cancelled=None):
    """Return a durable comparison request only when every source is trusted.

    Comparison configuration is intentionally not part of a dataset's analysis
    identity.  Missing or untrusted dataset evidence leaves it pending instead
    of treating a visible output directory as a completed scientific result.
    """
    request = decode_comparison_request(payload)
    publications = {}
    for dataset_id in (request.reference_dataset_id, *request.comparator_dataset_ids):
        if cancelled is not None and cancelled():
            raise ComparisonCancelled("comparison verification cancelled")
        dataset = datasets.get(dataset_id)
        if dataset is None:
            return ComparisonRestoreDecision("pending", request, f"dataset {dataset_id} is missing")
        try:
            if dataset.dataset_id != dataset_id:
                raise ValueError("dataset identity differs from comparison request")
            publications[dataset_id] = verify_comparison_dataset(dataset)
        except (OSError, ValueError, TypeError, KeyError):
            return ComparisonRestoreDecision("pending", request, f"dataset {dataset_id} is not trusted complete")
    if (request.output_root / COMPARISON_COMPLETION_PATH).is_file():
        engine = ComparisonEngine(request, datasets, cancelled=cancelled, verified_publications=publications)
        if engine.reusable_result():
            return ComparisonRestoreDecision("reused", request, "trusted complete comparison reused")
    return ComparisonRestoreDecision("runnable", request, "trusted datasets released comparison work", publications)


def read_completed_comparison_batch(summary_path, safe_file):
    """Import published sources from one explicitly selected batch summary."""
    root = summary_path.parent.resolve(strict=True)
    summary = safe_file(summary_path, root)
    if summary is None:
        raise ValueError("批量摘要不是可读取的项目文件。")
    data = json.loads(summary.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("items"), list):
        raise ValueError("该文件不是受支持的 AutoGMX 批量摘要。")
    datasets = {}
    used = set()
    for row in data["items"]:
        if not isinstance(row, dict) or row.get("status") != "succeeded":
            continue
        key = str(row.get("dataset_id") or "")
        relative = Path(str(row.get("output_dir") or ""))
        if not key or key in datasets or relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise ValueError("批量摘要含不明确的数据集或输出路径。")
        report = safe_file(root / relative / "analysis_summary.json", root)
        if report is None or report.parent in used:
            continue
        loaded = load_snapshot_or_legacy(report.parent)
        if loaded.status is not AnalysisStatus.SUCCESS or loaded.snapshot is None:
            continue
        used.add(report.parent)
        datasets[key] = ComparisonDatasetResult(key, str(row.get("label") or key),
                                               report.parent, "succeeded", report)
    if len(datasets) < 2:
        raise ValueError("至少需要两套具有可验证发布记录的分析结果。")
    return root, datasets


class ComparisonWorker(QObject):
    started = Signal()
    progress = Signal(str, float)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, request, datasets, cancel_event, *, startup_gate=None) -> None:
        super().__init__()
        self.request = request
        self.datasets = datasets
        self.cancel_event = cancel_event
        self.startup_gate = startup_gate

    def _cancelled(self) -> bool:
        event = self.cancel_event
        checker = getattr(event, "is_set", None)
        if callable(checker):
            return bool(checker())
        return bool(event)

    @Slot()
    def run(self) -> None:
        if self.startup_gate is not None:
            self.startup_gate.wait()
            if self._cancelled():
                self.cancelled.emit("comparison startup cancelled")
                return
        self.started.emit()
        try:
            self.progress.emit("正在验证比较数据集与已有报告…", 0.0)
            decision = restore_comparison_request(
                comparison_request_json(self.request), self.datasets, cancelled=self._cancelled,
            )
            if self._cancelled():
                raise ComparisonCancelled("comparison verification cancelled")
            if decision.state == "pending":
                self.finished.emit({"status": "pending", "message": decision.message})
                return
            if decision.state == "reused":
                self.finished.emit({
                    "status": "reused", "report_path": self.request.output_root / COMPARISON_REPORT_PATH,
                })
                return
            engine = ComparisonEngine(
                self.request,
                self.datasets,
                progress=lambda message, percent: self.progress.emit(message, float(percent)),
                cancelled=self._cancelled,
                verified_publications=decision.publications,
            )
            result = engine.run()
        except ComparisonCancelled as exc:
            self.cancelled.emit(str(exc) or "comparison cancelled")
            return
        except Exception as exc:  # noqa: BLE001 - surfaced to GUI
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class ComparisonColorRerenderWorker(QObject):
    """Rerender completed comparison plots without rediscovering or recomputing data."""

    started = Signal()
    progress = Signal(str, float)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, results, output_root, system_colors, cancel_event, *, startup_gate=None) -> None:
        super().__init__()
        self.results = tuple(results)
        self.output_root = output_root
        self.system_colors = dict(system_colors)
        self.cancel_event = cancel_event
        self.startup_gate = startup_gate

    def _cancelled(self) -> bool:
        checker = getattr(self.cancel_event, "is_set", None)
        return bool(checker()) if callable(checker) else bool(self.cancel_event)

    @Slot()
    def run(self) -> None:
        if self.startup_gate is not None:
            self.startup_gate.wait()
            if self._cancelled():
                self.cancelled.emit("comparison color startup cancelled")
                return
        self.started.emit()
        try:
            from analysis.comparison_plotting import rerender_pairwise_plots
            from analysis.comparison_reporting import write_comparison_report

            self.progress.emit("正在更新比较图形颜色…", 0.2)
            with comparison_output_lock(self.output_root):
                if self._cancelled():
                    raise ComparisonCancelled("comparison color rerender cancelled")
                (self.output_root / COMPARISON_COMPLETION_PATH).unlink(missing_ok=True)
                manifest = rerender_pairwise_plots(
                    self.results,
                    self.output_root,
                    self.system_colors,
                    cancelled=self._cancelled,
                )
                if self._cancelled():
                    raise ComparisonCancelled("comparison color rerender cancelled")
                report_path = write_comparison_report(
                    self.output_root,
                    self.output_root / "comparison_summary.json",
                    manifest,
                    cancelled=self._cancelled,
                )
            self.progress.emit("比较图形颜色已更新。", 1.0)
        except ComparisonCancelled as exc:
            self.cancelled.emit(str(exc) or "comparison color rerender cancelled")
            return
        except Exception as exc:  # noqa: BLE001 - surfaced to GUI
            self.failed.emit(str(exc))
            return
        self.finished.emit({"status": "succeeded", "report_path": report_path, "plot_manifest": manifest})


__all__ = ["ComparisonWorker", "ComparisonColorRerenderWorker"]
