"""Equal-weight multi-replica ensemble analysis (v0.5.93)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest

from analysis import pipeline as analysis_pipeline
from analysis.ensemble import (
    EnsemblePlan,
    FrameRecord,
    ReplicaAnalysisInput,
    _boundary_payload,
    _kabsch_aligned,
    aggregate_endpoint_free_energy,
    cluster_common_projection,
    ensemble_analysis_options,
    equal_frame_indices,
    fit_common_pca,
    frame_records,
    validate_atom_identities,
    write_raw_replica_curves,
    write_raw_rmsd_rmsf,
)
from analysis.matrices import equal_mean_matrices, fisher_z_mean_dccm
from workflow.errors import ValidationError
from workflow.checkpoint import CheckpointStore


def _xvg(path: Path, rows: list[tuple[float, float]], *, ylabel: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'@ xaxis  label "Time (ps)"\n@ yaxis  label "{ylabel}"\n'
        + "".join(f"{x:g} {y:g}\n" for x, y in rows),
        encoding="utf-8",
    )
    return path


def test_multi_replica_defaults_to_equal_weight_ensemble() -> None:
    config = {"simulation": {"replicas": 3}, "analysis": {}}
    assert ensemble_analysis_options(config) == {
        "enabled": True,
        "generate_combined_trajectory": True,
        "weighting": "equal",
    }
    config["analysis"]["combine_replicates"] = False
    assert not ensemble_analysis_options(config)["enabled"]
    config["simulation"]["replicas"] = 1
    config["analysis"]["combine_replicates"] = True
    assert not ensemble_analysis_options(config)["enabled"]


def test_equal_sampling_uses_smallest_available_frame_count() -> None:
    indices = equal_frame_indices([11, 8, 5], max_frames=7)
    assert [len(item) for item in indices] == [5, 5, 5]
    assert indices[0][0] == 0 and indices[0][-1] == 10
    assert indices[2] == [0, 1, 2, 3, 4]
    assert all(values == sorted(set(values)) for values in indices)


def test_equal_sampling_obeys_explicit_frame_cap() -> None:
    indices = equal_frame_indices([100, 90, 80], max_frames=7)
    assert [len(item) for item in indices] == [7, 7, 7]
    assert all(values[0] == 0 for values in indices)
    assert [values[-1] for values in indices] == [99, 89, 79]


def test_equal_sampling_requires_two_frames_per_replica() -> None:
    with pytest.raises(ValidationError, match="at least two"):
        equal_frame_indices([4, 1, 4], max_frames=0)


def test_atom_identity_difference_blocks_ensemble() -> None:
    validate_atom_identities([
        [(1, "ALA", "N"), (1, "ALA", "CA")],
        [(1, "ALA", "N"), (1, "ALA", "CA")],
    ])
    with pytest.raises(ValidationError, match="atom identity"):
        validate_atom_identities([
            [(1, "ALA", "N"), (1, "ALA", "CA")],
            [(1, "ALA", "N"), (1, "GLY", "CA")],
        ])


def test_raw_rmsd_and_rmsf_keep_independent_curves(tmp_path: Path) -> None:
    rmsd = {
        replica: _xvg(
            tmp_path / f"replica_{replica:03d}" / "rmsd.xvg",
            [(0, 0.1 * replica), (1000, 0.2 * replica)],
            ylabel="RMSD (nm)",
        )
        for replica in (1, 2, 3)
    }
    outputs = write_raw_replica_curves(
        rmsd,
        tmp_path / "plots" / "rmsd_replicas_raw",
        title="Raw RMSD by independent replica",
        x_label="Time (ns)",
        y_label="RMSD (nm)",
        time_axis=True,
    )
    rows = list(csv.DictReader(Path(outputs["csv"]).open(encoding="utf-8")))
    assert {int(row["replica"]) for row in rows} == {1, 2, 3}
    assert len(rows) == 6
    assert all("mean" not in key.lower() for key in rows[0])
    assert Path(outputs["png"]).is_file()
    interpretation = json.loads(Path(outputs["analysis_json"]).read_text(encoding="utf-8"))
    assert interpretation["cross_replica_mean_drawn"] is False
    assert interpretation["statistics_unit"] == "independent production replica"


def test_raw_rmsf_rejects_different_residue_axes(tmp_path: Path) -> None:
    paths = {
        1: _xvg(tmp_path / "r1.xvg", [(1, 0.1), (2, 0.2)], ylabel="RMSF"),
        2: _xvg(tmp_path / "r2.xvg", [(1, 0.1), (3, 0.2)], ylabel="RMSF"),
    }
    with pytest.raises(ValidationError, match="x-axis"):
        write_raw_replica_curves(
            paths, tmp_path / "rmsf_replicas_raw",
            title="Raw RMSF", x_label="Residue", y_label="RMSF (nm)",
            require_same_x=True,
        )


def test_rmsf_mean_sd_is_separate_from_three_raw_curves(tmp_path: Path) -> None:
    roots = {}
    for replica in (1, 2, 3):
        root = tmp_path / f"replica_{replica:03d}"
        roots[replica] = root
        _xvg(
            root / "rmsd" / "receptor_backbone.xvg",
            [(0, 0.1 * replica), (1000, 0.2 * replica)], ylabel="RMSD (nm)",
        )
        _xvg(
            root / "rmsf" / "receptor_residue.xvg",
            [(1, 0.1 * replica), (2, 0.2 * replica)], ylabel="RMSF (nm)",
        )
    result = write_raw_rmsd_rmsf(roots, tmp_path / "plots")
    assert Path(result["rmsf"]["csv"]).name == "rmsf_replicas_raw.csv"
    assert Path(result["rmsf_replica_mean_sd"]["csv"]).name == "rmsf_replica_mean_sd.csv"
    assert result["rmsf_replica_mean_sd"]["n_replicas"] == 3


def test_dccm_is_fisher_z_averaged_per_replica() -> None:
    matrices = [
        np.array([[1.0, 0.5], [0.5, 1.0]]),
        np.array([[1.0, 0.0], [0.0, 1.0]]),
        np.array([[1.0, -0.5], [-0.5, 1.0]]),
    ]
    merged = fisher_z_mean_dccm(matrices)
    assert merged[0, 1] == pytest.approx(0.0, abs=1e-12)
    assert np.allclose(np.diag(merged), 1.0)


def test_matrix_shape_difference_is_rejected() -> None:
    with pytest.raises(ValueError, match="shape"):
        equal_mean_matrices([np.zeros((2, 2)), np.zeros((3, 3))])


def test_boundary_metadata_explicitly_denies_continuous_dynamics(tmp_path: Path) -> None:
    payload = {
        "schema_version": 1,
        "continuous_dynamics": False,
        "segments": [
            {"replica": 1, "start_frame": 0, "end_frame": 1},
            {"replica": 2, "start_frame": 2, "end_frame": 3},
            {"replica": 3, "start_frame": 4, "end_frame": 5},
        ],
    }
    path = tmp_path / "replica_boundaries.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    restored = json.loads(path.read_text(encoding="utf-8"))
    assert restored["continuous_dynamics"] is False
    assert restored["segments"][1]["start_frame"] == 2


def _plan(tmp_path: Path) -> EnsemblePlan:
    replicas = tuple(
        ReplicaAnalysisInput(
            replica=replica,
            topology=tmp_path / f"r{replica}.tpr",
            trajectory=tmp_path / f"r{replica}.xtc",
            energy=tmp_path / f"r{replica}.edr",
            analysis_root=tmp_path / f"analysis_r{replica}",
            summary=tmp_path / f"summary_r{replica}.json",
        )
        for replica in (1, 2, 3)
    )
    return EnsemblePlan(
        replicas=replicas,
        frame_indices=((0, 4), (1, 5), (2, 6)),
        frame_times_ps=((0.0, 10.0), (0.0, 10.0), (0.0, 10.0)),
        frames_per_replica=2,
        reference_structure=tmp_path / "em.gro",
        fit_selection="name CA",
        atom_identities=((1, "ALA", "CA"),),
        common_start_ps=0.0,
        common_end_ps=10.0,
        display_step_ps=10.0,
        config_fingerprint="abc",
    )


def test_frame_map_preserves_original_replica_and_monotonic_viewer_time(
    tmp_path: Path,
) -> None:
    records = frame_records(_plan(tmp_path))
    assert [record.replica for record in records] == [1, 1, 2, 2, 3, 3]
    assert [record.replica_frame for record in records] == [0, 4, 1, 5, 2, 6]
    assert [record.display_time_ps for record in records] == [0, 10, 20, 30, 40, 50]
    boundaries = _boundary_payload(records, 2)
    assert boundaries["continuous_dynamics"] is False
    assert boundaries["segments"][1]["start_frame"] == 2


def test_kabsch_alignment_recovers_common_reference() -> None:
    reference = np.array([
        [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ])
    rotation = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    mobile = reference @ rotation + np.array([8.0, -3.0, 2.0])
    aligned = _kabsch_aligned(mobile, reference, [0, 1, 2, 3])
    assert np.allclose(aligned, reference, atol=1e-10)


def test_common_pca_fits_one_basis_and_retains_every_frame() -> None:
    coordinates = np.array([
        [[0, 0, 0], [1, 0, 0]],
        [[0, 0, 0], [1, 0.1, 0]],
        [[0, 0, 0], [1, 0.2, 0]],
        [[0, 0, 0], [1, 0.3, 0]],
        [[0, 0, 0], [1, 0.4, 0]],
        [[0, 0, 0], [1, 0.5, 0]],
    ], dtype=float)
    result = fit_common_pca(coordinates)
    assert result["fit_count"] == 6
    assert result["projection"].shape[0] == 6
    assert result["components"].shape[0] >= 2


def test_common_clustering_is_deterministic() -> None:
    projection = np.array([
        [-2.0, -2.0], [-2.1, -2.0], [-1.9, -2.1],
        [2.0, 2.0], [2.1, 2.0], [1.9, 2.1],
    ])
    first = cluster_common_projection(projection, seed=13)
    second = cluster_common_projection(projection, seed=13)
    assert first["k"] == second["k"]
    assert np.array_equal(first["labels"], second["labels"])


def test_pipeline_runs_joint_stage_after_all_replica_summaries(
    tmp_path: Path, monkeypatch,
) -> None:
    config = {
        "simulation": {"replicas": 3},
        "analysis": {
            "combine_replicates": True,
            "generate_combined_replica_trajectory": True,
            "replica_weighting": "equal",
        },
    }

    class Runner:
        @staticmethod
        def raise_if_cancelled() -> None:
            return None

    def fake_replica(
        _project_root, _config, _runner, _gmx, _checkpoints, *,
        replica, analysis_root, plots_root, skip_free_energy=False,
    ):
        rmsd = analysis_root / "rmsd" / "receptor_backbone.xvg"
        _xvg(rmsd, [(0, replica * 0.1), (1000, replica * 0.2)], ylabel="RMSD")
        summary = {
            "replica_analyzed": replica,
            "standard": {"produced": [str(rmsd)]},
        }
        path = analysis_root / "analysis_summary.json"
        path.write_text(json.dumps(summary), encoding="utf-8")
        return summary

    calls: list[int] = []
    monkeypatch.setattr(analysis_pipeline, "_analyze_replica", fake_replica)
    monkeypatch.setattr(
        analysis_pipeline,
        "run_ensemble_analysis",
        lambda _root, _config, summaries, _runner, _checkpoints: (
            calls.append(len(summaries)) or {"status": "complete"}
        ),
    )
    result = analysis_pipeline.analyze_project(
        tmp_path, config, Runner(), "gmx", CheckpointStore(tmp_path, config),
    )
    assert calls == [3]
    assert result["ensemble_analysis"]["status"] == "complete"


def test_endpoint_free_energy_is_reduced_at_replica_level(tmp_path: Path) -> None:
    summaries = []
    for replica, value in enumerate((-20.0, -22.0, -18.0), 1):
        result = tmp_path / f"replica_{replica}.dat"
        result.write_text(
            f"DELTA TOTAL    {value:.3f}    2.0    0.1\n", encoding="utf-8",
        )
        summaries.append({
            "endpoint_free_energy": {
                "method": "MMGBSA", "outputs": [str(result)],
                "limitations": str(tmp_path / "INTERPRETATION.md"),
            }
        })
    aggregate = aggregate_endpoint_free_energy(summaries)
    assert aggregate["aggregate_delta_total"]["n_replicas"] == 3
    assert aggregate["aggregate_delta_total"]["mean_kcal_mol"] == pytest.approx(-20.0)
    assert aggregate["aggregate_delta_total"]["sample_standard_deviation_kcal_mol"] == pytest.approx(2.0)
