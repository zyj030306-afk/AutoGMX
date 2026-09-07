import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from pathlib import Path
import pytest
from PySide6.QtWidgets import QApplication

from app.gui.console_page import ConsolePage


@pytest.fixture
def page():
    app = QApplication.instance() or QApplication([])
    widget = ConsolePage()
    yield widget
    widget.deleteLater()
    app.processEvents()


def test_console_page_starts_read_only_and_help_visible(page):
    assert page.project is None
    assert page.stop_button.isEnabled() is False
    assert 'help' in page.output.toPlainText()


def test_console_page_rejects_shell_text(page):
    page.command_input.setText('status; whoami')
    page.execute()
    assert '命令错误' in page.output.toPlainText()


def test_console_page_requires_project_for_status(page):
    page.command_input.setText('status')
    page.execute()
    assert '请先选择 project.yaml' in page.output.toPlainText()


def test_console_page_clear_is_view_only(page):
    page.command_input.setText('clear')
    page.execute()
    assert page.output.toPlainText() == ''


def test_use_command_and_read_only_project(page, tmp_path):
    cfg = tmp_path / 'project.yaml'
    cfg.write_text('project:\n  output_directory: .\n')
    page.command_input.setText(f'use "{cfg}"')
    page.execute()
    assert page.project.root == tmp_path
    assert page.project_path.text() == str(cfg)


def test_write_launch_uses_console_entry(page, tmp_path, monkeypatch):
    cfg = tmp_path / 'project.yaml'
    cfg.write_text('project:\n  output_directory: .\n')
    page.set_project(cfg)
    monkeypatch.setattr(page, '_confirm', lambda c: True)
    calls = []
    monkeypatch.setattr(page, '_launch', lambda cmd, **kw: calls.append(cmd))
    page.command_input.setText('run --from md --to md')
    page.execute()
    assert calls[0].name == 'run'


def test_stop_button_needs_confirmation(page, tmp_path, monkeypatch):
    cfg = tmp_path / 'project.yaml'
    cfg.write_text('project:\n  output_directory: .\n')
    page.set_project(cfg)
    monkeypatch.setattr(page, '_confirm', lambda c: False)
    monkeypatch.setattr(page, '_launch', lambda *a, **k: pytest.fail('cancelled stop ran'))
    page.stop()


def test_scroll_position_preserved(page):
    page.resize(900, 650)
    page.show()
    page._append('\n'.join(str(n) for n in range(600)))
    QApplication.processEvents()
    bar = page.output.verticalScrollBar()
    bar.setValue(10)
    page._append('new data')
    assert bar.value() == 10


def test_pasted_newlines_are_not_collapsed_into_a_command(page):
    from PySide6.QtCore import QMimeData
    data = QMimeData()
    data.setText('run\n--from md')
    page.command_input.insertFromMimeData(data)
    assert page.command_input.text() == ''


def wait_until(predicate, timeout=12):
    import time
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.01)
    assert predicate(), 'Qt process did not reach expected state'


def test_real_cli_status_process_keeps_project_readonly(page, tmp_path):
    cfg = tmp_path / 'project.yaml'
    cfg.write_text('project:\n  output_directory: .\n')
    page.set_project(cfg)
    before = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    page.command_input.setText('status')
    page.execute()
    wait_until(lambda: not page.has_active_work())
    assert 'active_processes' in page.output.toPlainText()
    assert '退出码：0' in page.output.toPlainText()
    assert before == {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


def test_failed_to_start_restores_controls(page, tmp_path, monkeypatch):
    import app.gui.console_page as module
    cfg = tmp_path / 'project.yaml'
    cfg.write_text('project:\n  output_directory: .\n')
    page.set_project(cfg)
    monkeypatch.setattr(page, '_confirm', lambda *_: True)
    monkeypatch.setattr(module, 'console_process_command', lambda _: (str(tmp_path/'missing.exe'), []))
    page.command_input.setText('validate')
    page.execute()
    wait_until(lambda: not page.has_active_work())
    assert page.execute_button.isEnabled()
    assert page.choose_project_button.isEnabled()
    assert '进程错误' in page.output.toPlainText()


def test_gui_real_stream_and_safe_stop(page, tmp_path, monkeypatch):
    import sys
    import subprocess
    import app.gui.console_page as module
    from app.console import ConsoleCommand
    cfg = tmp_path / 'project.yaml'
    cfg.write_text('project:\n  output_directory: .\n')
    page.set_project(cfg)
    # A real isolated process takes the same ownership lock and cooperatively
    # observes the actual stop file. No GROMACS or user's project is modified.
    code = ('import sys,time; from pathlib import Path; from workflow.project_lock import project_run_lock; '
        'from workflow.control import stop_request_path; root=Path(sys.argv[1]); '
        'ctx=project_run_lock(root,check_processes=False,clear_stop=True); ctx.__enter__(); '
        'print("LIVE",flush=True); deadline=time.monotonic()+12; '
        'exec("while not stop_request_path(root).exists() and time.monotonic()<deadline: time.sleep(.03)"); '
        'ctx.__exit__(None,None,None); sys.exit(130)')
    original = module.console_process_command
    monkeypatch.setattr(module, 'console_process_command', lambda args:
        (sys.executable, ['-u', '-c', code, str(tmp_path)]) if args[-1] == 'validate' else original(args))
    monkeypatch.setattr(page, '_confirm', lambda *_: True)
    other = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.readline()'], stdin=subprocess.PIPE)
    try:
        page._launch(ConsoleCommand('validate'))
        wait_until(lambda: 'LIVE' in page.output.toPlainText())
        assert page.process is not None and page.execute_button.isEnabled()
        with pytest.raises(ValueError, match='不能切换'):
            page.set_project(cfg)
        page.stop()
        wait_until(lambda: not page.has_active_work())
        assert '130' in page.output.toPlainText()
        assert '安全停止请求已发送' in page.output.toPlainText()
        assert other.poll() is None
    finally:
        other.communicate(b'\n', timeout=10)
        wait_until(lambda: not page.has_active_work(), timeout=15)


def test_main_window_close_blocks_active_console(monkeypatch):
    from PySide6.QtGui import QCloseEvent
    from app.gui.main_window import MainWindow, QMessageBox
    window = MainWindow()
    messages = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: messages.append(args[1]))
    monkeypatch.setattr(window.console_page, 'has_active_work', lambda: True)
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted()
    assert messages == ['控制台任务仍在运行']
    window.deleteLater()
    QApplication.processEvents()
