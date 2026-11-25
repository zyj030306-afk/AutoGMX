"""End-to-end trusted comparison across sibling scientific input trees."""

import json
from pathlib import Path
import sys
import threading
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QThread

from analysis.batch_analysis import BatchItemStatus
from analysis.comparison import ComparisonDatasetResult, ComparisonEngine, ComparisonRequest
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.resume import comparison_request_json
from app.gui import comparison_worker, main_window

sys.path.insert(0, str(Path(__file__).parent))
from test_analysis_trust_standalone_v0614 import (  # noqa: E402
    _TrustRunner,
    _patch_coordinator,
    _synthetic_gro,
)

app = QApplication.instance() or QApplication([])


def _publish_dataset(project, dataset_id, input_tree, tpr_bytes, xtc_bytes, selection):
    from analysis import standalone as sa

    source = project / input_tree / "06_em"
    source.mkdir(parents=True)
    gro = source / "em.gro"
    gro.write_text(_synthetic_gro(), encoding="utf-8")
    tpr = source / "em.tpr"
    tpr.write_bytes(tpr_bytes)
    xtc = source / "em.xtc"
    xtc.write_bytes(xtc_bytes)
    inputs = sa.discover_inputs([gro, tpr, xtc])
    output = project / "any" / f"13_{dataset_id}"
    sa.run_standalone_analysis(
        inputs, output, selection, runner=_TrustRunner(), max_analysis_frames=0,
        rmsd_reference_mode="tpr",
    )
    assert load_snapshot_or_legacy(output).status.value == "SUCCESS"
    return ComparisonDatasetResult(
        dataset_id=dataset_id, label=dataset_id, output_dir=output,
        status=BatchItemStatus.SUCCEEDED.value,
        summary_path=output / "analysis_summary.json",
    )


class _Signal:
    def __init__(self):
        self._callbacks = []

    def connect(self, callback):
        self._callbacks.append(callback)

    def emit(self, *args):
        for callback in tuple(self._callbacks):
            callback(*args)


class _ScheduledWorker:
    def __init__(self, request, datasets, cancel_event):
        self.request = request
        self.datasets = datasets
        self.cancel_event = cancel_event
        self.started = _Signal()
        self.progress = _Signal()
        self.finished = _Signal()
        self.failed = _Signal()
        self.cancelled = _Signal()

    def moveToThread(self, _thread):
        pass

    def run(self):
        pass

    def deleteLater(self):
        pass


class _ScheduledThread:
    def __init__(self, _parent=None):
        self.started = _Signal()
        self.finished = _Signal()
        self.started_count = 0

    def start(self):
        self.started_count += 1
        self.started.emit()

    def isRunning(self):
        return self.started_count > 0

    def isFinished(self):
        return False

    def quit(self):
        pass

    def setProperty(self, *_args):
        pass

    def deleteLater(self):
        pass


