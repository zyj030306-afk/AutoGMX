"""Owned post-replacement commit failures and best-effort coordinator diagnostics."""

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from analysis import publication_transaction as pt, pipeline as ap, standalone as sa
from analysis.artifact_manifest import ArtifactManifestWriter
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.provenance import build_run_provenance
from analysis.result_model import AnalysisStatus
from workflow import pipeline as wp
from test_final_report_trust_v0614 import trusted_project
from test_analysis_trust_pipeline_v0614 import _setup
from test_analysis_trust_standalone_v0614 import _patch_coordinator, _TrustRunner


@pytest.fixture
def run(tmp_path):
    source = tmp_path / 'source.xtc'
    source.write_bytes(b'synthetic')
    return build_run_provenance(root=tmp_path, project_id='boundary', workflow_version='test',
        analysis_version='test', tpr=source, source_trajectory=source, analysis_trajectory=source,
        system_atom_count=10, object_registry={}, execution_id='boundary-execution')


def _child_public_status(root):
    script = ('import sys; sys.path.insert(0, sys.argv[1]); '
              'from analysis.legacy_result_adapter import load_snapshot_or_legacy; '
              'print(load_snapshot_or_legacy(sys.argv[2]).status.value)')
    result = subprocess.run([sys.executable, '-B', '-c', script,
        str(Path(__file__).resolve().parents[1]), str(root)], cwd=root,
        text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


@pytest.mark.parametrize('prior', [False, True])
@pytest.mark.parametrize('interruption', [False, True])
def test_commit_replace_then_error_never_exposes_failed_candidate(tmp_path, monkeypatch, run, prior, interruption):
    if prior:
        old = ArtifactManifestWriter(tmp_path, run).finalize()
        marker_before = (tmp_path / pt.MARKER_PATH).read_bytes()
    primary = KeyboardInterrupt('commit interrupted') if interruption else OSError('commit replaced then failed')
    cause = RuntimeError('original cause')
    primary.__cause__ = cause
    write = pt.atomic_write_json
    def write_then_fail(path, value):
        write(path, value)
        if Path(path).name == 'publication_transaction.json' and value['phase'] == 'committed':
            raise primary
    monkeypatch.setattr(pt, 'atomic_write_json', write_then_fail)
    with pytest.raises(type(primary)) as caught:
        ArtifactManifestWriter(tmp_path, run).finalize()
    assert caught.value is primary and caught.value.__cause__ is cause
    loaded = load_snapshot_or_legacy(tmp_path)
    if prior:
        assert loaded.status is AnalysisStatus.SUCCESS
        assert pt.read_publication_marker(tmp_path)['candidate']['revision'] == old.revision
        assert (tmp_path / pt.MARKER_PATH).read_bytes() == marker_before
    else:
        assert loaded.status is AnalysisStatus.INVALID
        assert pt.read_publication_marker(tmp_path)['phase'] == 'pending'
    assert (tmp_path / 'manifest/history').is_dir()
    assert not (tmp_path / pt.OWNER_PATH).exists()


@pytest.mark.parametrize('prior', [False, True])
def test_commit_recovery_denial_retains_rejection_and_attempts_every_control(tmp_path, monkeypatch, run, prior):
    if prior:
        ArtifactManifestWriter(tmp_path, run).finalize()
    tx = pt.PublicationTransaction(tmp_path, run)
    tx.__enter__()
    ArtifactManifestWriter(tmp_path, run).finalize(transaction=tx)
    primary = OSError('commit replaced then failed')
    attempted = []
    inspected = []
    control_path = tx._control_path
    def inspect(value):
        path = control_path(value)
        inspected.append(path)
        return path
    write = pt.atomic_write_json
    def marker(path, value):
        if value['phase'] == 'pending':
            raise PermissionError('pending reinstallation denied')
        write(path, value)
        raise primary
    def deny_write(path, payload):
        attempted.append(Path(path))
        raise PermissionError('control restore denied')
    unlink = Path.unlink
    def deny_unlink(path, *a, **k):
        if path in tx._paths:
            attempted.append(path)
            raise PermissionError('control removal denied')
        return unlink(path, *a, **k)
    monkeypatch.setattr(pt, 'atomic_write_json', marker)
    monkeypatch.setattr(pt, 'atomic_write_bytes', deny_write)
    monkeypatch.setattr(Path, 'unlink', deny_unlink)
    monkeypatch.setattr(tx, '_control_path', inspect)
    with pytest.raises(OSError) as caught:
        try:
            tx.commit()
        except BaseException as error:
            tx.__exit__(type(error), error, None)
            raise
    assert caught.value is primary
    assert tmp_path / 'manifest/artifact_manifest.json' in attempted
    assert set(tx._paths) <= set(inspected)
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.INVALID
    assert _child_public_status(tmp_path) == 'INVALID'
    assert (tmp_path / pt.OWNER_PATH).exists()
    assert (tmp_path / 'manifest/history').is_dir()
    with pytest.raises((ValueError, FileExistsError)):
        pt.PublicationTransaction(tmp_path, run).__enter__()


@pytest.mark.parametrize('foreign', ['marker', 'owner', 'valid_owner', 'writer_argument'])
def test_post_replace_failure_preserves_foreign_controls(tmp_path, monkeypatch, run, foreign):
    tx = pt.PublicationTransaction(tmp_path, run)
    tx.__enter__()
    ArtifactManifestWriter(tmp_path, run).finalize(transaction=tx)
    primary = OSError('commit replaced then failed')
    write = pt.atomic_write_json
    before = {}
    def mutate(path, value):
        write(path, value)
        if foreign in ('marker', 'writer_argument'):
            if foreign == 'marker':
                value = dict(value, generation='f' * 64)
            else:
                value['generation'] = 'f' * 64
            write(path, value)
        else:
            content = (json.dumps(dict(transaction_id='e' * 64, root=str(tmp_path.resolve()),
                                       token='d' * 64)).encode('utf-8')
                       if foreign == 'valid_owner' else b'foreign owner')
            (tmp_path / pt.OWNER_PATH).write_bytes(content)
        before.update({p: p.read_bytes() for p in
                       (tmp_path / pt.MARKER_PATH, tmp_path / pt.OWNER_PATH,
                        tmp_path / 'manifest/artifact_manifest.json')})
        raise primary
    monkeypatch.setattr(pt, 'atomic_write_json', mutate)
    with pytest.raises(OSError) as caught:
        try:
            tx.commit()
        except BaseException as error:
            tx.__exit__(type(error), error, None)
            raise
    assert caught.value is primary
    assert all(path.read_bytes() == content for path, content in before.items())
    assert _child_public_status(tmp_path) == 'INVALID'


@pytest.mark.parametrize('prior', [False, True])
def test_commit_owner_release_denial_is_failure_not_success(tmp_path, monkeypatch, run, prior):
    if prior:
        old = ArtifactManifestWriter(tmp_path, run).finalize()
    primary = PermissionError('owner release denied')
    unlink = Path.unlink
    def deny(path, *args, **kwargs):
        if path == tmp_path / pt.OWNER_PATH:
            raise primary
        return unlink(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', deny)
    with pytest.raises(PermissionError) as caught:
        ArtifactManifestWriter(tmp_path, run).finalize()
    assert caught.value is primary
    assert (tmp_path / pt.OWNER_PATH).exists()
    if prior:
        assert pt.read_publication_marker(tmp_path)['candidate']['revision'] == old.revision
        assert _child_public_status(tmp_path) == 'INVALID'
    else:
        assert _child_public_status(tmp_path) == 'INVALID'
    with pytest.raises(FileExistsError):
        pt.PublicationTransaction(tmp_path, run).__enter__()


@pytest.mark.parametrize('owner', ['matching', 'malformed', 'wrong_root'])
def test_committed_owner_fence_publicly_rejects_and_is_not_reclaimed(tmp_path, monkeypatch, run, owner):
    ArtifactManifestWriter(tmp_path, run).finalize()
    marker = pt.read_publication_marker(tmp_path)
    value = dict(transaction_id=marker['transaction_id'], root=str(tmp_path.resolve()), token='a' * 64)
    if owner == 'wrong_root':
        value['root'] = str(tmp_path.parent)
    path = tmp_path / pt.OWNER_PATH
    content = b'not json' if owner == 'malformed' else json.dumps(value).encode('utf-8')
    path.write_bytes(content)
    assert _child_public_status(tmp_path) == 'INVALID'
    with pytest.raises(FileExistsError):
        pt.PublicationTransaction(tmp_path, run).__enter__()
    assert path.read_bytes() == content


def test_committed_owner_unreadable_is_fail_closed(tmp_path, monkeypatch, run):
    ArtifactManifestWriter(tmp_path, run).finalize()
    read = Path.read_bytes
    def denied(path):
        if path == tmp_path / pt.OWNER_PATH:
            raise PermissionError('owner fence read denied')
        return read(path)
    monkeypatch.setattr(Path, 'read_bytes', denied)
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.INVALID


def test_prior_admission_is_exact_private_and_closed_after_entry(tmp_path, monkeypatch, run):
    from analysis import legacy_result_adapter as adapter
    old = ArtifactManifestWriter(tmp_path, run).finalize()
    tx = pt.PublicationTransaction(tmp_path, run)
    verify = adapter._verified_publication_content
    admitted = []
    def observe(root, *args, **kwargs):
        if tx._pending is None:
            assert pt._owned_entry_gate_before(root, tx)['candidate']['revision'] == old.revision
            assert _child_public_status(root) == 'INVALID'
            with pytest.raises(ValueError, match='Exact owned'):
                pt._owned_entry_gate_before(root, copy.copy(tx))
            with pytest.raises(ValueError, match='Exact owned'):
                pt._owned_entry_gate_before(tmp_path.parent, tx)
            admitted.append(tx)
        return verify(root, *args, **kwargs)
    monkeypatch.setattr(adapter, '_verified_publication_content', observe)
    with tx:
        assert admitted == [tx]
        with pytest.raises(ValueError, match='Exact owned'):
            pt._owned_entry_gate_before(tmp_path, tx)
        ArtifactManifestWriter(tmp_path, run).finalize(transaction=tx)
        tx.commit()
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.SUCCESS
    with pytest.raises(ValueError, match='Exact owned'):
        pt._owned_entry_gate_before(tmp_path, tx)


class NoNoteError(RuntimeError):
    def __getattribute__(self, name):
        if name == 'add_note':
            raise AttributeError(name)
        return super().__getattribute__(name)


class ThrowingNoteError(RuntimeError):
    def add_note(self, message):
        raise OSError('exception annotation unavailable')


class ThrowingNoteInterrupt(BaseException):
    def add_note(self, message):
        raise OSError('exception annotation unavailable')


def test_secondary_diagnostic_message_failure_cannot_replace_primary():
    class BadDetail(BaseException):
        def __str__(self):
            raise KeyboardInterrupt('detail interrupted')
    primary = ThrowingNoteError('primary')
    pt._diagnostic(primary, 'secondary failed', secondary=BadDetail())
    assert primary.args == ('primary',)
    assert 'detail unavailable' in primary._publication_diagnostics[0]


@pytest.mark.parametrize('failure', [NoNoteError, ThrowingNoteError, ThrowingNoteInterrupt])
@pytest.mark.parametrize('diagnostic', ['copy', 'write', 'ownership'])
def test_actual_report_diagnostics_keep_primary(tmp_path, monkeypatch, failure, diagnostic):
    root, _, config = trusted_project(tmp_path, monkeypatch)
    primary = failure('original report failure')
    cause = RuntimeError('original cause')
    primary.__cause__ = cause
    render = wp.generate_report
    copy = wp.atomic_write_bytes
    evidence = wp._write_consistency_evidence
    foreign = b'foreign diagnostic owner'
    def fail(*a, **k):
        render(*a, **k)
        if diagnostic == 'ownership':
            (root / pt.OWNER_PATH).write_bytes(foreign)
        raise primary
    def deny_copy(path, payload):
        if 'report-failure-' in str(path):
            raise PermissionError('diagnostic copy denied')
        return copy(path, payload)
    def deny_evidence(path, *a, **k):
        if 'report-failure-' in str(path):
            raise PermissionError('diagnostic write denied')
        return evidence(path, *a, **k)
    monkeypatch.setattr(wp, 'generate_report', fail)
    if diagnostic == 'copy':
        monkeypatch.setattr(wp, 'atomic_write_bytes', deny_copy)
    if diagnostic == 'write':
        monkeypatch.setattr(wp, '_write_consistency_evidence', deny_evidence)
    with pytest.raises(BaseException) as caught:
        wp.report(config)
    if isinstance(primary, Exception):
        assert caught.value.__cause__ is primary
    else:
        assert caught.value is primary
    assert primary.__cause__ is cause
    if diagnostic == 'ownership':
        assert (root / pt.OWNER_PATH).read_bytes() == foreign
        assert load_snapshot_or_legacy(root).status is AnalysisStatus.INVALID
    else:
        assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS


@pytest.mark.parametrize('failure', [NoNoteError, ThrowingNoteError, ThrowingNoteInterrupt])
def test_actual_integrated_failed_progress_keeps_primary(tmp_path, monkeypatch, failure):
    config, store = _setup(tmp_path, monkeypatch)
    _patch_coordinator(monkeypatch)
    config['analysis'].update({key: False for key in sa.ALL_ANALYSES})
    config['analysis']['rmsf'] = True
    primary = failure('original analysis failure')
    cause = RuntimeError('original cause')
    primary.__cause__ = cause
    progress_attempts = []
    replace = ap._replace_with_retry
    def fail(*a, **k):
        raise primary
    def deny_progress(source, target, *a, **k):
        if Path(target).name == 'ensemble_progress.json':
            payload = json.loads(Path(source).read_text(encoding='utf-8'))
            if payload['status'] == 'failed':
                progress_attempts.append(payload)
                raise PermissionError('failed progress write denied')
        return replace(source, target, *a, **k)
    monkeypatch.setattr(ap, 'generate_scientific_report', fail)
    monkeypatch.setattr(ap, '_replace_with_retry', deny_progress)
    with pytest.raises(failure) as caught:
        ap.analyze_project(tmp_path, config, _TrustRunner(), 'gmx', store)
    assert caught.value is primary and caught.value.__cause__ is cause
    assert progress_attempts
    assert load_snapshot_or_legacy(tmp_path / 'analysis').status is AnalysisStatus.INVALID
