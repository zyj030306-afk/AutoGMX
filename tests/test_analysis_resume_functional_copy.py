"""Durable copies and capability-guarded initial launches."""
from dataclasses import asdict
import pytest

import analysis.resume as resume
from test_analysis_resume_gui_v0627 import frozen, snapshot


def test_copy_is_reopenable_and_preserves_source(tmp_path):
    root, original, _, _ = frozen(tmp_path)
    before = snapshot(root)
    target = tmp_path / "copy"
    target.mkdir()
    copied = resume.copy_resume_request_as_new(resume.inspect_resume(root), target)
    assert resume.inspect_resume(target).status is resume.ResumeStatus.RESUMABLE_EXACT
    state = resume.read_resume_state(target)
    assert state["state"] == "created"
    assert state["request_digest"] == copied["request_digest"] != original["request_digest"]
    assert copied["request"] == original["request"]
    assert snapshot(root) == before


def test_copy_rebinds_verified_relocation(tmp_path):
    root, original, topology, _ = frozen(tmp_path)
    moved = tmp_path / "moved.tpr"
    topology.rename(moved)
    key = resume.input_relocation_key(resume.InputIdentity(**original["inputs"][0]))
    relocations = {key: moved}
    preview = resume.inspect_resume(root, proposed_relocations=relocations)
    before = snapshot(root)
    target = tmp_path / "copy"
    target.mkdir()
    copied = resume.copy_resume_request_as_new(preview, target, proposed_relocations=relocations)
    assert copied["request"]["inputs_snapshot"]["topology"] == str(moved.resolve())
    assert resume.inspect_resume(target).status is resume.ResumeStatus.RESUMABLE_EXACT
    assert snapshot(root) == before


@pytest.mark.parametrize("change", ["input", "state", "same", "nested", "nonempty", "locked"])
def test_copy_rejects_changed_source_and_unsafe_target(tmp_path, change):
    root, request, topology, _ = frozen(tmp_path)
    preview = resume.inspect_resume(root)
    target = tmp_path / "copy"
    target.mkdir()
    if change == "input":
        topology.write_bytes(b"bad")
    elif change == "state":
        with resume.acquire_output_lease(root, request["request_digest"]) as lease:
            resume.transition_resume_state(root, "preparing_environment", request_digest=request["request_digest"], lease=lease)
    elif change == "same":
        target = root
    elif change == "nested":
        target = root / "nested"
        target.mkdir()
    elif change == "nonempty":
        (target / "keep").write_bytes(b"keep")
    if change == "locked":
        with resume.acquire_output_lease(target, None):
            with pytest.raises((ValueError, resume.OutputLeaseError)):
                resume.copy_resume_request_as_new(preview, target)
    else:
        with pytest.raises((ValueError, resume.OutputLeaseError)):
            resume.copy_resume_request_as_new(preview, target)


def test_state_write_failure_cannot_return_copy(tmp_path, monkeypatch):
    root, _, _, _ = frozen(tmp_path)
    preview = resume.inspect_resume(root)
    target = tmp_path / "copy"
    target.mkdir()
    def fail(*args, **kwargs):
        raise OSError("injected state failure")
    monkeypatch.setattr(resume, "write_resume_state", fail)
    with pytest.raises(OSError, match="injected"):
        resume.copy_resume_request_as_new(preview, target)
    assert resume.inspect_resume(target).status is resume.ResumeStatus.CORRUPT_RESUME_MANIFEST


def test_auxiliary_paths_and_support_relocations(tmp_path):
    root, request, _, _ = frozen(tmp_path)
    support = tmp_path / "support.itp"
    support.write_bytes(b"support")
    request["inputs"].extend(asdict(item) for item in resume.freeze_input_records({"support:topology": [support]}))
    request["request"]["inputs_snapshot"]["support_files"] = {"topology": [str(support)]}
    request["request"]["residue_request"] = {"output_dir": str(root / "residue"), "metrics": ["rmsd"]}
    request["request"]["big_thesis_request"] = {
        "output_dir": str(root / "plots"), "standard_root": str(root),
        "selected_residue_root": str(root / "residue"), "max_render_points": 100,
    }
    request["request_digest"] = resume.canonical_request_digest(request)
    # Fixture reconstruction precedes the source inventory assertion.
    (root / "request.json").unlink()
    (root / "state.json").unlink()
    resume.write_frozen_request(root, request)
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        resume.write_resume_state(root, resume.initial_resume_state(request), lease=lease)
    moved = tmp_path / "moved.itp"
    support.rename(moved)
    key = resume.input_relocation_key(resume.InputIdentity(**request["inputs"][-1]))
    relocations = {key: moved}
    preview = resume.inspect_resume(root, proposed_relocations=relocations)
    before = snapshot(root)
    target = tmp_path / "copy"
    target.mkdir()
    copied = resume.copy_resume_request_as_new(preview, target, proposed_relocations=relocations)
    assert copied["request"]["inputs_snapshot"]["support_files"] == {"topology": [str(moved)]}
    assert copied["request"]["residue_request"] == {"output_dir": str(target / "residue"), "metrics": ["rmsd"]}
    assert copied["request"]["big_thesis_request"]["standard_root"] == str(target)
    assert copied["request"]["big_thesis_request"]["selected_residue_root"] == str(target / "residue")
    assert resume.inspect_resume(target).status is resume.ResumeStatus.RESUMABLE_EXACT
    assert snapshot(root) == before


