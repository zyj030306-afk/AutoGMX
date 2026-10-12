"""Lossless failure evidence and unknown-safe scientific preflight."""

from types import SimpleNamespace

import pytest

from analysis import standard as module
from analysis.artifact_manifest import ArtifactManifestWriter
from analysis.frozen_report_projection import project_frozen_figure
from analysis.legacy_result_adapter import adapt_current_analysis
from analysis.provenance import build_run_provenance
from analysis.result_model import AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning
from analysis.scientific_validation import ScientificValidationResult
from test_analysis_standard_v0524 import _HbondRunner
from test_analysis_upgrade_v0532 import RecordingRunner, _files, _options


VALIDATION = {'status': 'INVALID', 'code': 'SASA_FINAL_GEOMETRY_FAILED',
              'message': 'final component translation is inconsistent',
              'details': {'frame_index': 559, 'component_id': 'Ligand_L01'}}


def freeze_standard(root, tpr, xtc, data):
    provenance = build_run_provenance(
        root=root, project_id='diagnostics', workflow_version='0.6.34',
        analysis_version='0.6.34', tpr=tpr, source_trajectory=xtc,
        analysis_trajectory=xtc, system_atom_count=4, object_registry={},
        execution_id='diagnostic-test',
    )
    return adapt_current_analysis(root, standard=data, provenance=provenance,
        artifacts=ArtifactManifestWriter(root, provenance)).freeze()


def test_actual_invalid_sasa_preserves_geometry_message_and_details(tmp_path, monkeypatch):
    tpr, xtc, edr, index = _files(tmp_path)
    original = module.validate_scientific_evidence
    def validate(kind, evidence, **kwargs):
        if kind == 'sasa_geometry':
            return ScientificValidationResult(**VALIDATION)
        return original(kind, evidence, **kwargs)
    monkeypatch.setattr(module, 'validate_scientific_evidence', validate)
    data = module.run_standard_analyses('gmx', tpr, xtc, edr, index,
        tmp_path / 'analysis', {'Protein': 1, 'Ligand_L01': 7},
        {**_options(sasa=True), 'sasa_spatial_definition': {'status': 'INVALID'},
         'geometry_analysis_trajectory': str(tmp_path / 'md_center.xtc')}, RecordingRunner())
    outcome = next(item for item in data['analysis_outcomes']
                   if item['analysis'] == 'sasa' and item['target'] == 'molecular_complex')
    assert outcome['status'] == 'invalid'
    assert outcome['scientific_validation']['details'] == VALIDATION['details']
    result = next(item for item in freeze_standard(tmp_path, tpr, xtc, data).results
                  if item.analysis_id == 'sasa' and item.object_id == 'molecular_complex')
    assert result.status is AnalysisStatus.INVALID
    assert result.failure.reason_code == VALIDATION['code']
    assert result.failure.message == VALIDATION['message']
    assert result.details['scientific_validation']['details'] == VALIDATION['details']
    assert result.details['reason'] == VALIDATION['code']


@pytest.mark.parametrize('geometry_invalid', [False, True])
def test_sasa_original_membership_and_geometry_survive_reduction(tmp_path, monkeypatch, geometry_invalid):
    tpr, xtc, edr, index = _files(tmp_path)
    membership = {'status': 'INVALID', 'code': 'SASA_OUTPUT_NOT_SUBSET_OF_SURFACE',
                  'output_group': 'SASA_Surface', 'output_atom_indices': [1, 4], 'missing_atoms': [4]}
    geometry = VALIDATION if geometry_invalid else {
        'status': 'SUCCESS', 'code': 'VALIDATION_PASS', 'message': 'geometry valid',
        'details': {'frame_count': 4, 'component_id': 'Ligand_L01'}}
    original = module.validate_scientific_evidence
    monkeypatch.setattr(module, 'validate_sasa_output_subset', lambda *_: dict(membership))
    def validate(kind, evidence, **kwargs):
        if kind == 'sasa_geometry':
            return ScientificValidationResult(**geometry)
        return original(kind, evidence, **kwargs)
    monkeypatch.setattr(module, 'validate_scientific_evidence', validate)
    data = module.run_standard_analyses('gmx', tpr, xtc, edr, index,
        tmp_path / 'analysis', {'Protein': 1, 'Ligand_L01': 7},
        {**_options(sasa=True), 'sasa_spatial_definition': {'status': 'VALID'},
         'sasa_analysis_trajectory': str(xtc),
         'geometry_analysis_trajectory': str(tmp_path / 'md_center.xtc')}, RecordingRunner())
    outcome = next(item for item in data['analysis_outcomes']
                   if item['analysis'] == 'sasa' and item['target'] == 'molecular_complex')
    validation = outcome['scientific_validation']
    assert outcome['status'] == 'invalid'
    assert validation['membership_validation'] == membership
    assert validation['geometry_validation']['details'] == geometry['details']
    assert validation['code'] == (geometry['code'] if geometry_invalid else membership['code'])
    result = next(item for item in freeze_standard(tmp_path, tpr, xtc, data).results
                  if item.analysis_id == 'sasa' and item.object_id == 'molecular_complex')
    assert result.status is AnalysisStatus.INVALID
    assert result.to_dict()['details']['scientific_validation']['membership_validation']['missing_atoms'] == [4]
    assert result.details['scientific_validation']['geometry_validation']['details'] == geometry['details']


