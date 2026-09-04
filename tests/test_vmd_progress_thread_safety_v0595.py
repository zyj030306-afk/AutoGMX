"""VMD GUI-thread regressions for AutoGMX 0.5.95."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GUI_SOURCE = (ROOT / "app" / "gui" / "main_window.py").read_text(
    encoding="utf-8",
)


def _section(start: str, end: str) -> str:
    begin = GUI_SOURCE.index(start)
    finish = GUI_SOURCE.index(end, begin)
    return GUI_SOURCE[begin:finish]


def test_vmd_worker_has_no_started_signal_that_can_call_widgets_directly() -> None:
    worker = _section("class VmdSessionWorker(QObject):", "class AnalysisPage(QWidget):")
    assert "started = Signal()" not in worker
    assert "self.started.emit()" not in worker


def test_vmd_startup_status_is_set_on_gui_before_qthread_start() -> None:
    startup = _section(
        "    def _start_vmd_session(\n",
        "    @Slot(str, float)\n    def _on_vmd_progress",
    )
    marker = 'self._on_vmd_progress("正在启动 VMD 工作线程", 1.0)'
    assert "worker.started.connect(lambda" not in startup
    assert startup.index(marker) < startup.index("thread.start()")


def test_vmd_runtime_progress_keeps_the_qobject_slot_connection() -> None:
    startup = _section(
        "    def _start_vmd_session(\n",
        "    @Slot(str, float)\n    def _on_vmd_progress",
    )
    assert "worker.progress.connect(self._on_vmd_progress)" in startup
    assert "worker.finished.connect(self._on_vmd_done)" in startup
    assert "worker.failed.connect(self._on_vmd_failed)" in startup
    assert "worker.cancelled.connect(self._on_vmd_cancelled)" in startup
    assert "self._vmd_worker = worker" in startup
