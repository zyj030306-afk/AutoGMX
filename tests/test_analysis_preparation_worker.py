"""Real Qt preparation handshakes with real durable requests and leases."""
from dataclasses import replace
from pathlib import Path
import threading

import pytest
from PySide6.QtCore import QEventLoop, QObject, QThread, QTimer, Qt

import analysis.resume as resume
from app.gui import analysis_preparation as preparation
from test_analysis_resume_gui_v0627 import frozen, snapshot
from workflow.control import request_stop, stop_request_path


def until(predicate):
    if predicate():
        return
    loop = QEventLoop()
    poll, deadline = QTimer(), QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    poll.start(2)
    deadline.start(10000)
    loop.exec()
    assert predicate(), 'bounded Qt condition timed out'


def make_job(tmp_path, action='resume'):
    root, request, topology, trajectory = frozen(tmp_path)
    request_stop(root, scope='analysis', reason='original')
    target = root if action == 'resume' else tmp_path / action
    if target != root:
        target.mkdir()
    context = preparation.PreparationContext(31, action, root, target, request['request_digest'])
    job = preparation.AnalysisPreparationJob(context, resume.inspect_resume(root), {})
    ready, outcomes, exited = [], [], []
    job.ready.connect(ready.append)
    job.outcomeReady.connect(outcomes.append)
    job.exited.connect(exited.append)
    return job, ready, outcomes, exited, request, topology


def test_real_handshake_holds_lease_without_clearing_stop(tmp_path, monkeypatch):
    from workflow.runner import CommandRunner
    monkeypatch.setattr(CommandRunner, 'run', lambda *a, **kw: pytest.fail('science command in preparation'))
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    root = job.context.target_dir
    original = stop_request_path(root, 'analysis').read_bytes()
    state = resume.read_resume_state(root)
    gui = QThread.currentThread()
    calls = []
    for name in ('revalidate_confirmed_resume', 'persist_confirmed_resume', 'confirm_resume_state'):
        original_fn = getattr(resume, name)
        def checked(*args, _fn=original_fn, _name=name, **kwargs):
            calls.append((_name, QThread.currentThread()))
            assert QThread.currentThread() != gui
            return _fn(*args, **kwargs)
        monkeypatch.setattr(resume, name, checked)
    job.start()
    until(lambda: ready)
    assert resume.read_resume_state(root) == state
    assert stop_request_path(root, 'analysis').read_bytes() == original
    with pytest.raises(resume.OutputLeaseError):
        resume.acquire_output_lease(root, request['request_digest'])
    assert job.take_lease(job.context, request['request_digest']) is None
    job.commit(ready[0].context, ready[0].request_digest)
    until(lambda: outcomes and exited)
    assert outcomes[-1].status == 'committed'
    assert not job.active and job.has_pending_ownership
    assert resume.read_resume_state(root)['state'] == 'running'
    lease = job.take_lease(job.context, request['request_digest'])
    assert lease is not None
    assert not job.has_pending_ownership
    assert job.take_lease(job.context, request['request_digest']) is None
    lease.close()
    assert len(calls) == 4


@pytest.mark.parametrize('when', ['before', 'ready', 'outcome', 'exit'])
def test_cancel_at_each_handshake(tmp_path, when):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    root = job.context.target_dir
    original_state = resume.read_resume_state(root)
    original_stop = stop_request_path(root, 'analysis').read_bytes()
    if when == 'before':
        job.cancel()
    if when == 'outcome':
        job.outcomeReady.connect(lambda outcome: job.cancel() if outcome.status == 'committed' else None)
    job.start()
    if when != 'before':
        until(lambda: ready)
        if when == 'ready':
            job.cancel()
        else:
            job.commit(job.context, ready[0].request_digest)
            if when == 'exit':
                until(lambda: exited)
                job.cancel()
    until(lambda: outcomes and outcomes[-1].status == 'cancelled' and not job.active)
    assert job.take_lease(job.context, request['request_digest']) is None
    with resume.acquire_output_lease(root, request['request_digest']):
        pass
    if when in {'before', 'ready'}:
        assert resume.read_resume_state(root) == original_state
        assert stop_request_path(root, 'analysis').read_bytes() == original_stop
    else:
        assert resume.read_resume_state(root)['state'] == 'cancelled'
        assert resume.read_resume_state(root)['resume_count'] == 1
        assert stop_request_path(root, 'analysis').exists()


