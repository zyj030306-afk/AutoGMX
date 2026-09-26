from __future__ import annotations

from pathlib import Path

from analysis.standalone import _summary_output_paths


def test_summary_output_paths_ignores_narrative_statistics_and_collects_declared_paths(tmp_path: Path):
    valid = tmp_path / "figures" / "plot.png"
    valid.parent.mkdir()
    valid.write_bytes(b"png")
    summary = {
        "output_root": str(tmp_path),
        "warnings": ["冻结结果统计: {\"n_frames\": 100, \"mean\": 1.2}"],
        "provenance": {
            "reference": "这不是文件路径，" + ("文本" * 1000),
            "statistics": '{"n_frames": 100, "mean": 1.2}',
        },
        "report": {
            "markdown": "report/missing.md",
            "html": "report/ordinary.html",
            "title": "中文报告文本，不应被当作路径",
        },
        "plots": ["figures/plot.png", "figures/not-created.svg"],
        "free_energy_basins": {
            "outputs": ["analysis/fes.npz"],
            "interpretation": "geometric basin narrative",
        },
    }
    paths = _summary_output_paths(summary)
    assert paths == [valid.resolve()]


def test_summary_output_paths_accepts_absolute_and_relative_explicit_artifacts(tmp_path: Path):
    relative = tmp_path / "data" / "values.csv"
    absolute = tmp_path / "manifest" / "artifact_manifest.json"
    relative.parent.mkdir()
    absolute.parent.mkdir()
    relative.write_text("x,y\n1,2\n", encoding="utf-8")
    absolute.write_text("{}", encoding="utf-8")
    paths = _summary_output_paths({
        "output_root": str(tmp_path),
        "csv_files": ["data/values.csv"],
        "trust_manifest": str(absolute),
        "missing_artifact": str(tmp_path / "does-not-exist.dat"),
    })
    assert {item.resolve() for item in paths} == {relative.resolve(), absolute.resolve()}
