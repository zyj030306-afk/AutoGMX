"""First single-analysis admission owns outputs and every freeze producer."""

import time
import threading
import json
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QThread, Signal, Slot, Qt
from PySide6.QtGui import QCloseEvent
from shiboken6 import delete, isValid

from analysis import resume, standalone
from app.gui import main_window as gui
from app.gui.analysis_resume_worker import AnalysisResumeIOWorker
from workflow.control import request_stop
from test_analysis_persistent_resume_v0627 import (
    _page, _ScientificProbe, make_analysis_page,
)


def wait_until(app, predicate):
    deadline = time.monotonic() + 5
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    assert predicate(), "freeze ownership did not settle"


def admission_page(tmp_path, monkeypatch):
    page = make_analysis_page(monkeypatch)
    page._inputs = _page(tmp_path)._inputs
    page.output.setText(str(tmp_path / 'analysis'))
    page._analysis_env_ready = True
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    monkeypatch.setattr(page, '_selected_flags', lambda: ['rmsd'])
    monkeypatch.setattr(page, '_selected_residue_workflow_request', lambda *a, **k: None)
    page._refresh_analysis_start()
    monkeypatch.setattr(standalone, 'choose_analysis_sampling',
                        lambda *a, **k: {'selected_interval_frames': 100})
    monkeypatch.setattr(gui.QMessageBox, 'critical', lambda *a: None)
    monkeypatch.setattr(gui.QMessageBox, 'warning', lambda *a: None)
    return page


def explicit_retry(page, monkeypatch, app):
    launches = []
    monkeypatch.setattr(gui, 'QThread', QThread)
    monkeypatch.setattr(gui, 'AnalysisResumeIOWorker', AnalysisResumeIOWorker)
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker',
                        lambda *a, **k: _ScientificProbe(lambda: launches.append(1)))
    page._run()
    wait_until(app, lambda: bool(launches) and not page.has_active_work())
    assert launches == [1]
    assert page._analysis_output_lease is None


def test_competing_owner_preserves_live_log(tmp_path, monkeypatch, keep_qapplication_alive):
    page = admission_page(tmp_path, monkeypatch)
    root = tmp_path / 'analysis'
    live = root / 'logs' / 'analysis_live.log'
    live.parent.mkdir(parents=True)
    live.write_bytes(b'old-owner-log\n')
    try:
        with resume.acquire_output_lease(root, None) as lease:
            worker = AnalysisResumeIOWorker('freeze', gui.build_single_analysis_request(_page(tmp_path)), root, lease=lease)
            worker.run()
            worker.deleteLater()
            request_stop(root, scope='analysis', reason='owner stop')
            (root / 'result.txt').write_bytes(b'owner result')
            before = {p.relative_to(root): p.read_bytes() for p in root.rglob('*')
                      if p.is_file() and p.name != 'writer.lock'}
            page._run()
            after = {p.relative_to(root): p.read_bytes() for p in root.rglob('*')
                     if p.is_file() and p.name != 'writer.lock'}
            assert after == before
            assert page.run_button.isEnabled()
            assert not page.has_active_work()
            assert page._analysis_output_lease is None
            digest = resume.read_frozen_request(root)['request_digest']
            with pytest.raises(resume.OutputLeaseError) as caught:
                resume.acquire_output_lease(root, digest)
            assert caught.value.status == resume.ResumeStatus.ACTIVE_OUTPUT_LOCK
        with resume.acquire_output_lease(root, resume.read_frozen_request(root)['request_digest']):
            pass
        page.output.setText(str(tmp_path / 'fresh-retry'))
        explicit_retry(page, monkeypatch, keep_qapplication_alive)
    finally:
        page._analysis_eta_timer.stop()
        page.deleteLater()
        keep_qapplication_alive.processEvents()


