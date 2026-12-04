"""Real event-loop acceptance for background recovery, rerun and copy."""
import json
import threading
import time

import pytest
from PySide6.QtCore import QThread, QTimer

from analysis import resume
from app.gui import main_window as gui
from app.gui import analysis_preparation as preparation
from app.gui.analysis_resume_dialog import AnalysisResumeDialog
from selected_residue_v0601_helpers import make_analysis_page, make_catalog
from test_analysis_preparation_worker import until
from test_analysis_resume_gui_v0627 import frozen, snapshot
from workflow.control import request_stop, stop_request_path


def page_fixture(tmp_path, monkeypatch):
    root, request, _, _ = frozen(tmp_path)
    marker = request_stop(root, scope='analysis', reason='original')
    page = make_analysis_page(monkeypatch)
    messages = []
    monkeypatch.setattr(gui.QMessageBox, 'warning', lambda *a: messages.append(a[-1]))
    monkeypatch.setattr(gui.QMessageBox, 'critical', lambda *a: messages.append(a[-1]))
    monkeypatch.setattr(gui.QMessageBox, 'information', lambda *a: messages.append(a[-1]))
    return page, root, request, marker, messages


@pytest.mark.parametrize('when', ['admission', 'ready', 'commit', 'outcome', 'exit', 'handoff'])
def test_page_cancellation_at_every_handshake(tmp_path, monkeypatch, when):
    page, root, request, marker, messages = page_fixture(tmp_path, monkeypatch)
    before_state, before_stop = (root / 'state.json').read_bytes(), marker.read_bytes()
    launches = []
    monkeypatch.setattr(page, '_launch_prepared_single_analysis', lambda pair: launches.append(pair))
    if when in {'ready', 'outcome', 'exit'}:
        name = {'ready': '_on_preparation_ready', 'outcome': '_on_preparation_outcome',
                'exit': '_on_preparation_exited'}[when]
        original = getattr(page, name)
        def cancel_first(payload):
            if when != 'outcome' or payload.status == 'committed': page._stop_analysis()
            original(payload)
        monkeypatch.setattr(page, name, cancel_first)
    if when == 'commit':
        original = preparation.clear_stop_request
        def clear(*args):
            result = original(*args)
            page._preparation_job.cancel_event.set()  # worker sets only thread-safe flag
            return result
        monkeypatch.setattr(preparation, 'clear_stop_request', clear)
    if when == 'handoff':
        original = preparation.AnalysisPreparationJob.take_lease
        def take(job, *args):
            result = original(job, *args)
            if result is not None: page._stop_analysis()
            return result
        monkeypatch.setattr(preparation.AnalysisPreparationJob, 'take_lease', take)
    page._on_resume_preview_action('resume', resume.inspect_resume(root), {})
    if when == 'admission': page._stop_analysis()
    until(lambda: not page.has_active_work())
    assert not launches
    assert marker.exists()
    state = resume.read_resume_state(root)
    if when in {'admission', 'ready'}:
        assert (root / 'state.json').read_bytes() == before_state
        assert marker.read_bytes() == before_stop
    elif when == 'commit':
        # Cancellation after clear but before confirm preserves the original
        # created history; cancelled is not a legal created-state transition.
        assert state['state'] == 'created'
        assert state['resume_count'] == 1  # persist precedes clear/confirm
    else:
        assert state['state'] == 'cancelled'
        if when != 'commit': assert state['resume_count'] == 1
    assert resume.read_frozen_request(root) == request
    assert page.resume_analysis_button.isEnabled() and page.start_ns.isEnabled()
    assert not page.run_button.isEnabled()  # No fresh-analysis inputs or verified environment in this fixture.
    with resume.acquire_output_lease(root, request['request_digest']): pass
    page.deleteLater()


