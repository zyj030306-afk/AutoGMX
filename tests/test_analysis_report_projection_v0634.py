import csv
from pathlib import Path

import pytest

from analysis.frozen_report_projection import project_frozen_figure
from analysis.metadata_references import MetadataReferenceError
from analysis.result_model import AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning
from analysis.result_registry import AnalysisResultRegistry
from analysis import scientific_report


def rmsd_result(**overrides):
    stats = {'mean': 0.27857684323114273, 'std': 0.02987,
             'min': 0.0, 'max': 0.3711, 'n_frames': 10001,
             'temporal_semantics': 'TIME_SERIES'}
    values = dict(
        analysis_id='rmsd', object_id='receptor_backbone', run_id='run',
        execution_id='execution', status=AnalysisStatus.SUCCESS,
        statistics=stats, details={'figure_analysis': {
            'kind': 'protein_rmsd', 'statistical_basis': 'time_series',
            'stats': stats, 'analysis': 'stale mean 987654',
            'meaning': '相对平台支持在相应区间进行柔性分析',
            'stability': {'status': 'DRIFT', 'interpretation': 'strong drift detected'},
            'figure_metadata': {'object_a': {'name': 'Backbone'},
                                'units': {'y': 'nm'}, 'question': '相对参考构象的偏移'}}},
    )
    values.update(overrides)
    return AnalysisResult(**values)


def test_canonical_chinese_observation_replaces_old_prose():
    row = project_frozen_figure(rmsd_result())
    assert '均值' in row['analysis'] and '0.2786' in row['analysis']
    assert '987654' not in str(row)
    assert row['figure_metadata']['object_a']['name'] == 'Backbone'
    assert row['statistical_basis'] == 'time_series'
    assert '相对平台支持' not in row['meaning']


@pytest.mark.parametrize('status', [
    AnalysisStatus.INVALID, AnalysisStatus.BLOCKED, AnalysisStatus.FAILED,
    AnalysisStatus.NOT_APPLICABLE, AnalysisStatus.SKIPPED,
    AnalysisStatus.LEGACY_UNVERIFIED,
])
def test_suppressed_statuses_do_not_publish_scientific_stats(status):
    failure = AnalysisFailure('NO_RESULT', 'dependency unavailable') if status in {
        AnalysisStatus.INVALID, AnalysisStatus.BLOCKED, AnalysisStatus.FAILED,
    } else None
    identity = {'run_id': None, 'execution_id': None} if status is AnalysisStatus.LEGACY_UNVERIFIED else {}
    result = rmsd_result(status=status, **identity,
                         failure=failure,
                         details={'reason': 'dependency unavailable'})
    row = project_frozen_figure(result)
    assert row['stats'] == {}
    assert row['diagnostic_statistics'] == {}
    assert 'dependency unavailable' in row['reason']


def test_suspect_keeps_diagnostic_statistics_only():
    result = rmsd_result(status=AnalysisStatus.SUSPECT,
                         warnings=(AnalysisWarning('DRIFT', 'review drift'),))
    row = project_frozen_figure(result)
    assert row['stats'] == {}
    assert row['diagnostic_statistics']['mean'] == 0.27857684323114273
    assert 'review drift' in row['warnings']


def test_snapshot_and_non_temporal_are_not_time_series():
    snapshot = rmsd_result(statistics={'value': 0.2, 'n_points': 1,
                                       'temporal_semantics': 'SNAPSHOT'})
    row = project_frozen_figure(snapshot)
    assert row['statistical_basis'] == 'snapshot'
    assert '0.2' in row['analysis']
    assert '标准差' not in row['analysis']
    non_temporal = rmsd_result(statistics={'mean': 0.2, 'n_points': 3,
                                           'temporal_semantics': 'NON_TEMPORAL'})
    row = project_frozen_figure(non_temporal)
    assert row['statistical_basis'] == 'non_temporal'
    assert '时间区间' not in row['analysis']
    assert '自相关' not in str(row)


