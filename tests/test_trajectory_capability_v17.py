"""V17 selected-interval, realized-role and one-point safety regressions."""

from __future__ import annotations

import json
import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.comparison import (
    MetricSeriesKey, NumericSeries, SeriesSource, _compatibility, _source_pairs,
    _temporal_semantics,
)
from analysis.plotting import derive_figure_insight, plot_xvg, render_series, write_figure_insight
from analysis.scientific_report import analyze_figure
from analysis.standalone import StandaloneAnalysisError, choose_analysis_sampling
from analysis.trajectory_capability import (
    apply_capability_to_standard_outcomes, build_trajectory_capability_profile,
    decision_for_role,
)


def test_zero_frame_blocks_and_single_frame_classifies_requested_metrics() -> None:
    with pytest.raises(ValueError, match="没有轨迹帧"):
        build_trajectory_capability_profile(0, ["pca"])
    requested = [
        "rmsd", "rmsf", "gyration", "hbond", "sasa", "distance", "contacts",
        "secondary_structure", "pca", "clustering", "dccm",
        "residue_contact_matrix", "free_energy_landscape", "free_energy_basins",
        "trajectory_animation",
    ]
    profile = build_trajectory_capability_profile(1, requested)
    assert profile.is_single_frame and not profile.has_temporal_variation
    assert set(profile.realized_selection(requested)) == {
        "gyration", "hbond", "sasa", "distance", "contacts",
        "secondary_structure", "residue_contact_matrix",
    }
    assert profile.decisions["rmsd"].reason == "SINGLE_FRAME_TRIVIAL_SELF_REFERENCE"
    assert profile.decisions["rmsf"].reason == "INSUFFICIENT_TEMPORAL_FRAMES"
    assert profile.decisions["free_energy_basins"].status == "NOT_APPLICABLE_DEPENDENCY"
    assert profile.decisions["trajectory_animation"].status == "NOT_APPLICABLE"
    assert build_trajectory_capability_profile(1, ["rmsd"], reference_mode="tpr").decisions["rmsd"].status == "SNAPSHOT_ONLY"
    assert all(item.status == "AVAILABLE" for item in build_trajectory_capability_profile(2, requested).decisions.values())


def test_realized_heavy_frame_count_overrides_selected_count() -> None:
    profile = build_trajectory_capability_profile(
        500, ["sasa", "pca", "clustering", "dccm", "free_energy_landscape"],
        role_frame_counts={"heavy": 1, "SASAAnalysisTrajectory": 500},
        stage="realized",
    )
    assert profile.decisions["sasa"].status == "AVAILABLE"
    assert all(profile.decisions[name].status == "NOT_APPLICABLE" for name in ("pca", "clustering", "dccm"))
    assert profile.decisions["free_energy_landscape"].status == "NOT_APPLICABLE_DEPENDENCY"
    with pytest.raises(TypeError):
        profile.role_frame_counts["heavy"] = 2  # type: ignore[index]


def test_receptor_relative_ligand_role_can_be_single_frame_when_aligned_is_multi_frame() -> None:
    profile = build_trajectory_capability_profile(
        8, ["rmsd", "rmsf"], reference_mode="first_analyzed_frame",
        role_frame_counts={"aligned": 8, "ReceptorRelativeLigandTrajectory": 1},
        stage="realized",
    )
    assert profile.decisions["rmsf"].status == "AVAILABLE"
    assert decision_for_role(profile, "rmsf", "ReceptorRelativeLigandTrajectory").status == "NOT_APPLICABLE"
    assert decision_for_role(profile.as_dict(), "rmsd", "ReceptorRelativeLigandTrajectory").reason == "SINGLE_FRAME_TRIVIAL_SELF_REFERENCE"
    tpr_profile = build_trajectory_capability_profile(
        8, ["rmsd"], reference_mode="tpr",
        role_frame_counts={"aligned": 8, "ReceptorRelativeLigandTrajectory": 1},
        stage="realized",
    )
    assert decision_for_role(tpr_profile, "rmsd", "ReceptorRelativeLigandTrajectory").status == "SNAPSHOT_ONLY"


