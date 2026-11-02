"""Qt wrapper for the Qt-free comparison engine."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from analysis.comparison import ComparisonCancelled, ComparisonEngine
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.result_model import AnalysisStatus
from analysis.resume import decode_comparison_request


@dataclass(frozen=True)
class ComparisonRestoreDecision:
    state: str  # pending, runnable, reused
    request: object
    message: str


def restore_comparison_request(payload, datasets):
    """Return a durable comparison request only when every source is trusted.

    Comparison configuration is intentionally not part of a dataset's analysis
    identity.  Missing or untrusted dataset evidence leaves it pending instead
    of treating a visible output directory as a completed scientific result.
    """
    request = decode_comparison_request(payload)
    required = (request.reference_dataset_id, *request.comparator_dataset_ids)
    for dataset_id in required:
        dataset = datasets.get(dataset_id) if hasattr(datasets, "get") else None
        if dataset is None:
            return ComparisonRestoreDecision("pending", request, f"dataset {dataset_id} is missing")
        loaded = load_snapshot_or_legacy(dataset.output_dir)
        if loaded.status is not AnalysisStatus.SUCCESS or loaded.snapshot is None:
            return ComparisonRestoreDecision("pending", request, f"dataset {dataset_id} is not trusted complete")
    root = Path(request.output_root)
    request_path, summary_path, report_path = (
        root / "comparison_request.json", root / "comparison_summary.json",
        root / "COMPARISON_REPORT.md",
    )
    try:
        saved = json.loads(request_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        saved = None
    expected = dict(payload)
    expected["output_root"] = "."
    if saved == expected and summary_path.is_file() and report_path.is_file():
        return ComparisonRestoreDecision("reused", request, "trusted complete comparison reused")
    return ComparisonRestoreDecision("runnable", request, "trusted datasets released comparison work")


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
            engine = ComparisonEngine(
                self.request,
                self.datasets,
                progress=lambda message, percent: self.progress.emit(message, float(percent)),
                cancelled=self._cancelled,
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
            manifest = rerender_pairwise_plots(
                self.results,
                self.output_root,
                self.system_colors,
                cancelled=self._cancelled,
            )
            if self._cancelled():
                raise ComparisonCancelled("comparison color rerender cancelled")
            summary_path = self.output_root / "comparison_summary.json"
            report_path = write_comparison_report(
                self.output_root,
                summary_path,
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
