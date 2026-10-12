"""Report rebuild admission must retain the complete committed trust contract."""

import copy
import json
from pathlib import Path
import re
import shutil
import subprocess
import textwrap

import pytest

from analysis.artifact_manifest import atomic_write_json
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.result_model import AnalysisStatus
from analysis import publication_transaction as pt
from test_analysis_comparison_trust_v0614 import trusted


def _enter_rebuild(tx):
    return pt._enter_standalone_report_rebuild(tx)


@pytest.mark.parametrize('damage', [
    'missing_marker', 'wrong_marker', 'current_mirror', 'compatibility_mirror',
    'history', 'summary', 'trace', 'report_manifest', 'numerical',
    'present_report', 'control_status', 'control_path', 'result_digest',
    'run_identity', 'result_reference', 'dependency', 'final_consistency',
    'run_snapshot', 'results_snapshot',
])
def test_rebuild_denies_other_damage_before_body(tmp_path, damage):
    dataset, run, result, artifact = trusted(tmp_path)
    root = dataset.output_dir
    (root / 'report/MD_analysis_report.html').unlink()
    marker = root / pt.MARKER_PATH
    manifest_path = root / 'manifest/artifact_manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if damage == 'missing_marker':
        marker.unlink()
    elif damage == 'wrong_marker':
        payload = json.loads(marker.read_text(encoding='utf-8'))
        payload['candidate']['manifest_sha256'] = 'a' * 64
        atomic_write_json(marker, payload)
    elif damage in ('current_mirror', 'compatibility_mirror'):
        (root / ('results/analysis_results.json' if damage == 'current_mirror'
                 else 'analysis_results.json')).write_text('{}')
    elif damage in ('summary', 'trace', 'report_manifest', 'numerical', 'run_snapshot', 'results_snapshot'):
        relative = {'summary': 'analysis_summary.json',
                    'trace': 'report/MD_analysis_report_trace.json',
                    'report_manifest': 'report/report_manifest.json',
                    'numerical': artifact.relative_path,
                    'run_snapshot': manifest['run_manifest_relative_path'],
                    'results_snapshot': manifest['results_relative_path']}[damage]
        (root / relative).unlink()
    elif damage == 'present_report':
        (root / 'report/MD_analysis_report.md').write_text('changed')
    elif damage == 'history':
        (root / f'manifest/history/{run.execution_id}/revision-{manifest["revision"]:04d}.json').write_text('{}')
    else:
        # Preserve authoritative/history/marker hashes so admission must check
        # typed controls and semantics, not merely the outer hash envelope.
        if damage in ('control_status', 'control_path'):
            record = next(r for r in manifest['artifacts']
                          if r['relative_path'] == 'report/MD_analysis_report.html')
            record['status' if damage == 'control_status' else 'relative_path'] = (
                'SUCCESS' if damage == 'control_status' else 'report/absent.html')
        elif damage == 'result_digest':
            manifest['result_set_digest'] = 'd' * 64
        elif damage == 'run_identity':
            manifest['run_id'] = 'e' * 64
        elif damage in ('result_reference', 'dependency'):
            snapshot_path = root / manifest['results_relative_path']
            payload = json.loads(snapshot_path.read_text(encoding='utf-8'))
            payload['results'][0]['artifacts' if damage == 'result_reference' else 'dependencies'] = ['absent']
            atomic_write_json(snapshot_path, payload)
            from analysis.provenance import hash_file_sha256
            manifest['results_sha256'] = hash_file_sha256(snapshot_path)
        else:
            manifest['publication_state'] = 'reports_complete'
        atomic_write_json(manifest_path, manifest)
        atomic_write_json(root / f'manifest/history/{run.execution_id}/revision-{manifest["revision"]:04d}.json', manifest)
        from analysis.provenance import hash_file_sha256
        payload = json.loads(marker.read_text(encoding='utf-8'))
        payload['candidate']['manifest_sha256'] = hash_file_sha256(manifest_path)
        if damage == 'run_identity':
            payload['run_id'] = payload['candidate']['run_id'] = manifest['run_id']
        atomic_write_json(marker, payload)
    before = marker.read_bytes() if marker.exists() else None
    tx = pt.PublicationTransaction(root, run)
    with pytest.raises((ValueError, OSError, KeyError, TypeError)):
        _enter_rebuild(tx)
        pytest.fail('publication body became reachable')
    assert (marker.read_bytes() if marker.exists() else None) == before
    assert not (root / pt.OWNER_PATH).exists()
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.INVALID


