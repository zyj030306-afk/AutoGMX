"""Confirmed analysis resume ordering and immutable-request regressions."""

from dataclasses import asdict, replace
from pathlib import Path
import time

import pytest

import analysis.resume as resume
from test_analysis_preparation_worker import until
from workflow.control import request_stop, stop_request_path, stop_requested


def _fixture(tmp_path: Path):
    root = tmp_path / "output"
    root.mkdir()
    topology, trajectory = tmp_path / "a.tpr", tmp_path / "a.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    request = {
        "schema_version": 1, "mode": "single", "created_at": "2026-09-29T00:00:00Z",
        "software": {"name": "AutoGMX", "version": "0.6.27"},
        "analysis_generation": resume.ANALYSIS_IMPLEMENTATION_GENERATION,
        "output_dir": str(root.resolve()),
        "inputs": [asdict(item) for item in resume.freeze_input_records({
            "topology": [topology], "trajectory": [trajectory],
        })],
        "request": {"inputs_snapshot": {"topology": str(topology), "trajectory": str(trajectory)},
                    "selection": ["rmsd"], "start_ns": 0.0, "end_ns": None},
    }
    request["request_digest"] = resume.canonical_request_digest(request)
    resume.write_frozen_request(root, request)
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        resume.write_resume_state(root, resume.initial_resume_state(request), lease=lease)
        resume.transition_resume_state(root, "preparing_environment",
                                       request_digest=request["request_digest"], lease=lease)
        resume.transition_resume_state(root, "running",
                                       request_digest=request["request_digest"], lease=lease)
        resume.transition_resume_state(root, "cancelled",
                                       request_digest=request["request_digest"], lease=lease)
    return root, request, topology


def test_confirmed_resume_persists_only_state_and_increments_count(tmp_path):
    root, request, topology = _fixture(tmp_path)
    before = (root / "request.json").read_bytes()
    inspection = resume.inspect_resume(root)
    assert inspection.status is resume.ResumeStatus.RESUMABLE_EXACT
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        checked = resume.revalidate_confirmed_resume(
            root, inspection, proposed_relocations={}, lease=lease,
        )
        resume.persist_confirmed_resume(
            root, checked, proposed_relocations={}, lease=lease,
        )
        resume.confirm_resume_state(root, request_digest=request["request_digest"], lease=lease,
                                    proof=checked)
    assert (root / "request.json").read_bytes() == before
    assert resume.read_frozen_request(root)["request_digest"] == request["request_digest"]
    state = resume.read_resume_state(root)
    assert state["state"] == "running"
    assert state["resume_count"] == 1
    assert len(state["resume_history"]) == 1
    assert topology.read_bytes() == b"tpr"


def test_confirmed_resume_refuses_input_race_after_preview(tmp_path):
    root, request, topology = _fixture(tmp_path)
    inspection = resume.inspect_resume(root)
    topology.write_bytes(b"changed")
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        with pytest.raises(ValueError, match="evidence changed"):
            resume.revalidate_confirmed_resume(
                root, inspection, proposed_relocations={}, lease=lease,
            )
    assert (root / "request.json").read_bytes()


def test_resume_state_rejects_unconfirmed_cancelled_to_running(tmp_path):
    root, request, _ = _fixture(tmp_path)
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        state = resume.read_resume_state(root)
        assert state["state"] == "cancelled"
        with pytest.raises(TypeError):
            resume.transition_resume_state(root, "running",
                                           request_digest=request["request_digest"], lease=lease,
                                           confirmed_resume=True)
        with pytest.raises(ValueError, match="lease-held revalidation proof"):
            resume.confirm_resume_state(root, request_digest=request["request_digest"], lease=lease,
                                        proof=resume.inspect_resume(root))
        checked = resume.revalidate_confirmed_resume(root, resume.inspect_resume(root),
                                                      proposed_relocations={}, lease=lease)
        resume.persist_confirmed_resume(root, checked, proposed_relocations={}, lease=lease)
        resume.confirm_resume_state(root, request_digest=request["request_digest"], lease=lease,
                                    proof=checked)
        with pytest.raises(ValueError, match="used"):
            resume.confirm_resume_state(root, request_digest=request["request_digest"], lease=lease,
                                        proof=checked)
    assert resume.read_resume_state(root)["state"] == "running"


