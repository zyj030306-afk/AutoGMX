"""Detached execution decoding and cancellable domain preparation boundaries."""

from dataclasses import asdict, replace
import json
from pathlib import Path
import threading

import pytest

import analysis.resume as resume
from app.gui import analysis_resume_worker as preparation
from selected_residue_v0601_helpers import make_catalog, make_workflow_request
from test_analysis_resume_gui_v0627 import frozen, snapshot


def _without_lease_metadata(root):
    allowed = {".analysis_cache", ".analysis_cache/resume",
               ".analysis_cache/resume/writer.lock", ".analysis_cache/resume/owner.json"}
    return {path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
            for path in root.rglob("*") if path.relative_to(root).as_posix() not in allowed}


def _decode(request, approved=None):
    return preparation.decode_verified_execution_request(request, approved or {})


def _auxiliary(request, tmp_path):
    topology = Path(request["request"]["inputs_snapshot"]["topology"])
    trajectory = Path(request["request"]["inputs_snapshot"]["trajectory"])
    identity = resume.hash_input("topology", topology)
    root = Path(request["output_dir"])
    workflow = make_workflow_request(
        tmp_path, topology=topology, trajectory=trajectory,
        topology_fingerprint=(identity.resolved_path, identity.size_bytes, identity.sha256),
        output_dir=root / "selected_residues",
    )
    request["request"]["residue_request"] = resume.selected_residue_request_json(workflow)
    from analysis.big_thesis_plotting import BigThesisPlotRequest
    request["request"]["big_thesis_request"] = resume.big_thesis_request_json(
        BigThesisPlotRequest(root / "plots", root, root / "selected_residues",
                            True, True, True, True, "both", 12345))


def test_exact_execution_preserves_all_standard_fields_without_qobjects_or_commands(tmp_path, monkeypatch):
    from app.gui import main_window as gui
    from workflow.runner import CommandRunner
    from PySide6.QtCore import QObject

    root, request, _, _ = frozen(tmp_path)
    request["request"].update(
        selection=["rmsd", "rmsf"], start_ns=1.5, end_ns=4.0, gmx="gmx-custom",
        report_language="zh", animation_max_frames=100, animation_fps=24,
        max_analysis_frames=500, analysis_cpu_threads=3, generate_complex_only=True,
        rmsd_reference_mode="tpr", multimer_mode=True, aggregate_fingerprint="frozen-aggregate",
        big_thesis_only=False,
    )
    expected = preparation.decode_frozen_request(request)
    before, source = json.dumps(request, sort_keys=True), snapshot(root)

    def forbidden(*args, **kwargs):
        pytest.fail("domain preparation created Qt objects or ran science")

    monkeypatch.setattr(gui, "StandaloneAnalysisWorker", forbidden)
    monkeypatch.setattr(gui, "QThread", forbidden)
    monkeypatch.setattr(preparation, "QObject", forbidden)
    monkeypatch.setattr(CommandRunner, "run", forbidden)
    execution = _decode(request)
    assert execution.decoded == expected
    assert execution.execution_request == request
    assert execution.execution_request is not request
    assert execution.frozen_input_records == tuple(request["inputs"])
    assert all(not isinstance(value, QObject) for value in execution.decoded.values())
    execution.execution_request["request"]["selection"].append("mutated detached view")
    execution.frozen_input_records[0]["original_path"] = "detached"
    assert json.dumps(request, sort_keys=True) == before
    assert snapshot(root) == source