class HeldFreezeWorker(QObject):
    """A real QObject slot with bounded entry/exit barriers, never a fake thread."""

    progress = Signal(str, float)
    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal()
    capability_question = Signal(object)

    def __init__(self, *args, barriers, mode='normal', **kwargs):
        super().__init__()
        self.io = AnalysisResumeIOWorker(*args, **kwargs)
        self.io.setParent(self)
        self.identity_registry = self.io.identity_registry
        self.io.progress.connect(self.progress)
        self.io.succeeded.connect(self.succeeded)
        self.io.failed.connect(self.failed)
        self.io.finished.connect(self.finished)
        self.io.capability_question.connect(self.capability_question)
        self.barriers = barriers
        self.mode = mode

    @Slot()
    def run(self):
        self.barriers.worker_thread = QThread.currentThread()
        self.barriers.entered.set()
        if not self.barriers.entry.wait(5):
            self.failed.emit('test entry barrier timed out')
            self.finished.emit()
            return
        if self.mode == 'no_terminal':
            self.finished.emit()
        else:
            self.io.run()
        self.barriers.terminal.set()
        self.barriers.exit.wait(5)


def barriers():
    return SimpleNamespace(**{name: threading.Event() for name in ('entered', 'entry', 'terminal', 'exit')})


def assert_close_refused(page, monkeypatch):
    messages = []
    window = SimpleNamespace(
        prepared_md_page=None,
        project_page=SimpleNamespace(has_active_runtime_task=lambda: False,
                                     _restart_id=None, has_active_workflow=lambda: False),
        analysis_page=page, console_page=SimpleNamespace(has_active_work=lambda: False),
        resume_process=None, statusBar=lambda: SimpleNamespace(showMessage=messages.append),
    )
    event = QCloseEvent()
    gui.MainWindow.closeEvent(window, event)
    assert not event.isAccepted()
    assert messages


@pytest.mark.parametrize('fault', ['start_after', 'already_exited', 'unknown', 'stop_before_gate', 'no_terminal'])
def test_native_producer_retains_ownership_until_exit(tmp_path, monkeypatch, keep_qapplication_alive, fault):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    held = barriers()
    calls = []
    original_freeze = AnalysisResumeIOWorker._freeze

    def freeze(worker):
        calls.append('freeze')
        return original_freeze(worker)

    monkeypatch.setattr(AnalysisResumeIOWorker, '_freeze', freeze)

    class Thread(QThread):
        native_started = False

        def start(self):
            super().start()
            self.native_started = True
            assert held.entered.wait(2)
            if fault == 'already_exited':
                held.entry.set()
                held.exit.set()
                assert page._single_freeze_task.native_exit.wait(2)
                raise RuntimeError('native exit before start returned')
            if fault == 'start_after':
                raise RuntimeError('after native start')
            if fault == 'stop_before_gate':
                page._stop_analysis()

        def isRunning(self):
            if fault == 'unknown' and self.native_started:
                raise RuntimeError('unobservable native state')
            return super().isRunning()

    monkeypatch.setattr(gui, 'QThread', Thread)
    monkeypatch.setattr(gui, 'AnalysisResumeIOWorker', lambda *a, **k: HeldFreezeWorker(
        *a, **k, barriers=held, mode='no_terminal' if fault in {'no_terminal', 'already_exited'} else 'normal'))
    monkeypatch.setattr(page, '_start_analysis_environment_process', lambda **k: calls.append('environment'))
    thread = None
    try:
        page._run()
        task = page._single_freeze_task
        thread = task.thread
        lease = page._analysis_output_lease
        assert task.current()
        assert QThread.isRunning(thread) is (fault != 'already_exited')
        assert held.worker_thread is thread
        assert not page.run_button.isEnabled() and not page.start_ns.isEnabled()
        assert page.has_active_work()
        with pytest.raises(resume.OutputLeaseError):
            resume.acquire_output_lease(tmp_path / 'analysis', None)
        page._run()
        assert page._single_freeze_task is task
        assert page._analysis_output_lease is lease
        if fault in {'start_after', 'unknown'}:
            task.worker.succeeded.emit({'output_dir': str(task.run.root), 'request_digest': 'a' * 64})
            assert task.result is None and task.failure is not None
        assert_close_refused(page, monkeypatch)
        assert page._single_freeze_task is task and not page._closing
        assert task.cancel_event.is_set()
        held.entry.set()
        wait_until(app, held.terminal.is_set)
        assert page.has_active_work() and page._analysis_output_lease is lease
        assert task.native_exit.is_set() is (fault == 'already_exited')
        assert calls == []
        assert not (tmp_path / 'analysis' / 'request.json').exists()
        held.exit.set()
        wait_until(app, lambda: not page.has_active_work())
        assert task.native_exit.is_set()
        assert page._analysis_output_lease is None and page.start_ns.isEnabled()
        explicit_retry(page, monkeypatch, app)
        assert calls == ['freeze']
    finally:
        held.entry.set()
        held.exit.set()
        if thread is not None and isValid(thread):
            wait_until(app, lambda: not QThread.isRunning(thread))
        page.deleteLater()
        app.processEvents()


