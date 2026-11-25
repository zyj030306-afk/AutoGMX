"""Comparison lifetime tests; runnable trust seam is NOT scientific acceptance.

Real trust/evidence integration remains in cross_tree/trust_v0614. Native tests
hold the producer with Events, never destroy an active QThread in teardown.
"""
from types import SimpleNamespace
import threading
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication
from shiboken6 import delete, isValid

from analysis.comparison import ComparisonRequest
from analysis.standalone import AnalysisInputs
from app.gui import main_window as gui


class Worker(QObject):
    started = Signal()
    progress = Signal(str, float)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, *args):
        super().__init__()
        self.cancel_event = args[-1]

    @Slot()
    def run(self):
        self.failed.emit("retry terminal")


class HeldWorker(QObject):
    started = Signal()
    progress = Signal(str, float)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, ctx, entered, emitted, terminal, *args):
        super().__init__()
        self.ctx, self.entered, self.emitted, self.terminal = ctx, entered, emitted, terminal
        self.cancel_event = args[-1]

    @Slot()
    def run(self):
        ctx = self.ctx
        ctx.worker_thread = QThread.currentThread()
        self.entered.set()
        if self.terminal == "success-before-exit":
            self.finished.emit({"status": "succeeded", "report_path": str(ctx.report),
                                "results": ("unwanted",)})
            self.emitted.set()
        assert ctx.release.wait(5)
        if self.terminal in {"exit-before-delivery", "delayed-terminal"}:
            self.finished.emit({"status": "succeeded", "report_path": str(ctx.report)})
        QThread.currentThread().quit()


def spin_until(predicate):
    deadline = time.monotonic() + 5
    while not predicate() and time.monotonic() < deadline:
        QApplication.processEvents()
        threading.Event().wait(.002)
    assert predicate(), "bounded Qt event condition not reached"


@pytest.fixture
def context(tmp_path, monkeypatch):
    callbacks = []
    monkeypatch.setattr(gui.QTimer, "singleShot", lambda _ms, cb: callbacks.append(cb))
    from app.gui import comparison_worker

    monkeypatch.setattr(comparison_worker, "restore_comparison_request",
                        lambda *_a, **_k: SimpleNamespace(state="runnable", publications={}))
    monkeypatch.setattr(gui.AnalysisPage, "_start_vmd_probe", lambda *_a, **_k: None)
    page = gui.AnalysisPage(start_background_checks=False)
    callbacks.clear()
    root = tmp_path / "comparison"
    root.mkdir()
    report = root / "previous-report.html"
    report.write_bytes(b"original completed report")
    source = tmp_path / "scientific-source.dat"
    source.write_bytes(b"1.0 2.0 3.0\n")
    monkeypatch.setattr(page, "_queue_analysis_start_refresh", lambda *_: page._refresh_analysis_start())
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    page._inputs = AnalysisInputs(topology=source, coordinates=source)
    page._analysis_env_ready = True
    page.output.setText(str(tmp_path / "analysis"))
    request = ComparisonRequest("ref", ("cmp",), ("rmsd",), root,
                                system_colors=(("ref", "#111111"), ("cmp", "#222222")))
    results = (object(),)
    page._pending_comparison_request = request
    page._completed_comparison_results = results
    page._completed_comparison_root = root
    page._completed_comparison_report = report
    page._comparison_status = "succeeded"
    ctx = SimpleNamespace(page=page, request=request, report=report, source=source,
                          results=results, callbacks=callbacks, threads=[], release=threading.Event())
    yield ctx
    ctx.release.set()
    for thread in ctx.threads:
        if isValid(thread):
            thread.quit()
            assert thread.wait(5000), "test producer did not exit"
    QApplication.processEvents()
    page._analysis_eta_timer.stop()
    delete(page)


def launch(ctx, kind):
    if kind == "color":
        ctx.page._start_comparison_color_rerender({"ref": "#123456", "cmp": "#ABCDEF"})
    else:
        ctx.page._start_comparison(ctx.request, {"ref": object(), "cmp": object()})


def assert_recovered(ctx, kind):
    page = ctx.page
    assert not page.has_active_work()
    assert page._comparison_thread is None
    assert page.run_button.isEnabled()
    assert not page.stop_analysis_button.isEnabled()
    assert page._comparison_status == ("failed" if kind == "comparison" else "succeeded")
    assert "失败" in page.stage_label.text()
    assert ctx.report.read_bytes() == b"original completed report"
    assert ctx.source.read_bytes() == b"1.0 2.0 3.0\n"
    assert page._completed_comparison_results is ctx.results
    assert page._pending_comparison_request is ctx.request
    if kind == "color":
        assert page._completed_comparison_report == ctx.report
        assert page.open_comparison_report_button.isEnabled()
    assert not ctx.callbacks  # No automatic retry of failed colors.