def test_relocations_rebuild_strict_auxiliaries_and_execution_records_only(tmp_path, monkeypatch):
    root, request, topology, trajectory = frozen(tmp_path)
    _auxiliary(request, tmp_path)
    support = tmp_path / "support.itp"
    support.write_bytes(b"support")
    request["inputs"].extend(asdict(item) for item in resume.freeze_input_records({"support:topology": [support]}))
    raw = request["request"]["inputs_snapshot"]
    for role, suffix in (("coordinates", ".gro"), ("energy", ".edr"), ("index", ".ndx")):
        path = tmp_path / (role + suffix)
        path.write_bytes(role.encode("ascii"))
        raw[role] = str(path)
        request["inputs"].extend(asdict(item) for item in resume.freeze_input_records({role: [path]}))
    raw["support_files"] = {"topology": [str(support)]}
    raw["binding_paths"] = {role: raw[role] for role in
                            ("topology", "trajectory", "coordinates", "energy", "index")}
    before, source = json.dumps(request, sort_keys=True), snapshot(root)
    approved = {}
    for record in request["inputs"]:
        original = Path(record["original_path"])
        moved = original.with_name("moved-" + original.name)
        original.rename(moved)
        approved[resume.input_relocation_key(resume.InputIdentity(**record))] = str(moved)
    catalog_paths = []

    def catalog(path):
        catalog_paths.append(path)
        return make_catalog()

    monkeypatch.setattr("analysis.residue_selection.build_residue_catalog", catalog)
    execution = _decode(request, approved)
    inputs = execution.decoded["inputs"]
    moved_topology = topology.with_name("moved-" + topology.name)
    assert inputs.topology == moved_topology
    assert inputs.trajectory == trajectory.with_name("moved-" + trajectory.name)
    assert inputs.support_files == {"topology": [support.with_name("moved-" + support.name)]}
    for role in ("coordinates", "energy", "index"):
        original = Path(raw[role])
        assert getattr(inputs, role) == original.with_name("moved-" + original.name)
    assert inputs.binding_paths == {role: str(getattr(inputs, role)) for role in raw["binding_paths"]}
    residue = execution.decoded["residue_request"]
    assert residue.topology == inputs.topology
    assert residue.trajectory == inputs.trajectory
    assert residue.coordinates == inputs.coordinates
    assert residue.topology_fingerprint == (str(inputs.topology.resolve()), *request["request"]["residue_request"]["topology_fingerprint"][1:])
    assert residue.output_dir == root / "selected_residues"
    assert execution.decoded["big_thesis_request"].standard_root == root
    assert catalog_paths == [inputs.topology.resolve()]
    for record, original in zip(execution.frozen_input_records, request["inputs"], strict=True):
        key = resume.input_relocation_key(resume.InputIdentity(**original))
        assert record["original_path"] == record["resolved_path"] == approved[key]
    assert json.dumps(request, sort_keys=True) == before
    assert snapshot(root) == source


def test_actual_strict_decoder_rejects_old_catalog_alias(tmp_path, monkeypatch):
    _, request, _, _ = frozen(tmp_path)
    _auxiliary(request, tmp_path)
    catalog = make_catalog()
    catalog = replace(catalog, entries=tuple(replace(entry, key="new:" + entry.key) for entry in catalog.entries))
    monkeypatch.setattr("analysis.residue_selection.build_residue_catalog", lambda path: catalog)
    before = json.dumps(request, sort_keys=True)
    with pytest.raises(ValueError, match="missing or ambiguous"):
        _decode(request)
    assert json.dumps(request, sort_keys=True) == before


def test_constructor_uses_decoded_data_without_decode_or_input_reads(tmp_path, monkeypatch):
    from selected_residue_v0601_helpers import make_analysis_page
    from app.gui import main_window as gui
    _, request, _, _ = frozen(tmp_path)
    execution = _decode(request)
    page = make_analysis_page(monkeypatch)
    page._begin_analysis_log_run(Path(request["output_dir"]))
    prepared = None

    def forbidden(*args, **kwargs):
        pytest.fail("GUI assembly performed domain I/O or decoding")

    monkeypatch.setattr(preparation, "decode_frozen_request", forbidden)
    monkeypatch.setattr(gui, "decode_verified_execution_request", forbidden)
    monkeypatch.setattr(resume, "hash_input", forbidden)
    monkeypatch.setattr(Path, "read_bytes", forbidden)
    monkeypatch.setattr(Path, "read_text", forbidden)
    try:
        prepared = page._construct_prepared_single_analysis(request, execution)
        worker, thread = prepared
        assert worker.inputs == execution.decoded["inputs"]
        assert worker.frozen_input_records == list(execution.frozen_input_records)
        assert not thread.isRunning()
    finally:
        if prepared is not None:
            page._discard_prepared_single_analysis(prepared)
        page.deleteLater()


@pytest.mark.parametrize("operation", ["confirmation", "copy"])
@pytest.mark.parametrize("when", ["before", "hash", "after_inspection"])
def test_cancellation_preserves_source_and_empty_copy_target(tmp_path, monkeypatch, operation, when):
    root, request, _, _ = frozen(tmp_path)
    preview = resume.inspect_resume(root)
    source = snapshot(root)
    target = tmp_path / "copy"
    target.mkdir()
    event = threading.Event()
    checkpoints = []

    def progress(message, percent):
        checkpoints.append((message, percent))
        if when == "hash" and percent > 0:
            event.set()

    if when == "before":
        event.set()
    elif when == "after_inspection":
        inspect = resume.inspect_resume

        def finish(*args, **kwargs):
            result = inspect(*args, **kwargs)
            event.set()
            return result

        monkeypatch.setattr(resume, "inspect_resume", finish)
    with resume.acquire_output_lease(root, request["request_digest"]) as lease:
        # Lease metadata is allowed; scientific source and state remain immutable.
        leased_source = _without_lease_metadata(root)
        with pytest.raises(resume.ResumeCancelled):
            if operation == "confirmation":
                resume.revalidate_confirmed_resume(root, preview, proposed_relocations={}, lease=lease,
                                                   cancel_event=event, progress=progress)
            else:
                resume.copy_resume_request_as_new(preview, target, cancel_event=event, progress=progress)
        assert _without_lease_metadata(root) == leased_source
    assert (root / "request.json").read_bytes() == source["request.json"]
    assert (root / "state.json").read_bytes() == source["state.json"]
    assert not list(target.iterdir())
    if when == "hash":
        assert any(percent > 0 for _, percent in checkpoints)