@pytest.mark.parametrize('status', ['INVALID', 'SUSPECT'])
def test_sasa_adapter_revalidation_keeps_all_original_checks(tmp_path, monkeypatch, status):
    from analysis import legacy_result_adapter as adapter
    tpr, xtc, _, _ = _files(tmp_path)
    path = tmp_path / 'sasa.xvg'
    path.write_text('@ xaxis label "Time (ps)"\n@ yaxis label "SASA (nm^2)"\n0 1\n1 2\n', encoding='utf-8')
    checks = {'membership_validation': {'status': 'VALID', 'output_atom_indices': [1, 2], 'missing_atoms': []},
              'geometry_validation': {'status': 'SUCCESS', 'details': {'frame_index': 559, 'component_id': 'Ligand_L01'}},
              'component_whole_validation': {'status': 'SUCCESS', 'details': {'frame_count': 4}}}
    validation = {'status': 'SUCCESS', 'code': 'VALIDATION_PASS', 'message': 'original checks valid', **checks}
    outcome_id = 'sasa:complex'
    data = {'analysis_outcomes': [{'id': outcome_id, 'analysis': 'sasa', 'target': 'complex',
                                  'status': 'produced', 'outputs': [str(path)], 'scientific_validation': validation}],
            'provenance': {str(path): {'analysis': 'sasa', 'status': 'produced', 'outcome_id': outcome_id,
                                      'output': str(path), 'scientific_validation': validation}}}
    monkeypatch.setattr(adapter, 'validate_scientific_evidence', lambda *_args, **_kwargs:
        ScientificValidationResult(status, 'ADAPTER_RECHECK', 'adapter checks recorded'))
    result = freeze_standard(tmp_path, tpr, xtc, data).results[0]
    frozen = result.to_dict()['details']['scientific_validation']
    assert result.status.value == status and frozen['code'] == 'ADAPTER_RECHECK'
    for field, record in checks.items():
        assert frozen[field] == record


@pytest.mark.parametrize('case', ['parse-failure', 'unavailable', 'missing-group',
                                 'out-of-range', 'carbon-hydrogen', 'candidates'])
def test_hbond_dispatch_requires_explicit_element_evidence(tmp_path, monkeypatch, case):
    from MDAnalysis.topology.TPRParser import TPRParser
    tpr, xtc, edr, index = _files(tmp_path)
    elements = None if case == 'unavailable' else SimpleNamespace(values=['C', 'H', 'N', 'O'])
    def parse(_self):
        if case == 'parse-failure':
            raise ValueError('TPR parser mismatch')
        return SimpleNamespace(n_atoms=4, elements=elements)
    monkeypatch.setattr(TPRParser, 'parse', parse)
    members = '5' if case == 'out-of-range' else '3' if case == 'candidates' else '1 2'
    index.write_text('[ Protein ]\n1\n' + ('' if case == 'missing-group'
        else f'[ Ligand_L01 ]\n{members}\n'), encoding='ascii')
    runner = _HbondRunner('Selection has no donors AND has no acceptors!')
    data = module.run_standard_analyses('gmx', tpr, xtc, edr, index,
        tmp_path / 'analysis', {'Protein': 1, 'Ligand_L01': 2},
        {**_options(hbond=True), 'geometry_analysis_trajectory': str(tmp_path / 'md_center.xtc')}, runner)
    outcome = next(item for item in data['analysis_outcomes'] if item['analysis'] == 'hbond')
    calls = [call[1] for call in runner.calls if call[1].startswith('hbond')]
    parameters = outcome['provenance']['parameters']
    if case == 'carbon-hydrogen':
        assert calls == []
        assert outcome['status'] == 'not-applicable'
        assert parameters['element_preflight'] == 'no-candidates'
    else:
        assert calls == ['hbond', 'hbond-legacy']
        assert outcome['status'] == 'produced'
        assert parameters['element_preflight'] == ('candidates' if case == 'candidates' else 'unknown-elements')
        assert parameters['initial_backend'] == 'modern-selection'
        assert parameters['fallback_backend'] == 'hbond-legacy'
        assert parameters['semantic_fallback'] is True
        result = next(item for item in freeze_standard(tmp_path, tpr, xtc, data).results
                      if item.analysis_id == 'hbond_count')
        assert result.status is (AnalysisStatus.INVALID if case == 'missing-group' else AnalysisStatus.SUSPECT)
        if case == 'missing-group':
            assert result.failure.reason_code == 'SELECTION_IDENTITY_MISMATCH'
            frozen_parameters = result.details['provenance']['parameters']
            assert frozen_parameters['element_preflight'] == 'unknown-elements'
            assert frozen_parameters['initial_backend'] == 'modern-selection'
            assert frozen_parameters['fallback_backend'] == 'hbond-legacy'
            identity_validation = result.details['selection_identity_validation']
            assert identity_validation['code'] == 'SELECTION_IDENTITY_MISMATCH'
            assert identity_validation['details']['identity']['status'] != 'VALID'
        assert result.details['scientific_validation']['code'] == 'HBOND_BACKEND_SEMANTICS_WARNING'


