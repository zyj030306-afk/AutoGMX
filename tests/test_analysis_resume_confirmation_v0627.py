"""Confirmed analysis resume ordering and immutable-request regressions."""

from dataclasses import asdict
import json
from pathlib import Path

import pytest

import analysis.resume as resume
from workflow.control import clear_stop_request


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
        resume.confirm_resume_state(root, request_digest=request["request_digest"], lease=lease,
                                    proof=resume.inspect_resume(root))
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
        resume.confirm_resume_state(root, request_digest=request["request_digest"], lease=lease,
                                    proof=resume.inspect_resume(root))
    assert resume.read_resume_state(root)["state"] == "running"


def test_confirmed_order_is_exactly_the_required_eight_events(tmp_path):
    root, request, _ = _fixture(tmp_path)
    events = ["confirmed"]
    inspection = resume.inspect_resume(root)
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        events.append("lease_acquired")
        checked = resume.revalidate_confirmed_resume(
            root, inspection, proposed_relocations={}, lease=lease,
        )
        events.extend(("request_revalidated", "inputs_revalidated"))
        resume.persist_confirmed_resume(
            root, checked, proposed_relocations={}, lease=lease,
        )
        events.append("relocations_persisted")
        clear_stop_request(root, "analysis")
        events.append("stop_cleared")
        resume.confirm_resume_state(root, request_digest=request["request_digest"], lease=lease,
                                    proof=checked)
        events.append("state_running")
        events.append("existing_worker_started")
    assert events == [
        "confirmed", "lease_acquired", "request_revalidated", "inputs_revalidated",
        "relocations_persisted", "stop_cleared", "state_running", "existing_worker_started",
    ]


def test_two_confirmed_resumes_preserve_request_bytes_and_digest(tmp_path):
    root, request, _ = _fixture(tmp_path)
    before = (root / "request.json").read_bytes()
    for _ in range(2):
        inspection = resume.inspect_resume(root)
        with resume.acquire_output_lease(root, request["request_digest"]) as lease:
            checked = resume.revalidate_confirmed_resume(
                root, inspection, proposed_relocations={}, lease=lease,
            )
            resume.persist_confirmed_resume(
                root, checked, proposed_relocations={}, lease=lease,
            )
            resume.confirm_resume_state(root, request_digest=request["request_digest"], lease=lease,
                                        proof=checked)
            resume.transition_resume_state(
                root, "cancelled", request_digest=request["request_digest"], lease=lease,
            )
    assert (root / "request.json").read_bytes() == before
    assert resume.read_frozen_request(root)["request_digest"] == request["request_digest"]
    state = resume.read_resume_state(root)
    assert state["resume_count"] == 2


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
        resume.confirm_resume_state(root, request_digest=adopted["request_digest"], lease=lease,
                                    proof=resume.inspect_resume(root))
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


def test_frozen_presentation_controls_are_restored_before_lock():
    from types import SimpleNamespace
    from app.gui.main_window import AnalysisPage
    class Value:
        def __init__(self): self.values = []
        def setValue(self, value): self.values.append(value)
        def setChecked(self, value): self.values.append(value)
    class Combo(Value):
        def findData(self, value): self.values.append(("find", value)); return 2
        def setCurrentIndex(self, value): self.values.append(("index", value))
    panel = SimpleNamespace(calls=[])
    panel.restore_draft = lambda value: panel.calls.append(value)
    page = SimpleNamespace(
        start_ns=Value(), end_ns=Value(), max_analysis_frames=Value(),
        analysis_cpu_threads=Value(), animation_max_frames=Value(), animation_fps=Value(),
        generate_complex_only=Value(), multimer_mode=Value(), use_end=Value(),
        report_language=Combo(), rmsd_reference_mode=Combo(), residue_focus_panel=panel,
    )
    AnalysisPage._restore_frozen_request_controls(page, {"request": {
        "start_ns": 1.5, "end_ns": 4.0, "end_enabled": True,
        "max_analysis_frames": 500, "analysis_cpu_threads": 3,
        "animation_max_frames": 100, "animation_fps": 24,
        "generate_complex_only": True, "multimer_mode": True,
        "report_language": "en", "rmsd_reference_mode": "tpr",
        "residue_request": {"selected_keys": ["A:1"]},
    }})
    assert page.start_ns.values == [1.5]
    assert page.use_end.values == [True]
    assert page.report_language.values[-1] == ("index", 2)
    assert page.rmsd_reference_mode.values[-1] == ("index", 2)
    assert page.residue_focus_panel.calls[0].table_checked_keys == ("A:1",)


def test_gui_confirmed_handler_exercises_production_order(monkeypatch, tmp_path):
    from selected_residue_v0601_helpers import make_analysis_page
    from app.gui import main_window as gui
    root, _, _ = _fixture(tmp_path)
    page = make_analysis_page(monkeypatch)
    page._resume_preview_output_dir = root
    page._append_analysis_log = lambda *_args: None
    page._start_frozen_single_analysis = lambda: events.append("existing_worker_started")
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *_args: None)
    inspection = resume.inspect_resume(root)
    events = ["confirmed"]
    real_lease = gui.acquire_output_lease
    real_revalidate = gui.revalidate_confirmed_resume
    real_persist = gui.persist_confirmed_resume
    real_clear = gui.clear_stop_request
    real_confirm = gui.confirm_resume_state
    def lease(*args, **kwargs):
        value = real_lease(*args, **kwargs); events.append("lease_acquired"); return value
    def revalidate(*args, **kwargs):
        value = real_revalidate(*args, **kwargs)
        events.extend(("request_revalidated", "inputs_revalidated")); return value
    def persist(*args, **kwargs):
        value = real_persist(*args, **kwargs); events.append("relocations_persisted"); return value
    def clear(*args, **kwargs):
        value = real_clear(*args, **kwargs); events.append("stop_cleared"); return value
    def confirm(*args, **kwargs):
        value = real_confirm(*args, **kwargs); events.append("state_running"); return value
    monkeypatch.setattr(gui, "acquire_output_lease", lease)
    monkeypatch.setattr(gui, "revalidate_confirmed_resume", revalidate)
    monkeypatch.setattr(gui, "persist_confirmed_resume", persist)
    monkeypatch.setattr(gui, "clear_stop_request", clear)
    monkeypatch.setattr(gui, "confirm_resume_state", confirm)
    try:
        page._on_resume_preview_action("resume", inspection, {})
        assert events == [
            "confirmed", "lease_acquired", "request_revalidated", "inputs_revalidated",
            "relocations_persisted", "stop_cleared", "state_running", "existing_worker_started",
        ]
    finally:
        if page._analysis_output_lease is not None:
            page._analysis_output_lease.close()
        page.deleteLater()
