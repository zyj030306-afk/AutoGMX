"""Verified publication availability is distinct from full-request completion."""
import json
from dataclasses import asdict
from pathlib import Path

import pytest

from analysis import combined_publication as cp, resume
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from app.gui.analysis_resume_dialog import AnalysisResumeDialog, STATUS_LABELS
from test_analysis_resume_gui_v0627 import app, frozen, snapshot, trusted_frozen


def published(tmp_path, monkeypatch):
    root = trusted_frozen(tmp_path, monkeypatch)
    request = resume.read_frozen_request(root)
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        for state in ("preparing_environment", "running", "completed"):
            resume.transition_resume_state(root, state, request_digest=request["request_digest"], lease=lease)
    baseline = cp.capture_combined_publication(root)
    summary = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    summary["big_thesis_plots"] = {"status": "complete", "plot_paths": []}
    cp.publish_combined_analysis(root, summary, baseline=baseline)
    assert not (root / ".analysis_cache/analysis_manifest.json").exists()
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS"
    assert loaded.snapshot == baseline.snapshot
    return root


def test_verified_published_results_are_readonly_and_copyable(app, tmp_path, monkeypatch):
    root = published(tmp_path, monkeypatch)
    before = snapshot(root)
    result = resume.inspect_resume(root)
    assert result.status.value == "published_results_available"
    assert snapshot(root) == before
    assert STATUS_LABELS[result.status] == "已发布结果可用"
    dialog = AnalysisResumeDialog(root)
    dialog.render_inspection(result)
    assert dialog.confirm_button.isHidden()
    assert not dialog.confirm_button.isEnabled()
    for button in (dialog.open_results_button, dialog.rerun_button, dialog.copy_button):
        assert not button.isHidden() and button.isEnabled()
    target = tmp_path / "copy"
    target.mkdir()
    copied = resume.copy_resume_request_as_new(result, target)
    assert copied["request"] == result.request["request"]
    assert resume.inspect_resume(target).status is resume.ResumeStatus.RESUMABLE_EXACT
    assert snapshot(root) == before
    dialog.close()


@pytest.mark.parametrize("damage", ["invalid_cache", "pending", "corrupt", "artifact", "source", "science"])
def test_published_availability_fails_closed(tmp_path, monkeypatch, damage):
    root = published(tmp_path, monkeypatch)
    if damage == "invalid_cache":
        (root / ".analysis_cache/analysis_manifest.json").write_text("{}", encoding="utf-8")
    elif damage in {"pending", "corrupt"}:
        marker = root / "manifest/publication_transaction.json"
        if damage == "corrupt":
            marker.write_text("{", encoding="utf-8")
        else:
            value = json.loads(marker.read_text(encoding="utf-8"))
            value["phase"] = "pending"
            marker.write_text(json.dumps(value), encoding="utf-8")
    elif damage == "artifact":
        (root / "results/analysis_results.json").write_text("{}", encoding="utf-8")
    else:
        request = resume.read_frozen_request(root)
        if damage == "source":
            other = tmp_path / "different.tpr"
            other.write_bytes(b"different valid frozen input")
            request["inputs"] = [asdict(resume.hash_input("topology", other)) if item["role"] == "topology" else item
                                 for item in request["inputs"]]
            request["request"]["inputs_snapshot"]["topology"] = str(other)
        else:
            request["request"]["start_ns"] += 1
        replace_request(root, request)
    before = snapshot(root)
    assert resume.inspect_resume(root).status is resume.ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY
    assert snapshot(root) == before


def replace_request(root, request):
    request["request_digest"] = resume.canonical_request_digest(request)
    (root / "request.json").write_text(json.dumps(request), encoding="utf-8")
    state = json.loads((root / "state.json").read_text(encoding="utf-8"))
    state["request_digest"] = request["request_digest"]
    (root / "state.json").write_text(json.dumps(state), encoding="utf-8")


def test_saved_completed_without_publication_is_refused(tmp_path):
    root, request, _, _ = frozen(tmp_path)
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        for state in ("preparing_environment", "running", "completed"):
            resume.transition_resume_state(root, state, request_digest=request["request_digest"], lease=lease)
    before = snapshot(root)
    assert resume.inspect_resume(root).status is resume.ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY
    assert snapshot(root) == before


def test_standard_cache_does_not_complete_auxiliary_request(tmp_path, monkeypatch):
    root = trusted_frozen(tmp_path, monkeypatch)
    request = resume.read_frozen_request(root)
    request["request"]["big_thesis_request"] = {"output_dir": str(root / "aux")}
    replace_request(root, request)
    assert resume.inspect_resume(root).status is resume.ResumeStatus.RESUMABLE_EXACT


def test_auxiliary_request_can_have_published_results(tmp_path, monkeypatch):
    root = published(tmp_path, monkeypatch)
    request = resume.read_frozen_request(root)
    request["request"]["big_thesis_request"] = {"output_dir": str(root / "aux")}
    replace_request(root, request)
    assert resume.inspect_resume(root).status.value == "published_results_available"


def test_dialog_copy_forwards_verified_relocated_inputs(app, tmp_path, monkeypatch):
    from app.gui import analysis_resume_dialog as ui
    root = published(tmp_path, monkeypatch)
    request = resume.read_frozen_request(root)
    original = next(item for item in request["inputs"] if item["role"] == "topology")
    moved = tmp_path / "moved.tpr"
    Path(original["original_path"]).rename(moved)
    proposals = {resume.input_relocation_key(resume.InputIdentity(**original)): moved}
    result = resume.inspect_resume(root, proposed_relocations=proposals)
    assert result.status.value == "published_results_available"
    target = tmp_path / "copy"
    target.mkdir()
    dialog = AnalysisResumeDialog(root)
    dialog.proposed_relocations = proposals
    dialog.render_inspection(result)
    monkeypatch.setattr(ui.QFileDialog, "getExistingDirectory", lambda *args: str(target))
    monkeypatch.setattr(ui.QMessageBox, "information", lambda *args: None)
    monkeypatch.setattr(ui.QMessageBox, "warning", lambda *args: pytest.fail(str(args)))
    dialog._copy_as_new()
    from test_analysis_preparation_worker import until
    until(lambda: dialog._preparation_job is None)
    assert resume.inspect_resume(target).status is resume.ResumeStatus.RESUMABLE_EXACT
    copied = resume.read_frozen_request(target)
    assert next(item for item in copied["inputs"] if item["role"] == "topology")["original_path"] == str(moved.resolve())
    dialog.close()
