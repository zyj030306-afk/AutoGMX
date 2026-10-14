"""Preserve non-temporal semantics for one-point frozen results (Task 4)."""

import csv
from pathlib import Path

import pytest

from analysis import scientific_report
from analysis.frozen_report_projection import project_frozen_figure
from analysis.result_model import AnalysisResult, AnalysisStatus, AnalysisWarning
from analysis.result_registry import AnalysisResultRegistry


RUN = "run"
EXECUTION = "execution"


PRODUCER_CASES = {
    "residue_or_atom_positions": (
        "rmsf.xvg",
        '@ xaxis label "Residue"\n@ yaxis label "RMSF (nm)"\n1 0.5\n',
    ),
    "clusters": (
        "cluster.xvg",
        '@ xaxis label "Cluster"\n@ yaxis label "Number of Structures"\n1 3\n',
    ),
    "histogram_bins": (
        "hbond_distance_distribution.xvg",
        '@ xaxis label "Distance (nm)"\n@ yaxis label "Count"\n0.3 5\n',
    ),
}


def _project(stats, *, details=None):
    result = AnalysisResult(
        "rmsd",
        "receptor_backbone",
        RUN,
        EXECUTION,
        AnalysisStatus.SUCCESS,
        statistics=stats,
        details=details or {"figure_analysis": {"kind": "protein_rmsd"}},
    )
    return project_frozen_figure(result)


@pytest.mark.parametrize("expected_basis", list(PRODUCER_CASES))
def test_single_point_non_temporal_producer_keeps_explicit_basis_and_canonical_stats(
    tmp_path, expected_basis
):
    name, content = PRODUCER_CASES[expected_basis]
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    analyzed = scientific_report.analyze_figure({"source": str(path)})
    assert analyzed["statistical_basis"] == expected_basis

    result = AnalysisResult(
        analyzed["kind"],
        "obj",
        RUN,
        EXECUTION,
        AnalysisStatus.SUCCESS,
        statistics=analyzed["stats"],
        details={"figure_analysis": analyzed},
    )
    row = project_frozen_figure(result)
    assert row["statistical_basis"] == expected_basis
    assert "单帧" not in row["analysis"]
    for key in ("mean", "min", "max"):
        assert key in row["stats"] and row["stats"][key] is not None
    if expected_basis == "histogram_bins":
        assert "箱高度" in row["analysis"]
        assert "加权" in row["meaning"]


@pytest.mark.parametrize(
    ("stats", "expected"),
    [
        ({"value": 0.2, "n_points": 1, "temporal_semantics": "SNAPSHOT"}, "snapshot"),
        (
            {"mean": 0.2, "n_frames": 1, "n_points": 1, "temporal_semantics": "TIME_SERIES"},
            "snapshot",
        ),
        ({"mean": 0.2, "n_points": 1}, "frozen_result"),
        ({"mean": 0.2, "n_points": 3, "temporal_semantics": "NON_TEMPORAL"}, "non_temporal"),
    ],
)
def test_basis_prioritizes_explicit_semantics_over_point_count(stats, expected):
    row = _project(stats)
    assert row["statistical_basis"] == expected
    if expected == "frozen_result":
        assert "单帧" not in row["analysis"]


def test_time_series_single_frame_keeps_snapshot_guard_and_suppresses_temporal_statistics():
    stats = {
        "mean": 0.2,
        "std": 0.0,
        "n_frames": 1,
        "n_points": 1,
        "temporal_semantics": "TIME_SERIES",
        "ci95_low": 0.1,
        "ci95_high": 0.3,
        "effective_samples": 1.0,
        "autocorrelation_frames": 0.0,
    }
    result = AnalysisResult(
        "rmsd",
        "receptor_backbone",
        RUN,
        EXECUTION,
        AnalysisStatus.SUCCESS,
        statistics=stats,
        warnings=(AnalysisWarning("DRIFT", "drift detected; convergence established"),),
        details={"figure_analysis": {"kind": "protein_rmsd"}},
    )
    row = project_frozen_figure(result)
    assert row["statistical_basis"] == "snapshot"
    for forbidden in ("标准差", "95% CI", "有效样本", "自相关", "ACF", "ESS"):
        assert forbidden not in row["analysis"]
    assert "不评估" in row["analysis"]
    assert "drift detected" not in row["warnings"]
    assert "convergence established" not in row["warnings"]
    assert "drift detected" not in row["analysis"]
    assert "convergence established" not in row["analysis"]


def test_single_frame_time_series_renders_consistent_value_across_formats(
    tmp_path, monkeypatch
):
    result = AnalysisResult(
        "rmsd",
        "receptor_backbone",
        RUN,
        EXECUTION,
        AnalysisStatus.SUCCESS,
        statistics={
            "mean": 0.2,
            "n_frames": 1,
            "n_points": 1,
            "temporal_semantics": "TIME_SERIES",
        },
        details={
            "figure_analysis": {
                "kind": "protein_rmsd",
                "figure_metadata": {"units": {"y": "nm"}},
            }
        },
    )
    registry = AnalysisResultRegistry(RUN, EXECUTION)
    registry.register(result)
    snapshot = registry.freeze()
    monkeypatch.setattr(scientific_report, "_write_pdf", lambda *args: None)
    report = scientific_report.generate_scientific_report(
        tmp_path / "render", {}, [], {}, [], result_snapshot=snapshot
    )
    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    rows = list(
        csv.DictReader(Path(report["figure_statistics"]).open(encoding="utf-8-sig"))
    )
    row = rows[0]
    assert row["statistical_basis"] == "snapshot"
    assert row["value"] == "0.2"
    assert row["std"] == "" and row["ci95_low"] == ""
    assert "单帧数值：0.2" in markdown


def test_cross_format_single_point_non_temporal_basis_and_numbers(tmp_path):
    pytest.importorskip("matplotlib")
    pytest.importorskip("pypdf")
    from pypdf import PdfReader

    name, content = PRODUCER_CASES["histogram_bins"]
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    analyzed = scientific_report.analyze_figure({"source": str(path)})
    result = AnalysisResult(
        analyzed["kind"],
        "obj",
        RUN,
        EXECUTION,
        AnalysisStatus.SUCCESS,
        statistics=analyzed["stats"],
        details={"figure_analysis": analyzed},
    )
    registry = AnalysisResultRegistry(RUN, EXECUTION)
    registry.register(result)
    snapshot = registry.freeze()
    before = snapshot.to_dict()
    report = scientific_report.generate_scientific_report(
        tmp_path / "render", {}, [], {}, [], result_snapshot=snapshot
    )
    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    html = Path(report["html"]).read_text(encoding="utf-8")
    rows = list(
        csv.DictReader(Path(report["figure_statistics"]).open(encoding="utf-8-sig"))
    )
    row = rows[0]
    assert row["statistical_basis"] == "histogram_bins"
    assert row["temporal_semantics"] == "NON_TEMPORAL"
    assert row["mean"] and row["min"] and row["max"]
    assert row["value"] == ""
    assert "单帧" not in markdown and "单帧" not in html
    assert "箱高度" in markdown and "箱高度" in html
    pdf_text = "\n".join(
        page.extract_text() or "" for page in PdfReader(report["pdf"]).pages
    )
    assert "箱高度" in pdf_text
    assert "单帧" not in pdf_text
    assert snapshot.to_dict() == before