def test_target_collision_after_lease_acquisition_is_preserved(tmp_path, monkeypatch):
    root, _, _, _ = frozen(tmp_path)
    preview = resume.inspect_resume(root)
    target = tmp_path / "copy"
    target.mkdir()
    acquire = resume.acquire_output_lease
    def collide(*args, **kwargs):
        lease = acquire(*args, **kwargs)
        (target / "foreign.txt").write_bytes(b"unrelated")
        return lease
    monkeypatch.setattr(resume, "acquire_output_lease", collide)
    with pytest.raises(ValueError, match="changed during initialization"):
        resume.copy_resume_request_as_new(preview, target)
    assert (target / "foreign.txt").read_bytes() == b"unrelated"
    assert not (target / "request.json").exists()


def test_relocated_topology_copy_prepares_real_selected_residue_request(tmp_path, monkeypatch):
    from app.gui.analysis_resume_worker import decode_frozen_request
    from selected_residue_v0601_helpers import make_catalog, make_workflow_request
    import analysis.residue_selection as selection

    root, request, topology, trajectory = frozen(tmp_path)
    identity = resume.hash_input("topology", topology)
    fingerprint = (identity.resolved_path, identity.size_bytes, identity.sha256)
    workflow = make_workflow_request(
        tmp_path, topology=topology, trajectory=trajectory,
        topology_fingerprint=fingerprint, output_dir=root / "selected_residues",
    )
    payload = resume.selected_residue_request_json(workflow)
    request["request"]["residue_request"] = payload
    request["request_digest"] = resume.canonical_request_digest(request)
    (root / "request.json").unlink()
    (root / "state.json").unlink()
    resume.write_frozen_request(root, request)
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        resume.write_resume_state(root, resume.initial_resume_state(request), lease=lease)

    moved = tmp_path / "moved.tpr"
    topology.rename(moved)
    key = resume.input_relocation_key(resume.InputIdentity(**request["inputs"][0]))
    relocations = {key: moved}
    preview = resume.inspect_resume(root, proposed_relocations=relocations)
    before = snapshot(root)
    target = tmp_path / "copy"
    target.mkdir()
    copied = resume.copy_resume_request_as_new(preview, target, proposed_relocations=relocations)
    seen = []
    def catalog(path):
        seen.append(path)
        return make_catalog()
    monkeypatch.setattr(selection, "build_residue_catalog", catalog)
    restored = decode_frozen_request(resume.read_frozen_request(target))["residue_request"]
    assert restored.topology == moved.resolve()
    assert restored.trajectory == trajectory.resolve()
    assert restored.output_dir == target / "selected_residues"
    assert restored.topology_fingerprint == (str(moved.resolve()), *fingerprint[1:])
    expected = dict(payload, output_dir=str(target / "selected_residues"),
                    topology_fingerprint=[str(moved.resolve()), *fingerprint[1:]])
    assert copied["request"]["residue_request"] == expected
    assert resume.selected_residue_request_json(restored) == expected
    assert seen == [moved.resolve()]
    assert snapshot(root) == before


@pytest.mark.parametrize("case", ["valid", "unpersisted", "stale", "other_lease"])
def test_created_confirmation_capability(tmp_path, case):
    root, request, _, _ = frozen(tmp_path)
    digest = request["request_digest"]
    with resume.acquire_output_lease(root, digest) as lease:
        with pytest.raises(ValueError, match="Invalid resume state transition"):
            resume.transition_resume_state(root, "running", request_digest=digest, lease=lease)
        checked = resume.revalidate_confirmed_resume(root, resume.inspect_resume(root), proposed_relocations={}, lease=lease)
        if case != "unpersisted":
            resume.persist_confirmed_resume(root, checked, proposed_relocations={}, lease=lease)
        if case == "stale":
            state = resume.read_resume_state(root)
            state["resume_count"] += 1
            resume.write_resume_state(root, state, lease=lease)
        if case == "valid":
            state = resume.confirm_resume_state(root, request_digest=digest, lease=lease, proof=checked)
            assert [item["state"] for item in state["history"]] == ["created", "preparing_environment", "running"]
            with pytest.raises(ValueError, match="used"):
                resume.confirm_resume_state(root, request_digest=digest, lease=lease, proof=checked)
        elif case != "other_lease":
            with pytest.raises(ValueError, match="stale|persisted"):
                resume.confirm_resume_state(root, request_digest=digest, lease=lease, proof=checked)
            assert resume.read_resume_state(root)["state"] == "created"
    if case == "other_lease":
        with resume.acquire_output_lease(root, digest) as other:
            with pytest.raises(ValueError, match="another lease"):
                resume.confirm_resume_state(root, request_digest=digest, lease=other, proof=checked)
