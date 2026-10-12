import hashlib
import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from analysis.artifact_manifest import (
    ArtifactManifest, ArtifactManifestWriter, ArtifactRecord,
    atomic_write_json, publish_manifest_revision,
)
from analysis.provenance import build_run_provenance, canonical_json, hash_file_sha256
from analysis.result_model import AnalysisResult, AnalysisStatus


@pytest.fixture
def provenance(tmp_path):
    for name in ('input.tpr', 'source.xtc', 'analysis.xtc'):
        (tmp_path / name).write_bytes(name.encode())
    return build_run_provenance(
        root=tmp_path, project_id='project', workflow_version='0.6.14',
        analysis_version='0.6.14', tpr=Path('input.tpr'),
        source_trajectory=Path('source.xtc'), analysis_trajectory=Path('analysis.xtc'),
        system_atom_count=10, object_registry={}, execution_id='execution-1',
    )


def register(writer, path, **kwargs):
    return writer.register_file(path, **dict({
        'analysis_id': 'rmsd', 'object_id': 'receptor_backbone',
        'status': AnalysisStatus.SUCCESS, 'method': 'gmx rms', 'method_version': '2026.3',
        'analysis_definition_digest': 'b' * 64, 'dependencies': (),
        'source_hashes': {'tpr': writer.provenance.tpr.sha256},
    }, **kwargs))


def output(tmp_path):
    path = tmp_path / 'rmsd' / 'receptor_backbone.xvg'
    path.parent.mkdir(exist_ok=True)
    path.write_text('0 0.1\n1 0.2\n', encoding='utf-8')
    return path


def numerical_results(writer):
    """New publishers require every numerical artifact to be referenced."""
    return [AnalysisResult(record.analysis_id, record.object_id,
                           writer.provenance.run_id, writer.provenance.execution_id,
                           record.status, artifacts=(record.artifact_id,))
            for record in writer._records.values()]


def test_record_hash_identity_serialization_and_frozen_copy(tmp_path, provenance):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    path = output(tmp_path)
    sources = {'tpr': provenance.tpr.sha256}
    record = register(writer, path, source_hashes=sources)
    assert record.relative_path == 'rmsd/receptor_backbone.xvg'
    assert record.execution_id == provenance.execution_id
    assert record.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    identity = {key: getattr(record, key) for key in (
        'run_id', 'execution_id', 'analysis_id', 'object_id', 'relative_path', 'sha256')}
    assert record.artifact_id == hashlib.sha256(canonical_json(identity).encode()).hexdigest()
    sources['tpr'] = 'c' * 64
    assert record.source_hashes['tpr'] == provenance.tpr.sha256
    with pytest.raises(TypeError):
        record.source_hashes['tpr'] = 'c' * 64
    assert ArtifactRecord.from_dict(record.to_dict()) == record


@pytest.mark.parametrize('kind', ['missing', 'empty', 'directory', 'outside', 'traversal'])
def test_reject_unsafe_or_unusable_files(tmp_path, provenance, kind):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    path = tmp_path / kind
    if kind == 'empty':
        path.touch()
    elif kind == 'directory':
        path.mkdir()
    elif kind == 'outside':
        path = tmp_path.parent / 'outside.xvg'
        path.write_text('x')
    elif kind == 'traversal':
        path = Path('../outside.xvg')
    with pytest.raises((ValueError, OSError)):
        register(writer, path)


def test_duplicate_relative_path(tmp_path, provenance):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    register(writer, output(tmp_path))
    with pytest.raises(ValueError, match='[Dd]uplicate'):
        register(writer, Path('rmsd/receptor_backbone.xvg'))


@pytest.mark.parametrize('directory', [False, True])
def test_reject_symlinks_even_inside_root(tmp_path, provenance, directory):
    path = output(tmp_path)
    link = tmp_path / 'alias'
    try:
        link.symlink_to(path.parent if directory else path, target_is_directory=directory)
    except OSError as exc:
        pytest.skip(f'Symlink creation unavailable: {exc}')
    with pytest.raises(ValueError, match='[Ss]ymlink|[Rr]eparse|[Jj]unction'):
        register(ArtifactManifestWriter(tmp_path, provenance), link / path.name if directory else link)


