"""Explicit, Qt-free boundary between historical outputs and trusted results.

Only a current recorded outcome can declare success. Visible files, figure
records and basin dictionaries are evidence payloads, not execution records.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path

from analysis.artifact_manifest import (
    ArtifactManifest, ArtifactManifestWriter, PUBLICATION_CONTROL_PATHS, FINAL_REPORT_CONTROL_PATHS,
    _file, _root, _safe_path,
)
from analysis.provenance import RunProvenance, build_run_id, digest_json, hash_file_sha256
from analysis.metadata_references import metadata_reference
from analysis.result_model import AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning
from analysis.result_registry import (
    AnalysisResultRegistry, FrozenAnalysisResultRegistry, load_frozen_registry,
    _reject_constant, _unique_object,
)
from analysis.scientific_validation import validate_scientific_evidence
from analysis.report_evidence import normalize_frozen_report_evidence


_OUTCOME_STATUS = {
    'produced': AnalysisStatus.SUCCESS, 'not-applicable': AnalysisStatus.NOT_APPLICABLE,
    'failed': AnalysisStatus.FAILED, 'upstream-missing': AnalysisStatus.BLOCKED,
    'invalid': AnalysisStatus.INVALID,
}
_CHAIN = ('pca_projection', 'free_energy_landscape', 'free_energy_basins')


@dataclass
class AnalysisSnapshotDraft:
    provenance: RunProvenance
    registry: AnalysisResultRegistry
    artifacts: ArtifactManifestWriter
    result_keys_by_source: dict[str, str]

    def freeze(self) -> FrozenAnalysisResultRegistry:
        return self.registry.freeze()


@dataclass(frozen=True)
class SnapshotLoadResult:
    status: AnalysisStatus
    snapshot: FrozenAnalysisResultRegistry | None
    failure: AnalysisFailure | None


@dataclass(frozen=True)
class ResolvedSource:
    status: AnalysisStatus
    path: Path | None
    failure: AnalysisFailure | None = None
    artifact_id: str | None = None


def canonical_analysis_id(analysis, target, path=None, provenance=None) -> str:
    """Normalize known metrics without conflating distinct numerical outputs."""
    analysis = str(analysis).lower().replace('-', '_')
    stem = Path(path).stem.lower() if path else ''
    target = str(target).lower().replace('-', '_')
    if analysis == 'hbond':
        return 'hbond_distance' if 'distance' in stem else 'hbond_angle' if 'angle' in stem else 'hbond_count'
    if analysis == 'contacts':
        return 'contacts_contact_count' if 'contact_count' in stem else 'contacts_minimum_distance'
    if analysis == 'distance':
        return 'distance_com'
    if analysis == 'pca':
        if 'pc1_pc2' in stem or target == 'pc1_pc2_projection':
            return 'pca_projection'
        if 'eigenval' in stem:
            return 'pca_eigenvalues'
        return 'pca_covariance_basis'
    if analysis == 'thermodynamics' and stem:
        return stem
    return analysis


def outcome_was_produced(outcomes, analysis, target) -> bool:
    matches = [item for item in outcomes if isinstance(item, Mapping)
               and item.get('analysis') == analysis and item.get('target') == target]
    return len(matches) == 1 and matches[0].get('status') == 'produced'


def _failure(code, message):
    return AnalysisFailure(code, str(message))


def _object_id(outcome):
    return str(outcome.get('object_id') or outcome.get('target') or 'system')


def adapt_current_analysis(output_root, selected_analyses=(), standard=None,
                           figure_records=(), basins=None, provenance=None, artifacts=None,
                           *, analysis_outcomes=None, output_provenance=None,
                           minimum_box_dimension_nm=None, report_evidence=None) -> AnalysisSnapshotDraft:
    """Adapt explicit current outcomes; never discover outputs to infer success.

    ``standard`` accepts the unchanged run_standard_analyses dictionary. The
    optional explicit outcomes/provenance override its two corresponding fields.
    Derived FEL/basin producers must supply their own current outcome and trace.
    Each numerical source is interpreted once before any report is rendered.
    """
    root = _root(output_root)
    if not isinstance(provenance, RunProvenance):
        raise TypeError('provenance must be RunProvenance')
    artifacts = artifacts or ArtifactManifestWriter(root, provenance)
    if artifacts.root != root or artifacts.provenance != provenance:
        raise ValueError('Artifact writer must match the output root and run provenance')
    registry = AnalysisResultRegistry(provenance.run_id, provenance.execution_id)
    draft = AnalysisSnapshotDraft(provenance, registry, artifacts, {})
    standard = standard or {}
    # Trajectory and sampling validity are prerequisites for every derived
    # observable.  PCA confidence is deliberately *not* global: a low
    # confidence covariance/projection must suppress PCA/FEL interpretation,
    # but it must not downgrade independent RMSD, clustering, SASA, etc.
    # results that do not consume the PCA coordinates.  The per-output PCA
    # validator below and the dependency chain enforce that narrower scope.
    global_validations = []
    for key in ("trajectory_validation", "sampling_validation"):
        payload = standard.get(key)
        if isinstance(payload, Mapping):
            try:
                global_validations.append(AnalysisStatus(str(payload.get("status"))))
            except ValueError:
                global_validations.append(AnalysisStatus.SUSPECT)
    outcomes = list(standard.get('analysis_outcomes', ()) if analysis_outcomes is None else analysis_outcomes)
    traces = standard.get('provenance', {}) if output_provenance is None else output_provenance
    traces_by_path = {}
    for raw, trace in traces.items():
        try:
            path = _safe_path(root, raw)
        except (ValueError, OSError):
            continue
        if path in traces_by_path and traces_by_path[path] != trace:
            raise ValueError(f'Conflicting per-output provenance: {path}')
        traces_by_path[path] = trace
    figures_by_path = {}
    for figure in figure_records:
        if not figure.get('source'):
            continue
        try:
            path = _safe_path(root, figure['source'])
        except (ValueError, OSError):
            continue
        # A landscape's source may be the projection, but its narrative is not
        # the projection narrative. Prefer the direct numerical figure record.
        if figure.get('kind') not in {'distribution', 'free_energy_landscape'}:
            figures_by_path.setdefault(path, figure)

    grouped = {}
    seen_analyses = set()
    for outcome in outcomes:
        if not isinstance(outcome, Mapping) or not outcome.get('analysis'):
            raise ValueError('Each analysis outcome must identify an analysis')
        analysis, target = outcome['analysis'], _object_id(outcome)
        seen_analyses.add(analysis)
        paths = outcome.get('outputs') or [None]
        if not isinstance(paths, (list, tuple)):
            raise ValueError('Outcome outputs must be a list or tuple')
        for raw in paths:
            aid = canonical_analysis_id(analysis, outcome.get('target', target), raw, outcome.get('provenance'))
            grouped.setdefault((aid, target), []).append((outcome, raw))

    declared_paths = set()
    for entries in grouped.values():
        for _, raw in entries:
            if raw is not None:
                try:
                    declared_paths.add(_safe_path(root, raw))
                except (ValueError, OSError):
                    pass
    for raw in standard.get('produced', ()):
        try:
            declared = _safe_path(root, raw) in declared_paths
        except (ValueError, OSError):
            declared = False
        if not declared:
            path = Path(raw)
            aid = canonical_analysis_id(path.parent.name, path.stem, path)
            registry.register(AnalysisResult(analysis_id=aid, object_id=f'unrecorded:{raw}',
                run_id=provenance.run_id, execution_id=provenance.execution_id,
                status=AnalysisStatus.INVALID, failure=_failure('PRODUCED_OUTCOME_MISSING',
                    f'Produced output has no current analysis outcome: {raw}')))

    selected = set(selected_analyses)
    projection_objects = [obj for aid, obj in grouped if aid == 'pca_projection']
    if selected.intersection({'pca', 'free_energy_landscape', 'free_energy_basins'}) and not projection_objects:
        projection_objects = ['pc1-pc2-projection']
        grouped[('pca_projection', projection_objects[0])] = []
    for name in selected - {'pca', 'free_energy_landscape', 'free_energy_basins'}:
        if name not in seen_analyses:
            grouped.setdefault((canonical_analysis_id(name, 'system'), 'system'), [])
    for aid in ('free_energy_landscape', 'free_energy_basins'):
        if aid in selected or (aid == 'free_energy_landscape' and 'free_energy_basins' in selected):
            if not any(existing == aid for existing, _ in grouped):
                for obj in projection_objects:
                    grouped[(aid, obj)] = []

    parsed = {}
    owned_paths = {}
    for key, entries in grouped.items():
        for outcome, raw in entries:
            if raw is not None and outcome.get('status') == 'produced':
                try:
                    path = _safe_path(root, raw)
                except (ValueError, OSError):
                    continue
                owned_paths.setdefault(path, set()).add(key)

    def dependency_key(aid, obj):
        upstream = _CHAIN[_CHAIN.index(aid) - 1]
        matches = [key for key in grouped if key[0] == upstream]
        if (upstream, obj) in grouped:
            return f'{upstream}::{obj}'
        if len(matches) == 1:
            return f'{upstream}::{matches[0][1]}'
        return f'{upstream}::{obj}'

    def with_report_evidence(details, outcome, aid, obj, status):
        """Bind one normalized producer record to its final result identity."""
        copied = dict(details or {})
        if not isinstance(report_evidence, Mapping) or not isinstance(outcome, Mapping):
            return copied
        outcome_id = outcome.get('id') or f"{outcome.get('analysis')}:{outcome.get('target') or obj}"
        raw = report_evidence.get(outcome_id)
        if not isinstance(raw, Mapping):
            return copied
        record = normalize_frozen_report_evidence(raw)
        result_key = f'{aid}::{obj}'
        expected = (
            record.get('run_id') == provenance.run_id,
            record.get('execution_id') == provenance.execution_id,
            record.get('outcome_id') == outcome_id,
            record.get('analysis') == str(outcome.get('analysis') or ''),
            record.get('target') == str(outcome.get('target') or 'system'),
        )
        if record.get('available') is True and not all(expected):
            record = {
                'schema_version': 1, 'available': False,
                'reason': 'result_association_mismatch',
                'run_id': provenance.run_id, 'execution_id': provenance.execution_id,
                'outcome_id': str(outcome_id),
                'analysis': str(outcome.get('analysis') or ''),
                'target': str(outcome.get('target') or 'system'),
            }
        record['result_key'] = result_key
        record['result_status'] = status.value
        if record.get('available') is True:
            sources = []
            for source in record.get('frame_sources', []):
                sources.append({**dict(source), 'result_key': result_key})
            record['frame_sources'] = sources
            if aid.startswith('pca'):
                validation = copied.get('scientific_validation')
                validation = validation if isinstance(validation, Mapping) else {}
                validation_details = validation.get('details')
                diagnostics = (validation_details.get('diagnostics')
                               if isinstance(validation_details, Mapping) else None)
                if isinstance(diagnostics, Mapping):
                    record['pca_diagnostics'] = dict(diagnostics)
                    record['pca_diagnostics_reason'] = ''
                else:
                    record['pca_diagnostics'] = None
                    record['pca_diagnostics_reason'] = 'result_local_diagnostics_unavailable'
            else:
                record['pca_diagnostics'] = None
                record['pca_diagnostics_reason'] = 'not_pca_result'
        copied['report_evidence'] = normalize_frozen_report_evidence(record)
        return copied

    order = lambda key: (_CHAIN.index(key[0]) + 1 if key[0] in _CHAIN else 0, key)
    for (aid, obj), entries in sorted(grouped.items(), key=lambda item: order(item[0])):
        identity = dict(analysis_id=aid, object_id=obj, run_id=provenance.run_id,
                        execution_id=provenance.execution_id)
        registry.expect(aid, obj)
        dependencies = ()
        inherited_warnings = ()
        if aid in _CHAIN[1:]:
            dependencies = (dependency_key(aid, obj),)
            # A capability gate is a deliberate mathematical non-applicability,
            # not an execution failure inherited from the unavailable PCA.
            if entries and entries[0][0].get('status') == 'not-applicable':
                na_details = {
                    'capability_status': entries[0][0].get('capability_status'),
                    'capability_reason': entries[0][0].get('capability_reason'),
                    'frame_count': entries[0][0].get('frame_count'),
                    'temporal_semantics': entries[0][0].get('temporal_semantics'),
                }
                registry.register(AnalysisResult(
                    **identity, status=AnalysisStatus.NOT_APPLICABLE,
                    dependencies=dependencies,
                    details=with_report_evidence(
                        na_details, entries[0][0], aid, obj, AnalysisStatus.NOT_APPLICABLE,
                    ),
                ))
                continue
            decision = registry.dependency(dependencies[0])
            if not decision.allows_scientific_interpretation:
                blocked = registry.blocked_from_dependency(
                    **dict(analysis_id=aid, object_id=obj), dependency=decision,
                )
                registry.register(replace(
                    blocked,
                    details=with_report_evidence(
                            {}, entries[0][0] if entries else None, aid, obj, AnalysisStatus.BLOCKED,
                    ),
                ))
                continue
            inherited_warnings = decision.warnings
        if not entries:
            registry.register(AnalysisResult(**identity, status=AnalysisStatus.FAILED,
                dependencies=dependencies, failure=_failure('RESULT_NOT_RECORDED', 'No current execution outcome was recorded')))
            continue
        first = entries[0][0]
        distinct_outcomes = {id(outcome) for outcome, _ in entries}
        raw_status = first.get('status')
        status = _OUTCOME_STATUS.get(raw_status, AnalysisStatus.INVALID)
        outcome_details = {}
        if first.get('reason'):
            outcome_details['reason'] = first['reason']
        outcome_validation = first.get('scientific_validation')
        if isinstance(outcome_validation, Mapping):
            outcome_details['scientific_validation'] = dict(outcome_validation)
        if isinstance(first.get('provenance'), Mapping):
            outcome_details['provenance'] = dict(first['provenance'])
        failure = None
        if len(distinct_outcomes) != 1:
            status, failure = AnalysisStatus.INVALID, _failure('CONFLICTING_ANALYSIS_OUTCOMES', 'Multiple outcomes identify the same result')
        elif status in {AnalysisStatus.FAILED, AnalysisStatus.BLOCKED, AnalysisStatus.INVALID}:
            outcome_validation = first.get('scientific_validation')
            outcome_validation = outcome_validation if isinstance(outcome_validation, Mapping) else {}
            code = {AnalysisStatus.FAILED: 'ANALYSIS_FAILED', AnalysisStatus.BLOCKED: 'UPSTREAM_MISSING',
                    AnalysisStatus.INVALID: str(
                        outcome_validation.get('code')
                        or 'SCIENTIFIC_VALIDATION_FAILED'
                    )}[status]
            failure = _failure(
                code,
                outcome_validation.get('message')
                or first.get('reason')
                or f'Current outcome: {raw_status}',
            )
        if status is not AnalysisStatus.SUCCESS:
            registry.register(AnalysisResult(
                **identity, status=status, failure=failure, dependencies=dependencies,
                details=with_report_evidence({**outcome_details, **({
                    'capability_status': first.get('capability_status'),
                    'capability_reason': first.get('capability_reason'),
                    'frame_count': first.get('frame_count'),
                    'temporal_semantics': first.get('temporal_semantics'),
                } if status is AnalysisStatus.NOT_APPLICABLE else {})}, first, aid, obj, status),
            ))
            continue

        validated = []
        try:
            for outcome, raw in entries:
                if raw is None:
                    failure = _failure('DECLARED_ARTIFACT_MISSING', 'Produced outcome declares no output')
                    break
                path = _safe_path(root, raw)
                if not path.is_file():
                    failure = _failure('DECLARED_ARTIFACT_MISSING', f'Declared output is missing: {raw}')
                    break
                trace = traces_by_path.get(path)
                if not isinstance(trace, Mapping) or not trace:
                    failure = _failure('OUTPUT_PROVENANCE_MISSING', f'Missing per-output provenance: {raw}')
                    break
                outcome_id = outcome.get('id') or f"{outcome['analysis']}:{outcome.get('target', obj)}"
                if (trace.get('outcome_id') != outcome_id or trace.get('status') != 'produced'
                        or not trace.get('output') or _safe_path(root, trace['output']) != path
                        or trace.get('analysis', outcome['analysis']) != outcome['analysis']
                        or trace.get('run_id', provenance.run_id) != provenance.run_id
                        or trace.get('execution_id', provenance.execution_id) != provenance.execution_id):
                    failure = _failure('OUTPUT_PROVENANCE_MISMATCH', f'Output trace does not match current outcome: {raw}')
                    break
                if len(owned_paths[path]) != 1 or any(path == item[0] for item in validated):
                    failure = _failure('DUPLICATE_OUTPUT_SOURCE', f'Output has multiple owners: {raw}')
                    break
                _file(root, path)
                validated.append((path, trace, raw))
        except (OSError, TypeError, ValueError) as exc:
            failure = _failure('INVALID_OUTPUT_ARTIFACT', exc)
        if failure:
            registry.register(AnalysisResult(
                **identity, status=AnalysisStatus.INVALID, failure=failure,
                dependencies=dependencies,
                details=with_report_evidence(
                    outcome_details, first, aid, obj, AnalysisStatus.INVALID,
                ),
            ))
            continue

        warnings = inherited_warnings
        evidence = {}
        details = {key: value for key, value in outcome_details.items() if key != 'provenance'}
        def retained_validation(validation):
            record = validation.to_dict()
            if aid.startswith('sasa'):
                previous = details.get('scientific_validation') or {}
                for field in ('membership_validation', 'geometry_validation', 'component_whole_validation'):
                    if isinstance(previous.get(field), Mapping):
                        record.setdefault(field, dict(previous[field]))
            return record
        validation_failure = None
        try:
            for path, trace, raw in validated:
                if path.suffix.lower() == '.xvg':
                    if path not in parsed:
                        from analysis.scientific_report import analyze_figure
                        figure = dict(figures_by_path.get(path, {}), source=str(path), provenance=dict(trace))
                        parsed[path] = analyze_figure(figure)
                    analyzed = dict(parsed[path])
                    if analyzed.get('analysis_warning') or not analyzed.get('stats'):
                        raise ValueError(analyzed.get('analysis_warning') or 'No finite numerical observations')
                    evidence[str(path.relative_to(root))] = analyzed
                    validator_kind = str(trace.get('validation_kind') or '')
                    if not validator_kind:
                        validator_kind = (
                            'pca' if aid.startswith('pca_') else
                            'fel' if aid.startswith('free_energy_') else
                            str(trace.get('analysis') or 'xvg')
                        )
                    validator_evidence = dict(trace)
                    validator_evidence['diagnostics'] = analyzed.get('xvg_diagnostics', {})
                    validation = validate_scientific_evidence(
                        validator_kind, validator_evidence,
                    )
                    if validation.status is AnalysisStatus.INVALID:
                        details['scientific_validation'] = retained_validation(validation)
                        validation_failure = _failure(validation.code, validation.message)
                        break
                    if validation.status is AnalysisStatus.SUSPECT:
                        warnings += (AnalysisWarning(validation.code, validation.message),)
                        details['scientific_validation'] = retained_validation(validation)
                        status = AnalysisStatus.SUSPECT
                    object_validations = [
                        validate_scientific_evidence(
                            'selection_identity', {'selection_identity': obj['selection_identity']},
                        )
                        for obj in (trace.get('object_a'), trace.get('object_b'))
                        if isinstance(obj, Mapping) and isinstance(obj.get('selection_identity'), Mapping)
                    ]
                    invalid_identity = next(
                        (item for item in object_validations if item.status is AnalysisStatus.INVALID),
                        None,
                    )
                    if invalid_identity is not None:
                        details['selection_identity_validation'] = invalid_identity.to_dict()
                        validation_failure = _failure(invalid_identity.code, invalid_identity.message)
                        break
                else:
                    validator_kind = str(trace.get('validation_kind') or trace.get('analysis') or '')
                    validation = validate_scientific_evidence(validator_kind, trace)
                    if validation.status is AnalysisStatus.INVALID:
                        details['scientific_validation'] = retained_validation(validation)
                        validation_failure = _failure(validation.code, validation.message)
                        break
                    if validation.status is AnalysisStatus.SUSPECT:
                        warnings += (AnalysisWarning(validation.code, validation.message),)
                        details['scientific_validation'] = retained_validation(validation)
                        status = AnalysisStatus.SUSPECT
            if validation_failure is not None:
                registry.register(AnalysisResult(**identity, status=AnalysisStatus.INVALID,
                    dependencies=dependencies, failure=validation_failure,
                    details=with_report_evidence(
                        {**outcome_details, **details}, first, aid, obj, AnalysisStatus.INVALID,
                    )))
                continue
            if evidence:
                # Keep one complete canonical analysis in the result details.
                # Per-source lookup remains lossless through an integrity-
                # checked reference to that canonical object; additional
                # distinct sources retain their own canonical payloads.
                canonical_source, canonical_analysis = next(iter(evidence.items()))
                details['figure_analysis'] = canonical_analysis
                details['figure_analyses_by_source'] = {
                    path: (
                        metadata_reference("#/figure_analysis", canonical_analysis)
                        if path == canonical_source else item
                    )
                    for path, item in evidence.items()
                }
            if aid == 'free_energy_basins' and basins:
                details['basins'] = basins
            statistics = (dict(next(iter(evidence.values()))['stats']) if len(evidence) == 1 else
                          {'by_source': {path: item['stats'] for path, item in evidence.items()}} if evidence else {})
            # PBC sanity checks are diagnostic, not a universal binding threshold.
            box = minimum_box_dimension_nm
            if box is None:
                box = validated[0][1].get('minimum_box_dimension_nm')
            ligand = aid == 'ligand_rmsd' or (aid == 'rmsd' and ('ligand' in obj.lower()
                      or any('ligand' in p.stem.lower() or 'ligand' in str(t.get('object_a', {})).lower()
                             for p, t, _ in validated)))
            relative_image_validated = any(
                isinstance((trace.get("parameters") or {}).get("ligand_image_definition"), Mapping)
                and (trace.get("parameters") or {}).get("ligand_image_definition", {}).get("status") == "VALID"
                and (trace.get("parameters") or {}).get("trajectory_role") == "ReceptorRelativeLigandTrajectory"
                for _path, trace, _raw in validated
            )
            if ligand and box is not None and not relative_image_validated:
                box = float(box)
                if not math.isfinite(box) or box <= 0:
                    raise ValueError('Minimum box dimension must be finite and positive')
                maximum = max((item['stats']['max'] for item in evidence.values()), default=0)
                if maximum > box:
                    status = AnalysisStatus.SUSPECT
                    warnings += (AnalysisWarning('POSSIBLE_PBC_FIT_INDEX_ARTIFACT',
                        'Ligand RMSD exceeds the minimum box dimension; audit PBC, fitting and index selections.'),)
                    details['scientific_interpretation_suppressed'] = True
                    details['minimum_box_dimension_nm'] = box
                    for item in evidence.values():
                        for field in ('analysis', 'meaning', 'scientific_meaning', 'related', 'caution', 'embedded_key_result'):
                            item[field] = ''
                        item['stability'] = None
            if warnings and status is AnalysisStatus.SUCCESS:
                status = AnalysisStatus.WARNING
            if AnalysisStatus.INVALID in global_validations:
                status = AnalysisStatus.INVALID
                validation_failure = _failure(
                    "GLOBAL_SCIENTIFIC_VALIDATION_FAILED",
                    "Trajectory or sampling scientific validation failed",
                )
            elif (
                status in {AnalysisStatus.SUCCESS, AnalysisStatus.WARNING}
                and AnalysisStatus.SUSPECT in global_validations
            ):
                status = AnalysisStatus.SUSPECT
                warnings += (AnalysisWarning(
                    "GLOBAL_SCIENTIFIC_VALIDATION_SUSPECT",
                    "Trajectory or sampling evidence is suspect; deterministic interpretation is suppressed",
                ),)
            if validation_failure is not None:
                registry.register(AnalysisResult(**identity, status=AnalysisStatus.INVALID,
                    dependencies=dependencies, failure=validation_failure,
                    details=with_report_evidence(
                        {**outcome_details, **details}, first, aid, obj, AnalysisStatus.INVALID,
                    )))
                continue
            # Validate payloads before mutating the artifact writer.
            definition = digest_json({'analysis_id': aid, 'outputs': [dict(trace) for _, trace, _ in validated]})
            method = str(validated[0][1].get('metric') or aid)
            result = AnalysisResult(**identity, status=status, statistics=statistics,
                details=with_report_evidence(details, first, aid, obj, status),
                dependencies=dependencies, warnings=warnings, method=method,
                method_version=provenance.analysis_version, analysis_definition_digest=definition)
            artifact_ids = []
            for path, trace, raw in validated:
                record = artifacts.register_file(path, analysis_id=aid, object_id=obj, status=status,
                    method=method, method_version=provenance.analysis_version,
                    analysis_definition_digest=definition, dependencies=dependencies,
                    source_hashes={'tpr': provenance.tpr.sha256,
                                   'analysis_trajectory': provenance.analysis_trajectory.sha256})
                artifact_ids.append(record.artifact_id)
                draft.result_keys_by_source[str(raw)] = result.key
                draft.result_keys_by_source[str(path)] = result.key
            registry.register(replace(result, artifacts=tuple(artifact_ids)))
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            registry.register(AnalysisResult(**identity, status=AnalysisStatus.INVALID,
                dependencies=dependencies, failure=_failure('INVALID_NUMERICAL_OUTPUT', exc),
                details=with_report_evidence(
                    outcome_details, first, aid, obj, AnalysisStatus.INVALID,
                )))
    return draft


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=_unique_object,
                      parse_constant=_reject_constant)


def _freeze_results(run_id, execution_id, results):
    ordered = tuple(sorted(results, key=lambda result: result.key))
    payload = dict(schema_version=1, run_id=run_id, execution_id=execution_id,
                   results=[result.to_dict() for result in ordered])
    return FrozenAnalysisResultRegistry(1, run_id, execution_id, digest_json(payload), ordered)


def _has_trust_files(root):
    """Return whether any concrete trust payload is present.

    An empty ``manifest`` directory is common in legacy projects and is not a
    publication signal.  Only the payload files themselves should activate the
    fail-closed trust path.
    """
    return any((root / name).is_file() for name in (
        'manifest/artifact_manifest.json',
        'manifest/run_manifest.json',
        'analysis_results.json',
        'results/analysis_results.json',
    ))


def _verified_publication(root, manifest=None):
    """Public full verification with an unchanged committed reader generation."""
    from .publication_transaction import publication_gate_before, publication_gate_after
    root = _root(root)
    gate = publication_gate_before(root)
    manifest, snapshot = _verified_publication_content(root, manifest)
    publication_gate_after(root, gate, manifest)
    return manifest, snapshot


def _verified_publication_content(root, manifest=None, *, transaction=None, _report_rebuild=None):
    """Existing complete content contract; invalid-state inspection needs token."""
    root = _root(root)
    missing_reports = frozenset()
    if _report_rebuild is not None:
        from .publication_transaction import _assert_report_rebuild_entry
        missing_reports = _assert_report_rebuild_entry(root, _report_rebuild)
    if manifest is None:
        manifest = ArtifactManifest.from_dict(_json(_safe_path(root, 'manifest/artifact_manifest.json')))
    elif not isinstance(manifest, ArtifactManifest):
        manifest = ArtifactManifest.from_dict(manifest)
    current = ArtifactManifest.from_dict(_json(_safe_path(root, 'manifest/artifact_manifest.json')))
    if current != manifest:
        raise ValueError('Supplied manifest is not the current committed revision')
    if manifest.publication_state == 'invalid':
        from .publication_transaction import _assert_active
        _assert_active(root, transaction)
    history = _safe_path(root, f'manifest/history/{manifest.execution_id}/revision-{manifest.revision:04d}.json')
    if hash_file_sha256(history) != digest_json(manifest.to_dict()):
        raise ValueError('Artifact manifest differs from its immutable revision')
    payloads = []
    for relative, expected in ((manifest.run_manifest_relative_path, manifest.run_manifest_sha256),
                               (manifest.results_relative_path, manifest.results_sha256)):
        path, _, actual = _file(root, relative)
        if actual != expected:
            raise ValueError('Publication snapshot hash mismatch')
        payload = _json(path)
        if (payload['run_id'], payload['execution_id']) != (manifest.run_id, manifest.execution_id):
            raise ValueError('Publication snapshot lineage mismatch')
        supported_versions = {1, 2, 3} if relative == manifest.run_manifest_relative_path else {1}
        if payload['schema_version'] not in supported_versions:
            raise ValueError('Unsupported snapshot schema')
        payloads.append(payload)
    run, results = payloads
    # New run provenance (schema 2) adds explicit role scopes.  Validate the
    # nested records before using their hashes for scientific run identity;
    # schema-1 records without scopes remain root-scoped via the legacy reader.
    RunProvenance.from_dict(run)
    computed_run = build_run_id(tpr_sha256=run['tpr']['sha256'],
        source_trajectory_sha256=run['source_trajectory']['sha256'],
        analysis_trajectory_sha256=run['analysis_trajectory']['sha256'],
        start_ps=run['start_ps'], end_ps=run['end_ps'], system_atom_count=run['system_atom_count'],
        object_registry_digest=run['object_registry_digest'])
    if computed_run != manifest.run_id:
        raise ValueError('Run identity does not match its recorded inputs')
    committed_results = []
    for item in results['results']:
        result = AnalysisResult.from_dict(item)
        if result.analysis_id == 'publication_control':
            raise ValueError('Publication controls cannot enter the numerical snapshot')
        if (result.run_id, result.execution_id) != (manifest.run_id, manifest.execution_id):
            raise ValueError('Result lineage does not match committed publication')
        committed_results.append(result)
    snapshot = _freeze_results(manifest.run_id, manifest.execution_id, committed_results)
    # The immutable results envelope and the authoritative manifest both carry
    # the digest of the same canonical numerical registry.  Do this check
    # before accepting any artifact evidence so a publication-control record
    # can never perturb the numerical digest.
    recorded_result_digest = results.get('result_set_digest')
    if recorded_result_digest != snapshot.result_set_digest:
        raise ValueError('Committed result_set_digest does not match numerical snapshot')
    if manifest.result_set_digest != snapshot.result_set_digest:
        raise ValueError('Manifest result_set_digest does not match numerical snapshot')
    records = {record.artifact_id: record for record in manifest.artifacts}
    for record in manifest.artifacts:
        if record.relative_path in missing_reports:
            if _safe_path(root, record.relative_path).exists():
                raise ValueError('Deferred report appeared during rebuild admission')
            continue
        _, size, digest = _file(root, record.relative_path)
        if (size, digest) != (record.size, record.sha256):
            raise ValueError('Artifact size/hash mismatch')
    referenced = set()
    for result in snapshot.results:
        for artifact_id in result.artifacts:
            record = records.get(artifact_id)
            if record is None or (record.analysis_id, record.object_id, record.status) != (
                    result.analysis_id, result.object_id, result.status):
                raise ValueError('Result artifact reference mismatch')
            referenced.add(artifact_id)
        if result.allows_scientific_interpretation and not result.artifacts:
            raise ValueError('Interpretable result has no registered evidence')
        for key in result.dependencies:
            dependency = snapshot.get(key)
            if result.allows_scientific_interpretation and (dependency is None or not dependency.allows_scientific_interpretation):
                raise ValueError('Interpretable result has an unusable dependency')
    # ArtifactRecord validates the exact generated path and NOT_APPLICABLE
    # status; these are the only records exempt from numerical references.
    control_records = {record.artifact_id for record in manifest.artifacts
                       if record.analysis_id == 'publication_control'}
    records_by_path = {record.relative_path: record for record in manifest.artifacts}
    # Numerical-only API publications need no report. Once a standalone
    # summary/report bundle is present, partial bundles cannot be trusted.
    if control_records or any((root / relative).exists() for relative in PUBLICATION_CONTROL_PATHS.values()):
        for relative in PUBLICATION_CONTROL_PATHS.values():
            if relative not in missing_reports:
                _file(root, relative)
            record = records_by_path.get(relative)
            if record is None or record.artifact_id not in control_records:
                raise ValueError(f'Generated publication control is not registered: {relative}')
        expected_identity = {
            'run_id': snapshot.run_id, 'execution_id': snapshot.execution_id,
            'result_set_digest': snapshot.result_set_digest,
        }
        summary = _json(_safe_path(root, 'analysis_summary.json'))
        if not isinstance(summary, Mapping) or summary.get('trust_snapshot') != expected_identity:
            raise ValueError('Summary trust_snapshot identity is incomplete or mismatched')
        if summary.get('result_set_digest') != snapshot.result_set_digest:
            raise ValueError('Summary result_set_digest differs from numerical snapshot')
        for relative in ('report/MD_analysis_report_trace.json', 'report/report_manifest.json'):
            payload = _json(_safe_path(root, relative))
            if not isinstance(payload, Mapping) or any(payload.get(key) != value
                                                      for key, value in expected_identity.items()):
                raise ValueError(f'Report identity is incomplete or mismatched: {relative}')
    final_records = [record for record in manifest.artifacts
                     if record.object_id in FINAL_REPORT_CONTROL_PATHS
                     and record.analysis_id == 'publication_control']
    if manifest.publication_state == 'reports_complete' or final_records:
        for relative in FINAL_REPORT_CONTROL_PATHS.values():
            record = records_by_path.get(relative)
            if record is None or record.artifact_id not in control_records:
                raise ValueError(f'Final report publication control is not registered: {relative}')
        identity = {key: getattr(snapshot, key) for key in
                    ('run_id', 'execution_id', 'result_set_digest')}
        final_trace = _json(_safe_path(root, 'report/final_report_trace.json'))
        consistency = _json(_safe_path(root, 'evidence/report_consistency.json'))
        for payload in (final_trace, consistency):
            if not isinstance(payload, Mapping) or any(payload.get(k) != v for k, v in identity.items()):
                raise ValueError('Final report publication identity mismatch')
        if consistency.get('status') != 'PASS':
            raise ValueError('Final report consistency must PASS')
    if referenced != (set(records) - control_records):
        raise ValueError('Unreferenced artifacts in numerical snapshot')
    frozen_path = root / 'analysis_results.json'
    if frozen_path.exists():
        frozen = load_frozen_registry(_safe_path(root, frozen_path), manifest.run_id, manifest.execution_id)
        if frozen != snapshot:
            raise ValueError('Frozen registry differs from committed numerical snapshot')
    # A current publication is not trusted unless the mirror exists and is an
    # exact copy of the frozen numerical registry.  Merely having a manifest
    # (or a stale top-level compatibility mirror) is insufficient evidence.
    current_mirror = _safe_path(root, 'results/analysis_results.json')
    if not current_mirror.is_file():
        raise ValueError('Current results mirror is missing')
    frozen = load_frozen_registry(current_mirror, manifest.run_id, manifest.execution_id)
    if frozen != snapshot:
        raise ValueError('Current results mirror differs from committed numerical snapshot')
    if frozen.result_set_digest != manifest.result_set_digest:
        raise ValueError('Current results mirror digest differs from manifest')
    compatibility_mirror = root / 'analysis_results.json'
    if compatibility_mirror.exists():
        frozen = load_frozen_registry(_safe_path(root, compatibility_mirror), manifest.run_id, manifest.execution_id)
        if frozen != snapshot:
            raise ValueError('Compatibility result mirror differs from committed numerical snapshot')
    if _report_rebuild is not None:
        _assert_report_rebuild_entry(root, _report_rebuild)
    return manifest, snapshot


def resolve_com_source(output_root, manifest=None) -> ResolvedSource:
    """Use verified manifest selection first; ambiguous legacy files stay unused."""
    root = Path(output_root)
    from .publication_transaction import publication_gate_before, publication_gate_after
    try:
        gate = publication_gate_before(root)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return ResolvedSource(AnalysisStatus.INVALID, None, _failure('INVALID_TRUST_MANIFEST', exc))
    if manifest is not None or _has_trust_files(root):
        try:
            manifest, snapshot = _verified_publication(root, manifest)
            candidates = [record for record in manifest.artifacts if record.analysis_id == 'distance_com'
                          and Path(record.relative_path).suffix.lower() == '.xvg']
            if len(candidates) != 1:
                raise ValueError('Manifest must identify exactly one numerical COM source')
            record = candidates[0]
            return ResolvedSource(record.status, _safe_path(_root(root), record.relative_path), artifact_id=record.artifact_id)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return ResolvedSource(AnalysisStatus.INVALID, None, _failure('INVALID_TRUST_MANIFEST', exc))
    try:
        root = _root(root)
        candidates = [root / prefix / name for prefix in ('distance', 'analysis/distance')
                      for name in ('receptor_ligand_com.xvg', 'protein_ligand_com.xvg')
                      if (root / prefix / name).is_file()]
        for path in candidates:
            _safe_path(root, path)
        publication_gate_after(root, gate)
    except (OSError, ValueError) as exc:
        return ResolvedSource(AnalysisStatus.INVALID, None, _failure('INVALID_LEGACY_SOURCE', exc))
    if len(candidates) > 1:
        return ResolvedSource(AnalysisStatus.LEGACY_UNVERIFIED, None,
                             _failure('AMBIGUOUS_LEGACY_COM_SOURCE', 'Multiple unverified COM files are present'))
    return ResolvedSource(AnalysisStatus.LEGACY_UNVERIFIED, candidates[0] if candidates else None)


def load_snapshot_or_legacy(output_root) -> SnapshotLoadResult:
    """Fail closed on any incomplete trust publication; never invent run IDs."""
    root = Path(output_root)
    from .publication_transaction import publication_gate_before, publication_gate_after
    try:
        gate = publication_gate_before(root)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return SnapshotLoadResult(AnalysisStatus.INVALID, None, _failure('INVALID_TRUST_MANIFEST', exc))
    if _has_trust_files(root):
        try:
            _, snapshot = _verified_publication(root)
            return SnapshotLoadResult(AnalysisStatus.SUCCESS, snapshot, None)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return SnapshotLoadResult(AnalysisStatus.INVALID, None, _failure('INVALID_TRUST_MANIFEST', exc))
    try:
        root = _root(root)
        com = resolve_com_source(root)
        results = []
        # Legacy import is an inventory only: never parse statistics or retain
        # unaudited cached scientific narratives from the old summary.
        for path in sorted(root.rglob('*.xvg')):
            path = _safe_path(root, path)
            aid = canonical_analysis_id(path.parent.name, path.stem, path)
            if aid == 'distance_com' and com.failure:
                continue
            results.append(AnalysisResult(analysis_id=aid, object_id=path.relative_to(root).as_posix(),
                run_id=None, execution_id=None, status=AnalysisStatus.LEGACY_UNVERIFIED,
                details={'legacy_source': path.relative_to(root).as_posix(),
                         'scientific_interpretation_suppressed': True}))
        if com.failure:
            results.append(AnalysisResult(analysis_id='distance_com', object_id='legacy',
                run_id=None, execution_id=None, status=AnalysisStatus.LEGACY_UNVERIFIED,
                failure=com.failure, details={'scientific_interpretation_suppressed': True}))
        publication_gate_after(root, gate)
        return SnapshotLoadResult(AnalysisStatus.LEGACY_UNVERIFIED, _freeze_results(None, None, results), None)
    except (OSError, ValueError, TypeError) as exc:
        return SnapshotLoadResult(AnalysisStatus.INVALID, None, _failure('INVALID_LEGACY_SOURCE', exc))