class NoNoteFailure(BaseException):
    def __getattribute__(self, name):
        if name == 'add_note':
            raise AttributeError(name)
        return super().__getattribute__(name)


class ThrowingNoteFailure(BaseException):
    def add_note(self, message):
        raise RuntimeError('note unavailable')


@pytest.mark.parametrize('failure', [NoNoteFailure, ThrowingNoteFailure])
def test_entry_cleanup_preserves_exact_primary(tmp_path, monkeypatch, failure):
    primary = failure('gate failed')
    cause = RuntimeError('original cause')
    primary.__cause__ = cause
    real_unlink = Path.unlink
    def gate(root, transaction):
        raise primary
    def unlink(path, *args, **kwargs):
        if path.name == '.publication.owner':
            raise PermissionError('owner cleanup denied')
        return real_unlink(path, *args, **kwargs)
    monkeypatch.setattr(pt, '_owned_entry_gate_before', gate)
    monkeypatch.setattr(Path, 'unlink', unlink)
    tx = pt.PublicationTransaction(tmp_path, run_id='a' * 64, execution_id='notes')
    with pytest.raises(failure) as caught:
        tx.__enter__()
    assert caught.value is primary
    assert caught.value.__cause__ is cause


@pytest.mark.parametrize('failure', [NoNoteFailure, ThrowingNoteFailure])
def test_diagnostic_preserves_exact_primary(failure):
    primary = failure('primary')
    pt._diagnostic(primary, 'cleanup failed')
    assert primary.args == ('primary',)


@pytest.mark.parametrize('extension', ['md', 'html', 'pdf'])
def test_report_only_admission_is_private_and_failed_rebuild_stays_pending(
        tmp_path, monkeypatch, extension):
    from analysis import legacy_result_adapter as adapter
    dataset, run, _, artifact = trusted(tmp_path)
    root = dataset.output_dir
    numerical = (root / artifact.relative_path).read_bytes()
    manifest = (root / 'manifest/artifact_manifest.json').read_bytes()
    (root / f'report/MD_analysis_report.{extension}').unlink()
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.INVALID
    with pytest.raises(TypeError):
        pt.PublicationTransaction(root, run, allow_missing_publication_controls=True)
    with pytest.raises(ValueError):
        with pt.PublicationTransaction(root, run):
            pytest.fail('public transaction admitted missing report')
    tx = pt.PublicationTransaction(root, run)
    real_verify = adapter._verified_publication_content
    observed = []
    def verify(root_arg, *args, **kwargs):
        context = kwargs.get('_report_rebuild')
        if context is not None:
            assert context is tx
            assert pt._assert_report_rebuild_entry(root_arg, tx) == {
                f'report/MD_analysis_report.{extension}'}
            with pytest.raises(ValueError, match='exact owned'):
                pt._assert_report_rebuild_entry(root_arg, copy.copy(tx))
            with pytest.raises(ValueError, match='exact owned'):
                pt._assert_report_rebuild_entry(tmp_path, tx)
            with monkeypatch.context() as wrong_root:
                wrong_root.setattr(tx, 'root', tmp_path)
                with pytest.raises(ValueError, match='exact owned'):
                    pt._assert_report_rebuild_entry(root_arg, tx)
            assert load_snapshot_or_legacy(root_arg).status is AnalysisStatus.INVALID
            observed.append(context)
        return real_verify(root_arg, *args, **kwargs)
    monkeypatch.setattr(adapter, '_verified_publication_content', verify)
    _enter_rebuild(tx)
    try:
        assert observed == [tx]
        assert tx._original is None
        assert pt.read_publication_marker(root)['phase'] == 'pending'
        with pytest.raises(ValueError, match='exact owned'):
            pt._assert_report_rebuild_entry(root, tx)
        # A new candidate never inherits the entry exemption.
        with pytest.raises(ValueError):
            tx.commit()
    finally:
        primary = RuntimeError('render failed')
        tx.__exit__(type(primary), primary, None)
    assert pt.read_publication_marker(root)['phase'] == 'pending'
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.INVALID
    assert not (root / pt.OWNER_PATH).exists()
    assert (root / artifact.relative_path).read_bytes() == numerical
    assert (root / 'manifest/artifact_manifest.json').read_bytes() == manifest
    with pytest.raises(ValueError, match='exact owned'):
        pt._assert_report_rebuild_entry(root, tx)


