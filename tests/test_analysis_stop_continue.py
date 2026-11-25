"""The stopped main action reuses read-only preview and confirmed recovery."""

import json
import subprocess
import sys
from pathlib import Path

import psutil
import pytest
from PySide6.QtCore import QProcess, QThread
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QSignalSpy
from shiboken6 import isValid

from analysis import resume, standalone
from app.gui import main_window as gui
from app.gui.analysis_resume_dialog import AnalysisResumeDialog
from test_analysis_persistent_resume_v0627 import _ScientificProbe
from test_analysis_resume_gui_v0627 import snapshot
from test_analysis_single_startup_ownership import admission_page, wait_until


def waiting_environment(tmp_path, monkeypatch, app):
    page = admission_page(tmp_path, monkeypatch)
    page.start_ns.setValue(1.25)
    initialize = page._initialize_single_freeze

    def expire_environment(*args):
        page._analysis_env_ready = False
        initialize(*args)

    with monkeypatch.context() as dispatch:
        dispatch.setattr(page, "_initialize_single_freeze", expire_environment)
        page.run_button.click()
    waiting = []
    monkeypatch.setattr(page, '_start_analysis_environment_process',
                        lambda **kwargs: waiting.append(kwargs))
    wait_until(app, lambda: bool(waiting))
    assert waiting == [{"repair": False, "resume_analysis": True}]
    assert page._single_freeze_task is None
    assert page._analysis_output_lease is not None
    assert resume.read_resume_state(tmp_path / 'analysis')['state'] == 'preparing_environment'
    return page


@pytest.mark.parametrize("consent", [None, False, True], ids=["startup", "declined", "approved"])
def test_environment_probe_only_repairs_after_confirmation(
    tmp_path, monkeypatch, keep_qapplication_alive, consent,
):
    app = keep_qapplication_alive
    page = gui.AnalysisPage(start_background_checks=False)
    runtime = tmp_path / "runtime"
    record = runtime / "install" / "analysis-environment.json"
    record.parent.mkdir(parents=True)
    monkeypatch.setattr(gui, "RUNTIME_PREFIX", runtime)
    calls = []

    def command(args):
        repair = "--repair" in args
        calls.append(repair)
        payload = {"core_ready": repair, "missing_python_modules": [] if repair else ["scipy"]}
        return sys.executable, [
            "-c", "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[2]); "
                  "raise SystemExit(int(sys.argv[3]))",
            str(record), json.dumps(payload), "0" if repair else "2",
        ]

    monkeypatch.setattr(gui, "script_process_command", command)
    prompts = []
    def confirm(*args):
        prompts.append(args)
        return gui.QMessageBox.Yes if consent else gui.QMessageBox.No
    monkeypatch.setattr(gui.QMessageBox, "question", confirm)
    try:
        page._check_analysis_environment()
        if consent is not None:
            page.repair_analysis_env.click()
        wait_until(app, lambda: len(calls) >= (2 if consent else 1)
                   and page._analysis_env_process is None)
        app.processEvents()
        assert calls == ([False, True] if consent else [False])
        assert len(prompts) == int(consent is not None)
        if prompts:
            assert prompts[0][-1] == gui.QMessageBox.No
        if not consent:
            assert "本地分析环境检测未通过" in page.analysis_env_status.text()
    finally:
        dispose(page, app)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job containment")
