
from analysis.report_consistency import *
from analysis.result_model import AnalysisStatus, FrameSamplingMetadata, AnalysisWarning
import pytest
from dataclasses import replace
import math
import json
from analysis.provenance import canonical_json

def change_result(t, **changes):
    return replace(t, rendered_results=(replace(t.rendered_results[0], **changes),))

def assert_issue(report, code, key):
    assert report.status == "FAIL"
    assert any(i.code == code and i.result_key == key for i in report.issues)

def trace(value=1.0, **kw):
    r=RenderedResult("obj", AnalysisStatus.SUCCESS, {"mean":value}, FrameSamplingMetadata(10,5,5,2,0,9), **kw)
    return ReportRenderTrace(1,"r","run","exec","digest",(r,))

def test_pass_and_tolerance():
    assert validate_report_consistency(trace(), trace(1.0+1e-9), current_execution=True).status == "PASS"


def test_final_suppressed_numbers_match_detailed_diagnostics_without_interpretation():
    """SUSPECT diagnostics may be detailed-only; final has no numeric claim."""
    warning = (AnalysisWarning('SUSPECT_FIT', 'Review fit'),)
    final = replace(trace(), rendered_results=(RenderedResult('rmsd::ligand_after_protein_fit',
        AnalysisStatus.SUSPECT, {}, warnings=warning),))
    detailed = replace(final, rendered_results=(replace(final.rendered_results[0], statistics={'mean': 9.9}),))
    report = validate_report_consistency(final, detailed, current_execution=True)
    assert report.status == 'PASS' and not report.numeric_comparison_performed

def test_run_mismatch_skips_numeric():
    a=trace(); t=trace(); b=ReportRenderTrace(1,"r","other","exec","digest",t.rendered_results)
    x=validate_report_consistency(a,b); assert x.status=="REPORT_SOURCE_MISMATCH" and not x.numeric_comparison_performed

def test_hard_failures():
    assert validate_report_consistency(trace(), trace(2)).status == "FAIL"

def test_execution_digest_status_and_metadata_issues():
    a=trace(); t=trace()
    assert "EXECUTION_MISMATCH" in {i.code for i in validate_report_consistency(a, ReportRenderTrace(1,"r","run","x","digest",t.rendered_results), current_execution=True).issues}
    assert "RESULT_SET_DIGEST_MISMATCH" in {i.code for i in validate_report_consistency(a, ReportRenderTrace(1,"r","run","exec","x",t.rendered_results)).issues}
    bad=RenderedResult("obj", AnalysisStatus.WARNING, {"mean":1}, a.rendered_results[0].sampling, (AnalysisWarning("w","m"),))
    assert "STATUS_MISMATCH" in {i.code for i in validate_report_consistency(a, ReportRenderTrace(1,"r","run","exec","digest",(bad,))).issues}
    altered=RenderedResult("obj", AnalysisStatus.SUCCESS, {"mean":1}, FrameSamplingMetadata(9,5,5,2,0,9), ())
    codes={i.code for i in validate_report_consistency(a, ReportRenderTrace(1,"r","run","exec","digest",(altered,))).issues}
    assert "SAMPLING_MISMATCH" in codes
    warned=RenderedResult("obj", AnalysisStatus.SUCCESS, {"mean":1}, a.rendered_results[0].sampling, (AnalysisWarning("w","m"),))
    assert "WARNINGS_MISMATCH" in {i.code for i in validate_report_consistency(a, ReportRenderTrace(1,"r","run","exec","digest",(warned,))).issues}

@pytest.mark.parametrize("status", [AnalysisStatus.SUSPECT,AnalysisStatus.FAILED,AnalysisStatus.BLOCKED,AnalysisStatus.INVALID,AnalysisStatus.LEGACY_UNVERIFIED])
def test_suppressed_statuses(status):
    r=RenderedResult("obj", status, {}, scientific_interpretation=True)
    a=ReportRenderTrace(1,"r","run","exec","digest",(r,))
    assert any(i.code=="SUPPRESSED_STATUS_INTERPRETATION" for i in validate_report_consistency(a,a).issues)

def test_detailed_only_and_tolerance_boundary():
    extra=RenderedResult("extra", AnalysisStatus.SUCCESS, {"x":9})
    d=ReportRenderTrace(1,"r","run","exec","digest", trace().rendered_results+(extra,))
    assert validate_report_consistency(trace(1+1e-5), d).status == "PASS"

@pytest.mark.parametrize("status", [AnalysisStatus.SUSPECT, AnalysisStatus.FAILED, AnalysisStatus.BLOCKED, AnalysisStatus.INVALID, AnalysisStatus.LEGACY_UNVERIFIED])
def test_detailed_only_suppressed_interpretation_is_rejected(status):
    a = trace()
    extra = RenderedResult("extra", status, {}, scientific_interpretation=True)
    b = replace(a, rendered_results=a.rendered_results + (extra,))
    assert_issue(validate_report_consistency(a, b), "SUPPRESSED_STATUS_INTERPRETATION", "extra")

