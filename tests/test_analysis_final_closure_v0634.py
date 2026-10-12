"""Final whole-change regressions: existing references and report completeness."""

import copy
import csv
import json
from pathlib import Path

import pytest

from analysis import scientific_report
from analysis.frozen_report_projection import project_frozen_figure
from analysis.metadata_references import (compact_repeated_metadata, metadata_reference,
    resolve_metadata_references, MetadataReferenceError)
from analysis.provenance import canonical_json
from analysis.result_model import AnalysisResult, AnalysisStatus, AnalysisFailure, AnalysisWarning
from analysis.result_registry import AnalysisResultRegistry


@pytest.mark.parametrize('index_token', ['1', '01', '001', '\u0661'])
@pytest.mark.parametrize('sequence_type', [list, tuple])
@pytest.mark.parametrize('scope', ['global', 'local'])
@pytest.mark.parametrize('target_suffix', ['', '/leaf'])
def test_accepted_list_pointer_target_survives_compaction(
    index_token, sequence_type, scope, target_suffix,
):
    leaf = {'frames': list(range(5000))}
    value = {'leaf': leaf}
    items = sequence_type([
        {'metric_definitions': copy.deepcopy(value)},
        {'metric_definitions': copy.deepcopy(value)},
        {'metric_definitions': copy.deepcopy(value)},
    ])
    namespace = {'canonical_evidence': {}, 'items': items}
    pointer = ('#/items/' if scope == 'local' else '#/namespace/items/') + index_token + '/metric_definitions' + target_suffix
    target = leaf if target_suffix else value
    namespace['consumer'] = metadata_reference(pointer, target, scope=scope)
    payload = {'namespace': namespace}
    original = copy.deepcopy(payload)
    expanded_before = resolve_metadata_references(payload)
    reference_before = copy.deepcopy(namespace['consumer'])
    compacted = compact_repeated_metadata(payload)
    assert payload == original
    assert compacted['namespace']['consumer'] == reference_before
    assert canonical_json(resolve_metadata_references(compacted)) == canonical_json(expanded_before)
    assert compacted['namespace']['items'][1]['metric_definitions'] == value
    assert '$ref' in compacted['namespace']['items'][2]['metric_definitions']


@pytest.mark.parametrize('index_token', ['1', '01', '001', '\u0661'])
@pytest.mark.parametrize('sequence_type', [list, tuple])
@pytest.mark.parametrize('scope', ['global', 'local'])
def test_accepted_list_pointer_target_ancestor_survives_compaction(
    index_token, sequence_type, scope,
):
    value = {'leaf': {'frames': list(range(5000))}}
    items = sequence_type([
        {'metric_definitions': copy.deepcopy(value)} for _ in range(3)
    ])
    namespace = {'canonical_evidence': {}, 'items': items}
    pointer = ('#/items/' if scope == 'local' else '#/namespace/items/') + index_token
    namespace['consumer'] = metadata_reference(pointer, items[1], scope=scope)
    payload = {'namespace': namespace}
    original = copy.deepcopy(payload)
    expanded_before = resolve_metadata_references(payload)
    reference_before = copy.deepcopy(namespace['consumer'])
    compacted = compact_repeated_metadata(payload)
    assert payload == original
    assert compacted['namespace']['consumer'] == reference_before
    assert canonical_json(resolve_metadata_references(compacted)) == canonical_json(expanded_before)
    assert canonical_json(compacted['namespace']['items'][1]) == canonical_json(items[1])
    assert '$ref' in compacted['namespace']['items'][2]['metric_definitions']


