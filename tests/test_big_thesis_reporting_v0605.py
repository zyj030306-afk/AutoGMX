"""Big-thesis manifest validation and per-combination report integration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis.big_thesis_reporting import collect_big_thesis_report
from analysis.scientific_report import generate_scientific_report


def _install_plot_set(root: Path) -> dict[str, object]:
    pytest.importorskip("matplotlib")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    plot_root = root / "big_thesis_plots"
    base = plot_root / "standard" / "rmsd" / "angstrom" / "backbone"
    base.parent.mkdir(parents=True, exist_ok=True)
    fig, axis = plt.subplots()
    axis.plot([0, 1, 2], [1.0, 1.4, 1.2])
    for suffix in (".png", ".pdf", ".svg", ".tiff"):
        fig.savefig(base.with_suffix(suffix))
    plt.close(fig)
    relative_paths = [
        path.relative_to(root).as_posix()
        for path in sorted(base.parent.glob("backbone.*"))
    ]
    manifest = {
        "schema_version": 1,
        "status": "complete",
        "plot_paths": relative_paths,
        "point_records": [{
            "source": str(root / "analysis" / "rmsd" / "backbone.xvg"),
            "metric": "rmsd",
            "unit": "angstrom",
            "source_point_count": 1000,
            "rendered_point_count": 800,
            "sampling_method": "minmax_envelope",
        }],
        "failed_outputs": [],
        "warnings": [],
    }
    manifest_path = plot_root / "big_thesis_plot_manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def test_collect_big_thesis_report_uses_manifest_only_and_rejects_escape(tmp_path: Path) -> None:
    manifest = _install_plot_set(tmp_path)
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"not trusted")
    manifest["plot_paths"].extend(["outside.png", "../escape.png"])
    manifest_path = tmp_path / "big_thesis_plots" / "big_thesis_plot_manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    result = collect_big_thesis_report(tmp_path)

    assert result["status"] == "complete"
    assert result["plot_count"] == 1
    assert len(result["plots"]) == 1
    assert set(result["plots"][0]["formats"]) == {"png", "pdf", "svg", "tiff"}
    assert any("当前组合" in warning for warning in result["warnings"])


def test_scientific_report_embeds_big_thesis_png_and_links_other_formats(tmp_path: Path) -> None:
    manifest = _install_plot_set(tmp_path)

    result = generate_scientific_report(
        tmp_path,
        {"topology": "md.tpr", "trajectory": "md.xtc"},
        ["rmsd"],
        {"produced": [], "warnings": []},
        [],
        big_thesis=manifest,
    )

    markdown = Path(result["markdown"]).read_text(encoding="utf-8")
    html = Path(result["html"]).read_text(encoding="utf-8")
    assert "## 5. 大论文图" in markdown
    assert "backbone.png" in markdown and "backbone.png" in html
    for suffix in ("pdf", "svg", "tiff"):
        assert f"backbone.{suffix}" in markdown
        assert f"backbone.{suffix}" in html
    assert "Legacy project: result provenance is unverified." in markdown
    assert "源点数 1000；实际绘制点数 800" not in markdown
    assert result["big_thesis_plots"]["plot_count"] == 1
    assert Path(result["pdf"]).is_file()