def _scheduled_gui_launch(monkeypatch, root, datasets, request):
    """Drive the same finalize→queued launch→worker constructor used by the GUI."""
    from types import SimpleNamespace
    from app.gui.main_window import AnalysisBatchJob

    callbacks = []
    workers = []
    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda _ms, callback: callbacks.append(callback))
    page = main_window.AnalysisPage()
    callbacks.clear()
    monkeypatch.setattr(page, "isVisible", lambda: True)
    monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)
    monkeypatch.setattr(page, "_start_next_batch_job", lambda: None)
    monkeypatch.setattr(main_window, "QThread", _ScheduledThread)

    def capture_worker(*args):
        worker = _ScheduledWorker(*args)
        workers.append(worker)
        return worker

    monkeypatch.setattr(main_window, "ComparisonWorker", capture_worker)
    page.comparison_panel.auto_compare_checkbox.setChecked(True)
    jobs = tuple(
        AnalysisBatchJob(
            dataset=SimpleNamespace(dataset_id=dataset_id, label=dataset_id),
            inputs=None, output_dir=datasets[dataset_id].output_dir,
            standard_selection=(), residue_request=None, big_thesis_request=None,
            big_thesis_only=False, details={}, start_ns=0.0, end_ns=None,
            gmx="gmx", language="zh", animation_max_frames=0,
            animation_fps=20, max_analysis_frames=0, rmsd_reference_mode="auto",
            analysis_cpu_threads=0, generate_complex_only=False,
        )
        for dataset_id in (request.reference_dataset_id, *request.comparator_dataset_ids)
    )
    page._start_batch(jobs, request)
    for _ in jobs:
        assert page._batch_state.begin_next() is not None
        page._batch_state.finish_current(BatchItemStatus.SUCCEEDED)
    assert page._comparison_non_start_reason(request, datasets, False) is None
    page._finalize_batch()
    assert len(callbacks) == 1
    callbacks.pop(0)()
    assert len(workers) == 1
    worker = workers[0]
    assert worker.request == request
    assert {
        key: str(value.output_dir) for key, value in worker.datasets.items()
    } == {key: str(value.output_dir) for key, value in datasets.items()}
    assert page._comparison_status == "running"
    # The test worker is synchronous and deliberately does not own a native
    # QThread; clear GUI references before deferred Qt destruction.
    page._comparison_thread = None
    page._comparison_worker = None
    page._comparison_cancel_event = None
    page._analysis_eta_timer.stop()
    page.deleteLater()
    return worker


def test_reference_and_comparators_reach_trusted_auto_and_manual_comparison(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch)
    project = tmp_path / "project"
    datasets = {
        "ref": _publish_dataset(project, "ref", Path("ref") / "input", b"ref tpr", b"ref xtc", ["rmsf", "rmsd"]),
        "wt": _publish_dataset(project, "wt", Path("wt") / "input", b"wt tpr", b"wt xtc", ["rmsf"]),
        "M5": _publish_dataset(project, "M5", Path("M5") / "input", b"M5 tpr", b"M5 xtc", ["rmsd"]),
    }
    request = ComparisonRequest(
        "ref", ("wt", "M5"), ("rmsd", "rmsf"),
        project / "any" / "comparison-auto", bootstrap_replicates=20,
    )

    worker_args = _scheduled_gui_launch(monkeypatch, project, datasets, request)
    worker_results = []
    worker_errors = []
    actual_worker = comparison_worker.ComparisonWorker(
        worker_args.request, worker_args.datasets, False,
    )
    actual_worker.finished.connect(worker_results.append)
    actual_worker.failed.connect(worker_errors.append)
    actual_worker.run()
    assert not worker_errors
    (automatic,) = worker_results
    assert automatic.status == "succeeded"
    assert automatic.summary_path and automatic.summary_path.is_file()
    assert automatic.summary_path.parent == request.output_root
    automatic_statuses = {
        (row.key.metric, row.comparator_dataset_id): row.status
        for row in automatic.results
    }
    assert automatic_statuses[("rmsf", "wt")] == "ok"
    assert automatic_statuses[("rmsd", "M5")] == "ok"
    assert automatic_statuses[("rmsd", "wt")] == "missing_comparator"
    assert automatic_statuses[("rmsf", "M5")] == "missing_comparator"
    summary = json.loads(automatic.summary_path.read_text(encoding="utf-8"))
    assert summary["metrics"]
    assert (request.output_root / "comparison_summary.csv").stat().st_size > 0
    assert (request.output_root / "plot_manifest.json").stat().st_size > 0
    assert (request.output_root / "report/comparison_report.html").stat().st_size > 0
    assert list(request.output_root.rglob("top_changed.csv"))
    payload = comparison_request_json(request)
    assert comparison_worker.restore_comparison_request(payload, datasets).state == "reused"
    actual_worker.run()
    assert worker_results[-1] == {"status": "reused", "report_path": automatic.report_path}

    changed = _publish_dataset(
        project / "alternate", "wt", Path("input"), b"new wt tpr", b"new wt xtc", ["rmsf"],
    )
    changed_datasets = {**datasets, "wt": changed}
    assert comparison_worker.restore_comparison_request(payload, changed_datasets).state == "runnable"
    automatic.report_path.write_text("damaged report", encoding="utf-8")
    assert comparison_worker.restore_comparison_request(payload, datasets).state == "runnable"

    # Manual comparison uses the same engine and trusted-publication loader,
    # but writes to its own destination rather than reusing the auto result.
    manual_request = ComparisonRequest(
        "ref", ("wt", "M5"), ("rmsf",),
        project / "any" / "comparison-manual", bootstrap_replicates=20,
    )
    manual = ComparisonEngine(manual_request, worker_args.datasets).run()
    assert manual.status == "succeeded"
    assert manual.summary_path and manual.summary_path.is_file()
    assert all(load_snapshot_or_legacy(item.output_dir).status.value == "SUCCESS"
               for item in worker_args.datasets.values())


