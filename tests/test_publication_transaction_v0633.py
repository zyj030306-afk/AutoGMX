"""Fail-closed publication ownership, reader and rollback contracts."""

import copy
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from analysis import artifact_manifest
from analysis.artifact_manifest import ArtifactManifest, ArtifactManifestWriter, atomic_write_json
from analysis.legacy_result_adapter import load_snapshot_or_legacy, resolve_com_source
from analysis.provenance import build_run_provenance, digest_json
from analysis.result_model import AnalysisStatus


@pytest.fixture
def provenance(tmp_path):
    for name in ('input.tpr', 'source.xtc', 'analysis.xtc'):
        (tmp_path / name).write_bytes(name.encode())
    return build_run_provenance(root=tmp_path, project_id='transaction', workflow_version='0.6.33',
        analysis_version='0.6.33', tpr=Path('input.tpr'), source_trajectory=Path('source.xtc'),
        analysis_trajectory=Path('analysis.xtc'), system_atom_count=10, object_registry={},
        execution_id='transaction-test')


def marker(root, provenance, phase='pending'):
    return dict(schema_version=1, transaction_id='a' * 64, generation='b' * 64,
        root=str(root.resolve()), run_id=provenance.run_id, execution_id=provenance.execution_id,
        phase=phase, original=None, candidate=None)


def install_marker(root, payload):
    atomic_write_json(root / 'manifest/publication_transaction.json', payload)


def test_pending_blocks_legacy_and_com(tmp_path, provenance):
    path = tmp_path / 'distance/receptor_ligand_com.xvg'
    path.parent.mkdir()
    path.write_text('0 1\n1 2\n')
    install_marker(tmp_path, marker(tmp_path, provenance))
    loaded = load_snapshot_or_legacy(tmp_path)
    assert loaded.status is AnalysisStatus.INVALID
    assert loaded.snapshot is None
    assert resolve_com_source(tmp_path).status is AnalysisStatus.INVALID


@pytest.mark.parametrize('payload', ['{', '{"phase":"pending","phase":"committed"}',
    '{"phase":NaN}', '{"phase":"unknown"}'])
def test_malformed_marker_blocks_legacy(tmp_path, payload):
    directory = tmp_path / 'manifest'
    directory.mkdir()
    (directory / 'publication_transaction.json').write_text(payload)
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.INVALID


def test_pending_blocks_valid_historical_schema1(tmp_path, provenance):
    manifest = ArtifactManifestWriter(tmp_path, provenance).finalize()
    historical = manifest.to_dict()
    historical['schema_version'] = 1
    historical.pop('publication_transaction_id', None)
    atomic_write_json(tmp_path / 'manifest/artifact_manifest.json', historical)
    atomic_write_json(tmp_path / f'manifest/history/{manifest.execution_id}/revision-{manifest.revision:04d}.json', historical)
    (tmp_path / 'manifest/publication_transaction.json').unlink(missing_ok=True)
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.SUCCESS
    install_marker(tmp_path, marker(tmp_path, provenance))
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.INVALID


def test_schema2_requires_transaction_identity_and_committed_marker(tmp_path, provenance):
    manifest = ArtifactManifestWriter(tmp_path, provenance).finalize()
    data = manifest.to_dict()
    data['schema_version'] = 2
    data['publication_transaction_id'] = 'a' * 64
    assert ArtifactManifest.from_dict(data).publication_transaction_id == 'a' * 64
    atomic_write_json(tmp_path / 'manifest/artifact_manifest.json', data)
    atomic_write_json(tmp_path / f'manifest/history/{manifest.execution_id}/revision-{manifest.revision:04d}.json', data)
    (tmp_path / 'manifest/publication_transaction.json').unlink(missing_ok=True)
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.INVALID


def test_public_candidate_stays_invalid_and_exact_live_token_required(tmp_path, provenance):
    from analysis.publication_transaction import PublicationTransaction, verify_publication_candidate
    with PublicationTransaction(tmp_path, provenance) as tx:
        manifest = ArtifactManifestWriter(tmp_path, provenance).finalize(transaction=tx)
        assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.INVALID
        assert verify_publication_candidate(tmp_path, tx)[0] == manifest
        with pytest.raises(ValueError, match='active|token'):
            verify_publication_candidate(tmp_path, copy.copy(tx))
        tx.commit()
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.SUCCESS
    with pytest.raises(ValueError, match='active|token'):
        verify_publication_candidate(tmp_path, tx)


