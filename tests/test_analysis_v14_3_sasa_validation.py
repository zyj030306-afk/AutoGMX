"""V14.3 SASA validation reuse and safe-stop regression contracts."""

from __future__ import annotations

from copy import deepcopy

import pytest

from analysis.standard import _merge_sasa_validation_records
from analysis.sasa_validation_runtime import SASAValidationRuntimeContext


def test_sasa_trust_precedence_preserves_vdw_suspect() -> None:
    merged = _merge_sasa_validation_records(
        {"status": "PASS", "code": "VALIDATION_PASS", "message": "geometry valid"},
        {"status": "SUSPECT", "code": "SASA_RESULT_SUSPECT", "message": "guessed VdW radius"},
        {"status": "SUCCESS", "code": "VALIDATION_PASS", "message": "detail valid"},
    )
    assert merged["status"] == "SUSPECT"
    assert merged["code"] == "SASA_RESULT_SUSPECT"


def test_sasa_trust_precedence_keeps_invalid_above_warning() -> None:
    merged = _merge_sasa_validation_records(
        {"status": "INVALID", "code": "SASA_SURFACE_GEOMETRY_INVALID", "message": "invalid geometry"},
        {"status": "SUSPECT", "code": "SASA_RESULT_SUSPECT", "message": "guessed VdW radius"},
    )
    assert merged["status"] == "INVALID"
    assert merged["code"] == "SASA_SURFACE_GEOMETRY_INVALID"


def test_sasa_trust_precedence_rejects_missing_status() -> None:
    merged = _merge_sasa_validation_records({"code": "VALIDATION_PASS"})
    assert merged["status"] == "INVALID"
    assert merged["code"] == "SASA_VALIDATION_STATUS_MISSING"


def test_sasa_trust_precedence_uses_first_nonblank_equal_rank_code() -> None:
    merged = _merge_sasa_validation_records(
        {"status": "PASS", "code": None, "message": "command succeeded"},
        {"status": "SUCCESS", "code": "VALIDATION_PASS", "message": "geometry valid"},
    )
    assert merged["status"] == "SUCCESS"
    assert merged["code"] == "VALIDATION_PASS"


def test_pre_repair_count_three_complex_outputs(tmp_path, monkeypatch) -> None:
    """A real tiny MDAnalysis path exposes outer requests versus memo hits."""
    import analysis.standard as standard
    from analysis.scientific_validation import (
        SASASurfaceGeometryValidator,
        sasa_spatial_validation_scope,
    )
    from workflow.file_identity import strong_file_identity_scope
    from workflow.file_identity import StrongFileIdentityRegistry
    from test_analysis_v10_periodic_assembly import (
        test_standard_routes_sasa_and_ligand_pose_metrics_to_v10_trajectories,
    )

    original_geometry = SASASurfaceGeometryValidator.validate
    original_run = standard.run_standard_analyses
    original_sha = StrongFileIdentityRegistry.sha256
    snapshots = []
    full_read_names = []
    geometry_requests = 0
    measuring = False

    def counted_geometry(self, evidence, **kwargs):
        nonlocal geometry_requests
        if measuring and not kwargs.get("binding_only", False):
            geometry_requests += 1
        return original_geometry(self, evidence, **kwargs)

    def counted_sha(self, path, **kwargs):
        before = self.actual_full_reads
        result = original_sha(self, path, **kwargs)
        if measuring and self.actual_full_reads > before:
            full_read_names.append(path.name)
        return result

    def scoped_run(*args, **kwargs):
        nonlocal geometry_requests, measuring
        geometry_requests = 0
        measuring = True
        try:
            with strong_file_identity_scope() as strong, sasa_spatial_validation_scope() as memo:
                result = original_run(*args, **kwargs)
                snapshots.append({
                    "geometry_requests": geometry_requests,
                    "compactness_requests": memo.requests,
                    "compactness_executions": memo.actual_runs,
                    "common_geometry_requests": memo.common_geometry_requests,
                    "common_geometry_executions": memo.common_geometry_actual_runs,
                    "common_geometry_cache_hits": memo.common_geometry_cache_hits,
                    "exact_sha_requests": strong.requests,
                    "exact_sha_actual_full_reads": strong.actual_full_reads,
                        "exact_sha_full_read_names": list(full_read_names),
                    "produced_complex_outputs": sum(
                        item.get("status") == "produced"
                        and item.get("observable_type") == "complex_context_sasa"
                        for item in result["analysis_outcomes"]
                    ),
                })
                return result
        finally:
            measuring = False

    monkeypatch.setattr(SASASurfaceGeometryValidator, "validate", counted_geometry)
    monkeypatch.setattr(StrongFileIdentityRegistry, "sha256", counted_sha)
    monkeypatch.setattr(standard, "run_standard_analyses", scoped_run)
    test_standard_routes_sasa_and_ligand_pose_metrics_to_v10_trajectories(tmp_path)
    first = snapshots[0]
    assert first["produced_complex_outputs"] == 3, first
    assert first["geometry_requests"] == 3, first
    assert first["common_geometry_executions"] == 1, first
    assert first["common_geometry_cache_hits"] == 2, first
    assert first["compactness_executions"] == 1, first
    assert first["exact_sha_requests"] == 75, first
    assert first["exact_sha_actual_full_reads"] == 4, first
    assert first["exact_sha_full_read_names"] == [
        "source.xtc", "coordinates.gro", "index.ndx", "sasa_analysis.trr",
    ], first