def test_unknown_hbond_without_fallback_fails_instead_of_non_applicability(tmp_path, monkeypatch):
    tpr, xtc, edr, index = _files(tmp_path)
    monkeypatch.setattr(module, '_hbond_element_status', lambda *_: {})
    runner = _HbondRunner('Selection has no donors AND has no acceptors!')
    options = {**_options(hbond=True), 'geometry_analysis_trajectory': str(tmp_path / 'md_center.xtc'),
               'gromacs_analysis_features': {'hbond_backend': 'modern-selection',
                                             'hbond_legacy_available': False}}
    data = module.run_standard_analyses('gmx', tpr, xtc, edr, index,
        tmp_path / 'analysis', {'Protein': 1, 'Ligand_L01': 7}, options, runner)
    outcome = next(item for item in data['analysis_outcomes'] if item['analysis'] == 'hbond')
    assert outcome['status'] == 'failed'
    assert outcome['provenance']['parameters']['element_preflight'] == 'unknown-elements'


def test_pca_nested_sampling_diagnostics_remain_diagnostic_and_fel_blocked(tmp_path, monkeypatch):
    diagnostics = {'PCAConfidenceAssessment': {'level': 'LOW', 'reasons': ['poor coverage']},
        'sampling_diagnostics': {'minimum_effective_sample_size': 4.25,
                                 'pc1_effective_sample_size': 4.25,
                                 'pc2_effective_sample_size': 8.5}}
    result = AnalysisResult('pca_projection', 'receptor', 'run', 'execution', AnalysisStatus.SUSPECT,
        statistics={'mean': 0.1, 'n_points': 100, 'temporal_semantics': 'NON_TEMPORAL'},
        warnings=(AnalysisWarning('PCA_LOW_CONFIDENCE', 'PCA convergence diagnostics indicate low confidence'),),
        details={'scientific_validation': {'status': 'SUSPECT', 'code': 'PCA_LOW_CONFIDENCE',
            'message': 'PCA convergence diagnostics indicate low confidence',
            'details': {'diagnostics': diagnostics}}})
    row = project_frozen_figure(result)
    assert row['stats'] == {}
    assert row['scientific_validation']['details']['diagnostics'] == diagnostics
    assert 'LOW' in row['caution'] and 'poor coverage' in row['caution']
    assert '4.25' not in row['analysis']  # ESS is not an observation on this non-time axis.
    fel = AnalysisResult('free_energy_landscape', 'receptor', 'run', 'execution', AnalysisStatus.BLOCKED,
        dependencies=(result.key,), failure=AnalysisFailure('UPSTREAM_SUSPECT', 'PCA_LOW_CONFIDENCE', result.key))
    assert project_frozen_figure(fel)['stats'] == {}
    assert 'PCA_LOW_CONFIDENCE' in project_frozen_figure(fel)['reason']
    from analysis import scientific_report
    from analysis.result_registry import AnalysisResultRegistry
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(result)
    registry.register(fel)
    snapshot = registry.freeze()
    before = snapshot.to_dict()
    monkeypatch.setattr(scientific_report, '_write_pdf', lambda *_args: None)
    report = scientific_report.generate_scientific_report(
        tmp_path, {}, [], {}, [], result_snapshot=snapshot)
    from pathlib import Path
    text = Path(report['markdown']).read_text(encoding='utf-8')
    assert 'LOW' in text and 'poor coverage' in text and 'BLOCKED' in text
    pca_row = next(row for row in report['figure_analyses'] if row['result_key'] == result.key)
    assert pca_row['scientific_validation']['details']['diagnostics'] == diagnostics
    assert pca_row['stats'] == {}
    assert snapshot.to_dict() == before


