"""Real Qt completion handoff; synthetic scientific inputs, real publication/lease."""
import json
import threading
import time
from dataclasses import replace
from hashlib import sha256

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThread, QTimer, Signal, Slot

from analysis.resume import acquire_output_lease, read_frozen_request, transition_resume_state
from app.gui.analysis_resume_worker import AnalysisResumeIOWorker
from app.gui.main_window import build_single_analysis_request
from selected_residue_v0601_helpers import make_analysis_page
from test_analysis_persistent_resume_v0627 import _page, _wait_until
from test_analysis_trust_standalone_v0614 import _project, _run


@pytest.fixture
def completion_case(tmp_path, monkeypatch, keep_qapplication_alive):
    from app.gui import main_window as gui
    summary = _run(tmp_path, monkeypatch, selection=["rmsf"])
    output = tmp_path / "out"
    page = make_analysis_page(monkeypatch)
    source = _page(tmp_path)
    source._inputs = _project(tmp_path)[0]
    source._selected_flags = lambda: ["rmsf"]
    source._frozen_selection = ("rmsf",)
    source._resolved_analysis_output_dir = lambda: output
    lease = acquire_output_lease(output, None)
    freeze = AnalysisResumeIOWorker("freeze", build_single_analysis_request(source), output, lease=lease)
    failures = []
    freeze.failed.connect(failures.append)
    freeze.run()
    assert not failures
    request = read_frozen_request(output)
    page._frozen_single_request = request
    page._analysis_output_lease = lease
    page._output_dir = output
    page._begin_analysis_log_run(output)
    page._analysis_log_run.owned_lease = lease
    for target in ("preparing_environment", "running"):
        transition_resume_state(output, target, request_digest=request["request_digest"], lease=lease)
    monkeypatch.setattr(gui.QMessageBox, "critical", lambda *a: None)
    monkeypatch.setattr(page, "_write_analysis_failure_log", lambda *a: None)
    yield page, summary, output, lease
    from shiboken6 import isValid
    if isValid(page):
        job = getattr(page, "_completion_validation_job", None)
        if job is not None:
            job.cancel_event.set()
            _wait_until(keep_qapplication_alive, lambda: page._completion_validation_job is None)
        page._analysis_finished()
        _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _state(root):
    return json.loads((root / "state.json").read_text())["state"]


def _blocked_loader(monkeypatch, *, fail=False):
    from analysis import legacy_result_adapter as adapter
    from app.gui import analysis_completion_validation as validation
    entered, release = threading.Event(), threading.Event()
    observed = {}
    original = adapter.load_snapshot_or_legacy

    def load(root, *args, **kwargs):
        observed["thread"] = QThread.currentThread()
        entered.set()
        assert release.wait(5), "controlled backend release deadline"
        if fail:
            raise OSError("controlled trust read failure")
        return original(root, *args, **kwargs)

    # The old GUI imports the adapter at call time; the new worker deliberately
    # imports it at module scope. Patch both for a comparable RED/GREEN harness.
    monkeypatch.setattr(adapter, "load_snapshot_or_legacy", load)
    monkeypatch.setattr(validation, "load_snapshot_or_legacy", load)
    return entered, release, observed


def test_real_worker_keeps_heartbeat_running_and_lease_until_terminal(
    completion_case, monkeypatch, keep_qapplication_alive, tmp_path,
):
    from analysis.resume import AnalysisOutputLease
    page, summary, root, lease = completion_case
    immutable = {path: sha256(path.read_bytes()).hexdigest() for path in (
        root / "manifest/artifact_manifest.json", root / "results/analysis_results.json",
        root / "request.json",
    )}
    entered, release, observed = _blocked_loader(monkeypatch)
    ticks, times, closes = [], [], []
    timer = QTimer()
    timer.setInterval(10)
    def tick():
        times.append(time.monotonic())
        if entered.is_set() and not release.is_set():
            ticks.append(time.monotonic())
    timer.timeout.connect(tick)
    timer.start()
    close = AnalysisOutputLease.close
    def checked_close(owner):
        closes.append(_state(root))
        close(owner)
    monkeypatch.setattr(AnalysisOutputLease, "close", checked_close)
    releaser = threading.Timer(.35, release.set)
    releaser.start()
    try:
        page._on_done(summary)
        assert _state(root) == "running"
        page._analysis_finished()  # Scientific finish may precede validation.
        assert page._analysis_output_lease is lease
        assert page.has_active_work()
        with pytest.raises(Exception):
            acquire_output_lease(root, page._frozen_single_request["request_digest"])
        _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        assert observed["thread"] != keep_qapplication_alive.thread()
        assert len(ticks) >= 4
        assert closes == ["completed"]
        assert _state(root) == "completed"
        assert {path: sha256(path.read_bytes()).hexdigest() for path in immutable} == immutable
        gaps = [b-a for a, b in zip(times, times[1:])]
        (tmp_path / "heartbeat-observation.json").write_text(json.dumps({
            "blocked_seconds": .35, "ticks_while_blocked": len(ticks),
            "maximum_gap_seconds": max(gaps, default=0), "terminal_before_close": closes,
        }))
        assert max(gaps, default=0) < .3  # Supplementary broad bound.
    finally:
        release.set()
        releaser.join()
        timer.stop()