class QueuedRun(QObject):
    requested = Signal()

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.requested.connect(self.invoke, Qt.QueuedConnection)

    @Slot()
    def invoke(self):
        self.page._run()


def test_nested_admission_during_preview_is_ignored(tmp_path, monkeypatch, keep_qapplication_alive):
    page = admission_page(tmp_path, monkeypatch)
    previews = []
    queued = QueuedRun(page)

    def preview(*args, **kwargs):
        previews.append(1)
        queued.requested.emit()
        return {'selected_interval_frames': 100}

    monkeypatch.setattr(standalone, 'choose_analysis_sampling', preview)
    try:
        explicit_retry(page, monkeypatch, keep_qapplication_alive)
        assert previews == [1]
    finally:
        page.deleteLater()
        keep_qapplication_alive.processEvents()


class ForeignEmitter(QObject):
    succeeded = Signal(object)
    finished = Signal()


def test_post_freeze_state_save_failure_finalizes_without_rewriting_evidence(
    tmp_path, monkeypatch, keep_qapplication_alive,
):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    held = barriers()
    callbacks, transitions, errors = [], [], []
    original_transition = gui.transition_resume_state
    original_hook = sys.excepthook

    def record_exception(*args):
        errors.append(args[1])
        original_hook(*args)  # preserve the original Qt callback diagnostic

    def denied_transition(*args, **kwargs):
        transitions.append((args, kwargs))
        raise PermissionError('persistent post-freeze state save denied')

    monkeypatch.setattr(sys, 'excepthook', record_exception)
    monkeypatch.setattr(gui, 'transition_resume_state', denied_transition)
    monkeypatch.setattr(gui, 'AnalysisResumeIOWorker', lambda *a, **k: HeldFreezeWorker(*a, **k, barriers=held))
    monkeypatch.setattr(page, '_start_analysis_environment_process', lambda **k: callbacks.append('environment'))
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker', lambda *a, **k: callbacks.append('science'))
    thread = None
    try:
        page._run()
        task = page._single_freeze_task
        thread, worker = task.thread, task.worker
        held.entry.set()
        wait_until(app, lambda: held.terminal.is_set() and task.result is not None)
        root = task.run.root
        before = {name: (root / name).read_bytes() for name in ('request.json', 'state.json')}
        assert json.loads(before['state.json'])['state'] == 'created'
        assert transitions == [] and not task.native_exit.is_set()
        held.exit.set()
        wait_until(app, lambda: task.native_exit.is_set() and (errors or not page.has_active_work()))
        assert not errors, 'state persistence failure escaped the Qt callback'
        assert callbacks == []
        assert task.disposed and not isValid(worker)
        assert task.run.worker_finished and not task.run.producer_threads
        assert task.run.finish_requested and task.run.presentation_finished and task.run.cleanup_started
        assert task.run.tail is None and page._single_freeze_task is None
        assert page._analysis_output_lease is None
        assert page.run_button.isEnabled() and page.start_ns.isEnabled()
        assert '失败状态无法保存' in page.log.toPlainText()
        assert 'persistent post-freeze state save denied' in page.log.toPlainText()
        assert '失败状态无法保存' in page._analysis_failure_log.read_text(encoding='utf-8')
        assert {name: (root / name).read_bytes() for name in before} == before
        assert len(transitions) == 2  # preparing_environment and guarded failed-save attempt
        log_before = (root / 'logs' / 'analysis_live.log').read_bytes()
        page._on_single_freeze_failed('duplicate failure')
        page._on_single_freeze_failed('duplicate failure again')
        assert len(transitions) == 2 and not errors and callbacks == []
        assert (root / 'logs' / 'analysis_live.log').read_bytes() == log_before
        digest = json.loads(before['request.json'])['request_digest']
        with resume.acquire_output_lease(root, digest):
            pass
        assert {name: (root / name).read_bytes() for name in before} == before
        monkeypatch.setattr(gui, 'transition_resume_state', original_transition)
        page._analysis_env_ready = True
        monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
        page.output.setText(str(tmp_path / 'fresh-retry'))
        explicit_retry(page, monkeypatch, app)
        assert {name: (root / name).read_bytes() for name in before} == before
    finally:
        held.entry.set()
        held.exit.set()
        if thread is not None and isValid(thread):
            wait_until(app, lambda: not thread.isRunning())
        page.deleteLater()
        app.processEvents()


