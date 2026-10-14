"""Preserve non-temporal semantics for one-point frozen results (Task 4)."""

import csv
import json
import re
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


def test_single_frame_time_series_renders_consistent_value_across_formats(tmp_path):
    pytest.importorskip("matplotlib")
    pytest.importorskip("pypdf")
    from pypdf import PdfReader

    stats = {
        "mean": 0.2,
        "std": 0.09,
        "n_frames": 1,
        "n_points": 1,
        "temporal_semantics": "TIME_SERIES",
        "ci95_low": 0.1,
        "ci95_high": 0.3,
        "effective_samples": 17.0,
        "autocorrelation_frames": 9.0,
    }
    result = AnalysisResult(
        "rmsd",
        "receptor_backbone",
        RUN,
        EXECUTION,
        AnalysisStatus.SUCCESS,
        statistics=stats,
        warnings=(AnalysisWarning("DRIFT", "drift detected; convergence established"),),
        details={
            "figure_analysis": {
                "kind": "protein_rmsd",
                "figure_metadata": {"units": {"y": "nm"}},
                "stats": stats,
                "stability": {
                    "status": "DRIFT",
                    "interpretation": "drift detected; convergence established",
                },
            }
        },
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
    pdf_text = "\n".join(
        page.extract_text() or "" for page in PdfReader(report["pdf"]).pages
    )
    rows = list(
        csv.DictReader(Path(report["figure_statistics"]).open(encoding="utf-8-sig"))
    )
    row = rows[0]
    assert row["statistical_basis"] == "snapshot"
    assert row["temporal_semantics"] == "TIME_SERIES"
    assert row["value"] == "0.2"
    for key in (
        "mean", "median", "std", "iqr", "min", "max", "ci95_low", "ci95_high",
        "effective_samples", "autocorrelation_frames", "stability_status", "plateau_start",
    ):
        assert row[key] == ""
    for text in (markdown, html):
        assert "单帧数值：0.2" in text
        assert "模式=SNAPSHOT" in text
    # General methodology may name temporal statistics; the figure must not
    # claim them. Raw frozen JSON deliberately preserves the original values.
    figure_markdown = markdown.split("### 图1：", 1)[1].split("<details>", 1)[0]
    figure_html = html.split("<h3>图1：", 1)[1].split("<details>", 1)[0]
    figure_pdf = pdf_text.split("result_key: rmsd::receptor_backbone", 1)[1]
    for text in (figure_markdown, figure_html, figure_pdf):
        # PDF line wrapping may split a phrase, but must preserve its value.
        compact = "".join(text.split())
        assert "单帧数值为0.2nm。" in compact
        assert "仅一个采样点，不评估波动、漂移或收敛。" in compact
        for forbidden in (
            "标准差", "95%CI", "有效样本", "自相关",
            "driftdetected", "convergenceestablished", "冻结窗口诊断状态",
            "描述性平台诊断",
        ):
            assert forbidden not in compact
        assert re.search(r"\b(?:ACF|ESS)\b", text) is None
    compact_pdf = "".join(pdf_text.split())
    for key in ("std", "ci95_low", "ci95_high", "effective_samples", "autocorrelation_frames"):
        assert f"{key}:" not in compact_pdf
    for text in (markdown, html, pdf_text):
        assert "drift detected" not in text
        assert "convergence established" not in text
    assert json.loads(row["statistics"]) == stats
    assert before["results"][0]["statistics"] == stats
    assert snapshot.to_dict() == before
    assert snapshot.result_set_digest == before["result_set_digest"]


def test_cross_format_single_point_non_temporal_basis_and_numbers(tmp_path):
    pytest.importorskip("matplotlib")
    pytest.importorskip("pypdf")
    from pypdf import PdfReader

    name, content = PRODUCER_CASES["histogram_bins"]
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    analyzed = scientific_report.analyze_figure({"source": str(path)})
    expected_numbers = {"mean": 5.0, "min": 5.0, "max": 5.0}
    for key, value in expected_numbers.items():
        assert analyzed["stats"][key] == value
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
    for key in expected_numbers:
        assert row[key] == "5.0"
    assert row["value"] == ""
    pdf_text = "\n".join(
        page.extract_text() or "" for page in PdfReader(report["pdf"]).pages
    )
    for text in (markdown, html, pdf_text):
        compact = "".join(text.split())
        assert "单帧" not in compact
        assert "冻结描述统计针对纵轴箱高度（Y）" in compact
        assert "不是距离或角度的加权平均" in compact
        for label in ("均值", "最小值", "最大值"):
            assert f"箱高度{label}为5。" in compact
            assert f"箱高度{label}为0.3" not in compact
    assert json.loads(row["statistics"]) == analyzed["stats"]
    assert before["results"][0]["statistics"] == analyzed["stats"]
    assert snapshot.to_dict() == before
    assert snapshot.result_set_digest == before["result_set_digest"]