@pytest.mark.parametrize('changed', ['marker', 'owner'])
def test_entry_context_rejects_changes_during_full_verification(tmp_path, monkeypatch, changed):
    from analysis import legacy_result_adapter as adapter
    dataset, run, _, _ = trusted(tmp_path)
    root = dataset.output_dir
    (root / 'report/MD_analysis_report.html').unlink()
    real_verify = adapter._verified_publication_content
    def verify(root_arg, *args, **kwargs):
        if kwargs.get('_report_rebuild') is not None:
            path = root / (pt.MARKER_PATH if changed == 'marker' else pt.OWNER_PATH)
            # Even an equivalent marker with changed bytes invalidates entry.
            path.write_bytes(path.read_bytes() + b'\n')
        return real_verify(root_arg, *args, **kwargs)
    monkeypatch.setattr(adapter, '_verified_publication_content', verify)
    with pytest.raises(ValueError, match='entry .* changed'):
        _enter_rebuild(pt.PublicationTransaction(root, run))
    assert pt.read_publication_marker(root)['phase'] == 'committed'
    assert not pt._ENTRY


def test_actual_python310_entry_cleanup_keeps_primary(tmp_path, record_testsuite_property):
    launcher = shutil.which('py')
    if launcher is None:
        pytest.skip('Python launcher unavailable for optional Python 3.10 floor check')
    installed = subprocess.run([launcher, '-0p'], cwd=tmp_path, capture_output=True,
                               text=True, timeout=15)
    if installed.returncode or not re.search(r'-(?:V:)?3\.10(?:-|\s)', installed.stdout):
        pytest.skip('Installed Python 3.10 unavailable for optional floor check')
    script = textwrap.dedent('''
        import sys
        from pathlib import Path
        from unittest.mock import patch
        sys.path.insert(0, sys.argv[1])
        from analysis import publication_transaction as pt
        assert sys.version_info[:2] == (3, 10)
        primary = OSError('primary gate failure')
        cause = RuntimeError('original cause')
        primary.__cause__ = cause
        assert not hasattr(primary, 'add_note')
        real_unlink = Path.unlink
        def gate(root, transaction):
            raise primary
        def unlink(path, *args, **kwargs):
            if path.name == '.publication.owner':
                raise PermissionError('owner cleanup denied')
            return real_unlink(path, *args, **kwargs)
        transaction = pt.PublicationTransaction(Path.cwd(), run_id='a' * 64,
                                                execution_id='python310-cleanup')
        with patch.object(pt, '_owned_entry_gate_before', gate), patch.object(Path, 'unlink', unlink):
            try:
                transaction.__enter__()
            except BaseException as caught:
                assert caught is primary
                assert caught.__cause__ is cause
                assert any('owner cleanup denied' in message
                           for message in caught._publication_diagnostics)
            else:
                raise AssertionError('entry did not propagate primary')
        print(sys.version)
    ''')
    result = subprocess.run([launcher, '-3.10', '-B', '-c', script,
                             str(Path(__file__).resolve().parents[1])], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith('3.10.')
    record_testsuite_property('python310_floor_version', result.stdout.strip())
