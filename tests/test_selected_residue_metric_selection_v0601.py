"""Metric and frame-window contract for selected residues (AutoGMX 0.6.01)."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pytest

import analysis.residue_dynamics as residue_dynamics_module
from analysis.residue_dynamics import (
    RESIDUE_DYNAMICS_METRICS,
    ValidationError,
    _selected_frame_indices,
    analyze_selected_residues,
    build_residue_dynamics_signature,
    run_residue_dynamics,
    write_residue_dynamics_outputs,
)
from analysis.residue_dynamics_plotting import plot_residue_dynamics
from analysis.residue_selection import DihedralDefinition, ResidueCatalog
from selected_residue_v0601_helpers import (
    install_fake_mdanalysis,
    make_catalog,
    make_frames,
    make_request,
    make_rmsd_result,
)


def test_metric_contract_is_canonical_and_deduplicated(tmp_path) -> None:
    narrowed = make_request(tmp_path, metrics=("rmsf", "rmsd", "rmsf"))
    assert narrowed.metrics == ("rmsd", "rmsf")
    assert RESIDUE_DYNAMICS_METRICS == (
        "rmsd",
        "rmsf",
        "com_displacement",
        "dihedrals",
    )


def test_omitted_metrics_keep_legacy_all_metric_behavior(tmp_path) -> None:
    assert make_request(tmp_path).metrics == RESIDUE_DYNAMICS_METRICS


def test_unknown_metric_is_rejected(tmp_path) -> None:
    with pytest.raises(ValidationError, match="未知的重点残基指标"):
        make_request(tmp_path, metrics=("radius",))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"start_ns": -0.1}, "起始时间"),
        ({"start_ns": float("nan")}, "起始时间"),
        ({"start_ns": 1.0, "end_ns": 1.0}, "结束时间"),
        ({"start_ns": 1.0, "end_ns": 0.5}, "结束时间"),
        ({"end_ns": float("inf")}, "结束时间"),
        ({"max_analysis_frames": -1}, "最大分析帧数"),
        ({"max_analysis_frames": 1.5}, "最大分析帧数"),
    ],
)
def test_invalid_frame_window_fields_are_rejected(tmp_path, changes, message) -> None:
    with pytest.raises(ValidationError, match=message):
        make_request(tmp_path, **changes)


def test_selected_frame_indices_respect_window_and_uniform_cap(tmp_path) -> None:
    bounded = make_request(
        tmp_path,
        start_ns=0.002,
        end_ns=0.009,
        max_analysis_frames=4,
    )
    assert _selected_frame_indices(np.arange(11, dtype=float), bounded) == (
        2,
        4,
        7,
        9,
    )


def test_frame_selection_zero_cap_keeps_all_bounded_frames(tmp_path) -> None:
    bounded = make_request(tmp_path, start_ns=0.001, end_ns=0.003)
    assert _selected_frame_indices([0.0, 1.0, 2.0, 3.0, 4.0], bounded) == (
        1,
        2,
        3,
    )


def test_frame_selection_rejects_invalid_or_empty_times(tmp_path) -> None:
    request = make_request(tmp_path, start_ns=1.0)
    with pytest.raises(ValidationError, match="时间范围"):
        _selected_frame_indices([0.0, 500.0], request)
    with pytest.raises(ValidationError, match="轨迹时间"):
        _selected_frame_indices([0.0, float("nan")], make_request(tmp_path))


def test_empty_metrics_require_interactions(tmp_path) -> None:
    with pytest.raises(ValidationError, match="至少选择一个"):
        make_request(tmp_path, metrics=(), analyze_interactions=False)
    assert make_request(
        tmp_path,
        metrics=(),
        analyze_interactions=True,
    ).metrics == ()


def _catalog_with_angle() -> ResidueCatalog:
    catalog = make_catalog()
    selected = replace(
        catalog.entries[1],
        dihedrals=(DihedralDefinition("phi", (0, 4, 5, 6)),),
    )
    return ResidueCatalog(
        (catalog.entries[0], selected),
        catalog.topology_atom_count,
        catalog.chain_source,
        catalog.warning,
    )


def _forbidden(label: str):
    def fail(*_args, **_kwargs):
        raise AssertionError(f"unrequested calculator ran: {label}")

    return fail


@pytest.mark.parametrize(
    ("metric", "expected_columns", "expect_timeseries", "expect_rmsf"),
    [
        ("rmsd", {"rmsd_nm", "rmsd_angstrom"}, True, False),
        (
            "com_displacement",
            {"com_displacement_nm", "com_displacement_angstrom"},
            True,
            False,
        ),
        ("rmsf", set(), False, True),
        ("dihedrals", {"phi_deg", "phi_unwrapped_deg"}, True, False),
    ],
)
def test_numerical_pass_runs_only_requested_metric_family(
    tmp_path,
    monkeypatch,
    metric,
    expected_columns,
    expect_timeseries,
    expect_rmsf,
) -> None:
    install_fake_mdanalysis(
        monkeypatch,
        make_frames(),
        np.arange(5, dtype=float),
    )
    if metric != "rmsf":
        monkeypatch.setattr(
            residue_dynamics_module._WelfordState,
            "empty",
            classmethod(_forbidden("rmsf")),
        )
    if metric not in {"rmsd", "com_displacement"}:
        monkeypatch.setattr(
            residue_dynamics_module,
            "_distance_pair_from_angstrom",
            _forbidden("distance"),
        )
    if metric != "com_displacement":
        monkeypatch.setattr(
            residue_dynamics_module,
            "_heavy_masses",
            _forbidden("center of mass"),
        )
    if metric != "dihedrals":
        monkeypatch.setattr(
            residue_dynamics_module,
            "calculate_dihedral_degrees",
            _forbidden("dihedrals"),
        )

    result = analyze_selected_residues(
        make_request(
            tmp_path,
            catalog=_catalog_with_angle(),
            metrics=(metric,),
        )
    )

    assert bool(result.timeseries_rows) is expect_timeseries
    assert bool(result.rmsf_rows) is expect_rmsf
    assert result.metadata["requested_metrics"] == [metric]
    if result.timeseries_rows:
        metric_columns = set(result.timeseries_rows[0]) - {
            "frame_index",
            "frame_number",
            "time_ps",
            "time_ns",
            "residue_key",
            "chain_label",
            "resname",
            "resid",
        }
        if metric == "dihedrals":
            assert expected_columns <= metric_columns
            assert not any(column.startswith("rmsd") for column in metric_columns)
            assert not any(
                column.startswith("com_displacement") for column in metric_columns
            )
        else:
            assert metric_columns == expected_columns

    output_summary = write_residue_dynamics_outputs(result, tmp_path / "outputs")
    if expect_timeseries:
        csv_columns = Path(output_summary["timeseries_csv"]).read_text(
            encoding="utf-8"
        ).splitlines()[0].split(",")
        assert expected_columns <= set(csv_columns)
        if metric != "rmsd":
            assert "rmsd_nm" not in csv_columns
        if metric != "com_displacement":
            assert "com_displacement_nm" not in csv_columns
        if metric != "dihedrals":
            assert "phi_deg" not in csv_columns
    else:
        assert output_summary["timeseries_csv"] is None
    if expect_rmsf:
        assert Path(output_summary["rmsf_csv"]).is_file()
    else:
        assert output_summary["rmsf_csv"] is None


def test_analysis_uses_window_cap_and_first_bounded_reference(
    tmp_path,
    monkeypatch,
) -> None:
    universe = install_fake_mdanalysis(
        monkeypatch,
        make_frames(),
        np.arange(5, dtype=float),
    )
    result = analyze_selected_residues(
        make_request(
            tmp_path,
            metrics=("rmsd",),
            start_ns=0.001,
            end_ns=0.004,
            max_analysis_frames=2,
        )
    )

    assert [row["frame_index"] for row in result.timeseries_rows] == [1, 4]
    assert result.reference.frame_index == 1
    assert result.reference.frame_number == 2
    assert result.metadata["selected_frame_indices"] == [1, 4]
    assert result.metadata["frame_count"] == 2
    assert result.metadata["trajectory_frame_count"] == 5
    assert result.metadata["every_stored_frame"] is False
    assert result.metadata["start_ns"] == 0.001
    assert result.metadata["end_ns"] == 0.004
    assert result.metadata["max_analysis_frames"] == 2
    assert universe.trajectory.visits[-2:] == [1, 4]


def test_rmsd_only_writes_only_rmsd_csv_columns_and_figures(tmp_path) -> None:
    rmsd_result = make_rmsd_result()
    stale_rmsf = tmp_path / "data" / "selected_residue_rmsf.csv"
    stale_rmsf.parent.mkdir(parents=True)
    stale_rmsf.write_text("stale", encoding="utf-8")

    summary = write_residue_dynamics_outputs(rmsd_result, tmp_path)
    header = Path(summary["timeseries_csv"]).read_text(
        encoding="utf-8"
    ).splitlines()[0]
    assert "rmsd_nm" in header
    assert "com_displacement_nm" not in header
    assert summary["rmsf_csv"] is None
    assert not stale_rmsf.exists()

    outputs = plot_residue_dynamics(rmsd_result, tmp_path / "plots")
    names = {path.name for path in outputs}
    assert "rmsd_nm.png" in names
    assert not any(name.startswith("rmsf_") for name in names)
    assert not any(name.startswith("com_displacement_") for name in names)


@pytest.mark.parametrize("metric", ("rmsd", "com_displacement"))
def test_each_distance_metric_has_three_units_and_four_formats(
    tmp_path, metric
) -> None:
    result = make_rmsd_result()
    if metric == "com_displacement":
        rows = tuple(
            {
                **{
                    key: value
                    for key, value in row.items()
                    if not key.startswith("rmsd")
                },
                "com_displacement_nm": 0.2,
            }
            for row in result.timeseries_rows
        )
        result = replace(
            result,
            timeseries_rows=rows,
            metadata={**result.metadata, "requested_metrics": [metric]},
        )
    outputs = plot_residue_dynamics(result, tmp_path / "plots")
    expected = {
        f"{metric}_{variant}.{suffix}"
        for variant in ("nm", "angstrom", "dual_unit")
        for suffix in ("png", "svg", "pdf", "tiff")
    }
    assert expected <= {path.name for path in outputs}


def test_plot_rebuild_removes_unrequested_stale_metric_files(tmp_path) -> None:
    plots = tmp_path / "plots"
    stale_paths = (
        plots / "combined" / "rmsf_nm.png",
        plots / "combined" / "com_displacement_nm.png",
        plots / "by_residue" / "residue_1" / "phi_raw.png",
    )
    for path in stale_paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"stale")

    outputs = plot_residue_dynamics(make_rmsd_result(), plots)

    assert outputs
    assert all(not path.exists() for path in stale_paths)
    assert {path.stem for path in outputs} <= {
        "rmsd_nm",
        "rmsd_angstrom",
        "rmsd_dual_unit",
    }


def test_one_plot_failure_preserves_other_formats_and_records_failed_paths(
    tmp_path,
    monkeypatch,
) -> None:
    def partially_failing_save(_figure, output_base):
        if Path(output_base).name == "rmsd_angstrom":
            raise OSError("simulated one-figure failure")
        path = Path(output_base).with_suffix(".png")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"plot")
        return [path]

    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting._save_figure",
        partially_failing_save,
    )
    warnings: list[str] = []
    failed: list[str] = []
    outputs = plot_residue_dynamics(
        make_rmsd_result(),
        tmp_path / "plots",
        warnings=warnings,
        failed_plot_paths=failed,
    )

    assert {path.name for path in outputs} == {
        "rmsd_nm.png",
        "rmsd_dual_unit.png",
    }
    assert len(failed) == 8  # combined + one residue, four formats each
    assert all("rmsd_angstrom" in path for path in failed)
    assert "simulated one-figure failure" in "\n".join(warnings)


def test_manifest_signature_and_request_payload_include_metric_window_identity(
    tmp_path,
) -> None:
    result = make_rmsd_result()
    metadata = {
        **result.metadata,
        "start_ns": 1.25,
        "end_ns": 4.5,
        "max_analysis_frames": 17,
        "selected_frame_indices": [2, 8, 14],
        "frame_count": 3,
        "trajectory_frame_count": 20,
    }
    narrowed = replace(result, metadata=metadata)
    summary = write_residue_dynamics_outputs(narrowed, tmp_path / "out")
    manifest = json.loads(Path(summary["manifest"]).read_text(encoding="utf-8"))

    assert manifest["schema_version"] == 2
    assert manifest["requested_metrics"] == ["rmsd"]
    assert manifest["successful_metrics"] == ["rmsd"]
    assert manifest["start_ns"] == 1.25
    assert manifest["end_ns"] == 4.5
    assert manifest["max_analysis_frames"] == 17
    assert manifest["selected_frame_indices"] == [2, 8, 14]
    signature_payload = manifest["signature_payload"]
    assert signature_payload["metrics"] == ["rmsd"]
    assert signature_payload["frame_window"] == {
        "start_ns": 1.25,
        "end_ns": 4.5,
        "max_analysis_frames": 17,
        "selected_frame_indices": [2, 8, 14],
        "frame_count": 3,
        "trajectory_frame_count": 20,
    }

    request = make_request(
        tmp_path,
        metrics=("rmsd",),
        start_ns=1.25,
        end_ns=4.5,
        max_analysis_frames=17,
    )
    request_payload = residue_dynamics_module._request_payload(
        request, include_selection=True
    )
    assert request_payload["metrics"] == ["rmsd"]
    assert request_payload["frame_window"] == {
        "start_ns": 1.25,
        "end_ns": 4.5,
        "max_analysis_frames": 17,
    }

    changed_metadata = {**metadata, "requested_metrics": ["rmsd", "rmsf"]}
    changed = replace(result, metadata=changed_metadata)
    assert build_residue_dynamics_signature(narrowed)[0] != (
        build_residue_dynamics_signature(changed)[0]
    )


def test_interaction_only_run_skips_local_numeric_scan_csv_and_plots(
    tmp_path,
    monkeypatch,
) -> None:
    request = make_request(
        tmp_path,
        selected_keys=("residue:0", "residue:1"),
        metrics=(),
        analyze_interactions=True,
    )
    request.topology.write_bytes(b"tpr")
    request.trajectory.write_bytes(b"xtc")
    monkeypatch.setattr(
        residue_dynamics_module,
        "analyze_selected_residues",
        _forbidden("local numeric analysis"),
    )

    def fake_interactions(_request, output_dir, **_kwargs):
        root = Path(output_dir)
        root.mkdir(parents=True, exist_ok=True)
        interaction_manifest = root / "interaction_manifest.json"
        interaction_report = root / "SELECTED_RESIDUE_INTERACTION_REPORT.md"
        interaction_manifest.write_text("{}", encoding="utf-8")
        interaction_report.write_text("interactions", encoding="utf-8")
        return {
            "status": "complete",
            "signature": "interaction-only",
            "manifest": str(interaction_manifest),
            "report": str(interaction_report),
            "pair_count": 1,
            "outputs": [interaction_report.name],
            "warnings": [],
        }

    monkeypatch.setattr(
        residue_dynamics_module,
        "run_selected_residue_interactions",
        fake_interactions,
    )
    summary = run_residue_dynamics(request)

    assert summary["timeseries_csv"] is None
    assert summary["rmsf_csv"] is None
    assert summary["plot_paths"] == []
    assert not (request.output_dir / "data").exists()
    assert not (request.output_dir / "plots").exists()
    report = Path(summary["report"]).read_text(encoding="utf-8")
    assert "未请求局部动力学指标" in report
    manifest = json.loads(Path(summary["manifest"]).read_text(encoding="utf-8"))
    assert manifest["requested_metrics"] == []
    assert manifest["plot_paths"] == []


def test_cache_identity_recomputes_when_metric_or_frame_request_changes(
    tmp_path,
    monkeypatch,
) -> None:
    request = make_request(tmp_path, metrics=("rmsd",))
    request.topology.write_bytes(b"tpr")
    request.trajectory.write_bytes(b"xtc")
    calls: list[tuple[tuple[str, ...], int]] = []

    def fake_analyze(current, **_kwargs):
        calls.append((current.metrics, current.max_analysis_frames))
        result = make_rmsd_result()
        metadata = {
            **result.metadata,
            "topology": str(current.topology),
            "trajectory": str(current.trajectory),
            "output_dir": str(current.output_dir),
            "requested_metrics": list(current.metrics),
            "start_ns": current.start_ns,
            "end_ns": current.end_ns,
            "max_analysis_frames": current.max_analysis_frames,
        }
        return replace(result, metadata=metadata)

    def fake_plot(_result, plots_dir, **_kwargs):
        path = Path(plots_dir) / "combined" / "rmsd_nm.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"plot")
        return [path]

    monkeypatch.setattr(
        residue_dynamics_module, "analyze_selected_residues", fake_analyze
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", fake_plot
    )

    first = run_residue_dynamics(request)
    cached = run_residue_dynamics(request)
    recapped = run_residue_dynamics(replace(request, max_analysis_frames=2))
    expanded = run_residue_dynamics(
        replace(request, max_analysis_frames=2, metrics=("rmsd", "rmsf"))
    )

    assert first["cache_reused"] is False
    assert cached["cache_reused"] is True
    assert recapped["cache_reused"] is False
    assert expanded["cache_reused"] is False
    assert calls == [
        (("rmsd",), 0),
        (("rmsd",), 2),
        (("rmsd", "rmsf"), 2),
    ]
    expanded_manifest = json.loads(
        Path(expanded["manifest"]).read_text(encoding="utf-8")
    )
    assert expanded_manifest["requested_metrics"] == ["rmsd", "rmsf"]
    assert expanded_manifest["request_payload"]["frame_window"][
        "max_analysis_frames"
    ] == 2
    assert Path(expanded["rmsf_csv"]).is_file()