@pytest.mark.parametrize('cancel', [False, True])
def test_committed_freeze_waits_for_exit_and_rejects_duplicate_or_foreign_success(
    tmp_path, monkeypatch, keep_qapplication_alive, cancel,
):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    page.start_ns.setValue(1.25)
    page.analysis_cpu_threads.setValue(2)
    page.animation_fps.setEnabled(False)
    held = barriers()
    launches = []
    monkeypatch.setattr(gui, 'AnalysisResumeIOWorker', lambda *a, **k: HeldFreezeWorker(*a, **k, barriers=held))
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker', lambda *a, **k: _ScientificProbe(lambda: launches.append((a, k))))
    thread = None
    try:
        page._run()
        task = page._single_freeze_task
        thread, worker = task.thread, task.worker
        wait_until(app, held.entered.is_set)
        assert held.worker_thread is thread
        foreign = ForeignEmitter(page)
        foreign.succeeded.connect(task.succeeded)
        foreign.finished.connect(task.exited)
        foreign.finished.emit()
        assert not task.native_exit.is_set() and page._single_freeze_task is task
        fake = {'output_dir': str(task.run.root), 'request_digest': 'a' * 64}
        foreign.succeeded.emit(fake)
        worker.setProperty('autogmxAnalysisLogToken', task.token + 1)
        worker.succeeded.emit(fake)
        worker.setProperty('autogmxAnalysisLogToken', task.token)
        thread.setProperty('autogmxAnalysisLogToken', task.token + 1)
        worker.succeeded.emit(fake)
        thread.setProperty('autogmxAnalysisLogToken', task.token)
        assert task.result is None and not task.terminal_received
        held.entry.set()
        wait_until(app, lambda: held.terminal.is_set() and task.result is not None)
        saved = task.result
        worker.succeeded.emit(fake)
        assert task.result is saved
        assert not launches and page.has_active_work()
        assert page._analysis_output_lease is task.run.owned_lease
        disk = resume.read_frozen_request(task.run.root)
        assert disk['request']['start_ns'] == 1.25
        assert disk['request']['analysis_cpu_threads'] == 2
        assert all(len(item['sha256']) == 64 for item in disk['inputs'])
        if cancel:
            page._stop_analysis()
        held.exit.set()
        wait_until(app, lambda: not page.has_active_work())
        assert len(launches) == (0 if cancel else 1)
        if launches:
            assert launches[0][0][3] == 1.25
            assert launches[0][0][10] == 2
        assert json.loads((task.run.root / 'state.json').read_text())['state'] == 'cancelled'
        assert resume.read_frozen_request(task.run.root) == disk
        assert not page.animation_fps.isEnabled() and page.start_ns.isEnabled()
        # Old/duplicate callbacks cannot advance a new run or clear its owner.
        page.output.setText(str(tmp_path / 'next'))
        next_held = barriers()
        monkeypatch.setattr(gui, 'AnalysisResumeIOWorker', lambda *a, **k: HeldFreezeWorker(*a, **k, barriers=next_held))
        try:
            page._run()
            next_task = page._single_freeze_task
            page._single_freeze_finished(task)
            page._on_single_request_frozen(saved, task)
            task.succeeded(saved)
            assert page._single_freeze_task is next_task
            assert page._analysis_output_lease is next_task.run.owned_lease
            page._stop_analysis()
        finally:
            next_held.entry.set()
            next_held.exit.set()
            wait_until(app, lambda: not page.has_active_work())
    finally:
        held.entry.set()
        held.exit.set()
        if thread is not None and isValid(thread):
            wait_until(app, lambda: not thread.isRunning())
        page.deleteLater()
        app.processEvents()