@pytest.mark.parametrize('sequence_type', [list, tuple])
@pytest.mark.parametrize('scope', ['global', 'local'])
def test_nested_escaped_list_pointer_survives_compaction(sequence_type, scope):
    value = {'leaf': {'frames': list(range(5000))}}
    inner = sequence_type([
        {'metric_definitions': copy.deepcopy(value)} for _ in range(3)
    ])
    namespace = {'a/b~c': sequence_type([inner])}
    if scope == 'local':
        namespace['canonical_evidence'] = {}
    pointer = '#/a~1b~0c/00/01/metric_definitions'
    namespace['consumer'] = metadata_reference(pointer, value, scope=scope)
    payload = {'namespace': namespace} if scope == 'local' else namespace
    original = copy.deepcopy(payload)
    expanded_before = resolve_metadata_references(payload)
    reference_before = copy.deepcopy(namespace['consumer'])
    compacted = compact_repeated_metadata(payload)
    stored_namespace = compacted['namespace'] if scope == 'local' else compacted
    assert payload == original
    assert stored_namespace['consumer'] == reference_before
    assert canonical_json(resolve_metadata_references(compacted)) == canonical_json(expanded_before)
    assert canonical_json(stored_namespace['a/b~c'][0][1]['metric_definitions']) == canonical_json(value)
    assert '$ref' in stored_namespace['a/b~c'][0][2]['metric_definitions']


def test_numeric_mapping_keys_remain_distinct_during_compaction():
    value = {'leaf': {'frames': list(range(5000))}}
    payload = {
        '01': {'metric_definitions': copy.deepcopy(value)},
        '1': {'metric_definitions': copy.deepcopy(value)},
        'extra': {'metric_definitions': copy.deepcopy(value)},
    }
    payload['consumer'] = metadata_reference('#/01/metric_definitions', value)
    original = copy.deepcopy(payload)
    expanded_before = resolve_metadata_references(payload)
    reference_before = copy.deepcopy(payload['consumer'])
    compacted = compact_repeated_metadata(payload)
    assert payload == original
    assert compacted['consumer'] == reference_before
    assert canonical_json(resolve_metadata_references(compacted)) == canonical_json(expanded_before)
    assert canonical_json(compacted['01']) == canonical_json(payload['01'])
    assert compacted['extra']['metric_definitions']['$ref'] == '#/1/metric_definitions'


@pytest.mark.parametrize('index_token', ['1', '01', '001', '\u0661'])
@pytest.mark.parametrize('sequence_type', [list, tuple])
@pytest.mark.parametrize('scope', ['global', 'local'])
def test_numeric_mapping_then_accepted_list_pointer_survives_compaction(
    index_token, sequence_type, scope,
):
    value = {'leaf': {'frames': list(range(5000))}}
    items = sequence_type([
        {'metric_definitions': copy.deepcopy(value)} for _ in range(3)
    ])
    namespace = {'canonical_evidence': {}, '01': {'items': items}, '1': {'record': 1}}
    pointer = ('#/' if scope == 'local' else '#/namespace/') + '01/items/' + index_token + '/metric_definitions'
    namespace['consumer'] = metadata_reference(pointer, value, scope=scope)
    payload = {'namespace': namespace}
    original = copy.deepcopy(payload)
    expanded_before = resolve_metadata_references(payload)
    reference_before = copy.deepcopy(namespace['consumer'])
    compacted = compact_repeated_metadata(payload)
    assert payload == original
    assert compacted['namespace']['consumer'] == reference_before
    assert canonical_json(resolve_metadata_references(compacted)) == canonical_json(expanded_before)
    assert canonical_json(compacted['namespace']['01']['items'][1]['metric_definitions']) == canonical_json(value)
    assert compacted['namespace']['1'] == namespace['1']
    assert '$ref' in compacted['namespace']['01']['items'][2]['metric_definitions']


@pytest.mark.parametrize('target', ['#/b/metric_definitions', '#/b/metric_definitions/leaf', '#/b'])
def test_existing_target_and_affected_ancestors_descendants_are_protected(target):
    leaf = {'frames': list(range(5000))}
    value = {'leaf': leaf, 'trajectory_roles': leaf}
    payload = {'a': {'metric_definitions': value}, 'b': {'metric_definitions': value},
               'c': {'metric_definitions': value}}
    target_value = {'#/b': payload['b'], '#/b/metric_definitions': value,
                    '#/b/metric_definitions/leaf': leaf}[target]
    payload['consumer'] = metadata_reference(target, target_value)
    original = copy.deepcopy(payload)
    before = resolve_metadata_references(payload)
    stored = compact_repeated_metadata(payload)
    assert canonical_json(resolve_metadata_references(stored)) == canonical_json(before)
    assert payload == original
    assert stored['b'] == payload['b']
    assert '$ref' in stored['c']['metric_definitions']  # unrelated safe duplicates still compact