@pytest.mark.parametrize("entry", ["environment_button", "window_close"])
def test_force_stop_only_ends_owned_environment_process_tree(
    tmp_path, monkeypatch, keep_qapplication_alive, entry,
):
    app = keep_qapplication_alive
    runtime = tmp_path / "runtime"
    (runtime / "install").mkdir(parents=True)
    (runtime / "install/installation.json").write_text(
        json.dumps({"environment_prefix": str(tmp_path / "unused-env")}),
        encoding="utf-8",
    )
    monkeypatch.setattr(gui, "RUNTIME_PREFIX", runtime)
    window = None
    if entry == "window_close":
        window = gui.MainWindow(start_background_checks=False)
        page = window.analysis_page
    else:
        page = waiting_environment(tmp_path, monkeypatch, app)
        launch = gui.AnalysisPage._start_analysis_environment_process.__get__(page)
        monkeypatch.setattr(page, "_start_analysis_environment_process", launch)

    release = tmp_path / "let-fixtures-exit"
    owned_pid_file = tmp_path / "owned-child-pid"
    outside_pid_file = tmp_path / "unrelated-child-pid"
    held_worker = """
import os, sys, time
from pathlib import Path
pid_file = Path(sys.argv[2])
staged = pid_file.with_suffix('.staged')
staged.write_text(str(os.getpid()), encoding='ascii')
staged.replace(pid_file)
deadline = time.monotonic() + 20
while not Path(sys.argv[1]).exists() and time.monotonic() < deadline:
    time.sleep(.01)
"""
    installer = f"""
import subprocess, sys
import install

def simulated_environment_operation(*args, **kwargs):
    subprocess.run(
        [sys.executable, '-c', {held_worker!r}, {str(release)!r}, {str(owned_pid_file)!r}],
        check=True, timeout=23,
    )
    return {{'core_ready': False}}, []

install.ensure_analysis_environment = simulated_environment_operation
raise SystemExit(install.main(sys.argv[1:]))
"""
    commands = []

    def command(args):
        commands.append(args)
        return sys.executable, ["-c", installer, *args[1:]]

    monkeypatch.setattr(gui, "script_process_command", command)
    unrelated = subprocess.Popen(
        [sys.executable, "-c", held_worker, str(release), str(outside_pid_file)],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        should_repair = entry == "window_close"
        page._start_analysis_environment_process(repair=should_repair, resume_analysis=not should_repair)
        wait_until(app, lambda: owned_pid_file.exists() and outside_pid_file.exists())
        process = page._analysis_env_process
        child = psutil.Process(int(owned_pid_file.read_text(encoding="ascii")))
        assert child.ppid() == process.processId() and page.force_stop_analysis_env.isEnabled()
        assert "--own-windows-process-tree" in commands[0]
        # Exercise an already approved repair queued behind this specific check.
        if not should_repair:
            monkeypatch.setattr(gui.QMessageBox, "question", lambda *args: gui.QMessageBox.Yes)
            page.repair_analysis_env.click()
            assert page._repair_after_env_check

        def request_stop():
            if window is None:
                page.force_stop_analysis_env.click()
            else:
                close = QCloseEvent()
                window.closeEvent(close)
                assert not close.isAccepted()

        prompts = []
        with monkeypatch.context() as confirmation:
            def deny(*args):
                prompts.append(args)
                return gui.QMessageBox.No

            confirmation.setattr(gui.QMessageBox, "question", deny)
            request_stop()
        assert len(prompts) == 1 and prompts[0][-1] == gui.QMessageBox.No
        assert process.state() == QProcess.Running and child.is_running()
        assert unrelated.poll() is None

        monkeypatch.setattr(gui.QMessageBox, "question", lambda *args: gui.QMessageBox.Yes)
        request_stop()
        wait_until(app, lambda: not page.has_active_work() and not child.is_running())
        assert unrelated.poll() is None
        assert len(commands) == 1
        assert page._analysis_env_process is None and page._analysis_env_ready is False
        assert not page.force_stop_analysis_env.isEnabled()
        assert page.repair_analysis_env.isEnabled()
        assert "已强制停止" in page.analysis_env_status.text()
        assert not (runtime / "install/analysis-environment.json").exists()
        if window is None:
            assert page._analysis_output_lease is None
            assert resume.read_resume_state(tmp_path / "analysis")["state"] == "cancelled"
        else:
            window._window_settings = gui.QSettings(str(tmp_path / "window.ini"), gui.QSettings.IniFormat)
            close = QCloseEvent()
            window.closeEvent(close)
            assert close.isAccepted()
    finally:
        release.touch()
        unrelated.wait(timeout=5)
        if window is None:
            dispose(page, app)
        else:
            wait_until(app, lambda: not page.has_active_work())
            window.deleteLater()
            app.processEvents()


def stopped_page(tmp_path, monkeypatch, app):
    page = waiting_environment(tmp_path, monkeypatch, app)
    page._stop_analysis()
    wait_until(app, lambda: not page.has_active_work())
    assert page.run_button.text() == '从断点继续分析'
    assert page._analysis_log_run.cleanup_started
    assert page._analysis_output_lease is None
    return page


def forbid_picker(monkeypatch):
    monkeypatch.setattr(gui.QFileDialog, 'getExistingDirectory',
                        lambda *args: pytest.fail('main continue must use its original directory'))


def drive_preview(monkeypatch, app, action):
    """Keep the actual dialog, I/O worker and signals; bound its modal loop."""
    dialogs, errors = [], []

    def execute(dialog):
        dialogs.append(dialog)
        try:
            assert QThread.currentThread() is app.thread()
            wait_until(app, lambda: dialog._thread is None)
            assert dialog.inspection is not None
            action(dialog)
        except BaseException as exc:
            # Exceptions crossing QPushButton's C++ signal boundary can be
            # printed and swallowed by PySide. Assert them in the test body.
            errors.append(exc)
            dialog.reject()
        return dialog.result()

    monkeypatch.setattr(AnalysisResumeDialog, 'exec', execute)
    return dialogs, errors


def dispose(page, app):
    wait_until(app, lambda: not page.has_active_work())
    page.deleteLater()
    app.processEvents()


def test_main_continue_confirms_original_request_once(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = stopped_page(tmp_path, monkeypatch, app)
    root = tmp_path / 'analysis'
    request_bytes = (root / 'request.json').read_bytes()
    request = resume.read_frozen_request(root)
    page.start_ns.setValue(99)
    page.max_analysis_frames.setValue(17)
    launches, background = [], []
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker',
                        lambda *a, **k: _ScientificProbe(lambda: launches.append((a, k))))
    original = resume.revalidate_confirmed_resume

    def revalidate(*args, **kwargs):
        background.append(QThread.currentThread())
        return original(*args, **kwargs)

    monkeypatch.setattr(resume, 'revalidate_confirmed_resume', revalidate)
    forbid_picker(monkeypatch)

    def confirm(dialog):
        assert dialog.output_dir == root
        assert dialog.inspection.status is resume.ResumeStatus.RESUMABLE_EXACT
        assert dialog.inspection.request == request
        assert not page._single_admission_pending and not page.has_active_work()
        # Both entry points share one display guard during the nested loop.
        page.run_button.click()
        page.resume_analysis_button.click()
        assert len(dialogs) == 1
        dialog.confirm_button.click()
        job = page._preparation_job
        assert job is not None and job.context.action == 'resume'
        dialog.confirm_button.click()
        page._run()
        wait_until(app, lambda: bool(launches) and not page.has_active_work())
        assert page._preparation_job is None

    dialogs, errors = drive_preview(monkeypatch, app, confirm)
    try:
        page.run_button.click()
        assert not errors, errors
        assert len(dialogs) == 1
        assert len(launches) == 1
        args, _ = launches[0]
        assert args[1] == root and args[3] == 1.25
        assert args[9] == request['request']['max_analysis_frames']
        assert page.start_ns.value() == 1.25
        assert background and all(thread is not app.thread() for thread in background)
        assert (root / 'request.json').read_bytes() == request_bytes
        assert resume.read_resume_state(root)['resume_count'] == 1
        assert page._analysis_output_lease is None
    finally:
        dispose(page, app)


@pytest.mark.parametrize('evidence', ['request', 'state'])
def test_main_preview_cancel_is_byte_preserving(tmp_path, monkeypatch, keep_qapplication_alive, evidence):
    app = keep_qapplication_alive
    page = stopped_page(tmp_path, monkeypatch, app)
    root = tmp_path / 'analysis'
    if evidence == 'state':
        # A damaged run still opens inspection; existence never grants resume.
        (root / 'request.json').unlink()
    before = snapshot(root)
    forbid_picker(monkeypatch)
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker', lambda *a, **k: pytest.fail('preview launched science'))
    dialogs, errors = drive_preview(monkeypatch, app, lambda dialog: dialog.cancel_button.click())
    try:
        page.run_button.click()
        assert not errors, errors
        assert len(dialogs) == 1 and dialogs[0].output_dir == root
        assert snapshot(root) == before
        assert page._analysis_log_run.cleanup_started
        assert not page.has_active_work()
    finally:
        dispose(page, app)


def test_changed_output_starts_fresh_request(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = stopped_page(tmp_path, monkeypatch, app)
    root, fresh = tmp_path / 'analysis', tmp_path / 'fresh'
    before = snapshot(root)
    page.output.setText(str(fresh))
    page.start_ns.setValue(2.5)
    page._analysis_env_ready = True
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    launched = []
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker',
                        lambda *a, **k: _ScientificProbe(lambda: launched.append(a)))
    monkeypatch.setattr(AnalysisResumeDialog, 'exec', lambda self: pytest.fail('new output opened preview'))
    try:
        page.run_button.click()
        wait_until(app, lambda: bool(launched) and not page.has_active_work())
        assert len(launched) == 1 and launched[0][1] == fresh
        assert resume.read_frozen_request(fresh)['request']['start_ns'] == 2.5
        assert snapshot(root) == before
    finally:
        dispose(page, app)


def test_unpublished_cancel_retries_without_preview(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    monkeypatch.setattr(standalone, 'choose_analysis_sampling', lambda *a, **k: {'selected_interval_frames': 1})

    def cancel_confirmation(*args):
        page._stop_analysis()
        return gui.QMessageBox.Yes

    monkeypatch.setattr(gui.QMessageBox, 'question', cancel_confirmation)
    monkeypatch.setattr(AnalysisResumeDialog, 'exec', lambda self: pytest.fail('unpublished cancellation opened preview'))
    launched = []
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker',
                        lambda *a, **k: _ScientificProbe(lambda: launched.append(1)))
    try:
        page.run_button.click()
        wait_until(app, lambda: not page.has_active_work())
        assert not (tmp_path / 'analysis' / 'request.json').exists()
        assert not (tmp_path / 'analysis' / 'state.json').exists()
        monkeypatch.setattr(standalone, 'choose_analysis_sampling', lambda *a, **k: {'selected_interval_frames': 100})
        page.run_button.click()
        wait_until(app, lambda: bool(launched) and not page.has_active_work())
        assert launched == [1]
        assert resume.read_frozen_request(tmp_path / 'analysis')['inputs']
    finally:
        dispose(page, app)


def test_batch_entry_keeps_existing_dispatch(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = stopped_page(tmp_path, monkeypatch, app)
    before = snapshot(tmp_path / 'analysis')
    page._dataset_discovery = object()
    page._analysis_env_ready = True
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    plan, comparison, started = object(), object(), []
    from workflow.task_readiness import TaskReadiness
    monkeypatch.setattr(page, "_analysis_start_readiness", lambda **_: TaskReadiness())
    page._refresh_analysis_start()
    monkeypatch.setattr(page, '_build_batch_plan', lambda: plan)
    monkeypatch.setattr(page, '_build_comparison_request', lambda value: comparison)
    monkeypatch.setattr(page, '_start_batch', lambda *args: started.append(args))
    monkeypatch.setattr(AnalysisResumeDialog, 'exec', lambda self: pytest.fail('batch opened single preview'))
    try:
        page.run_button.click()
        assert started == [(plan, comparison)]
        assert snapshot(tmp_path / 'analysis') == before
    finally:
        dispose(page, app)


def test_picker_nested_clicks_share_preview_guard(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = stopped_page(tmp_path, monkeypatch, app)
    root = tmp_path / 'analysis'
    before, picks = snapshot(root), []

    def pick(*args):
        picks.append(1)
        if len(picks) > 1:
            return ''  # Keep a regression bounded instead of recursing forever.
        page.run_button.click()
        page.resume_analysis_button.click()
        return str(root)

    monkeypatch.setattr(gui.QFileDialog, 'getExistingDirectory', pick)
    dialogs, errors = drive_preview(monkeypatch, app, lambda dialog: dialog.cancel_button.click())
    try:
        page.resume_analysis_button.click()
        assert not errors, errors
        assert picks == [1] and len(dialogs) == 1
        assert snapshot(root) == before
        assert not page._resume_preview_displaying
    finally:
        dispose(page, app)


def test_owned_environment_blocks_preview_and_main_action(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = waiting_environment(tmp_path, monkeypatch, app)
    root = tmp_path / 'analysis'

    def readable_evidence():
        return {path.relative_to(root): path.read_bytes() for path in root.rglob('*')
                if path.is_file() and path.name != 'writer.lock'}

    run, lease = page._analysis_log_run, page._analysis_output_lease
    forbid_picker(monkeypatch)
    monkeypatch.setattr(gui.QMessageBox, 'information', lambda *a: None)
    monkeypatch.setattr(AnalysisResumeDialog, 'exec', lambda self: pytest.fail('owned output opened preview'))
    try:
        before = readable_evidence()
        page._run()
        page._preview_existing_analysis()
        assert page._analysis_log_run is run and page._analysis_output_lease is lease
        assert readable_evidence() == before
        with pytest.raises(resume.OutputLeaseError):
            resume.acquire_output_lease(root, resume.read_frozen_request(root)['request_digest'])
    finally:
        page._stop_analysis()
        dispose(page, app)


def test_main_continue_refuses_changed_input(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = stopped_page(tmp_path, monkeypatch, app)
    root = tmp_path / 'analysis'
    page._inputs.topology.write_bytes(b'changed after stop')
    before = snapshot(root)
    forbid_picker(monkeypatch)
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker', lambda *a, **k: pytest.fail('changed input launched science'))

    def refuse(dialog):
        assert dialog.inspection.status is resume.ResumeStatus.INPUT_CHANGED
        assert not dialog.confirm_button.isEnabled()
        dialog.confirm_button.click()
        assert page._preparation_job is None
        dialog.cancel_button.click()

    dialogs, errors = drive_preview(monkeypatch, app, refuse)
    try:
        page.run_button.click()
        assert not errors, errors
        assert len(dialogs) == 1
        assert snapshot(root) == before
    finally:
        dispose(page, app)


def held_environment_command(ready, release, code=0):
    script = ('import pathlib,signal,sys,time\n'
              'signal.signal(signal.SIGTERM,signal.SIG_IGN)\n'
              'pathlib.Path(sys.argv[1]).touch()\n'
              'deadline=time.monotonic()+15\n'
              'while not pathlib.Path(sys.argv[2]).exists() and time.monotonic()<deadline:\n'
              ' time.sleep(.01)\n'
              'print("bounded environment exit", end="")\n'
              'sys.exit(int(sys.argv[3]))\n')
    return sys.executable, ['-c', script, str(ready), str(release), str(code)]


@pytest.mark.parametrize('branch', ['environment', 'before_science'])
def test_cancel_write_failure_still_finishes_owned_run(tmp_path, monkeypatch, keep_qapplication_alive, branch):
    app = keep_qapplication_alive
    page = waiting_environment(tmp_path, monkeypatch, app)
    root = tmp_path / 'analysis'
    request = resume.read_frozen_request(root)
    evidence = {name: (root / name).read_bytes() for name in ('request.json', 'state.json')}
    run = page._analysis_log_run
    writes = []
    process = None
    release = tmp_path / 'environment-exit'
    if branch == 'environment':
        # A bounded external-process stand-in exercises stop/real exit;
        # no installer, GROMACS command or MD calculation is executed.
        process = QProcess(page)
        exited = QSignalSpy(process.finished)
        ready = tmp_path / 'environment-running'
        process.start(*held_environment_command(ready, release))
        assert process.waitForStarted(2000)
        page._analysis_env_process = process
        wait_until(app, ready.exists)

    def fail_write(*args, **kwargs):
        writes.append(args[1])
        raise PermissionError('persistent cancellation state sentinel')

    try:
        with monkeypatch.context() as fault:
            fault.setattr(gui, 'transition_resume_state', fail_write)
            if branch == 'environment':
                page._stop_analysis()
                page._stop_analysis()
                app.processEvents()
                assert process.state() == QProcess.Running and exited.count() == 0
                with pytest.raises(resume.OutputLeaseError) as busy:
                    with resume.acquire_output_lease(root, request['request_digest']):
                        pass
                assert busy.value.status is resume.ResumeStatus.ACTIVE_OUTPUT_LOCK
                assert writes == [] and not run.cleanup_started
                assert page._analysis_output_lease is run.owned_lease is not None
                assert page.has_active_work() and not page.run_button.isEnabled()
                assert not page.stop_analysis_button.isEnabled() and not page.start_ns.isEnabled()
                page._run()
                assert page._analysis_log_run is run
                release.touch()
            else:
                # Inject the cancellation flag at the last pre-science boundary.
                page._analysis_cancel_requested = True
                page._start_frozen_single_analysis()
            wait_until(app, lambda: not page.has_active_work())
            assert writes == ['cancelled']
            assert run.finish_requested and run.cleanup_started
            assert run.worker_finished and run.presentation_finished and not run.producer_threads
            assert run.owned_lease is None and page._analysis_output_lease is None
            if process is not None:
                assert exited.count() == 1
                assert page._analysis_env_process is None
                assert page.run_button.isEnabled() and page.start_ns.isEnabled()
            assert all((root / name).read_bytes() == data for name, data in evidence.items())
            assert 'persistent cancellation state sentinel' in page.log.toPlainText()
            with resume.acquire_output_lease(root, request['request_digest']):
                pass
    finally:
        # On RED, remove the injected fault before asking normal stop to tidy up.
        if page.has_active_work() or page._analysis_output_lease is not None:
            page._stop_analysis()
        if process is not None and isValid(process) and process.state() != QProcess.NotRunning:
            release.touch()
            assert process.waitForFinished(2000)
        dispose(page, app)


def test_environment_stop_accepts_only_owned_exit_and_allows_retry(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = waiting_environment(tmp_path, monkeypatch, app)
    root = tmp_path / 'analysis'
    request_bytes = (root / 'request.json').read_bytes()
    runtime = tmp_path / 'runtime'
    install_dir = runtime / 'install'
    install_dir.mkdir(parents=True)
    python_prefix = Path(sys.executable).parent if sys.platform == "win32" else Path(sys.executable).parent.parent
    (install_dir / "installation.json").write_text(json.dumps({
        "environment_prefix": str(python_prefix), "gromacs_command": sys.executable,
    }))
    monkeypatch.setattr(gui, 'RUNTIME_PREFIX', runtime)
    launch = gui.AnalysisPage._start_analysis_environment_process.__get__(page)
    monkeypatch.setattr(page, '_start_analysis_environment_process', launch)
    gates = []
    stop_files = []

    def command(args):
        stop_files.append(Path(args[args.index('--cancel-file') + 1]))
        ready, release = (tmp_path / f'{kind}-{len(gates)}' for kind in ('ready', 'exit'))
        gates.append((ready, release))
        return held_environment_command(ready, release, 19 if len(gates) == 1 else 0)

    monkeypatch.setattr(gui, 'script_process_command', command)
    try:
        launch(repair=True, resume_analysis=True)
        old = page._analysis_env_process
        # Keep the retired sender alive until replay; page disposal owns it.
        monkeypatch.setattr(old, 'deleteLater', lambda: None)
        wait_until(app, gates[0][0].exists)
        assert stop_files[0].parent.is_dir() and not stop_files[0].exists()
        with monkeypatch.context() as fault:
            def deny_signal(path, *args, **kwargs):
                raise PermissionError('stop marker sentinel')

            fault.setattr(Path, 'touch', deny_signal)
            page._stop_analysis()
            assert page.stop_analysis_button.isEnabled() and not stop_files[0].exists()
            assert 'stop marker sentinel' in page.log.toPlainText()
            assert page._analysis_output_lease is not None and old.state() == QProcess.Running
        page.stop_analysis_button.click()
        assert stop_files[0].is_file()
        old.finished.emit(0, QProcess.NormalExit)
        old.errorOccurred.emit(QProcess.FailedToStart)
        launch(repair=True, resume_analysis=True)
        assert len(gates) == 1 and page._analysis_env_process is old
        assert resume.read_resume_state(root)['state'] == 'preparing_environment'
        assert not page._run_after_env_repair and not page._repair_after_env_check
        gates[0][1].touch()
        wait_until(app, lambda: not page.has_active_work())
        assert not stop_files[0].parent.exists()
        assert page._analysis_env_process is None and page._analysis_output_lease is None
        assert resume.read_resume_state(root)['state'] == 'cancelled'
        assert '退出码：19' in page.analysis_env_failure_log.toPlainText()
        assert 'bounded environment exit' in page.analysis_env_failure_log.toPlainText()
        assert (root / 'request.json').read_bytes() == request_bytes

        launch(repair=False)
        new = page._analysis_env_process
        wait_until(app, gates[1][0].exists)
        assert stop_files[1] != stop_files[0] and not stop_files[1].exists()
        before = (page.analysis_env_status.text(), page.log.toPlainText())
        old.finished.emit(7, QProcess.NormalExit)
        old.errorOccurred.emit(QProcess.FailedToStart)
        old.started.emit()
        assert page._analysis_env_process is new and new.state() == QProcess.Running
        assert before == (page.analysis_env_status.text(), page.log.toPlainText())
        (runtime / 'install/analysis-environment.json').write_text(json.dumps({
            "core_ready": True, "environment_prefix": str(python_prefix), "gromacs_command": sys.executable,
        }))
        gates[1][1].touch()
        wait_until(app, lambda: page._analysis_env_process is None)
        assert not stop_files[1].parent.exists()
        assert page._analysis_env_ready and len(gates) == 2
        assert resume.read_resume_state(root)['state'] == 'cancelled'
    finally:
        for _, release in gates:
            release.touch()
        dispose(page, app)


@pytest.mark.parametrize('stop_during_start', [False, True])
def test_environment_failed_to_start_finishes_owned_run(tmp_path, monkeypatch, keep_qapplication_alive, stop_during_start):
    app = keep_qapplication_alive
    page = waiting_environment(tmp_path, monkeypatch, app)
    errors = []

    class ObservedProcess(QProcess):
        def __init__(self, parent):
            super().__init__(parent)
            self.errorOccurred.connect(errors.append)
            if stop_during_start:
                self.stateChanged.connect(self.stop_starting_process)

        def stop_starting_process(self, state):
            if state == QProcess.Starting:
                page._stop_analysis()

    monkeypatch.setattr(gui, 'QProcess', ObservedProcess)
    monkeypatch.setattr(gui, 'script_process_command', lambda _: (str(tmp_path / 'missing.exe'), []))
    try:
        gui.AnalysisPage._start_analysis_environment_process(page, repair=True, resume_analysis=True)
        wait_until(app, lambda: bool(errors) and not page.has_active_work())
        assert errors == [QProcess.FailedToStart]
        assert page._analysis_env_process is None and page._analysis_output_lease is None
        assert page.run_button.isEnabled() and page.start_ns.isEnabled()
        assert '未启动' in page.analysis_env_failure_log.toPlainText()
        assert resume.read_resume_state(tmp_path / 'analysis')['state'] == (
            'cancelled' if stop_during_start else 'failed')
    finally:
        dispose(page, app)


def test_real_installer_quits_cooperatively_from_gui(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = waiting_environment(tmp_path, monkeypatch, app)
    prefix = tmp_path / 'isolated runtime'
    monkeypatch.setattr(gui, 'RUNTIME_PREFIX', prefix)
    markers, exits = [], []

    class StopAtStart(QProcess):
        def __init__(self, parent):
            super().__init__(parent)
            self.stateChanged.connect(self.stop_when_starting)
            self.finished.connect(lambda code, status: exits.append((code, status)))

        def stop_when_starting(self, state):
            if state == QProcess.Starting:
                page._stop_analysis()
                marker = Path(page._analysis_env_control.name) / 'stop'
                markers.append((marker, marker.exists(), page._analysis_output_lease is not None))

    monkeypatch.setattr(gui, 'QProcess', StopAtStart)
    try:
        gui.AnalysisPage._start_analysis_environment_process(page, repair=True, resume_analysis=True)
        wait_until(app, lambda: bool(exits) and not page.has_active_work())
        assert exits == [(130, QProcess.NormalExit)]
        assert len(markers) == 1 and markers[0][1:] == (True, True)
        assert not markers[0][0].parent.exists()
        assert json.loads((prefix / 'install/install-progress.json').read_bytes())['status'] == 'CANCELLED'
        assert not (prefix / 'install/analysis-environment.json').exists()
        assert not (prefix / 'mamba-root').exists()
        assert resume.read_resume_state(tmp_path / 'analysis')['state'] == 'cancelled'
        assert page._analysis_output_lease is None and page.analysis_env_failure_log.isHidden()
    finally:
        dispose(page, app)


def test_freeze_callback_cancel_saves_once_and_finishes(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    original = page._on_single_request_frozen
    writes, evidence = [], {}

    def fail_write(*args, **kwargs):
        writes.append(args[1])
        raise PermissionError('persistent freeze cancellation sentinel')

    def cancelled_result(request, task):
        # Fault injection at the GUI handoff after real publication/native exit.
        assert task.native_exit.is_set() and task.disposed
        evidence.update({name: (tmp_path / 'analysis' / name).read_bytes()
                         for name in ('request.json', 'state.json')})
        page._analysis_cancel_requested = True
        original(request, task)

    monkeypatch.setattr(page, '_on_single_request_frozen', cancelled_result)
    monkeypatch.setattr(gui, 'transition_resume_state', fail_write)
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker', lambda *a, **k: pytest.fail('cancelled freeze launched science'))
    try:
        page.run_button.click()
        wait_until(app, lambda: not page.has_active_work())
        assert writes == ['preparing_environment']
        run = page._analysis_log_run
        assert run.finish_requested and run.cleanup_started and not run.producer_threads
        assert page._analysis_output_lease is None
        assert all((tmp_path / 'analysis' / name).read_bytes() == data for name, data in evidence.items())
        assert 'persistent freeze cancellation sentinel' in page.log.toPlainText()
        request = resume.read_frozen_request(tmp_path / 'analysis')
        with resume.acquire_output_lease(tmp_path / 'analysis', request['request_digest']):
            pass
    finally:
        dispose(page, app)