@pytest.mark.parametrize('drift', ['input', 'state', 'request', 'detached'])
def test_commit_refuses_changed_prepared_snapshot(tmp_path, drift):
    job, ready, outcomes, exited, request, topology = make_job(tmp_path)
    job.start()
    until(lambda: ready)
    root = job.context.target_dir
    if drift == 'input':
        topology.write_bytes(b'changed input')
    elif drift == 'state':
        (root / 'state.json').write_text('{}')
    elif drift == 'request':
        (root / 'request.json').write_text('{}')
    else:
        ready[0].execution.decoded['selection'].append('rmsf')
    job.commit(job.context, ready[0].request_digest)
    until(lambda: exited)
    assert outcomes[-1].status == 'failed'
    assert stop_request_path(root, 'analysis').exists()


def test_wrong_and_duplicate_commit_do_not_acquire_authority(tmp_path):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    job.start()
    until(lambda: ready)
    for context, digest in ((replace(job.context, token=30), ready[0].request_digest),
                            (replace(job.context, target_dir=tmp_path), ready[0].request_digest),
                            (job.context, '0' * 64)):
        assert job.commit(context, digest) is False
    assert not outcomes
    assert job.commit(job.context, ready[0].request_digest) is True
    assert job.commit(job.context, ready[0].request_digest) is False
    until(lambda: exited)
    assert len(outcomes) == 1
    job.take_lease(job.context, ready[0].request_digest).close()


def test_destroy_owner_waiting_for_assembly_aborts_parentless_job(tmp_path):
    from shiboken6 import delete
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    owner = QObject()
    owner.destroyed.connect(job.detach)
    job.start()
    until(lambda: ready)
    delete(owner)
    until(lambda: not job.active)
    assert job.parent() is None and job.thread.parent() is None
    with resume.acquire_output_lease(job.context.target_dir, request['request_digest']):
        pass


@pytest.mark.parametrize('action', ['copy', 'rerun'])
def test_new_target_retains_frozen_science_and_source_bytes(tmp_path, action):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path, action)
    before = snapshot(job.context.source_dir)
    job.start()
    if action == 'rerun':
        until(lambda: ready)
        assert ready[0].request_digest != request['request_digest']
        assert ready[0].request['request'] == request['request']
        job.commit(job.context, ready[0].request_digest)
    until(lambda: exited)
    assert outcomes[-1].status == ('copied' if action == 'copy' else 'committed')
    assert snapshot(job.context.source_dir) == before
    if action == 'rerun':
        job.take_lease(job.context, ready[0].request_digest).close()
    else:
        assert not ready
        assert resume.read_resume_state(job.context.target_dir)['state'] == 'created'
        assert resume.inspect_resume(job.context.target_dir).status is resume.ResumeStatus.RESUMABLE_EXACT


@pytest.mark.parametrize('when', ['hash', 'decode', 'persist', 'clear', 'confirm'])
def test_cancellation_inside_background_boundaries(tmp_path, monkeypatch, when):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    root = job.context.target_dir
    original_stop = stop_request_path(root, 'analysis').read_bytes()
    functions = {'hash': (resume, 'hash_input'),
                 'decode': (preparation, 'decode_verified_execution_request'),
                 'persist': (resume, 'persist_confirmed_resume'),
                 'clear': (preparation, 'clear_stop_request'),
                 'confirm': (resume, 'confirm_resume_state')}
    module, name = functions[when]
    original = getattr(module, name)
    calls = []
    def cancel_inside(*args, **kwargs):
        assert QThread.currentThread() != job.thread.thread()
        calls.append(name)
        result = original(*args, **kwargs)
        job.cancel_event.set()
        return result
    monkeypatch.setattr(module, name, cancel_inside)
    job.start()
    if when in {'persist', 'clear', 'confirm'}:
        until(lambda: ready)
        job.commit(job.context, ready[0].request_digest)
    until(lambda: exited)
    assert calls and outcomes[-1].status == 'cancelled'
    assert len(outcomes) == 1
    state = resume.read_resume_state(root)
    if when in {'hash', 'decode', 'persist'}:
        assert stop_request_path(root, 'analysis').read_bytes() == original_stop
        assert state['state'] == 'created'
    else:
        assert stop_request_path(root, 'analysis').exists()
        assert state['state'] == ('cancelled' if when == 'confirm' else 'created')
    assert state['resume_count'] == (1 if when in {'persist', 'clear', 'confirm'} else 0)


