"""V14 sampling handoff and verified intermediate reuse regressions."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from analysis.trajectory import (
    _trajectory_role_evidence,
    actual_sampling_from_role_evidence,
    capture_effective_first_frame,
    prepare_heavy_analysis_trajectory,
    read_actual_sampling_evidence,
    validate_heavy_sampling_cap,
)
from workflow.errors import ValidationError
from workflow.checkpoint import output_fingerprints
from workflow.file_identity import (
    BoundedFileFingerprintRegistry,
    exact_sha256,
    strong_file_identity_scope,
    with_strong_file_identity_scope,
)
from analysis.fel_surface import (
    current_fel_surface_registry,
    fel_surface_scope,
    surface_from_coordinates,
)
from analysis.plotting import current_xvg_registry, parsed_xvg_scope, read_xvg
from workflow.system_builder import analysis_index_scope, read_index_atom_groups
from analysis.result_model import AnalysisStatus
from analysis.frame_sources import build_frame_sources
from analysis.reuse_context import write_reuse_summary
from analysis.standard import _command_trajectory_sha256
from analysis.first_frame_rmsd import (
    write_first_frame_rmsd,
    write_first_frame_rmsd_batch,
)
from analysis.scientific_validation import (
    SASASurfaceCompactnessValidator,
    ScientificValidationResult,
    _validate_sasa_compactness,
    _validate_sasa_frame_evidence,
    sasa_spatial_validation_scope,
    validate_component_whole_batch,
    validate_scientific_evidence,
)


class _RecordingRunner:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def run(self, command, **_kwargs) -> None:
        self.commands.append([str(item) for item in command])


def _inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    tpr, fitted, index = (
        tmp_path / name for name in ("md.tpr", "md_fit.xtc", "index.ndx")
    )
    for path in (tpr, fitted, index):
        path.write_bytes(b"fixture")
    return tpr, fitted, index


def test_canonical_stride_materializes_from_source_count_not_output_estimate(
    tmp_path: Path,
) -> None:
    tpr, fitted, index = _inputs(tmp_path)
    runner = _RecordingRunner()
    result = prepare_heavy_analysis_trajectory(
        "gmx", tpr, fitted, index, tmp_path / "heavy", {"System": 0}, runner,
        estimated_frames=4762, source_interval_frames=100_001,
        planned_stride=21, max_frames=5000,
    )
    assert result["frame_stride"] == 21
    assert result["estimated_input_frames"] == 100_001
    assert result["estimated_output_frames"] == 4762
    assert result["trajectory"] == tmp_path / "heavy" / "heavy_uniform.xtc"
    assert len(runner.commands) == 1
    assert runner.commands[0][runner.commands[0].index("-skip") + 1] == "21"


def test_canonical_stride_keeps_full_frame_zero_and_rejects_wrong_plan(
    tmp_path: Path,
) -> None:
    tpr, fitted, index = _inputs(tmp_path)
    runner = _RecordingRunner()
    full = prepare_heavy_analysis_trajectory(
        "gmx", tpr, fitted, index, tmp_path / "full", {"System": 0}, runner,
        estimated_frames=100_001, source_interval_frames=100_001,
        planned_stride=1, max_frames=0,
    )
    assert full["trajectory"] == fitted
    assert full["frame_stride"] == 1
    assert runner.commands == []
    with pytest.raises(ValueError, match="planned stride"):
        prepare_heavy_analysis_trajectory(
            "gmx", tpr, fitted, index, tmp_path / "wrong", {"System": 0}, runner,
            estimated_frames=4762, source_interval_frames=100_001,
            planned_stride=1, max_frames=5000,
        )


def test_materialized_frame_cap_fails_closed() -> None:
    heavy = {"sampling_policy": "capped", "max_frames": 5000,
             "frame_stride": 21, "shared": True}
    validate_heavy_sampling_cap(heavy, {"frame_count": 4762, "time_axis_status": "OK"})
    with pytest.raises(ValidationError, match="SAMPLING_EVIDENCE_UNAVAILABLE"):
        validate_heavy_sampling_cap(heavy, {"status": "UNAVAILABLE"})
    with pytest.raises(ValidationError, match="SAMPLING_CAP_NOT_REALIZED"):
        validate_heavy_sampling_cap(
            heavy, {"frame_count": 100_001, "time_axis_status": "OK"},
        )
    # A failed pre-inspection can select the full trajectory as a fallback,
    # but a positive requested cap still requires measured evidence.
    full_fallback = {"sampling_policy": "full", "max_frames": 5000}
    with pytest.raises(ValidationError, match="SAMPLING_EVIDENCE_UNAVAILABLE"):
        validate_heavy_sampling_cap(full_fallback, {"status": "UNAVAILABLE"})
    with pytest.raises(ValidationError, match="SAMPLING_CAP_NOT_REALIZED"):
        validate_heavy_sampling_cap(full_fallback, {"frame_count": 5001})


@pytest.mark.parametrize(
    "source_frames,cap,expected_stride,expected_output",
    [(100_001, 5000, 21, 4762), (10_001, 5000, 3, 3334), (3334, 1000, 4, 834)],
)
def test_sampling_plan_owner_and_both_entrypoint_handoffs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    source_frames: int, cap: int, expected_stride: int, expected_output: int,
) -> None:
    import sys
    from analysis import pipeline, standalone

    class FakeTrajectory:
        def __len__(self):
            return source_frames

        def close(self):
            pass

    monkeypatch.setitem(
        sys.modules, "MDAnalysis",
        SimpleNamespace(Universe=lambda *_args: SimpleNamespace(trajectory=FakeTrajectory())),
    )
    tpr, fitted, index = _inputs(tmp_path)
    plan = standalone.choose_analysis_sampling(tpr, fitted, cap)
    assert plan["source_interval_frame_count"] == source_frames
    assert plan["frame_stride"] == expected_stride
    assert plan["estimated_output_frames"] == expected_output
    for entrypoint in (standalone, pipeline):
        source = Path(entrypoint.__file__).read_text(encoding="utf-8")
        assert 'planned_stride=int(sampling.get("frame_stride", 1))' in source
        assert 'source_interval_frames=sampling.get("source_interval_frame_count"' in source
        runner = _RecordingRunner()
        heavy = prepare_heavy_analysis_trajectory(
            "gmx", tpr, fitted, index, tmp_path / entrypoint.__name__,
            {"System": 0}, runner,
            estimated_frames=plan["source_interval_frame_count"],
            source_interval_frames=plan["source_interval_frame_count"],
            planned_stride=plan["frame_stride"], max_frames=cap,
        )
        assert heavy["frame_stride"] == expected_stride
        assert heavy["estimated_output_frames"] == expected_output
        assert runner.commands[0][runner.commands[0].index("-skip") + 1] == str(expected_stride)


def test_sampling_plan_cache_uses_exact_input_content_identity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    import sys
    from analysis import standalone

    trajectory = tmp_path / "large.xtc"
    topology = tmp_path / "system.tpr"
    cache_path = tmp_path / "sampling.json"
    trajectory.write_bytes(b"a" * 4096)
    topology.write_bytes(b"tpr")
    frame_counts = iter((100_001, 200_001))
    reader_count = 0

    class FakeReader:
        def __init__(self, frame_count: int) -> None:
            self.frame_count = frame_count

        def __len__(self) -> int:
            return self.frame_count

        def close(self) -> None:
            pass

    def reader_factory(_path: str) -> FakeReader:
        nonlocal reader_count
        reader_count += 1
        return FakeReader(next(frame_counts))

    monkeypatch.setitem(sys.modules, "MDAnalysis", SimpleNamespace(
        coordinates=SimpleNamespace(core=SimpleNamespace(reader=reader_factory)),
    ))
    # Model a bounded checkpoint-fingerprint collision: identical size, mtime,
    # and sampled regions despite different interior content.
    monkeypatch.setattr(standalone, "output_fingerprints", lambda _paths: [{
        "path": str(trajectory.resolve()), "size": trajectory.stat().st_size,
        "mtime_ns": trajectory.stat().st_mtime_ns,
        "sha256": "unchanged-bounded-sample", "strategy": "sampled",
    }])

    first = standalone.choose_analysis_sampling(
        topology, trajectory, 5000, cache_path=cache_path,
    )
    old_stat = trajectory.stat()
    trajectory.write_bytes(b"b" * 4096)
    os.utime(trajectory, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))
    second = standalone.choose_analysis_sampling(
        topology, trajectory, 5000, cache_path=cache_path,
    )

    assert first["selected_interval_frames"] == 100_001
    assert second["selected_interval_frames"] == 200_001
    assert second["frame_stride"] == 41
    assert reader_count == 2


def test_exact_scientific_hash_reuses_only_unchanged_bytes(tmp_path: Path) -> None:
    path = tmp_path / "trajectory.xtc"
    path.write_bytes(b"a" * 2048)
    with strong_file_identity_scope() as registry:
        expected = hashlib.sha256(path.read_bytes()).hexdigest()
        assert [exact_sha256(path) for _ in range(5)] == [expected] * 5
        assert (registry.requests, registry.actual_full_reads, registry.cache_hits) == (5, 1, 4)
        path.write_bytes(b"b" * 2048)
        assert exact_sha256(path) == hashlib.sha256(path.read_bytes()).hexdigest()
        assert registry.actual_full_reads == 2
        registry.invalidate([path])
        assert exact_sha256(path) == hashlib.sha256(path.read_bytes()).hexdigest()
        assert registry.actual_full_reads == 3


def test_exact_hash_registry_detects_same_size_content_edit_with_restored_mtime(
    tmp_path: Path,
) -> None:
    path = tmp_path / "trajectory.xtc"
    path.write_bytes(b"AAAA")
    original = path.stat()
    with strong_file_identity_scope() as registry:
        assert exact_sha256(path) == hashlib.sha256(b"AAAA").hexdigest()
        path.write_bytes(b"BBBB")
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        assert exact_sha256(path) == hashlib.sha256(b"BBBB").hexdigest()
        assert registry.actual_full_reads == 2


def test_aligned_time_axis_and_first_frame_reuse_preserve_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    mda = pytest.importorskip("MDAnalysis")
    universe = mda.Universe.empty(3, trajectory=True)
    trajectory = tmp_path / "aligned.trr"
    with mda.Writer(str(trajectory), n_atoms=3) as writer:
        for frame, time_ps in enumerate((10.0, 20.0, 30.0)):
            universe.atoms.positions = np.asarray(
                [[0, 0, 0], [1, 0, 0], [0, 1 + frame, 0]], dtype=np.float32,
            )
            universe.trajectory.ts.time = time_ps
            writer.write(universe.atoms)

    real_reader = mda.coordinates.core.reader
    opens: list[str] = []

    def counted_reader(*args, **kwargs):
        opens.append(str(args[0]))
        return real_reader(*args, **kwargs)

    monkeypatch.setattr(mda.coordinates.core, "reader", counted_reader)
    with strong_file_identity_scope() as registry:
        aligned = _trajectory_role_evidence(
            trajectory, role="aligned", source_sha256="source-digest",
        )
        assert aligned["time_axis_status"] == "OK"
        derived = actual_sampling_from_role_evidence(
            trajectory, aligned, expected_stride=1,
        )
        assert len(opens) == 1  # role evidence already scanned every timestamp
        old = read_actual_sampling_evidence(trajectory, expected_stride=1)
        assert derived.as_dict() == old.as_dict()

        optimized_path = capture_effective_first_frame(
            trajectory, tmp_path / "optimized", requested_start_ps=10.0,
            pbc_policy="whole-nojump-center", fit_policy="Backbone rot+trans",
            aligned_evidence=aligned,
        )
        legacy_path = capture_effective_first_frame(
            trajectory, tmp_path / "baseline", requested_start_ps=10.0,
            pbc_policy="whole-nojump-center", fit_policy="Backbone rot+trans",
        )
        assert registry.actual_full_reads == 1
    optimized = json.loads(optimized_path.read_text(encoding="utf-8"))
    legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
    for key in (
        "effective_trajectory_sha256", "reference_identity", "first_frame_sha256",
        "frame_sequence_identity", "actual_first_frame_time_ps", "actual_last_frame_time_ps",
        "frame_count", "atom_count",
    ):
        assert optimized[key] == legacy[key]
    with np.load(optimized["reference_artifact"]) as new, np.load(legacy["reference_artifact"]) as old:
        for key in ("positions", "time_ps", "dimensions"):
            np.testing.assert_array_equal(new[key], old[key])


@pytest.mark.parametrize("size,limit", [(64, 128), (1024, 128)])
def test_bounded_fingerprint_serialization_and_invalidation(
    tmp_path: Path, size: int, limit: int,
) -> None:
    path = tmp_path / "trajectory.xtc"
    path.write_bytes(os.urandom(size))
    registry = BoundedFileFingerprintRegistry()
    old = output_fingerprints([path], full_hash_limit=limit, sample_size=32)
    assert registry.fingerprints([path], full_hash_limit=limit, sample_size=32) == old
    assert registry.fingerprints([path], full_hash_limit=limit, sample_size=32) == old
    assert (registry.actual_reads, registry.cache_hits) == (1, 1)
    path.write_bytes(os.urandom(size + 1))
    assert registry.fingerprints([path], full_hash_limit=limit, sample_size=32) == output_fingerprints(
        [path], full_hash_limit=limit, sample_size=32,
    )
    assert registry.actual_reads == 2


def test_sasa_spatial_memo_shares_only_unchanged_spatial_artifacts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from analysis import periodic_assembly, scientific_validation

    paths = [tmp_path / name for name in ("sasa.xtc", "geometry.xtc", "md.tpr")]
    for path in paths:
        path.write_bytes(b"spatial fixture")
    frame_evidence = [
        {"frame": frame, "coordinates": [float(frame), 1.0, 2.0]}
        for frame in range(10_000)
    ]
    spatial = {
        "path": str(paths[0]), "source_path": str(paths[1]),
        "topology_path": str(paths[2]),
        "membership_sha256": periodic_assembly.surface_membership_hash([1, 2, 3]),
        "surface_atom_indices": [1, 2, 3],
        "trajectory_role": "SASAAnalysisTrajectory",
        "policy": "PER_FRAME_NEAREST_IMAGE_ASSEMBLY",
        "image_policy_id": "PER_FRAME_NEAREST_IMAGE_ASSEMBLY",
        "mapping_description": "per-frame nearest-image assembly",
        "component_image_reference": {"reference": "receptor"},
        "assembly_policy": {"status": "SUPPORTED", "policy": "single_bound_complex"},
        "compactness_validation_policy": "representative-contact-v1",
        "surface_atom_count": 3,
        "anchor_components": [{
            "component_id": "Protein", "role": "receptor_anchor", "atom_count": 1,
            "atom_indices": [1],
            "membership_sha256": periodic_assembly.surface_membership_hash([1]),
        }],
        "components": [{
            "component_id": "Ligand_A", "role": "selected_ligand", "atom_count": 2,
            "atom_indices": [2, 3],
            "membership_sha256": periodic_assembly.surface_membership_hash([2, 3]),
            "representative_atom_indices": [2],
        }],
        "component_atom_counts": {"Protein": 1, "Ligand_A": 2},
        "component_topology_validation": {
            "status": "VALID", "code": "SASA_COMPONENT_TOPOLOGY_VALID",
            "allows_scientific_interpretation": True,
            "topology_evidence": {"Ligand_A": {"translation_coherent": True}},
        },
        "atom_count": 3, "atom_identity_sha256": "d" * 64,
        "atom_order_sha256": "e" * 64, "source_frame_count": 10_000,
        "frame_evidence": frame_evidence,
        "time_evidence": {
            "status": "OK", "frame_count": 10_000,
            "time_axis_status": "strictly_increasing", "median_dt_ps": 1.0,
            "timestamps_ps": list(range(10_000)),
        },
        "continuity_validation": {
            "status": "NOT_APPLICABLE",
            "code": "PERIODIC_IMAGE_CONTINUITY_NOT_APPLICABLE",
            "allows_scientific_interpretation": False,
            "ambiguous_frames": [], "frame_mapping_sha256": "f" * 64,
            "jump_diagnostics": frame_evidence,
        },
        "component_frame_evidence": {"Ligand_A": frame_evidence},
        "geometry_validation_status": "VALID", "internal_geometry_status": "VALID",
        "sha256": "1" * 64, "source_sha256": "2" * 64,
        "topology_sha256": "3" * 64, "file_mtime_ns": paths[0].stat().st_mtime_ns,
    }
    spatial["continuity_validation"]["frame_mapping_sha256"] = hashlib.sha256(
        json.dumps(frame_evidence, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    calls: list[str] = []
    frame_calls: list[str] = []
    serialized_payloads: list[object] = []

    real_dumps = scientific_validation.json.dumps

    def guarded_dumps(value, *args, **kwargs):
        def assert_compact(item):
            if isinstance(item, dict):
                assert not {"frame_evidence", "jump_diagnostics", "component_frame_evidence"} & item.keys()
                for child in item.values():
                    assert_compact(child)
            elif isinstance(item, (list, tuple)):
                for child in item:
                    assert_compact(child)

        assert_compact(value)
        serialized_payloads.append(value)
        return real_dumps(value, *args, **kwargs)

    def fake_validate(_self, evidence):
        calls.append(str(evidence["parameters"].get("output_selection")))
        return ScientificValidationResult(
            AnalysisStatus.SUCCESS, "SASA_SURFACE_SPATIALLY_ASSEMBLED", "valid",
        )

    def fake_frame_validate(_spatial):
        frame_calls.append("shared")
        return {"status": "VALID", "code": "SASA_SPATIAL_EVIDENCE_VALID"}

    monkeypatch.setattr(scientific_validation.json, "dumps", guarded_dumps)
    monkeypatch.setattr(SASASurfaceCompactnessValidator, "validate", fake_validate)
    monkeypatch.setattr(periodic_assembly, "validate_sasa_frame_evidence", fake_frame_validate)
    with strong_file_identity_scope(), sasa_spatial_validation_scope() as memo:
        for output in ("Complex", "Protein", "Ligand_A", "Ligand_B"):
            evidence = {"parameters": {"sasa_assembly": spatial,
                                       "output_selection": output}}
            assert _validate_sasa_frame_evidence(spatial)["status"] == "VALID"
            assert _validate_sasa_compactness(evidence).status is AnalysisStatus.SUCCESS
        assert calls == ["Complex"]
        assert (memo.requests, memo.actual_runs, memo.cache_hits) == (4, 1, 3)
        assert frame_calls == ["shared"]
        assert (
            memo.frame_evidence_requests,
            memo.frame_evidence_actual_runs,
            memo.frame_evidence_cache_hits,
        ) == (4, 1, 3)
        assert len(serialized_payloads) >= 8
        paths[1].write_bytes(b"different geometry bytes")
        _validate_sasa_frame_evidence(spatial)
        _validate_sasa_compactness({"parameters": {"sasa_assembly": spatial,
                                                   "output_selection": "Protein"}})
        assert memo.actual_runs == 2
        assert memo.frame_evidence_actual_runs == 2
        spatial["membership_sha256"] = "4" * 64
        _validate_sasa_frame_evidence(spatial)
        _validate_sasa_compactness({"parameters": {"sasa_assembly": spatial,
                                                   "output_selection": "Protein"}})
        assert memo.actual_runs == 3
        assert memo.frame_evidence_actual_runs == 3
        paths[0].write_bytes(b"different materialized SASA bytes")
        _validate_sasa_frame_evidence(spatial)
        _validate_sasa_compactness({"parameters": {"sasa_assembly": spatial,
                                                   "output_selection": "Protein"}})
        assert memo.actual_runs == 4
        assert memo.frame_evidence_actual_runs == 4
        paths[2].write_bytes(b"different topology bytes")
        _validate_sasa_frame_evidence(spatial)
        _validate_sasa_compactness({"parameters": {"sasa_assembly": spatial,
                                                   "output_selection": "Protein"}})
        assert memo.actual_runs == 5
        assert memo.frame_evidence_actual_runs == 5


def test_sasa_spatial_memo_fails_closed_without_frame_mapping_digest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    paths = [tmp_path / name for name in ("sasa.xtc", "geometry.xtc", "md.tpr")]
    for path in paths:
        path.write_bytes(b"spatial fixture")
    spatial = {
        "path": str(paths[0]), "source_path": str(paths[1]),
        "topology_path": str(paths[2]), "membership_sha256": "a" * 64,
        "continuity_validation": {},
    }
    calls: list[None] = []

    def fake_validate(_self, _evidence):
        calls.append(None)
        return ScientificValidationResult(
            AnalysisStatus.SUCCESS, "SASA_SURFACE_SPATIALLY_ASSEMBLED", "valid",
        )

    monkeypatch.setattr(SASASurfaceCompactnessValidator, "validate", fake_validate)
    with strong_file_identity_scope(), sasa_spatial_validation_scope() as memo:
        for _ in range(2):
            _validate_sasa_compactness({"parameters": {"sasa_assembly": spatial}})
        assert len(calls) == 2
        assert (memo.requests, memo.actual_runs, memo.cache_hits) == (2, 2, 0)


def test_first_frame_rmsd_batch_matches_individual_series(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    mda = pytest.importorskip("MDAnalysis")
    real_universe = mda.Universe
    reference = np.array([
        [0, 0, 0], [2, 0, 0], [0, 2, 0], [1, 1, 3], [3, 2, 1],
    ], dtype=np.float32)
    frames = np.stack([reference.copy() for _ in range(4)])
    frames[1:, 4, 0] += np.array([1, 2, 3], dtype=np.float32)
    frames[2:, 3, 1] += 0.2
    opens: list[str] = []

    def universe_factory(*_args):
        opens.append("open")
        universe = real_universe.empty(5, trajectory=True)
        universe.add_TopologyAttr("masses", [12, 14, 16, 32, 15])
        universe.load_new(frames, order="fac", dt=20)
        return universe

    monkeypatch.setattr(mda, "Universe", universe_factory)
    index = tmp_path / "index.ndx"
    index.write_text(
        "[ Backbone ]\n1 2 3\n[ Complex ]\n1 2 3 4 5\n"
        "[ C-alpha ]\n2 3 4\n", encoding="utf-8",
    )
    requests = [
        (tmp_path / "batch" / "backbone.xvg", "Backbone", "Backbone"),
        (tmp_path / "batch" / "complex.xvg", "Backbone", "Complex"),
        (tmp_path / "batch" / "calpha.xvg", "C-alpha", "C-alpha"),
    ]
    stats: dict[str, int] = {}
    batched = write_first_frame_rmsd_batch(
        tmp_path / "topol.tpr", tmp_path / "effective.xtc", index,
        requests, telemetry=stats,
    )
    assert len(opens) == 1
    assert stats["rmsd_trajectory_passes"] == 1
    assert stats["rmsd_requested_series"] == 3
    assert stats["rmsd_shared_fit_transform_count"] == len(frames)
    for output, fit, measure in requests:
        old_output = tmp_path / "sequential" / output.name
        old = write_first_frame_rmsd(
            tmp_path / "topol.tpr", tmp_path / "effective.xtc", index,
            old_output, fit, measure,
        )
        np.testing.assert_allclose(
            np.loadtxt(output, comments="@"),
            np.loadtxt(old_output, comments="@"), rtol=0, atol=1e-12,
        )
        assert batched[output] == old


def test_index_snapshot_preserves_one_based_order_and_copy_isolation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "analysis_index.ndx"
    path.write_text(
        "[ Protein ]\n1 2\n[ Ligand ]\n4 5\n[ Protein ]\n2 3\n",
        encoding="utf-8",
    )
    with strong_file_identity_scope(), analysis_index_scope() as registry:
        first = read_index_atom_groups(path)
        assert first == {"Protein": [1, 2, 3], "Ligand": [4, 5]}
        first["Protein"].append(99)
        assert read_index_atom_groups(path) == {"Protein": [1, 2, 3], "Ligand": [4, 5]}
        snapshot = registry.snapshot(path)
        assert snapshot.group_order == ("Protein", "Ligand")
        assert snapshot.group_sizes == (3, 2)
        assert (registry.actual_parses, registry.cache_hits) == (1, 2)
        path.write_text("[ Protein ]\n7\n", encoding="utf-8")
        assert read_index_atom_groups(path) == {"Protein": [7]}
        assert registry.actual_parses == 2


def test_component_whole_batch_matches_independent_verdicts(
    tmp_path: Path,
) -> None:
    mda = pytest.importorskip("MDAnalysis")
    universe = mda.Universe.empty(
        4, n_residues=2, atom_resindex=[0, 0, 1, 1], trajectory=True,
    )
    universe.add_TopologyAttr("names", ["C1", "C2", "N1", "N2"])
    universe.add_TopologyAttr("resnames", ["LGA", "LGB"])
    universe.add_TopologyAttr("resids", [1, 2])
    universe.dimensions = [10, 10, 10, 90, 90, 90]
    universe.atoms.positions = [[0, 0, 0], [1, 0, 0], [2, 2, 0], [8, 2, 0]]
    topology, trajectory = tmp_path / "whole.gro", tmp_path / "whole.trr"
    universe.atoms.write(str(topology))
    with mda.Writer(str(trajectory), n_atoms=4) as writer:
        for frame in range(2):
            universe.trajectory.ts.time = float(frame)
            writer.write(universe.atoms)
    index = tmp_path / "index.ndx"
    index.write_text("[ Ligand_A ]\n1 2\n[ Ligand_B ]\n3 4\n", encoding="utf-8")
    rows = [{"parameters": {
        "selection": name, "index_path": str(index),
        "topology_path": str(topology), "trajectory_path": str(trajectory),
        "trajectory_role": "geometry", "atom_indices": indices,
    }} for name, indices in (("Ligand_A", [1, 2]), ("Ligand_B", [3, 4]))]
    old = [validate_scientific_evidence("component_whole", row) for row in rows]
    telemetry: dict[str, int] = {}
    new = validate_component_whole_batch(rows, telemetry=telemetry)
    assert [(item.status, item.code) for item in new] == [
        (item.status, item.code) for item in old
    ]
    assert new[0].status is AnalysisStatus.SUCCESS
    assert new[1].code == "COMPONENT_NOT_WHOLE"
    assert new[0].details == old[0].details
    assert telemetry == {
        "component_whole_requested_components": 2,
        "component_whole_geometry_passes": 1,
    }


def test_analysis_entry_scope_includes_fel_and_xvg() -> None:
    @with_strong_file_identity_scope
    def probe() -> tuple[bool, bool]:
        return current_fel_surface_registry() is not None, current_xvg_registry() is not None

    assert probe() == (True, True)
    with strong_file_identity_scope():
        assert probe() == (True, True)
    assert current_fel_surface_registry() is None
    assert current_xvg_registry() is None


def test_fel_surface_matches_legacy_plot_and_basin_math_and_is_definition_scoped(
    tmp_path: Path,
) -> None:
    from analysis.energy_landscape import boltzmann_free_energy

    source = tmp_path / "pc1_pc2.xvg"
    second = tmp_path / "second.xvg"
    source.write_text("0 -1 0\n1 -1 0\n2 1 2\n3 2 3\n", encoding="utf-8")
    second.write_text("0 1\n1 1\n2 3\n3 4\n", encoding="utf-8")
    x, y = np.array([-1., -1., 1., 2.]), np.array([0., 0., 2., 3.])
    old_basin = boltzmann_free_energy(x, y, bins=12, temperature_K=310.)
    hist, old_xedges, old_yedges = np.histogram2d(x, y, bins=12, density=True)
    old_plot = np.full(hist.shape, np.nan)
    occupied = hist > 0
    old_plot[occupied] = -0.008314462618 * 310. * np.log(
        hist[occupied] / hist[occupied].max()
    )
    with strong_file_identity_scope(), fel_surface_scope() as registry:
        first = surface_from_coordinates(
            x, y, source=source, x_column=1, y_column=2,
            bins=12, temperature_K=310.,
        )
        same = surface_from_coordinates(
            x.copy(), y.copy(), source=source, x_column=1, y_column=2,
            bins=12, temperature_K=310.,
        )
        assert same is first
        for actual, expected in zip(
            (first.free_energy, first.xedges, first.yedges), old_basin, strict=True,
        ):
            np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-12, equal_nan=True)
        np.testing.assert_allclose(first.free_energy, old_plot, rtol=0, atol=1e-12, equal_nan=True)
        np.testing.assert_array_equal(first.xedges, old_xedges)
        np.testing.assert_array_equal(first.yedges, old_yedges)
        with pytest.raises(ValueError):
            first.free_energy[0, 0] = 99.
        variants = (
            {"bins": 10}, {"temperature_K": 300.}, {"x_column": 0},
            {"y_column": 1}, {"second_source": second},
        )
        for change in variants:
            params = dict(source=source, x_column=1, y_column=2,
                          bins=12, temperature_K=310.)
            params.update(change)
            assert surface_from_coordinates(x, y, **params) is not first
        assert surface_from_coordinates(
            x + 0.1, y, source=source, x_column=1, y_column=2,
            bins=12, temperature_K=310.,
        ) is not first
        assert (registry.requests, registry.actual_computations, registry.cache_hits) == (8, 7, 1)
        source.write_text("0 -2 0\n1 -1 0\n2 1 2\n3 2 3\n", encoding="utf-8")
        assert surface_from_coordinates(
            x, y, source=source, x_column=1, y_column=2,
            bins=12, temperature_K=310.,
        ) is not first


def test_real_plot_and_basin_consumers_share_only_identical_fel_surface(
    tmp_path: Path,
) -> None:
    from analysis.energy_landscape import analyze_energy_landscape
    from analysis.plotting import free_energy_landscape

    source = tmp_path / "pc1_pc2.xvg"
    source.write_text(
        "".join(
            f"{index} {np.sin(index / 4):.8f} {np.cos(index / 5):.8f}\n"
            for index in range(40)
        ), encoding="utf-8",
    )
    with strong_file_identity_scope(), parsed_xvg_scope(), fel_surface_scope() as registry:
        plots = free_energy_landscape(source, tmp_path / "plot" / "fel", 300.0)
        basins = analyze_energy_landscape(
            source, tmp_path / "basin" / "fel", temperature_K=300.0,
        )
        assert plots and basins["n_frames"] == 40
        assert (registry.requests, registry.actual_computations, registry.cache_hits) == (2, 1, 1)
        analyze_energy_landscape(
            source, tmp_path / "changed" / "fel", temperature_K=310.0,
        )
        assert registry.actual_computations == 2


def test_xvg_parse_registry_is_copy_on_read_and_invalidates_on_edit(tmp_path: Path) -> None:
    source = tmp_path / "series.xvg"
    source.write_text('@ title "Series"\n0 1\n1 2\n', encoding="utf-8")
    baseline = read_xvg(source)
    with parsed_xvg_scope() as registry:
        one = read_xvg(source)
        one["columns"][1][0] = 999.
        one["diagnostics"]["parsed_rows"] = 999
        two = read_xvg(source)
        assert two == baseline
        assert (registry.requests, registry.actual_parses, registry.cache_hits) == (2, 1, 1)
        source.write_text('@ title "Series"\n0 3\n1 4\n', encoding="utf-8")
        assert read_xvg(source)["columns"][1] == [3., 4.]
        assert registry.actual_parses == 2


def test_report_frame_sources_keep_heavy_and_geometry_distinct(tmp_path: Path) -> None:
    root = tmp_path
    roles = {
        "geometry": {"path": str(root / "geometry.xtc"), "sha256": "geometry-sha",
                     "frame_count": 100_001, "time_axis_status": "OK"},
        "aligned": {"path": str(root / "aligned.xtc"), "sha256": "aligned-sha",
                    "frame_count": 100_001, "time_axis_status": "OK"},
        "SASAAnalysisTrajectory": {
            "path": str(root / "sasa.xtc"), "sha256": "sasa-sha",
            "frame_count": 100_001, "time_axis_status": "OK",
        },
    }
    heavy = {"trajectory": str(root / "heavy.xtc"), "sampling_policy": "capped",
             "estimated_output_frames": 4762,
             "actual_sampling": {"frame_count": 4762, "time_axis_status": "OK"}}
    outcomes = [
        {"analysis": "pca", "target": "projection", "status": "produced"},
        {"analysis": "dccm", "target": "calpha", "status": "produced"},
        {"analysis": "residue_contact_matrix", "target": "protein", "status": "produced"},
        {"analysis": "rmsd", "target": "receptor", "status": "produced"},
        {"analysis": "sasa", "target": "complex", "status": "produced"},
        {"analysis": "free_energy_basins", "target": "PC1-PC2", "status": "produced"},
    ]
    projection = root / "pc1_pc2.xvg"
    rows = build_frame_sources(outcomes, roles, heavy, projection_source=projection)
    by_name = {row["analysis"]: row for row in rows}
    for name in ("pca", "dccm", "free_energy_basins"):
        assert by_name[name]["trajectory_path"] == str((root / "heavy.xtc").resolve())
        assert by_name[name]["actual_frame_count"] == 4762
        assert by_name[name]["sampling_policy"] == "capped"
    assert by_name["free_energy_basins"]["derived_source"] == str(projection)
    assert by_name["residue_contact_matrix"]["trajectory_role"] == "geometry"
    assert by_name["residue_contact_matrix"]["actual_frame_count"] == 100_001
    assert by_name["rmsd"]["trajectory_path"] == str((root / "aligned.xtc").resolve())
    assert by_name["sasa"]["trajectory_path"] == str((root / "sasa.xtc").resolve())
    heavy["actual_sampling"] = {"status": "UNAVAILABLE"}
    unknown = build_frame_sources(outcomes, roles, heavy)
    assert next(row for row in unknown if row["analysis"] == "pca")["actual_frame_count"] is None


def test_reuse_summary_exposes_required_hit_and_uninstrumented_counters() -> None:
    from analysis.reuse_context import collect_reuse_counters

    runner = SimpleNamespace(
        bounded_fingerprint_registry=BoundedFileFingerprintRegistry(),
        command_invocations=7,
        external_command_launches=5,
        command_checkpoint_hits=2,
    )
    with (
        strong_file_identity_scope() as exact,
        sasa_spatial_validation_scope() as spatial,
        analysis_index_scope() as index,
        parsed_xvg_scope() as xvg,
        fel_surface_scope() as fel,
    ):
        exact.requests, exact.actual_full_reads = 4, 1
        exact.cache_hits, exact.bytes_read = 3, 4096
        runner.bounded_fingerprint_registry.requests = 6
        runner.bounded_fingerprint_registry.actual_reads = 2
        runner.bounded_fingerprint_registry.cache_hits = 4
        runner.bounded_fingerprint_registry.bytes_read = 2048
        spatial.requests, spatial.actual_runs, spatial.cache_hits = 3, 1, 2
        spatial.frame_evidence_requests = 3
        spatial.frame_evidence_actual_runs = 1
        spatial.frame_evidence_cache_hits = 2
        index.requests, index.actual_parses, index.cache_hits = 5, 1, 4
        xvg.requests, xvg.actual_parses, xvg.cache_hits = 8, 2, 6
        fel.requests, fel.actual_computations, fel.cache_hits = 3, 1, 2

        counters = collect_reuse_counters(runner, {
            "rmsd_reuse_counters": {
                "rmsd_requested_series": 3,
                "rmsd_trajectory_passes": 1,
                "rmsd_shared_fit_transform_count": 4,
            },
            "component_whole_counters": {
                "component_whole_requested_components": 2,
                "component_whole_geometry_passes": 1,
            },
        })

    expected = (
        "exact_sha_cache_hits", "bounded_fingerprint_cache_hits",
        "trajectory_metadata_requests", "trajectory_metadata_actual_scans",
        "trajectory_metadata_cache_hits", "ndx_parse_requests", "ndx_actual_parses",
        "ndx_cache_hits", "sasa_spatial_validation_actual_runs",
        "sasa_spatial_validation_cache_hits", "sasa_frame_evidence_actual_runs",
        "sasa_frame_evidence_cache_hits", "rmsd_shared_fit_transform_count",
        "xvg_cache_hits", "fel_surface_cache_hits", "complete_analysis_cache_hit",
    )
    assert all(key in counters for key in expected)
    assert counters["exact_sha_cache_hits"] == 3
    assert counters["bounded_fingerprint_cache_hits"] == 4
    assert counters["trajectory_metadata_requests"] is None
    assert counters["trajectory_metadata_actual_scans"] is None
    assert counters["trajectory_metadata_cache_hits"] is None
    assert counters["ndx_cache_hits"] == 4
    assert counters["sasa_spatial_validation_cache_hits"] == 2
    assert counters["sasa_frame_evidence_actual_runs"] == 1
    assert counters["sasa_frame_evidence_cache_hits"] == 2
    assert counters["rmsd_shared_fit_transform_count"] == 4
    assert counters["xvg_cache_hits"] == 6
    assert counters["fel_surface_cache_hits"] == 2
    assert counters["complete_analysis_cache_hit"] is False


def test_scientific_report_ignores_frame_sources_without_frozen_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from analysis import scientific_report
    from analysis.result_model import AnalysisResult
    from analysis.result_registry import AnalysisResultRegistry

    registry = AnalysisResultRegistry("run-v14", "execution-v14")
    registry.register(AnalysisResult(
        "pca", "projection", "run-v14", "execution-v14",
        AnalysisStatus.SUCCESS, statistics={"n_frames": 4762},
    ))
    snapshot = registry.freeze()
    monkeypatch.setattr(scientific_report, "_write_pdf", lambda *_args: None)
    sources = [{
        "analysis": "pca", "target": "projection", "status": "produced",
        "trajectory_role": "aligned", "trajectory_path": "heavy.xtc",
        "trajectory_sha256": "known-sha", "actual_frame_count": None,
        "sampling_policy": "capped", "derived_source": None,
    }]
    report = scientific_report.generate_scientific_report(
        tmp_path, {}, ["pca"], {"frame_sources": sources}, [],
        result_snapshot=snapshot,
    )
    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    frame_record = json.loads(Path(report["frame_sources"]).read_text(encoding="utf-8"))
    assert "指标实际轨迹来源" in markdown
    assert "未知/未记录" in markdown
    assert "heavy.xtc" not in markdown
    assert "report_evidence_missing" in frame_record["reason"]
    assert frame_record["frame_sources"] == []


def test_reuse_summary_records_physical_counters_not_estimates(tmp_path: Path) -> None:
    source = tmp_path / "series.xvg"
    source.write_text("0 1\n1 2\n", encoding="utf-8")
    runner = SimpleNamespace(
        bounded_fingerprint_registry=BoundedFileFingerprintRegistry(),
        command_invocations=3, external_command_launches=2,
        command_checkpoint_hits=1,
    )
    with strong_file_identity_scope(), parsed_xvg_scope(), fel_surface_scope():
        assert read_xvg(source) == read_xvg(source)
        assert exact_sha256(source) == exact_sha256(source)
        path, counters = write_reuse_summary(tmp_path, runner, {
            "rmsd_reuse_counters": {"rmsd_requested_series": 3,
                                    "rmsd_trajectory_passes": 1},
        })
    assert json.loads(path.read_text(encoding="utf-8")) == counters
    assert counters["exact_sha_actual_full_reads"] == 1
    assert counters["xvg_actual_parses"] == 1
    assert counters["rmsd_trajectory_passes"] == 1
    assert counters["command_checkpoint_hits"] == 1
    assert counters["trajectory_metadata_full_scans"] is None


def test_heavy_command_identity_uses_materialized_input_not_full_aligned_role(
    tmp_path: Path,
) -> None:
    fitted = tmp_path / "fitted.xtc"
    heavy = tmp_path / "heavy_uniform.xtc"
    fitted.write_bytes(b"full fitted frames")
    heavy.write_bytes(b"capped heavy frames")
    aligned_role = {"path": str(fitted), "sha256": hashlib.sha256(fitted.read_bytes()).hexdigest()}
    with strong_file_identity_scope():
        assert _command_trajectory_sha256(fitted, aligned_role) == aligned_role["sha256"]
        assert _command_trajectory_sha256(heavy, aligned_role) == hashlib.sha256(heavy.read_bytes()).hexdigest()
        assert _command_trajectory_sha256(heavy, aligned_role) != aligned_role["sha256"]
