"""Rerun travels from the actual preview signal through durable launch proof."""
from pathlib import Path

import pytest
from test_analysis_preparation_worker import until

import analysis.resume as resume
from test_analysis_resume_gui_v0627 import frozen, snapshot, trusted_frozen
from selected_residue_v0601_helpers import make_analysis_page


@pytest.mark.parametrize("source", ["completed", "published", "auxiliary_relocated"])
def test_dialog_rerun_uses_new_durable_request(monkeypatch, tmp_path, source):
    from app.gui import main_window as gui
    from app.gui.analysis_resume_dialog import AnalysisResumeDialog
    from test_analysis_resume_published_results import published, replace_request
    from app.gui.analysis_resume_worker import decode_frozen_request
    root = trusted_frozen(tmp_path, monkeypatch) if source == "completed" else published(tmp_path, monkeypatch)
    request = resume.read_frozen_request(root)
    proposals = {}
    if source == "auxiliary_relocated":
        from selected_residue_v0601_helpers import make_workflow_request, make_catalog
        from analysis.big_thesis_plotting import BigThesisPlotRequest
        from app.gui.main_window import _analysis_request_json
        topology = Path(request["request"]["inputs_snapshot"]["topology"])
        trajectory = Path(request["request"]["inputs_snapshot"]["trajectory"])
        identity = resume.hash_input("topology", topology)
        residue = make_workflow_request(tmp_path, topology=topology, trajectory=trajectory,
            topology_fingerprint=(identity.resolved_path, identity.size_bytes, identity.sha256),
            output_dir=root / "selected_residues")
        request["request"]["residue_request"] = resume.selected_residue_request_json(residue)
        request["request"]["big_thesis_request"] = _analysis_request_json(BigThesisPlotRequest(
            root / "plots", root, root / "selected_residues", True, True, True, True, "both", 12345))
        replace_request(root, request)
        moved = tmp_path / "relocated.tpr"
        topology.rename(moved)
        proposals[resume.input_relocation_key(identity)] = moved
        monkeypatch.setattr("analysis.residue_selection.build_residue_catalog", lambda *a: make_catalog())
    before = snapshot(root)
    target = tmp_path / "rerun"
    target.mkdir()
    page = make_analysis_page(monkeypatch)
    dialog = AnalysisResumeDialog(root, page)
    preview = resume.inspect_resume(root, proposed_relocations=proposals)
    assert preview.status is (resume.ResumeStatus.COMPLETED if source == "completed"
                              else resume.ResumeStatus.PUBLISHED_RESULTS_AVAILABLE)
    dialog.render_inspection(preview)
    dialog.proposed_relocations = proposals
    dialog.show()
    page.start_ns.setValue(999)
    dialog.actionRequested.connect(page._on_resume_preview_action)
    picks = []
    def pick(*args):
        picks.append(True)
        dialog.rerun_button.click()  # Nested picker event loop duplicate.
        return str(target)
    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory", pick)
    warnings = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    launched = []
    monkeypatch.setattr(page, "_launch_prepared_single_analysis", lambda prepared: launched.append(prepared))
    try:
        dialog.rerun_button.click()
        until(lambda: bool(launched or warnings))
        assert len(launched) == 1, warnings
        assert resume.read_resume_state(target)["state"] == "running"
        copied = resume.read_frozen_request(target)
        decoded = decode_frozen_request(copied)
        worker = launched[0][0]
        for key in ("selection", "start_ns", "end_ns", "animation_max_frames", "animation_fps",
                    "max_analysis_frames", "analysis_cpu_threads", "generate_complex_only",
                    "rmsd_reference_mode", "multimer_mode", "big_thesis_only", "gmx", "language",
                    "aggregate_fingerprint", "inputs", "big_thesis_request"):
            assert getattr(worker, key) == decoded[key]
        assert worker.start_ns != 999
        assert len(picks) == 1
        assert not dialog.isVisible()
        with pytest.raises(resume.OutputLeaseError):
            resume.acquire_output_lease(target, copied["request_digest"])
        dialog.rerun_button.click()
        assert len(launched) == 1
        if source == "auxiliary_relocated":
            assert worker.inputs.topology == moved.resolve()
            assert worker.residue_request.topology == moved.resolve()
            assert worker.residue_request.output_dir == target / "selected_residues"
            assert worker.big_thesis_request.output_dir == target / "plots"
            assert worker.big_thesis_request.standard_root == target
            assert worker.big_thesis_request.selected_residue_root == target / "selected_residues"
        else:
            assert copied["request"] == request["request"]
        assert page._output_dir == target
        assert snapshot(root) == before
        assert not dialog.rerun_button.isEnabled()
    finally:
        if launched:
            page._discard_prepared_single_analysis(launched[0])
        if page._analysis_output_lease is not None:
            page._analysis_output_lease.close()
        page.deleteLater()