def test_sasa_validation_runtime_throttles_progress_and_polls_cancel() -> None:
    events: list[tuple[str, int, int]] = []
    checks = 0

    def check() -> None:
        nonlocal checks
        checks += 1

    runtime = SASAValidationRuntimeContext(
        cancel_check=check,
        progress_callback=lambda stage, current, total: events.append(
            (stage, current, total)
        ),
        min_emit_seconds=60.0,
        cancel_poll_frames=16,
    )
    runtime.check_cancelled()
    runtime.report("科学验证", 0, 10, force=True)
    for frame in range(1, 10_001):
        runtime.report("科学验证", frame, 10_000)
    runtime.report("科学验证", 10_000, 10_000, force=True)
    assert checks == 1
    assert len(events) == 2
    assert events[0] == ("科学验证", 0, 10)
    assert events[-1] == ("科学验证", 10_000, 10_000)


def test_cancelled_sasa_compactness_propagates_and_is_not_completed(tmp_path) -> None:
    import pytest
    from test_analysis_v11_sasa_ligand_policy import _evidence_for, _sasa_fixture, _spec
    from analysis.periodic_assembly import write_sasa_assembly_trajectory
    from analysis.scientific_validation import validate_scientific_evidence
    from workflow.errors import WorkflowCancelled

    topology, source = _sasa_fixture(tmp_path)
    spatial = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "cancelled-sasa.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[_spec("HEM", "cofactor", [3]), _spec("Ligand", "selected_ligand", [4, 5])],
        surface_atom_indices=[1, 2, 3, 4, 5],
    )
    checks = 0

    def cancel() -> None:
        nonlocal checks
        checks += 1
        if checks >= 2:
            raise WorkflowCancelled("stop requested")

    runtime = SASAValidationRuntimeContext(cancel_check=cancel, min_emit_seconds=60.0)
    with pytest.raises(WorkflowCancelled):
        validate_scientific_evidence(
            "sasa_compactness", _evidence_for(spatial), runtime_context=runtime,
        )
    assert checks >= 2


def test_analysis_progress_runner_keeps_command_denominator_for_validation() -> None:
    from analysis.standalone import AnalysisProgressRunner

    events: list[tuple[str, int, int]] = []
    wrapped = AnalysisProgressRunner(
        type("Runner", (), {})(), 54,
        lambda message, completed, total: events.append((message, completed, total)),
    )
    wrapped.completed = 37
    wrapped.report_scientific_validation("科学验证", 4250, 18_342)
    assert events[-1][1:] == (37, 54)
    assert "37/54" in events[-1][0]
    assert "4250/18342" in events[-1][0]
    wrapped.report_scientific_validation("验证孤立组分完整性", 16, 0)
    assert events[-1][1:] == (37, 54)
    assert "已检查 16 帧" in events[-1][0]
    wrapped.report_scientific_validation(
        "核对轨迹文件 SHA-256", 4 * 1024 ** 3, 8 * 1024 ** 3,
    )
    assert events[-1][1:] == (37, 54)
    assert "4.0/8.0 GiB" in events[-1][0]


def _real_spatial_evidence(tmp_path):
    from analysis.periodic_assembly import (
        surface_membership_hash, write_sasa_assembly_trajectory,
    )
    from test_analysis_v11_sasa_ligand_policy import _sasa_fixture, _spec

    topology, source = _sasa_fixture(tmp_path)
    spatial = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "keyed-sasa.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[
            _spec("HEM", "cofactor", [3]),
            _spec("Ligand", "selected_ligand", [4, 5]),
        ],
        surface_atom_indices=[1, 2, 3, 4, 5],
    )
    spatial["membership_sha256"] = surface_membership_hash([1, 2, 3, 4, 5])
    spatial["assembly_policy"] = {
        "status": "SUPPORTED", "policy": "multi_component_bound_complex",
    }
    return spatial