def test_source_map_selects_matching_frozen_statistics():
    result = rmsd_result(
        statistics={'by_source': {
            'rmsd/a.xvg': {'mean': 0.1, 'n_points': 4, 'temporal_semantics': 'TIME_SERIES'},
            'rmsd/b.xvg': {'mean': 0.9, 'n_points': 4, 'temporal_semantics': 'TIME_SERIES'},
        }},
        details={'figure_analyses_by_source': {
            'rmsd/a.xvg': {'kind': 'protein_rmsd', 'figure_metadata': {'object_a': {'name': 'A'}}},
            'rmsd/b.xvg': {'kind': 'protein_rmsd', 'figure_metadata': {'object_a': {'name': 'B'}}},
        }},
    )
    assert '0.1' in project_frozen_figure(result, source='rmsd/a.xvg')['analysis']
    assert '0.9' in project_frozen_figure(result, source='rmsd/b.xvg')['analysis']
    assert project_frozen_figure(result, source='rmsd/other.xvg')['stats'] == {}


def test_result_wide_statistics_fallback_requires_one_source(tmp_path):
    details = {'figure_analyses_by_source': {
        'rmsd/a.xvg': {'kind': 'protein_rmsd'},
        'rmsd/b.xvg': {'kind': 'protein_rmsd'},
    }}
    result = rmsd_result(details=details)
    assert project_frozen_figure(result, source='rmsd/a.xvg')['stats'] == {}
    assert project_frozen_figure(result, source='rmsd/b.xvg')['stats'] == {}
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(result)
    _, rows, trace = scientific_report._snapshot_report_rows(registry.freeze(), [], tmp_path)
    assert len(rows) == 2 and len(trace) == 1
    assert all(row['stats'] == {} and '0.2786' not in row['analysis'] for row in rows)
    single = rmsd_result(details={'figure_analyses_by_source': {
        'rmsd/a.xvg': {'kind': 'protein_rmsd'},
    }})
    assert project_frozen_figure(single, source='rmsd/a.xvg')['stats']['mean'] == result.statistics['mean']


def test_outside_root_same_suffix_is_not_a_frozen_source(tmp_path):
    result = rmsd_result(statistics={'by_source': {
        'rmsd/a.xvg': {'mean': 0.1, 'temporal_semantics': 'TIME_SERIES'},
    }})
    outside = tmp_path.parent / 'elsewhere' / 'rmsd' / 'a.xvg'
    assert project_frozen_figure(result, source=str(outside))['stats'] == {}
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(result)
    figures, rows, trace = scientific_report._snapshot_report_rows(registry.freeze(), [
        {'result_key': result.key, 'source': str(outside), 'files': [str(outside.with_suffix('.png'))]},
    ], tmp_path)
    assert len(figures) == len(rows) == len(trace) == 1
    assert figures[0] == {} and rows[0]['source'] == 'rmsd/a.xvg'
    assert rows[0]['stats']['mean'] == 0.1
    contained = tmp_path / 'rmsd' / 'a.xvg'
    figures, rows, _ = scientific_report._snapshot_report_rows(registry.freeze(), [
        {'result_key': result.key, 'source': str(contained)},
    ], tmp_path)
    assert figures[0]['source'] == str(contained)
    assert rows[0]['stats']['mean'] == 0.1


def test_stale_diagnostic_stats_do_not_authorize_platform_claim():
    result = rmsd_result(details={'figure_analysis': {
        'kind': 'protein_rmsd', 'stats': {'mean': 987654},
        'stability': {'status': 'STABLE', 'interpretation': 'plateau established'},
    }})
    row = project_frozen_figure(result)
    assert row['stability'] is None
    assert 'plateau established' not in str(row)
    assert '987654' not in str(row)


