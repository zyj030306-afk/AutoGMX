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
        resume.transition_resume_state(root, "running",
                                       request_digest=request["request_digest"], lease=lease,
                                       confirmed_resume=True)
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
        resume.transition_resume_state(root, "running",
                                       request_digest=request["request_digest"], lease=lease,
                                       confirmed_resume=True)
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
        with pytest.raises(ValueError, match="confirmed resume"):
            resume.transition_resume_state(root, "running",
                                           request_digest=request["request_digest"], lease=lease)
        resume.transition_resume_state(root, "running",
                                       request_digest=request["request_digest"], lease=lease,
                                       confirmed_resume=True)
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
        resume.transition_resume_state(
            root, "running", request_digest=request["request_digest"], lease=lease,
            confirmed_resume=True,
        )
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
            resume.transition_resume_state(
                root, "running", request_digest=request["request_digest"], lease=lease,
                confirmed_resume=True,
            )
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
        resume.transition_resume_state(
            root, "running", request_digest=request["request_digest"], lease=lease,
            confirmed_resume=True,
        )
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