@pytest.mark.parametrize("mutation", [
    lambda value: value["surface_atom_indices"].__setitem__(0, 6),
    lambda value: value["components"][1]["atom_indices"].__setitem__(1, 6),
    lambda value: value["time_evidence"]["timestamps_ps"].__setitem__(1, 11.0),
    lambda value: value.__setitem__("temporal_status", "VALID"),
    lambda value: value["temporal_validation"].__setitem__("status", "VALID"),
    lambda value: value["frame_evidence"][1].__setitem__("time_ps", 11.0),
])
def test_common_spatial_key_rejects_changed_scientific_evidence(tmp_path, mutation) -> None:
    from analysis.scientific_validation import SASASpatialValidationMemo
    from workflow.file_identity import strong_file_identity_scope

    spatial = _real_spatial_evidence(tmp_path)
    with strong_file_identity_scope():
        original = SASASpatialValidationMemo._spatial_key(spatial)
        assert original is not None
        changed = deepcopy(spatial)
        mutation(changed)
        try:
            changed_key = SASASpatialValidationMemo._spatial_key(changed)
        except (OSError, TypeError, ValueError):
            changed_key = None
        assert changed_key != original


def test_cancelled_common_geometry_is_not_cached(tmp_path) -> None:
    from analysis.scientific_validation import (
        SASASpatialValidationMemo, _pass,
    )
    from workflow.errors import WorkflowCancelled
    from workflow.file_identity import strong_file_identity_scope

    spatial = _real_spatial_evidence(tmp_path)
    evidence = {"parameters": {
        "sasa_spatial_definition": spatial,
        "trajectory_parent_sha256": spatial["parent_sha256"],
    }}
    memo = SASASpatialValidationMemo()
    calls = 0

    def compute():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise WorkflowCancelled("stop requested")
        return _pass("completed")

    with strong_file_identity_scope():
        with pytest.raises(WorkflowCancelled):
            memo.validate_common_geometry(evidence, compute)
        assert memo.validate_common_geometry(evidence, compute).status.value == "SUCCESS"
        assert memo.validate_common_geometry(evidence, compute).status.value == "SUCCESS"
    assert calls == 2
    assert memo.common_geometry_actual_runs == 2
    assert memo.common_geometry_cache_hits == 1


def test_frame_mapping_cancellation_is_polled_and_propagated(tmp_path) -> None:
    from analysis.periodic_assembly import validate_sasa_frame_evidence
    from workflow.errors import WorkflowCancelled

    spatial = _real_spatial_evidence(tmp_path)
    checks = 0

    def cancel() -> None:
        nonlocal checks
        checks += 1
        if checks == 2:
            raise WorkflowCancelled("stop requested")

    runtime = SASAValidationRuntimeContext(cancel_check=cancel)
    with pytest.raises(WorkflowCancelled):
        validate_sasa_frame_evidence(spatial, runtime_context=runtime)
    assert checks == 2


def test_exact_sha_reports_complete_byte_progress_without_changing_digest(tmp_path) -> None:
    import hashlib
    from workflow.file_identity import exact_sha256, strong_file_identity_scope

    path = tmp_path / "large-trajectory.xtc"
    content = b"a" * (2 * 1024 * 1024 + 17)
    path.write_bytes(content)
    events: list[tuple[int, int]] = []
    with strong_file_identity_scope():
        digest = exact_sha256(path, progress_callback=lambda current, total: events.append((current, total)))
    assert digest == hashlib.sha256(content).hexdigest()
    assert events == [
        (1024 * 1024, len(content)),
        (2 * 1024 * 1024, len(content)),
        (len(content), len(content)),
    ]


def test_prevalidated_sasa_token_rejects_changed_observable_and_membership(tmp_path) -> None:
    from analysis.scientific_validation import (
        _pass, make_sasa_prevalidated_geometry,
        reuse_prevalidated_sasa_geometry,
    )
    from workflow.file_identity import strong_file_identity_scope

    spatial = _real_spatial_evidence(tmp_path)
    evidence = {"parameters": {
        "sasa_spatial_definition": spatial,
        "observable_definition_digest": "observable-a",
        "output_atom_indices": [1, 2],
    }}
    with strong_file_identity_scope():
        token = make_sasa_prevalidated_geometry(evidence, _pass("prevalidated"))
        assert token is not None
        changed_observable = deepcopy(evidence)
        changed_observable["parameters"]["observable_definition_digest"] = "observable-b"
        assert reuse_prevalidated_sasa_geometry(changed_observable, token) is None
        changed_membership = deepcopy(evidence)
        changed_membership["parameters"]["output_atom_indices"] = [1, 3]
        assert reuse_prevalidated_sasa_geometry(changed_membership, token) is None
        changed_spatial = deepcopy(evidence)
        changed_spatial["parameters"]["sasa_spatial_definition"]["surface_atom_indices"][0] = 6
        assert reuse_prevalidated_sasa_geometry(changed_spatial, token) is None


