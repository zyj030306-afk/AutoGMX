import csv
import hashlib
import json
from pathlib import Path

import pytest

from analysis import legacy_result_adapter, scientific_report
from analysis.frame_sources import build_frame_sources
from analysis.metadata_references import metadata_reference
from analysis.provenance import build_run_provenance
from analysis.report_evidence import (
    build_bound_report_evidence,
    normalize_frozen_report_evidence,
)
from analysis.result_model import AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning
from analysis.result_registry import AnalysisResultRegistry
from analysis.scientific_validation import ScientificValidationResult
from workflow.file_identity import StrongFileIdentityRegistry, strong_file_identity_scope


RUN = "report-run"
EXECUTION = "report-execution"


def materialized(tmp_path, *, frames=42, status="OK"):
    path = tmp_path / "materialized.xtc"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"materialized trajectory evidence\n" + bytes(range(32)))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    role = {
        "role": "aligned", "path": str(path), "sha256": digest,
        "frame_count": frames, "time_axis_status": status,
        "actual_timestamps_ps": list(range(frames)) if type(frames) is int and frames >= 0 else [],
    }
    return path, digest, role


def outcome(path, digest, *, oid="pca:system", analysis="pca", target="system",
            status="produced", validation=None):
    value = {
        "id": oid, "analysis": analysis, "target": target, "status": status,
        "outputs": [], "trajectory_role": "aligned",
        "provenance": {
            "parameters": {
                "trajectory_role": "aligned", "trajectory_path": str(path),
                "trajectory_sha256": digest,
            },
            "trajectory_policy": {
                "metric_trajectory_role": "aligned",
                "metric_trajectory_path": str(path),
                "metric_trajectory_sha256": digest,
            },
        },
    }
    if validation is not None:
        value["scientific_validation"] = validation
    return value


def source(path, digest, *, oid="pca:system", analysis="pca", target="system", **extra):
    value = {
        "outcome_id": oid, "analysis": analysis, "target": target,
        "status": "produced", "trajectory_role": "aligned",
        "trajectory_path": str(path.resolve()), "trajectory_sha256": digest,
        "actual_frame_count": 42, "actual_reader_status": "OK",
        "sampling_policy": "full_selected_interval", "derived_source": None,
    }
    value.update(extra)
    return value


def capability(frames=42):
    return {
        "schema_version": 1, "stage": "realized", "reference_mode": "tpr",
        "selected_frame_count": frames, "selected_start_ps": 0.0,
        "selected_end_ps": float(frames - 1), "role_frame_counts": {"aligned": frames},
        "is_single_frame": frames == 1, "has_temporal_variation": frames >= 2,
        "capabilities": {"pca": {
            "status": "AVAILABLE", "reason": None, "frame_count": frames,
            "trajectory_role": "aligned", "temporal_semantics": "TIME_SERIES",
        }},
    }


def built_record(tmp_path, **source_overrides):
    path, digest, role = materialized(tmp_path)
    current_outcome = outcome(path, digest)
    record = build_bound_report_evidence(
        standard={"pca_diagnostics": {"PCAConfidenceAssessment": {"level": "HIGH"}}},
        outcomes=[current_outcome], trajectory_capability=capability(),
        frame_sources=[source(path, digest, **source_overrides)],
        run_id=RUN, execution_id=EXECUTION, trajectory_roles={"aligned": role},
        heavy_sampling={},
    )["pca:system"]
    return path, digest, role, current_outcome, record


def attach(record, *, result_key="pca_projection::system", status="SUCCESS", diagnostics=None):
    value = json.loads(json.dumps(record))
    value["result_key"] = result_key
    value["result_status"] = status
    value["frame_sources"][0]["result_key"] = result_key
    value["pca_diagnostics"] = diagnostics
    value["pca_diagnostics_reason"] = "" if diagnostics else "result_local_diagnostics_unavailable"
    return normalize_frozen_report_evidence(value)


