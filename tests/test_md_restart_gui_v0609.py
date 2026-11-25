"""Restart UI checks using real Qt controls and isolated project fixtures."""

from __future__ import annotations

import copy
import json
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QProcess, QThread, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.gui import main_window as gui
from app.gui import restart_support as support
from workflow.config import load_yaml, load_config, default_config_path, save_yaml
from workflow.md_restart import assert_restart_ready, build_restart_plan
from test_md_restart_planning_v0609 import _complete_stage


@pytest.fixture
def page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "input.pdb"
    source.write_text("ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00 20.00           C\nEND\n")
    raw = load_yaml(default_config_path())
    raw["project"].update(input_structure=str(source), output_directory=str(tmp_path))
    raw["components"].update(selected=["protein_A"], proteins=["protein_A"], protein="protein_A", mode="protein-only")
    raw["simulation"].update(temperature_K=303, replicas=1, production_time_ns=100)
    raw["free_energy"]["enabled"] = False
    cfg = tmp_path / "config/project.yaml"
    save_yaml(raw, cfg)
    config = load_config(cfg)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / "09_md").mkdir()
    (tmp_path / "09_md/md.xtc").write_bytes(b"old trajectory")
    widget = gui.ProjectPage()
    widget.project_root, widget.config_path, widget.active_config = tmp_path, cfg, config
    widget.run_mode = "full"
    monkeypatch.setattr(widget, "_choose_restart_retention", lambda: "archive")
    monkeypatch.setattr(widget, "_update_progress", lambda: None)
    errors = []
    monkeypatch.setattr(gui.QMessageBox, "critical", lambda *args: errors.append(args[2]))
    widget._test_errors = errors
    yield widget
    for timer in (widget.progress_timer, widget._workflow_stop_fallback, widget._restart_stop_poll, widget._owned_process_timer):
        timer.stop()
    if widget._restart_thread:
        _wait(app, lambda: widget._restart_thread is None)
    if widget._restart_id:
        widget._cancel_md_restart()
    widget.close()
    widget.deleteLater()
    app.processEvents()


def _wait(app, condition):
    deadline = time.monotonic() + 15
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert condition(), "Qt worker did not finish"


def test_hydrate_and_proposal_preserve_all_unedited_fields_and_files(page):
    page._begin_md_restart()
    assert not page._test_errors
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in page.project_root.rglob("*") if path.is_file()}
    assert page.temperature.value() == 303
    assert page.duration_value.value() == 100
    assert page.replicas.value() == 1
    assert page._collect_restart_config() == page._restart_old_config
    page.temperature.setValue(310)
    proposed = page._collect_restart_config()
    expected = copy.deepcopy(page._restart_old_config)
    expected["simulation"]["temperature_K"] = 310
    assert proposed == expected
    assert not page.input.isEnabled()
    assert not page.scan_button.isEnabled()
    assert not page.parameterize_button.isEnabled()
    assert page.temperature.isEnabled()
    assert page._parameter_content.isEnabled()
    assert all((path.read_bytes(), path.stat().st_mtime_ns) == value for path, value in before.items())


@pytest.mark.parametrize("name,text,section,key", [
    ("temperature", "310", "simulation", "temperature_K"),
    ("pressure", "2", "simulation", "pressure_bar"),
    ("duration_value", "200", "simulation", "production_time_ns"),
    ("cpu_limit_value", "80", "hardware", "cpu_limit_value"),
    ("memory_limit_value", "95", "hardware", "memory_limit_value"),
])
def test_restart_parameters_accept_keyboard_input_after_reopening(page, name, text, section, key):
    before = page.config_path.read_bytes()
    for _ in range(2):
        page._begin_md_restart()
        assert not page._test_errors
        spinbox = getattr(page, name)
        editor = spinbox.lineEdit()
        assert editor.isEnabled(), f"{name} input is disabled inside an enabled spinbox"
        assert not editor.isReadOnly()
        editor.selectAll()
        QTest.keyClicks(editor, text)
        QTest.keyClick(editor, Qt.Key_Return)
        assert spinbox.value() == float(text)
        proposal = page._collect_restart_config()
        expected = f"{text} ns" if name == "duration_value" else float(text)
        assert proposal[section][key] == expected
        assert not page.input.isEnabled()
        assert not page.scan_button.isEnabled()
        assert page.config_path.read_bytes() == before
        page._cancel_md_restart()
        assert editor.isEnabled()
        assert page.config_path.read_bytes() == before


