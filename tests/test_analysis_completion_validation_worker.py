"""Completion trust checks run in Qt's worker thread without publishing state."""
import copy
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEventLoop, QThread, QTimer, Qt


def execute(context, summary, cancel_event, monkeypatch, loader=None, registry=None, on_progress=None):
    from app.gui import analysis_completion_validation as module
    if loader is not None:
        monkeypatch.setattr(module, 'load_snapshot_or_legacy', loader)
    worker = module.AnalysisCompletionValidationWorker(
        context, summary, cancel_event=cancel_event, identity_registry=registry)
    thread = QThread()
    worker.moveToThread(thread)
    outcomes, finished, progress = [], [], []
    worker.outcomeReady.connect(outcomes.append, Qt.ConnectionType.DirectConnection)
    worker.progress.connect(progress.append, Qt.ConnectionType.DirectConnection)
    if on_progress:
        worker.progress.connect(on_progress, Qt.ConnectionType.DirectConnection)
    worker.finished.connect(lambda: finished.append(True), Qt.ConnectionType.DirectConnection)
    worker.finished.connect(thread.quit, Qt.ConnectionType.DirectConnection)
    thread.started.connect(worker.run)
    loop = QEventLoop()
    thread.finished.connect(loop.quit)
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(10000)
    thread.start()
    loop.exec()
    assert thread.wait(1000), 'validation thread did not finish'
    assert len(outcomes) == len(finished) == 1
    assert outcomes[0].context is context
    assert all(item.context is context for item in progress)
    return outcomes[0], progress


def context(root):
    from app.gui.analysis_completion_validation import CompletionValidationContext
    return CompletionValidationContext(42, root, 'request-digest')


@pytest.mark.parametrize('mode', ['success', 'untrusted', 'exception', 'pre-cancel', 'post-cancel'])
def test_controlled_outcomes_and_background_copy(tmp_path, monkeypatch, mode):
    (tmp_path / 'manifest').mkdir()
    (tmp_path / 'manifest/artifact_manifest.json').write_text('{}')
    cancel = threading.Event()
    gui_thread = QThread.currentThread()
    copied = []
    class Payload(dict):
        def __deepcopy__(self, memo):
            copied.append(QThread.currentThread())
            return {'nested': copy.deepcopy(self['nested'], memo)}
    summary = Payload(nested=[1])
    def loader(root):
        assert root == tmp_path
        assert QThread.currentThread() != gui_thread
        if mode == 'exception':
            raise RuntimeError('controlled error')
        if mode == 'post-cancel':
            cancel.set()
        return SimpleNamespace(status=SimpleNamespace(value='INVALID' if mode == 'untrusted' else 'SUCCESS'))
    if mode == 'pre-cancel':
        cancel.set()
    result, _ = execute(context(tmp_path), summary, cancel, monkeypatch, loader)
    expected = 'cancelled' if 'cancel' in mode else ('success' if mode == 'success' else 'failed')
    assert result.status == expected
    assert all(thread != gui_thread for thread in copied)
    if expected == 'success':
        assert copied and result.summary == summary
        summary['nested'].append(2)
        assert result.summary == {'nested': [1]}
    else:
        assert result.summary is None


def test_missing_manifest(tmp_path, monkeypatch):
    result, _ = execute(context(tmp_path), {}, threading.Event(), monkeypatch,
                        lambda root: pytest.fail('missing manifest must fail'))
    assert result.status == 'failed'
    assert result.message == '分析结果信任清单缺失，未发布完成状态。'


@pytest.mark.parametrize('mode', ['trusted', 'tampered', 'during-hash'])
def test_real_committed_publication(tmp_path, monkeypatch, mode):
    from combined_publication_helpers import publication_case
    from analysis.legacy_result_adapter import load_snapshot_or_legacy
    from workflow.file_identity import StrongFileIdentityRegistry, current_strong_file_identity
    root, summary = publication_case(tmp_path, monkeypatch)
    files = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
    if mode == 'tampered':
        artifact = next(path for path in files if path.suffix == '.xvg')
        artifact.write_bytes(files[artifact] + b'\n0 999999\n')
        files[artifact] = artifact.read_bytes()
    cancel = threading.Event()
    registry = StrongFileIdentityRegistry()
    gui_thread = QThread.currentThread()
    calls = []
    def real_loader(path):
        assert QThread.currentThread() != gui_thread
        assert current_strong_file_identity() is registry
        calls.append(path)
        return load_snapshot_or_legacy(path)
    if mode == 'during-hash':
        from workflow import file_identity
        checkpoint = file_identity._validation_checkpoint
        def cancel_during_hash(path, done=0, total=0):
            if total and done:
                cancel.set()
            return checkpoint(path, done, total)
        # Cancellation is tied to actual hashing, independently of throttled
        # presentation signals; no scientific checkpoint is removed.
        monkeypatch.setattr(file_identity, '_validation_checkpoint', cancel_during_hash)
    result, progress = execute(context(root), summary, cancel, monkeypatch,
                               loader=real_loader, registry=registry)
    assert result.status == {'trusted': 'success', 'tampered': 'failed', 'during-hash': 'cancelled'}[mode]
    assert registry.requests > 0
    assert calls == [root]
    assert all(path.read_bytes() == data for path, data in files.items())
    if mode == 'trusted':
        assert progress and registry.actual_full_reads > 0 and registry.bytes_read > 0


def test_progress_is_bounded_without_skipping_cancellation_checkpoints(tmp_path, monkeypatch):
    from app.gui import analysis_completion_validation as module
    from workflow.file_identity import file_validation_scope, _validation_checkpoint
    clock, checks, notices = [0.0], [], []
    monkeypatch.setattr(module, 'monotonic', lambda: clock[0])
    cancel = threading.Event()
    worker = module.AnalysisCompletionValidationWorker(context(tmp_path), {}, cancel_event=cancel)
    worker.progress.connect(notices.append, Qt.DirectConnection)
    def check():
        checks.append(True)
        worker._check_cancel()
    with file_validation_scope(check, worker._progress):
        for index in range(50):
            clock[0] = index * .001
            _validation_checkpoint(tmp_path / f'{index}.bin', index, 100)
        assert len(notices) == 1 and notices[0].done_bytes == 0
        assert len(checks) == 100
        clock[0] = .101
        _validation_checkpoint(tmp_path / 'next.bin', 50, 100)
        assert len(notices) == 2 and notices[-1].done_bytes == 50
        assert len(checks) == 102
        clock[0] = .102
        cancel.set()
        with pytest.raises(module._ValidationCancelled):
            _validation_checkpoint(tmp_path / 'cancel.bin', 51, 100)
        assert len(checks) == 103 and len(notices) == 2