@pytest.mark.parametrize("when", ["hash", "parser", "invalid_parser"])
def test_strict_decoder_honors_thread_local_cancellation(tmp_path, monkeypatch, when):
    from workflow.file_identity import file_validation_scope
    root, request, _, _ = frozen(tmp_path)
    _auxiliary(request, tmp_path)
    source, before = snapshot(root), json.dumps(request, sort_keys=True)
    event = threading.Event()
    checkpoints = []

    def check_cancel():
        if event.is_set():
            raise resume.ResumeCancelled("cancel strict decode")

    def progress(path, done, total):
        checkpoints.append(done)
        if when == "hash" and done > 0:
            event.set()

    def catalog(path):
        if when in {"parser", "invalid_parser"}:
            event.set()  # Noninterruptible parser returns after cancellation.
        catalog = make_catalog()
        return replace(catalog, warning="parser returned untrusted data") if when == "invalid_parser" else catalog

    monkeypatch.setattr("analysis.residue_selection.build_residue_catalog", catalog)
    with file_validation_scope(check_cancel, progress):
        with pytest.raises(resume.ResumeCancelled):
            _decode(request)
    assert json.dumps(request, sort_keys=True) == before
    assert snapshot(root) == source
    assert any(done > 0 for done in checkpoints)


@pytest.mark.parametrize("when", ["target_lease", "request_write", "state_write"])
def test_copy_cancellation_at_publication_retains_only_committed_pair(tmp_path, monkeypatch, when):
    root, _, _, _ = frozen(tmp_path)
    preview = resume.inspect_resume(root)
    before = snapshot(root)
    target = tmp_path / "copy"
    target.mkdir()
    event = threading.Event()
    name = {"target_lease": "acquire_output_lease", "request_write": "write_frozen_request",
            "state_write": "write_resume_state"}[when]
    original = getattr(resume, name)

    def cancel_after(*args, **kwargs):
        result = original(*args, **kwargs)
        event.set()
        return result

    monkeypatch.setattr(resume, name, cancel_after)
    with pytest.raises(resume.ResumeCancelled):
        resume.copy_resume_request_as_new(preview, target, cancel_event=event)
    assert snapshot(root) == before
    if when == "target_lease":
        assert not (target / "request.json").exists()
        assert not (target / "state.json").exists()
    else:
        copied = resume.read_frozen_request(target)
        state = resume.read_resume_state(target)
        assert state["state"] == "created"
        assert state["request_digest"] == copied["request_digest"]
        assert copied["request"] == preview.request["request"]
    # Only the lease metadata and, after commit, its matching pair may remain.
    allowed = {"request.json", "state.json", ".analysis_cache/resume/writer.lock",
               ".analysis_cache/resume/owner.json"}
    assert all(path.relative_to(target).as_posix() in allowed
               for path in target.rglob("*") if path.is_file())


def test_copied_auxiliary_execution_rebases_output_without_mutating_source(tmp_path, monkeypatch):
    root, request, topology, _ = frozen(tmp_path)
    _auxiliary(request, tmp_path)
    request["request_digest"] = resume.canonical_request_digest(request)
    # Finish building this generated fixture before taking the source snapshot.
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
    monkeypatch.setattr("analysis.residue_selection.build_residue_catalog", lambda path: make_catalog())
    frozen_bytes = (target / "request.json").read_bytes()
    execution = _decode(copied)
    residue = execution.decoded["residue_request"]
    assert residue.output_dir == target / "selected_residues"
    assert residue.topology_fingerprint == (str(moved.resolve()), *request["request"]["residue_request"]["topology_fingerprint"][1:])
    big = execution.decoded["big_thesis_request"]
    assert big.output_dir == target / "plots"
    assert big.standard_root == target
    assert big.selected_residue_root == target / "selected_residues"
    assert (target / "request.json").read_bytes() == frozen_bytes
    assert snapshot(root) == before