@pytest.mark.parametrize('different,self_contained', [(False, False), (True, False), (False, True)])
def test_candidates_keep_their_local_evidence(different, self_contained):
    roots = []
    for index in range(2):
        evidence = {'value': index if different else 7}
        candidate = {'frames': list(range(5000)),
                     'selection': metadata_reference('#/canonical_evidence/value', evidence['value'], scope='local')}
        namespace = candidate if self_contained else {'metric_definitions': candidate}
        namespace['canonical_evidence'] = evidence
        roots.append({'metric_definitions': candidate} if self_contained else namespace)
    payload = {'one': roots[0], 'two': roots[1]}
    original = copy.deepcopy(payload)
    before = resolve_metadata_references(payload)
    assert resolve_metadata_references(compact_repeated_metadata(payload)) == before
    assert payload == original


def test_nested_local_global_references_keep_global_root():
    global_value = {'record': 123}
    nested = {'global': metadata_reference('#/global_evidence', global_value)}
    namespace = {'canonical_evidence': {'value': nested},
                 'metric_definitions': {'frames': list(range(5000)),
                    'selection': metadata_reference('#/canonical_evidence/value', nested, scope='local')}}
    payload = {'global_evidence': global_value, 'one': namespace, 'two': copy.deepcopy(namespace)}
    expected = {'global': global_value}
    assert resolve_metadata_references(payload)['one']['metric_definitions']['selection'] == expected
    assert resolve_metadata_references(compact_repeated_metadata(payload)) == resolve_metadata_references(payload)


def test_compactor_validates_existing_reference_before_rewrite():
    payload = {'metric_definitions': {'frames': list(range(5000))},
               'bad': metadata_reference('#/missing', {})}
    with pytest.raises(MetadataReferenceError):
        compact_repeated_metadata(payload)


def test_global_target_keeps_implicit_self_contained_local_namespace():
    namespace = {'value': 7, 'selection': metadata_reference('#/value', 7, scope='local')}
    reference = metadata_reference('#/owner', namespace)
    assert resolve_metadata_references(reference, {'owner': namespace}) == {'value': 7, 'selection': 7}


def _snapshot(*results):
    registry = AnalysisResultRegistry('run', 'execution')
    for result in results:
        registry.register(result)
    return registry.freeze()