def test_direct_completion_does_not_request_scientific_finish(
    completion_case, monkeypatch, keep_qapplication_alive,
):
    page, summary, root, lease = completion_case
    page._on_done(summary)
    _wait_until(keep_qapplication_alive, lambda: _state(root) == "completed")
    assert page._analysis_output_lease is lease
    assert not page._analysis_log_run.finish_requested
    page._analysis_finished()
    _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)


@pytest.mark.parametrize("action", ["stop", "failed", "cancelled"])
def test_terminal_during_validation_wins_and_keeps_owner_until_exit(
    completion_case, monkeypatch, keep_qapplication_alive, action,
):
    page, summary, root, lease = completion_case
    entered, release, observed = _blocked_loader(monkeypatch)
    page._on_done(summary)
    try:
        _wait_until(keep_qapplication_alive, entered.is_set)
        context = page._completion_validation_job.context
        if action == "stop":
            page._stop_analysis()
            assert "安全停止校验" in page.stage_label.text()
            assert _state(root) == "running"
        elif action == "failed":
            page._on_failed("late scientific failure")
        else:
            page._on_analysis_cancelled("cancelled")
        page._analysis_finished()
        assert page.has_active_work() and page._analysis_output_lease is lease
        release.set()
        _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        expected = "failed" if action == "failed" else "cancelled"
        assert _state(root) == expected
        from app.gui.analysis_completion_validation import CompletionValidationOutcome
        page._on_completion_validation_outcome(CompletionValidationOutcome(context, "success", "", summary))
        assert _state(root) == expected
        assert "完成" not in page.stage_label.text()
        stage = page.stage_label.text()
        page._on_failed("late failure must not change terminal display")
        page._on_analysis_cancelled("late cancellation must not change terminal display")
        assert page.stage_label.text() == stage
    finally:
        release.set()


@pytest.mark.parametrize("corruption", ["tampered", "missing", "loader"])
def test_real_trust_failure_never_displays_completed(
    completion_case, monkeypatch, keep_qapplication_alive, corruption,
):
    page, summary, root, lease = completion_case
    if corruption == "tampered":
        (root / "results/analysis_results.json").write_text("{}")
    elif corruption == "missing":
        (root / "manifest/artifact_manifest.json").unlink()
    else:
        entered, release, _ = _blocked_loader(monkeypatch, fail=True)
        release.set()
    page._on_done(summary)
    page._analysis_finished()
    _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
    assert _state(root) == "failed"
    assert page.stage_label.text() == "分析失败"


def test_wrong_identity_duplicate_and_cancel_after_success_emission(
    completion_case, monkeypatch, keep_qapplication_alive,
):
    from app.gui.analysis_completion_validation import CompletionValidationOutcome
    page, summary, root, lease = completion_case
    entered, release, _ = _blocked_loader(monkeypatch)
    page._on_done(summary)
    try:
        _wait_until(keep_qapplication_alive, entered.is_set)
        job = page._completion_validation_job
        outcome = CompletionValidationOutcome(job.context, "success", "", summary)
        for context in (replace(job.context, token=job.context.token + 1),
                        replace(job.context, output_dir=root / "other"),
                        replace(job.context, request_digest="different")):
            page._on_completion_validation_outcome(replace(outcome, context=context))
        page._on_completion_validation_outcome({"status": "success"})
        assert _state(root) == "running"
        # Emit a success, request stop before GUI accepts its queued delivery.
        emitter = threading.Thread(target=lambda: job.outcomeReady.emit(outcome))
        emitter.start()
        emitter.join()
        page._stop_analysis()
        keep_qapplication_alive.processEvents()
        assert _state(root) == "cancelled"
        page._on_completion_validation_outcome(outcome)
        assert _state(root) == "cancelled"
        assert page._analysis_output_lease is lease
        release.set()
        page._analysis_finished()
        _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
    finally:
        release.set()