def test_preview_cancel_is_readonly_and_does_not_write_new_project(page, monkeypatch):
    page._begin_md_restart()
    before = {path: path.read_bytes() for path in page.project_root.rglob("*") if path.is_file()}
    monkeypatch.setattr(page, "_write_project", lambda **kwargs: pytest.fail("preview used project writer"))
    seen = []
    monkeypatch.setattr(page, "_confirm_restart_plan", lambda plan, detail: seen.append((plan, detail)) or False)
    page._preview_md_restart()
    _wait(QApplication.instance(), lambda: page._restart_thread is None)
    assert not page._test_errors
    assert seen[0][0].earliest_stage == "md"
    assert "字节" in seen[0][1] and "09_md" in seen[0][1]
    assert {path: path.read_bytes() for path in page.project_root.rglob("*") if path.is_file()} == before
    page._cancel_md_restart()
    assert page.input.isEnabled() and page.resume_current_button.isEnabled()
    assert_restart_ready(page.project_root)


def test_commit_runs_off_gui_thread_and_relaunches_correct_config(page, monkeypatch):
    page._begin_md_restart()
    page.duration_value.setValue(200)
    monkeypatch.setattr(page, "_confirm_restart_plan", lambda *_: True)
    original = support.commit_restart
    threads = []
    def commit(plan):
        threads.append(QThread.currentThread() is QApplication.instance().thread())
        return original(plan)
    monkeypatch.setattr(support, "commit_restart", commit)
    launched = []
    monkeypatch.setattr(page, "_start_workflow_process", lambda args, *rest, **kwargs: launched.append(args))
    page._preview_md_restart()
    try:
        _wait(QApplication.instance(), lambda: bool(launched) or bool(page._test_errors))
    except AssertionError:
        pytest.fail(f"job={page._restart_job}, thread={page._restart_thread}, result={page._restart_worker_result}, errors={page._test_errors}")
    assert not page._test_errors
    assert threads == [False]
    assert launched[0][-3:] == ["--from", "md", "--skip-free-energy"]
    assert page.active_config["project"]["output_directory"] == str(page.project_root)
    assert page.active_config["simulation"]["production_time_ns"] == "200 ns"
    assert not (page.project_root / "09_md/md.xtc").exists()
    assert list(page.project_root.glob("restart_archive/*/09_md/md.xtc"))
    assert "2" in page.attempt_label.text()
    plan = build_restart_plan(page.project_root, page.config_path, page.active_config, page.active_config, "archive")
    assert plan.earliest_stage == "md"


def test_failed_commit_restores_data_and_releases_gui_state(page, monkeypatch):
    page._begin_md_restart()
    monkeypatch.setattr(page, "_confirm_restart_plan", lambda *_: True)
    def failure(_):
        raise OSError("injected commit failure")
    monkeypatch.setattr(support, "commit_restart", failure)
    page._preview_md_restart()
    _wait(QApplication.instance(), lambda: bool(page._test_errors))
    assert "injected commit failure" in page._test_errors[0]
    assert page._restart_thread is None
    assert (page.project_root / "09_md/md.xtc").read_bytes() == b"old trajectory"
    assert page.resume_current_button.isEnabled()


def test_force_waits_for_owned_children_before_editing(page, monkeypatch):
    state = {"alive": True, "forced": False}
    class Owner:
        def alive(self):
            return [object()] if state["alive"] else []
        def force(self):
            state["forced"] = True
    page._owned_workflow = Owner()
    calls = []
    def force_backend(**kwargs):
        calls.append(kwargs)
        state["forced"] = True
    page.register_force_stop_backend(force_backend)
    monkeypatch.setattr(page, "_choose_restart_stop_mode", lambda: "force")
    page._begin_md_restart()
    assert calls == [{
        "project_root": page.project_root.resolve(),
        "config_path": page.config_path.resolve(),
        "owner": page._owned_workflow,
    }]
    page._poll_restart_stopped()
    assert page._restart_pending_after_stop and not page._restart_editing
    state["alive"] = False
    page._poll_restart_stopped()
    assert page._restart_editing and not page._restart_pending_after_stop
    journal = page.project_root / ".autogmx-control/restarts" / f"{page._restart_id}.json"
    assert json.loads(journal.read_text())["actual_stop_mode"] == "force"


