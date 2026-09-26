"""Detailed reports render frozen evidence without recomputing it."""
import json
import os
from pathlib import Path

import pytest

from analysis import scientific_report as report_module
from analysis.result_model import AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning
from analysis.result_registry import AnalysisResultRegistry
from analysis.report_consistency import ReportRenderTrace, RenderedResult, validate_report_consistency


@pytest.fixture
def snapshot():
    registry = AnalysisResultRegistry('run-test', 'execution-test')
    for index, status in enumerate(AnalysisStatus):
        registry.register(AnalysisResult(
            analysis_id=status.value.lower(), object_id='system', run_id='run-test',
            execution_id='execution-test', status=status,
            statistics={'mean': 10.125 + index, 'n_frames': 20},
            warnings=(AnalysisWarning('CHECK', 'Check frame sampling'),)
            if status in {AnalysisStatus.WARNING, AnalysisStatus.SUSPECT} else (),
            failure=AnalysisFailure('NO_RESULT', 'No usable trajectory')
            if status in {AnalysisStatus.FAILED, AnalysisStatus.BLOCKED, AnalysisStatus.INVALID} else None,
            details={'reason': 'Metric does not apply', 'figure_analysis': {
                'analysis': 'UNSAFE cached conclusion', 'stats': {'mean': 999999},
                'statistical_basis': 'time_series'}},
        ))
    return registry.freeze()


def _forbidden(*args, **kwargs):
    raise AssertionError('trusted renderer must not discover or recompute numerical evidence')


def test_trusted_renderer_uses_snapshot_and_records_exact_trace(tmp_path, monkeypatch, snapshot):
    monkeypatch.setattr(report_module, 'analyze_figure', _forbidden)
    monkeypatch.setattr(report_module, 'read_xvg', _forbidden)
    monkeypatch.setattr(report_module, 'extract_simulation_summary', _forbidden)
    monkeypatch.setattr(report_module, 'collect_big_thesis_report', _forbidden)
    monkeypatch.setattr(Path, 'rglob', _forbidden)
    monkeypatch.setattr(report_module, '_write_pdf', lambda *args: None)
    report = report_module.generate_scientific_report(
        tmp_path, {}, [], {'produced': ['stale.xvg'], 'sampling': {'original_total_frames': 999999}},
        [], basins={'basins': [{'population': 999999}]},
        big_thesis={'status': 'complete', 'point_records': [{'source_point_count': 999999}]},
        result_snapshot=snapshot,
    )
    markdown = Path(report['markdown']).read_text(encoding='utf-8')
    trace = json.loads(Path(report['trace']).read_text(encoding='utf-8'))
    manifest = json.loads(Path(report['manifest']).read_text(encoding='utf-8'))
    for name in ('run_id', 'execution_id', 'result_set_digest'):
        assert report[name] == trace[name] == manifest[name] == getattr(snapshot, name)
        assert getattr(snapshot, name) in markdown
    assert '10.125' in markdown and '11.125' in markdown
    assert 'Check frame sampling' in markdown
    assert '诊断值（不用于科学结论）' in markdown
    assert 'No usable trajectory' in markdown and 'Metric does not apply' in markdown
    assert '999999' not in markdown
    assert 'UNSAFE cached conclusion' not in markdown
    entries = {item['result_key']: item for item in trace['rendered_results']}
    expected = []
    for result in snapshot.results:
        entry = entries[result.key]
        visible = result.allows_scientific_interpretation or result.status is AnalysisStatus.SUSPECT
        assert entry['statistics'] == (dict(result.statistics) if visible else {})
        assert entry['scientific_interpretation'] == result.allows_scientific_interpretation
        expected.append(RenderedResult(result.key, result.status, entry['statistics'],
                                       result.sampling, result.warnings, result.artifacts,
                                       result.allows_scientific_interpretation))
    detailed = ReportRenderTrace(1, 'scientific_report', snapshot.run_id, snapshot.execution_id,
                                snapshot.result_set_digest, tuple(expected))
    assert validate_report_consistency(detailed, detailed, current_execution=True).status == 'PASS'


def test_legacy_renderer_suppresses_statistics(tmp_path, monkeypatch):
    (tmp_path / 'rmsd.xvg').write_text('0 987654\n', encoding='utf-8')
    monkeypatch.setattr(report_module, 'analyze_figure', _forbidden)
    monkeypatch.setattr(report_module, '_write_pdf', lambda *args: None)
    report = report_module.generate_scientific_report(tmp_path, {}, ['rmsd'], {}, [])
    text = Path(report['markdown']).read_text(encoding='utf-8')
    assert 'Legacy project: result provenance is unverified.' in text
    assert '987654' not in text
    assert report['run_id'] is None and report['execution_id'] is None


def test_pdf_renders_identity_warning_and_results_without_images(tmp_path, monkeypatch, snapshot):
    pytest.importorskip('matplotlib')
    from matplotlib.text import Text
    texts = []
    original = Text.set_text

    def capture(self, value):
        texts.append(str(value))
        return original(self, value)

    monkeypatch.setattr(Text, 'set_text', capture)
    report = report_module.generate_scientific_report(
        tmp_path, {}, [], {}, [], result_snapshot=snapshot,
    )
    text = '\n'.join(texts)
    assert Path(report['pdf']).is_file()
    assert snapshot.result_set_digest in text and snapshot.execution_id in text
    assert '10.125' in text and '11.125' in text
    assert 'Check frame sampling' in text
    assert 'No usable trajectory' in text
    assert '诊断值（不用于科学结论）' in text
    texts.clear()
    legacy = report_module.generate_scientific_report(tmp_path / 'legacy', {}, [], {}, [])
    assert Path(legacy['pdf']).is_file()
    assert 'Legacy project: result provenance is unverified.' in '\n'.join(texts)


@pytest.mark.parametrize('name', [
    'simulation_summary.csv', 'simulation_summary.md', 'figure_statistics.csv',
    'analysis_capabilities.csv',
])
def test_report_table_replace_failure_preserves_prior_file(tmp_path, monkeypatch, snapshot, name):
    monkeypatch.setattr(report_module, '_write_pdf', lambda *args: None)
    report_module.generate_scientific_report(tmp_path, {}, [], {}, [], result_snapshot=snapshot)
    target = tmp_path / 'tables' / name
    before = target.read_bytes()
    real_replace = os.replace
    attempted = []

    def fail(source, destination):
        if Path(destination) == target:
            attempted.append(Path(source))
            assert Path(source).parent == target.parent
            assert target.read_bytes() == before
            raise OSError('injected table replace failure')
        return real_replace(source, destination)

    monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(OSError, match='injected table replace failure'):
        report_module.generate_scientific_report(
            tmp_path, {'topology': 'new.tpr'}, [], {}, [], result_snapshot=snapshot,
        )
    assert attempted and target.read_bytes() == before
    assert not list((tmp_path / 'tables').glob('*.tmp'))
