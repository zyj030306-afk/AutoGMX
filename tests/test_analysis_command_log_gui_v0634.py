"""Real event-loop coverage for bounded analysis log handoff."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, QThread, QTimer, Signal, Slot
import re
import hashlib
import json
import threading
import time
import weakref
from types import SimpleNamespace

import shiboken6

from analysis.resume import acquire_output_lease
from app.gui.analysis_command_log import LogFragment
from app.gui.main_window import AnalysisPage
from test_analysis_command_log_v0634 import record_bytes
from workflow.task_readiness import TaskReadiness


def wait_until(app, predicate, milliseconds=5000):
    loop, tick, deadline = QEventLoop(), QTimer(), QTimer()
    tick.setInterval(5)
    deadline.setSingleShot(True)
    tick.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline.timeout.connect(loop.quit)
    try:
        tick.start()
        deadline.start(milliseconds)
        if not predicate():
            loop.exec()
        assert predicate(), "bounded Qt deadline exceeded"
    finally:
        tick.stop()
        deadline.stop()
        app.processEvents()


@pytest.fixture
def isolate_page_probes(monkeypatch):
    monkeypatch.setattr(AnalysisPage, "_check_analysis_environment", lambda self: None)
    monkeypatch.setattr(AnalysisPage, "_scan_vmd", lambda self: None)


@pytest.fixture
def page(keep_qapplication_alive, isolate_page_probes):
    widget = AnalysisPage()
    owned_threads = []
    widget._test_owned_threads = owned_threads
    try:
        yield widget
    finally:
        if shiboken6.isValid(widget):
            widget._analysis_log_timer.stop()
            for thread, release, _worker in owned_threads:
                if release is not None:
                    release.set()
                thread.quit()
            all_stopped = True
            for thread, _release, _worker in owned_threads:
                if not thread.wait(3000):
                    all_stopped = False
            thread = widget._thread
            if thread is not None and thread.isRunning():
                thread.quit()
                all_stopped = thread.wait(3000) and all_stopped
            if not all_stopped:
                _retained_pages.append((widget, owned_threads))
                pytest.fail("test-owned QThread did not stop; page retained")
            run = widget._analysis_log_run
            if run is not None and run.owned_lease is not None:
                run.owned_lease.close()
                run.owned_lease = None
            widget.deleteLater()
            keep_qapplication_alive.processEvents()


_retained_pages = []


class _EarlyTerminal(QObject):
    terminal = Signal()

    def __init__(self, release):
        super().__init__()
        self.release = release

    @Slot()
    def run(self):
        self.terminal.emit()
        self.release.wait(5)


class _GuiThreadRecorder(QObject):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.events = []

    @Slot()
    def terminal(self):
        self.events.append(("terminal", QThread.currentThread() == self.page.thread()))

    @Slot()
    def exited(self):
        self.events.append(("exited", QThread.currentThread() == self.page.thread()))


def test_finish_drains_backlog_before_releasing_lease(page, keep_qapplication_alive, tmp_path, monkeypatch):
    root = tmp_path / "out"
    page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    commands = root / "logs" / "commands.log"
    payload = b"".join(record_bytes(command=["gmx", str(i)]) for i in range(160))
    commands.write_bytes(payload)
    source_hash = hashlib.sha256(payload).hexdigest()
    lease = acquire_output_lease(root, None)
    close_calls = []
    original_close = lease.close

    def counted_close():
        close_calls.append(QThread.currentThread())
        original_close()

    monkeypatch.setattr(lease, "close", counted_close)
    page._analysis_output_lease = lease
    page._analysis_log_run.owned_lease = lease
    token = page._analysis_log_run.token
    tail = page._analysis_log_run.tail
    turns = []
    insertions = []
    original_read_turn = tail.read_turn
    original_append_batch = page._append_analysis_log_batch

    def observed_read_turn(*args, **kwargs):
        turn = original_read_turn(*args, **kwargs)
        turns.append(turn)
        return turn

    def observed_append_batch(fragments, *, token):
        before = len(page.log.toPlainText())
        original_append_batch(fragments, token=token)
        insertions.append(len(page.log.toPlainText()) - before)

    monkeypatch.setattr(tail, "read_turn", observed_read_turn)
    monkeypatch.setattr(page, "_append_analysis_log_batch", observed_append_batch)
    page.run_button.setEnabled(False)
    sentinel = []
    started = time.perf_counter()
    page._analysis_finished(token)
    assert page._analysis_output_lease is lease
    assert not page.run_button.isEnabled()
    QTimer.singleShot(0, lambda: sentinel.append((len(turns), page.log.toPlainText().count("命令完成（退出码 0）"))))
    wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
    elapsed = time.perf_counter() - started
    assert len(sentinel) == 1
    assert 0 < sentinel[0][0] < len(turns)
    assert 0 < sentinel[0][1] < 160
    assert close_calls == [page.thread()]
    assert lease.owner["state"] == "abandoned_unbound"
    assert (root / "logs" / "analysis_live.log").read_text(encoding="utf-8").count("命令完成（退出码 0）") == 160, (
        page.analysis_log_path_label.text(), turns[-1],
    )
    limits = tail.limits
    assert all(turn.bytes_read <= limits.read_bytes for turn in turns)
    assert all(turn.records_scanned <= limits.records for turn in turns)
    assert all(turn.chars_emitted <= limits.render_chars for turn in turns)
    assert all(0 <= inserted <= limits.render_chars for inserted in insertions)
    assert sum(turn.records_scanned for turn in turns) == 160
    assert hashlib.sha256(commands.read_bytes()).hexdigest() == source_hash
    (tmp_path / "gui-burst-metrics.json").write_text(json.dumps({
        "turns": len(turns), "elapsed_seconds": elapsed,
        "heartbeat": {"after_turn": sentinel[0][0], "visible_messages": sentinel[0][1]},
        "bytes_read": [turn.bytes_read for turn in turns],
        "records_scanned": [turn.records_scanned for turn in turns],
        "chars_emitted": [turn.chars_emitted for turn in turns],
        "qt_inserted_chars": insertions,
        "source_sha256": source_hash,
    }, indent=2), encoding="utf-8")


def test_large_record_and_visible_block_cap_keep_derived_messages(
    page, keep_qapplication_alive, tmp_path, monkeypatch,
):
    root = tmp_path / "out"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    commands = root / "logs" / "commands.log"
    produced = 2005
    payload = b"".join(record_bytes(command=["gmx", str(i)]) for i in range(produced))
    payload += b"x" * (256 * 1024 + 1) + b"\n"
    commands.write_bytes(payload)
    source_hash = hashlib.sha256(payload).hexdigest()
    tail = page._analysis_log_run.tail
    turns = []
    original_read_turn = tail.read_turn

    def observed_read_turn(*args, **kwargs):
        turn = original_read_turn(*args, **kwargs)
        turns.append(turn)
        return turn

    monkeypatch.setattr(tail, "read_turn", observed_read_turn)
    started = time.perf_counter()
    page._analysis_finished(token)
    wait_until(keep_qapplication_alive, lambda: page._analysis_log_run.cleanup_started, milliseconds=30000)
    elapsed = time.perf_counter() - started
    live = (root / "logs" / "analysis_live.log").read_text(encoding="utf-8")
    assert live.count("命令完成（退出码 0）") == produced, (page.analysis_log_path_label.text(), turns[-1])
    assert live.count("超大命令记录未完整展示") == 1
    assert page.log.document().maximumBlockCount() == 2000
    assert page.log.document().blockCount() <= 2000
    assert page.log.toPlainText().count("命令完成（退出码 0）") < produced
    assert all(turn.bytes_read <= tail.limits.read_bytes for turn in turns)
    assert all(turn.records_scanned <= tail.limits.records for turn in turns)
    assert all(turn.chars_emitted <= tail.limits.render_chars for turn in turns)
    assert sum(turn.records_scanned for turn in turns) == produced + 1
    assert hashlib.sha256(commands.read_bytes()).hexdigest() == source_hash
    (tmp_path / "gui-block-cap-metrics.json").write_text(json.dumps({
        "produced": produced, "turns": len(turns), "elapsed_seconds": elapsed,
        "bytes_read": [turn.bytes_read for turn in turns],
        "records_scanned": [turn.records_scanned for turn in turns],
        "chars_emitted": [turn.chars_emitted for turn in turns],
        "visible_blocks": page.log.document().blockCount(),
        "source_sha256": source_hash,
    }, indent=2), encoding="utf-8")


@pytest.mark.parametrize("prepared", [False, True])
@pytest.mark.parametrize("ready", [False, True])
def test_empty_finish_is_synchronous_and_once(page, tmp_path, monkeypatch, prepared, ready):
    root = tmp_path / "out"
    token = page._begin_analysis_log_run(root)
    if prepared:
        page._prepare_analysis_session_log(root, ["rmsd"])
    calls = []
    original = page._finalize_analysis_log_run

    def finalize(current):
        calls.append(current)
        original(current)

    monkeypatch.setattr(page, "_finalize_analysis_log_run", finalize)
    monkeypatch.setattr(page, "_analysis_start_readiness", lambda: TaskReadiness.evaluate((ready, "缺少输入")))
    page._analysis_finished(token)
    page._analysis_finished(token)
    assert calls == [token]
    assert page._analysis_log_run.cleanup_started
    assert page.run_button.isEnabled() == ready


def test_queued_readiness_refresh_leaves_destroyed_page_alone(page, keep_qapplication_alive, monkeypatch):
    calls = []
    monkeypatch.setattr(page, "_refresh_analysis_start", lambda: calls.append(True))
    page._queue_analysis_start_refresh()
    assert page._analysis_refresh_timer.isActive()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(page, QEvent.DeferredDelete)
    keep_qapplication_alive.processEvents()
    assert not shiboken6.isValid(page)
    assert not calls


@pytest.mark.parametrize("fault", ["reader", "derived", "derived_transient", "partial", "oversize"])
def test_log_faults_release_real_lease_once_without_changing_terminal_state(
    page, keep_qapplication_alive, tmp_path, monkeypatch, fault,
):
    root = tmp_path / fault
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    commands = root / "logs" / "commands.log"
    live = root / "logs" / "analysis_live.log"
    if fault == "partial":
        commands.write_bytes(record_bytes(command=["gmx", "incomplete"])[:-1])
    elif fault == "oversize":
        commands.write_bytes(b"x" * (256 * 1024 + 1) + b"\n")
    else:
        commands.write_bytes(record_bytes(command=["gmx", "kept"]))
    lease = acquire_output_lease(root, None)
    closes = []
    original_close = lease.close

    def close_once():
        closes.append(QThread.currentThread())
        original_close()

    monkeypatch.setattr(lease, "close", close_once)
    page._analysis_output_lease = lease
    page._analysis_log_run.owned_lease = lease
    original_open = type(commands).open
    transient = fault == "derived_transient"
    if transient:
        from workflow import file_access

        monkeypatch.setattr(file_access, "os", SimpleNamespace(name="nt"))

    def fault_open(self, mode="r", *args, **kwargs):
        nonlocal transient
        if transient and self == live and mode == "a":
            transient = False
            raise PermissionError("test-owned temporary sharing conflict")
        if (fault == "reader" and self == commands and mode == "rb") or (
            fault == "derived" and self == live and mode == "a"
        ):
            raise PermissionError("test-owned log fault")
        return original_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(type(commands), "open", fault_open)
    page.stage_label.setText("completed")
    page._analysis_finished(token)
    page._analysis_finished(token)
    wait_until(keep_qapplication_alive, lambda: page._analysis_log_run.cleanup_started)
    page._analysis_finished(token)
    keep_qapplication_alive.processEvents()
    assert closes == [page.thread()]
    assert page.stage_label.text() == "completed"
    assert page._analysis_output_lease is None
    if fault == "reader":
        assert "无法完整展示" in page.log.toPlainText()
    elif fault == "derived":
        assert "实时日志写入失败" in page.analysis_log_path_label.text()
        assert "gmx kept" in page.log.toPlainText()
    elif fault == "derived_transient":
        assert not transient
        assert live.read_text(encoding="utf-8").count("gmx kept") == 1
    elif fault == "partial":
        assert "尾部记录未完整写入" in page.log.toPlainText()
    else:
        assert "超大命令记录未完整展示" in page.log.toPlainText()


def test_forced_page_deletion_releases_finished_run_once(
    keep_qapplication_alive, tmp_path, monkeypatch, isolate_page_probes,
):
    page = AnalysisPage()
    root = tmp_path / "deleted"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    lease = acquire_output_lease(root, None)
    closes = []
    original_close = lease.close

    def counted_close():
        closes.append(True)
        original_close()

    monkeypatch.setattr(lease, "close", counted_close)
    page._analysis_output_lease = lease
    page._analysis_log_run.owned_lease = lease
    timer = page._analysis_log_timer
    reference = weakref.ref(page)
    page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not shiboken6.isValid(page)
    assert reference() is page
    assert closes == [True]
    assert not shiboken6.isValid(timer)
    del page


def test_closing_guard_ignores_late_timer_and_destroy_releases_lease(
    keep_qapplication_alive, tmp_path, monkeypatch, isolate_page_probes,
):
    page = AnalysisPage()
    root = tmp_path / "closing"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    lease = acquire_output_lease(root, None)
    closes = []
    original_close = lease.close

    def counted_close():
        closes.append(True)
        original_close()

    monkeypatch.setattr(lease, "close", counted_close)
    page._analysis_output_lease = lease
    page._analysis_log_run.owned_lease = lease
    page._closing = True
    page._analysis_log_timer.timeout.emit()
    assert not page._analysis_log_run.finish_requested
    page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert closes == [True]
    assert not shiboken6.isValid(page)


def test_closing_live_producer_keeps_lease_until_join_and_page_deletion(
    page, keep_qapplication_alive, tmp_path, monkeypatch,
):
    root = tmp_path / "closing-live"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    lease = acquire_output_lease(root, None)
    closes = []
    original_close = lease.close
    gui_ident = threading.get_ident()

    def counted_close():
        closes.append(threading.get_ident() == gui_ident)
        original_close()

    monkeypatch.setattr(lease, "close", counted_close)
    page._analysis_output_lease = lease
    page._analysis_log_run.owned_lease = lease
    release = threading.Event()
    thread = QThread(page)
    worker = _EarlyTerminal(release)
    page._test_owned_threads.append((thread, release, worker))
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    thread.finished.connect(worker.deleteLater)
    page._track_analysis_log_producer(thread, token)
    thread.start()
    wait_until(keep_qapplication_alive, thread.isRunning)
    page._closing = True
    page._analysis_finished(token)
    page._analysis_log_timer.timeout.emit()
    run = page._analysis_log_run
    assert run.finish_requested and not run.presentation_finished
    assert not run.worker_finished and not run.cleanup_started
    assert page._analysis_output_lease is lease and closes == []
    release.set()
    thread.quit()
    assert thread.wait(3000)
    wait_until(keep_qapplication_alive, lambda: run.worker_finished)
    assert not run.cleanup_started
    assert page._analysis_output_lease is lease and closes == []
    page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not shiboken6.isValid(page)
    assert closes == [True]


def test_fixed_root_ignores_mutated_output_dir(page, tmp_path):
    root = tmp_path / "original"
    other = tmp_path / "other"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    (root / "logs" / "commands.log").write_bytes(record_bytes(command=["gmx", "original"]))
    (other / "logs").mkdir(parents=True)
    (other / "logs" / "commands.log").write_bytes(record_bytes(command=["gmx", "other"]))
    page._output_dir = other
    page._analysis_finished(token)
    live = (root / "logs" / "analysis_live.log").read_text(encoding="utf-8")
    assert "gmx original" in live
    assert "gmx other" not in live
    assert not (other / "logs" / "analysis_live.log").exists()


def test_stale_timer_and_thread_tokens_cannot_finish_new_run(page, tmp_path):
    old = page._begin_analysis_log_run(tmp_path / "old")
    old_timer = page._analysis_log_timer
    current = page._begin_analysis_log_run(tmp_path / "new")
    page._prepare_analysis_session_log(tmp_path / "new", ["rmsd"])
    old_timer.timeout.emit()
    page._analysis_finished(old)
    assert not page._analysis_log_run.finish_requested
    assert page._analysis_log_run.token == current
    page._analysis_finished(current)
    assert page._analysis_log_run.cleanup_started


def test_batch_next_item_waits_for_last_log_record(page, keep_qapplication_alive, tmp_path, monkeypatch):
    root = tmp_path / "batch"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    (root / "logs" / "commands.log").write_bytes(
        b"".join(record_bytes(command=["gmx", str(i)]) for i in range(80))
    )
    page._batch_state = object()
    page._batch_jobs = (object(),)
    monkeypatch.setattr(page, "_update_batch_report_buttons", lambda: None)
    scheduled = []
    monkeypatch.setattr(page, "_start_next_batch_job", lambda: scheduled.append(
        (root / "logs" / "analysis_live.log").read_text(encoding="utf-8").count("命令完成（退出码 0）")
    ))
    page._analysis_finished(token)
    assert scheduled == []
    wait_until(keep_qapplication_alive, lambda: bool(scheduled))
    assert scheduled == [80]


def test_batch_handoff_starts_controlled_next_worker_with_new_root(
    page, keep_qapplication_alive, tmp_path, monkeypatch,
):
    from app.gui import main_window as gui

    first = tmp_path / "first"
    second = tmp_path / "second"
    token = page._begin_analysis_log_run(first)
    page._prepare_analysis_session_log(first, ["rmsd"])
    (first / "logs" / "commands.log").write_bytes(
        b"".join(record_bytes(command=["gmx", str(i)]) for i in range(80))
    )
    item = SimpleNamespace(dataset_id="second")
    dataset = SimpleNamespace(dataset_id="second", label="second")
    job = SimpleNamespace(
        dataset=dataset, inputs=SimpleNamespace(topology=None, trajectory=None), output_dir=second,
        standard_selection=("rmsd",), residue_request=None,
        big_thesis_request=None, big_thesis_only=False, start_ns=0.0,
        end_ns=None, gmx="gmx", language="en", animation_max_frames=1,
        animation_fps=1, max_analysis_frames=1, analysis_cpu_threads=1,
        generate_complex_only=False, rmsd_reference_mode="tpr",
        multimer_mode=False, aggregate_fingerprint=None,
    )

    class NextState:
        items = (item,)
        current_index = -1

        def begin_next(self):
            self.current_index += 1
            return item

    release = threading.Event()
    workers = []

    class ShortWorker(QObject):
        started = Signal()
        progress = Signal(str, float)
        timing = Signal(object)
        finished = Signal(object)
        failed = Signal(str)
        cancelled = Signal(str)

        def __init__(self, *args, **kwargs):
            super().__init__()
            workers.append(self)

        @Slot()
        def run(self):
            self.started.emit()
            self.cancelled.emit("controlled stop")
            release.wait(5)

    monkeypatch.setattr(gui, "StandaloneAnalysisWorker", ShortWorker)
    class RegisteredThread(QThread):
        def start(self, *args):
            page._test_owned_threads.append((self, release, page._analysis_worker))
            super().start(*args)

    monkeypatch.setattr(gui, "QThread", RegisteredThread)
    monkeypatch.setattr(page, "_update_batch_report_buttons", lambda: None)
    page._batch_active = True
    page._batch_generation = 1
    page._batch_state = NextState()
    page._batch_jobs = (job,)
    page._batch_jobs_by_id = {"second": job}
    terminal = []

    def on_cancelled(message, generation, dataset_id):
        terminal.append((message, generation, dataset_id, QThread.currentThread() == page.thread()))
        page._active_batch_terminal = True

    monkeypatch.setattr(page, "_on_batch_item_cancelled", on_cancelled)
    page._analysis_finished(token)
    wait_until(keep_qapplication_alive, lambda: bool(workers) and page._thread is not None)
    next_thread = page._thread
    assert page._analysis_log_run.root == second
    assert page._analysis_log_run.token != token
    assert next_thread.property("autogmxBatchDatasetId") == "second"
    assert next_thread.property("autogmxBatchGeneration") == 1
    assert (first / "logs" / "analysis_live.log").read_text(encoding="utf-8").count(
        "命令完成（退出码 0）"
    ) == 80
    assert not page._accept_batch_terminal(0, "second")
    assert not page._accept_batch_terminal(1, "first")
    assert page._analysis_log_run.root == second
    wait_until(keep_qapplication_alive, lambda: bool(terminal))
    assert terminal == [("controlled stop", 1, "second", True)]
    page._batch_state = None
    release.set()
    next_thread.quit()
    assert next_thread.wait(3000)


@pytest.mark.parametrize("prefix", ["路径：long-", "path:😀-long-", "😀" * 40 + "-long-"])
@pytest.mark.parametrize("derived_enabled", [True, False])
def test_fragment_continuation_stays_adjacent_to_original_text(page, tmp_path, prefix, derived_enabled):
    root = tmp_path / "out"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    page._append_analysis_log_batch((LogFragment(1, prefix, True, False),), token=token)
    if not derived_enabled:
        page._analysis_log_run.live_path = None
        page._analysis_session_log = None
        page.analysis_log_path_label.setText("实时日志写入失败：原路径")
    prior_label = page.analysis_log_path_label.text()
    page._append_analysis_log("其他事件")
    assert "其他事件" in page.log.toPlainText()
    assert "其他事件" not in (root / "logs" / "analysis_live.log").read_text(encoding="utf-8")
    assert (page._analysis_log_run.deferred_file_chars > 0) is derived_enabled
    page._append_analysis_log_batch((LogFragment(1, "path\n", False, True),), token=token)
    text = page.log.toPlainText()
    assert prefix + "path\n" in text
    assert text.index(prefix + "path") < text.index("其他事件")
    assert page.analysis_log_path_label.text() == prior_label
    if derived_enabled:
        live = (root / "logs" / "analysis_live.log").read_text(encoding="utf-8")
        assert prefix + "path\n" in live
        assert live.index(prefix + "path") < live.index("其他事件")
    assert page._analysis_log_run.deferred_file_chars == 0


def test_escaped_surrogate_fields_finish_once_without_changing_raw_log(
    page, keep_qapplication_alive, tmp_path, monkeypatch,
):
    root = tmp_path / "surrogates"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    commands = root / "logs" / "commands.log"
    payload = (
        b'{"command":["gmx","\\ud800"],"returncode":0}\n'
        b'{"command":["gmx","bad-detail"],"returncode":2,"stderr":"\\udfff"}\n'
        + record_bytes(command=["gmx", "valid-😀"], returncode=2, stderr="detail-😀")
    )
    commands.write_bytes(payload)
    source_hash = hashlib.sha256(payload).hexdigest()
    lease = acquire_output_lease(root, None)
    page._analysis_output_lease = lease
    run = page._analysis_log_run
    run.owned_lease = lease
    closes = []
    original_close = lease.close

    def counted_close():
        closes.append(QThread.currentThread())
        original_close()

    monkeypatch.setattr(lease, "close", counted_close)
    page.stage_label.setText("prior scientific failure")
    page._analysis_finished(token)
    wait_until(keep_qapplication_alive, lambda: run.cleanup_started)
    page._analysis_finished(token)
    assert closes == [page.thread()]
    assert page._analysis_output_lease is None
    assert lease.owner["state"] == "abandoned_unbound"
    assert run.presentation_finished and run.worker_finished
    assert page.stage_label.text() == "prior scientific failure"
    live = (root / "logs" / "analysis_live.log").read_text(encoding="utf-8")
    assert live.count("Unicode") == 2
    assert "gmx valid-😀" in live and "detail-😀" in live
    assert "gmx valid-😀" in page.log.toPlainText()
    assert hashlib.sha256(commands.read_bytes()).hexdigest() == source_hash


def test_file_only_buffer_overflow_disables_derived_log_without_losing_gui_or_lease(page, tmp_path):
    root = tmp_path / "out"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    lease = acquire_output_lease(root, None)
    page._analysis_output_lease = lease
    page._analysis_log_run.owned_lease = lease
    page._append_analysis_log_batch((LogFragment(1, "路径：long-", True, False),), token=token)
    business = "B" * (64 * 1024)
    page._append_analysis_log(business)
    assert business in page.log.toPlainText()
    assert page._analysis_log_run.deferred_file_chars == 0
    assert page._analysis_log_run.deferred_file_messages == []
    assert page._analysis_log_run.live_path is None
    assert page._analysis_session_log is None
    assert "展示缓冲区已满" in page.analysis_log_path_label.text()
    assert "派生日志写入已停止" in page.log.toPlainText()
    page._append_analysis_log_batch((LogFragment(1, "path\n", False, True),), token=token)
    assert "路径：long-path" in page.log.toPlainText()
    assert business not in (root / "logs" / "analysis_live.log").read_text(encoding="utf-8")
    page._analysis_finished(token)
    assert page._analysis_output_lease is None
    assert lease.owner["state"] == "abandoned_unbound"


def test_finished_signal_drains_on_gui_thread(page, keep_qapplication_alive, tmp_path, monkeypatch):
    root = tmp_path / "out"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    (root / "logs" / "commands.log").write_bytes(record_bytes())
    lease = acquire_output_lease(root, None)
    page._analysis_output_lease = lease
    page._analysis_log_run.owned_lease = lease
    threads = []
    original_close = lease.close

    def observed_close():
        threads.append(QThread.currentThread())
        original_close()

    monkeypatch.setattr(lease, "close", observed_close)
    worker_thread = QThread(page)
    page._test_owned_threads.append((worker_thread, None, None))
    worker_thread.setProperty("autogmxAnalysisLogToken", token)
    worker_thread.finished.connect(page._analysis_finished)
    worker_thread.start()
    wait_until(keep_qapplication_alive, worker_thread.isRunning)
    worker_thread.quit()
    wait_until(keep_qapplication_alive, lambda: page._analysis_log_run.cleanup_started)
    assert threads == [page.thread()]
    assert "命令完成（退出码 0）" in page.log.toPlainText()
    assert worker_thread.wait(5000)


@pytest.mark.parametrize("derived_enabled", [True, False])
def test_evicted_fragment_keeps_surviving_business_lines(page, tmp_path, derived_enabled):
    root = tmp_path / "out"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    page._append_analysis_log_batch((LogFragment(1, "路径：long-", True, False),), token=token)
    if not derived_enabled:
        page._analysis_log_run.live_path = None
        page._analysis_session_log = None
        page.analysis_log_path_label.setText("实时日志写入失败：原路径")
    prior_label = page.analysis_log_path_label.text()
    for _ in range(2001):
        page._append_analysis_log("event")
    run = page._analysis_log_run
    if derived_enabled:
        assert run.deferred_file_chars < 64 * 1024
        assert run.live_path is not None
    assert "路径：long-" not in page.log.toPlainText()
    page._append_analysis_log_batch((LogFragment(1, "path\n", False, True),), token=token)
    label = page.analysis_log_path_label.text()
    assert label.startswith(prior_label)
    assert label.count("旧命令提示已退出界面") == 1
    assert str(root / "logs" / "commands.log") in label
    lines = page.log.toPlainText().splitlines()
    corrupt = [line for line in lines if "event" in line and not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}  event", line)]
    assert corrupt == []
    if derived_enabled:
        assert "路径：long-path\n" in (root / "logs" / "analysis_live.log").read_text(encoding="utf-8")


def test_early_terminal_waits_for_real_producer_exit(page, keep_qapplication_alive, tmp_path):
    root = tmp_path / "out"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    lease = acquire_output_lease(root, None)
    page._analysis_output_lease = lease
    page._analysis_log_run.owned_lease = lease
    release = threading.Event()
    thread = QThread(page)
    thread.setProperty("autogmxAnalysisLogToken", token)
    page._track_analysis_log_producer(thread, token)
    emitter = _EarlyTerminal(release)
    emitter.setProperty("autogmxAnalysisLogToken", token)
    page._test_owned_threads.append((thread, release, emitter))
    emitter.moveToThread(thread)
    thread.started.connect(emitter.run)
    emitter.terminal.connect(page._analysis_finished)
    thread.finished.connect(emitter.deleteLater)
    thread.start()
    wait_until(keep_qapplication_alive, lambda: page._analysis_log_run.finish_requested)
    assert thread.isRunning()
    assert page._analysis_output_lease is lease
    assert not page._analysis_log_run.cleanup_started
    assert page._analysis_log_run.presentation_finished
    assert not page._analysis_log_run.worker_finished
    assert page.has_active_work()
    page._analysis_finished(token)
    page._analysis_finished(token - 1)
    stale_thread = QThread(page)
    stale_thread.setProperty("autogmxAnalysisLogToken", token - 1)
    stale_thread.finished.connect(page._on_analysis_log_producer_finished)
    stale_thread.finished.emit()
    assert page._analysis_output_lease is lease
    release.set()
    thread.quit()
    wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
    assert page._analysis_log_run.cleanup_started


def test_real_thread_late_events_are_gui_owned_and_stale_for_new_root(
    page, keep_qapplication_alive, tmp_path,
):
    old_root = tmp_path / "old"
    old_token = page._begin_analysis_log_run(old_root)
    page._prepare_analysis_session_log(old_root, ["rmsd"])
    release = threading.Event()
    thread = QThread(page)
    worker = _EarlyTerminal(release)
    relay = _GuiThreadRecorder(page)
    page._test_owned_threads.append((thread, release, worker))
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.terminal.connect(relay.terminal)
    worker.terminal.connect(page._analysis_finished)
    thread.finished.connect(relay.exited)
    thread.finished.connect(worker.deleteLater)
    page._track_analysis_log_producer(thread, old_token)
    thread.start()
    wait_until(keep_qapplication_alive, lambda: page._analysis_log_run.finish_requested)
    assert relay.events[0] == ("terminal", True)
    assert page._analysis_log_run.presentation_finished
    assert not page._analysis_log_run.cleanup_started
    release.set()
    thread.quit()
    wait_until(keep_qapplication_alive, lambda: page._analysis_log_run.cleanup_started)
    assert thread.wait(3000)
    assert ("exited", True) in relay.events
    new_root = tmp_path / "new"
    new_token = page._begin_analysis_log_run(new_root)
    page._prepare_analysis_session_log(new_root, ["rmsd"])
    (new_root / "logs" / "commands.log").write_bytes(
        record_bytes(command=["gmx", "new-root-record"])
    )
    new_tail = page._analysis_log_run.tail
    before_offset = new_tail.offset
    live_path = new_root / "logs" / "analysis_live.log"
    before_live = live_path.read_bytes()
    old_timer = QTimer(page)
    old_timer.setProperty("autogmxAnalysisLogToken", old_token)
    old_timer.timeout.connect(page._refresh_analysis_command_log)
    old_timer.timeout.emit()
    late_producer = _EarlyTerminal(threading.Event())
    late_producer.setParent(page)
    late_producer.setProperty("autogmxAnalysisLogToken", old_token)
    late_producer.terminal.connect(page._analysis_finished)
    late_producer.terminal.emit()
    keep_qapplication_alive.processEvents()
    assert page._analysis_log_run.token == new_token
    assert not page._analysis_log_run.finish_requested
    assert new_tail.offset == before_offset
    assert live_path.read_bytes() == before_live
    page._refresh_analysis_command_log(new_token)
    assert new_tail.offset > before_offset
    assert "gmx new-root-record" in live_path.read_text(encoding="utf-8")
    page._analysis_finished(new_token)


def test_owned_thread_is_joined_after_controlled_early_exit(page, keep_qapplication_alive):
    release = threading.Event()
    thread = QThread(page)
    emitter = _EarlyTerminal(release)
    emitter.moveToThread(thread)
    page._test_owned_threads.append((thread, release, emitter))
    thread.started.connect(emitter.run)
    thread.start()
    try:
        wait_until(keep_qapplication_alive, lambda: False, milliseconds=30)
    except AssertionError as exc:
        assert "bounded Qt deadline exceeded" in str(exc)
    finally:
        release.set()
        thread.quit()
        assert thread.wait(5000)
