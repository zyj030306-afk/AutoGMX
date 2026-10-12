"""Final-report trust boundary and dual-report publication integration."""
import json
from pathlib import Path

import pytest

from analysis.artifact_manifest import (
    ArtifactManifest, ArtifactManifestWriter, PUBLICATION_CONTROL_PATHS, FINAL_REPORT_CONTROL_PATHS,
    atomic_write_json, publish_manifest_revision,
)
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.provenance import RunProvenance, build_run_provenance, digest_json
from analysis.result_model import AnalysisResult, AnalysisStatus, AnalysisWarning, FrameSamplingMetadata
from analysis.result_registry import AnalysisResultRegistry
from analysis import scientific_report
from workflow import reporting, pipeline
from workflow.errors import ValidationError


def trusted_project(tmp_path, monkeypatch, replicas=1):
    root = tmp_path / 'analysis'
    if replicas > 1:
        root /= 'replica_001'
    root.mkdir(parents=True)
    source = root / 'source.xtc'
    source.write_bytes(b'synthetic input only')
    provenance = build_run_provenance(root=root, project_id='test', workflow_version='test',
        analysis_version='test', tpr=source, source_trajectory=source, analysis_trajectory=source,
        system_atom_count=10, object_registry={}, execution_id='test-execution')
    writer = ArtifactManifestWriter(root, provenance)
    registry = AnalysisResultRegistry(provenance.run_id, provenance.execution_id)
    cases = [
        ('rmsd', 'receptor_backbone', AnalysisStatus.SUCCESS, .25, 'rmsd/receptor_backbone.xvg'),
        ('rmsd', 'ligand_after_protein_fit', AnalysisStatus.SUSPECT, 9.9, 'rmsd/ligand_after_protein_fit.xvg'),
        ('gyration', 'receptor', AnalysisStatus.WARNING, 1.5, 'gyration/receptor.xvg'),
        ('hbond_count', 'receptor-ligand', AnalysisStatus.NOT_APPLICABLE, 999, 'hbond/count.xvg'),
        ('distance_com', 'receptor-ligand', AnalysisStatus.SUCCESS, .75, 'distance/receptor_ligand_com.xvg'),
    ]
    for aid, oid, status, mean, relative in cases:
        path = root / relative
        path.parent.mkdir(exist_ok=True)
        path.write_text('0 987654\n')  # Must never be recomputed by the final renderer.
        record = writer.register_file(path, analysis_id=aid, object_id=oid, status=status,
            method='test', method_version='1', analysis_definition_digest=digest_json({}))
        registry.register(AnalysisResult(aid, oid, provenance.run_id, provenance.execution_id,
            status, statistics={'mean': mean, 'std': .1, 'min': mean, 'max': mean, 'n': 20},
            sampling=FrameSamplingMetadata(20, 20, 20, 1, 0, 19), artifacts=(record.artifact_id,),
            warnings=(AnalysisWarning('CHECK', 'Review sampling'),)
            if status in (AnalysisStatus.WARNING, AnalysisStatus.SUSPECT) else (),
            details={'reason': 'No donor/acceptor' if status is AnalysisStatus.NOT_APPLICABLE else ''}))
    snapshot = registry.freeze()
    monkeypatch.setattr(scientific_report, '_write_pdf', lambda path, *a: path.write_bytes(b'%PDF-test') and None)
    scientific_report.generate_scientific_report(root, {}, [], {}, [], result_snapshot=snapshot)
    identity = {k: getattr(snapshot, k) for k in ('run_id', 'execution_id', 'result_set_digest')}
    atomic_write_json(root / 'analysis_summary.json', {'trust_snapshot': identity,
                                                     'result_set_digest': snapshot.result_set_digest})
    for oid, relative in PUBLICATION_CONTROL_PATHS.items():
        writer.register_file(root / relative, analysis_id='publication_control', object_id=oid,
            status=AnalysisStatus.NOT_APPLICABLE, method='test', method_version='1',
            analysis_definition_digest=digest_json({}))
    writer.finalize(results=snapshot.results)
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS
    config = {'project': {'workdir': str(tmp_path)}, 'simulation': {'replicas': replicas}}
    monkeypatch.setattr(pipeline, 'project_root', lambda cfg: tmp_path)
    return root, snapshot, config