@pytest.mark.parametrize("kind", ["comparison", "color"])
@pytest.mark.parametrize("phase", ["worker", "thread", "wiring", "move-false", "move-raise", "start-before", "start-noop"])
def test_never_started_failure_disposes_owned_objects(context, monkeypatch, kind, phase):
    ctx = context
    owned = []

    class FaultWorker(Worker):
        def __init__(self, *args):
            if phase == "worker":
                raise RuntimeError("injected worker constructor failure")
            super().__init__(*args)
            owned.append(self)
            if phase == "wiring":
                self.progress = None

        def moveToThread(self, thread):
            if phase == "move-false":
                return False
            if phase == "move-raise":
                raise RuntimeError("injected move failure")
            return super().moveToThread(thread)

    class FaultThread(QThread):
        def __init__(self, parent):
            if phase == "thread":
                raise RuntimeError("injected thread constructor failure")
            super().__init__(parent)
            ctx.threads.append(self)
            owned.append(self)

        def start(self):
            if phase == "start-before":
                raise RuntimeError("injected start failure")
            if phase == "start-noop":
                return
            super().start()

    monkeypatch.setattr(gui, "QThread", FaultThread)
    monkeypatch.setattr(gui, "ComparisonWorker", FaultWorker)
    monkeypatch.setattr(gui, "ComparisonColorRerenderWorker", FaultWorker)
    launch(ctx, kind)
    assert_recovered(ctx, kind)
    assert all(not isValid(obj) for obj in owned)


@pytest.mark.parametrize("kind", ["comparison", "color"])
@pytest.mark.parametrize("terminal", ["success-before-exit", "no-terminal", "exit-before-delivery", "unknown-state", "delayed-terminal"])
def test_native_start_then_raise_retains_until_exit(context, monkeypatch, kind, terminal):
    ctx, entered, emitted = context, threading.Event(), threading.Event()

    class StartedThenRaise(QThread):
        def __init__(self, parent):
            super().__init__(parent)
            ctx.threads.append(self)

        def isRunning(self):
            if terminal == "unknown-state" and not ctx.release.is_set():
                raise RuntimeError("injected uncertain native state")
            return super().isRunning()

        def start(self):
            super().start()
            assert entered.wait(5)
            if terminal == "success-before-exit":
                assert emitted.wait(5)
            if terminal == "exit-before-delivery":
                ctx.release.set()
                assert self.wait(5000)
            raise RuntimeError("injected after native start")

    monkeypatch.setattr(gui, "QThread", StartedThenRaise)
    make_worker = lambda *args: HeldWorker(ctx, entered, emitted, terminal, *args)
    monkeypatch.setattr(gui, "ComparisonWorker", make_worker)
    monkeypatch.setattr(gui, "ComparisonColorRerenderWorker", make_worker)
    delayed = []
    if terminal == "delayed-terminal":
        original_finished = gui.ComparisonTerminalRelay.on_finished
        # Receive the real queued worker signal but defer its page delivery
        # until after native finished. This deterministically reverses delivery.
        monkeypatch.setattr(gui.ComparisonTerminalRelay, "on_finished",
                            lambda relay, payload: delayed.append((relay, payload)))
    monkeypatch.setattr(ctx.page, "_rewrite_completed_batch_report_with_comparison",
                        lambda: pytest.fail("late success must not publish"))
    launch(ctx, kind)
    page, thread = ctx.page, ctx.threads[0]
    assert entered.is_set()
    assert ctx.worker_thread is thread
    assert ctx.worker_thread is not QApplication.instance().thread()
    generation = page._comparison_generation
    if terminal != "exit-before-delivery":
        assert page.has_active_work()
        assert page._comparison_thread is thread
        assert page._comparison_cancel_event.is_set()
        assert not page.run_button.isEnabled()
        assert not page.comparison_panel.run_comparison_button.isEnabled()
        before = page.stage_label.text()
        QApplication.processEvents()  # Deliver terminal while producer is held.
        page._on_comparison_started(generation)
        page._on_comparison_started("not-a-generation")
        page._on_comparison_progress("late", .9, generation)
        page._on_comparison_finished({"status": "succeeded"}, generation)
        assert page.stage_label.text() == before
        assert not page.run_button.isEnabled()
        # Malformed and premature cleanup must never release the live producer.
        page._on_comparison_thread_finished()
        page._on_comparison_thread_finished(thread, object())
        page._on_comparison_thread_finished(object(), page._comparison_startup)
        assert page._comparison_thread is thread
        page._cancel_comparison("stop during startup cleanup")
        assert page._pending_comparison_request is ctx.request
        launch(ctx, kind)
        page._start_comparison(ctx.request, {})
        page._run()
        assert len(ctx.threads) == 1
        assert page._scheduled_comparison is None
        warnings = []
        monkeypatch.setattr(gui.QMessageBox, "warning", lambda *a: warnings.append(a))
        window = SimpleNamespace(
            prepared_md_page=None,
            analysis_page=page, console_page=SimpleNamespace(has_active_work=lambda: False),
            project_page=SimpleNamespace(_restart_id=None, has_active_workflow=lambda: False,
                                         has_active_runtime_task=lambda: False),
            resume_process=None, statusBar=lambda: SimpleNamespace(showMessage=lambda _m: None),
            environment_page=SimpleNamespace(can_close=lambda: False))
        event = QCloseEvent()
        gui.MainWindow.closeEvent(window, event)
        assert not event.isAccepted()
        assert warnings
        # A refused close leaves the visible page's startup recovery intact;
        # no test-side repair before actual exit and the explicit retry below.
        assert not page._closing
        assert page._comparison_generation == generation
        assert page._pending_comparison_request is ctx.request
        assert page._comparison_thread is thread
        assert not page.run_button.isEnabled()
    ctx.release.set()
    spin_until(lambda: not page.has_active_work())
    assert_recovered(ctx, kind)
    if terminal == "delayed-terminal":
        assert len(delayed) == 1
        original_finished(*delayed[0])
        assert_recovered(ctx, kind)
    page._on_comparison_thread_finished()  # Duplicate/no-sender is harmless.
    page._on_comparison_finished({"status": "succeeded"}, generation)
    assert_recovered(ctx, kind)
    # One deliberate retry starts exactly once, using real native lifecycle.
    monkeypatch.setattr(gui, "QThread", QThread)
    monkeypatch.setattr(gui, "ComparisonWorker", Worker)
    monkeypatch.setattr(gui, "ComparisonColorRerenderWorker", Worker)
    launch(ctx, kind)
    ctx.threads.append(page._comparison_thread)
    assert page._comparison_generation == generation + 1
    launch(ctx, kind)
    assert page._comparison_generation == generation + 1
    spin_until(lambda: not page.has_active_work())
    assert not ctx.callbacks


