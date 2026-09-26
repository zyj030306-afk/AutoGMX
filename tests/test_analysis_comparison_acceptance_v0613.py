"""Four-dataset, headless final acceptance using synthetic pytest-only data."""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import stat
from dataclasses import replace
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from analysis.batch_analysis import (
    AnalysisBatchState, BatchItemStatus, BatchRunItem,
    write_batch_report_atomic, write_batch_summary_atomic,
)
from analysis.comparison import ComparisonEngine, ComparisonRequest
from test_analysis_comparison_v0613 import _metric_dataset, _rmsd_spec, _rmsf_spec


def _snapshot(datasets):
    return {
        str(path): (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
        for dataset in datasets.values()
        for path in dataset.output_dir.rglob("*") if path.is_file()
    }


@pytest.fixture
def four_datasets(tmp_path):
    datasets = {}
    for offset, name in enumerate(("WT", "M1", "M2", "M3")):
        specs = [_rmsd_spec(x=[0, 1000, 2000], y=[1 + offset, 2 + offset, 3 + offset])]
        if name != "M3":  # A missing local metric must not hide this dataset's RMSD.
            specs.append(_rmsf_spec(x=[1, 2, 4] if name == "M2" else [1, 2, 3]))
        datasets[name] = _metric_dataset(tmp_path, name, specs)
    root = tmp_path / "batch"
    state = AnalysisBatchState.create(tuple(
        BatchRunItem(name, name, dataset.output_dir) for name, dataset in datasets.items()
    ))
    while state.begin_next() is not None:
        state.finish_current(BatchItemStatus.SUCCEEDED)
    details = {name: {"inputs": {}, "selected_keys": ("rmsd", "rmsf")} for name in datasets}
    write_batch_summary_atomic(root, state, details)
    request = ComparisonRequest("WT", ("M1", "M2", "M3"), ("rmsd", "rmsf"),
                                root / "comparison", bootstrap_replicates=25, block_length=2)
    return root, datasets, state, details, request


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = []

    def handle_starttag(self, tag, attrs):
        self.targets.extend(value for key, value in attrs if key in {"href", "src"} and value)


def _assert_safe_tree(root):
    for path in root.rglob("*"):
        assert not path.is_symlink()
        assert not (getattr(path.lstat(), "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
        assert path.resolve().is_relative_to(root.resolve())
        assert not path.name.startswith(".tmp")
        assert path.suffix not in {".tmp", ".part"}
        if path.suffix == ".html":
            parser = _Links()
            parser.feed(path.read_text(encoding="utf-8"))
            for target in parser.targets:
                url = urlsplit(target)
                assert not url.scheme and not url.netloc
                relative = Path(unquote(url.path))
                assert not relative.is_absolute()
                destination = (path.parent / relative).resolve()
                assert destination.is_relative_to(root.resolve())
                assert destination.exists()


def test_four_dataset_outputs_units_local_degradation_and_read_only_inputs(four_datasets):
    root, datasets, state, details, request = four_datasets
    before, records = _snapshot(datasets), tuple(state.records)
    engine = ComparisonEngine(request, datasets)
    results = engine.compare_all()
    assert len(results) == 6
    assert {(row.reference_dataset_id, row.comparator_dataset_id) for row in results} == {
        ("WT", "M1"), ("WT", "M2"), ("WT", "M3")
    }
    for row in results:
        if row.key.metric == "rmsd":
            assert row.status == "ok"
            assert row.aligned_time_ns == (0.0, 1.0, 2.0)
    rmsf = {row.comparator_dataset_id: row for row in results if row.key.metric == "rmsf"}
    assert rmsf["M1"].status == "ok"
    assert rmsf["M1"].aligned_time_ns == (1.0, 2.0, 3.0)  # Residue grid is not time.
    assert rmsf["M2"].status == "incompatible"
    assert "grid" in rmsf["M2"].warning.lower()
    assert not rmsf["M2"].difference_series
    assert rmsf["M3"].status == "missing_comparator"
    run = engine.run()
    assert run.status == "succeeded"
    assert run.summary_path.is_file() and run.csv_path.is_file() and run.report_path.is_file()
    assert (request.output_root / "comparison_request.json").is_file()
    assert run.plot_manifest and "summary" in run.plot_manifest
    figures = list(request.output_root.rglob("*.png"))
    assert figures
    for figure in figures:
        # v0.6.14 adds pairwise overlays under ``plots/`` as PNG/SVG only;
        # the established metric aliases and other report figures retain all
        # four publication formats.
        suffixes = (".png", ".svg") if "plots" in figure.relative_to(request.output_root).parts else (".png", ".svg", ".pdf", ".tiff")
        for suffix in suffixes:
            assert figure.with_suffix(suffix).stat().st_size > 0
    payload = json.loads(run.summary_path.read_text(encoding="utf-8"))
    rows = [row for values in payload["metrics"].values() for row in values]
    with run.csv_path.open(encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    assert len(rows) == len(csv_rows) == 6
    for collection in (rows, csv_rows):
        assert {(row["reference_dataset"], row["comparator_dataset"]) for row in collection} == {
            ("WT", "M1"), ("WT", "M2"), ("WT", "M3")
        }
        rmsf_status = {row["comparator_dataset"]: row["status"] for row in collection if row["metric"] == "rmsf"}
        assert rmsf_status == {"M1": "ok", "M2": "incompatible", "M3": "missing_comparator"}
    report = write_batch_report_atomic(root, state, details, {
        "status": run.status, "reference": "WT", "comparators": request.comparator_dataset_ids,
        "report_html": run.report_path,
    })
    assert 'href="comparison/report/comparison_report.html"' in report.read_text(encoding="utf-8")
    assert _snapshot(datasets) == before
    assert tuple(state.records) == records
    _assert_safe_tree(root)


def test_comparison_publication_failure_does_not_rewrite_batch_status(four_datasets, monkeypatch):
    root, datasets, state, details, request = four_datasets
    before, records = _snapshot(datasets), tuple(state.records)
    summary = root / "batch_analysis_summary.json"
    batch_bytes = summary.read_bytes()

    def fail_summary(*args):
        raise OSError("acceptance injected publication failure")

    monkeypatch.setattr(ComparisonEngine, "write_summary", fail_summary)
    with pytest.raises(OSError, match="injected publication failure"):
        ComparisonEngine(request, datasets).run()
    write_batch_report_atomic(root, state, details, {"status": "failed", "reference": "WT",
                              "comparators": request.comparator_dataset_ids})
    assert summary.read_bytes() == batch_bytes
    assert tuple(state.records) == records
    assert _snapshot(datasets) == before
    _assert_safe_tree(root)


def test_unavailable_dataset_is_local_and_preserves_completed_batch(four_datasets):
    root, datasets, state, _, request = four_datasets
    datasets["M3"] = replace(datasets["M3"], status="failed")
    before, records = _snapshot(datasets), tuple(state.records)
    rows = ComparisonEngine(request, datasets).compare_all()
    assert {row.status for row in rows if row.comparator_dataset_id == "M3"} == {"unavailable"}
    assert any(row.status == "ok" and row.comparator_dataset_id == "M1" for row in rows)
    assert tuple(state.records) == records
    assert _snapshot(datasets) == before


def test_windows_payload_includes_comparison_code_and_release_notes(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("acceptance_windows_builder", root / "packaging/build_windows_exe.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    monkeypatch.setattr(builder, "BUILD", tmp_path / "windows-build")
    monkeypatch.setattr(builder, "PAYLOAD", tmp_path / "windows-build/payload")
    # First invocation has nothing to remove; keep all work in pytest's temporary root.
    monkeypatch.setattr(builder, "safe_remove", lambda path: None)
    # The comparison fixture remains a v0.6.13 compatibility surface, but
    # payload construction must use the active synchronized release identity;
    # release builders intentionally fail closed on historical version drift.
    payload = builder.prepare_payload(builder.project_version())
    for relative in ("version.py", "analysis/comparison.py", "analysis/comparison_plotting.py",
                     "analysis/comparison_reporting.py", "app/gui/analysis_comparison_panel.py",
                     "app/gui/comparison_worker.py", "docs/releases/v0.6.13.md"):
        assert (payload / relative).read_bytes() == (root / relative).read_bytes()
