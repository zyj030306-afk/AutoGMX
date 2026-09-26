"""Reference identity is content-bound and gates cache reuse (spec §13–§19)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis.rmsd_identity import (
    effective_trajectory_identity, load_cached_reference, reference_identity,
    reusable_reference, tpr_policy_from_provenance, tpr_reference_identity,
)
from workflow.errors import ValidationError


def _trajectory(tmp_path: Path, payload: bytes = b"effective") -> Path:
    path = tmp_path / "md_fit.xtc"
    path.write_bytes(payload)
    return path


def _identity(tmp_path, payload: bytes = b"effective", **overrides):
    params = dict(requested_start_ps=None, requested_end_ps=None, frame_stride=1,
                  pbc_policy="whole-center", fit_policy="Backbone rot+trans")
    params.update(overrides)
    return effective_trajectory_identity(_trajectory(tmp_path, payload), **params)


def test_same_inputs_produce_the_same_identity(tmp_path):
    assert _identity(tmp_path) == _identity(tmp_path)


@pytest.mark.parametrize("overrides", [
    {"requested_start_ps": 50000.0},
    {"requested_end_ps": 100000.0},
    {"frame_stride": 10},
    {"pbc_policy": "nojump"},
    {"fit_policy": "Solute rot+trans"},
])
def test_every_policy_change_changes_identity(tmp_path, overrides):
    baseline = _identity(tmp_path)
    changed = _identity(tmp_path, **overrides)
    assert baseline != changed
    for key, value in overrides.items():
        assert changed[key] == value


def test_changed_trajectory_content_changes_identity(tmp_path):
    first = _identity(tmp_path)
    second = _identity(tmp_path, payload=b"different content")
    assert first["effective_trajectory_sha256"] != second["effective_trajectory_sha256"]


def test_unreadable_trajectory_blocks_rather_than_guessing(tmp_path):
    with pytest.raises(ValidationError, match="RMSD_REFERENCE_GENERATION_FAILED"):
        effective_trajectory_identity(
            tmp_path / "missing.xtc", requested_start_ps=None, requested_end_ps=None,
            frame_stride=1, pbc_policy="p", fit_policy="f")


def _manifest(tmp_path, identity, *, artifact=None, recorded_hash=None):
    artifact = artifact or _trajectory(tmp_path)
    import hashlib
    digest = recorded_hash or hashlib.sha256(artifact.read_bytes()).hexdigest()
    return {
        "reference_identity": identity,
        "reference_sha256": digest,
        "reference_artifact": str(artifact),
    }


def test_cache_reused_only_for_matching_identity_and_intact_artifact(tmp_path):
    artifact = tmp_path / "frame0.npz"
    artifact.write_bytes(b"reference bytes")
    cached = _manifest(tmp_path, "identity-A", artifact=artifact)
    assert reusable_reference(cached, expected_identity="identity-A", reference_path=artifact)
    assert not reusable_reference(cached, expected_identity="identity-B", reference_path=artifact)


def test_cache_rejected_when_artifact_bytes_changed(tmp_path):
    artifact = tmp_path / "frame0.npz"
    artifact.write_bytes(b"reference bytes")
    cached = _manifest(tmp_path, "identity-A", artifact=artifact)
    artifact.write_bytes(b"tampered")
    assert not reusable_reference(cached, expected_identity="identity-A", reference_path=artifact)


def test_cache_rejected_without_recorded_hash(tmp_path):
    cached = {"reference_identity": "identity-A", "reference_artifact": "x"}
    assert not reusable_reference(cached, expected_identity="identity-A")
    assert not reusable_reference(None, expected_identity="identity-A")
    assert not reusable_reference({}, expected_identity="identity-A")


def test_window_change_invalidates_a_cached_reference_end_to_end(tmp_path, monkeypatch):
    """Spec §16: 0–100 ns vs 50–100 ns must not reuse the same reference."""
    pytest.importorskip("MDAnalysis")
    import numpy as np
    import MDAnalysis as mda
    from analysis.trajectory import capture_effective_first_frame

    universe = mda.Universe.empty(3, trajectory=True)
    trajectory = tmp_path / "md_fit.trr"
    with mda.Writer(str(trajectory), n_atoms=3) as writer:
        for time in (0.0, 50000.0):
            universe.atoms.positions = np.zeros((3, 3), dtype=np.float32)
            universe.trajectory.ts.time = time
            writer.write(universe.atoms)

    wide = json.loads(capture_effective_first_frame(
        trajectory, tmp_path, requested_start_ps=0.0,
        requested_end_ps=100000.0).read_text(encoding="utf-8"))
    narrow = json.loads(capture_effective_first_frame(
        trajectory, tmp_path, requested_start_ps=50000.0,
        requested_end_ps=100000.0).read_text(encoding="utf-8"))
    assert wide["reference_identity"] != narrow["reference_identity"]
    assert wide["requested_start_ps"] == 0.0
    assert narrow["requested_start_ps"] == 50000.0


def test_same_window_reuses_the_cached_reference(tmp_path):
    pytest.importorskip("MDAnalysis")
    import numpy as np
    import MDAnalysis as mda
    from analysis.trajectory import capture_effective_first_frame

    universe = mda.Universe.empty(3, trajectory=True)
    trajectory = tmp_path / "md_fit.trr"
    with mda.Writer(str(trajectory), n_atoms=3) as writer:
        universe.trajectory.ts.time = 1000.0
        universe.atoms.positions = np.zeros((3, 3), dtype=np.float32)
        writer.write(universe.atoms)

    first = capture_effective_first_frame(trajectory, tmp_path, requested_start_ps=0.0)
    artifact = json.loads(first.read_text(encoding="utf-8"))["reference_artifact"]
    mtime = Path(artifact).stat().st_mtime_ns
    second = capture_effective_first_frame(trajectory, tmp_path, requested_start_ps=0.0)
    assert second == first
    assert Path(artifact).stat().st_mtime_ns == mtime  # not regenerated


def test_tpr_identity_uses_content_hash_not_path(tmp_path):
    tpr = tmp_path / "topol.tpr"
    tpr.write_bytes(b"fake tpr bytes")
    record = tpr_reference_identity(
        tpr, fit_group="Backbone", measurement_group="Backbone")
    assert record["reference_mode"] == "tpr"
    assert len(record["tpr_sha256"]) == 64
    assert str(tpr) not in record["reference_structure_identity"]
    other = tmp_path / "copy.tpr"
    other.write_bytes(b"fake tpr bytes")
    assert tpr_reference_identity(other, fit_group="Backbone",
                                  measurement_group="Backbone")["tpr_sha256"] == record["tpr_sha256"]


def test_tpr_identity_unknown_when_unreadable(tmp_path):
    record = tpr_reference_identity(
        tmp_path / "absent.tpr", fit_group="Backbone", measurement_group="Backbone")
    assert record["tpr_sha256"] is None
    assert record["reference_structure_identity"] == "tpr-reference-identity-unknown"


def test_historical_tpr_without_hash_is_flagged_unknown():
    assert tpr_policy_from_provenance({"reference_mode": "tpr"}) == "tpr_reference_identity_unknown"
    assert tpr_policy_from_provenance(
        {"reference_mode": "tpr", "tpr_sha256": "a" * 64}) is None
    assert tpr_policy_from_provenance(
        {"reference_mode": "tpr", "parameters": {"tpr_sha256": "b" * 64}}) is None
    assert tpr_policy_from_provenance({"reference_mode": "first_analyzed_frame"}) is None