@pytest.mark.parametrize('failure', ['before', 'noop', 'after', 'after_delayed_gui_exit'])
def test_launch_failure_rollback_is_background_and_holds_lease(tmp_path, monkeypatch, failure):
    from PySide6.QtCore import QObject, Signal, Slot
    page, root, request, marker, messages = page_fixture(tmp_path, monkeypatch)
    science_entered, science_release, rollback_entered, rollback_release = (
        threading.Event() for _ in range(4))
    class Worker(QObject):
        started = Signal(); progress = Signal(str, float); timing = Signal(object)
        finished = Signal(object); failed = Signal(str); cancelled = Signal(str)
        def __init__(self, *a, **kw): super().__init__()
        @Slot()
        def run(self):
            science_entered.set()
            assert science_release.wait(10)
            self.cancelled.emit('stopped')
    class Thread(QThread):
        def start(self):
            if failure.startswith('after'): super().start()
            if failure != 'noop': raise RuntimeError('native start ' + failure)
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker', Worker)
    monkeypatch.setattr(gui, 'QThread', Thread)
    gui_exit_callbacks = []
    if failure == 'after_delayed_gui_exit':
        # Deterministically withhold the ordinary GUI producer callback. The
        # recovery's direct native-exit event must be sufficient, independent
        # of queued callback delivery or sender QObject lifetime.
        monkeypatch.setattr(page, '_on_analysis_log_producer_finished',
                            lambda: gui_exit_callbacks.append(True))
    actual_append = page._append_analysis_log
    def append_under_lease(*args, **kwargs):
        run = page._analysis_log_run
        if run is not None and run.live_path is not None:
            assert run.owned_lease is not None
            with pytest.raises(resume.OutputLeaseError):
                resume.acquire_output_lease(root, request['request_digest'])
        return actual_append(*args, **kwargs)
    monkeypatch.setattr(page, '_append_analysis_log', append_under_lease)
    original_stop = preparation.request_stop
    gui_thread, calls = QThread.currentThread(), []
    def stop(*args, **kwargs):
        calls.append(QThread.currentThread() == gui_thread)
        rollback_entered.set()
        assert rollback_release.wait(10)
        return original_stop(*args, **kwargs)
    monkeypatch.setattr(preparation, 'request_stop', stop)
    page._on_resume_preview_action('resume', resume.inspect_resume(root), {})
    try:
        until(rollback_entered.is_set)
        assert calls == [False]
        assert page.has_active_work()
        assert page._analysis_log_run.terminal_pending
        with pytest.raises(resume.OutputLeaseError): resume.acquire_output_lease(root, request['request_digest'])
        ticks = []
        timer = QTimer()
        timer.timeout.connect(lambda: ticks.append(1))
        timer.start(5)
        until(lambda: len(ticks) >= 5)
        timer.stop()
        rollback_release.set()
        if failure.startswith('after'):
            until(science_entered.is_set)
            assert page._analysis_output_lease is not None
            assert resume.read_resume_state(root)['state'] == 'running'
        science_release.set()
        try:
            until(lambda: not page.has_active_work())
        except AssertionError:
            run = page._analysis_log_run
            recovery = run.launch_recovery
            print('RECOVERY DIAGNOSTICS', page.stage_label.text(), run.finish_requested,
                  run.presentation_finished, run.worker_finished, run.terminal_pending,
                  recovery.error if recovery else None,
                  recovery.science_finished.is_set() if recovery else None,
                  recovery.logs_finished.is_set() if recovery else None)
            raise
        assert messages
        assert marker.exists() and resume.read_resume_state(root)['state'] == 'cancelled'
        assert resume.read_resume_state(root)['resume_count'] == 1
        assert page._analysis_output_lease is None
        assert page._analysis_log_run.worker_finished
        assert not page._analysis_log_run.producer_threads
        assert page._analysis_log_run.tail is None
        assert page._analysis_log_run.live_path is None
        if failure == 'after_delayed_gui_exit': assert gui_exit_callbacks
    finally:
        rollback_release.set(); science_release.set()
        until(lambda: not page.has_active_work())
        page.deleteLater()


