"""Deterministic worker, queued-launch and teardown lifecycle regressions."""
from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QCloseEvent

from analysis.batch_analysis import BatchItemStatus
from analysis.comparison import ComparisonCancelled, ComparisonRequest, ComparisonRunResult
from analysis.standalone import AnalysisInputs
from app.gui import comparison_worker, main_window

app = QApplication.instance() or QApplication([])


class _FakeThread(QObject):
    """No native thread; real Qt signals preserve sender identity in the slot."""

    started = Signal()
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.start_count = 0
        self._running = False
        self._finished = False
        self.finished.connect(self._mark_finished)

    def _mark_finished(self):
        self._running = False
        self._finished = True

    def isRunning(self):
        return self._running

    def isFinished(self):
        return self._finished

    def start(self):
        self.start_count += 1
        self._running = True
        self.started.emit()

    def quit(self):
        pass

    def deleteLater(self):
        # Keep the sender alive so tests can deliberately deliver duplicates.
        pass


class _FakeWorker(QObject):
    started = Signal()
    progress = Signal(str, float)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, request, datasets, cancel_event):
        super().__init__()
        self.request = request
        self.datasets = datasets
        self.cancel_event = cancel_event

    def moveToThread(self, thread):
        pass

    def run(self):
        self.started.emit()

    def deleteLater(self):
        pass


@pytest.fixture
def lifecycle(monkeypatch, tmp_path):
    callbacks, threads, workers = [], [], []
    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda _ms, cb: callbacks.append(cb))
    page = main_window.AnalysisPage(start_background_checks=False)
    callbacks.clear()  # Ignore page-construction timers, not lifecycle callbacks.
    monkeypatch.setattr(page, "isVisible", lambda: True)
    monkeypatch.setattr(page, "_queue_analysis_start_refresh", lambda *_: page._refresh_analysis_start())
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    source = tmp_path / "input.tpr"
    source.write_bytes(b"fixture")
    page._inputs = AnalysisInputs(topology=source, coordinates=source)
    page._analysis_env_ready = True
    page.output.setText(str(tmp_path / "analysis"))
    monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)
    monkeypatch.setattr(page, "_start_next_batch_job", lambda: None)

    def make_thread(parent):
        thread = _FakeThread(parent)
        threads.append(thread)
        return thread

    def make_worker(*args):
        worker = _FakeWorker(*args)
        workers.append(worker)
        return worker

    monkeypatch.setattr(main_window, "QThread", make_thread)
    monkeypatch.setattr(main_window, "ComparisonWorker", make_worker)
    page.comparison_panel.auto_compare_checkbox.setChecked(True)
    request = ComparisonRequest("ref", ("cmp",), ("rmsd",), tmp_path / "comparison")
    page._start_comparison(request, {"old": object()})
    yield SimpleNamespace(page=page, callbacks=callbacks, threads=threads, workers=workers,
                          request=request, root=tmp_path)
    page._analysis_eta_timer.stop()
    page._on_analysis_page_destroyed()
    if page._comparison_thread is not None:
        page._comparison_thread.finished.emit()
    page.deleteLater()


def _queue_completed_batch(lifecycle):
    page = lifecycle.page
    request = ComparisonRequest("ref", ("cmp",), ("rmsf",), lifecycle.root / "new-comparison")
    jobs = tuple(SimpleNamespace(dataset=SimpleNamespace(dataset_id=name, label=name),
                                 output_dir=lifecycle.root / name, details={})
                 for name in ("ref", "cmp"))
    page._start_batch(jobs, request)
    for status in (BatchItemStatus.SUCCEEDED, BatchItemStatus.SUCCEEDED):
        assert page._batch_state.begin_next() is not None
        page._batch_state.finish_current(status)
    page._finalize_batch()
    assert len(lifecycle.callbacks) == 1
    lifecycle.callbacks.pop(0)()  # Initial queued launch is blocked by the old thread.
    assert len(lifecycle.threads) == 1
    assert not lifecycle.callbacks  # Busy thread does not schedule a polling loop.
    assert page._scheduled_comparison[0] is request
    return request


def _ui_snapshot(page):
    return (page._comparison_status, page.stage_label.text(), page.progress.value(),
            page.progress.format(), page.run_button.isEnabled(),
            page.stop_analysis_button.isEnabled(), page.open_comparison_report_button.isEnabled(),
            page._completed_comparison_report, page._completed_comparison_root,
            page._comparison_terminal_seen)


def _emit_late_worker_signals(worker):
    worker.started.emit()
    worker.progress.emit("stale progress", 0.9)
    worker.finished.emit({"report_path": "stale.html"})
    worker.failed.emit("stale failure")
    worker.cancelled.emit("stale cancellation")