@pytest.mark.parametrize('field', ['run_id', 'execution_id'])
def test_reject_record_and_result_lineage_mismatch(tmp_path, provenance, field):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    record = register(writer, output(tmp_path))
    data = record.to_dict()
    data[field] = 'f' * 64 if field == 'run_id' else 'other'
    identity = {key: data[key] for key in ('run_id', 'execution_id', 'analysis_id', 'object_id', 'relative_path', 'sha256')}
    data['artifact_id'] = hashlib.sha256(canonical_json(identity).encode()).hexdigest()
    with pytest.raises(ValueError, match='lineage'):
        publish_manifest_revision(tmp_path, provenance, [ArtifactRecord.from_dict(data)])
    result = AnalysisResult('rmsd', 'receptor_backbone', provenance.run_id,
                            provenance.execution_id, AnalysisStatus.SUCCESS)
    with pytest.raises(ValueError, match='lineage'):
        writer.finalize(results=[replace(result, **{field: 'other'})])
    assert not (tmp_path / 'manifest/artifact_manifest.json').exists()


def test_two_revisions_commit_immutable_snapshots_and_hash_chain(tmp_path, provenance):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    record = register(writer, output(tmp_path))
    result = AnalysisResult('rmsd', 'receptor_backbone', provenance.run_id,
                            provenance.execution_id, AnalysisStatus.SUCCESS, artifacts=(record.artifact_id,))
    first = writer.finalize(results=[result])
    history = tmp_path / 'manifest/history/execution-1/revision-0001.json'
    old = history.read_bytes()
    second = writer.finalize(results=[result.to_dict()], publication_state='analysis_complete')
    assert first.revision == 1 and first.previous_manifest_sha256 is None
    assert second.revision == 2
    assert second.previous_manifest_sha256 == hashlib.sha256(old).hexdigest()
    assert history.read_bytes() == old
    assert (history.parent / 'revision-0002.json').exists()
    assert ArtifactManifest.from_dict(second.to_dict()) == second
    assert json.loads((tmp_path / 'manifest/artifact_manifest.json').read_text()) == second.to_dict()
    for manifest in (first, second):
        assert hash_file_sha256(tmp_path / manifest.run_manifest_relative_path) == manifest.run_manifest_sha256
        assert hash_file_sha256(tmp_path / manifest.results_relative_path) == manifest.results_sha256
    snapshot = json.loads((tmp_path / second.results_relative_path).read_text())
    assert snapshot['results'][0] == result.to_dict()
    assert snapshot['execution_id'] == provenance.execution_id
    assert first.results_relative_path != second.results_relative_path


@pytest.mark.parametrize('failure_target', ['run_manifest.json', 'artifact_manifest.json'])
def test_failed_replace_preserves_committed_manifest_and_retry(tmp_path, provenance, monkeypatch, failure_target):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    register(writer, output(tmp_path))
    first = writer.finalize(results=numerical_results(writer))
    current = tmp_path / 'manifest/artifact_manifest.json'
    old = current.read_bytes()
    real_replace = os.replace

    def fail(source, target):
        if Path(target).name == failure_target:
            raise OSError('injected replace failure')
        return real_replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', fail)
        with pytest.raises(OSError, match='injected'):
            writer.finalize(results=numerical_results(writer))
    assert current.read_bytes() == old
    assert hash_file_sha256(tmp_path / first.results_relative_path) == first.results_sha256
    assert not list((tmp_path / 'manifest').rglob('*.tmp'))
    retried = writer.finalize(results=numerical_results(writer))
    assert retried.previous_manifest_sha256 == hashlib.sha256(old).hexdigest()


def test_atomic_write_invalid_json_and_replace_failure_preserve_old(tmp_path, monkeypatch):
    target = tmp_path / 'current.json'
    atomic_write_json(target, {'old': True})
    old = target.read_bytes()
    with pytest.raises(ValueError):
        atomic_write_json(target, {'nan': float('nan')})
    def fail(*args):
        raise OSError('replace failed')
    monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(OSError):
        atomic_write_json(target, {'new': True})
    assert target.read_bytes() == old
    assert list(tmp_path.iterdir()) == [target]


def test_rehash_before_publish_and_reject_new_execution(tmp_path, provenance):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    path = output(tmp_path)
    register(writer, path)
    writer.finalize(results=numerical_results(writer))
    other = ArtifactManifestWriter(tmp_path, replace(provenance, execution_id='other'))
    with pytest.raises(ValueError, match='lineage'):
        other.finalize()
    path.write_text('changed')
    with pytest.raises(ValueError, match='changed|hash'):
        writer.finalize()