def test_pending_ownership_blocks_admission_and_unstarted_science_timeout(tmp_path, monkeypatch):
    page, root, request, marker, messages = page_fixture(tmp_path, monkeypatch)
    ready = []
    monkeypatch.setattr(page, '_on_preparation_ready', ready.append)
    page._on_resume_preview_action('resume', resume.inspect_resume(root), {})
    until(lambda: ready)
    job = page._preparation_job
    assert page.has_active_work()
    page._run()
    page._confirm_resume_preview_action('resume', resume.inspect_resume(root), {})
    assert page._preparation_job is job
    # Deliberately leave the producer waiting for GUI assembly.
    page._verify_analysis_worker_started()
    assert not messages
    job.cancel()
    until(lambda: not page.has_active_work())
    page.deleteLater()


@pytest.mark.parametrize('dismiss', ['reject', 'close', 'destroy'])
def test_standalone_copy_cancel_and_page_activity(tmp_path, monkeypatch, dismiss):
    from shiboken6 import delete
    page, root, request, marker, messages = page_fixture(tmp_path, monkeypatch)
    dialog = AnalysisResumeDialog(root, page)
    dialog.render_inspection(resume.inspect_resume(root))
    target = tmp_path / 'copy'
    target.mkdir()
    monkeypatch.setattr(gui.QFileDialog, 'getExistingDirectory', lambda *a: str(target))
    entered, release = threading.Event(), threading.Event()
    original = resume.copy_resume_request_as_new
    def blocked(*a, **kw):
        entered.set()
        assert release.wait(10)
        return original(*a, **kw)
    monkeypatch.setattr(resume, 'copy_resume_request_as_new', blocked)
    dialog._copy_as_new()
    until(entered.is_set)
    job = dialog._preparation_job
    assert page.has_active_work()
    if dismiss == 'destroy':
        delete(dialog)
    elif dismiss == 'close':
        dialog.show()
        assert not dialog.close()
        assert dialog.isVisible()  # Close is deferred until background cleanup.
    else:
        dialog.reject()
    assert job.cancel_event.is_set()
    release.set()
    until(lambda: not job.active and not job.has_pending_ownership)
    assert not page.has_active_work()
    assert not messages
    assert not (target / 'request.json').exists()
    if dismiss != 'destroy': dialog.deleteLater()
    page.deleteLater()


def test_ready_identity_duplicates_and_controls_failure_roll_back(tmp_path, monkeypatch):
    from dataclasses import replace
    page, root, request, marker, messages = page_fixture(tmp_path, monkeypatch)
    before = (root / 'state.json').read_bytes(), marker.read_bytes()
    page.start_ns.setValue(9)
    ready = []
    actual_ready = page._on_preparation_ready
    monkeypatch.setattr(page, '_on_preparation_ready', ready.append)
    page._on_resume_preview_action('resume', resume.inspect_resume(root), {})
    until(lambda: ready)
    payload = ready[0]
    for forged in (replace(payload, context=replace(payload.context, token=999)),
                   replace(payload, context=replace(payload.context, target_dir=tmp_path)),
                   replace(payload, request_digest='0' * 64)):
        actual_ready(forged)
        assert page._preparation_pair is None
    actual_restore = page._restore_frozen_request_controls
    def fail_after_restore(*a, **kw):
        actual_restore(*a, **kw)
        raise ValueError('assembly control rollback')
    monkeypatch.setattr(page, '_restore_frozen_request_controls', fail_after_restore)
    actual_ready(payload)
    pair = page._preparation_pair
    actual_ready(payload)
    assert page._preparation_pair is pair
    until(lambda: not page.has_active_work())
    assert page.start_ns.value() == 9
    assert messages == ['assembly control rollback']
    assert ((root / 'state.json').read_bytes(), marker.read_bytes()) == before
    page.deleteLater()