def test_revalidation_proof_is_bound_to_one_live_lease_and_state(tmp_path):
    root, request, _ = _fixture(tmp_path)
    preview = resume.inspect_resume(root)
    with resume.acquire_output_lease(root, request["request_digest"]) as first:
        checked = resume.revalidate_confirmed_resume(root, preview,
                                                      proposed_relocations={}, lease=first)
        state = resume.read_resume_state(root)
        changed = dict(state)
        changed["resume_count"] = 1
        resume.write_resume_state(root, changed, lease=first)
        with pytest.raises(ValueError, match="state changed"):
            resume.persist_confirmed_resume(root, checked, proposed_relocations={}, lease=first)
    with resume.acquire_output_lease(root, request["request_digest"]) as second:
        with pytest.raises(ValueError, match="another lease"):
            resume.persist_confirmed_resume(root, checked, proposed_relocations={}, lease=second)
        with pytest.raises(ValueError, match="lease-held revalidation proof"):
            resume.confirm_resume_state(root, request_digest=request["request_digest"],
                                        lease=second, proof=resume.inspect_resume(root))
    assert resume.read_resume_state(root)["state"] == "cancelled"


def test_relocation_is_pruned_when_original_path_is_valid_again(tmp_path):
    root, request, topology = _fixture(tmp_path)
    key = resume.input_relocation_key(resume.InputIdentity(**request["inputs"][0]))
    moved = tmp_path / "moved.tpr"
    topology.rename(moved)
    inspection = resume.inspect_resume(root, proposed_relocations={key: moved})
    assert inspection.status is resume.ResumeStatus.RESUMABLE_RELOCATED_INPUTS
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        checked = resume.revalidate_confirmed_resume(
            root, inspection, proposed_relocations={key: moved}, lease=lease,
        )
        resume.persist_confirmed_resume(
            root, checked, proposed_relocations={key: moved}, lease=lease,
        )
        resume.confirm_resume_state(root, request_digest=request["request_digest"], lease=lease,
                                    proof=checked)
        resume.transition_resume_state(
            root, "cancelled", request_digest=request["request_digest"], lease=lease,
        )
    topology.write_bytes(b"tpr")
    inspection = resume.inspect_resume(root)
    assert inspection.status is resume.ResumeStatus.RESUMABLE_EXACT
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        checked = resume.revalidate_confirmed_resume(
            root, inspection, proposed_relocations={}, lease=lease,
        )
        resume.persist_confirmed_resume(
            root, checked, proposed_relocations={}, lease=lease,
        )
    assert resume.read_resume_state(root)["approved_relocations"] == {}


def test_legacy_adoption_requires_fresh_complete_builder_and_preserves_provenance(tmp_path):
    root, request, _ = _fixture(tmp_path)
    (root / "request.json").unlink()
    (root / "state.json").unlink()
    (root / ".analysis_cache" / "resume" / "owner.json").unlink()
    inspection = resume.ResumeInspection(
        resume.ResumeStatus.LEGACY_RECOVERY_POSSIBLE, None, None, (), (), (), "legacy"
    )
    with resume.acquire_output_lease(root, None) as lease:
        with pytest.raises(ValueError, match="builder is unavailable"):
            resume.adopt_legacy_resume_under_lease(root, inspection, lease=lease)
    (root / ".analysis_cache" / "resume" / "owner.json").unlink()
    builder_calls = []
    def builder(path, *, inspection, lease, fresh):
        builder_calls.append((inspection, fresh, lease.request_digest))
        return {
            "request": request,
            "migration_provenance": {
                "source_version": "0.6.26",
                "presentation_only_omissions": [{"field": "language", "confirmed": True}],
            },
        }
    with resume.acquire_output_lease(root, None) as lease:
        adopted = resume.adopt_legacy_resume_under_lease(
            root, inspection, lease=lease, builder=builder,
        )
        resume.transition_resume_state(root, "preparing_environment",
                                       request_digest=adopted["request_digest"], lease=lease)
        checked = resume.revalidate_confirmed_resume(root, resume.inspect_resume(root),
                                                      proposed_relocations={}, lease=lease)
        resume.persist_confirmed_resume(root, checked, proposed_relocations={}, lease=lease)
        resume.confirm_resume_state(root, request_digest=adopted["request_digest"], lease=lease,
                                    proof=checked)
    assert builder_calls == [(None, True, None)]
    assert resume.read_resume_state(root)["migration_provenance"]["source_version"] == "0.6.26"