@pytest.mark.parametrize('fault', ['malformed', 'missing_terminal', 'late_terminal', 'log_setup'])
def test_missing_or_malformed_outcome_and_log_setup_are_retryable(tmp_path, monkeypatch, keep_qapplication_alive, fault):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    held = barriers()
    thread = None
    monkeypatch.setattr(gui, 'AnalysisResumeIOWorker', lambda *a, **k: HeldFreezeWorker(
        *a, **k, barriers=held, mode='no_terminal'))
    prepare_log = page._prepare_analysis_session_log
    if fault == 'log_setup':
        monkeypatch.setattr(page, '_prepare_analysis_session_log', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('log setup fault')))
    try:
        page._run()
        task = page._single_freeze_task
        if task is not None:
            thread = task.thread
            if fault == 'malformed':
                task.worker.succeeded.emit(['not a request'])
                assert task.failure is not None
            held.entry.set()
            held.exit.set()
        wait_until(app, lambda: not page.has_active_work())
        assert '失败' in page.stage_label.text()
        assert page._analysis_output_lease is None
        assert not (tmp_path / 'analysis' / 'request.json').exists()
        if fault == 'late_terminal':
            task.succeeded({'output_dir': str(task.run.root), 'request_digest': 'a' * 64})
            page._single_freeze_finished(task)
            assert page._frozen_single_request is None
        monkeypatch.setattr(page, '_prepare_analysis_session_log', prepare_log)
        explicit_retry(page, monkeypatch, app)
    finally:
        held.entry.set()
        held.exit.set()
        if thread is not None and isValid(thread):
            wait_until(app, lambda: not thread.isRunning())
        page.deleteLater()
        app.processEvents()