@pytest.mark.parametrize("field,value,code", [
    ("status", AnalysisStatus.FAILED, "STATUS_MISMATCH"),
    ("sampling", FrameSamplingMetadata(10, 5, 4, 2, 0, 9), "SAMPLING_MISMATCH"),
    ("sampling", FrameSamplingMetadata(10, 5, 5, 2, 1, 9), "SAMPLING_MISMATCH"),
    ("sampling", FrameSamplingMetadata(10, 5, 5, 2, 0, 8), "SAMPLING_MISMATCH"),
    ("sampling", None, "SAMPLING_MISMATCH"),
    ("warnings", (AnalysisWarning("warning", "message"),), "WARNINGS_MISMATCH"),
])
def test_per_result_issue_keys(field, value, code):
    a = trace()
    assert_issue(validate_report_consistency(a, change_result(a, **{field: value})), code, "obj")

def test_object_key_change_and_final_only_result_fail():
    a = trace()
    b = change_result(a, result_key="other-object")
    assert_issue(validate_report_consistency(a, b), "RESULT_SET_MISMATCH", "obj")
    assert_issue(validate_report_consistency(a, replace(a, rendered_results=())), "RESULT_SET_MISMATCH", "obj")

@pytest.mark.parametrize("field,value,code", [
    ("execution_id", "other", "EXECUTION_MISMATCH"),
    ("result_set_digest", "other", "RESULT_SET_DIGEST_MISMATCH"),
])
def test_source_issue_keys(field, value, code):
    a = trace()
    assert_issue(validate_report_consistency(a, replace(a, **{field: value}), current_execution=True), code, None)

@pytest.mark.parametrize("field", ["run_id", "result_set_digest"])
@pytest.mark.parametrize("value", [None, "", "   ", 7])
def test_invalid_source_rejected(field, value):
    with pytest.raises((ValueError, TypeError)):
        replace(trace(), **{field: value})

def test_duplicate_keys_rejected():
    a = trace()
    with pytest.raises(ValueError, match="duplicate"):
        replace(a, rendered_results=a.rendered_results * 2)

@pytest.mark.parametrize("left,right,passes", [
    (0.0, 1e-8, True),
    (0.0, math.nextafter(1e-8, math.inf), False),
    (100000.0, 99999.0, True),
    (100000.0, math.nextafter(99999.0, -math.inf), False),
])
def test_exact_absolute_and_relative_tolerance(left, right, passes):
    report = validate_report_consistency(trace(left), trace(right))
    assert report.numeric_comparison_performed
    if passes:
        assert report.status == "PASS" and report.issues == ()
    else:
        assert_issue(report, "NUMERIC_MISMATCH", "obj")

@pytest.mark.parametrize("left,right,numeric", [
    ({"nested": [1, {"x": 2}]}, {"nested": [1, {"x": 3}]}, True),
    ({"x": [1, 2]}, {"x": [1]}, False),
    ({"x": 1}, {"x": None}, False),
    ({"x": None}, {"x": 1}, False),
    ({"x": [1]}, {"x": 1}, False),
    ({"x": {"y": 1}}, {"x": [1]}, False),
    ({"x": 1}, {"x": "1"}, False),
    ({"x": 1}, {"x": True}, False),
])
def test_nested_numeric_and_structure_mismatches(left, right, numeric):
    a = change_result(trace(), statistics=left)
    b = change_result(trace(), statistics=right)
    report = validate_report_consistency(a, b)
    assert_issue(report, "NUMERIC_MISMATCH", "obj")
    assert report.numeric_comparison_performed is numeric

@pytest.mark.parametrize("left,right,numeric", [
    ({}, {}, False),
    ({"a": "text"}, {"a": "text"}, False),
    ({"a": True}, {"a": True}, False),
    ({"a": None}, {"a": None}, False),
    ({"a": 1}, {"b": 2}, False),
    ({"a": [1, {"b": 2}]}, {"a": [1.0, {"b": 2}]}, True),
])
def test_numeric_flag_means_actual_numeric_comparison(left, right, numeric):
    report = validate_report_consistency(change_result(trace(), statistics=left), change_result(trace(), statistics=right))
    assert report.status == "PASS" and report.issues == ()
    assert report.numeric_comparison_performed is numeric

def test_history_source_mismatch_skips_differing_numbers():
    report = validate_report_consistency(trace(1), replace(trace(100), run_id="history"))
    assert report.status == "REPORT_SOURCE_MISMATCH"
    assert not report.numeric_comparison_performed
    assert [(i.code, i.result_key) for i in report.issues] == [("REPORT_SOURCE_MISMATCH", None)]

def test_detailed_only_success_and_digest_requirement():
    a = trace()
    b = replace(a, rendered_results=a.rendered_results + (RenderedResult("extra", AnalysisStatus.SUCCESS, {"mean": 9}),))
    report = validate_report_consistency(a, b)
    assert report.status == "PASS" and report.issues == ()
    assert_issue(validate_report_consistency(a, replace(b, result_set_digest="different")), "RESULT_SET_DIGEST_MISMATCH", None)

def test_write_is_canonical_utf8_json(tmp_path):
    report = ReportConsistencyReport("FAIL", False, (ConsistencyIssue("WARNINGS_MISMATCH", "警告", "obj"),))
    target = tmp_path / "consistency.json"
    write_report_consistency(target, report)
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert target.read_bytes() == canonical_json(payload).encode("utf-8")
    assert payload["issues"][0] == {"code": "WARNINGS_MISMATCH", "message": "警告", "result_key": "obj"}