def test_legacy_partial_publication_is_fail_closed(tmp_path, monkeypatch):
    root, request, _ = _fixture(tmp_path)
    (root / "request.json").unlink()
    (root / "state.json").unlink()
    (root / ".analysis_cache" / "resume" / "owner.json").unlink()
    inspection = resume.ResumeInspection(
        resume.ResumeStatus.LEGACY_RECOVERY_POSSIBLE, None, None, (), (), (), "legacy"
    )
    def builder(path, *, inspection, lease, fresh):
        return {"request": request, "migration_provenance": {
            "source_version": "0.6.26",
            "presentation_only_omissions": [],
        }}
    original_write = resume.write_resume_state
    monkeypatch.setattr(resume, "write_resume_state", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash")))
    with resume.acquire_output_lease(root, None) as lease:
        with pytest.raises(RuntimeError, match="crash"):
            resume.adopt_legacy_resume_under_lease(root, inspection, lease=lease, builder=builder)
    assert not (root / "state.json").exists()
    assert resume.inspect_resume(root).status is resume.ResumeStatus.CORRUPT_RESUME_MANIFEST
    monkeypatch.setattr(resume, "write_resume_state", original_write)


@pytest.mark.parametrize("mode,value", [("first", None), ("frame", 17), ("time_ns", 2.75)])
def test_real_frozen_residue_widgets_restore_exact_reference(monkeypatch, tmp_path, mode, value):
    from selected_residue_v0601_helpers import make_analysis_page, make_catalog, make_workflow_request
    from analysis.resume import selected_residue_request_json
    from analysis.residue_dynamics import ReferenceFrameRequest
    page = make_analysis_page(monkeypatch)
    original_catalog = make_catalog()
    # Same keys, different scientific and displayed identity in the current page.
    other_catalog = replace(original_catalog, entries=tuple(
        replace(entry, resname="TYR", resid=101 + index, chain_label="Z",
                atom_indices=tuple(atom + 100 for atom in entry.atom_indices))
        for index, entry in enumerate(original_catalog.entries)
    ))
    page.residue_focus_panel.set_catalog(other_catalog)
    residue = make_workflow_request(
        tmp_path, selected_keys=("residue:0", "residue:1"),
        reference=ReferenceFrameRequest(mode, value), analyze_interactions=True,
    )
    frozen = {"request": {
        "start_ns": 1.5, "end_ns": 4.0, "end_enabled": True,
        "max_analysis_frames": 500, "analysis_cpu_threads": 3,
        "animation_max_frames": 100, "animation_fps": 24,
        "generate_complex_only": True, "multimer_mode": True,
        "report_language": "zh", "rmsd_reference_mode": "tpr",
            "residue_request": selected_residue_request_json(residue),
    }}
    try:
        page._restore_frozen_request_controls(frozen, verified_residue=residue)
        draft = page.residue_focus_panel.export_draft()
        assert draft.table_checked_keys == ("residue:0", "residue:1")
        assert draft.reference_mode == mode
        if mode != "first":
            assert (draft.reference_frame if mode == "frame" else draft.reference_time_ns) == value
        assert page.residue_focus_panel.catalog == original_catalog
        assert page.residue_focus_panel.snapshot().entries == original_catalog.entries
        assert page.residue_focus_panel.snapshot().reference == residue.reference
        assert page._residue_catalog == original_catalog
        assert page._residue_catalog_fingerprint == residue.topology_fingerprint
        assert draft.analyze_interactions
        assert page.report_language.currentData() == "zh"
        assert page.rmsd_reference_mode.currentData() == "tpr"
        assert page.start_ns.value() == 1.5
    finally:
        page.deleteLater()


def test_real_frozen_restore_rejects_missing_catalog_key_and_language(monkeypatch, tmp_path):
    from selected_residue_v0601_helpers import make_analysis_page, make_workflow_request
    from app.gui.main_window import _analysis_request_json
    page = make_analysis_page(monkeypatch)
    raw = _analysis_request_json(make_workflow_request(tmp_path))
    try:
        with pytest.raises(ValueError, match="verified topology"):
            page._restore_frozen_request_controls({"request": {
                "residue_request": {**raw, "catalog": None},
            }})
        with pytest.raises(ValueError, match="verified topology"):
            page._restore_frozen_request_controls({"request": {
                "residue_request": {**raw, "selected_keys": ["missing:key"]},
            }})
        count = page.report_language.count()
        with pytest.raises(ValueError, match="report_language.*unsupported"):
            page._restore_frozen_request_controls({"request": {"report_language": "en"}})
        assert page.report_language.count() == count
        assert page.report_language.currentData() == "zh"
    finally:
        page.deleteLater()


@pytest.mark.parametrize("reference", [
    {"mode": "first", "value": 1}, {"mode": "first", "value": 0},
    {"mode": "first", "value": False}, {"mode": "first", "value": "ignored"},
    {"mode": "other", "value": None}, {"mode": "frame", "value": True},
    {"mode": "frame", "value": 1.5}, {"mode": "time_ns", "value": "2.75"},
    {"mode": "time_ns", "value": float("inf")}, {}, None, [],
])
def test_real_frozen_residue_reference_refuses_normalization(monkeypatch, tmp_path, reference):
    from selected_residue_v0601_helpers import make_analysis_page, make_workflow_request
    from app.gui.main_window import _analysis_request_json
    page = make_analysis_page(monkeypatch)
    raw = _analysis_request_json(make_workflow_request(tmp_path))
    raw["reference"] = reference
    try:
        with pytest.raises(ValueError, match="frozen residue reference"):
            page._restore_frozen_request_controls({"request": {"residue_request": raw}})
    finally:
        page.deleteLater()


def _wait_for_qt(application, predicate):
    deadline = time.monotonic() + 10
    while not predicate() and time.monotonic() < deadline:
        application.processEvents()
        time.sleep(0.005)
    assert predicate(), "Qt worker handoff did not complete"


def test_two_real_confirmed_resume_cycles_and_production_order(monkeypatch, tmp_path,
                                                               keep_qapplication_alive):
    from PySide6.QtCore import QObject, Signal, Slot
    from selected_residue_v0601_helpers import make_analysis_page
    from app.gui import main_window as gui
    from app.gui.analysis_resume_dialog import AnalysisResumeDialog

    root, request, _ = _fixture(tmp_path)
    request_bytes = (root / "request.json").read_bytes()
    page = make_analysis_page(monkeypatch)
    page._resume_preview_output_dir = root
    warnings = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *args: gui.QMessageBox.Yes)
    events = []

    class FakeWorker(QObject):
        started = Signal()
        progress = Signal(str, float)
        timing = Signal(object)
        finished = Signal(object)
        failed = Signal(str)
        cancelled = Signal(str)

        def __init__(self, output):
            super().__init__()
            self.output = output

        @Slot()
        def run(self):
            assert resume.read_resume_state(self.output)["state"] == "running"
            assert not stop_request_path(self.output, "analysis").exists()
            events.append("existing_worker_started")
            self.started.emit()
            deadline = time.monotonic() + 10
            while not stop_requested(stop_request_path(self.output, "analysis")) and time.monotonic() < deadline:
                time.sleep(0.005)
            self.cancelled.emit("deterministic stopped worker")

    monkeypatch.setattr(gui, "StandaloneAnalysisWorker",
                        lambda *args, **kwargs: FakeWorker(args[1]))
    from app.gui import analysis_preparation as preparation
    original_lease = resume.acquire_output_lease
    original_revalidate = resume.revalidate_confirmed_resume
    original_persist = resume.persist_confirmed_resume
    original_clear = preparation.clear_stop_request
    original_confirm = resume.confirm_resume_state

    def lease(*args, **kwargs):
        result = original_lease(*args, **kwargs)
        events.append("lease_acquired")
        return result

    def revalidate(*args, **kwargs):
        result = original_revalidate(*args, **kwargs)
        events.extend(("request_revalidated", "inputs_revalidated"))
        return result

    def persist(*args, **kwargs):
        result = original_persist(*args, **kwargs)
        events.append("relocations_persisted")
        return result

    def clear(*args, **kwargs):
        assert stop_request_path(root, "analysis").exists()
        result = original_clear(*args, **kwargs)
        events.append("stop_cleared")
        return result

    def confirm(*args, **kwargs):
        result = original_confirm(*args, **kwargs)
        events.append("state_running")
        return result

    monkeypatch.setattr(resume, "acquire_output_lease", lease)
    monkeypatch.setattr(resume, "revalidate_confirmed_resume", revalidate)
    monkeypatch.setattr(resume, "persist_confirmed_resume", persist)
    monkeypatch.setattr(preparation, "clear_stop_request", clear)
    monkeypatch.setattr(resume, "confirm_resume_state", confirm)
    try:
        for cycle in range(2):
            request_stop(root, scope="analysis", reason="prior stop")
            dialog = AnalysisResumeDialog(root, page)
            dialog.render_inspection(resume.inspect_resume(root))
            dialog.actionRequested.connect(lambda action, inspection, moves: (
                events.append("confirmed"),
                page._on_resume_preview_action(action, inspection, moves),
            ))
            dialog.confirm_button.click()
            _wait_for_qt(keep_qapplication_alive, lambda: events.count("existing_worker_started") == cycle + 1)
            assert events[-10:] == [
                "confirmed", "lease_acquired", "request_revalidated", "inputs_revalidated",
                "request_revalidated", "inputs_revalidated",
                "relocations_persisted", "stop_cleared", "state_running", "existing_worker_started",
            ]
            page._stop_analysis()
            assert stop_request_path(root, "analysis").exists()
            _wait_for_qt(keep_qapplication_alive, lambda: page._thread is None and page._analysis_output_lease is None)
            assert resume.read_resume_state(root)["state"] == "cancelled"
            assert (root / "request.json").read_bytes() == request_bytes
            assert resume.read_frozen_request(root)["request_digest"] == request["request_digest"]
            dialog.deleteLater()
        assert resume.read_resume_state(root)["resume_count"] == 2
        assert not warnings
    finally:
        if page._analysis_output_lease is not None:
            page._analysis_output_lease.close()
        page.deleteLater()