def test_real_chinese_drift_is_projected_from_bound_structured_record(tmp_path, monkeypatch):
    result = rmsd_result()
    details = result.to_dict()['details']
    details['figure_analysis']['stability'] = {
        'status': '存在持续漂移', 'overall_slope': 0.0006915628026783596,
        'time_unit': 'ns',
        'interpretation': 'strong drift detected in selected interval; this is not a convergence claim',
    }
    details['figure_analyses_by_source'] = {'analysis/rmsd/receptor_backbone.xvg': details.pop('figure_analysis')}
    result = rmsd_result(details=details)
    row = project_frozen_figure(result, source='analysis/rmsd/receptor_backbone.xvg')
    assert row['stability']['status'] == '存在持续漂移'
    assert 'strong drift detected in selected interval; this is not a convergence claim' in row['analysis']
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(result)
    snapshot = registry.freeze()
    monkeypatch.setattr(scientific_report, '_write_pdf', lambda *args: None)
    report = scientific_report.generate_scientific_report(tmp_path, {}, [], {}, [], result_snapshot=snapshot)
    for name in ('markdown', 'html'):
        text = Path(report[name]).read_text(encoding='utf-8')
        assert '存在持续漂移' in text
        assert 'strong drift detected in selected interval; this is not a convergence claim' in text
    assert report['result_set_digest'] == snapshot.result_set_digest


@pytest.mark.parametrize('case', ['stale', 'other_source', 'non_temporal', 'snapshot', 'suspect', 'blocked'])
def test_real_chinese_drift_requires_bound_interpretable_temporal_statistics(case):
    result = rmsd_result()
    values = result.to_dict()
    metadata = values['details']['figure_analysis']
    metadata['stability'] = {'status': '存在持续漂移', 'interpretation': 'strong drift detected'}
    if case == 'stale':
        metadata['stats'] = {'mean': 987654}
    elif case == 'other_source':
        values['statistics'] = {'by_source': {'rmsd/a.xvg': dict(values['statistics'])}}
        values['details'] = {'figure_analyses_by_source': {'rmsd/b.xvg': metadata}}
    elif case in {'non_temporal', 'snapshot'}:
        stats = {'mean': 0.2, 'n_points': 1 if case == 'snapshot' else 3,
                 'temporal_semantics': 'TIME_SERIES' if case == 'snapshot' else 'NON_TEMPORAL'}
        values['statistics'] = stats
        metadata['stats'] = stats
    else:
        values['status'] = case.upper()
        if case == 'suspect':
            values['warnings'] = [AnalysisWarning('DRIFT', 'review drift').to_dict()]
        if case == 'blocked':
            values['failure'] = AnalysisFailure('DEPENDENCY_BLOCKED', 'dependency unavailable').to_dict()
    row = project_frozen_figure(AnalysisResult.from_dict(values), source='rmsd/a.xvg' if case == 'other_source' else None)
    assert row['stability'] is None
    assert 'strong drift detected' not in row['analysis']


@pytest.mark.parametrize('basis,count', [('TIME_SERIES', 4), ('NON_TEMPORAL', 4), ('TIME_SERIES', 1)])
def test_actual_pca_cosine_is_readable_diagnostic_without_normal_stats(tmp_path, monkeypatch, basis, count):
    validation = {'status': 'SUSPECT', 'details': {'diagnostics': {
        'PCAConfidenceAssessment': {'level': 'LOW', 'reasons': [
            'high cosine content (>=0.50) indicates diffusion-like sampling',
            'effective sample size is below 10 or unavailable']},
        'cosine_content': {'status': 'CALCULATED', 'pc1_status': 'CALCULATED',
            'pc2_status': 'CALCULATED', 'pc1': 0.8940210149275672, 'pc2': 0.13634329588397623},
    }}}
    result = rmsd_result(analysis_id='pca_projection', object_id='pc1-pc2-projection',
        status=AnalysisStatus.SUSPECT, statistics={'mean': 0.2, 'n_points': count, 'temporal_semantics': basis},
        warnings=(AnalysisWarning('PCA_LOW_CONFIDENCE', 'poor coverage'),),
        details={'scientific_validation': validation, 'figure_analysis': {'cosine_content': {'pc1': 987654}}})
    row = project_frozen_figure(result)
    assert row['stats'] == {} and row['stability'] is None
    assert '诊断' in row['caution'] and 'PC1=0.894' in row['caution'] and 'PC2=0.1363' in row['caution']
    assert '987654' not in row['caution']
    assert row['scientific_validation'] == validation
    if basis != 'TIME_SERIES' or count == 1:
        assert 'effective sample size' not in row['caution']
        assert 'ESS' not in row['caution'] and '时间区间' not in row['caution']
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(result)
    snapshot = registry.freeze()
    before = snapshot.to_dict()
    monkeypatch.setattr(scientific_report, '_write_pdf', lambda *args: None)
    report = scientific_report.generate_scientific_report(tmp_path, {}, [], {}, [], result_snapshot=snapshot)
    for name in ('markdown', 'html'):
        text = Path(report[name]).read_text(encoding='utf-8')
        assert 'PC1=0.894' in text and 'PC2=0.1363' in text
    assert snapshot.to_dict() == before