@pytest.mark.parametrize('execution_id', ['../escape', '/absolute', 'a/b', 'a\\b', '.', 'C:escape'])
def test_execution_id_cannot_escape_history(tmp_path, provenance, execution_id):
    with pytest.raises(ValueError):
        ArtifactManifestWriter(tmp_path, replace(provenance, execution_id=execution_id)).finalize()


def test_manifest_destination_symlink_is_rejected(tmp_path, provenance):
    target = tmp_path / 'elsewhere'
    target.mkdir()
    try:
        (tmp_path / 'manifest').symlink_to(target, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f'Symlink creation unavailable: {exc}')
    with pytest.raises(ValueError):
        ArtifactManifestWriter(tmp_path, provenance).finalize()
    assert not list(target.iterdir())


def test_schema_validates_published_wire_model(tmp_path, provenance):
    jsonschema = pytest.importorskip('jsonschema')
    writer = ArtifactManifestWriter(tmp_path, provenance)
    register(writer, output(tmp_path))
    manifest = writer.finalize(results=numerical_results(writer)).to_dict()
    schema = json.loads((Path(__file__).parents[1] / 'docs/schemas/artifact-manifest-v2.schema.json').read_text(encoding='utf-8'))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(manifest, schema)
    for key, value in [('revision', 0), ('publication_state', 'unknown'), ('results_sha256', 'bad')]:
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(dict(manifest, **{key: value}), schema)


@pytest.mark.skipif(os.name != 'nt', reason='Windows junction test')
@pytest.mark.parametrize('where', ['artifact', 'manifest', 'root'])
def test_windows_junction_rejected(tmp_path, provenance, where):
    path = output(tmp_path)
    link = tmp_path / ('manifest' if where == 'manifest' else 'junction')
    target = path.parent
    command = f"New-Item -ItemType Junction -Path '{str(link).replace(chr(39), chr(39)*2)}' -Target '{str(target).replace(chr(39), chr(39)*2)}' | Out-Null"
    completed = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', command], capture_output=True)
    if completed.returncode:
        pytest.skip('Junction creation unavailable on this filesystem')
    with pytest.raises(ValueError, match='reparse|[Jj]unction'):
        if where == 'root':
            ArtifactManifestWriter(link, provenance)
        elif where == 'manifest':
            ArtifactManifestWriter(tmp_path, provenance).finalize()
        else:
            register(ArtifactManifestWriter(tmp_path, provenance), link / path.name)


def test_publication_order_and_immutable_snapshots_present_at_commit(tmp_path, provenance, monkeypatch):
    replaced = []
    real_replace = os.replace
    def observe(source, target):
        replaced.append(Path(target).name)
        if Path(target).name == 'artifact_manifest.json':
            value = json.loads(Path(source).read_text())
            assert hash_file_sha256(tmp_path / value['run_manifest_relative_path']) == value['run_manifest_sha256']
            assert hash_file_sha256(tmp_path / value['results_relative_path']) == value['results_sha256']
            assert (tmp_path / 'manifest/history/execution-1/revision-0001.json').exists()
        return real_replace(source, target)
    monkeypatch.setattr(os, 'replace', observe)
    ArtifactManifestWriter(tmp_path, provenance).finalize()
    assert replaced == ['publication_transaction.json', 'run_manifest.json',
                        'artifact_manifest.json', 'analysis_results.json', 'publication_transaction.json']


