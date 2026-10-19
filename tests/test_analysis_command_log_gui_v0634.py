"""Real event-loop coverage for bounded analysis log handoff."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEventLoop, QThread, QTimer

from analysis.resume import acquire_output_lease
from app.gui.analysis_command_log import LogFragment
from app.gui.main_window import AnalysisPage
from test_analysis_command_log_v0634 import record_bytes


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
def page(keep_qapplication_alive):
    widget = AnalysisPage()
    try:
        yield widget
    finally:
        widget._analysis_log_timer.stop()
        thread = widget._thread
        if thread is not None and thread.isRunning():
            thread.quit()
            assert thread.wait(5000)
        run = widget._analysis_log_run
        if run is not None and run.owned_lease is not None:
            run.owned_lease.close()
            run.owned_lease = None
        widget.deleteLater()
        keep_qapplication_alive.processEvents()


def test_finish_drains_backlog_before_releasing_lease(page, keep_qapplication_alive, tmp_path, monkeypatch):
    root = tmp_path / "out"
    page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    commands = root / "logs" / "commands.log"
    commands.write_bytes(b"".join(record_bytes(command=["gmx", str(i)]) for i in range(160)))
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
    page.run_button.setEnabled(False)
    sentinel = []
    page._analysis_finished(token)
    assert page._analysis_output_lease is lease
    assert not page.run_button.isEnabled()
    QTimer.singleShot(0, lambda: sentinel.append("gui-ran"))
    wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
    assert sentinel == ["gui-ran"]
    assert close_calls == [page.thread()]
    assert lease.owner["state"] == "abandoned_unbound"
    assert (root / "logs" / "analysis_live.log").read_text(encoding="utf-8").count("命令完成（退出码 0）") == 160


@pytest.mark.parametrize("prepared", [False, True])
def test_empty_finish_is_synchronous_and_once(page, tmp_path, monkeypatch, prepared):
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
    page._analysis_finished(token)
    page._analysis_finished(token)
    assert calls == [token]
    assert page._analysis_log_run.cleanup_started
    assert page.run_button.isEnabled()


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


def test_fragment_continuation_stays_adjacent_to_original_text(page, tmp_path):
    root = tmp_path / "out"
    token = page._begin_analysis_log_run(root)
    page._prepare_analysis_session_log(root, ["rmsd"])
    page._append_analysis_log_batch((LogFragment(1, "路径：long-", True, False),), token=token)
    page._append_analysis_log("其他事件")
    assert "其他事件" in page.log.toPlainText()
    assert "其他事件" not in (root / "logs" / "analysis_live.log").read_text(encoding="utf-8")
    assert page._analysis_log_run.deferred_file_chars > 0
    page._append_analysis_log_batch((LogFragment(1, "path\n", False, True),), token=token)
    assert "路径：long-path" in page.log.toPlainText()
    assert "路径：long-path\n" in (root / "logs" / "analysis_live.log").read_text(encoding="utf-8")
    assert page._analysis_log_run.deferred_file_chars == 0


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
    worker_thread.setProperty("autogmxAnalysisLogToken", token)
    worker_thread.finished.connect(page._analysis_finished)
    worker_thread.start()
    wait_until(keep_qapplication_alive, worker_thread.isRunning)
    worker_thread.quit()
    wait_until(keep_qapplication_alive, lambda: page._analysis_log_run.cleanup_started)
    assert threads == [page.thread()]
    assert "命令完成（退出码 0）" in page.log.toPlainText()
    assert worker_thread.wait(5000)
    worker_thread.deleteLater()
