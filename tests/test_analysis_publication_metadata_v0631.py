"""Runtime Path metadata must cross real publication without weakening JSON."""

import json
from pathlib import Path

import pytest

from analysis import pipeline, standalone as sa
from analysis.artifact_manifest import atomic_write_json
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.plan import build_realized_analysis_definition
from analysis.provenance import realized_analysis_definition_digest
from analysis.runtime_metadata import normalize_runtime_metadata
from test_analysis_trust_standalone_v0614 import _bundle_bytes, _patch_coordinator, _project, _TrustRunner
from test_analysis_trust_pipeline_v0614 import _setup


def test_realized_builder_path_matches_text_without_mutating_runtime():
    path = Path("processed/spatial/sasa.trr")
    raw = {"spatial_analysis": {"sasa_analysis_trajectory": path}}
    actual = build_realized_analysis_definition(planned={}, realized=raw)
    expected = build_realized_analysis_definition(
        planned={}, realized={"spatial_analysis": {"sasa_analysis_trajectory": str(path)}},
    )
    assert realized_analysis_definition_digest(actual) == realized_analysis_definition_digest(expected)
    assert raw["spatial_analysis"]["sasa_analysis_trajectory"] is path


def _spatial_paths(_gmx, _tpr, geometry, _reference, _index, output, *_a, **_k):
    output.mkdir(parents=True, exist_ok=True)
    path = output / "spatial.trr"
    path.write_bytes(geometry.read_bytes())
    _a[1].boundary.register_generated(path, parents=[geometry], role="synthetic_spatial")
    return {"sasa_analysis_trajectory": path, "receptor_relative_ligand_trajectory": path,
            "trajectory_roles": {}, "analysis_commands": {}}


@pytest.mark.parametrize("coordinator", ["standalone", "integrated"])
def test_real_report_and_trusted_publication_accept_spatial_paths(tmp_path, monkeypatch, coordinator):
    if coordinator == "standalone":
        _patch_coordinator(monkeypatch, report=False)
        monkeypatch.setattr(sa, "prepare_v10_spatial_analysis_trajectories", _spatial_paths)
        inputs, *_ = _project(tmp_path)
        root = tmp_path / "out"
        summary = sa.run_standalone_analysis(inputs, root, ["pca"], runner=_TrustRunner())
    else:
        config, store = _setup(tmp_path, monkeypatch)
        monkeypatch.setattr(pipeline, "prepare_v10_spatial_analysis_trajectories", _spatial_paths)
        summary = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
        root = tmp_path / "analysis"
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS", loaded.failure
    stored = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    assert isinstance(stored["spatial_analysis"]["sasa_analysis_trajectory"], str)
    for name in ("report_manifest.json", "MD_analysis_report_trace.json"):
        payload = json.loads((root / "report" / name).read_text(encoding="utf-8"))
        assert payload["result_set_digest"] == summary["result_set_digest"] == loaded.snapshot.result_set_digest
    assert (root / "report" / "MD_analysis_report.pdf").read_bytes().startswith(b"%PDF")


def test_global_writer_still_rejects_paths(tmp_path):
    with pytest.raises(TypeError, match="Unsupported JSON value"):
        atomic_write_json(tmp_path / "strict.json", {"path": Path("relative")})


class _BytesPath:
    def __fspath__(self):
        return b"relative"


@pytest.mark.parametrize("value", [object(), {"set"}, frozenset({"set"}), b"bytes",
                                    _BytesPath(), {1: "value"}, float("nan"), float("inf")])
def test_runtime_metadata_rejects_non_json_values(value):
    with pytest.raises((TypeError, ValueError)):
        normalize_runtime_metadata({"nested": [value]})


def test_runtime_metadata_copies_sequences_and_preserves_path_spelling():
    raw = {"nested": ({"path": Path("../unchanged/relative")},)}
    result = normalize_runtime_metadata(raw)
    assert result == {"nested": [{"path": str(raw["nested"][0]["path"])}]}
    result["nested"][0]["path"] = "changed"
    assert isinstance(raw["nested"][0]["path"], Path)


@pytest.mark.parametrize("previous", [False, True])
@pytest.mark.parametrize("phase", ["definition", "digest", "plan", "summary", "manifest", "mirror", "cache"])
def test_standalone_publication_failure_restores_bundle(tmp_path, monkeypatch, previous, phase):
    _patch_coordinator(monkeypatch, report=False)
    inputs, *_ = _project(tmp_path)
    root = tmp_path / "out"
    if previous:
        sa.run_standalone_analysis(inputs, root, ["pca"], runner=_TrustRunner())
        # Force a new scientific execution rather than a complete cache hit.
        (tmp_path / "traj.xtc").write_bytes(b"trajectory-v2")
    before = _bundle_bytes(root)
    cache = root / ".analysis_cache" / "analysis_manifest.json"
    cache_before = cache.read_bytes() if cache.is_file() else None
    plan_before = []
    render = sa.generate_scientific_report

    def capture_plan(*args, **kwargs):
        plan_path = root / "analysis_plan.json"
        plan_before.append(plan_path.read_bytes() if plan_path.is_file() else None)
        return render(*args, **kwargs)

    monkeypatch.setattr(sa, "generate_scientific_report", capture_plan)

    def fail(*_a, **_k):
        raise RuntimeError("injected publication failure")

    if phase == "definition":
        monkeypatch.setattr(sa, "build_realized_analysis_definition", fail)
    elif phase == "digest":
        monkeypatch.setattr(sa, "realized_analysis_definition_digest", fail)
    elif phase == "plan":
        original = sa.write_analysis_plan

        def fail_final_plan(path, payload):
            result = original(path, payload)
            if "realized_analysis_definition_digest" in payload:
                fail()
            return result

        monkeypatch.setattr(sa, "write_analysis_plan", fail_final_plan)
    elif phase == "summary":
        original = sa.atomic_write_json

        def fail_summary(path, payload):
            result = original(path, payload)
            if Path(path).name == "analysis_summary.json":
                fail()
            return result

        monkeypatch.setattr(sa, "atomic_write_json", fail_summary)
    else:
        name = {"manifest": "publish_manifest_revision", "mirror": "write_frozen_registry",
                "cache": "_write_analysis_cache"}[phase]
        original = getattr(sa, name)

        def fail_after_write(*args, **kwargs):
            original(*args, **kwargs)
            fail()

        monkeypatch.setattr(sa, name, fail_after_write)
    with pytest.raises(RuntimeError, match="injected publication failure"):
        sa.run_standalone_analysis(inputs, root, ["pca"], runner=_TrustRunner())
    assert _bundle_bytes(root) == before
    assert (cache.read_bytes() if cache.is_file() else None) == cache_before
    plan_path = root / "analysis_plan.json"
    if plan_before[0] is None:
        assert not plan_path.exists()
    else:
        assert plan_path.read_bytes() == plan_before[0]
    assert list((root / "analysis" / "pca").glob("*.xvg")), "Numerical checkpoints must survive"
