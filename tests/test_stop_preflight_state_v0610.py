from types import SimpleNamespace

import pytest
from PySide6.QtCore import QProcess
from app.gui import main_window as gui
from test_md_restart_gui_v0609 import page


class Owner:
    def __init__(self):
        self.running = True

    def alive(self):
        return [SimpleNamespace(pid=321)] if self.running else []


def test_finished_parent_does_not_enable_preflight_with_live_child(page):
    owner = Owner()
    page._owned_workflow = owner
    page._workflow_stop_requested = True
    page._process_finished(130)
    assert not page.preflight_button.isEnabled()
    assert not page.back_button.isEnabled()
    assert page.stop_button.isEnabled()
    assert page.has_active_workflow()
    assert '已安全停止' not in page.stage_label.text()
    owner.running = False
    page._observe_owned_workflow()
    assert page.preflight_button.isEnabled()
    assert page.restart_button.isEnabled()
    assert not page.has_active_workflow()


def test_preflight_checks_child_before_writing_configuration(page, monkeypatch):
    page._owned_workflow = Owner()
    monkeypatch.setattr(page, '_write_project', lambda: pytest.fail('saved config while child running'))
    page._create_and_launch(False)
    assert not page.preflight_button.isEnabled()
    assert page.stop_button.isEnabled()


@pytest.mark.parametrize("config_arg", ["missing", "mismatch", "valid"])
def test_blocked_start_restores_buttons_when_no_process_alive(page, monkeypatch, config_arg):
    monkeypatch.setattr(page, '_ensure_restart_recovered', lambda root: False)
    page.preflight_button.setEnabled(False)
    args = []
    if config_arg != "missing":
        path = page.config_path if config_arg == "valid" else page.config_path.with_name("other.yaml")
        args = ["--config", str(path)]
    page._start_workflow_process(args, 'validate', 'start', 'start')
    assert page.preflight_button.isEnabled()
    assert '启动' in page.stage_label.text()
    assert not page.has_active_workflow()


def test_safe_timeout_never_terminates_parent_automatically(page, monkeypatch):
    page._owned_workflow = Owner()
    page.process = SimpleNamespace(state=lambda: QProcess.Running,
        terminate=lambda: pytest.fail('unconfirmed parent terminate'),
        kill=lambda: pytest.fail('unconfirmed kill'))
    def choose_wait(box):
        next(button for button in box.buttons() if button.text() == '继续等待').click()
    monkeypatch.setattr(gui.QMessageBox, 'exec', choose_wait)
    page._force_stop_workflow_parent()
    assert page._workflow_stop_fallback.isActive()
    page.process = None


def test_orphaned_children_keep_stop_usable(page, monkeypatch):
    page._owned_workflow = Owner()
    page.process = None
    monkeypatch.setattr(gui.QMessageBox, 'question', lambda *a: gui.QMessageBox.Yes)
    page._stop_workflow()
    assert page._workflow_stop_requested
    assert page._workflow_stop_fallback.isActive()


def test_explicit_force_targets_owner_only(page, monkeypatch):
    owner = Owner()
    page._owned_workflow = owner
    calls = []
    page.register_force_stop_backend(lambda **kwargs: calls.append(kwargs))
    def choose_force(box):
        next(b for b in box.buttons() if b.text() == '强制结束当前项目进程树').click()
    monkeypatch.setattr(gui.QMessageBox, 'exec', choose_force)
    page._force_stop_workflow_parent()
    assert calls == [{
        'project_root': page.project_root.resolve(),
        'config_path': page.config_path.resolve(),
        'owner': owner,
    }]
    assert page._workflow_stop_requested


def test_unknown_owner_cannot_be_forced(page, monkeypatch):
    page._owned_process_error = 'access denied'
    def choose_force(box):
        next(b for b in box.buttons() if b.text() == '强制结束当前项目进程树').click()
    monkeypatch.setattr(gui.QMessageBox, 'exec', choose_force)
    page._force_stop_workflow_parent()
    assert '禁止强制' in page.stage_label.text()
    assert not page.preflight_button.isEnabled()


def test_home_resume_defers_completion_for_owned_child(page):
    page._owned_workflow = owner = Owner()
    page.external_resume_active = True
    observed = []
    status = SimpleNamespace(setText=observed.append)
    button = lambda: SimpleNamespace(setEnabled=observed.append)
    window = SimpleNamespace(project_page=page, resume_status=status,
        resume_button=button(), resume_scan_button=button(), resume_stop_button=button(),
        _resume_finished=lambda *args: observed.append('completed'))
    gui.MainWindow._resume_finished(window, 130)
    assert 'completed' not in observed
    assert page.has_active_workflow()
    owner.running = False
    page._observe_owned_workflow()
    assert observed[-1] == 'completed'
    page.external_resume_active = False


def test_real_orphan_child_blocks_edit_until_it_exits(page, tmp_path):
    import subprocess
    import sys
    import time
    from app.gui.restart_support import OwnedWorkflowProcess
    from PySide6.QtWidgets import QApplication
    release = tmp_path / 'release-child'
    child_code = ('import time,sys; from pathlib import Path; '
                  'p=Path(sys.argv[1]); deadline=time.monotonic()+20\n'
                  'while not p.exists() and time.monotonic()<deadline: time.sleep(.05)')
    parent_code = ('import subprocess,sys; '
                   f'p=subprocess.Popen([sys.executable,"-c",{child_code!r},{str(release)!r}], '
                   'stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); '
                   'print(p.pid,flush=True); input()')
    parent = subprocess.Popen([sys.executable, '-c', parent_code, '--config', str(page.config_path)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    owner = None
    try:
        child_pid = int(parent.stdout.readline())
        owner = OwnedWorkflowProcess(parent.pid, page.config_path)
        assert child_pid in owner.members
        parent.communicate('\n', timeout=5)
        page._owned_workflow = owner
        page._workflow_stop_requested = True
        page._process_finished(130)
        assert not page.preflight_button.isEnabled()
        assert page.has_active_workflow()
        release.write_text('done')
        deadline = time.monotonic() + 5
        while page.has_active_workflow() and time.monotonic() < deadline:
            page._observe_owned_workflow()
            QApplication.processEvents()
            time.sleep(.02)
        assert not page.has_active_workflow()
        assert page.preflight_button.isEnabled()
    finally:
        release.touch(exist_ok=True)
        if parent.poll() is None:
            parent.kill()
        parent.wait(timeout=5)