@pytest.mark.parametrize('statistics', [
    {'mean': 0.1, 'n_points': 100, 'temporal_semantics': 'NON_TEMPORAL'},
    {'value': 0.1, 'n_points': 1, 'temporal_semantics': 'SNAPSHOT'},
    {'mean': 0.1, 'n_points': 1, 'temporal_semantics': 'TIME_SERIES'},
    {'mean': 0.1, 'n_frames': 1, 'temporal_semantics': 'TIME_SERIES'},
])
def test_pca_raw_temporal_reasons_are_evidence_not_non_time_prose(tmp_path, monkeypatch, statistics):
    from pathlib import Path
    from analysis import scientific_report
    from analysis.result_registry import AnalysisResultRegistry

    raw_reasons = ['effective sample size is below 10 or unavailable',
                   'minimum effective sample size is below 50', 'poor coverage']
    snapshot = statistics.get('n_points') == 1 or statistics.get('n_frames') == 1
    if snapshot:
        raw_reasons += ['standard deviation is 0.29', 'drift detected', 'convergence established']
    diagnostics = {'PCAConfidenceAssessment': {'level': 'LOW', 'reasons': raw_reasons},
                   'sampling_diagnostics': {'minimum_effective_sample_size': 4.25}}
    validation = {'status': 'SUSPECT', 'code': 'PCA_LOW_CONFIDENCE',
                  'message': 'PCA convergence diagnostics indicate low confidence',
                  'details': {'diagnostics': diagnostics}}
    result = AnalysisResult('pca_projection', 'receptor', 'run', 'execution', AnalysisStatus.SUSPECT,
        statistics=statistics, details={'scientific_validation': validation},
        warnings=(AnalysisWarning('PCA_LOW_CONFIDENCE', validation['message']),))
    registry = AnalysisResultRegistry('run', 'execution')
    registry.register(result)
    frozen = registry.freeze()
    before = frozen.to_dict()
    row = project_frozen_figure(result)
    prose_fields = ('title', 'caption', 'analysis', 'meaning', 'related', 'caution', 'reason', 'warnings')
    for field in prose_fields:
        assert 'effective sample size' not in row[field].lower(), (field, row[field])
        assert '4.25' not in row[field], (field, row[field])
        if snapshot:
            for forbidden in ('standard deviation is 0.29', 'drift detected', 'convergence established',
                              'PCA convergence diagnostics indicate low confidence'):
                assert forbidden not in row[field], (field, row[field])
    assert 'LOW' in row['caution'] and 'poor coverage' in row['caution']
    assert row['scientific_validation'] == validation
    assert row['stats'] == {} and row['stability'] is None
    monkeypatch.setattr(scientific_report, '_write_pdf', lambda *_args: None)
    report = scientific_report.generate_scientific_report(tmp_path, {}, [], {}, [], result_snapshot=frozen)
    for artifact in ('markdown', 'html'):
        rendered = Path(report[artifact]).read_text(encoding='utf-8')
        assert 'effective sample size' not in rendered.lower()
        assert '4.25' not in rendered
        if snapshot:
            assert 'standard deviation is 0.29' not in rendered
            assert 'drift detected' not in rendered and 'convergence established' not in rendered
            assert 'PCA convergence diagnostics indicate low confidence' not in rendered
    assert frozen.to_dict() == before


@pytest.mark.parametrize('preflight', [{}, {'Ligand_L01': 'candidates'}])
def test_no_donors_in_both_backends_remains_failure_with_frozen_evidence(tmp_path, monkeypatch, preflight):
    tpr, xtc, edr, index = _files(tmp_path)
    monkeypatch.setattr(module, '_hbond_element_status', lambda *_: preflight)
    class BothFail(_HbondRunner):
        def run(self, command, **kwargs):
            if command[1] == 'hbond-legacy':
                self.calls.append([str(item) for item in command])
                return SimpleNamespace(returncode=1, stdout='', stderr=self.new_error)
            return super().run(command, **kwargs)
    runner = BothFail('Selection has no donors AND has no acceptors!')
    data = module.run_standard_analyses('gmx', tpr, xtc, edr, index,
        tmp_path / 'analysis', {'Protein': 1, 'Ligand_L01': 7},
        {**_options(hbond=True), 'geometry_analysis_trajectory': str(tmp_path / 'md_center.xtc')}, runner)
    outcome = next(item for item in data['analysis_outcomes'] if item['analysis'] == 'hbond')
    assert outcome['status'] == 'failed'
    result = next(item for item in freeze_standard(tmp_path, tpr, xtc, data).results
                  if item.analysis_id == 'hbond_count')
    assert result.status is AnalysisStatus.FAILED
    params = result.details['provenance']['parameters']
    assert params['fallback_result'] == 'failed'
    assert params['initial_backend'] == 'modern-selection'
    assert params['fallback_backend'] == 'hbond-legacy'
    assert 'no detectable hydrogen-bond donor or acceptor' in params['fallback_failure_reason']
