"""The final-report reader accepts only the known summary-evidence extension."""

import json

import pytest

from analysis.report_consistency import RenderedResult, ReportRenderTrace
from analysis.result_model import AnalysisStatus, AnalysisWarning, FrameSamplingMetadata
from workflow.pipeline import _read_report_trace


def _trace_payload():
    return {
        "schema_version": 1,
        "renderer_id": "scientific_report",
        "run_id": "test-run",
        "execution_id": "test-execution",
        "result_set_digest": "a" * 64,
        "summary_evidence": {"duration": {"available": False, "reason": "not registered"}},
        "rendered_results": [
            {
                "result_key": "rmsd::receptor_backbone", "status": "WARNING",
                "statistics": {"mean": 0.25, "n": 20},
                "sampling": {"total_frames": 40, "selected_frames": 20,
                             "analyzed_frames": 20, "stride": 2, "start_ps": 0, "end_ps": 38},
                "warnings": [{"code": "CHECK", "message": "Review sampling"}],
                "artifact_ids": ["artifact-rmsd"], "scientific_interpretation": True,
            },
            {
                "result_key": "rmsd::ligand", "status": "SUSPECT", "statistics": {},
                "sampling": None, "warnings": [], "artifact_ids": ["artifact-ligand"],
                "scientific_interpretation": False,
            },
            {
                "result_key": "hbond_count::receptor-ligand", "status": "NOT_APPLICABLE",
                "statistics": {}, "sampling": None, "warnings": [], "artifact_ids": [],
                "scientific_interpretation": False,
            },
        ],
    }


def _write_trace(tmp_path, payload, name="trace.json"):
    path = tmp_path / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_reader_accepts_summary_evidence_without_changing_trace(tmp_path):
    payload = _trace_payload()
    path = _write_trace(tmp_path, payload)
    before = path.read_bytes()
    trace = _read_report_trace(path)
    expected = ReportRenderTrace(
        1, "scientific_report", "test-run", "test-execution", "a" * 64,
        (
            RenderedResult(
                "rmsd::receptor_backbone", AnalysisStatus.WARNING, {"mean": 0.25, "n": 20},
                FrameSamplingMetadata(40, 20, 20, 2, 0, 38),
                (AnalysisWarning("CHECK", "Review sampling"),), ("artifact-rmsd",), True,
            ),
            RenderedResult("rmsd::ligand", AnalysisStatus.SUSPECT, {}, None, (),
                           ("artifact-ligand",), False),
            RenderedResult("hbond_count::receptor-ligand", AnalysisStatus.NOT_APPLICABLE,
                           {}, None, (), (), False),
        ),
    )
    assert trace == expected
    assert path.read_bytes() == before
    assert json.loads(path.read_text(encoding="utf-8")) == payload
    legacy = dict(payload)
    del legacy["summary_evidence"]
    legacy_path = _write_trace(tmp_path, legacy, "legacy.json")
    legacy_before = legacy_path.read_bytes()
    assert _read_report_trace(legacy_path) == trace
    assert legacy_path.read_bytes() == legacy_before


@pytest.mark.parametrize("with_evidence", [False, True])
def test_reader_rejects_other_unknown_top_level_fields(tmp_path, with_evidence):
    payload = _trace_payload()
    if not with_evidence:
        del payload["summary_evidence"]
    payload["unknown_extension"] = {}
    path = _write_trace(tmp_path, payload)
    before = path.read_bytes()
    with pytest.raises(TypeError, match="unknown_extension"):
        _read_report_trace(path)
    assert path.read_bytes() == before


@pytest.mark.parametrize("evidence", [None, [], "invalid", 0, True])
def test_reader_rejects_nonmapping_summary_evidence(tmp_path, evidence):
    payload = _trace_payload()
    payload["summary_evidence"] = evidence
    path = _write_trace(tmp_path, payload)
    before = path.read_bytes()
    with pytest.raises(TypeError, match="summary_evidence"):
        _read_report_trace(path)
    assert path.read_bytes() == before