def snapshot_with(record=None, *, status=AnalysisStatus.SUCCESS, details=None):
    result_details = dict(details or {})
    if record is not None:
        result_details["report_evidence"] = record
    failure = (AnalysisFailure("PCA_INVALID", "invalid frozen PCA")
               if status in {AnalysisStatus.INVALID, AnalysisStatus.BLOCKED} else None)
    result = AnalysisResult(
        "pca_projection", "system", RUN, EXECUTION, status,
        details=result_details, failure=failure,
        warnings=(AnalysisWarning("PCA_LOW_CONFIDENCE", "poor coverage"),)
        if status is AnalysisStatus.SUSPECT else (),
    )
    registry = AnalysisResultRegistry(RUN, EXECUTION)
    registry.register(result)
    return registry.freeze()


def report_texts(report):
    paths = [report["markdown"], report["html"], report["figure_statistics"],
             report["summary_evidence_csv"], report["frame_sources"],
             report["trace"], report["manifest"]]
    return [Path(path).read_text(encoding="utf-8-sig") for path in paths]


def test_builder_proves_real_materialized_bytes_and_never_copies_standard_pca(tmp_path):
    _path, _digest, _role, _outcome, record = built_record(tmp_path)
    assert record["available"] is True
    assert record["frame_sources"][0]["actual_frame_count"] == 42
    assert record["trajectory_capability"]["selected_frame_count"] == 42
    assert record["pca_diagnostics"] is None
    assert "HIGH" not in json.dumps(record)


@pytest.mark.parametrize(("change", "reason"), [
    ({"actual_frame_count": True}, "invalid_actual_frame_count"),
    ({"actual_frame_count": -1}, "invalid_actual_frame_count"),
    ({"actual_frame_count": None, "planned_frame_count": 99}, "invalid_actual_frame_count"),
    ({"actual_reader_status": "FAILED"}, "actual_reader_status_not_ok"),
    ({"trajectory_sha256": "0" * 64}, "outcome_source_mismatch"),
])
def test_builder_rejects_unobserved_or_mismatched_frame_evidence(tmp_path, change, reason):
    _path, _digest, _role, _outcome, record = built_record(tmp_path, **change)
    assert record["available"] is False and record["reason"] == reason


def test_duplicate_outcome_and_source_role_ambiguity_fail_closed(tmp_path):
    path, digest, role = materialized(tmp_path)
    current = outcome(path, digest)
    kwargs = dict(
        standard={}, trajectory_capability=capability(), run_id=RUN,
        execution_id=EXECUTION, trajectory_roles={"aligned": role}, heavy_sampling={},
    )
    duplicate = build_bound_report_evidence(
        outcomes=[current, dict(current)], frame_sources=[source(path, digest)], **kwargs,
    )["pca:system"]
    ambiguous = build_bound_report_evidence(
        outcomes=[current], frame_sources=[source(path, digest), source(path, digest)], **kwargs,
    )["pca:system"]
    assert duplicate["reason"] == "duplicate_outcome_id"
    assert ambiguous["reason"] == "ambiguous_source_role_or_path"


def test_frame_source_builder_retains_outcome_and_actual_reader_state(tmp_path):
    path, digest, role = materialized(tmp_path)
    current = outcome(path, digest)
    rows = build_frame_sources([current], {"aligned": role}, {})
    assert len(rows) == 1
    assert rows[0]["outcome_id"] == "pca:system"
    assert rows[0]["actual_reader_status"] == "OK"
    assert rows[0]["actual_frame_count"] == 42


