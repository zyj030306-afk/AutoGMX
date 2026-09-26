"""Boundary adapter regression tests: recorded outcomes, never file existence."""

import json
from pathlib import Path

import pytest

from analysis.artifact_manifest import ArtifactManifestWriter
from analysis.legacy_result_adapter import (
    adapt_current_analysis, canonical_analysis_id, load_snapshot_or_legacy,
    outcome_was_produced, resolve_com_source,
)
from analysis.provenance import build_run_provenance, digest_json, hash_file_sha256
from analysis.result_model import AnalysisStatus
from analysis.result_registry import write_frozen_registry


@pytest.fixture
def run(tmp_path):
    for name in ('input.tpr', 'source.xtc', 'analysis.xtc'):
        (tmp_path / name).write_bytes(name.encode())
    return build_run_provenance(
        root=tmp_path, project_id='adapter', workflow_version='0.6.14',
        analysis_version='0.6.14', tpr=Path('input.tpr'),
        source_trajectory=Path('source.xtc'), analysis_trajectory=Path('analysis.xtc'),
        system_atom_count=10, object_registry={}, execution_id='adapter-test',
    )


def output(root, name='rmsd/receptor.xvg', values='0 0.1\n1 0.2\n'):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('@ xaxis label "Time (ps)"\n@ yaxis label "RMSD (nm)"\n' + values)
    return path


def standard(path, analysis='rmsd', target='receptor', status='produced'):
    outcome_id = f'{analysis}:{target}'
    trace = dict(analysis=analysis, outcome_id=outcome_id, status=status,
                 output=str(path), metric='test metric', unit='nm', selection={'measure': target})
    return {'analysis_outcomes': [dict(id=outcome_id, analysis=analysis, target=target,
                                     status=status, outputs=[str(path)])],
            'provenance': {str(path): trace}}


def adapt(root, run, data, **kwargs):
    return adapt_current_analysis(root, standard=data, provenance=run,
                                  artifacts=ArtifactManifestWriter(root, run), **kwargs)


@pytest.mark.parametrize('raw, expected', [
    ('produced', 'SUCCESS'), ('not-applicable', 'NOT_APPLICABLE'),
    ('failed', 'FAILED'), ('upstream-missing', 'BLOCKED'), ('unknown', 'INVALID'),
])
def test_outcome_status_mapping(tmp_path, run, raw, expected):
    path = output(tmp_path)
    draft = adapt(tmp_path, run, standard(path, status=raw))
    result = draft.freeze().results[0]
    assert result.status is AnalysisStatus(expected)
    if raw != 'produced':
        assert not result.statistics and not result.artifacts


def test_scientific_invalid_outcome_preserves_v10_reason_code(tmp_path, run):
    data = standard(output(tmp_path), status="invalid")
    data["analysis_outcomes"][0]["scientific_validation"] = {
        "status": "INVALID", "code": "SASA_SURFACE_PBC_SPLIT",
        "message": "surface crosses periodic images",
    }
    result = adapt(tmp_path, run, data).freeze().results[0]
    assert result.status is AnalysisStatus.INVALID
    assert result.failure.reason_code == "SASA_SURFACE_PBC_SPLIT"


def test_global_invalid_validation_dominates_local_suspect(tmp_path, run):
    path = output(tmp_path)
    data = standard(path)
    data["provenance"][str(path)]["reference_mode"] = "first_analyzed_frame"
    data["trajectory_validation"] = {
        "status": "INVALID", "code": "TRAJECTORY_INVALID",
        "message": "Trajectory evidence failed",
    }

    result = adapt(tmp_path, run, data).freeze().results[0]

    assert result.status is AnalysisStatus.INVALID
    assert result.failure.reason_code == "GLOBAL_SCIENTIFIC_VALIDATION_FAILED"


@pytest.mark.parametrize('analysis,target,path,expected', [
    ('hbond', 'receptor-ligand', 'receptor_ligand_count.xvg', 'hbond_count'),
    ('hbond', 'receptor-ligand', 'receptor_ligand_distance_distribution.xvg', 'hbond_distance'),
    ('contacts', 'receptor-ligand', 'receptor_ligand_minimum_distance.xvg', 'contacts_minimum_distance'),
    ('contacts', 'receptor-ligand', 'receptor_ligand_contact_count.xvg', 'contacts_contact_count'),
    ('distance', 'receptor-ligand', 'receptor_ligand_com.xvg', 'distance_com'),
    ('pca', 'pc1-pc2-projection', None, 'pca_projection'),
])
def test_canonical_ids(analysis, target, path, expected):
    assert canonical_analysis_id(analysis, target, path, {}) == expected