def test_page_handles_outcome_after_exit_without_early_handoff(tmp_path, monkeypatch):
    page, root, request, marker, messages = page_fixture(tmp_path, monkeypatch)
    outcomes, launches = [], []
    actual_outcome = page._on_preparation_outcome
    monkeypatch.setattr(page, '_on_preparation_outcome', outcomes.append)
    monkeypatch.setattr(page, '_launch_prepared_single_analysis', lambda pair: launches.append(pair))
    page._on_resume_preview_action('resume', resume.inspect_resume(root), {})
    until(lambda: outcomes and page._preparation_exited)
    job = page._preparation_job
    assert not job.active and job.has_pending_ownership
    assert page.has_active_work() and not launches
    assert page._analysis_log_run.live_path is None
    assert page._analysis_log_run.tail is None
    token = page._analysis_log_run.token
    page._run()
    page._start_batch(())
    assert page._analysis_log_run.token == token
    actual_outcome(outcomes[0])
    assert len(launches) == 1 and not job.has_pending_ownership
    assert page._analysis_log_run.owned_lease is page._analysis_output_lease
    assert page._analysis_log_run.live_path is not None
    assert page._analysis_log_run.tail is not None
    actual_outcome(outcomes[0])
    assert len(launches) == 1
    page._discard_prepared_single_analysis(launches[0])
    page._analysis_output_lease.close()
    page.deleteLater()


@pytest.mark.parametrize('phase', ['ready', 'assembled'])
def test_destroyed_page_detaches_preparation_and_unstarted_objects(tmp_path, monkeypatch, phase):
    from shiboken6 import delete, isValid
    page, root, request, marker, messages = page_fixture(tmp_path, monkeypatch)
    ready, pairs = [], []
    if phase == 'ready':
        monkeypatch.setattr(page, '_on_preparation_ready', ready.append)
    else:
        actual_stage = page._stage_prepared_single_analysis
        def stage(pair):
            actual_stage(pair)
            pairs.append(pair)
        monkeypatch.setattr(page, '_stage_prepared_single_analysis', stage)
        monkeypatch.setattr(preparation.AnalysisPreparationJob, 'commit', lambda *a: True)
    page._on_resume_preview_action('resume', resume.inspect_resume(root), {})
    until(lambda: bool(ready or pairs))
    job = page._preparation_job
    delete(page)
    until(lambda: not job.active and not job.has_pending_ownership)
    assert job.cancel_event.is_set()
    assert marker.exists() and resume.read_resume_state(root)['state'] == 'created'
    if pairs: assert not isValid(pairs[0][0])
    with resume.acquire_output_lease(root, request['request_digest']): pass


def test_copy_picker_nested_duplicate_and_target_race(tmp_path, monkeypatch):
    page, root, request, marker, messages = page_fixture(tmp_path, monkeypatch)
    dialog = AnalysisResumeDialog(root, page)
    dialog.render_inspection(resume.inspect_resume(root))
    target = tmp_path / 'target'
    target.mkdir()
    picks = []
    def pick(*args):
        picks.append(True)
        dialog._copy_as_new()
        (target / 'racing-file').write_text('preserve')
        return str(target)
    monkeypatch.setattr(gui.QFileDialog, 'getExistingDirectory', pick)
    before = snapshot(root)
    dialog._copy_as_new()
    until(lambda: dialog._preparation_job is None)
    assert len(picks) == 1 and messages
    assert (target / 'racing-file').read_text() == 'preserve'
    assert not (target / 'request.json').exists()
    assert snapshot(root) == before
    assert not page.has_active_work()
    page.deleteLater()