def test_renderer_uses_only_snapshot_and_emits_trace(tmp_path, monkeypatch):
    root, snapshot, config = trusted_project(tmp_path, monkeypatch)
    assert not hasattr(reporting, '_xvg_stats')
    def forbidden(*a, **k):
        raise AssertionError('renderer scanned evidence')
    monkeypatch.setattr(Path, 'rglob', forbidden)
    md, html = reporting.generate_report(tmp_path, config, result_snapshot=snapshot)
    text = md.read_text(encoding='utf-8')
    assert '987654' not in text
    assert 'mean=0.25' in text and 'mean=1.5' in text and 'mean=0.75' in text
    ligand = next(line for line in text.splitlines() if 'Ligand RMSD after protein fit' in line)
    assert 'SUSPECT' in ligand and 'mean=' not in ligand
    assert 'escaped' not in text.lower() and 'dissociated' not in text.lower()
    hb = next(line for line in text.splitlines() if 'Receptor–ligand H-bonds' in line)
    assert 'NOT_APPLICABLE' in hb and 'mean=' not in hb
    trace = json.loads((tmp_path / 'reports/final_report_trace.json').read_text())
    assert trace['result_set_digest'] == snapshot.result_set_digest
    detailed = json.loads((root / 'report/MD_analysis_report_trace.json').read_text())
    lookup = {r['result_key']: r for r in detailed['rendered_results']}
    for row in trace['rendered_results']:
        expected = lookup[row['result_key']]
        assert all(row[k] == expected[k] for k in ('status', 'sampling', 'warnings', 'artifact_ids'))
        if row['scientific_interpretation']:
            assert row['statistics'] == expected['statistics']
        else:
            assert row['statistics'] == {}
    assert html.is_file()


def test_publication_pass_and_hash_checked_reuse(tmp_path, monkeypatch):
    root, snapshot, config = trusted_project(tmp_path, monkeypatch)
    outputs = pipeline.report(config)
    manifest_path = root / 'manifest/artifact_manifest.json'
    manifest = json.loads(manifest_path.read_text())
    assert manifest['publication_state'] == 'reports_complete'
    assert manifest['result_set_digest'] == snapshot.result_set_digest
    assert json.loads((root / 'evidence/report_consistency.json').read_text())['status'] == 'PASS'
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS
    original = pipeline.generate_report
    monkeypatch.setattr(pipeline, 'generate_report', lambda *a, **k: pytest.fail('valid report not reused'))
    assert pipeline.report(config) == outputs
    assert json.loads(manifest_path.read_text())['revision'] == manifest['revision']
    outputs[0].write_text('tampered output')
    calls = []
    def regenerate(*a, **k):
        calls.append(True)
        return original(*a, **k)
    monkeypatch.setattr(pipeline, 'generate_report', regenerate)
    pipeline.report(config)
    assert calls and 'tampered output' not in outputs[0].read_text(encoding='utf-8')
    assert json.loads(manifest_path.read_text())['revision'] > manifest['revision']


@pytest.mark.parametrize('change', ['number', 'status'])
def test_mismatch_prevents_reports_complete_and_preserves_diagnostics(tmp_path, monkeypatch, change):
    root, snapshot, config = trusted_project(tmp_path, monkeypatch)
    original = pipeline.generate_report
    def corrupt(*a, **k):
        outputs = original(*a, **k)
        path = tmp_path / 'reports/final_report_trace.json'
        payload = json.loads(path.read_text())
        row = next(r for r in payload['rendered_results'] if r['result_key'] == 'rmsd::receptor_backbone')
        if change == 'number':
            row['statistics']['mean'] = 17
        else:
            row['status'] = 'SUSPECT'
        atomic_write_json(path, payload)
        return outputs
    monkeypatch.setattr(pipeline, 'generate_report', corrupt)
    with pytest.raises(ValidationError):
        pipeline.report(config)
    # Failed reporting restores the exact prior analysis publication. The
    # attempted report is diagnostic evidence, never an unowned invalidation.
    assert json.loads((root / 'manifest/artifact_manifest.json').read_text())['publication_state'] == 'analysis_complete'
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS
    diagnostic = next((root / 'evidence').glob('report-failure-*/report_consistency.json'))
    assert json.loads(diagnostic.read_text())['status'] == 'FAIL'
    assert not (tmp_path / '.checkpoints/final_report.json').exists()


def test_multi_replica_representative_and_legacy_aggregate(tmp_path, monkeypatch):
    root, snapshot, config = trusted_project(tmp_path, monkeypatch, replicas=2)
    atomic_write_json(tmp_path / 'analysis/analysis_summary.json', {
        'aggregate_scalar_metrics': {'rmsd': {'mean': .4, 'sample_standard_deviation': .2}},
        'free_energy_basins': {'basins': [{'rank': 999999, 'population': .9}]}})
    md, _ = pipeline.report(config)
    text = md.read_text(encoding='utf-8')
    assert 'replica_001' in text and 'representative' in text.lower()
    assert 'LEGACY_UNVERIFIED' in text and '999999' not in text
    assert json.loads((root / 'manifest/artifact_manifest.json').read_text())['publication_state'] == 'reports_complete'