@pytest.mark.parametrize('duplicates', [1, 2])
def test_partial_plot_list_keeps_all_sources_in_actual_exports(tmp_path, monkeypatch, duplicates):
    result = AnalysisResult('rmsd', 'receptor', 'run', 'execution', AnalysisStatus.SUCCESS,
        statistics={'by_source': {source: {'mean': value, 'n_points': 4, 'temporal_semantics': 'TIME_SERIES'}
            for source, value in [('rmsd/a.xvg', .1), ('rmsd/b.xvg', .9)]}},
        details={'figure_analyses_by_source': {source: {'kind': 'rmsd', 'figure_metadata': {'object_a': {'name': source}}}
            for source in ['rmsd/a.xvg', 'rmsd/b.xvg']}})
    snapshot = _snapshot(result)
    before = snapshot.to_dict()
    records = [{'result_key': result.key, 'source': 'rmsd/a.xvg'} for _ in range(duplicates)]
    figures, rows, trace = scientific_report._snapshot_report_rows(snapshot, records, tmp_path)
    assert [row['source'] for row in rows] == ['rmsd/a.xvg'] * duplicates + ['rmsd/b.xvg']
    assert figures[-1] == {} and len(trace) == 1
    visible = []
    from matplotlib.axes import Axes
    original = Axes.text
    def capture(self, x, y, value, *args, **kwargs):
        visible.append(str(value))
        return original(self, x, y, value, *args, **kwargs)
    monkeypatch.setattr(Axes, 'text', capture)
    monkeypatch.setattr(scientific_report, 'read_xvg', lambda *args: pytest.fail('raw XVG read'))
    monkeypatch.setattr(scientific_report, 'analyze_figure', lambda *args: pytest.fail('raw analysis'))
    report = scientific_report.generate_scientific_report(tmp_path, {}, [], {}, records, result_snapshot=snapshot)
    for name in ('markdown', 'html'):
        text = Path(report[name]).read_text(encoding='utf-8')
        assert '均值为 0.1' in text and '均值为 0.9' in text
        assert 'rmsd/b.xvg' in text
    with Path(report['figure_statistics']).open(encoding='utf-8-sig', newline='') as handle:
        csv_rows = list(csv.DictReader(handle))
    assert len(csv_rows) == duplicates + 1 and csv_rows[-1]['mean'] == '0.9'
    assert report['pdf'] and 'rmsd/b.xvg' in '\n'.join(visible)
    assert '均值为 0.9' in '\n'.join(visible)
    assert len(json.loads(Path(report['trace']).read_text())['rendered_results']) == 1
    assert snapshot.to_dict() == before


@pytest.mark.parametrize('frame_field', ['frame_index', 'frame'])
def test_sasa_validation_is_readable_and_full_record_accessible(tmp_path, monkeypatch, frame_field):
    validation = {'status': 'INVALID', 'code': 'SASA_FINAL_GEOMETRY_FAILED',
        'message': 'final component translation is inconsistent',
        'details': {frame_field: 559, 'component_id': 'Ligand_L01', 'check': 'translation',
                    'large_record': list(range(1000))},
        'membership_validation': {'status': 'INVALID', 'missing_atoms': [4]},
        'geometry_validation': {'status': 'INVALID', 'details': {frame_field: 559, 'component_id': 'Ligand_L01'}}}
    result = AnalysisResult('sasa', 'complex', 'run', 'execution', AnalysisStatus.INVALID,
        failure=AnalysisFailure(validation['code'], validation['message']), details={'scientific_validation': validation})
    snapshot = _snapshot(result)
    before = snapshot.to_dict()
    visible = []
    from matplotlib.axes import Axes
    original = Axes.text
    def capture(self, x, y, value, *args, **kwargs):
        visible.append(str(value))
        return original(self, x, y, value, *args, **kwargs)
    monkeypatch.setattr(Axes, 'text', capture)
    report = scientific_report.generate_scientific_report(tmp_path, {}, [], {}, [], result_snapshot=snapshot)
    row = report['figure_analyses'][0]
    assert row['stats'] == {} and row['meaning'] == '科学解释已抑制。'
    assert len(row['validation_diagnostic']) < 1600
    for text in [Path(report[key]).read_text(encoding='utf-8') for key in ('markdown', 'html')] + ['\n'.join(visible)]:
        assert '559' in text and 'Ligand_L01' in text and 'translation' in text
        assert 'report_manifest.json' in text and 'scientific_validation' in text
    manifest = json.loads(Path(report['manifest']).read_text(encoding='utf-8'))
    assert manifest['figure_analyses'][0]['scientific_validation'] == validation
    assert snapshot.to_dict() == before