@pytest.mark.parametrize('analysis_id', ['residue_contact_matrix', 'trajectory_animation'])
def test_success_without_scalar_statistics_displays_frozen_evidence_limitation(tmp_path, monkeypatch, analysis_id):
    result = rmsd_result(analysis_id=analysis_id, statistics={}, details={})
    row = project_frozen_figure(result)
    assert row['stats'] == {} and row['stability'] is None
    assert '未记录一维统计' in row['analysis']
    assert '仅展示冻结证据' in row['meaning']
    assert '没有可用的科学结果' not in row['reason']
    assert '科学解释已抑制' not in row['meaning']
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(result)
    snapshot = registry.freeze()
    monkeypatch.setattr(scientific_report, '_write_pdf', lambda *args: None)
    report = scientific_report.generate_scientific_report(tmp_path, {}, [], {}, [], result_snapshot=snapshot)
    for name in ('markdown', 'html'):
        text = Path(report[name]).read_text(encoding='utf-8')
        assert '未记录一维统计' in text and '仅展示冻结证据' in text
    import json
    trace = json.loads(Path(report['trace']).read_text(encoding='utf-8'))['rendered_results'][0]
    assert trace['status'] == 'SUCCESS' and trace['statistics'] == {}
    assert trace['scientific_interpretation'] is True


@pytest.mark.parametrize('status', [AnalysisStatus.SUSPECT, AnalysisStatus.INVALID, AnalysisStatus.BLOCKED])
def test_empty_statistics_do_not_unsuppress_failed_or_suspect_results(status):
    failure = AnalysisFailure('NO_RESULT', 'dependency unavailable') if status is not AnalysisStatus.SUSPECT else None
    warnings = (AnalysisWarning('LOW_CONFIDENCE', 'poor coverage'),) if status is AnalysisStatus.SUSPECT else ()
    row = project_frozen_figure(rmsd_result(status=status, statistics={}, details={}, failure=failure, warnings=warnings))
    assert row['stats'] == {} and row['meaning'] == '科学解释已抑制。'
    assert '仅展示冻结证据' not in row['meaning']


def test_bad_metadata_reference_fails_closed():
    result = rmsd_result(details={'figure_analysis': {
        '$ref': '#/missing', 'source': '#/missing', 'schema_version': 1,
        'scope': 'global', 'sha256': '0' * 64,
    }})
    with pytest.raises(MetadataReferenceError):
        project_frozen_figure(result)