def test_safe_stop_external_resume_does_not_mark_stopped_early(page, monkeypatch):
    page.external_resume_active = True
    page.run_mode = "external-resume"
    monkeypatch.setattr(page, "_choose_restart_stop_mode", lambda: "safe")
    page._begin_md_restart()
    page._poll_restart_stopped()
    assert page._restart_pending_after_stop
    page.finish_external_resume(130, cancelled=True)
    page._poll_restart_stopped()
    assert not page._test_errors and page._restart_pending_after_stop
    page._safe_stop_runtime_state = lambda: "STOPPED_SAFE"
    page._poll_restart_stopped()
    assert page._restart_editing and not page._restart_pending_after_stop


@pytest.mark.parametrize("choice", ["继续等待", "取消重新设置"])
def test_safe_timeout_never_forces_without_force_choice(page, monkeypatch, choice):
    page.external_resume_active = True
    page.run_mode = "external-resume"
    monkeypatch.setattr(page, "_choose_restart_stop_mode", lambda: "safe")
    page._begin_md_restart()
    monkeypatch.setattr(page, "_force_stop_for_restart", lambda: pytest.fail("forced without choice"))
    def click(box):
        selected = next(button for button in box.buttons() if button.text() == choice)
        selected.click()
    monkeypatch.setattr(gui.QMessageBox, "exec", click)
    page._force_stop_workflow_parent()
    if choice == "继续等待":
        assert page._workflow_stop_fallback.isActive() and page._restart_id
    else:
        assert page._restart_id is None
        assert_restart_ready(page.project_root)


def test_runner_safe_restart_does_not_fall_back_to_terminate():
    from workflow.runner import CommandRunner
    from unittest.mock import Mock
    process = Mock()
    process.poll.return_value = None
    process.send_signal.side_effect = OSError("signal not available")
    CommandRunner._request_process_stop(process, mdrun=True, allow_force=False)
    process.terminate.assert_not_called()
    process.kill.assert_not_called()


def test_force_stop_cancel_leaves_running_project_untouched(page, monkeypatch):
    page.external_resume_active = True
    page.run_mode = "external-resume"
    monkeypatch.setattr(page, "_choose_restart_stop_mode", lambda: None)
    before = {path: path.read_bytes() for path in page.project_root.rglob("*") if path.is_file()}
    page._begin_md_restart()
    assert page._restart_id is None
    assert {path: path.read_bytes() for path in page.project_root.rglob("*") if path.is_file()} == before


def test_owned_process_identity_rejects_different_project(page):
    with pytest.raises(RuntimeError, match="配置标识"):
        support.OwnedWorkflowProcess(os.getpid(), page.config_path)


def test_real_owned_child_is_terminated_without_touching_unrelated_process(page, tmp_path):
    helper = tmp_path / "helper.py"
    helper.write_text("import subprocess,sys,time\nchild=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])\nprint(child.pid,flush=True)\ntime.sleep(30)\n")
    process = QProcess()
    unrelated = QProcess()
    unrelated.start(sys.executable, ["-c", "import time; time.sleep(30)"])
    process.start(sys.executable, [str(helper), "--config", str(page.config_path)])
    assert process.waitForStarted(3000) and unrelated.waitForStarted(3000)
    try:
        assert process.waitForReadyRead(3000)
        child_pid = int(bytes(process.readAllStandardOutput()).strip())
        owner = support.OwnedWorkflowProcess(process.processId(), page.config_path)
        assert child_pid in owner.members
        owner.force()
        _wait(QApplication.instance(), lambda: not owner.alive())
        assert unrelated.state() == QProcess.Running
    finally:
        process.kill()
        unrelated.kill()
        process.waitForFinished(3000)
        unrelated.waitForFinished(3000)