@pytest.mark.parametrize('when', ['before', 'after', 'silent'])
def test_native_start_failure_disposition(tmp_path, monkeypatch, when):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    native_start = job.thread.start
    def start():
        if when == 'after':
            native_start()
        if when != 'silent':
            raise RuntimeError('injected native start failure')
    monkeypatch.setattr(job.thread, 'start', start)
    with pytest.raises(RuntimeError):
        job.start()
    until(lambda: exited and not job.active)
    assert outcomes[-1].status in {'failed', 'cancelled'}
    assert job.diagnostics
    with resume.acquire_output_lease(job.context.target_dir, request['request_digest']):
        pass


def test_cleanup_start_failure_is_not_confused_with_previous_exit(tmp_path, monkeypatch):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    job.start()
    until(lambda: ready)
    job.commit(job.context, ready[0].request_digest)
    until(lambda: exited)
    native_start = job.thread.start
    monkeypatch.setattr(job.thread, 'start', lambda: None)
    job.cancel()
    assert not job.active
    assert outcomes[-1].status == 'failed'
    assert job.diagnostics and job in preparation._preparation_jobs
    assert outcomes[-1].request_digest == request['request_digest']
    assert job.take_lease(job.context, ready[0].request_digest) is None
    with pytest.raises(resume.OutputLeaseError):
        resume.acquire_output_lease(job.context.target_dir, request['request_digest'])
    # Test-only recovery after proving conservative retention; no automatic
    # unbounded retry is part of the production lifecycle contract.
    monkeypatch.setattr(job.thread, 'start', native_start)
    job._outcome = None
    job._cleanup_started = False
    job.cancel()
    until(lambda: not job.active)


def test_no_outcome_unexpected_exit_recovers_without_owner(tmp_path):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    job.start()
    until(lambda: ready)
    job.thread.quit()  # simulate a producer lost before terminal reporting
    until(lambda: not job.active and outcomes)
    assert outcomes[-1].status == 'cancelled'
    assert 'without an outcome' in job.diagnostics[0]
    with resume.acquire_output_lease(job.context.target_dir, request['request_digest']):
        pass


def test_commit_rollback_holds_lease_until_background_recovery_finishes(tmp_path, monkeypatch):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    entered, release = threading.Event(), threading.Event()
    stop = preparation.request_stop
    def blocked_stop(*args, **kwargs):
        entered.set()
        assert release.wait(5), 'test recovery barrier was not released'
        return stop(*args, **kwargs)
    monkeypatch.setattr(preparation, 'request_stop', blocked_stop)
    job.start()
    until(lambda: ready)
    job.commit(job.context, ready[0].request_digest)
    until(lambda: exited)
    job.cancel()
    until(entered.is_set)
    try:
        assert job.active
        with pytest.raises(resume.OutputLeaseError):
            resume.acquire_output_lease(job.context.target_dir, request['request_digest'])
        assert job.take_lease(job.context, request['request_digest']) is None
    finally:
        release.set()
    until(lambda: not job.active)
    assert [outcome.status for outcome in outcomes] == ['committed', 'cancelled']
    assert len(exited) == 2


@pytest.mark.parametrize('operation', ['close', 'rollback'])
def test_detached_cleanup_errors_are_visible_and_retained(tmp_path, monkeypatch, operation):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    job.start()
    until(lambda: ready)
    lease = job.worker.lease
    if operation == 'rollback':
        job.commit(job.context, ready[0].request_digest)
        until(lambda: exited)
        original = preparation.request_stop
        monkeypatch.setattr(preparation, 'request_stop', lambda *a, **kw: (_ for _ in ()).throw(OSError('rollback denied')))
    else:
        original = lease.close
        monkeypatch.setattr(lease, 'close', lambda: (_ for _ in ()).throw(OSError('close denied')))
    job.detach()
    until(lambda: not job.active)
    assert job.diagnostics and job.worker.lease is lease
    assert job.has_pending_ownership and not job.active
    assert job in preparation._preparation_jobs
    with pytest.raises(resume.OutputLeaseError):
        resume.acquire_output_lease(job.context.target_dir, request['request_digest'])
    # Release the intentionally retained test resource after assertions.
    if operation == 'rollback':
        monkeypatch.setattr(preparation, 'request_stop', original)
    else:
        monkeypatch.setattr(lease, 'close', original)
    job.worker.phase = 'committed' if operation == 'rollback' else 'ready'
    job._outcome = None
    job._cleanup_started = False
    job._terminal_emitted = False
    job.cancel()
    until(lambda: not job.active)