@pytest.mark.parametrize("kind", ["comparison", "color"])
@pytest.mark.parametrize("raise_after_start", [True, False], ids=["failed-start", "admitted-start"])
def test_real_worker_gate_prevents_publication_before_start_returns(
    context, monkeypatch, kind, raise_after_start,
):
    """Real production workers and native threads; only science I/O is spied."""
    from app.gui import comparison_worker
    from analysis import comparison_plotting, comparison_reporting

    ctx, entered, calls = context, threading.Event(), []

    class ObservedGate:
        def __init__(self):
            self.event = threading.Event()

        def wait(self):
            ctx.worker_thread = QThread.currentThread()
            entered.set()
            return self.event.wait(5)

        def set(self):
            self.event.set()

    original_task = gui.ComparisonStartup

    def make_task(*args):
        task = original_task(*args)
        task.execution_gate = ObservedGate()
        return task

    class NativeStart(QThread):
        def __init__(self, parent):
            super().__init__(parent)
            ctx.threads.append(self)

        def start(self):
            super().start()
            assert entered.wait(5)
            assert ctx.worker_thread is self
            assert ctx.worker_thread is not QApplication.instance().thread()
            assert calls == []  # Engine, rerender and report writing still gated.
            if raise_after_start:
                raise RuntimeError("injected native start before admission")

    class Engine:
        def __init__(self, *a, **k):
            calls.append("engine")

        def run(self):
            return {"status": "succeeded", "report_path": ctx.report,
                    "results": ctx.results}

    def rerender(*a, **k):
        calls.append("rerender")
        return {}

    def write_report(*a, **k):
        calls.append("write-report")
        return ctx.report

    monkeypatch.setattr(gui, "ComparisonStartup", make_task)
    monkeypatch.setattr(gui, "QThread", NativeStart)
    monkeypatch.setattr(comparison_worker, "ComparisonEngine", Engine)
    monkeypatch.setattr(comparison_plotting, "rerender_pairwise_plots", rerender)
    monkeypatch.setattr(comparison_reporting, "write_comparison_report", write_report)
    monkeypatch.setattr(ctx.page, "_rewrite_completed_batch_report_with_comparison", lambda: True)
    monkeypatch.setattr(ctx.page.comparison_panel, "system_colors",
                        lambda: dict(ctx.page._pending_comparison_request.system_colors))
    launch(ctx, kind)
    assert entered.is_set()
    spin_until(lambda: not ctx.page.has_active_work())
    if raise_after_start:
        assert calls == []
        assert_recovered(ctx, kind)
    else:
        assert calls == (["engine"] if kind == "comparison" else ["rerender", "write-report"])
        assert ctx.page._comparison_status == "succeeded"
        assert ctx.page.run_button.isEnabled()
        assert not ctx.page.stop_analysis_button.isEnabled()
        if kind == "color":
            assert dict(ctx.page._pending_comparison_request.system_colors) == {
                "ref": "#123456", "cmp": "#ABCDEF",
            }
    assert ctx.report.read_bytes() == b"original completed report"
    assert ctx.source.read_bytes() == b"1.0 2.0 3.0\n"