def test_completed_sasa_command_checkpoint_survives_cancelled_validation(tmp_path) -> None:
    import sys
    from analysis.scientific_validation import (
        _validate_sasa_compactness, sasa_spatial_validation_scope,
    )
    from analysis.standalone import _default_standalone_runner
    from workflow.errors import WorkflowCancelled
    from workflow.file_identity import strong_file_identity_scope

    spatial = _real_spatial_evidence(tmp_path)
    work = tmp_path / "command-work"
    work.mkdir()
    output = work / "sasa.xvg"
    counter = work / "executions.txt"
    command = [
        sys.executable, "-c",
        "from pathlib import Path; p=Path('executions.txt'); "
        "p.write_text(str(int(p.read_text())+1) if p.exists() else '1'); "
        "Path('sasa.xvg').write_text('0 1\\n')",
    ]
    runner_root = tmp_path / "standalone"
    first = _default_standalone_runner(runner_root).run(
        command, cwd=work, required_inputs=[spatial["path"]],
        expected_outputs=[output],
    )
    assert first.returncode == 0
    stop_requested = False
    stages = []

    def progress(stage: str, current: int, _total: int) -> None:
        nonlocal stop_requested
        stages.append((stage, current))
        if stage == "科学验证" and current == 0:
            stop_requested = True

    def cancel() -> None:
        if stop_requested:
            raise WorkflowCancelled("safe stop requested")

    evidence = {"parameters": {"sasa_assembly": spatial}}
    with strong_file_identity_scope(), sasa_spatial_validation_scope() as memo:
        runtime = SASAValidationRuntimeContext(
            cancel_check=cancel, progress_callback=progress,
        )
        with pytest.raises(WorkflowCancelled):
            _validate_sasa_compactness(evidence, runtime_context=runtime)
        assert memo.actual_runs == 1, stages
        assert memo.cache_hits == 0

        resumed_command = _default_standalone_runner(runner_root).run(
            command, cwd=work, required_inputs=[spatial["path"]],
            expected_outputs=[output],
        )
        assert resumed_command.returncode == 0
        assert "断点复用" in resumed_command.stdout
        completed = _validate_sasa_compactness(
            evidence, runtime_context=SASAValidationRuntimeContext(),
        )
        assert completed.code
        assert memo.actual_runs == 2
        assert memo.cache_hits == 0
    assert counter.read_text() == "1"


def test_vdw_warning_survives_real_sasa_outcome_and_detail(tmp_path, monkeypatch) -> None:
    import analysis.standard as standard
    from test_analysis_v10_periodic_assembly import (
        test_standard_routes_sasa_and_ligand_pose_metrics_to_v10_trajectories,
    )

    original_optional = standard._run_optional
    original_standard = standard.run_standard_analyses
    captured = []

    def warning_optional(*args, **kwargs):
        ok, error = original_optional(*args, **kwargs)
        command = args[1]
        if ok and len(command.argv) > 1 and command.argv[1] == "sasa":
            kwargs["diagnostics"]["stderr"] = "Could not find Van der Waals radius; guessed radius"
        return ok, error

    def capture_standard(*args, **kwargs):
        result = original_standard(*args, **kwargs)
        captured.append(result)
        return result

    monkeypatch.setattr(standard, "_run_optional", warning_optional)
    monkeypatch.setattr(standard, "run_standard_analyses", capture_standard)
    test_standard_routes_sasa_and_ligand_pose_metrics_to_v10_trajectories(tmp_path)
    result = captured[0]
    for outcome in result["analysis_outcomes"]:
        if outcome.get("analysis") != "sasa" or outcome.get("status") != "produced":
            continue
        verdict = outcome["scientific_validation"]
        assert verdict["status"] == "SUSPECT", outcome
        assert verdict["code"] == "SASA_RESULT_SUSPECT", outcome
        assert outcome["provenance"]["scientific_validation"] == verdict
        for path in outcome["outputs"]:
            assert result["provenance"][path]["scientific_validation"]["code"] == "SASA_RESULT_SUSPECT"