def test_progress_throttle_keeps_all_file_checkpoints(tmp_path, monkeypatch):
    from workflow.file_identity import file_validation_scope, _validation_checkpoint
    job, _, _, _, _, _ = make_job(tmp_path)
    clock, checks, notices = [0.0], [], []
    monkeypatch.setattr(preparation, 'monotonic', lambda: clock[0])
    job.worker.progress.connect(notices.append, Qt.DirectConnection)
    def check():
        checks.append(True)
        job.worker._check_cancel()
    with file_validation_scope(check, job.worker._file_progress):
        for index in range(100):
            clock[0] = index * .001
            _validation_checkpoint(tmp_path / 'bytes.bin', index, 100)
        assert len(checks) == 200 and len(notices) == 1
        clock[0] = .101
        _validation_checkpoint(tmp_path / 'bytes.bin', 100, 100)
        assert len(checks) == 202 and len(notices) == 2
        assert all(value.context == job.context for value in notices)
        job.cancel_event.set()
        with pytest.raises(resume.ResumeCancelled):
            _validation_checkpoint(tmp_path / 'bytes.bin', 100, 100)
    job.start()
    until(lambda: not job.active)


def test_strict_decode_and_hash_scopes_are_background_responsive(tmp_path, monkeypatch):
    from workflow.file_identity import current_strong_file_identity, _validation_checkpoint
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    entered, release = threading.Event(), threading.Event()
    decode = preparation.decode_verified_execution_request
    calls, heartbeats = [], []
    timer = QTimer()
    timer.timeout.connect(lambda: heartbeats.append(True))
    timer.start(2)
    def checked_decode(*args, **kwargs):
        assert QThread.currentThread() == job.thread
        assert current_strong_file_identity() is job.worker.identity_registry
        _validation_checkpoint(tmp_path / 'decode-checkpoint')
        calls.append(True)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5), 'decode barrier was not released'
        return decode(*args, **kwargs)
    monkeypatch.setattr(preparation, 'decode_verified_execution_request', checked_decode)
    job.start()
    until(entered.is_set)
    until(lambda: len(heartbeats) >= 3)
    release.set()
    until(lambda: ready)
    job.commit(job.context, ready[0].request_digest)
    until(lambda: exited)
    assert len(calls) == 2
    job.take_lease(job.context, ready[0].request_digest).close()


@pytest.mark.parametrize('invalid', ['missing', 'corrupt'])
def test_missing_or_invalid_request_fails_before_ready(tmp_path, invalid):
    job, ready, outcomes, exited, _, _ = make_job(tmp_path)
    request_path = job.context.target_dir / 'request.json'
    if invalid == 'missing':
        request_path.rename(request_path.with_suffix('.saved'))
    else:
        request_path.write_text('{}')
    job.start()
    until(lambda: exited)
    assert not ready and outcomes[-1].status == 'failed'


@pytest.mark.parametrize('action', ['copy', 'rerun'])
def test_new_target_state_write_failure_retains_partial_evidence(tmp_path, monkeypatch, action):
    job, ready, outcomes, exited, _, _ = make_job(tmp_path, action)
    source = snapshot(job.context.source_dir)
    monkeypatch.setattr(resume, 'write_resume_state', lambda *a, **kw: (_ for _ in ()).throw(OSError('state write denied')))
    job.start()
    until(lambda: exited)
    assert outcomes[-1].status == 'failed' and not ready
    assert (job.context.target_dir / 'request.json').exists()
    assert not (job.context.target_dir / 'state.json').exists()
    assert snapshot(job.context.source_dir) == source