@pytest.mark.parametrize("after_start", [False, True])
def test_validation_start_exception_retains_only_actual_producer(
    completion_case, monkeypatch, keep_qapplication_alive, after_start,
):
    from app.gui import analysis_completion_validation as validation
    page, summary, root, lease = completion_case
    entered, release, _ = _blocked_loader(monkeypatch)
    original = validation.QThread.start
    def start(thread):
        if after_start:
            original(thread)
        raise RuntimeError("controlled start exception")
    monkeypatch.setattr(validation.QThread, "start", start)
    page._on_done(summary)
    page._analysis_finished()
    try:
        assert _state(root) == "failed"
        if after_start:
            # It may cancel before reaching the loader, but is never untracked
            # merely because start raised after launching the native thread.
            assert page._analysis_output_lease is lease
        release.set()
        _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        assert not page._analysis_log_run.producer_threads
    finally:
        release.set()


def test_page_destruction_detaches_validation_and_releases_after_real_exit(
    completion_case, monkeypatch, keep_qapplication_alive,
):
    from shiboken6 import delete
    from app.gui.analysis_completion_validation import _completion_validation_jobs
    page, summary, root, lease = completion_case
    entered, release, _ = _blocked_loader(monkeypatch)
    page._on_done(summary)
    try:
        _wait_until(keep_qapplication_alive, entered.is_set)
        job = page._completion_validation_job
        run = page._analysis_log_run
        delete(page)
        assert job.cancel_event.is_set()
        assert job in _completion_validation_jobs
        assert run.owned_lease is lease and not run.worker_finished
        assert _state(root) == "running"
        release.set()
        _wait_until(keep_qapplication_alive, lambda: job not in _completion_validation_jobs)
        assert run.worker_finished and run.owned_lease is None
        assert not run.producer_threads
        assert _state(root) == "running"  # interruption is preserved for recovery
        with acquire_output_lease(root, read_frozen_request(root)["request_digest"]):
            pass
    finally:
        release.set()


def test_scientific_finish_before_payload_is_blocked_from_launch(
    completion_case, monkeypatch, keep_qapplication_alive,
):
    page, summary, root, lease = completion_case
    thread = QThread()
    page._stage_prepared_single_analysis((None, thread))
    page._analysis_finished()
    assert page._analysis_log_run.terminal_pending
    assert page._analysis_output_lease is lease
    entered, release, _ = _blocked_loader(monkeypatch)
    page._on_done(summary)
    try:
        _wait_until(keep_qapplication_alive, entered.is_set)
        monkeypatch.setattr(page, "_resolved_analysis_output_dir", lambda: pytest.fail("new run started"))
        page._run()
        class State:
            def begin_next(self):
                pytest.fail("next batch started")
        page._batch_state = State()
        page._start_next_batch_job()
        page._batch_state = None
        release.set()
        _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        assert _state(root) == "completed"
    finally:
        page._batch_state = None
        release.set()
        thread.deleteLater()


@pytest.mark.parametrize("has_frozen", [False, True])
def test_plot_only_and_batch_summary_keep_synchronous_display(
    completion_case, monkeypatch, has_frozen,
):
    page, summary, root, lease = completion_case
    if has_frozen:
        page._frozen_single_request = dict(page._frozen_single_request, request={"big_thesis_only": True})
    else:
        page._frozen_single_request = None
    monkeypatch.setattr(page, "_schedule_completion_validation", lambda *a: pytest.fail("unexpected validation"))
    page._on_done(summary)
    assert page.stage_label.text() == "分析完成"
    assert page._completion_validation_job is None


def test_terminal_persistence_failure_is_visible_and_does_not_strand(
    completion_case, monkeypatch, keep_qapplication_alive,
):
    from app.gui import main_window as gui
    page, summary, root, lease = completion_case
    original = gui.transition_resume_state
    def transition(output, state, **kwargs):
        if state in {"completed", "failed"}:
            raise OSError("controlled state persistence failure")
        return original(output, state, **kwargs)
    monkeypatch.setattr(gui, "transition_resume_state", transition)
    page._on_done(summary)
    page._analysis_finished()
    _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
    assert _state(root) == "running"
    assert page.stage_label.text() == "分析失败"
    assert "状态无法保存" in page.log.toPlainText()
    assert not page.has_active_work()