def test_outcome_produced_is_exact_and_conflicts_fail_closed():
    items = [{'analysis': 'pca', 'target': 'pc1-pc2-projection', 'status': 'produced'}]
    assert outcome_was_produced(items, 'pca', 'pc1-pc2-projection')
    assert not outcome_was_produced(items, 'pca', 'covariance-basis')
    assert not outcome_was_produced(items + [dict(items[0], status='failed')], 'pca', 'pc1-pc2-projection')


@pytest.mark.parametrize('damage,code', [
    ('missing', 'DECLARED_ARTIFACT_MISSING'), ('no-trace', 'OUTPUT_PROVENANCE_MISSING'),
    ('wrong-output', 'OUTPUT_PROVENANCE_MISMATCH'), ('wrong-outcome', 'OUTPUT_PROVENANCE_MISMATCH'),
    ('wrong-run', 'OUTPUT_PROVENANCE_MISMATCH'),
])
def test_produced_requires_artifact_and_matching_trace(tmp_path, run, damage, code):
    path = output(tmp_path)
    data = standard(path)
    if damage == 'missing':
        path.unlink()
    elif damage == 'no-trace':
        data['provenance'] = {}
    else:
        field = {'wrong-output': 'output', 'wrong-outcome': 'outcome_id', 'wrong-run': 'run_id'}[damage]
        data['provenance'][str(path)][field] = 'wrong'
    result = adapt(tmp_path, run, data).freeze().results[0]
    assert result.status is AnalysisStatus.INVALID
    assert result.failure.reason_code == code
    assert not result.statistics and not result.artifacts


def test_each_output_registered_and_numeric_source_parsed_once(tmp_path, run, monkeypatch):
    import analysis.scientific_report as reports
    path = output(tmp_path)
    calls = []
    original = reports.read_xvg
    def counted(source):
        calls.append(source)
        return original(source)
    monkeypatch.setattr(reports, 'read_xvg', counted)
    figures = [{'source': str(path), 'kind': 'timeseries'}, {'source': str(path), 'kind': 'distribution'}]
    draft = adapt(tmp_path, run, standard(path), figure_records=figures)
    result = draft.freeze().results[0]
    assert len(calls) == 1
    assert result.statistics['max'] == 0.2
    assert len(result.artifacts) == 1
    assert result.details['figure_analysis']['stats']['max'] == 0.2
    assert draft.result_keys_by_source[str(path)] == result.key
    manifest = draft.artifacts.finalize(results=draft.freeze().results)
    assert manifest.artifacts[0].artifact_id == result.artifacts[0]


@pytest.mark.parametrize('maximum', [22.0, 47.0])
def test_ligand_rmsd_large_relative_to_box_suppresses_interpretation(tmp_path, run, maximum):
    path = output(tmp_path, 'rmsd/ligand.xvg', f'0 0.1\n1 {maximum}\n')
    result = adapt(tmp_path, run, standard(path, target='ligand'), minimum_box_dimension_nm=8.0).freeze().results[0]
    assert result.status is AnalysisStatus.SUSPECT
    assert 'POSSIBLE_PBC_FIT_INDEX_ARTIFACT' in [w.code for w in result.warnings]
    assert not result.allows_scientific_interpretation
    assert result.details['scientific_interpretation_suppressed'] is True
    assert result.details['figure_analysis']['scientific_meaning'] == ''
    assert 'dissociation' not in json.dumps(result.to_dict()['details']).lower()
    assert '解离' not in json.dumps(result.to_dict()['details'], ensure_ascii=False)


