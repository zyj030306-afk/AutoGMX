"""Regression tests for Windows path metadata at report publication time."""

import json
from pathlib import Path

from analysis.result_model import AnalysisResult, AnalysisStatus
from analysis.result_registry import AnalysisResultRegistry
from analysis.scientific_report import generate_scientific_report


def test_report_serializes_windows_path_frame_metadata(tmp_path, monkeypatch):
    """A runtime WindowsPath must not abort the final report publication."""

    registry = AnalysisResultRegistry("run-windows-path", "execution-windows-path")
    registry.register(
        AnalysisResult(
            "pca",
            "projection",
            "run-windows-path",
            "execution-windows-path",
            AnalysisStatus.SUCCESS,
            statistics={"n_frames": 2},
        )
    )
    snapshot = registry.freeze()
    monkeypatch.setattr("analysis.scientific_report._write_pdf", lambda *_args: None)

    trajectory = tmp_path / "aligned.xtc"
    report = generate_scientific_report(
        tmp_path,
        {},
        ["pca"],
        {
            "frame_sources": [
                {
                    "analysis": "pca",
                    "target": "projection",
                    "trajectory_path": trajectory,
                    "derived_source": trajectory,
                }
            ]
        },
        [],
        result_snapshot=snapshot,
    )

    frame_sources = json.loads(Path(report["frame_sources"]).read_text(encoding="utf-8"))
    row = frame_sources["frame_sources"][0]
    assert row["trajectory_path"] == str(trajectory)
    assert row["derived_source"] == str(trajectory)
