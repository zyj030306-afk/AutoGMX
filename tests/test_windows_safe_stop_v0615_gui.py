"""GUI contract tests for durable Windows safe-stop state rendering."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QApplication, QMessageBox

from app.gui import main_window as gui


@pytest.fixture
def page(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = gui.ProjectPage()
    config = tmp_path / "config" / "project.yaml"
    config.parent.mkdir()
    config.write_text("project: {}\n", encoding="utf-8")
    widget.project_root = tmp_path
    widget.config_path = config
    yield widget
    for timer in (
        widget.progress_timer, widget._workflow_stop_fallback,
        widget._restart_stop_poll, widget._owned_process_timer,
    ):
        timer.stop()
    widget.close()
    widget.deleteLater()
    app.processEvents()


def test_runtime_signal_sent_is_not_success_but_stopped_safe_is_resumable(page, monkeypatch):
    monkeypatch.setattr(gui, "read_runtime_state", lambda _root: {"workflow_state": "SIGNAL_SENT"})
    assert not page._render_safe_stop_runtime()
    assert "可继续" not in page.safe_stop_status.text()
    assert "安全停止" not in page.stage_label.text() or "未确认" in page.stage_label.text()

    monkeypatch.setattr(gui, "read_runtime_state", lambda _root: {"workflow_state": "STOPPED_SAFE"})
    assert page._render_safe_stop_runtime()
    assert "已停止 · 可继续" == page.progress.format()
    assert "可继续" in page.stage_label.text()


def test_safe_stop_request_uses_safe_mode_and_gui_reason(page, monkeypatch):
    requests = []
    page.process = SimpleNamespace(state=lambda: QProcess.Running)
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *_args: QMessageBox.Yes)
    monkeypatch.setattr(gui, "request_stop", lambda root, **kwargs: requests.append((root, kwargs)))

    page._stop_workflow()

    assert requests == [(
        page.project_root,
        {
            "requested_mode": "SAFE",
            "reason": "用户在 AutoGMX 图形界面点击安全停止",
        },
    )]


@pytest.mark.parametrize("state", ["SIGNAL_FAILED", "SAFE_STOP_TIMEOUT"])
def test_stop_failures_expose_wait_retry_and_project_tree_force_actions(page, monkeypatch, state):
    monkeypatch.setattr(gui, "read_runtime_state", lambda _root: {"workflow_state": state})

    assert not page._render_safe_stop_runtime()

    assert not page.safe_stop_wait_button.isHidden()
    assert not page.safe_stop_retry_button.isHidden()
    assert not page.safe_stop_force_button.isHidden()
    assert state in page.safe_stop_status.text()


def test_force_requires_destructive_confirmation_and_delegates_scoped_backend(page, monkeypatch):
    calls = []

    class Owner:
        def alive(self):
            return [object()]

        def force(self):
            pytest.fail("default owner backend should not be called")

    page._owned_workflow = Owner()
    page.register_force_stop_backend(lambda **kwargs: calls.append(kwargs))

    def choose_force(box):
        next(button for button in box.buttons() if button.text() == "强制结束当前项目进程树").click()

    monkeypatch.setattr(gui.QMessageBox, "exec", choose_force)
    page._force_stop_workflow_parent()

    assert calls == [{
        "project_root": page.project_root.resolve(),
        "config_path": page.config_path.resolve(),
        "owner": page._owned_workflow,
    }]


def test_restart_force_uses_registered_backend_without_supervisor_owner(page, monkeypatch):
    calls = []
    page._restart_pending_after_stop = True
    page._restart_actual_mode = "force"
    page._restart_processes_alive = lambda: False
    page.register_force_stop_backend(lambda **kwargs: calls.append(kwargs))
    # The registered backend is the only destructive authority; a dead or
    # absent supervisor wrapper must not block the restart force path.
    page._force_stop_for_restart()
    assert calls == [{
        "project_root": page.project_root.resolve(),
        "config_path": page.config_path.resolve(),
        "owner": None,
    }]


def test_restart_safe_poll_requires_durable_stopped_safe(page, monkeypatch):
    page._restart_pending_after_stop = True
    page._restart_actual_mode = "safe"
    page._restart_id = "restart-1"
    page._restart_processes_alive = lambda: False
    monkeypatch.setattr(gui, "read_runtime_state", lambda _root: {"workflow_state": "SIGNAL_SENT"})

    page._poll_restart_stopped()

    assert page._restart_pending_after_stop


def test_restart_force_poll_warns_when_runtime_not_safe(page, monkeypatch):
    page._restart_pending_after_stop = True
    page._restart_actual_mode = "force"
    page._restart_id = "restart-1"
    page._restart_processes_alive = lambda: False
    monkeypatch.setattr(gui, "read_runtime_state", lambda _root: {"workflow_state": "STOPPED_FORCE"})
    monkeypatch.setattr(page, "_choose_restart_retention", lambda: "archive")
    monkeypatch.setattr(page, "_enter_restart_parameter_mode", lambda: None)
    monkeypatch.setattr(gui, "record_restart_stopped", lambda *args, **kwargs: None)
    monkeypatch.setattr(gui, "cancel_restart_record", lambda *args, **kwargs: None)

    page._poll_restart_stopped()

    assert "未确认安全停止" in page.stage_label.text()