def test_stale_thread_finish_preserves_new_generation_and_retries_exactly_once(lifecycle):
    page, old_thread, old_worker = lifecycle.page, lifecycle.threads[0], lifecycle.workers[0]
    request = _queue_completed_batch(lifecycle)
    scheduled = page._scheduled_comparison
    records = page._completed_batch_records
    generation = page._comparison_generation
    before = _ui_snapshot(page)
    assert old_worker.cancel_event.is_set()

    _emit_late_worker_signals(old_worker)
    old_thread.finished.emit()
    old_thread.finished.emit()  # Duplicate cleanup must not enqueue another retry.
    assert _ui_snapshot(page) == before
    assert page._comparison_generation == generation
    assert page._pending_comparison_request is request
    assert page._scheduled_comparison is scheduled
    assert page._comparison_thread is page._comparison_worker is page._comparison_cancel_event is None
    assert not page.has_active_work()
    assert page._comparison_retry_queued
    assert len(lifecycle.callbacks) == 1

    retry = lifecycle.callbacks.pop(0)
    retry()
    retry()  # Even a repeated callback cannot launch over the new thread.
    assert len(lifecycle.threads) == len(lifecycle.workers) == 2
    new_thread, new_worker = lifecycle.threads[1], lifecycle.workers[1]
    assert new_thread.start_count == 1
    assert new_worker.request is request
    assert new_worker.datasets == scheduled[1]
    assert new_worker.datasets["cmp"].status == "succeeded"
    assert page._scheduled_comparison is None
    assert not page._comparison_retry_queued
    assert not lifecycle.callbacks
    assert page.has_active_work()

    before = _ui_snapshot(page)
    old_thread.finished.emit()
    _emit_late_worker_signals(old_worker)
    assert (page._comparison_thread, page._comparison_worker, page._comparison_cancel_event) == (
        new_thread, new_worker, new_worker.cancel_event)
    assert _ui_snapshot(page) == before
    new_worker.failed.emit("new comparison failed")
    new_thread.finished.emit()
    assert not page.has_active_work()
    assert page.run_button.isEnabled()
    assert not page.stop_analysis_button.isEnabled()
    assert page._completed_batch_records == records


def _assert_invalidation_suppresses_retry(lifecycle, invalidate, after_finish):
    page, old_thread, old_worker = lifecycle.page, lifecycle.threads[0], lifecycle.workers[0]
    _queue_completed_batch(lifecycle)
    if after_finish:
        old_thread.finished.emit()
        assert len(lifecycle.callbacks) == 1
    invalidate(page)
    assert old_worker.cancel_event.is_set()
    assert page._scheduled_comparison is None
    assert not page._comparison_retry_queued
    before = _ui_snapshot(page)
    old_thread.finished.emit()
    _emit_late_worker_signals(old_worker)
    assert _ui_snapshot(page) == before
    assert page._comparison_thread is page._comparison_worker is page._comparison_cancel_event is None
    assert not page.has_active_work()
    pending_callbacks = tuple(lifecycle.callbacks)
    lifecycle.callbacks.clear()
    for callback in pending_callbacks:
        callback()
    assert not lifecycle.callbacks
    assert len(lifecycle.threads) == len(lifecycle.workers) == 1
    assert not page.has_active_work()
    assert _ui_snapshot(page) == before


@pytest.mark.parametrize("after_finish", [False, True], ids=["before-finished", "retry-already-queued"])
def test_clear_suppresses_comparison_retry_and_releases_active_work(lifecycle, after_finish):
    _assert_invalidation_suppresses_retry(lifecycle, lambda page: page._clear_files(), after_finish)


@pytest.mark.parametrize("after_finish", [False, True], ids=["before-finished", "retry-already-queued"])
def test_main_window_close_suppresses_comparison_retry_and_releases_active_work(
    lifecycle, monkeypatch, after_finish,
):
    warnings = []
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *args: warnings.append(args))

    def close(page):
        # Execute the real closeEvent without constructing unrelated application pages.
        window = SimpleNamespace(
            prepared_md_page=None,
            analysis_page=page, console_page=SimpleNamespace(has_active_work=lambda: False),
            project_page=SimpleNamespace(
                _restart_id=None, has_active_workflow=lambda: False,
                has_active_runtime_task=lambda: False,
            ),
            resume_process=None, statusBar=lambda: SimpleNamespace(showMessage=lambda _msg: None),
            environment_page=SimpleNamespace(can_close=lambda: False),
        )
        event = QCloseEvent()
        main_window.MainWindow.closeEvent(window, event)
        assert not event.isAccepted()
        assert page._closing
        assert bool(warnings) is (not after_finish)

    _assert_invalidation_suppresses_retry(lifecycle, close, after_finish)


@pytest.mark.parametrize("after_finish", [False, True], ids=["before-finished", "retry-already-queued"])
def test_page_destroyed_slot_suppresses_comparison_retry_and_releases_active_work(lifecycle, after_finish):
    _assert_invalidation_suppresses_retry(
        lifecycle, lambda page: page._on_analysis_page_destroyed(), after_finish,
    )
    assert lifecycle.page._closing


