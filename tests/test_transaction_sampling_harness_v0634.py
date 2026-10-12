"""Sentinel transaction fixtures must never ask the real XTC reader for evidence."""

import hashlib
import json

import pytest

from analysis import pipeline, standalone, trajectory
from analysis.input_binding import AnalysisInputContractError
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from test_analysis_trust_pipeline_v0614 import _setup
from test_analysis_trust_standalone_v0614 import (
    _bundle_bytes, _patch_coordinator, _project, _run, _TrustRunner,
)


@pytest.fixture
def forbidden_reader(monkeypatch):
    import MDAnalysis as mda

    calls = []

    def forbidden(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("transaction fixture tried real XTC reader")

    monkeypatch.setattr(mda.coordinates.core, "reader", forbidden)
    return calls


def _assert_unavailable(root):
    plan = json.loads((root / "analysis_plan.json").read_text(encoding="utf-8"))
    for record in (plan["actual_sampling"], plan["heavy_analysis_sampling"]["actual_sampling"]):
        assert record["status"] == "UNAVAILABLE"
        assert record["reason"] == "transaction sentinel fixture: actual sampling unavailable"
        assert "actual_timestamps_ps" not in record
        assert "frame_count" not in record
    return plan


def test_standalone_sampling_stays_unknown_and_transaction_publishes(
    tmp_path, monkeypatch, forbidden_reader,
):
    summary = _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS", loaded.failure
    assert loaded.snapshot.result_set_digest == summary["trust_snapshot"]["result_set_digest"]
    plan = _assert_unavailable(root)
    sampling = plan["sampling"]
    assert sampling["mode"] == "full" and sampling["frame_stride"] == 1
    for field in ("original_total_frames", "original_frames", "selected_interval_frames",
                  "source_interval_frame_count", "estimated_analyzed_frames", "estimated_output_frames",
                  "trajectory_start_ps", "trajectory_end_ps"):
        assert sampling[field] is None
    assert sampling["cache_hit"] is False
    assert forbidden_reader == []


@pytest.mark.parametrize("order", ["pipeline_only", "standalone_then_pipeline", "pipeline_then_standalone"])
def test_pipeline_simulated_plan_is_preserved_and_transaction_publishes(
    tmp_path, monkeypatch, forbidden_reader, order,
):
    if order == "standalone_then_pipeline":
        _patch_coordinator(monkeypatch)
    config, store = _setup(tmp_path, monkeypatch)
    if order == "pipeline_then_standalone":
        _patch_coordinator(monkeypatch)
    summary = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    root = tmp_path / "analysis"
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS", loaded.failure
    assert loaded.snapshot.result_set_digest == summary["trust_snapshot"]["result_set_digest"]
    plan = _assert_unavailable(root)
    assert plan["sampling"]["selected_interval_frames"] == 200
    assert plan["sampling"]["estimated_analyzed_frames"] == 200
    assert forbidden_reader == []


@pytest.mark.parametrize("coordinator", [standalone, pipeline], ids=["standalone", "pipeline"])
def test_helper_restores_direct_alias_and_dynamic_import(monkeypatch, coordinator, forbidden_reader):
    from transaction_sampling import patch_unavailable_transaction_sampling

    original_reader = trajectory.read_actual_sampling_evidence
    original_alias = coordinator.read_actual_sampling_evidence
    original_roles = trajectory.actual_sampling_from_role_evidence
    with monkeypatch.context() as scoped:
        patch_unavailable_transaction_sampling(scoped, coordinator)
        # This import is deliberately performed after patching, like standard's
        # PCA fallback. The coordinator also retains a separately imported alias.
        from analysis.trajectory import read_actual_sampling_evidence

        for reader in (read_actual_sampling_evidence, coordinator.read_actual_sampling_evidence):
            with pytest.raises(OSError, match="transaction sentinel fixture: actual sampling unavailable"):
                reader("sentinel.xtc")
        assert trajectory.actual_sampling_from_role_evidence is original_roles
    assert trajectory.read_actual_sampling_evidence is original_reader
    assert coordinator.read_actual_sampling_evidence is original_alias
    assert forbidden_reader == []


def test_standalone_planned_unknown_keeps_requested_window(tmp_path, monkeypatch, forbidden_reader):
    _patch_coordinator(monkeypatch)
    record = standalone.choose_analysis_sampling(
        tmp_path / "sentinel.tpr", tmp_path / "sentinel.xtc", 75,
        start_ps=10.0, end_ps=40.0,
    )
    assert record["requested_max_frames"] == 75
    assert (record["start_ps"], record["end_ps"]) == (10.0, 40.0)
    assert record["inspection_method"] == "transaction sentinel fixture: sampling unavailable"
    assert record["warning"] == "transaction sentinel fixture: sampling unavailable"
    assert forbidden_reader == []


def test_combined_helpers_restore_planned_chooser_and_reader_aliases(tmp_path, monkeypatch, forbidden_reader):
    chooser = standalone.choose_analysis_sampling
    reader = trajectory.read_actual_sampling_evidence
    standalone_alias = standalone.read_actual_sampling_evidence
    pipeline_alias = pipeline.read_actual_sampling_evidence
    with monkeypatch.context() as scoped:
        _setup(tmp_path, scoped)
        simulated = standalone.choose_analysis_sampling
        _patch_coordinator(scoped)
        assert standalone.choose_analysis_sampling is simulated
        assert simulated(None, None, 0)["selected_interval_frames"] == 200
    assert standalone.choose_analysis_sampling is chooser
    assert trajectory.read_actual_sampling_evidence is reader
    assert standalone.read_actual_sampling_evidence is standalone_alias
    assert pipeline.read_actual_sampling_evidence is pipeline_alias
    assert forbidden_reader == []


def test_role_hash_validation_still_rejects_changed_sentinel(tmp_path, monkeypatch, forbidden_reader):
    from transaction_sampling import patch_unavailable_transaction_sampling

    path = tmp_path / "sentinel.xtc"
    path.write_bytes(b"role sentinel")
    role = {"role": "aligned", "path": str(path),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "frame_count": 0, "actual_timestamps_ps": []}
    original_roles = trajectory.actual_sampling_from_role_evidence
    hashes = []
    real_hash = trajectory.exact_sha256

    def checked_hash(value):
        hashes.append(value)
        return real_hash(value)

    monkeypatch.setattr(trajectory, "exact_sha256", checked_hash)
    patch_unavailable_transaction_sampling(monkeypatch, standalone)
    # An empty sequence gives no validated trajectory or time axis. Only the
    # actual-file hash gate is under test; the sentinel must fall back after change.
    path.write_bytes(b"changed role sentinel")
    with pytest.raises(OSError, match="transaction sentinel fixture"):
        original_roles(path, role)
    assert hashes == [path]
    assert trajectory.actual_sampling_from_role_evidence is original_roles
    assert forbidden_reader == []


@pytest.mark.parametrize("coordinator", ["standalone", "pipeline"])
@pytest.mark.parametrize("failure", ["render", "source_mutation"])
def test_isolated_sampling_preserves_old_bundle_on_transaction_failure(
    tmp_path, monkeypatch, forbidden_reader, coordinator, failure,
):
    if coordinator == "standalone":
        summary = _run(tmp_path, monkeypatch)
        module = standalone
        root = tmp_path / "out"
        inputs, _tpr, source, _gro = _project(tmp_path)
        run = lambda: standalone.run_standalone_analysis(
            inputs, root, ["pca", "free_energy_landscape", "free_energy_basins"], runner=_TrustRunner(),
        )
        source.write_bytes(b"new execution sentinel")
    else:
        config, store = _setup(tmp_path, monkeypatch)
        _patch_coordinator(monkeypatch)
        monkeypatch.setattr(pipeline, "generate_scientific_report", standalone.generate_scientific_report)
        module = pipeline
        root = tmp_path / "analysis"
        run = lambda: pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
        summary = run()
        monkeypatch.setattr(pipeline, "_load_resumable_replica_summary", lambda *_a, **_k: None)
        from workflow.simulation import production_files

        source = production_files(tmp_path, config, 1)[1]
    before = _bundle_bytes(root)
    render = module.generate_scientific_report

    def fail_report(*args, **kwargs):
        result = render(*args, **kwargs)
        if failure == "render":
            raise OSError("sampling harness injected report failure")
        source.write_bytes(b"changed during transaction")
        return result

    monkeypatch.setattr(module, "generate_scientific_report", fail_report)
    expected_error = OSError if failure == "render" else AnalysisInputContractError
    expected_message = "sampling harness injected report failure" if failure == "render" else "INPUT_CHANGED_DURING_RUN"
    with pytest.raises(expected_error, match=expected_message):
        run()
    assert _bundle_bytes(root) == before
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS", loaded.failure
    assert loaded.snapshot.result_set_digest == summary["trust_snapshot"]["result_set_digest"]
    assert forbidden_reader == []
