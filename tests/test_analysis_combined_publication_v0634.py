"""Combined summary revisions preserve the real trusted numerical publication."""

import json
from copy import deepcopy

import pytest

from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.metadata_references import resolve_metadata_references
from combined_publication_helpers import numerical_records, publication_case, read_manifest


def test_report_rebuild_gets_frozen_snapshot_under_pending(tmp_path, monkeypatch):
    from analysis import combined_publication as cp, scientific_report

    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    real = scientific_report.generate_scientific_report
    observed = []

    def render(*args, result_snapshot=None, **kwargs):
        assert load_snapshot_or_legacy(root).status.value == "INVALID"
        assert result_snapshot == baseline.snapshot
        observed.append(result_snapshot)
        return real(*args, result_snapshot=result_snapshot, **kwargs)

    monkeypatch.setattr(cp, "generate_scientific_report", render)
    summary["big_thesis_plots"] = {
        "status": "complete", "plot_paths": [],
        "point_records": [{"mean": 987654321}],
    }
    result = cp.publish_combined_analysis(
        root, summary, baseline=baseline, language="zh", rebuild_report=True,
    )
    assert observed == [baseline.snapshot]
    assert result["report"]["big_thesis_plots"]["status"] == "blocked"
    assert load_snapshot_or_legacy(root).snapshot == baseline.snapshot
    for name in ("MD_analysis_report.md", "MD_analysis_report.html", "MD_analysis_report_trace.json"):
        assert "987654321" not in (root / "report" / name).read_text(encoding="utf-8")
    assert result["big_thesis_report_plot_count"] == 0
    assert numerical_records(read_manifest(root)) == numerical_records(baseline.manifest)
    stored = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    assert stored == result


def test_report_rebuild_retains_final_report_controls_and_scientific_states(tmp_path, monkeypatch):
    from analysis import combined_publication as cp
    from test_final_report_trust_v0614 import trusted_project
    from workflow import pipeline as wp

    root, snapshot, config = trusted_project(tmp_path, monkeypatch)
    wp.report(config)
    before = read_manifest(root)
    assert before.publication_state == "reports_complete"
    final_before = tuple(record for record in before.artifacts
                         if record.object_id.startswith("final_report:"))
    assert final_before
    final_bytes = {record.relative_path: (root / record.relative_path).read_bytes()
                   for record in final_before}
    summary = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    baseline = cp.capture_combined_publication(root)
    cp.publish_combined_analysis(root, summary, baseline=baseline, rebuild_report=True)

    after = read_manifest(root)
    assert after.publication_state == "reports_complete"
    assert tuple(record for record in after.artifacts
                 if record.object_id.startswith("final_report:")) == final_before
    assert all((root / relative).read_bytes() == content for relative, content in final_bytes.items())
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS"
    assert loaded.snapshot == snapshot
    assert numerical_records(after) == numerical_records(before)
    trace = json.loads((root / "report/MD_analysis_report_trace.json").read_text(encoding="utf-8"))
    statuses = {row["result_key"]: row["status"] for row in trace["rendered_results"]}
    assert statuses == {result.key: result.status.value for result in snapshot.results}
    assert "SUSPECT" in statuses.values()
    assert "NOT_APPLICABLE" in statuses.values()


@pytest.mark.parametrize("field,value", [
    ("inputs", []), ("selected_analyses", "rmsd"), ("figure_records", "figure"),
    ("figure_records", ["figure"]), ("free_energy_basins", []), ("big_thesis_plots", []),
])
def test_rebuild_rejects_invalid_summary_field_before_rendering(tmp_path, monkeypatch, field, value):
    from analysis import combined_publication as cp

    monkeypatch.setattr(cp, "generate_scientific_report", lambda *a, **k: pytest.fail("renderer called"))
    with pytest.raises(ValueError):
        cp.rebuild_combined_report(tmp_path, {field: value}, "zh")


def test_combined_summary_keeps_publication_and_numbers(tmp_path, monkeypatch):
    from analysis import combined_publication as cp

    root, summary = publication_case(tmp_path, monkeypatch)
    monkeypatch.setattr(cp, "generate_scientific_report", lambda *a, **k: pytest.fail("unexpected rebuild"))
    before = load_snapshot_or_legacy(root)
    first = read_manifest(root)
    baseline = cp.capture_combined_publication(root)
    summary["selected_residues"] = {"status": "complete", "plot_paths": [], "warnings": []}
    result = cp.publish_combined_analysis(root, summary, baseline=baseline)
    after = load_snapshot_or_legacy(root)
    second = read_manifest(root)
    assert before.status.value == after.status.value == "SUCCESS"
    assert before.snapshot == after.snapshot
    assert numerical_records(first) == numerical_records(second)
    assert second.revision == first.revision + 1
    assert second.result_set_digest == first.result_set_digest
    stored = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    assert stored == result
    assert resolve_metadata_references(stored)["selected_residues"]["status"] == "complete"
    assert not (root / ".analysis_cache/analysis_manifest.json").exists()