def test_legacy_pair_preserved_without_trusted_checkpoint(tmp_path, monkeypatch):
    (tmp_path / 'analysis').mkdir()
    reports = tmp_path / 'reports'
    reports.mkdir()
    for name in ('final_report.md', 'final_report.html'):
        (reports / name).write_text('legacy bytes')
    monkeypatch.setattr(pipeline, 'project_root', lambda cfg: tmp_path)
    pipeline.report({})
    assert (reports / 'final_report.md').read_text() == 'legacy bytes'
    assert not (tmp_path / '.checkpoints/final_report.json').exists()
    assert not (tmp_path / 'analysis/manifest/artifact_manifest.json').exists()


@pytest.mark.parametrize('relative', list(FINAL_REPORT_CONTROL_PATHS.values()))
@pytest.mark.parametrize('operation', ['tamper', 'missing'])
def test_final_controls_hash_checked_and_missing_fail_closed(tmp_path, monkeypatch, relative, operation):
    root, _, config = trusted_project(tmp_path, monkeypatch)
    pipeline.report(config)
    path = root / relative
    if operation == 'tamper':
        path.write_text('tampered')
    else:
        path.unlink()
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.INVALID
    with pytest.raises(ValidationError, match='Invalid analysis trust publication'):
        pipeline.report(config)


@pytest.mark.parametrize('relative', ['report/unknown.json', '../reports/final_report.md', 'evidence/other.json'])
def test_final_control_whitelist_cannot_escape_or_admit_unknown_files(tmp_path, monkeypatch, relative):
    root, _, _ = trusted_project(tmp_path, monkeypatch)
    provenance = RunProvenance(**json.loads((root / 'manifest/run_manifest.json').read_text()))
    writer = ArtifactManifestWriter(root, provenance)
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('test')
    with pytest.raises(ValueError):
        writer.register_file(path, analysis_id='publication_control', object_id='final_report:final_report.md',
            status=AnalysisStatus.NOT_APPLICABLE, method='test', method_version='1',
            analysis_definition_digest=digest_json({}))


@pytest.mark.parametrize('field', ['run_id', 'execution_id', 'result_set_digest'])
@pytest.mark.parametrize('relative', ['report/final_report_trace.json', 'evidence/report_consistency.json'])
def test_rehashed_final_control_identity_mismatch_rejected(tmp_path, monkeypatch, field, relative):
    root, snapshot, config = trusted_project(tmp_path, monkeypatch)
    pipeline.report(config)
    manifest = ArtifactManifest.from_dict(json.loads((root / 'manifest/artifact_manifest.json').read_text()))
    provenance = RunProvenance(**json.loads((root / manifest.run_manifest_relative_path).read_text()))
    target = root / relative
    payload = json.loads(target.read_text())
    payload[field] = 'other'
    atomic_write_json(target, payload)
    writer = ArtifactManifestWriter(root, provenance)
    old = next(item for item in manifest.artifacts if item.relative_path == relative)
    updated = writer.register_file(target, analysis_id=old.analysis_id, object_id=old.object_id,
        status=old.status, method=old.method, method_version=old.method_version,
        analysis_definition_digest=old.analysis_definition_digest)
    records = [updated if item == old else item for item in manifest.artifacts]
    # An invalid prior bundle is rejected at transaction entry; no new
    # revision may legitimize its changed final controls.
    with pytest.raises(ValueError, match='hash|identity'):
        publish_manifest_revision(root, provenance, records, results=snapshot.results, publication_state='reports_complete')
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status is AnalysisStatus.INVALID
    assert 'hash' in loaded.failure.message or 'identity' in loaded.failure.message