def test_relocated_selected_residue_confirmation_shares_verified_request_with_gui_and_worker(
    monkeypatch, tmp_path, keep_qapplication_alive,
):
    """A missing historical TPR must never be reopened after relocation."""
    import hashlib
    from PySide6.QtCore import QObject, Signal, Slot
    from selected_residue_v0601_helpers import make_analysis_page, make_catalog
    from app.gui import main_window as gui
    from analysis.resume import selected_residue_request_json
    from analysis.residue_dynamics import ReferenceFrameRequest
    from analysis.residue_workflow import SelectedResidueWorkflowRequest

    root, request, original = _fixture(tmp_path)
    moved = tmp_path / "relocated.tpr"
    moved.write_bytes(original.read_bytes())
    fingerprint = (str(original.resolve()), original.stat().st_size,
                   hashlib.sha256(original.read_bytes()).hexdigest())
    selected = SelectedResidueWorkflowRequest(
        topology=original, trajectory=tmp_path / "a.xtc", coordinates=None,
        ligand_resnames=(), catalog=make_catalog(), selected_keys=("residue:1",),
        reference=ReferenceFrameRequest(), topology_fingerprint=fingerprint,
        active_vmd_pid=None, active_vmd_mode=None, active_vmd_signature=None,
        active_vmd_manifest=None, active_vmd_topology_fingerprint=None,
        output_dir=root / "selected_residues", gmx="gmx", multimer_mode=False,
        detected_protein_chain_count=1, multimer_detection_source="test",
        metrics=("rmsd",), start_ns=0.0, end_ns=None, max_analysis_frames=10,
        analyze_interactions=False,
    )
    request["request"]["residue_request"] = selected_residue_request_json(selected)
    request["request_digest"] = resume.canonical_request_digest(request)
    # This fixture initially froze a request without the selected-residue
    # extension; replace only its test-owned immutable bundle before setup.
    (root / "request.json").unlink()
    (root / "state.json").unlink()
    (root / ".analysis_cache" / "resume" / "owner.json").unlink()
    resume.write_frozen_request(root, request)
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        resume.write_resume_state(root, resume.initial_resume_state(request), lease=lease)
        resume.transition_resume_state(root, "preparing_environment", request_digest=request["request_digest"], lease=lease)
        resume.transition_resume_state(root, "running", request_digest=request["request_digest"], lease=lease)
        resume.transition_resume_state(root, "cancelled", request_digest=request["request_digest"], lease=lease)
    original.unlink()
    relocation_key = resume.input_relocation_key(resume.InputIdentity(**request["inputs"][0]))
    inspection = resume.inspect_resume(root, proposed_relocations={relocation_key: moved})
    assert inspection.status is resume.ResumeStatus.RESUMABLE_RELOCATED_INPUTS
    page, captured = make_analysis_page(monkeypatch), {}
    monkeypatch.setattr("analysis.residue_selection.build_residue_catalog", lambda _path: make_catalog())
    monkeypatch.setattr(page, "_restore_frozen_request_controls", lambda _request, **kwargs: captured.setdefault("gui", kwargs["verified_residue"]))

    class Worker(QObject):
        started = Signal(); progress = Signal(str, float); timing = Signal(object)
        finished = Signal(object); failed = Signal(str); cancelled = Signal(str)
        def __init__(self, *args, **kwargs):
            super().__init__(); captured["worker"] = kwargs["residue_request"]
        @Slot()
        def run(self): self.cancelled.emit("done")
    monkeypatch.setattr(gui, "StandaloneAnalysisWorker", Worker)
    try:
        page._on_resume_preview_action("resume", inspection, {relocation_key: moved})
        _wait_for_qt(keep_qapplication_alive, lambda: "worker" in captured)
        assert captured["gui"] is captured["worker"]
        assert captured["worker"].topology == moved.resolve()
        assert captured["worker"].catalog is captured["gui"].catalog
        until(lambda: page._preparation_job is None and page._analysis_output_lease is None)
    finally:
        if page._analysis_output_lease is not None: page._analysis_output_lease.close()
        page.deleteLater()