def test_summary_restores_identity_and_normalizes_without_mutation(tmp_path, monkeypatch):
    from analysis import combined_publication as cp

    root, summary = publication_case(tmp_path, monkeypatch)
    before = load_snapshot_or_legacy(root)
    baseline = cp.capture_combined_publication(root)
    assert (root / ".analysis_cache/analysis_manifest.json").is_file()
    summary["trust_snapshot"] = {"run_id": "fake", "execution_id": "fake",
                                 "result_set_digest": "fake"}
    for field in ("output_root", "summary_json", "trust_manifest", "trust_snapshot_path",
                  "result_set_digest"):
        summary[field] = "fake"
    summary["metric_definitions"] = {"definition": "x" * 9000}
    summary["nested"] = {"metric_definitions": deepcopy(summary["metric_definitions"])}
    summary["runtime_path"] = root / "analysis"
    summary["selected_residues"] = {"status": "complete", "plot_paths": [], "warnings": []}
    original = deepcopy(summary)
    expanded = resolve_metadata_references(original)
    result = cp.publish_combined_analysis(root, summary, baseline=baseline)

    assert summary == original
    assert result["trust_snapshot"] == {key: getattr(baseline.snapshot, key) for key in
                                        ("run_id", "execution_id", "result_set_digest")}
    assert result["result_set_digest"] == baseline.snapshot.result_set_digest
    assert result["output_root"] == str(root)
    assert result["summary_json"] == str(root / "analysis_summary.json")
    assert result["trust_manifest"] == str(root / "manifest/artifact_manifest.json")
    assert result["trust_snapshot_path"] == str(root / "results/analysis_results.json")
    assert result["runtime_path"] == str(root / "analysis")
    assert "$ref" in result["nested"]["metric_definitions"]
    resolved = resolve_metadata_references(result)
    assert resolved["metric_definitions"] == expanded["metric_definitions"]
    assert resolved["nested"] == expanded["nested"]
    loaded = load_snapshot_or_legacy(root)
    assert before.status.value == loaded.status.value == "SUCCESS"
    assert before.snapshot == loaded.snapshot
    assert [item.to_dict() for item in loaded.snapshot.results] == [
        item.to_dict() for item in baseline.snapshot.results]
    first = baseline.manifest
    second = read_manifest(root)
    assert second.revision == first.revision + 1
    assert second.result_set_digest == first.result_set_digest
    assert numerical_records(first) == numerical_records(second)
    stored = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    assert stored == result
    assert resolve_metadata_references(stored)["selected_residues"] == original["selected_residues"]
    assert not (root / ".analysis_cache/analysis_manifest.json").exists()
    assert [item for item in second.artifacts if item.relative_path != "analysis_summary.json"] == [
        item for item in first.artifacts if item.relative_path != "analysis_summary.json"]
    record = next(item for item in second.artifacts if item.relative_path == "analysis_summary.json")
    assert record.analysis_id == "publication_control"
    assert record.status.value == "NOT_APPLICABLE"
    assert record.method == "combined analysis publication"
    assert dict(record.source_hashes) == {"result_set_digest": baseline.snapshot.result_set_digest}


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), {"not-json"}, {1: "bad-key"}])
def test_invalid_summary_leaves_valid_publication(tmp_path, monkeypatch, invalid):
    from analysis import combined_publication as cp

    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    before = (root / "analysis_summary.json").read_bytes()
    cache = (root / ".analysis_cache/analysis_manifest.json").read_bytes()
    summary["invalid"] = invalid
    with pytest.raises((TypeError, ValueError)):
        cp.publish_combined_analysis(root, summary, baseline=baseline)
    assert (root / "analysis_summary.json").read_bytes() == before
    assert (root / ".analysis_cache/analysis_manifest.json").read_bytes() == cache
    assert cp.capture_combined_publication(root) == baseline
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"


def test_stale_baseline_rejects_without_replacing_latest_summary(tmp_path, monkeypatch):
    from analysis import combined_publication as cp

    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    cp.publish_combined_analysis(root, summary, baseline=baseline)
    latest = cp.capture_combined_publication(root)
    before = (root / "analysis_summary.json").read_bytes()
    summary["stale"] = True
    with pytest.raises(ValueError, match="baseline is stale"):
        cp.publish_combined_analysis(root, summary, baseline=baseline)
    assert (root / "analysis_summary.json").read_bytes() == before
    assert cp.capture_combined_publication(root) == latest


@pytest.mark.parametrize("cancel_at", [1, 2])
def test_cancellation_preserves_valid_baseline(tmp_path, monkeypatch, cancel_at):
    from analysis import combined_publication as cp
    from workflow.errors import WorkflowCancelled

    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    before = (root / "analysis_summary.json").read_bytes()
    cache = (root / ".analysis_cache/analysis_manifest.json").read_bytes()
    calls = []

    def cancelled():
        calls.append(True)
        return len(calls) == cancel_at

    summary["selected_residues"] = {"status": "complete"}
    with pytest.raises(WorkflowCancelled):
        cp.publish_combined_analysis(root, summary, baseline=baseline, cancelled=cancelled)
    assert len(calls) == cancel_at
    assert (root / "analysis_summary.json").read_bytes() == before
    assert (root / ".analysis_cache/analysis_manifest.json").read_bytes() == cache
    assert cp.capture_combined_publication(root) == baseline
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