@pytest.mark.parametrize('with_png', [False, True])
def test_report_keeps_chinese_explanation_with_or_without_png(tmp_path, monkeypatch, with_png):
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(rmsd_result())
    registry.register(AnalysisResult(
        'hbond_count', 'ligand', 'run', 'execution', AnalysisStatus.NOT_APPLICABLE,
        details={'reason': 'No donor/acceptor was available'},
    ))
    snapshot = registry.freeze()
    source = 'rmsd/receptor.xvg'
    files = []
    if with_png:
        png = tmp_path / 'rmsd.png'
        png.write_bytes(b'png placeholder')
        files.append(str(png))
    monkeypatch.setattr(scientific_report, '_write_pdf', lambda *args: None)
    monkeypatch.setattr(scientific_report, 'read_xvg', lambda *args: pytest.fail('raw XVG read'))
    monkeypatch.setattr(scientific_report, 'analyze_figure', lambda *args: pytest.fail('raw figure analysis'))
    sidecar = tmp_path / 'old-analysis.md'
    sidecar.write_text('stale mean 987654', encoding='utf-8')
    original_read_text = Path.read_text
    def guarded_read_text(path, *args, **kwargs):
        if path == sidecar:
            pytest.fail('old sidecar read')
        return original_read_text(path, *args, **kwargs)
    def forbidden_discovery(*args, **kwargs):
        pytest.fail('directory discovery during final rendering')
    with monkeypatch.context() as guard:
        guard.setattr(Path, 'glob', forbidden_discovery)
        guard.setattr(Path, 'rglob', forbidden_discovery)
        guard.setattr(Path, 'iterdir', forbidden_discovery)
        guard.setattr(Path, 'read_text', guarded_read_text)
        report = scientific_report.generate_scientific_report(
            tmp_path, {}, [], {}, [{'result_key': 'rmsd::receptor_backbone',
                                      'source': source, 'files': files,
                                      'analysis_files': {'markdown': str(sidecar)}}],
            result_snapshot=snapshot,
        )
    markdown = Path(report['markdown']).read_text(encoding='utf-8')
    html = Path(report['html']).read_text(encoding='utf-8')
    rows = list(csv.DictReader(Path(report['figure_statistics']).open(encoding='utf-8-sig')))
    assert '均值为 0.2786' in markdown and '均值为 0.2786' in html
    assert 'No donor/acceptor was available' in markdown
    assert '987654' not in markdown + html
    assert '![结构 RMSD]' in markdown if with_png else '![结构 RMSD]' not in markdown
    assert len(rows) == 2
    by_key = {row['result_key']: row for row in rows}
    assert by_key['rmsd::receptor_backbone']['mean'] == '0.27857684323114273'
    assert by_key['hbond_count::ligand']['status'] == 'NOT_APPLICABLE'
    assert not by_key['hbond_count::ligand']['mean']


def test_multiple_source_rows_share_one_trace_entry(tmp_path, monkeypatch):
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(rmsd_result(
        statistics={'by_source': {
            'rmsd/a.xvg': {'mean': 0.1, 'n_points': 4, 'temporal_semantics': 'TIME_SERIES'},
            'rmsd/b.xvg': {'mean': 0.9, 'n_points': 4, 'temporal_semantics': 'TIME_SERIES'},
        }},
        details={'figure_analyses_by_source': {
            'rmsd/a.xvg': {'kind': 'protein_rmsd'},
            'rmsd/b.xvg': {'kind': 'protein_rmsd'},
        }},
    ))
    snapshot = registry.freeze()
    figures, analyses, trace = scientific_report._snapshot_report_rows(snapshot, [
        {'result_key': 'rmsd::receptor_backbone', 'source': 'rmsd/a.xvg'},
        {'result_key': 'rmsd::receptor_backbone', 'source': 'rmsd/b.xvg'},
        {'result_key': 'rmsd::receptor_backbone', 'source': 'rmsd/wrong.xvg'},
    ], tmp_path)
    assert len(figures) == len(analyses) == 2
    assert '0.1' in analyses[0]['analysis'] and '0.9' not in analyses[0]['analysis']
    assert '0.9' in analyses[1]['analysis'] and '0.1' not in analyses[1]['analysis']
    assert len(trace) == 1 and trace[0].statistics['by_source']['rmsd/b.xvg']['mean'] == 0.9


def test_claimed_result_key_cannot_relabel_other_source(tmp_path):
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(rmsd_result(statistics={'by_source': {
        'rmsd/a.xvg': {'mean': 0.1, 'temporal_semantics': 'TIME_SERIES'},
    }}))
    registry.register(AnalysisResult('sasa', 'receptor', 'run', 'execution',
        AnalysisStatus.SUCCESS, statistics={'by_source': {
            'sasa/b.xvg': {'mean': 0.9, 'temporal_semantics': 'TIME_SERIES'},
        }}))
    snapshot = registry.freeze()
    _, analyses, trace = scientific_report._snapshot_report_rows(snapshot, [
        {'result_key': 'rmsd::receptor_backbone', 'source': 'sasa/b.xvg'},
    ], tmp_path)
    assert len(trace) == 2
    assert all(row['source'] != 'sasa/b.xvg' or row['result_key'] == 'sasa::receptor'
               for row in analyses)