@pytest.mark.parametrize('physical_unit,analysis_id', [('nm', 'hbond_distance'), ('degrees', 'hbond_angle')])
@pytest.mark.parametrize('status', [AnalysisStatus.SUCCESS, AnalysisStatus.SUSPECT])
def test_actual_histogram_bin_heights_do_not_become_physical_or_frame_means(physical_unit, analysis_id, status):
    stats = {'mean': 2.8571420917142847, 'std': 4.2, 'min': 0., 'max': 21.66,
             'n_points': 7, 'temporal_semantics': 'NON_TEMPORAL'}
    result = AnalysisResult(analysis_id, 'receptor-Ligand_L01', 'run', 'execution', status,
        statistics=stats, warnings=(AnalysisWarning('HBOND_BACKEND_SEMANTICS_WARNING', 'legacy fallback'),) if status is AnalysisStatus.SUSPECT else (),
        details={'figure_analysis': {'kind': 'hbond', 'statistical_basis': 'histogram_bins', 'stats': stats,
            'figure_metadata': {'units': {'x': physical_unit, 'y': physical_unit}, 'y_label': '未记录'}}})
    row = project_frozen_figure(result)
    prose = '\n'.join(str(row[key]) for key in ('analysis', 'meaning', 'related', 'caution', 'reason', 'warnings'))
    assert '箱高度' in row['analysis'] and '2.857' in row['analysis']
    assert '纵轴单位' in prose
    assert physical_unit not in prose and '总体均值' not in prose and '逐帧' not in prose
    assert row['stats'] == (stats if status is AnalysisStatus.SUCCESS else {})
    assert result.to_dict()['details']['figure_analysis']['figure_metadata']['units']['y'] == physical_unit


def test_verified_histogram_ordinate_unit_is_used():
    result = AnalysisResult('hbond_distance', 'ligand', 'run', 'execution', AnalysisStatus.SUCCESS,
        statistics={'mean': .25, 'n_points': 4, 'temporal_semantics': 'NON_TEMPORAL'},
        details={'figure_analysis': {'kind': 'hbond', 'statistical_basis': 'histogram_bins',
            'figure_metadata': {'units': {'x': 'nm', 'y': 'count'}, 'y_label': 'count'}}})
    row = project_frozen_figure(result)
    assert '箱高度' in row['analysis'] and '0.25 count' in row['analysis']
    assert '氢键计数取决于' not in row['meaning']


def test_actual_histogram_prose_and_units_across_exports(tmp_path, monkeypatch):
    results = []
    for aid, unit in [('hbond_distance', 'nm'), ('hbond_angle', 'degrees')]:
        for status in (AnalysisStatus.SUCCESS, AnalysisStatus.SUSPECT):
            stats = {'mean': 2.8571420917142847, 'max': 21.66, 'n_points': 7,
                     'temporal_semantics': 'NON_TEMPORAL'}
            results.append(AnalysisResult(aid, status.value, 'run', 'execution', status,
                statistics=stats, warnings=(AnalysisWarning('SEMANTICS', 'legacy fallback'),) if status is AnalysisStatus.SUSPECT else (),
                details={'figure_analysis': {'kind': 'hbond', 'statistical_basis': 'histogram_bins',
                    'figure_metadata': {'units': {'x': unit, 'y': unit}, 'y_label': '未记录'}}}))
    frozen = _snapshot(*results)
    before = frozen.to_dict()
    visible = []
    from matplotlib.axes import Axes
    original = Axes.text
    def capture(self, x, y, value, *args, **kwargs):
        visible.append(str(value))
        return original(self, x, y, value, *args, **kwargs)
    monkeypatch.setattr(Axes, 'text', capture)
    monkeypatch.setattr(scientific_report, 'read_xvg', lambda *args: pytest.fail('raw XVG read'))
    report = scientific_report.generate_scientific_report(tmp_path, {}, [], {}, [], result_snapshot=frozen)
    for text in [Path(report[key]).read_text(encoding='utf-8') for key in ('markdown', 'html')] + ['\n'.join(visible)]:
        assert '箱高度均值为 2.857' in text and '纵轴单位' in text
        assert '2.857 nm' not in text and '2.857 degrees' not in text
        assert '21.66 nm' not in text and '21.66 degrees' not in text
        assert '氢键计数取决于' not in text
    with Path(report['figure_statistics']).open(encoding='utf-8-sig', newline='') as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 4 and all(row['y_unit'] == '' for row in rows)
    assert {row['x_unit'] for row in rows} == {'nm', 'degrees'}
    assert frozen.to_dict() == before