@pytest.mark.parametrize('action', ['copy', 'rerun'])
@pytest.mark.parametrize('damage', [None, 'manifest', 'artifact'])
def test_committed_publication_copy_keeps_numerical_snapshot(tmp_path, monkeypatch, action, damage):
    from test_analysis_resume_published_results import published
    from analysis.legacy_result_adapter import load_snapshot_or_legacy
    from analysis.combined_publication import capture_combined_publication
    from workflow.runner import CommandRunner
    root = published(tmp_path, monkeypatch)
    preview = resume.inspect_resume(root)
    numerical = load_snapshot_or_legacy(root).snapshot
    if damage == 'manifest':
        path = root / 'manifest/artifact_manifest.json'
        path.rename(path.with_suffix('.saved'))
    elif damage == 'artifact':
        (root / 'results/analysis_results.json').write_text('{}')
    before = snapshot(root)
    target = tmp_path / action
    target.mkdir()
    context = preparation.PreparationContext(71, action, root, target, preview.request['request_digest'])
    job = preparation.AnalysisPreparationJob(context, preview, {})
    ready, outcomes, exited = [], [], []
    job.ready.connect(ready.append)
    job.outcomeReady.connect(outcomes.append)
    job.exited.connect(exited.append)
    monkeypatch.setattr(CommandRunner, 'run', lambda *a, **kw: pytest.fail('science command in copy'))
    gui_thread = QThread.currentThread()
    loader = load_snapshot_or_legacy
    calls = []
    def background_loader(*args, **kwargs):
        assert QThread.currentThread() != gui_thread
        calls.append(True)
        return capture_combined_publication(*args, **kwargs)
    monkeypatch.setattr('analysis.combined_publication.capture_combined_publication', background_loader)
    job.start()
    if action == 'rerun' and not damage:
        until(lambda: ready)
        job.commit(context, ready[0].request_digest)
    until(lambda: exited)
    assert snapshot(root) == before
    if damage:
        assert outcomes[-1].status == 'failed'
        assert not (target / 'request.json').exists()
    else:
        assert calls
        assert loader(root).snapshot == numerical
        copied = resume.read_frozen_request(target)
        assert copied['request'] == preview.request['request']
        if action == 'rerun':
            job.take_lease(context, copied['request_digest']).close()
        else:
            assert outcomes[-1].status == 'copied'
            assert resume.read_resume_state(target)['state'] == 'created'


@pytest.mark.parametrize('builder_mode', ['missing', 'complete', 'bad_decode'])
def test_legacy_builder_has_only_pure_background_preparation(tmp_path, monkeypatch, builder_mode):
    root, request, _, _ = frozen(tmp_path)
    (root / 'request.json').rename(root / 'request.saved')
    (root / 'state.json').rename(root / 'state.saved')
    preview = resume.ResumeInspection(resume.ResumeStatus.LEGACY_RECOVERY_POSSIBLE,
                                      None, None, (), (), (), 'legacy')
    context = preparation.PreparationContext(81, 'resume', root, root, None)
    if builder_mode != 'missing':
        def builder(path, *, inspection, lease, fresh):
            assert QThread.currentThread() != job.thread.thread()
            assert inspection is None and fresh is True and lease.request_digest is None
            return {'request': request, 'migration_provenance': {
                'source_version': '0.6.20', 'presentation_only_omissions': []}}
        monkeypatch.setattr(resume, 'LEGACY_RESUME_BUILDER', builder)
    else:
        monkeypatch.setattr(resume, 'LEGACY_RESUME_BUILDER', None)
    if builder_mode == 'bad_decode':
        request['request']['residue_request'] = {'invalid': True}
    job = preparation.AnalysisPreparationJob(context, preview, {})
    ready, outcomes, exited = [], [], []
    job.ready.connect(ready.append)
    job.outcomeReady.connect(outcomes.append)
    job.exited.connect(exited.append)
    job.start()
    if builder_mode == 'complete':
        until(lambda: ready)
        assert resume.read_resume_state(root)['state'] == 'created'
        job.commit(context, ready[0].request_digest)
    until(lambda: exited)
    if builder_mode == 'complete':
        assert outcomes[-1].status == 'committed'
        assert resume.read_resume_state(root)['migration_provenance']['source_version'] == '0.6.20'
        job.take_lease(context, ready[0].request_digest).close()
    else:
        assert not ready and outcomes[-1].status == 'failed'
        assert not (root / 'request.json').exists()