def test_new_publications_schema2_and_digest_stable(tmp_path, provenance):
    first = ArtifactManifestWriter(tmp_path, provenance).finalize()
    second = ArtifactManifestWriter(tmp_path, provenance).finalize()
    assert first.schema_version == second.schema_version == 2
    assert first.publication_transaction_id != second.publication_transaction_id
    assert first.result_set_digest == second.result_set_digest
    assert second.previous_manifest_sha256 == digest_json(first.to_dict())
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.SUCCESS


def test_valid_numerical_publication_round_trip_and_update(tmp_path, provenance):
    from analysis.result_model import AnalysisResult

    path = tmp_path / 'rmsd/receptor_backbone.xvg'
    path.parent.mkdir()
    path.write_text('0 0.1\n1 0.2\n', encoding='utf-8')
    writer = ArtifactManifestWriter(tmp_path, provenance)
    record = writer.register_file(path, analysis_id='rmsd', object_id='receptor_backbone',
        status=AnalysisStatus.SUCCESS, method='gmx rms', method_version='2026.3',
        analysis_definition_digest='c' * 64)
    result = AnalysisResult('rmsd', 'receptor_backbone', provenance.run_id,
        provenance.execution_id, AnalysisStatus.SUCCESS, artifacts=(record.artifact_id,))
    first = writer.finalize(results=[result])
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.SUCCESS
    second = writer.finalize(results=[result.to_dict()])
    assert second.revision == first.revision + 1
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.SUCCESS


def test_schema2_wire_contract_accepts_new_manifest(tmp_path, provenance):
    jsonschema = pytest.importorskip('jsonschema')
    manifest = ArtifactManifestWriter(tmp_path, provenance).finalize().to_dict()
    schema_path = Path(__file__).parents[1] / 'docs/schemas/artifact-manifest-v2.schema.json'
    schema = json.loads(schema_path.read_text(encoding='utf-8'))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(manifest, schema)


def test_commit_marker_failure_preserves_pending_and_rolls_back(tmp_path, provenance, monkeypatch):
    from analysis.publication_transaction import PublicationTransaction
    import analysis.publication_transaction as publication_transaction

    with pytest.raises(OSError, match='injected commit marker failure'):
        with PublicationTransaction(tmp_path, provenance) as tx:
            ArtifactManifestWriter(tmp_path, provenance).finalize(transaction=tx)
            real_write = publication_transaction.atomic_write_json

            def fail_commit(path, value):
                if Path(path).name == 'publication_transaction.json' and value.get('phase') == 'committed':
                    raise OSError('injected commit marker failure')
                return real_write(path, value)

            monkeypatch.setattr(publication_transaction, 'atomic_write_json', fail_commit)
            tx.commit()
    assert json.loads((tmp_path / 'manifest/publication_transaction.json').read_text())['phase'] == 'pending'
    assert not (tmp_path / 'manifest/artifact_manifest.json').exists()


def test_changed_owner_never_allows_rollback_overwrite(tmp_path, provenance):
    from analysis.publication_transaction import OWNER_PATH, PublicationTransaction

    with pytest.raises(ValueError, match='owner|active|token'):
        with PublicationTransaction(tmp_path, provenance) as tx:
            ArtifactManifestWriter(tmp_path, provenance).finalize(transaction=tx)
            (tmp_path / OWNER_PATH).write_text('changed-owner')
            tx.commit()
    # The writer could not prove ownership, so its visible controls remain
    # fail-closed evidence for inspection instead of being overwritten.
    assert (tmp_path / 'manifest/artifact_manifest.json').exists()
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.INVALID


def test_rollback_diagnostic_helper_keeps_exception_identity_on_old_floor():
    from analysis.publication_transaction import _diagnostic

    class OldStyleError(Exception):
        __slots__ = ()

    error = OldStyleError('primary')
    _diagnostic(error, 'secondary')
    assert error.args == ('primary',)


