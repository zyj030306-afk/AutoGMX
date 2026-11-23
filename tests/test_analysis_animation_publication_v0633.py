import json
from pathlib import Path

import pytest

from analysis import animation as animation_module
from analysis import pipeline, standalone as sa
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from test_analysis_trust_pipeline_v0614 import _setup
from test_analysis_trust_standalone_v0614 import _TrustRunner, _patch_coordinator, _project


def _fake_animation(output_dir: Path, *, missing_mp4: bool = False) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    mp4 = output_dir / "trajectory_overview.mp4"
    preview = output_dir / "trajectory_overview_preview.png"
    summary = output_dir / "trajectory_animation.json"
    if not missing_mp4:
        mp4.write_bytes(b"synthetic-mp4")
    preview.write_bytes(b"synthetic-png")
    summary.write_text(json.dumps({"signature": "synthetic", "rendered_frames": 2}), encoding="utf-8")
    return {
        "signature": "synthetic",
        "mp4": str(mp4),
        "preview": str(preview),
        "preview_files": [str(preview)],
        "summary_json": str(summary),
        "rendered_frames": 2,
        "reused_frames": 0,
        "fps": 20,
    }


def test_standalone_animation_is_published_as_current_result(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch, report=False)
    monkeypatch.setattr(
        animation_module,
        "generate_trajectory_animation",
        lambda _tpr, _trajectory, output_dir, **_kwargs: _fake_animation(Path(output_dir)),
    )
    inputs, *_ = _project(tmp_path)
    root = tmp_path / "out"

    summary = sa.run_standalone_analysis(
        inputs, root, ["pca", "trajectory_animation"],
        runner=_TrustRunner(), max_analysis_frames=0,
    )

    outcome = next(item for item in summary["analysis_outcomes"]
                   if item["analysis"] == "trajectory_animation")
    assert outcome["status"] == "produced"
    assert load_snapshot_or_legacy(root).snapshot.get("trajectory_animation::system").status.value == "SUCCESS"


def test_pipeline_animation_is_published_as_current_result(tmp_path, monkeypatch):
    config, store = _setup(tmp_path, monkeypatch)
    config["analysis"]["trajectory_animation"] = True
    monkeypatch.setattr(
        animation_module,
        "generate_trajectory_animation",
        lambda _tpr, _trajectory, output_dir, **_kwargs: _fake_animation(Path(output_dir)),
    )

    summary = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    root = tmp_path / "analysis"
    outcome = next(item for item in summary["standard"]["analysis_outcomes"]
                   if item["analysis"] == "trajectory_animation")
    assert outcome["status"] == "produced"
    assert load_snapshot_or_legacy(root).snapshot.get("trajectory_animation::system").status.value == "SUCCESS"


def test_pipeline_with_animation_disabled_has_no_animation_failure(tmp_path, monkeypatch):
    config, store = _setup(tmp_path, monkeypatch)
    config["analysis"]["trajectory_animation"] = False
    monkeypatch.setattr(
        animation_module, "generate_trajectory_animation",
        lambda *_args, **_kwargs: pytest.fail("disabled animation was run"),
    )
    summary = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert all(item["analysis"] != "trajectory_animation"
               for item in summary["standard"]["analysis_outcomes"])


def test_missing_current_animation_output_is_not_promoted(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch, report=False)
    monkeypatch.setattr(
        animation_module,
        "generate_trajectory_animation",
        lambda _tpr, _trajectory, output_dir, **_kwargs: _fake_animation(
            Path(output_dir), missing_mp4=True,
        ),
    )
    inputs, *_ = _project(tmp_path)
    root = tmp_path / "out"

    summary = sa.run_standalone_analysis(
        inputs, root, ["pca", "trajectory_animation"],
        runner=_TrustRunner(), max_analysis_frames=0,
    )

    outcome = next(item for item in summary["analysis_outcomes"]
                   if item["analysis"] == "trajectory_animation")
    assert outcome["status"] in {"failed", "invalid"}
    assert load_snapshot_or_legacy(root).snapshot.get("trajectory_animation::system").status.value != "SUCCESS"