def test_actual_strict_selected_residue_catalog_build_is_background(tmp_path, monkeypatch):
    import json
    from selected_residue_v0601_helpers import make_catalog
    from test_analysis_verified_execution_preparation import _auxiliary
    job, _, _, _, request, _ = make_job(tmp_path)
    root = job.context.target_dir
    _auxiliary(request, tmp_path)
    request['request_digest'] = resume.canonical_request_digest(request)
    (root / 'request.json').write_text(json.dumps(request))
    (root / 'state.json').write_text(json.dumps(resume.initial_resume_state(request)))
    job = preparation.AnalysisPreparationJob(replace(job.context, preview_digest=request['request_digest']),
                                             resume.inspect_resume(root), {})
    ready, outcomes, exited, calls = [], [], [], []
    job.ready.connect(ready.append)
    job.outcomeReady.connect(outcomes.append)
    job.exited.connect(exited.append)
    def catalog(path):
        assert QThread.currentThread() == job.thread
        calls.append(path)
        return make_catalog()
    monkeypatch.setattr('analysis.residue_selection.build_residue_catalog', catalog)
    job.start()
    until(lambda: ready)
    job.commit(job.context, ready[0].request_digest)
    until(lambda: exited)
    assert len(calls) == 2
    assert ready[0].execution.decoded['residue_request'] is not None
    assert outcomes[-1].status == 'committed'
    job.take_lease(job.context, ready[0].request_digest).close()


def test_cancel_after_emission_before_producer_exit_cannot_handoff(tmp_path, monkeypatch):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    emitted, release = threading.Event(), threading.Event()
    emit = job.worker._emit
    def paused_emit(status, message):
        emit(status, message)
        if status == 'committed':
            emitted.set()
            assert release.wait(5), 'emission barrier was not released'
    monkeypatch.setattr(job.worker, '_emit', paused_emit)
    job.start()
    until(lambda: ready)
    job.commit(job.context, ready[0].request_digest)
    until(lambda: emitted.is_set() and outcomes)
    try:
        job.cancel()
        assert job.active and not exited
        assert job.take_lease(job.context, request['request_digest']) is None
        with pytest.raises(resume.OutputLeaseError):
            resume.acquire_output_lease(job.context.target_dir, request['request_digest'])
    finally:
        release.set()
    until(lambda: not job.active and exited)
    assert [value.status for value in outcomes] == ['committed', 'cancelled']


def test_stale_malformed_and_duplicate_messages_have_no_authority(tmp_path):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    job._on_ready(object())
    job._on_progress(object())
    job._on_outcome(object())
    job.start()
    until(lambda: ready)
    payload = ready[0]
    job._on_ready(payload)
    job._on_ready(replace(payload, request_digest='0' * 64))
    forged = preparation.PreparationOutcome(job.context, 'committed', payload.request_digest, 'forged')
    job._on_outcome(forged)
    assert not outcomes and len(ready) == 1
    assert job.take_lease(job.context, payload.request_digest) is None
    job.commit(job.context, payload.request_digest)
    until(lambda: exited)
    job._on_outcome(outcomes[0])
    assert len(outcomes) == 1
    assert job.take_lease(replace(job.context, source_dir=tmp_path), payload.request_digest) is None
    assert job.take_lease(job.context, '0' * 64) is None
    job.take_lease(job.context, payload.request_digest).close()


def test_finished_before_queued_outcome_uses_retained_worker_result(tmp_path):
    job, ready, outcomes, exited, request, _ = make_job(tmp_path)
    job.worker.outcomeReady.disconnect(job._on_outcome)
    job.start()
    until(lambda: ready)
    job.commit(job.context, ready[0].request_digest)
    until(lambda: exited)
    assert [value.status for value in outcomes] == ['committed']
    job.take_lease(job.context, ready[0].request_digest).close()


@pytest.mark.parametrize('field', ['token', 'digest', 'source', 'target'])
def test_wrong_initial_context_never_mutates_scientific_state(tmp_path, field):
    job, _, _, _, request, _ = make_job(tmp_path)
    context = job.context
    if field == 'token':
        # Tokens are opaque per-page identities; zero is legal but still binds
        # every subsequent message to this job, never a previous token.
        context = replace(context, token=0)
    elif field == 'digest':
        context = replace(context, preview_digest='0' * 64)
    elif field == 'source':
        context = replace(context, source_dir=tmp_path)
    else:
        context = replace(context, target_dir=tmp_path)
    original = resume.read_resume_state(job.context.target_dir)
    job = preparation.AnalysisPreparationJob(context, resume.inspect_resume(job.context.source_dir), {})
    ready, outcomes, exited = [], [], []
    job.ready.connect(ready.append)
    job.outcomeReady.connect(outcomes.append)
    job.exited.connect(exited.append)
    job.start()
    if field == 'token':
        until(lambda: ready)
        job.cancel()
    until(lambda: exited)
    assert outcomes[-1].status == ('cancelled' if field == 'token' else 'failed')
    assert resume.read_resume_state(Path(request['output_dir'])) == original