@pytest.mark.parametrize('prior_publication', [False, True])
def test_nested_lock_cleanup_preserves_primary_publication_error(
        tmp_path, provenance, monkeypatch, prior_publication):
    if prior_publication:
        first = ArtifactManifestWriter(tmp_path, provenance).finalize()
    primary = OSError('original publication failure')
    secondary = PermissionError('cleanup lock denied')
    real_unlink = Path.unlink

    def fail_publish(*args, **kwargs):
        raise primary

    def deny_lock(path, *args, **kwargs):
        if path.name == '.publish.lock':
            raise secondary
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(artifact_manifest, '_publish_locked', fail_publish)
    monkeypatch.setattr(Path, 'unlink', deny_lock)
    with pytest.raises(OSError) as caught:
        ArtifactManifestWriter(tmp_path, provenance).finalize()
    assert caught.value is primary
    assert caught.value.__cause__ is None
    assert any('Publication lock cleanup failed' in note
               for note in getattr(caught.value, '__notes__', ()))
    loaded = load_snapshot_or_legacy(tmp_path)
    if prior_publication:
        assert loaded.status is AnalysisStatus.SUCCESS
        assert loaded.snapshot.run_id == first.run_id
    else:
        assert loaded.status is AnalysisStatus.INVALID


def test_nested_lock_cleanup_preserves_interruption_identity(tmp_path, provenance, monkeypatch):
    first = ArtifactManifestWriter(tmp_path, provenance).finalize()

    class PublicationInterrupt(BaseException):
        pass

    primary = PublicationInterrupt('publication interrupted')
    secondary = PermissionError('cleanup lock denied')
    real_unlink = Path.unlink

    def interrupt_publish(*args, **kwargs):
        raise primary

    def deny_lock(path, *args, **kwargs):
        if path.name == '.publish.lock':
            raise secondary
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(artifact_manifest, '_publish_locked', interrupt_publish)
    monkeypatch.setattr(Path, 'unlink', deny_lock)
    with pytest.raises(PublicationInterrupt) as caught:
        ArtifactManifestWriter(tmp_path, provenance).finalize()
    assert caught.value is primary
    assert caught.value.__cause__ is None
    assert any('Publication lock cleanup failed' in note
               for note in getattr(caught.value, '__notes__', ()))
    loaded = load_snapshot_or_legacy(tmp_path)
    assert loaded.status is AnalysisStatus.SUCCESS
    assert loaded.snapshot.run_id == first.run_id


@pytest.mark.parametrize('prior_publication', [False, True])
def test_nested_lock_cleanup_failure_rolls_back_completed_publication(
        tmp_path, provenance, monkeypatch, prior_publication):
    if prior_publication:
        first = ArtifactManifestWriter(tmp_path, provenance).finalize()
    secondary = PermissionError('cleanup lock denied')
    real_unlink = Path.unlink

    def deny_lock(path, *args, **kwargs):
        if path.name == '.publish.lock':
            raise secondary
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', deny_lock)
    with pytest.raises(PermissionError) as caught:
        ArtifactManifestWriter(tmp_path, provenance).finalize()
    assert caught.value is secondary
    loaded = load_snapshot_or_legacy(tmp_path)
    if prior_publication:
        assert loaded.status is AnalysisStatus.SUCCESS
        assert loaded.snapshot.run_id == first.run_id
    else:
        assert loaded.status is AnalysisStatus.INVALID
    assert (tmp_path / 'manifest/.publish.lock').exists()


def test_nested_lock_cleanup_normal_first_and_update_are_public(tmp_path, provenance):
    first = ArtifactManifestWriter(tmp_path, provenance).finalize()
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.SUCCESS
    assert not (tmp_path / 'manifest/.publish.lock').exists()
    second = ArtifactManifestWriter(tmp_path, provenance).finalize()
    assert second.revision == first.revision + 1
    assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.SUCCESS
    assert not (tmp_path / 'manifest/.publish.lock').exists()