@pytest.mark.parametrize('stage', ['render', 'manifest', 'checkpoint'])
def test_hard_failure_restores_exact_prior_publication(tmp_path, monkeypatch, stage):
    root, snapshot, config = trusted_project(tmp_path, monkeypatch)
    outputs = pipeline.report(config)
    before = {p: p.read_bytes() for p in (*outputs, tmp_path / 'reports/final_report_trace.json')}
    original_manifest = json.loads((root / 'manifest/artifact_manifest.json').read_text())
    # Force a fresh report execution without modifying any scientific evidence.
    (tmp_path / 'config/environment.yaml').write_text('python: new reporting host\n')
    def fail(*a, **k):
        raise OSError('injected failure')
    if stage == 'render':
        original = pipeline.generate_report
        def partial(*a, **k):
            original(*a, **k)
            fail()
        monkeypatch.setattr(pipeline, 'generate_report', partial)
    elif stage == 'manifest':
        original = pipeline.publish_manifest_revision
        def fail_publish(*a, **k):
            if k.get('publication_state') == 'reports_complete':
                fail()
            return original(*a, **k)
        monkeypatch.setattr(pipeline, 'publish_manifest_revision', fail_publish)
    else:
        monkeypatch.setattr(pipeline.CheckpointStore, 'complete', fail)
    with pytest.raises(ValidationError, match='injected failure'):
        pipeline.report(config)
    assert all(p.read_bytes() == content for p, content in before.items())
    current = json.loads((root / 'manifest/artifact_manifest.json').read_text())
    assert current == original_manifest
    assert current['publication_state'] == 'reports_complete'
    assert current['result_set_digest'] == snapshot.result_set_digest
    assert json.loads((root / 'evidence/report_consistency.json').read_text())['status'] == 'PASS'
    assert list((root / 'evidence').glob('report-failure-*/final_report_trace.json'))
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS


def test_publisher_failure_retains_previous_good_publication(tmp_path, monkeypatch):
    root, _, config = trusted_project(tmp_path, monkeypatch)
    outputs = pipeline.report(config)
    manifest_path = root / 'manifest/artifact_manifest.json'
    before = manifest_path.read_bytes()
    (tmp_path / 'config/environment.yaml').write_text('python: changed host\n')
    def fail(*a, **k):
        raise OSError('all publication writes unavailable')
    monkeypatch.setattr(pipeline, 'publish_manifest_revision', fail)
    with pytest.raises(ValidationError):
        pipeline.report(config)
    assert manifest_path.read_bytes() == before
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS
    assert list((root / 'evidence').glob('report-failure-*/report_consistency.json'))


def test_trace_digest_or_empty_statistics_cannot_be_adopted(tmp_path, monkeypatch):
    root, _, config = trusted_project(tmp_path, monkeypatch)
    original = pipeline.generate_report
    def omit(*a, **k):
        outputs = original(*a, **k)
        path = tmp_path / 'reports/final_report_trace.json'
        payload = json.loads(path.read_text())
        for row in payload['rendered_results']:
            row['statistics'] = {}
        atomic_write_json(path, payload)
        return outputs
    monkeypatch.setattr(pipeline, 'generate_report', omit)
    with pytest.raises(ValidationError):
        pipeline.report(config)
    evidence = json.loads(next((root / 'evidence').glob('report-failure-*/report_consistency.json')).read_text())
    assert any(i['code'] == 'SNAPSHOT_RESULT_MISMATCH' for i in evidence['issues'])


def test_atomic_manifest_replace_failure_keeps_prior_history_and_reports(tmp_path, monkeypatch):
    import os
    root, _, config = trusted_project(tmp_path, monkeypatch)
    outputs = pipeline.report(config)
    before = {p: p.read_bytes() for p in outputs}
    manifest_path = root / 'manifest/artifact_manifest.json'
    previous = json.loads(manifest_path.read_text())
    history = root / f"manifest/history/{previous['execution_id']}/revision-{previous['revision']:04d}.json"
    history_bytes = history.read_bytes()
    (tmp_path / 'config/environment.yaml').write_text('python: host changed\n')
    real_replace = os.replace
    attempted = []
    def interrupt(source, destination):
        if Path(destination) == manifest_path:
            payload = json.loads(Path(source).read_text())
            if payload['publication_state'] == 'reports_complete':
                attempted.append(True)
                raise OSError('atomic manifest replacement interrupted')
        return real_replace(source, destination)
    monkeypatch.setattr(os, 'replace', interrupt)
    with pytest.raises(ValidationError, match='atomic manifest replacement interrupted'):
        pipeline.report(config)
    assert attempted and history.read_bytes() == history_bytes
    assert all(p.read_bytes() == content for p, content in before.items())
    assert json.loads(manifest_path.read_text()) == previous


def test_reports_complete_requires_registered_final_bundle(tmp_path, monkeypatch):
    root, snapshot, _ = trusted_project(tmp_path, monkeypatch)
    manifest = ArtifactManifest.from_dict(json.loads((root / 'manifest/artifact_manifest.json').read_text()))
    provenance = RunProvenance(**json.loads((root / manifest.run_manifest_relative_path).read_text()))
    before = (root / 'manifest/artifact_manifest.json').read_bytes()
    with pytest.raises(ValueError, match='not registered'):
        publish_manifest_revision(root, provenance, manifest.artifacts, results=snapshot.results,
                                  publication_state='reports_complete')
    assert (root / 'manifest/artifact_manifest.json').read_bytes() == before
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS


def test_consistency_destination_failure_restores_prior_and_preserves_diagnostics(tmp_path, monkeypatch):
    root, _, config = trusted_project(tmp_path, monkeypatch)
    original = pipeline.atomic_write_bytes
    def fail_consistency(path, payload):
        if Path(path) == root / 'evidence/report_consistency.json':
            raise OSError('consistency destination blocked')
        return original(path, payload)
    monkeypatch.setattr(pipeline, 'atomic_write_bytes', fail_consistency)
    with pytest.raises(ValidationError, match='consistency destination blocked'):
        pipeline.report(config)
    assert json.loads((root / 'manifest/artifact_manifest.json').read_text())['publication_state'] == 'analysis_complete'
    assert list((root / 'evidence').glob('report-failure-*/report_consistency.json'))


@pytest.mark.parametrize('field,old,new', [('temperature_K', 300, 325), ('production_time_ns', 10, 45)])
def test_config_only_report_change_requires_rendering(tmp_path, monkeypatch, field, old, new):
    root, _, config = trusted_project(tmp_path, monkeypatch)
    config['simulation'][field] = old
    outputs = pipeline.report(config)
    original_bytes = outputs[0].read_bytes()
    original = pipeline.generate_report
    calls = []
    def render(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(pipeline, 'generate_report', render)
    changed = {**config, 'simulation': {**config['simulation'], field: new}}
    pipeline.report(changed)
    assert calls
    assert outputs[0].read_bytes() != original_bytes
    line = 'Temperature / pressure' if field == 'temperature_K' else 'NVT / NPT / production'
    assert str(new) in next(item for item in outputs[0].read_text(encoding='utf-8').splitlines() if line in item)
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS


@pytest.mark.parametrize('prior_report', [False, True])
def test_diagnostic_directory_denial_does_not_abort_recovery(tmp_path, monkeypatch, prior_report):
    root, _, config = trusted_project(tmp_path, monkeypatch)
    if prior_report:
        pipeline.report(config)
    paths = [tmp_path / 'reports' / name for name in
             ('final_report.md', 'final_report.html', 'final_report_trace.json')]
    before = {path: path.read_bytes() for path in paths if path.is_file()}
    manifest_path = root / 'manifest/artifact_manifest.json'
    manifest_before = manifest_path.read_bytes()
    states = []
    monkeypatch.setattr(pipeline, '_set_workflow_nodes', lambda root, nodes, status, detail: states.append(status))
    (tmp_path / 'config').mkdir(exist_ok=True)
    (tmp_path / 'config/environment.yaml').write_text('python: changed host\n')
    def partial(*a, **k):
        paths[0].write_text('partially rendered current report')
        raise OSError('original partial-render error')
    monkeypatch.setattr(pipeline, 'generate_report', partial)
    original_bytes = pipeline.atomic_write_bytes
    original_json = pipeline.atomic_write_json
    denied = []
    def is_diagnostic(path):
        return any(part.startswith('report-failure-') for part in Path(path).parts)
    def deny_bytes(path, payload):
        if is_diagnostic(path):
            denied.append(str(path))
            raise PermissionError('secondary diagnostic-directory denial')
        return original_bytes(path, payload)
    def deny_json(path, payload):
        if is_diagnostic(path):
            denied.append(str(path))
            raise PermissionError('secondary diagnostic-directory denial')
        return original_json(path, payload)
    monkeypatch.setattr(pipeline, 'atomic_write_bytes', deny_bytes)
    monkeypatch.setattr(pipeline, 'atomic_write_json', deny_json)
    published = []
    original_publish = pipeline.publish_manifest_revision
    def publish(*a, **k):
        published.append(k['publication_state'])
        return original_publish(*a, **k)
    monkeypatch.setattr(pipeline, 'publish_manifest_revision', publish)
    with pytest.raises(ValidationError, match='original partial-render error') as caught:
        pipeline.report(config)
    assert 'secondary diagnostic-directory denial' in '\n'.join(getattr(caught.value.__cause__, '__notes__', ()))
    # Failed-report recovery must not write workflow state after the
    # transaction has rolled back; the owned ``running`` state is restored
    # and remains the last observable state.
    assert denied and published == [] and states[-1] == 'running'
    for path in paths:
        if path in before:
            assert path.read_bytes() == before[path]
        else:
            assert not path.exists()
    assert manifest_path.read_bytes() == manifest_before
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS
