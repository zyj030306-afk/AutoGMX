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
        assert "pca_projection::system" in pdf_text and "INVALID" in pdf_text
        assert "diagnostic_only" in pdf_text and "investigation only" in pdf_text
        rows = list(csv.DictReader(Path(report["summary_evidence_csv"]).open(encoding="utf-8-sig")))
        pca_row = next(row for row in rows if row["section"] == "pca_diagnostics")
        assert pca_row["result_statuses"] == "INVALID"
        assert "diagnostic_only" in pca_row["usage"]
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


@pytest.mark.parametrize("conflicting_field", [None, "actual_frame_count", "trajectory_sha256"])
def test_same_materialized_source_across_objects_requires_matching_measurements(tmp_path,
                                                                               conflicting_field):
    path, digest, role = materialized(tmp_path)
    records = []
    for target in ("first", "second"):
        oid = f"pca:{target}"
        measured_role = dict(role)
        measured_count = 43 if target == "second" and conflicting_field == "actual_frame_count" else 42
        measured_role["frame_count"] = measured_count
        record = build_bound_report_evidence(
            standard={}, outcomes=[outcome(path, digest, oid=oid, target=target)],
            trajectory_capability=None,
            frame_sources=[source(path, digest, oid=oid, target=target,
                                  actual_frame_count=measured_count)],
            run_id=RUN, execution_id=EXECUTION, trajectory_roles={"aligned": measured_role},
        )[oid]
        assert record["available"] is True
        frozen = attach(record, result_key=f"pca_projection::{target}")
        # The consumer does not reread bytes: a contradictory individually
        # schema-valid hash must still be rejected across frozen results.
        if target == "second" and conflicting_field == "trajectory_sha256":
            frozen["frame_sources"][0]["trajectory_sha256"] = "0" * 64
        records.append(AnalysisResult("pca_projection", target, RUN, EXECUTION,
                                     AnalysisStatus.SUCCESS, details={"report_evidence": frozen}))
    registry = AnalysisResultRegistry(RUN, EXECUTION)
    for result in records:
        registry.register(result)
    snapshot = registry.freeze()
    before = snapshot.to_dict()
    projection = scientific_report._frozen_summary_evidence(snapshot)
    if conflicting_field:
        assert projection["frame_sources"] == [] and projection["available"] is False
        assert "frame_source_conflict" in projection["reason"]
        assert {item["result_key"] for item in projection["component_reasons"]["frame_sources"]} == {
            "pca_projection::first", "pca_projection::second"}
    else:
        assert [row["actual_frame_count"] for row in projection["frame_sources"]] == [42, 42]
        assert {row["result_key"] for row in projection["frame_sources"]} == {
            "pca_projection::first", "pca_projection::second"}
    assert snapshot.to_dict() == before


def test_partially_available_summary_preserves_component_reasons_in_every_format(tmp_path):
    *_rest, record = built_record(tmp_path)
    record["trajectory_capability"] = None
    record["trajectory_capability_reason"] = "capability_not_realized"
    snapshot = snapshot_with(attach(record))
    projection = scientific_report._frozen_summary_evidence(snapshot)
    assert projection["available"] is True
    assert projection["frame_sources"][0]["actual_frame_count"] == 42
    expected = {"trajectory_capability": "capability_not_realized",
                "pca_diagnostics": "result_local_diagnostics_unavailable"}
    for component, reason in expected.items():
        assert projection["component_reasons"][component] == [
            {"result_key": "pca_projection::system", "reason": reason}]
    report = scientific_report.generate_scientific_report(
        tmp_path / "render", {}, ["pca"], {}, [], result_snapshot=snapshot)
    for key in ("markdown", "html", "summary_evidence_csv", "trace", "manifest"):
        text = Path(report[key]).read_text(encoding="utf-8-sig")
        assert all(reason in text for reason in expected.values())
    rows = list(csv.DictReader(Path(report["summary_evidence_csv"]).open(encoding="utf-8-sig")))
    for component, reason in expected.items():
        assert any(row["section"] == component and row["reason"] == reason
                   and row["result_keys"] == "pca_projection::system" and row["value"] == ""
                   for row in rows)
    pypdf = pytest.importorskip("pypdf")
    pdf_text = "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(report["pdf"]).pages)
    assert all(reason in pdf_text for reason in expected.values())


@pytest.mark.parametrize("missing_components", [
    ("trajectory_capability",), ("pca_diagnostics",),
    ("trajectory_capability", "pca_diagnostics"),
])
def test_cross_result_partial_components_keep_valid_values_and_associated_unknown_reasons(
        tmp_path, missing_components):
    diagnostics = {"PCAConfidenceAssessment": {"level": "LOW"}}
    registry = AnalysisResultRegistry(RUN, EXECUTION)
    for target in ("recorded", "partial"):
        path, digest, role = materialized(tmp_path / target)
        oid = f"pca:{target}"
        record = build_bound_report_evidence(
            standard={}, outcomes=[outcome(path, digest, oid=oid, target=target)],
            trajectory_capability=(None if target == "partial"
                                   and "trajectory_capability" in missing_components else capability()),
            frame_sources=[source(path, digest, oid=oid, target=target)],
            run_id=RUN, execution_id=EXECUTION, trajectory_roles={"aligned": role},
        )[oid]
        assert record["available"] is True
        frozen = attach(record, result_key=f"pca_projection::{target}",
                        diagnostics=(None if target == "partial"
                                     and "pca_diagnostics" in missing_components else diagnostics))
        registry.register(AnalysisResult("pca_projection", target, RUN, EXECUTION,
                                         AnalysisStatus.SUCCESS, details={"report_evidence": frozen}))
    snapshot = registry.freeze()
    before = snapshot.to_dict()
    projection = scientific_report._frozen_summary_evidence(snapshot)
    assert projection["trajectory_capability"]["selected_frame_count"] == 42
    assert projection["pca_diagnostics"] == diagnostics
    assert len(projection["frame_sources"]) == 2
    reasons = {"trajectory_capability": "capability_not_realized",
               "pca_diagnostics": "result_local_diagnostics_unavailable"}
    for component in missing_components:
        assert projection["component_reasons"][component] == [
            {"result_key": "pca_projection::partial", "reason": reasons[component]}]
    report = scientific_report.generate_scientific_report(
        tmp_path / "render", {}, ["pca"], {}, [], result_snapshot=snapshot)
    for key in ("markdown", "html", "summary_evidence_csv", "trace", "manifest"):
        text = Path(report[key]).read_text(encoding="utf-8-sig")
        assert "LOW" in text and "42" in text
        for component in missing_components:
            assert reasons[component] in text and "pca_projection::partial" in text
    rows = list(csv.DictReader(Path(report["summary_evidence_csv"]).open(encoding="utf-8-sig")))
    for component in missing_components:
        assert any(row["section"] == component and row["value"] for row in rows)
        assert any(row["section"] == component and row["reason"] == reasons[component]
                   and row["result_keys"] == "pca_projection::partial" and not row["value"]
                   for row in rows)
    frame_json = json.loads(Path(report["frame_sources"]).read_text(encoding="utf-8"))
    assert [row["actual_frame_count"] for row in frame_json["frame_sources"]] == [42, 42]
    assert frame_json["result_set_digest"] == snapshot.result_set_digest
    pypdf = pytest.importorskip("pypdf")
    pdf_text = "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(report["pdf"]).pages)
    assert "LOW" in pdf_text and "42" in pdf_text
    for component in missing_components:
        assert reasons[component] in pdf_text and "pca_projection::partial" in pdf_text
    assert snapshot.to_dict() == before


def test_source_conflict_only_suppresses_affected_rows_and_retains_reasons_across_formats(tmp_path):
    shared_path, shared_hash, shared_role = materialized(tmp_path / "shared")
    independent_path, independent_hash, independent_role = materialized(tmp_path / "independent")
    registry = AnalysisResultRegistry(RUN, EXECUTION)
    for target, path, digest, role, count in (
            ("first", shared_path, shared_hash, shared_role, 42),
            ("second", shared_path, shared_hash, shared_role, 43),
            ("independent", independent_path, independent_hash, independent_role, 42)):
        oid = f"pca:{target}"
        record = build_bound_report_evidence(
            standard={}, outcomes=[outcome(path, digest, oid=oid, target=target)],
            trajectory_capability=None,
            frame_sources=[source(path, digest, oid=oid, target=target, actual_frame_count=count)],
            run_id=RUN, execution_id=EXECUTION,
            trajectory_roles={"aligned": {**role, "frame_count": count}},
        )[oid]
        assert record["available"] is True
        frozen = attach(record, result_key=f"pca_projection::{target}",
                        diagnostics={"PCAConfidenceAssessment": {"level": "LOW"}})
        registry.register(AnalysisResult("pca_projection", target, RUN, EXECUTION,
                                         AnalysisStatus.SUCCESS, details={"report_evidence": frozen}))
    snapshot = registry.freeze()
    before = snapshot.to_dict()
    projection = scientific_report._frozen_summary_evidence(snapshot)
    assert [row["result_key"] for row in projection["frame_sources"]] == ["pca_projection::independent"]
    report = scientific_report.generate_scientific_report(
        tmp_path / "render", {}, ["pca"], {}, [], result_snapshot=snapshot)
    for key in ("markdown", "html", "summary_evidence_csv", "frame_sources", "trace", "manifest"):
        assert "frame_source_conflict" in Path(report[key]).read_text(encoding="utf-8-sig")
    frame_json = json.loads(Path(report["frame_sources"]).read_text(encoding="utf-8"))
    assert frame_json["available"] is True
    assert [row["actual_frame_count"] for row in frame_json["frame_sources"]] == [42]
    assert {item["result_key"] for item in frame_json["component_reasons"]} == {
        "pca_projection::first", "pca_projection::second"}
    assert "指标实际轨迹来源证据缺失" in Path(report["markdown"]).read_text(encoding="utf-8")
    pypdf = pytest.importorskip("pypdf")
    pdf_text = "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(report["pdf"]).pages)
    assert "frame_source_conflict" in pdf_text
    assert snapshot.to_dict() == before


@pytest.mark.parametrize("corruption", ["pointer", "digest", "source_hash"])
def test_frozen_consumer_rejects_corrupt_reference_or_hash_without_external_fallback(tmp_path,
                                                                                  corruption):
    *_rest, record = built_record(tmp_path)
    frozen = attach(record)
    reference = metadata_reference("#/canonical_report_evidence", frozen)
    if corruption == "pointer":
        reference["$ref"] = reference["source"] = "#/missing"
    elif corruption == "digest":
        reference["sha256"] = "0" * 64
    else:
        frozen["frame_sources"][0]["trajectory_sha256"] = "invalid hash"
        reference = metadata_reference("#/canonical_report_evidence", frozen)
    snapshot = snapshot_with(details={"canonical_report_evidence": frozen,
                                      "report_evidence": reference})
    projection = scientific_report._frozen_summary_evidence(snapshot)
    assert projection["available"] is False
    assert projection["frame_sources"] == [] and projection["trajectory_capability"] is None
    assert ("invalid_schema" if corruption == "source_hash" else "metadata_reference_invalid") in projection["reason"]


@pytest.mark.parametrize("producer", ["standalone", "pipeline"])
def test_real_coordinators_bind_observed_materialized_evidence_before_adapter_and_freeze(
        tmp_path, monkeypatch, producer):
    from analysis import pipeline, standalone, trajectory
    from analysis.metadata_references import resolve_metadata_references
    from analysis.result_model import thaw_json
    from test_analysis_trust_standalone_v0614 import _patch_coordinator, _project, _TrustRunner
    from test_analysis_trust_pipeline_v0614 import _setup

    if producer == "standalone":
        _patch_coordinator(monkeypatch)
        inputs, *_ = _project(tmp_path)
        coordinator = standalone
    else:
        config, store = _setup(tmp_path, monkeypatch)
        for name in standalone.ALL_ANALYSES:
            config["analysis"][name] = name == "pca"
        coordinator = pipeline

    observed = {}

    def simulated_reader(path, **_kwargs):
        path = Path(path).resolve()
        assert path.is_file() and path.read_bytes()
        observed[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
        return trajectory.sampling_evidence_from_timestamps(range(42))

    # Commands materialize fixture bytes; only the trajectory reader is
    # simulated. Preserve the production role/path/hash and boundary admission.
    preprocess = coordinator.preprocess_trajectory

    def observed_preprocess(*args, **kwargs):
        processed = preprocess(*args, **kwargs)
        for role in processed["trajectory_roles"].values():
            role.update(simulated_reader(role["path"]).as_dict())
        return processed

    monkeypatch.setattr(coordinator, "preprocess_trajectory", observed_preprocess)
    monkeypatch.setattr(trajectory, "read_actual_sampling_evidence", simulated_reader)
    monkeypatch.setattr(coordinator, "read_actual_sampling_evidence", simulated_reader)
    adapter = coordinator.adapt_current_analysis
    renderer = coordinator.generate_scientific_report
    captured = {}

    def checking_adapter(*args, **kwargs):
        evidence = kwargs["report_evidence"]
        outcomes = {item["id"]: item for item in kwargs["standard"]["analysis_outcomes"]}
        bound = [record for record in evidence.values()
                 if record["available"] and record["analysis"] == "pca"]
        assert bound
        for record in bound:
            assert normalize_frozen_report_evidence(record) == record
            assert record["run_id"] == kwargs["provenance"].run_id
            assert record["execution_id"] == kwargs["provenance"].execution_id
            row = record["frame_sources"][0]
            current = outcomes[record["outcome_id"]]
            assert (row["outcome_id"], row["analysis"], row["target"]) == (
                current["id"], current["analysis"], current["target"])
            assert row["trajectory_sha256"] == observed[row["trajectory_path"]]
            assert row["actual_frame_count"] == 42 and row["actual_reader_status"] == "OK"
            assert record["trajectory_capability"]["selected_frame_count"] == 42
            assert current["provenance"]["parameters"]["trajectory_path"] == row["trajectory_path"]
            assert current["provenance"]["parameters"]["trajectory_sha256"] == row["trajectory_sha256"]
        captured["standard"] = kwargs["standard"]
        captured["bound"] = bound
        return adapter(*args, **kwargs)

    def checking_renderer(*args, result_snapshot=None, **kwargs):
        before = result_snapshot.to_dict()
        projection = scientific_report._frozen_summary_evidence(result_snapshot)
        pca_results = [result for result in result_snapshot.results
                       if result.analysis_id == "pca_projection"]
        assert pca_results
        for result in pca_results:
            record = resolve_metadata_references(thaw_json(result.details))["report_evidence"]
            assert record["available"] is True and record["result_key"] == result.key
            assert record["result_status"] == result.status.value
            assert record["frame_sources"][0]["actual_frame_count"] == 42
        # Mutate the actual producer-owned caller dict after the complete
        # adapter/freeze flow. Frozen evidence and lineage must be unchanged.
        captured["standard"]["frame_sources"][0]["actual_frame_count"] = 999
        captured["standard"]["trajectory_capability"] = {"selected_frame_count": 999}
        captured["standard"]["pca_diagnostics"] = {"injected": "HIGH"}
        assert scientific_report._frozen_summary_evidence(result_snapshot) == projection
        assert result_snapshot.to_dict() == before
        captured["snapshot"] = result_snapshot
        return renderer(*args, result_snapshot=result_snapshot, **kwargs)

    monkeypatch.setattr(coordinator, "adapt_current_analysis", checking_adapter)
    monkeypatch.setattr(coordinator, "generate_scientific_report", checking_renderer)
    if producer == "standalone":
        summary = standalone.run_standalone_analysis(
            inputs, tmp_path / "out", ["pca"], runner=_TrustRunner(), max_analysis_frames=0)
    else:
        summary = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    snapshot = captured["snapshot"]
    assert summary["trust_snapshot"] == {key: getattr(snapshot, key) for key in (
        "run_id", "execution_id", "result_set_digest")}
    assert scientific_report._frozen_summary_evidence(snapshot)["frame_sources"]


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
    report = scientific_report.generate_scientific_report(
        tmp_path / "render", {}, ["pca"],
        {"pca_diagnostics": {"PCAConfidenceAssessment": {"level": "HIGH"}}}, [],
        result_snapshot=snapshot,
    )
    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    assert "冻结 PCA 失败/可疑诊断" in markdown and "LOW" in markdown
    assert all("HIGH" not in text for text in report_texts(report))
    pypdf = pytest.importorskip("pypdf")
    pdf_text = "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(report["pdf"]).pages)
    assert "pca_projection::system" in pdf_text and status.value in pdf_text
    assert "diagnostic_only" in pdf_text and "investigation only" in pdf_text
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