def test_receptor_relative_ligand_rmsd_uses_image_validator_before_box_diagnostic(tmp_path, run):
    path = output(tmp_path, 'rmsd/ligand.xvg', '0 0.1\n1 47.0\n')
    data = standard(path, target='ligand')
    from tests.test_analysis_v11_sasa_ligand_policy import _temporal_ligand_result

    (tmp_path / 'temporal').mkdir()
    _topology, ligand_image_definition = _temporal_ligand_result(
        tmp_path / 'temporal', [[0, 0, 0], [1, 0, 0]],
        box=[30.0, 30.0, 30.0, 90.0, 90.0, 90.0],
    )
    ligand_image_definition['continuity_validation']['jump_diagnostics'][0].update({
        'periodic_image_jump': True,
        'raw_relative_displacement_angstrom': [25, 0, 0],
        'minimum_image_displacement_angstrom': [-5, 0, 0],
    })
    data['provenance'][str(path)].update({
        'validation_kind': 'ligand_periodic_image',
        'parameters': {
            'trajectory_role': 'ReceptorRelativeLigandTrajectory',
            'trajectory_sha256': ligand_image_definition['sha256'],
            'trajectory_parent_role': 'geometry',
            'trajectory_parent_sha256': ligand_image_definition['parent_sha256'],
            'ligand_image_definition': ligand_image_definition,
        },
    })
    result = adapt(tmp_path, run, data, minimum_box_dimension_nm=8.0).freeze().results[0]
    assert result.status is AnalysisStatus.SUCCESS
    assert result.allows_scientific_interpretation
    assert "POSSIBLE_PBC_FIT_INDEX_ARTIFACT" not in [warning.code for warning in result.warnings]


@pytest.mark.parametrize('status', ['failed', 'upstream-missing', 'not-applicable', 'unknown'])
def test_failed_pca_blocks_fel_and_basins_despite_stale_files(tmp_path, run, status):
    path = output(tmp_path, 'pca/pc1_pc2.xvg')
    output(tmp_path, 'free_energy_landscape/old_fel.xvg')
    draft = adapt(tmp_path, run, standard(path, 'pca', 'pc1-pc2-projection', status),
                  selected_analyses=['pca', 'free_energy_landscape', 'free_energy_basins'],
                  basins={'basins': [{'rank': 1, 'population': 0.9}]})
    records = {r.analysis_id: r for r in draft.freeze().results}
    for name, upstream in [('free_energy_landscape', 'pca_projection'), ('free_energy_basins', 'free_energy_landscape')]:
        result = records[name]
        assert result.status is AnalysisStatus.BLOCKED
        assert result.dependencies[0].startswith(upstream + '::')
        assert not result.statistics


def test_selected_without_outcome_cannot_use_existing_file(tmp_path, run):
    output(tmp_path, 'pca/pc1_pc2.xvg')
    draft = adapt(tmp_path, run, {}, selected_analyses=['pca', 'free_energy_landscape', 'free_energy_basins'])
    records = {r.analysis_id: r for r in draft.freeze().results}
    assert records['pca_projection'].status is AnalysisStatus.FAILED
    assert records['free_energy_landscape'].status is AnalysisStatus.BLOCKED
    assert records['free_energy_basins'].status is AnalysisStatus.BLOCKED


def test_com_manifest_beats_both_filenames(tmp_path, run):
    chosen = output(tmp_path, 'distance/audited_com.xvg')
    output(tmp_path, 'distance/receptor_ligand_com.xvg')
    output(tmp_path, 'distance/protein_ligand_com.xvg')
    data = standard(chosen, 'distance', 'receptor-ligand')
    data['provenance'][str(chosen)]['parameters'] = {
        'trajectory_role': 'geometry',
        'minimum_image_pbc': True,
        'metric_pbc_policy': {
            'trajectory_role': 'geometry',
            'measurement_pbc_policy': 'enabled',
            'minimum_image_policy': 'enabled',
            'actual_flags': ['-pbc'],
        },
        'actual_command': {'argv': ['gmx', 'distance', '-f', 'md_center.xtc', '-pbc']},
    }
    draft = adapt(tmp_path, run, data)
    manifest = draft.artifacts.finalize(results=draft.freeze().results)
    resolved = resolve_com_source(tmp_path, manifest)
    assert resolved.status is AnalysisStatus.SUCCESS
    assert resolved.path == chosen


def test_com_single_legacy_name_never_verified(tmp_path):
    chosen = output(tmp_path, 'distance/protein_ligand_com.xvg')
    resolved = resolve_com_source(tmp_path, None)
    assert resolved.path == chosen
    assert resolved.status is AnalysisStatus.LEGACY_UNVERIFIED


def test_empty_manifest_directory_does_not_trigger_trust_fail_closed(tmp_path):
    output(tmp_path, 'distance/protein_ligand_com.xvg')
    (tmp_path / 'manifest').mkdir()
    loaded = load_snapshot_or_legacy(tmp_path)
    assert loaded.status is AnalysisStatus.LEGACY_UNVERIFIED
    assert loaded.snapshot is not None


