"""Regression checks for Qt worker lifetime stalls."""

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GUI_SOURCE = (ROOT / "app" / "gui" / "main_window.py").read_text(
    encoding="utf-8",
)


def test_analysis_worker_has_strong_reference_before_thread_start() -> None:
    assignment = GUI_SOURCE.index("self._analysis_worker = worker")
    start = GUI_SOURCE.index("thread.start()", assignment)
    assert assignment < start
    assert "self._analysis_worker = None" in GUI_SOURCE


def test_analysis_worker_has_start_handshake_and_watchdog() -> None:
    assert "started = Signal()" in GUI_SOURCE
    assert "self.started.emit()" in GUI_SOURCE
    assert "worker.started.connect(self._on_analysis_worker_started)" in GUI_SOURCE
    assert "QTimer.singleShot(5000, self, lambda: self._verify_analysis_worker_started(thread))" in GUI_SOURCE
    assert "分析工作线程在 5 秒内没有启动" in GUI_SOURCE


def test_batch_worker_terminal_callbacks_are_queued_to_window_slots() -> None:
    """Regression for the v0.6.03 Windows access violation at report finish."""

    assert "relay = BatchTerminalRelay(self, generation, dataset_id)" in GUI_SOURCE
    assert "worker.finished.connect(relay.on_finished)" in GUI_SOURCE
    assert "worker.failed.connect(relay.on_failed)" in GUI_SOURCE
    assert "worker.cancelled.connect(relay.on_cancelled)" in GUI_SOURCE
    assert "thread.finished.connect(self._on_batch_thread_finished)" in GUI_SOURCE
    assert "@Slot(object)\n    def _on_batch_item_done" in GUI_SOURCE
    assert "@Slot()\n    def _on_batch_thread_finished" in GUI_SOURCE
    assert "lambda summary, g=generation" not in GUI_SOURCE
    assert "lambda message, g=generation" not in GUI_SOURCE


def test_analysis_live_log_is_visible_and_persistent() -> None:
    assert "analysis_live.log" in GUI_SOURCE
    assert "_append_analysis_log" in GUI_SOURCE
    assert "_refresh_analysis_command_log" in GUI_SOURCE
    assert "打开运行日志" in GUI_SOURCE
    assert "复制当前日志" in GUI_SOURCE
    assert "commands.log" in GUI_SOURCE


def test_environment_probe_and_install_workers_have_strong_references() -> None:
    tree = ast.parse(GUI_SOURCE)
    page = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "EnvironmentPage"
    )
    methods = {
        node.name: node for node in page.body if isinstance(node, ast.FunctionDef)
    }
    for method_name, attribute in (
        ("_detect", "_probe_worker"),
        ("_install", "_install_worker"),
    ):
        method = methods[method_name]
        assignments = [
            node for node in ast.walk(method)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
                and target.attr == attribute
                for target in node.targets
            )
            and isinstance(node.value, ast.Name)
            and node.value.id == "worker"
        ]
        starts = [
            node for node in ast.walk(method)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "thread"
            and node.func.attr == "start"
        ]
        assert len(assignments) == 1 and len(starts) == 1
        assert assignments[0].lineno < starts[0].lineno
        assert f"self.{attribute} = None" in GUI_SOURCE
