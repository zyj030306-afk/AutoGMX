"""XDR failures in optional animation output remain diagnosable and isolated."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import json
import sys

import pytest

from analysis.animation import AnimationUnavailable, generate_trajectory_animation
from analysis import standalone as standalone_module


def test_animation_open_xdr_error_becomes_structured_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "fitted.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")

    class BrokenUniverse:
        def __init__(self, *_args):
            raise RuntimeError("XDR read error = notfound")

    monkeypatch.setitem(sys.modules, "MDAnalysis", SimpleNamespace(Universe=BrokenUniverse))

    with pytest.raises(AnimationUnavailable) as caught:
        generate_trajectory_animation(topology, trajectory, tmp_path / "animation")

    error = caught.value
    assert error.stage == "open"
    assert error.trajectory == trajectory.resolve()
    assert "XDR read error = notfound" in error.error
    assert error.as_dict()["status"] == "unavailable"


def test_animation_frame_xdr_error_is_not_silently_skipped(tmp_path: Path) -> None:
    from analysis.animation import _read_frame_or_raise

    class BrokenTrajectory:
        def __getitem__(self, _index):
            raise RuntimeError("XDR read error = notfound")

    universe = SimpleNamespace(
        trajectory=BrokenTrajectory(),
    )

    # The explicit helper contract is what prevents an apparently complete
    # animation from being produced with missing frames.
    with pytest.raises(AnimationUnavailable, match="frame-scan"):
        _read_frame_or_raise(
            universe,
            7,
            stage="frame-scan",
            topology=tmp_path / "md.tpr",
            trajectory=tmp_path / "fitted.xtc",
        )


def test_unavailable_animation_cache_is_not_reused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "out"
    cache_dir = output_dir / ".analysis_cache"
    cache_dir.mkdir(parents=True)
    summary_path = output_dir / "analysis_summary.json"
    summary_path.write_text(json.dumps({
        "cache_signature": "sig",
        "trajectory_animation": {"status": "unavailable"},
    }), encoding="utf-8")
    payload = {"selected_analyses": ["trajectory_animation"]}
    (cache_dir / "analysis_manifest.json").write_text(json.dumps({
        "schema_version": standalone_module.ANALYSIS_CACHE_SCHEMA,
        "signature": "sig",
        "signature_payload": payload,
        "output_fingerprints": [{"path": str(summary_path.resolve())}],
    }), encoding="utf-8")
    monkeypatch.setattr(
        standalone_module,
        "output_fingerprints",
        lambda _paths: [{"path": str(summary_path.resolve())}],
    )

    assert standalone_module._load_complete_analysis_cache(
        output_dir, "sig", payload,
    ) is None