def test_start_comparison_retains_request_behind_old_thread_without_retry_loop(lifecycle):
    page, old_thread = lifecycle.page, lifecycle.threads[0]
    page._cancel_comparison("new generation", invalidate=True)
    request = ComparisonRequest("ref", ("cmp",), ("rmsf",), lifecycle.root / "direct")
    page._pending_comparison_request = request
    datasets = {"ref": object(), "cmp": object()}
    frozen_datasets = dict(datasets)
    page._start_comparison(request, datasets)
    assert page._scheduled_comparison[0] is request
    assert page._pending_comparison_request is request
    assert len(lifecycle.threads) == 1
    assert not lifecycle.callbacks
    datasets.clear()  # Queued descriptor owns its snapshot.
    page._launch_scheduled_comparison(*page._scheduled_comparison)
    assert not lifecycle.callbacks
    old_thread.finished.emit()
    old_thread.finished.emit()
    assert len(lifecycle.callbacks) == 1
    retry = lifecycle.callbacks.pop(0)
    retry()
    retry()
    assert len(lifecycle.threads) == 2
    assert lifecycle.threads[1].start_count == 1
    assert lifecycle.workers[1].request is request
    assert lifecycle.workers[1].datasets == frozen_datasets
    assert page._scheduled_comparison is None
    assert not page._comparison_retry_queued
    assert not lifecycle.callbacks


def test_auto_disabled_after_queued_launch_clears_pending_comparison(lifecycle):
    page = lifecycle.page
    page._cancel_comparison("prepare", invalidate=True)
    lifecycle.threads[0].finished.emit()
    request = ComparisonRequest("ref", ("cmp",), ("rmsf",), lifecycle.root / "queued")
    page._pending_comparison_request = request
    page._comparison_schedule_token += 1
    schedule_token = page._comparison_schedule_token
    page._scheduled_comparison = (request, {"ref": object(), "cmp": object()}, page._batch_generation, schedule_token)
    page.comparison_panel.auto_compare_checkbox.setChecked(False)

    page._launch_scheduled_comparison(*page._scheduled_comparison)

    assert page._scheduled_comparison is None
    assert page._pending_comparison_request is None
    assert page._comparison_status == "unavailable"
    assert page._comparison_non_start_reason_code == "auto_disabled"
    assert page.stage_label.text() == "比较未启动：比较已配置，但未启用‘自动比较’；本次分析完成后未自动运行比较。"


def test_worker_forwards_success(monkeypatch, tmp_path):
    seen = {}

    class Engine:
        def __init__(self, request, datasets, *, progress, cancelled, verified_publications):
            progress("phase", 0.5)
        def run(self):
            return ComparisonRunResult("complete", None, None, None, {}, ())

    monkeypatch.setattr(comparison_worker, "ComparisonEngine", Engine)
    request = ComparisonRequest("ref", ("cmp",), ("rmsd",), tmp_path / "comparison")
    monkeypatch.setattr(comparison_worker, "restore_comparison_request",
                        lambda *_a, **_k: SimpleNamespace(state="runnable", publications={}))
    worker = comparison_worker.ComparisonWorker(request, {}, threading.Event())
    worker.progress.connect(lambda m, p: seen.setdefault("progress", []).append((m, p)))
    worker.finished.connect(lambda payload: seen.setdefault("finished", payload))
    worker.run()
    assert seen["progress"][-1] == ("phase", 0.5)
    assert seen["finished"].status == "complete"


def test_worker_translates_cancel(monkeypatch, tmp_path):
    class Engine:
        def __init__(self, *args, **kwargs): pass
        def run(self): raise ComparisonCancelled("stop")
    monkeypatch.setattr(comparison_worker, "ComparisonEngine", Engine)
    request = ComparisonRequest("ref", ("cmp",), ("rmsd",), tmp_path / "comparison")
    monkeypatch.setattr(comparison_worker, "restore_comparison_request",
                        lambda *_a, **_k: SimpleNamespace(state="runnable", publications={}))
    worker = comparison_worker.ComparisonWorker(request, {}, threading.Event())
    messages = []
    worker.cancelled.connect(messages.append)
    worker.run()
    assert messages == ["stop"]


def test_page_has_comparison_state_and_active_work():
    page = main_window.AnalysisPage()
    assert hasattr(page, "comparison_panel")
    assert not page.has_active_work()
    page._comparison_thread = SimpleNamespace()
    assert page.has_active_work()
    page.deleteLater()


def test_safe_report_requires_containment(tmp_path):
    page = main_window.AnalysisPage()
    root = tmp_path / "comparison"
    root.mkdir()
    report = root / "report" / "comparison_report.html"
    report.parent.mkdir()
    report.write_text("ok", encoding="utf-8")
    assert page._safe_contained_regular_file(report, root) == report.resolve()
    assert page._safe_contained_regular_file(tmp_path / "outside.html", root) is None
    page.deleteLater()