def test_restore_failure_preserves_running_boundary_and_stop_marker(monkeypatch, tmp_path):
    from selected_residue_v0601_helpers import make_analysis_page
    from app.gui import main_window as gui
    root, request, _ = _fixture(tmp_path)
    request["request"]["report_language"] = "en"
    # Build a separate immutable request with unsupported presentation value.
    other = tmp_path / "unsupported"
    other.mkdir()
    request["output_dir"] = str(other.resolve())
    request["request_digest"] = resume.canonical_request_digest(request)
    resume.write_frozen_request(other, request)
    with resume.acquire_output_lease(other, request["request_digest"]) as lease:
        resume.write_resume_state(other, resume.initial_resume_state(request), lease=lease)
        resume.transition_resume_state(other, "preparing_environment", request_digest=request["request_digest"], lease=lease)
        resume.transition_resume_state(other, "running", request_digest=request["request_digest"], lease=lease)
        resume.transition_resume_state(other, "cancelled", request_digest=request["request_digest"], lease=lease)
    marker = request_stop(other, scope="analysis", reason="prior stop")
    before_state, before_marker = (other / "state.json").read_bytes(), marker.read_bytes()
    page = make_analysis_page(monkeypatch)
    warnings = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    try:
        page._on_resume_preview_action("resume", resume.inspect_resume(other), {})
        until(lambda: page._preparation_job is None)
        assert warnings and "report_language" in warnings[0]
        assert (other / "state.json").read_bytes() == before_state
        assert marker.read_bytes() == before_marker
        assert page._thread is None
    finally:
        page.deleteLater()