@pytest.mark.parametrize("scientific_first", [False, True])
def test_real_scientific_and_validation_producers_both_hold_cleanup_barrier(
    completion_case, monkeypatch, keep_qapplication_alive, scientific_first,
):
    page, summary, root, lease = completion_case
    entered, release, _ = _blocked_loader(monkeypatch)
    scientific_release = threading.Event()
    class Scientific(QObject):
        done = Signal(object)
        @Slot()
        def run(self):
            self.done.emit(summary)
            scientific_release.wait(5)
    worker, thread = Scientific(), QThread()
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.done.connect(page._on_done)
    worker.done.connect(thread.quit)
    thread.finished.connect(worker.deleteLater)
    thread.finished.connect(page._analysis_finished)
    page._track_analysis_log_producer(thread, page._analysis_log_run.token)
    page._stage_prepared_single_analysis((worker, thread))
    thread.start()
    try:
        _wait_until(keep_qapplication_alive, entered.is_set)
        if scientific_first:
            scientific_release.set()
            _wait_until(keep_qapplication_alive, lambda: page._analysis_log_run.finish_requested)
            assert _state(root) == "running"
        else:
            release.set()
            _wait_until(keep_qapplication_alive, lambda: page._completion_validation_job is None)
            assert _state(root) == "completed"
            assert not page._analysis_log_run.finish_requested
        assert page._analysis_output_lease is lease
        release.set()
        scientific_release.set()
        _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        assert not page._analysis_log_run.producer_threads
        assert _state(root) == "completed"
    finally:
        release.set()
        scientific_release.set()
        _wait_until(keep_qapplication_alive, lambda: not thread.isRunning())
        thread.deleteLater()


def test_validation_exit_before_queued_outcome_does_not_release_terminal_barrier(
    completion_case, monkeypatch, keep_qapplication_alive,
):
    page, summary, root, lease = completion_case
    entered, release, _ = _blocked_loader(monkeypatch)
    page._on_done(summary)
    job = page._completion_validation_job
    outcomes = []
    class Delayed(QObject):
        @Slot(object)
        def receive(self, outcome):
            outcomes.append(outcome)
    delayed = Delayed()
    job.worker.outcomeReady.disconnect(job._on_outcome)
    job.worker.outcomeReady.connect(delayed.receive)
    try:
        page._analysis_finished()
        release.set()
        _wait_until(keep_qapplication_alive, lambda: job._exited and bool(outcomes))
        assert page._analysis_output_lease is lease
        assert page._analysis_log_run.terminal_pending
        assert page._completion_validation_job is job
        job._on_outcome(outcomes[0])
        _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        assert _state(root) == "completed"
    finally:
        release.set()


def test_lease_close_failure_remains_visible_busy_and_can_retry(
    completion_case, monkeypatch, keep_qapplication_alive,
):
    page, summary, root, lease = completion_case
    close = lease.close
    attempts = []
    def fail_once():
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError("controlled lease close failure")
        close()
    monkeypatch.setattr(lease, "close", fail_once)
    page._on_done(summary)
    page._analysis_finished()
    _wait_until(keep_qapplication_alive, lambda: page._analysis_log_run.cleanup_error is not None)
    assert page._analysis_output_lease is lease
    assert page.has_active_work()
    assert not page.run_button.isEnabled()
    assert "租约释放失败" in page.log.toPlainText()
    assert page._analysis_log_run.destroyed_callback is not None
    page._stop_analysis()
    assert page._analysis_output_lease is None
    assert not page.has_active_work()
    assert len(attempts) == 2


def test_failure_dialog_nested_events_cannot_accept_cancelled_validation(
    completion_case, monkeypatch, keep_qapplication_alive,
):
    from app.gui import main_window as gui
    page, summary, root, lease = completion_case
    entered, release, _ = _blocked_loader(monkeypatch)
    page._on_done(summary)
    try:
        _wait_until(keep_qapplication_alive, entered.is_set)
        page._analysis_finished()
        dialogs = []
        def modal(*args):
            release.set()
            _wait_until(keep_qapplication_alive, lambda: page._completion_validation_job is None)
            dialogs.append((page.stage_label.text(), _state(root)))
        monkeypatch.setattr(gui.QMessageBox, "critical", modal)
        page._on_failed("controlled scientific failure before modal delivery")
        assert dialogs == [("分析失败", "failed")]
        assert page._analysis_output_lease is None
    finally:
        release.set()