def test_ligand_single_frame_rmsf_is_gated_before_gromacs(tmp_path: Path) -> None:
    from analysis.standalone import ALL_ANALYSES
    from analysis.standard import run_standard_analyses

    class Runner:
        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
                env=None, timeout=None, allow_failure=False):
            argv = [str(item) for item in command]
            self.calls.append(argv)
            for output in expected_outputs:
                path = Path(output)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("0 0.1\n1 0.2\n", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

    tpr, aligned, edr, index, relative = (
        tmp_path / name for name in ("md.tpr", "aligned.xtc", "md.edr", "index.ndx", "relative.xtc")
    )
    for path in (tpr, aligned, edr, index, relative):
        path.write_bytes(b"synthetic")
    profile = build_trajectory_capability_profile(
        8, ["rmsf"], role_frame_counts={"aligned": 8, "ReceptorRelativeLigandTrajectory": 1},
        stage="realized",
    )
    options = {name: False for name in ALL_ANALYSES}
    options.update({
        "rmsf": True,
        "trajectory_capability_profile": profile.as_dict(),
        "receptor_relative_ligand_trajectory": str(relative),
        "trajectory_role_evidence": {
            "ReceptorRelativeLigandTrajectory": {
                "role": "ReceptorRelativeLigandTrajectory", "path": str(relative),
                "sha256": hashlib.sha256(relative.read_bytes()).hexdigest(),
                "frame_count": 1, "time_axis_status": "SINGLE_FRAME",
            },
        },
        "ligand_image_definition": {
            "status": "VALID", "trajectory_role": "ReceptorRelativeLigandTrajectory",
        },
    })
    runner = Runner()
    result = run_standard_analyses(
        "gmx", tpr, aligned, edr, index, tmp_path / "analysis",
        {"Protein": 1, "Backbone": 2, "Ligand_LIG": 3}, options, runner,
    )
    apply_capability_to_standard_outcomes(result, profile)
    rmsf_calls = [call for call in runner.calls if len(call) > 1 and call[1] == "rmsf"]
    assert rmsf_calls
    assert all(call[call.index("-f") + 1] == str(aligned) for call in rmsf_calls)
    ligand = next(item for item in result["analysis_outcomes"]
                  if item["analysis"] == "rmsf" and item["target"] == "ligand_lig_positional_atoms")
    assert ligand["status"] == "not-applicable"
    assert ligand["capability_reason"] == "INSUFFICIENT_TEMPORAL_FRAMES"
    assert ligand["frame_count"] == 1


def test_unavailable_evidence_is_not_guessed_as_single_frame() -> None:
    profile = build_trajectory_capability_profile(None, ["pca", "sasa"])
    assert profile.decisions["pca"].status == "UNKNOWN"
    assert profile.realized_selection(["pca", "sasa"]) == ["pca", "sasa"]


def test_selected_time_window_counts_nonuniform_indexed_frames(monkeypatch, tmp_path: Path) -> None:
    times = [0.0, 1.0, 3.0, 10.0, 11.0]
    inspected: list[int] = []

    class Reader:
        def __len__(self):
            return len(times)

        def __getitem__(self, index):
            inspected.append(index)
            return SimpleNamespace(time=times[index])

        def close(self):
            pass

    fake = SimpleNamespace(coordinates=SimpleNamespace(core=SimpleNamespace(reader=lambda _path: Reader())))
    monkeypatch.setitem(sys.modules, "MDAnalysis", fake)
    result = choose_analysis_sampling(
        tmp_path / "a.tpr", tmp_path / "a.xtc", 0,
        start_ps=3, end_ps=3, cache_identity=False,
    )
    assert result["selected_interval_frames"] == 1
    assert len(inspected) < len(times) * 3
    with pytest.raises(StandaloneAnalysisError, match="没有轨迹帧"):
        choose_analysis_sampling(
            tmp_path / "a.tpr", tmp_path / "a.xtc", 0,
            start_ps=4, end_ps=5, cache_identity=False,
        )


def test_capability_outcomes_keep_snapshot_success_and_dynamic_not_applicable() -> None:
    profile = build_trajectory_capability_profile(1, ["sasa", "pca"])
    standard = {
        "analysis_outcomes": [{
            "analysis": "sasa", "target": "complex", "status": "produced",
            "outputs": ["sasa.xvg"], "provenance": {"parameters": {}},
        }],
        "provenance": {"sasa.xvg": {"parameters": {}}},
    }
    apply_capability_to_standard_outcomes(standard, profile)
    assert standard["analysis_outcomes"][0]["status"] == "produced"
    assert standard["analysis_outcomes"][0]["capability_status"] == "SNAPSHOT_ONLY"
    assert standard["provenance"]["sasa.xvg"]["parameters"]["temporal_semantics"] == "SNAPSHOT"
    assert standard["analysis_outcomes"][1]["status"] == "not-applicable"
    assert standard["analysis_outcomes"][1]["analysis"] == "pca"


def test_single_point_plot_has_marker_and_no_trend_or_sd(tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    import matplotlib.pyplot as plt

    source = tmp_path / "sasa.xvg"
    source.write_text('@ xaxis  label "Time (ps)"\n@ yaxis  label "SASA (nm2)"\n1 141.183\n', encoding="utf-8")
    fig, ax = plt.subplots()
    assert render_series(ax, [1.0], [141.183], color="#123456") == 1
    assert len(ax.collections) == 1 and len(ax.lines) == 0
    plt.close(fig)
    insight = derive_figure_insight(source)
    assert insight["temporal_semantics"] == "SNAPSHOT"
    assert insight["series"][0]["standard_deviation"] is None
    assert insight["series"][0]["trend"] == "not_applicable"
    outputs = plot_xvg(source, tmp_path / "figure")
    assert any(path.suffix == ".png" and path.is_file() for path in outputs)
    assert "Single-frame result" in (tmp_path / "figure.svg").read_text(encoding="utf-8")
    sidecar = json.loads((tmp_path / "figure.analysis.json").read_text(encoding="utf-8"))
    assert "时间趋势" in sidecar["key_result"]
    analyzed = analyze_figure({"source": str(source), "kind": "timeseries"})
    assert analyzed["statistical_basis"] == "snapshot"
    assert "趋势和稳定性判断均不适用" in analyzed["analysis"]
    assert "标准差" in analyzed["analysis"] and "不适用" in analyzed["analysis"]


def test_plot_does_not_connect_across_nonfinite_gap() -> None:
    pytest.importorskip("matplotlib")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots()
    assert render_series(ax, [0.0, 1.0, 2.0], [1.0, float("nan"), 2.0], color="#123456") == 2
    assert len(ax.collections) == 2 and not ax.lines
    plt.close(fig)


def test_mixed_series_with_one_point_does_not_format_missing_sd(tmp_path: Path) -> None:
    source = tmp_path / "mixed.xvg"
    source.write_text(
        '@ xaxis  label "Time (ps)"\n'
        '@ s0 legend "complete"\n'
        '@ s1 legend "single"\n'
        '0 1 2\n1 3 nan\n', encoding="utf-8",
    )
    insight = derive_figure_insight(source)
    assert insight["series"][1]["standard_deviation"] is None
    paths = write_figure_insight(source, tmp_path / "mixed", insight=insight)
    assert "不适用" in Path(paths["markdown"]).read_text(encoding="utf-8")


def test_zero_valid_points_do_not_publish_normal_chart(tmp_path: Path) -> None:
    source = tmp_path / "empty.xvg"
    source.write_text('0 nan\n1 nan\n', encoding="utf-8")
    with pytest.raises(ValueError, match="No finite Y"):
        plot_xvg(source, tmp_path / "empty")
    assert not (tmp_path / "empty.png").exists()


def test_comparison_rejects_snapshot_against_time_series() -> None:
    key = MetricSeriesKey("gyration", "receptor", unit="nm")
    trace = {"metric": "radius of gyration", "unit": "nm"}
    left = SeriesSource(key, Path("left.xvg"), {**trace, "parameters": {"temporal_semantics": "SNAPSHOT"}}, NumericSeries((1.0,), (1.9,), "Time (ps)", "nm"))
    right = SeriesSource(key, Path("right.xvg"), {**trace, "parameters": {"temporal_semantics": "TIME_SERIES"}}, NumericSeries((1.0, 2.0), (2.0, 2.1), "Time (ps)", "nm"))
    assert "SNAPSHOT_VS_DYNAMIC_INCOMPATIBLE" in str(_compatibility(left, right)[1])
    assert _temporal_semantics(left) == "SNAPSHOT"
    legacy = SeriesSource(key, Path("legacy.xvg"), trace, NumericSeries((1.0,), (2.0,), "Residue", "nm"))
    assert _temporal_semantics(legacy) == "LEGACY_TEMPORAL_SEMANTICS_UNKNOWN"


def test_capability_not_applicable_pairs_with_dynamic_metric_at_metric_level() -> None:
    blocked_key = MetricSeriesKey("rmsf", "capability-gate")
    dynamic_key = MetricSeriesKey("rmsf", "receptor")
    blocked = SeriesSource(
        blocked_key, Path("blocked"),
        {"status": "not_applicable", "capability_status": "NOT_APPLICABLE"},
        NumericSeries((), (), "", ""),
    )
    dynamic = SeriesSource(
        dynamic_key, Path("dynamic"), {"status": "ok"},
        NumericSeries((1.0, 2.0), (0.1, 0.2), "Residue", "nm"),
    )
    pairs = _source_pairs({blocked_key: blocked}, {dynamic_key: dynamic}, ["rmsf"])
    assert len(pairs) == 1
    assert pairs[0][1] is not None and pairs[0][2] is dynamic
