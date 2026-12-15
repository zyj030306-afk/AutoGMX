"""Regression tests for Windows path metadata at report publication time."""

import json
from pathlib import Path

from analysis.scientific_report import generate_scientific_report
from test_report_frozen_summary_v0635 import attach, built_record, snapshot_with


def test_report_serializes_windows_path_frame_metadata(tmp_path, monkeypatch):
    """A runtime WindowsPath must not abort the final report publication."""

    trajectory = tmp_path / "materialized.xtc"
    *_, record = built_record(
        tmp_path, trajectory_path=trajectory, derived_source=trajectory,
    )
    snapshot = snapshot_with(attach(record))
    monkeypatch.setattr("analysis.scientific_report._write_pdf", lambda *_args: None)

    report = generate_scientific_report(
        tmp_path,
        {},
        ["pca"],
        {},
        [],
        result_snapshot=snapshot,
    )

    frame_sources = json.loads(Path(report["frame_sources"]).read_text(encoding="utf-8"))
    row = frame_sources["frame_sources"][0]
    assert row["trajectory_path"] == str(trajectory)
    assert row["derived_source"] == str(trajectory)
