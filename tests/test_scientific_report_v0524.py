"""Publication figures and evidence-based scientific report (0.5.24)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from analysis.plotting import plot_distribution, plot_xvg
from analysis.scientific_report import (
    generate_scientific_report, series_statistics, stability_estimate,
)


def _xvg(path: Path, values: list[float]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '@ title "Backbone RMSD"\n'
        '@ xaxis  label "Time (ps)"\n'
        '@ yaxis  label "RMSD (nm)"\n'
        + "\n".join(f"{index * 1000} {value:.5f}" for index, value in enumerate(values))
        + "\n",
        encoding="utf-8",
    )
    return path


def test_statistics_corrects_for_frame_autocorrelation() -> None:
    values = np.repeat(np.linspace(0.1, 0.3, 25), 4)
    stats = series_statistics(values)
    assert stats["n_frames"] == 100
    assert stats["effective_samples"] < stats["n_frames"]
    assert stats["ci95_low"] <= stats["mean"] <= stats["ci95_high"]
    assert stats["q3"] >= stats["median"] >= stats["q1"]


def test_stability_estimate_reports_method_and_plateau() -> None:
    times = np.arange(100, dtype=float) * 1000.0
    values = np.concatenate([np.linspace(0.05, 0.25, 20), np.full(80, 0.25)])
    result = stability_estimate(times, values, "Time (ps)")
    assert result["status"] in {"已达到相对稳定", "基本稳定但前期调整较长"}
    assert result["plateau_start"] >= 0
    assert result["time_unit"] == "ns"
    assert "斜率" in result["method"] and "方差" in result["method"]


def test_plots_write_png_svg_pdf_and_distribution(tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    source = _xvg(tmp_path / "rmsd.xvg", [0.1 + index * 0.002 for index in range(60)])
    main = plot_xvg(source, tmp_path / "figures" / "rmsd")
    distribution = plot_distribution(source, tmp_path / "figures" / "rmsd_distribution")
    assert {path.suffix for path in main} == {".png", ".svg", ".pdf", ".tiff"}
    assert {path.suffix for path in distribution} == {".png", ".svg", ".pdf", ".tiff"}
    assert all(path.is_file() and path.stat().st_size > 0 for path in main + distribution)


def test_legacy_scientific_report_has_six_sections_and_suppresses_values(tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    source = _xvg(
        tmp_path / "analysis" / "rmsd" / "receptor_backbone.xvg",
        [0.10, 0.18, 0.23, 0.25, 0.24, 0.25, 0.26, 0.25] * 3,
    )
    figure_files = plot_xvg(source, tmp_path / "figures" / "structure" / "rmsd_backbone")
    inputs = {
        "topology": str(tmp_path / "09_md" / "md.tpr"),
        "trajectory": str(tmp_path / "09_md" / "md.xtc"),
        "coordinates": None,
        "energy": None,
        "index": None,
        "ligand_resnames": ["LIG"],
        "support_files": {},
    }
    report = generate_scientific_report(
        tmp_path,
        inputs,
        ["rmsd", "hbond"],
        {"produced": [str(source)], "warnings": ["hbond: ligand group unavailable"]},
        [{"source": str(source), "kind": "timeseries",
          "files": [str(item) for item in figure_files]}],
    )
    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    for heading in (
        "**图注：**", "**关键结果：**", "**结果分析：**", "**科学意义：**",
        "**需要结合的结果：**", "**注意事项：**",
    ):
        assert heading in markdown
    assert "Legacy project: result provenance is unverified." in markdown
    assert "Numeric scientific interpretation is suppressed until the analysis is rerun." in markdown
    assert all(not item['stats'] for item in report['figure_analyses'])
    assert report['run_id'] is None and report['execution_id'] is None
    assert Path(report['trace']).is_file()
    assert "缺少 .edr" in markdown
    assert "RMSD 平台" in markdown
    assert "## 5. 构象盆地与代表结构" in markdown
    assert "## 5. 大论文图" not in markdown
    assert "## 8. 可复现文件" in markdown
    assert Path(report["html"]).is_file()
    assert Path(report["pdf"]).is_file()
    assert Path(report["figure_statistics"]).is_file()
    assert Path(report["capabilities"]).is_file()