def test_ambiguous_legacy_com_has_no_statistics(tmp_path):
    output(tmp_path, 'distance/receptor_ligand_com.xvg')
    output(tmp_path, 'distance/protein_ligand_com.xvg')
    resolved = resolve_com_source(tmp_path, None)
    assert resolved.status is AnalysisStatus.LEGACY_UNVERIFIED
    assert resolved.path is None
    assert resolved.failure.reason_code == 'AMBIGUOUS_LEGACY_COM_SOURCE'
    loaded = load_snapshot_or_legacy(tmp_path)
    assert loaded.status is AnalysisStatus.LEGACY_UNVERIFIED
    assert loaded.snapshot is not None
    assert all(not result.statistics and result.run_id is None for result in loaded.snapshot.results)


@pytest.mark.parametrize('filename', ['manifest/artifact_manifest.json', 'manifest/run_manifest.json', 'analysis_results.json'])
def test_partial_or_invalid_new_trust_files_forbid_legacy_fallback(tmp_path, filename):
    output(tmp_path, 'distance/protein_ligand_com.xvg')
    path = tmp_path / filename
    path.parent.mkdir(exist_ok=True)
    path.write_text('{invalid')
    loaded = load_snapshot_or_legacy(tmp_path)
    assert loaded.status is AnalysisStatus.INVALID
    assert loaded.snapshot is None
    resolved = resolve_com_source(tmp_path, None)
    assert resolved.status is AnalysisStatus.INVALID
    assert resolved.path is None


def test_load_valid_committed_snapshot_and_reject_tampered_artifact(tmp_path, run):
    path = output(tmp_path)
    draft = adapt(tmp_path, run, standard(path))
    snapshot = draft.freeze()
    write_frozen_registry(tmp_path / 'analysis_results.json', snapshot)
    draft.artifacts.finalize(results=snapshot.results)
    loaded = load_snapshot_or_legacy(tmp_path)
    assert loaded.status is AnalysisStatus.SUCCESS
    assert loaded.snapshot == snapshot
    path.write_text('0 99\n')
    invalid = load_snapshot_or_legacy(tmp_path)
    assert invalid.status is AnalysisStatus.INVALID and invalid.snapshot is None


def test_load_rejects_result_lineage_mismatch_even_with_rehashed_publication(tmp_path, run):
    path = output(tmp_path)
    draft = adapt(tmp_path, run, standard(path))
    snapshot = draft.freeze()
    write_frozen_registry(tmp_path / 'analysis_results.json', snapshot)
    draft.artifacts.finalize(results=snapshot.results)

    manifest_path = tmp_path / 'manifest' / 'artifact_manifest.json'
    manifest = json.loads(manifest_path.read_text())
    results_path = tmp_path / manifest['results_relative_path']
    if not results_path.exists():
        results_path = next(tmp_path.glob('manifest/history/*/*.results.json'))
    payload = json.loads(results_path.read_text(encoding='utf-8'))
    payload['results'][0]['run_id'] = '0' * 64
    results_path.write_text(json.dumps(payload, sort_keys=True, separators=(',', ':')))

    manifest['results_sha256'] = hash_file_sha256(results_path)
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(',', ':')))
    history_path = tmp_path / 'manifest' / 'history' / manifest['execution_id'] / f"revision-{manifest['revision']:04d}.json"
    history_path.write_text(json.dumps(manifest, sort_keys=True, separators=(',', ':')))

    loaded = load_snapshot_or_legacy(tmp_path)
    assert loaded.status is AnalysisStatus.INVALID
    assert loaded.snapshot is None


def test_bad_explicit_manifest_does_not_fall_back(tmp_path):
    output(tmp_path, 'distance/protein_ligand_com.xvg')
    resolved = resolve_com_source(tmp_path, {'schema_version': 999})
    assert resolved.status is AnalysisStatus.INVALID
    assert resolved.path is None


def test_multi_output_provenance_and_artifact_registration(tmp_path, run):
    first = output(tmp_path, 'pca/eigenval.xvg')
    second = output(tmp_path, 'pca/eigenvec.trr')
    data = standard(first, 'pca', 'covariance-basis')
    data['analysis_outcomes'][0]['outputs'].append(str(second))
    data['provenance'][str(second)] = dict(data['provenance'][str(first)], output=str(second))
    draft = adapt(tmp_path, run, data)
    snapshot = draft.freeze()
    assert {r.analysis_id for r in snapshot.results} == {'pca_eigenvalues', 'pca_covariance_basis'}
    assert all(r.status is AnalysisStatus.SUCCESS and len(r.artifacts) == 1 for r in snapshot.results)
    manifest = draft.artifacts.finalize(results=snapshot.results)
    assert len(manifest.artifacts) == 2