@pytest.mark.parametrize('prior_publication', [False, True])
def test_finalize_mirror_failure_rolls_back_all_current_bytes(tmp_path, provenance, monkeypatch, prior_publication):
    from analysis import result_registry

    writer = ArtifactManifestWriter(tmp_path, provenance)
    if prior_publication:
        writer.finalize()
    paths = [tmp_path / relative for relative in (
        'manifest/run_manifest.json', 'manifest/artifact_manifest.json', 'results/analysis_results.json',
    )]
    old = {path: path.read_bytes() for path in paths if path.is_file()}
    history = {path: path.read_bytes() for path in (tmp_path / 'manifest/history').rglob('*.json')}
    next_writer = ArtifactManifestWriter(tmp_path, replace(provenance, execution_id='execution-2'))
    real_write = result_registry.write_frozen_registry

    def fail(path, snapshot):
        # Fail after the replacement too: rollback must restore even a mirror
        # writer that raises after changing its destination.
        real_write(path, snapshot)
        raise OSError('injected mirror write failure')

    with monkeypatch.context() as patch:
        patch.setattr(result_registry, 'write_frozen_registry', fail)
        with pytest.raises(OSError, match='injected mirror write failure'):
            next_writer.finalize(allow_new_execution=True)
    assert {path: path.read_bytes() for path in paths if path.is_file()} == old
    assert all(path.read_bytes() == data for path, data in history.items())
    if not prior_publication:
        # A failed first publication stays pending; retry cannot implicitly
        # reclaim that failed generation. Use another output root.
        with pytest.raises(ValueError, match='pending'):
            next_writer.finalize(allow_new_execution=True)
        from analysis.legacy_result_adapter import load_snapshot_or_legacy
        assert load_snapshot_or_legacy(tmp_path).status is AnalysisStatus.INVALID
        return
    retry = next_writer.finalize(allow_new_execution=True)
    assert retry.revision == (3 if prior_publication else 2)
    expected = hashlib.sha256(old[paths[1]]).hexdigest() if prior_publication else None
    assert retry.previous_manifest_sha256 == expected


@pytest.mark.parametrize('target', ['history', 'results', 'run'])
def test_corrupt_previous_snapshot_blocks_publication(tmp_path, provenance, target):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    first = writer.finalize()
    current = tmp_path / 'manifest/artifact_manifest.json'
    old = current.read_bytes()
    path = {'history': 'manifest/history/execution-1/revision-0001.json',
            'results': first.results_relative_path, 'run': first.run_manifest_relative_path}[target]
    (tmp_path / path).write_text('{}')
    with pytest.raises(ValueError, match='hash|history|immutable revision'):
        writer.finalize()
    assert current.read_bytes() == old


def test_existing_lock_is_not_stolen_or_removed(tmp_path, provenance):
    directory = tmp_path / 'manifest'
    directory.mkdir()
    lock = directory / '.publish.lock'
    lock.write_text('another publisher')
    with pytest.raises(FileExistsError):
        ArtifactManifestWriter(tmp_path, provenance).finalize()
    assert lock.read_text() == 'another publisher'
    assert not (directory / 'artifact_manifest.json').exists()


def test_invalid_state_and_duplicate_direct_records_do_not_publish(tmp_path, provenance):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    record = register(writer, output(tmp_path))
    with pytest.raises(ValueError, match='publication_state'):
        writer.finalize(publication_state='unknown')
    with pytest.raises(ValueError, match='Duplicate'):
        publish_manifest_revision(tmp_path, provenance, [record, record])
    assert not (tmp_path / 'manifest/artifact_manifest.json').exists()


def test_reject_control_files_as_artifacts(tmp_path, provenance):
    writer = ArtifactManifestWriter(tmp_path, provenance)
    writer.finalize()
    with pytest.raises(ValueError, match='reserved'):
        register(writer, tmp_path / 'manifest/run_manifest.json')


@pytest.mark.parametrize('relative,object_id,status', [
    ('rmsd/receptor_backbone.xvg', 'report:MD_analysis_report.md', AnalysisStatus.NOT_APPLICABLE),
    ('report/nested/MD_analysis_report.md', 'report:MD_analysis_report.md', AnalysisStatus.NOT_APPLICABLE),
    ('report/MD_analysis_report.md', 'report:MD_analysis_report.md', AnalysisStatus.SUCCESS),
    ('report/MD_analysis_report.md', 'report:unknown.md', AnalysisStatus.NOT_APPLICABLE),
])
def test_publication_controls_only_allow_exact_generated_paths(tmp_path, provenance, relative, object_id, status):
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('not numerical evidence', encoding='utf-8')
    with pytest.raises(ValueError, match='publication control'):
        register(ArtifactManifestWriter(tmp_path, provenance), path,
                 analysis_id='publication_control', object_id=object_id, status=status)


@pytest.mark.parametrize('execution_id', ['CON', 'NUL.txt', 'a*', 'a?', 'a|', 'a<', 'a>', 'a"', 'a\x00', 'trailing '])
def test_execution_id_windows_special_names_rejected(tmp_path, provenance, execution_id):
    with pytest.raises(ValueError):
        ArtifactManifestWriter(tmp_path, replace(provenance, execution_id=execution_id))
