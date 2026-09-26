"""Qt integration coverage for batch terminal signal thread affinity."""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QEventLoop, QObject, QThread, QTimer, Signal, Slot

from app.gui import main_window


class _TerminalEmitter(QObject):
    finished = Signal(object)

    @Slot()
    def run(self) -> None:
        self.finished.emit({"plots": [], "csv_files": [], "warnings": []})


def test_batch_terminal_slot_runs_on_gui_thread(
    keep_qapplication_alive,
    monkeypatch,
) -> None:
    """A real worker QThread must never execute the GUI terminal slot."""

    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda *_args: None)
    page = main_window.AnalysisPage()
    page._batch_active = True
    page._batch_generation = 17
    page._active_batch_terminal = False
    page._active_batch_job = SimpleNamespace(
        dataset=SimpleNamespace(dataset_id="thread-affinity"),
    )

    observed: dict[str, QThread] = {}
    event_loop = QEventLoop()

    def accept_terminal(_generation: int, _dataset_id: str) -> bool:
        observed["thread"] = QThread.currentThread()
        event_loop.quit()
        return False

    monkeypatch.setattr(page, "_accept_batch_terminal", accept_terminal)

    worker_thread = QThread()
    emitter = _TerminalEmitter()
    emitter.moveToThread(worker_thread)
    worker_thread.started.connect(emitter.run)
    emitter.finished.connect(page._on_batch_item_done)
    emitter.finished.connect(worker_thread.quit)

    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(event_loop.quit)
    timeout.start(3000)
    worker_thread.start()
    event_loop.exec()
    worker_thread.quit()
    assert worker_thread.wait(3000)

    assert "thread" in observed, "batch terminal slot was not delivered"
    assert observed["thread"] == page.thread()
    assert observed["thread"] != worker_thread

    timeout.stop()
    emitter.deleteLater()
    page.deleteLater()
    keep_qapplication_alive.processEvents()