@pytest.mark.parametrize("has_evidence", [False, True])
def test_external_standard_injection_is_absent_from_all_report_formats_and_real_pdf(tmp_path,
                                                                                   has_evidence):
    diagnostics = {"PCAConfidenceAssessment": {"level": "LOW", "raw_metrics": {"cosine": 0.5}}}
    _path, _digest, _role, _outcome, record = built_record(tmp_path)
    frozen = attach(record, status="INVALID", diagnostics=diagnostics)
    snapshot = snapshot_with(frozen if has_evidence else None, status=AnalysisStatus.INVALID,
                             details={"scientific_validation": {"status": "INVALID"}})
    standard = {
        "pca_diagnostics": {"PCAConfidenceAssessment": {"level": "HIGH"},
                            "cosine_content": 0.123456789},
        "trajectory_capability": {"selected_frame_count": 987654321},
        "frame_sources": [{"actual_frame_count": 987654321}],
    }
    report = scientific_report.generate_scientific_report(
        tmp_path / "render", {}, ["pca"], standard, [], result_snapshot=snapshot,
    )
    forbidden = ("987654321", "0.123456789", "HIGH")
    for text in report_texts(report):
        assert all(value not in text for value in forbidden)
    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    if has_evidence:
        assert "冻结 PCA 失败/可疑诊断" in markdown and "LOW" in markdown
    else:
        assert "未知/未记录" in markdown and "report_evidence_missing" in markdown
    matplotlib = pytest.importorskip("matplotlib")
    pypdf = pytest.importorskip("pypdf")
    assert matplotlib and report["pdf"]
    pdf_text = "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(report["pdf"]).pages)
    assert all(value not in pdf_text for value in forbidden)
    if has_evidence:
        assert "LOW" in pdf_text
    else:
        assert "report_evidence_missing" in pdf_text


def test_frozen_count_survives_caller_mutation_and_lineage_matches_trace_manifest(tmp_path,
                                                                                monkeypatch):
    _path, _digest, _role, _outcome, record = built_record(tmp_path)
    frozen = attach(record)
    snapshot = snapshot_with(frozen)
    digest = snapshot.result_set_digest
    record["frame_sources"][0]["actual_frame_count"] = 999
    record["trajectory_capability"]["selected_frame_count"] = 999
    monkeypatch.setattr(scientific_report, "_write_pdf", lambda *args: None)
    report = scientific_report.generate_scientific_report(
        tmp_path / "render", {}, ["pca"], {}, [], result_snapshot=snapshot,
    )
    assert snapshot.result_set_digest == digest
    texts = report_texts(report)
    assert any("42" in text for text in texts)
    assert all("999" not in text for text in texts)
    trace = json.loads(Path(report["trace"]).read_text(encoding="utf-8"))
    manifest = json.loads(Path(report["manifest"]).read_text(encoding="utf-8"))
    for payload in (trace["summary_evidence"], manifest["summary_evidence"]):
        assert payload["run_id"] == RUN and payload["execution_id"] == EXECUTION
        assert payload["result_set_digest"] == digest
        assert payload["frame_sources"][0]["result_key"] == "pca_projection::system"


def test_missing_conflicting_and_metadata_referenced_evidence_are_conservative(tmp_path,
                                                                               monkeypatch):
    monkeypatch.setattr(scientific_report, "_write_pdf", lambda *args: None)
    missing = snapshot_with(status=AnalysisStatus.SUCCESS)
    missing_report = scientific_report.generate_scientific_report(
        tmp_path / "missing", {}, ["pca"], {}, [], result_snapshot=missing,
    )
    assert "未知/未记录" in Path(missing_report["markdown"]).read_text(encoding="utf-8")

    _path, _digest, _role, _outcome, record = built_record(tmp_path / "reference")
    frozen = attach(record)
    referenced_details = {
        "canonical_report_evidence": frozen,
        "report_evidence": metadata_reference("#/canonical_report_evidence", frozen),
    }
    referenced = snapshot_with(details=referenced_details)
    projection = scientific_report._frozen_summary_evidence(referenced)
    assert projection["available"] is True
    assert projection["frame_sources"][0]["actual_frame_count"] == 42

    second = json.loads(json.dumps(frozen))
    second["result_key"] = "pca_projection::other"
    second["target"] = "other"
    second["frame_sources"][0]["result_key"] = second["result_key"]
    second["frame_sources"][0]["target"] = "other"
    second["trajectory_capability"]["selected_frame_count"] = 43
    second["trajectory_capability"]["role_frame_counts"]["aligned"] = 43
    second["trajectory_capability"]["capabilities"]["pca"]["frame_count"] = 43
    second["trajectory_capability"]["is_single_frame"] = False
    other = AnalysisResult("pca_projection", "other", RUN, EXECUTION,
                           AnalysisStatus.SUCCESS, details={"report_evidence": second})
    registry = AnalysisResultRegistry(RUN, EXECUTION)
    registry.register(referenced.results[0])
    registry.register(other)
    conflict = scientific_report._frozen_summary_evidence(registry.freeze())
    assert conflict["trajectory_capability"] is None
    assert "trajectory_capability_conflict" in conflict["reason"]


@pytest.mark.parametrize("missing_at", ["source", "materialized"])
def test_missing_actual_reader_state_never_defaults_to_ok(tmp_path, missing_at):
    path, digest, role = materialized(tmp_path)
    row = source(path, digest)
    if missing_at == "source":
        del row["actual_reader_status"]
        expected = "actual_reader_status_not_ok"
    else:
        del role["time_axis_status"]
        expected = "materialized_source_unverified"
    record = build_bound_report_evidence(
        standard={}, outcomes=[outcome(path, digest)], trajectory_capability=capability(),
        frame_sources=[row], run_id=RUN, execution_id=EXECUTION,
        trajectory_roles={"aligned": role},
    )["pca:system"]
    assert record["available"] is False and record["reason"] == expected


@pytest.mark.parametrize(("field_path", "bad"), [
    (("schema_version",), True),
    (("frame_sources", 0, "trajectory_role"), ""),
    (("frame_sources", 0, "trajectory_role"), "invented_role"),
    (("frame_sources", 0, "trajectory_path"), "relative.xtc"),
    (("frame_sources", 0, "trajectory_path"), 42),
    (("frame_sources", 0, "trajectory_sha256"), "g" * 64),
    (("frame_sources", 0, "actual_reader_status"), None),
    (("frame_sources", 0, "actual_frame_count"), True),
    (("frame_sources", 0, "sampling_policy"), ["capped"]),
    (("frame_sources", 0, "derived_source"), "relative.xvg"),
    (("trajectory_capability", "schema_version"), True),
    (("trajectory_capability", "stage"), "preflight"),
    (("trajectory_capability", "reference_mode"), ["tpr"]),
    (("trajectory_capability", "selected_frame_count"), True),
    (("trajectory_capability", "role_frame_counts", "aligned"), -1),
    (("trajectory_capability", "is_single_frame"), 0),
    (("trajectory_capability", "has_temporal_variation"), False),
    (("trajectory_capability", "capabilities", "pca", "frame_count"), 43),
    (("trajectory_capability", "capabilities", "pca", "status"), "INVENTED"),
    (("trajectory_capability", "capabilities", "pca", "trajectory_role"), "absent"),
    (("trajectory_capability", "capabilities", "pca", "temporal_semantics"), "SNAPSHOT"),
    (("trajectory_capability", "capabilities", "pca", "reason"), 99),
])
def test_normalizer_rejects_invalid_source_and_capability_fields(tmp_path, field_path, bad):
    *_rest, record = built_record(tmp_path)
    cursor = record
    for key in field_path[:-1]:
        cursor = cursor[key]
    cursor[field_path[-1]] = bad
    normalized = normalize_frozen_report_evidence(record)
    assert normalized["available"] is False


def test_builder_reuses_strong_registry_and_rejects_unstable_hash(tmp_path, monkeypatch):
    path, digest, role = materialized(tmp_path)
    registry = StrongFileIdentityRegistry()
    kwargs = dict(standard={}, outcomes=[outcome(path, digest)],
                  trajectory_capability=capability(), frame_sources=[source(path, digest)],
                  run_id=RUN, execution_id=EXECUTION, trajectory_roles={"aligned": role})
    with strong_file_identity_scope(registry):
        assert build_bound_report_evidence(**kwargs)["pca:system"]["available"] is True
    assert registry.requests >= 2 and registry.actual_full_reads == 1
    def unstable(_path):
        raise OSError("File changed during exact SHA-256 read")
    monkeypatch.setattr(registry, "sha256", unstable)
    with strong_file_identity_scope(registry):
        rejected = build_bound_report_evidence(**kwargs)["pca:system"]
    assert rejected["reason"] == "materialized_source_unverified"


@pytest.mark.parametrize("status", [AnalysisStatus.SUSPECT, AnalysisStatus.BLOCKED])
def test_suspect_and_blocked_diagnostics_are_labeled_and_status_stays_frozen(tmp_path,
                                                                          monkeypatch, status):
    *_rest, record = built_record(tmp_path)
    diagnostics = {"PCAConfidenceAssessment": {"level": "LOW", "reasons": ["poor coverage"]}}
    frozen = attach(record, status=status.value, diagnostics=diagnostics)
    snapshot = snapshot_with(frozen, status=status)
    before = snapshot.to_dict()
    monkeypatch.setattr(scientific_report, "_write_pdf", lambda *_: None)
    report = scientific_report.generate_scientific_report(
        tmp_path / "render", {}, ["pca"],
        {"pca_diagnostics": {"PCAConfidenceAssessment": {"level": "HIGH"}}}, [],
        result_snapshot=snapshot,
    )
    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    assert "冻结 PCA 失败/可疑诊断" in markdown and "LOW" in markdown
    assert all("HIGH" not in text for text in report_texts(report))
    assert snapshot.to_dict() == before


@pytest.mark.parametrize("status", [AnalysisStatus.INVALID, AnalysisStatus.SUSPECT])
def test_adapter_freezes_final_result_local_diagnostics_and_blocked_dependency(tmp_path,
                                                                              monkeypatch, status):
    path, digest, role = materialized(tmp_path)
    tpr = tmp_path / "input.tpr"
    tpr.write_bytes(b"adapter provenance input")
    run = build_run_provenance(
        root=tmp_path, project_id="report-adapter", workflow_version="0.6.34",
        analysis_version="0.6.34", tpr=tpr, source_trajectory=path,
        analysis_trajectory=path, system_atom_count=4, object_registry={}, execution_id=EXECUTION,
    )
    projection = tmp_path / "pc1_pc2.xvg"
    projection.write_text('@ xaxis label "PC1"\n@ yaxis label "PC2"\n0 1\n1 2\n', encoding="utf-8")
    stale = {"PCAConfidenceAssessment": {"level": "HIGH"}, "cosine_content": 0.123456789}
    diagnostics = {"PCAConfidenceAssessment": {"level": "LOW", "reasons": ["final recheck"]}}
    current = outcome(path, digest, validation={"status": "SUCCESS", "details": {"diagnostics": stale}})
    current["outputs"] = [str(projection)]
    dependent = outcome(path, digest, oid="free_energy_landscape:system", analysis="free_energy_landscape")
    rows = [source(path, digest), source(path, digest, oid=dependent["id"], analysis=dependent["analysis"])]
    records = build_bound_report_evidence(
        standard={}, outcomes=[current, dependent], trajectory_capability=capability(),
        frame_sources=rows, run_id=run.run_id, execution_id=run.execution_id,
        trajectory_roles={"aligned": role},
    )
    monkeypatch.setattr(legacy_result_adapter, "validate_scientific_evidence", lambda *_args, **_kwargs:
        ScientificValidationResult(status, "PCA_FINAL_RECHECK", "final adapter check",
                                   {"diagnostics": diagnostics}))
    draft = legacy_result_adapter.adapt_current_analysis(
        tmp_path, standard={"pca_diagnostics": stale}, provenance=run,
        analysis_outcomes=[current, dependent], report_evidence=records,
        output_provenance={str(projection): {"analysis": "pca", "status": "produced",
                                            "outcome_id": current["id"], "output": str(projection)}},
    )
    snapshot = draft.freeze()
    pca = snapshot.get("pca_projection::system")
    frozen = pca.to_dict()["details"]["report_evidence"]
    assert pca.status is status and frozen["result_status"] == status.value
    assert frozen["pca_diagnostics"] == diagnostics
    assert "HIGH" not in json.dumps(frozen) and "0.123456789" not in json.dumps(frozen)
    blocked = snapshot.get("free_energy_landscape::system")
    blocked_evidence = blocked.to_dict()["details"]["report_evidence"]
    assert blocked.status is AnalysisStatus.BLOCKED
    assert blocked_evidence["available"] is True and blocked_evidence["result_status"] == "BLOCKED"
    assert blocked_evidence["pca_diagnostics"] is None