def test_release_failure_and_log_backlog_block_readmission(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    held = barriers()
    monkeypatch.setattr(gui, 'AnalysisResumeIOWorker', lambda *a, **k: HeldFreezeWorker(*a, **k, barriers=held, mode='no_terminal'))
    original_close = resume.AnalysisOutputLease.close
    calls = []

    def fail_once(lease):
        calls.append(lease)
        if len(calls) == 1:
            raise OSError('release fault')
        original_close(lease)

    monkeypatch.setattr(resume.AnalysisOutputLease, 'close', fail_once)
    thread = None
    try:
        page._run()
        task = page._single_freeze_task
        thread = task.thread
        from test_analysis_command_log_v0634 import record_bytes
        command_log = task.run.root / 'logs' / 'commands.log'
        command_log.write_bytes(b''.join(record_bytes(command=['gmx', str(i)]) for i in range(80)))
        held.entry.set()
        held.exit.set()
        wait_until(app, lambda: task.run.cleanup_error is not None)
        assert task.native_exit.is_set() and task.run.presentation_finished
        assert page.has_active_work() and not page.run_button.isEnabled()
        assert not page.start_ns.isEnabled()
        assert '释放失败' in page.stage_label.text()
        page._run()
        assert page._analysis_log_run is task.run and len(calls) == 1
        page._stop_analysis()
        wait_until(app, lambda: not page.has_active_work())
        live = (task.run.root / 'logs' / 'analysis_live.log').read_text(encoding='utf-8')
        for i in range(80):
            assert live.count(f'命令完成（退出码 0）：gmx {i}\n') == 1
        assert page.start_ns.isEnabled()
        explicit_retry(page, monkeypatch, app)
    finally:
        held.entry.set()
        held.exit.set()
        if thread is not None and isValid(thread):
            wait_until(app, lambda: not thread.isRunning())
        page.deleteLater()
        app.processEvents()


@pytest.mark.parametrize('cancel', [False, True])
def test_real_worker_gate_prevents_freeze_and_writes_until_admitted(tmp_path, monkeypatch, keep_qapplication_alive, cancel):
    app = keep_qapplication_alive
    gate, stopped = threading.Event(), threading.Event()
    calls, failures = [], []
    worker = AnalysisResumeIOWorker('freeze', {}, tmp_path, cancel_event=stopped, execution_gate=gate)
    monkeypatch.setattr(worker, '_freeze', lambda: calls.append('freeze') or {})
    thread = QThread()
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.failed.connect(failures.append)
    worker.finished.connect(thread.quit, Qt.DirectConnection)
    try:
        thread.start()
        assert calls == []
        if cancel:
            stopped.set()  # cancellation alone must wake a closed gate
        else:
            gate.set()
        wait_until(app, lambda: thread.isFinished())
        app.processEvents()
        assert calls == ([] if cancel else ['freeze'])
        assert bool(failures) is cancel
        assert not list(tmp_path.iterdir())
    finally:
        stopped.set()
        gate.set()
        wait_until(app, lambda: thread.isFinished())
        delete(worker)
        delete(thread)


@pytest.mark.parametrize('fault', ['thread_ctor', 'worker_ctor', 'wiring', 'move_raise', 'move_false', 'start_before', 'start_noop'])
def test_unstarted_failure_is_owned_and_retryable(tmp_path, monkeypatch, keep_qapplication_alive, fault):
    page = admission_page(tmp_path, monkeypatch)
    objects = []

    class Thread(QThread):
        def __init__(self, *args):
            if fault == 'thread_ctor':
                raise RuntimeError('thread constructor fault')
            super().__init__(*args)
            objects.append(self)

        def start(self):
            if fault == 'start_before':
                raise RuntimeError('start before native entry')
            if fault == 'start_noop':
                return
            super().start()

    class Worker(AnalysisResumeIOWorker):
        def __init__(self, *args, **kwargs):
            if fault == 'worker_ctor':
                raise RuntimeError('worker constructor fault')
            super().__init__(*args, **kwargs)
            objects.append(self)

        def moveToThread(self, thread):
            if fault == 'move_raise':
                raise RuntimeError('move fault')
            if fault == 'move_false':
                return False
            return super().moveToThread(thread)

        def __getattribute__(self, name):
            if fault == 'wiring' and name == 'progress':
                raise RuntimeError('signal wiring fault')
            return super().__getattribute__(name)

    monkeypatch.setattr(gui, 'QThread', Thread)
    monkeypatch.setattr(gui, 'AnalysisResumeIOWorker', Worker)
    try:
        page._run()
        wait_until(keep_qapplication_alive, lambda: not page.has_active_work())
        assert page.run_button.isEnabled()
        assert page._analysis_output_lease is None
        assert '失败' in page.stage_label.text()
        assert all(not isValid(obj) for obj in objects)
        with resume.acquire_output_lease(tmp_path / 'analysis', None):
            pass
        explicit_retry(page, monkeypatch, keep_qapplication_alive)
    finally:
        # RED-only safety: independently prove fixtures never started; no
        # production-state repair participates in recovery assertions above.
        threads = [obj for obj in objects if isinstance(obj, QThread) and isValid(obj)]
        for thread in threads:
            assert not thread.isRunning() and not thread.isFinished()
        for obj in reversed(objects):
            if isValid(obj):
                delete(obj)
        page._analysis_eta_timer.stop()
        page.deleteLater()
        keep_qapplication_alive.processEvents()