def test_explicit_successful_dependency_chain_and_failed_fel(tmp_path, run):
    parts = [standard(output(tmp_path, 'pca/pc1_pc2.xvg'), 'pca', 'pc1-pc2-projection')]
    for name in ('free_energy_landscape', 'free_energy_basins'):
        parts.append(standard(output(tmp_path, name + '/result.json'), name, 'pc1-pc2-projection'))
    data = {'analysis_outcomes': [p['analysis_outcomes'][0] for p in parts],
            'provenance': {k: v for p in parts for k, v in p['provenance'].items()}}
    draft = adapt(tmp_path, run, data, selected_analyses=['pca', 'free_energy_landscape', 'free_energy_basins'])
    assert all(r.status is AnalysisStatus.SUCCESS for r in draft.freeze().results)
    assert draft.freeze().get('free_energy_basins::pc1-pc2-projection').dependencies == ('free_energy_landscape::pc1-pc2-projection',)
    data['analysis_outcomes'][1]['status'] = 'failed'
    failed = adapt(tmp_path, run, data).freeze()
    assert failed.get('free_energy_basins::pc1-pc2-projection').status is AnalysisStatus.BLOCKED


def test_numeric_parse_failure_blocks_dependents(tmp_path, run):
    path = output(tmp_path, 'pca/pc1_pc2.xvg', 'not numerical\n')
    snapshot = adapt(tmp_path, run, standard(path, 'pca', 'pc1-pc2-projection'),
                     selected_analyses=['free_energy_landscape', 'free_energy_basins']).freeze()
    assert snapshot.get('pca_projection::pc1-pc2-projection').status is AnalysisStatus.INVALID
    assert snapshot.get('free_energy_landscape::pc1-pc2-projection').status is AnalysisStatus.BLOCKED


def test_duplicate_outcomes_cannot_be_produced(tmp_path, run):
    path = output(tmp_path)
    data = standard(path)
    data['analysis_outcomes'].append(dict(data['analysis_outcomes'][0]))
    result = adapt(tmp_path, run, data).freeze().results[0]
    assert result.status is AnalysisStatus.INVALID
    assert not result.artifacts


def test_no_outcome_plus_existing_basin_data_is_not_success(tmp_path, run):
    path = output(tmp_path, 'pca/pc1_pc2.xvg')
    draft = adapt(tmp_path, run, standard(path, 'pca', 'pc1-pc2-projection'),
                  selected_analyses=['free_energy_basins'], basins={'basins': [{'population': 0.9}]})
    results = {r.analysis_id: r for r in draft.freeze().results}
    assert results['free_energy_landscape'].status is AnalysisStatus.FAILED
    assert results['free_energy_basins'].status is AnalysisStatus.BLOCKED


def test_optional_frozen_file_must_match_committed_snapshot(tmp_path, run):
    from analysis.result_registry import AnalysisResultRegistry
    path = output(tmp_path)
    draft = adapt(tmp_path, run, standard(path))
    draft.artifacts.finalize(results=draft.freeze().results)
    other = AnalysisResultRegistry(run.run_id, run.execution_id).freeze()
    write_frozen_registry(tmp_path / 'analysis_results.json', other)
    loaded = load_snapshot_or_legacy(tmp_path)
    assert loaded.status is AnalysisStatus.INVALID and loaded.snapshot is None


def test_import_module_does_not_load_qt():
    import subprocess
    import sys
    completed = subprocess.run([sys.executable, '-c',
        "import sys; import analysis.legacy_result_adapter; "
        "assert not any(name.startswith(('PySide', 'PyQt')) for name in sys.modules)"],
        capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr


def test_orphan_standard_produced_file_is_invalid_not_silently_dropped(tmp_path, run):
    path = output(tmp_path)
    result = adapt(tmp_path, run, {'produced': [str(path)]}).freeze().results[0]
    assert result.status is AnalysisStatus.INVALID
    assert result.failure.reason_code == 'PRODUCED_OUTCOME_MISSING'
    assert not result.statistics and not result.artifacts


def test_explicit_manifest_cannot_bypass_damaged_current_manifest(tmp_path, run):
    path = output(tmp_path, 'distance/audited.xvg')
    draft = adapt(tmp_path, run, standard(path, 'distance', 'receptor-ligand'))
    manifest = draft.artifacts.finalize(results=draft.freeze().results)
    (tmp_path / 'manifest/artifact_manifest.json').write_text('broken')
    assert resolve_com_source(tmp_path, manifest).status is AnalysisStatus.INVALID