@pytest.mark.parametrize("stop_during_verification", [False, True])
def test_failed_or_untrusted_publication_never_enters_comparison(tmp_path, monkeypatch, stop_during_verification):
    _patch_coordinator(monkeypatch)
    project = tmp_path / "project"
    datasets = {
        "ref": _publish_dataset(project, "ref", Path("ref") / "input", b"ref tpr", b"ref xtc", ["rmsf"]),
        "wt": _publish_dataset(project, "wt", Path("wt") / "input", b"wt tpr", b"wt xtc", ["rmsf"]),
    }
    request = ComparisonRequest(
        "ref", ("wt",), ("rmsf",), project / "any" / "comparison",
        bootstrap_replicates=20,
    )
    page = main_window.AnalysisPage(start_background_checks=False)
    page.comparison_panel.auto_compare_checkbox.setChecked(True)
    failed = dict(datasets)
    failed["wt"] = ComparisonDatasetResult(
        "wt", "wt", datasets["wt"].output_dir, BatchItemStatus.FAILED.value,
        datasets["wt"].summary_path,
    )
    reason = page._comparison_non_start_reason(request, failed, False)
    assert reason and reason[0] == "ANALYSIS_FAILED"

    # A forged SUCCEEDED batch status cannot bypass the trust verifier.
    manifest_path = datasets["wt"].output_dir / "manifest" / "artifact_manifest.json"
    manifest_path.write_text("{}", encoding="utf-8")
    verify = comparison_worker.verify_comparison_dataset
    entered, release = threading.Event(), threading.Event()
    verified_on = []

    def controlled_verify(dataset):
        verified_on.append(QThread.currentThread())
        entered.set()
        if not release.wait(5):
            raise RuntimeError("verification fixture timeout")
        return verify(dataset)

    monkeypatch.setattr(comparison_worker, "verify_comparison_dataset", controlled_verify)
    monkeypatch.setattr(comparison_worker, "ComparisonEngine",
                        lambda *_a, **_k: pytest.fail("unverified comparison reached the engine"))
    try:
        page._start_comparison(request, datasets)
        assert entered.wait(5)
        assert verified_on[0] is not app.thread()
        assert page._comparison_status == "running"
        if stop_during_verification:
            page._cancel_comparison()
    finally:
        release.set()
        deadline = time.monotonic() + 5
        while page._comparison_thread is not None and time.monotonic() < deadline:
            app.processEvents()
            threading.Event().wait(0.005)
        page._analysis_eta_timer.stop()
        page.deleteLater()
    assert page._comparison_thread is None
    if stop_during_verification:
        assert page._comparison_status == "cancelled"
    else:
        assert page._comparison_status == "pending"
        assert page._comparison_non_start_reason_code == "COMPARISON_PENDING_TRUST"