@pytest.mark.parametrize("failure", ["prepare", "launch"])
def test_failed_rerun_releases_ownership_and_retries(monkeypatch, tmp_path, failure):
    from app.gui import main_window as gui
    from app.gui.analysis_resume_dialog import AnalysisResumeDialog
    root, _, _, _ = frozen(tmp_path)
    before = snapshot(root)
    page = make_analysis_page(monkeypatch)
    dialog = AnalysisResumeDialog(root, page)
    dialog.render_inspection(resume.inspect_resume(root))
    dialog.rerun_button.setEnabled(True)
    dialog.actionRequested.connect(page._on_resume_preview_action)
    dialog.show()
    targets = [tmp_path / "failed", tmp_path / "retry"]
    for target in targets: target.mkdir()
    choices = iter(targets)
    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory", lambda *a: str(next(choices)))
    warnings = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    original_worker = gui.StandaloneAnalysisWorker
    def fail(*args, **kwargs): raise RuntimeError("injected " + failure)
    if failure == "prepare": monkeypatch.setattr(gui, "StandaloneAnalysisWorker", fail)
    else: monkeypatch.setattr(page, "_launch_prepared_single_analysis", fail)
    launched = []
    try:
        dialog.rerun_button.click()
        until(lambda: bool(warnings))
        assert warnings and "injected" in warnings[-1]
        assert dialog.isVisible() and dialog.rerun_button.isEnabled()
        assert page._analysis_output_lease is None
        with resume.acquire_output_lease(targets[0], resume.read_frozen_request(targets[0])["request_digest"]):
            pass
        assert resume.inspect_resume(targets[0]).status is resume.ResumeStatus.RESUMABLE_EXACT
        assert resume.read_resume_state(targets[0])["state"] == ("cancelled" if failure == "launch" else "created")
        monkeypatch.setattr(gui, "StandaloneAnalysisWorker", original_worker)
        monkeypatch.setattr(page, "_launch_prepared_single_analysis", lambda prepared: launched.append(prepared))
        dialog.rerun_button.click()
        until(lambda: bool(launched))
        assert len(launched) == 1
        assert resume.read_resume_state(targets[1])["state"] == "running"
        assert not dialog.isVisible()
        assert snapshot(root) == before
    finally:
        if launched: page._discard_prepared_single_analysis(launched[0])
        if page._analysis_output_lease is not None: page._analysis_output_lease.close()
        page.deleteLater()


@pytest.mark.parametrize("case", ["cancel", "same", "nonempty", "input", "state",
                                  "batch", "comparison", "residue", "vmd"])
def test_rerun_rejection_retains_preview_and_retry(monkeypatch, tmp_path, case):
    from app.gui import main_window as gui
    from app.gui.analysis_resume_dialog import AnalysisResumeDialog
    root, request, topology, _ = frozen(tmp_path)
    target = tmp_path / "rerun"
    target.mkdir()
    page = make_analysis_page(monkeypatch)
    dialog = AnalysisResumeDialog(root, page)
    dialog.render_inspection(resume.inspect_resume(root))
    dialog.rerun_button.setEnabled(True)
    dialog.actionRequested.connect(page._on_resume_preview_action)
    dialog.show()
    if case == "same": target = root
    if case == "nonempty": (target / "keep").write_bytes(b"keep")
    if case == "input": topology.write_bytes(b"changed")
    if case == "state":
        with resume.acquire_output_lease(root, request["request_digest"]) as lease:
            resume.transition_resume_state(root, "preparing_environment",
                                           request_digest=request["request_digest"], lease=lease)
    busy = {"comparison": "_comparison_thread", "residue": "_residue_dynamics_thread",
            "vmd": "_vmd_thread"}.get(case)
    if busy: setattr(page, busy, object())
    if case == "batch": page._batch_active = True
    before = snapshot(root)
    controls = (page.run_button.text(), page.run_button.isEnabled(), page.start_ns.value(),
                getattr(page, "_output_dir", None), page._frozen_single_request)
    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory",
                        lambda *a: "" if case == "cancel" else str(target))
    messages = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *a: messages.append(a[-1]))
    monkeypatch.setattr(gui.QMessageBox, "information", lambda *a: messages.append(a[-1]))
    try:
        dialog.rerun_button.click()
        until(lambda: page._preparation_job is None)
        assert dialog.rerun_button.isEnabled()
        assert dialog.isVisible()
        assert not getattr(page, "_frozen_rerun_starting", False)
        assert page._analysis_output_lease is None
        assert snapshot(root) == before
        assert (page.run_button.text(), page.run_button.isEnabled(), page.start_ns.value(),
                getattr(page, "_output_dir", None), page._frozen_single_request) == controls
        if case != "cancel": assert messages
        if target != root: assert not (target / "request.json").exists()
    finally:
        if busy: setattr(page, busy, None)
        page._batch_active = False
        page.deleteLater()