@pytest.mark.parametrize('stage', ['revalidate', 'catalog', 'rerun', 'copy'])
def test_real_gui_heartbeat_during_preparation(tmp_path, monkeypatch, stage):
    if stage in {'rerun', 'copy'}:
        from test_analysis_resume_published_results import published
        root = published(tmp_path, monkeypatch)
        request = resume.read_frozen_request(root)
    else:
        root, request, _, _ = frozen(tmp_path)
        request_stop(root, scope='analysis', reason='original')
    if stage == 'catalog':
        from test_analysis_verified_execution_preparation import _auxiliary
        _auxiliary(request, tmp_path)
        request['request_digest'] = resume.canonical_request_digest(request)
        (root / 'request.json').write_text(json.dumps(request))
        (root / 'state.json').write_text(json.dumps(resume.initial_resume_state(request)))
    preview = resume.inspect_resume(root)
    before = snapshot(root)
    page = None if stage == 'copy' else make_analysis_page(monkeypatch)
    dialog = AnalysisResumeDialog(root, page)
    dialog.render_inspection(preview)
    if page is not None:
        dialog.actionRequested.connect(page._on_resume_preview_action)
    target = tmp_path / 'target'
    target.mkdir()
    monkeypatch.setattr(gui.QFileDialog, 'getExistingDirectory', lambda *a: str(target))
    messages, launches = [], []
    monkeypatch.setattr(gui.QMessageBox, 'warning', lambda *a: messages.append(a[-1]))
    monkeypatch.setattr(gui.QMessageBox, 'information', lambda *a: messages.append(a[-1]))
    if page is not None:
        monkeypatch.setattr(page, '_launch_prepared_single_analysis', lambda pair: launches.append(pair))
    entered, release = threading.Event(), threading.Event()
    calls, ticks = [], []
    main_thread = QThread.currentThread()
    if stage == 'revalidate':
        owner, name = resume, 'revalidate_confirmed_resume'
    elif stage == 'catalog':
        import analysis.residue_selection as owner
        name = 'build_residue_catalog'
        monkeypatch.setattr(owner, name, lambda *a: make_catalog())
    else:
        owner, name = resume, 'copy_resume_request_as_new'
    original = getattr(owner, name)

    def blocked(*args, **kwargs):
        calls.append(QThread.currentThread() == main_thread)
        if not entered.is_set():
            entered.set()
            timer = threading.Timer(.350, release.set)
            timer.start()
            assert release.wait(5)
            timer.join()
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, blocked)
    # Old page/dialog imported these names directly; observe those exact paths
    # in RED as well as the shared domain boundary used by the new worker.
    if stage == 'revalidate': monkeypatch.setattr(gui, name, blocked)
    if stage == 'rerun': monkeypatch.setattr(gui, name, blocked)
    if stage == 'copy':
        import app.gui.analysis_resume_dialog as dialog_module
        monkeypatch.setattr(dialog_module, name, blocked, raising=False)
    heartbeat = QTimer()
    heartbeat.timeout.connect(lambda: ticks.append(time.monotonic())
                              if entered.is_set() and not release.is_set() else None)
    heartbeat.start(10)
    try:
        if stage == 'copy': dialog._copy_as_new()
        else: dialog._propose_action('rerun' if stage == 'rerun' else 'resume')
        until(lambda: bool(messages) if stage == 'copy' else bool(launches or messages))
        assert entered.is_set()
        assert calls and not any(calls), 'preparation performed on GUI thread'
        assert len(ticks) >= 5, ticks
        if stage in {'rerun', 'copy'}: assert snapshot(root) == before
        if stage == 'copy':
            assert resume.read_resume_state(target)['state'] == 'created'
            assert resume.inspect_resume(target).status is resume.ResumeStatus.RESUMABLE_EXACT
        else:
            assert len(launches) == 1, messages
            assert not page._preparation_job
    finally:
        release.set()
        heartbeat.stop()
        if page is not None:
            job = getattr(page, '_preparation_job', None)
            if job is not None:
                job.cancel()
                until(lambda: not job.active)
            if launches: page._discard_prepared_single_analysis(launches[0])
            if page._analysis_output_lease is not None: page._analysis_output_lease.close()
            page.deleteLater()
        else: dialog.deleteLater()