@pytest.mark.parametrize("failure,backlog", [
    ("decode", False), ("worker", False), ("thread", False),
    ("thread_start", False), ("thread_start_noop", False),
    ("thread_start", True), ("thread_start_noop", True),
])
def test_resume_setup_failure_keeps_stop_and_resumable_state(
    monkeypatch, tmp_path, keep_qapplication_alive, failure, backlog,
):
    from selected_residue_v0601_helpers import make_analysis_page
    from app.gui import main_window as gui

    root, request, _ = _fixture(tmp_path)
    marker = request_stop(root, scope="analysis", reason="prior stop")
    before_state = (root / "state.json").read_bytes()
    before_marker = marker.read_bytes()
    before_request = (root / "request.json").read_bytes()
    page = make_analysis_page(monkeypatch)
    warnings = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    monkeypatch.setattr(gui.QMessageBox, "critical", lambda *args: warnings.append(args[-1]))

    if backlog:
        from test_analysis_command_log_v0634 import record_bytes
        from app.gui import analysis_preparation as preparation
        original_prepare = preparation.prepare_resume_session_log

        def prepare_with_backlog(*args, **kwargs):
            result = original_prepare(*args, **kwargs)
            (root / "logs" / "commands.log").write_bytes(
                b"".join(record_bytes(command=["gmx", str(i)]) for i in range(80))
            )
            return result

        monkeypatch.setattr(preparation, "prepare_resume_session_log", prepare_with_backlog)

    def fail(*args, **kwargs):
        raise RuntimeError(f"injected {failure} failure")

    original_thread = gui.QThread
    if failure == "decode":
        monkeypatch.setattr("app.gui.analysis_resume_worker.decode_frozen_request", fail)
    elif failure == "worker":
        monkeypatch.setattr(gui, "StandaloneAnalysisWorker", fail)
    elif failure == "thread":
        monkeypatch.setattr(gui, "QThread", fail)
    else:
        class UnstartedThread(original_thread):
            def start(self):
                if failure == "thread_start":
                    fail()
        monkeypatch.setattr(gui, "QThread", UnstartedThread)
    try:
        page._on_resume_preview_action("resume", resume.inspect_resume(root), {})
        until(lambda: page._preparation_job is None)
        if backlog:
            until(lambda: page._analysis_log_run.launch_recovery is not None
                  and not page._analysis_log_run.terminal_pending)
        else:
            until(lambda: bool(warnings))
        assert stop_requested(marker), "resume setup must never consume the user's safe stop"
        assert resume.read_resume_state(root)["state"] == "cancelled"
        assert resume.inspect_resume(root).status is resume.ResumeStatus.RESUMABLE_EXACT
        assert (root / "request.json").read_bytes() == before_request
        if failure in {"decode", "worker", "thread"}:
            assert (root / "state.json").read_bytes() == before_state
            assert marker.read_bytes() == before_marker
        else:
            assert [entry["state"] for entry in resume.read_resume_state(root)["history"]][-2:] == [
                "running", "cancelled",
            ]
        assert page._thread is None
        assert page._analysis_worker is None
        if backlog:
            assert page._analysis_output_lease is not None
            assert page._analysis_log_run.finish_requested
            assert not page._analysis_log_run.cleanup_started
            assert stop_requested(marker)
            assert [entry["state"] for entry in resume.read_resume_state(root)["history"]][-2:] == [
                "running", "cancelled",
            ]
            _wait_for_qt(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
            assert (root / "logs" / "analysis_live.log").read_text(encoding="utf-8").count(
                "命令完成（退出码 0）"
            ) == 80
        assert page._analysis_output_lease is None
        until(lambda: bool(warnings))
        assert not getattr(page, "_resume_scientific_controls_locked", False)
        assert page.resume_analysis_button.isEnabled()
        assert not page.run_button.isEnabled()  # The environment was not verified for a fresh analysis.
        with resume.acquire_output_lease(root, request["request_digest"]):
            pass
    finally:
        if page._analysis_output_lease is not None:
            page._analysis_output_lease.close()
        page.deleteLater()
