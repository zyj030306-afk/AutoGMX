"""Task 6 request-freeze boundary regressions."""

from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
import hashlib
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal, Slot

from analysis.resume import (
    acquire_output_lease,
    read_frozen_request,
    selected_residue_request_json,
    transition_resume_state,
)
from analysis.standalone import AnalysisInputs
from app.gui.analysis_resume_worker import AnalysisResumeIOWorker
from app.gui.analysis_resume_worker import decode_frozen_request
from app.gui.main_window import _analysis_request_json, build_single_analysis_request
from analysis.residue_dynamics import ReferenceFrameRequest
from analysis.residue_selection import DihedralDefinition, ResidueCatalog
from analysis.residue_workflow import SelectedResidueWorkflowRequest
from analysis.big_thesis_plotting import BigThesisPlotRequest
from workflow.runner import CommandRunner
from selected_residue_v0601_helpers import make_analysis_page, make_catalog, make_workflow_request
from test_analysis_trust_standalone_v0614 import _patch_coordinator, _project, _run


class _Value:
    def __init__(self, value):
        self._value = value

    def value(self):
        return self._value

    def isChecked(self):
        return bool(self._value)

    def currentData(self):
        return self._value


def _page(tmp_path: Path):
    topology = tmp_path / "topology.tpr"
    trajectory = tmp_path / "trajectory.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    page = SimpleNamespace()
    page._inputs = AnalysisInputs(topology=topology, trajectory=trajectory)
    page._selected_flags = lambda: ["rmsd", "trajectory_animation"]
    page._resolved_analysis_output_dir = lambda: tmp_path / "analysis"
    page._selected_rmsd_reference_mode = lambda: "tpr"
    page._default_gmx = lambda: "gmx-custom"
    page.start_ns = _Value(1.5)
    page.end_ns = _Value(4.0)
    page.use_end = _Value(True)
    page.max_analysis_frames = _Value(500)
    page.analysis_execution_profile = _Value("balanced")
    page.rmsd_reference_mode = _Value("tpr")
    page.multimer_mode = _Value(True)
    page.analysis_cpu_threads = _Value(3)
    page.generate_complex_only = _Value(True)
    page.animation_max_frames = _Value(100)
    page.animation_fps = _Value(24)
    page.report_language = _Value("en")
    page._frozen_selection = ("rmsd",)
    page._frozen_residue_request = None
    page._frozen_big_thesis_request = None
    page._frozen_big_thesis_only = False
    return page


def test_single_request_snapshot_is_json_safe_and_preserves_controls(tmp_path):
    snapshot = build_single_analysis_request(_page(tmp_path))
    json.dumps(snapshot, ensure_ascii=False)
    assert snapshot["request"]["rmsd_reference_mode"] == "tpr"
    assert snapshot["request"]["end_enabled"] is True
    assert snapshot["request"]["analysis_cpu_threads"] == 3
    assert snapshot["input_paths"]["topology"]


def test_freeze_worker_persists_request_before_scientific_execution(tmp_path):
    page = _page(tmp_path)
    snapshot = build_single_analysis_request(page)
    output_dir = Path(snapshot["output_dir"])
    output_dir.mkdir()
    with acquire_output_lease(output_dir, None) as lease:
        worker = AnalysisResumeIOWorker("freeze", snapshot, output_dir, lease=lease)
        successes, failures = [], []
        worker.succeeded.connect(successes.append)
        worker.failed.connect(failures.append)
        worker.run()
        assert not failures
        assert successes
        request = read_frozen_request(output_dir)
        assert request["request_digest"] == successes[0]["request_digest"]
        assert request["inputs"][0]["sha256"]


def test_inspect_worker_is_read_only(tmp_path):
    output_dir = tmp_path / "analysis"
    output_dir.mkdir()
    worker = AnalysisResumeIOWorker("inspect", {}, output_dir)
    successes, failures = [], []
    worker.succeeded.connect(successes.append)
    worker.failed.connect(failures.append)
    worker.run()
    assert not failures
    assert successes[0].status.value == "corrupt_resume_manifest"
    assert not (output_dir / ".analysis_cache" / "resume" / "writer.lock").exists()


def test_selected_residue_reconstruction_rejects_unreadable_verified_topology(tmp_path):
    topology = tmp_path / "topology.tpr"
    trajectory = tmp_path / "trajectory.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    import hashlib
    fingerprint = (str(topology.resolve()), topology.stat().st_size, hashlib.sha256(b"tpr").hexdigest())
    selected = SelectedResidueWorkflowRequest(
        topology=topology, trajectory=trajectory, coordinates=None,
        ligand_resnames=(), catalog=ResidueCatalog((), 0, "test"),
        selected_keys=(), reference=ReferenceFrameRequest(),
        topology_fingerprint=fingerprint, active_vmd_pid=None,
        active_vmd_mode=None, active_vmd_signature=None, active_vmd_manifest=None,
        active_vmd_topology_fingerprint=None, output_dir=tmp_path / "analysis",
        gmx="gmx", multimer_mode=False, detected_protein_chain_count=None,
        multimer_detection_source="test", metrics=("rmsd",),
    )
    request = {
        "request": {
            "inputs_snapshot": _analysis_request_json(AnalysisInputs(topology=topology, trajectory=trajectory)),
            "selection": [], "start_ns": 0.0, "end_ns": None, "gmx": "gmx",
            "report_language": "en", "animation_max_frames": 100,
            "animation_fps": 20, "max_analysis_frames": 0,
            "analysis_cpu_threads": 1, "generate_complex_only": False,
            "rmsd_reference_mode": "first_analyzed_frame", "multimer_mode": False,
            "residue_request": selected_residue_request_json(selected),
            "big_thesis_request": None, "big_thesis_only": False,
        }
    }
    with pytest.raises(ValueError, match="trusted residue catalog"):
        decode_frozen_request(request)


def _rich_page(tmp_path, end_enabled):
    page = _page(tmp_path)
    for role, name in (("coordinates", "system.gro"), ("energy", "energy.edr"), ("index", "index.ndx")):
        path = tmp_path / name
        path.write_bytes(role.encode())
        setattr(page._inputs, role, path)
    support = tmp_path / "forcefield.itp"
    support.write_bytes(b"support")
    page._inputs.ligand_resnames = ["L01", "L02"]
    page._inputs.primary_ligand_resname = "L02"
    page._inputs.support_files = {"topology": [support]}
    page._inputs.candidates = {"trajectory": [page._inputs.trajectory]}
    page._inputs.selected_roots = [str(tmp_path)]
    page._inputs.scan_summary = {"scanned_directories": 7, "nested": {"complete": True}}
    page._inputs.project_status = "ready"
    page._inputs.warnings = ["fixture warning"]
    page.use_end = _Value(end_enabled)
    page._aggregate_fingerprint = "multimer-sha256"
    catalog = make_catalog()
    catalog = replace(catalog, entries=(
        replace(catalog.entries[0], dihedrals=(DihedralDefinition("phi", (0, 1, 2, 3)),)),
        replace(catalog.entries[1], atom_masses=(14.0, 12.0, None)),
    ), warning=None)
    page._frozen_residue_request = make_workflow_request(
        tmp_path, topology=page._inputs.topology, trajectory=page._inputs.trajectory,
        catalog=catalog,
        coordinates=page._inputs.coordinates, ligand_resnames=("L01", "L02"),
        reference=ReferenceFrameRequest("time_ns", 2.5),
        topology_fingerprint=(str(page._inputs.topology), 3, hashlib.sha256(b"tpr").hexdigest()),
        active_vmd_pid=4321, active_vmd_mode="full", active_vmd_signature="vmd-signature",
        active_vmd_manifest=tmp_path / "vmd.json",
        active_vmd_topology_fingerprint=(str(page._inputs.topology), 3, "b" * 64),
        output_dir=tmp_path / "analysis", gmx="gmx-custom", multimer_mode=True,
        detected_protein_chain_count=2, multimer_detection_source="protein_segments",
        metrics=("rmsd", "rmsf"), start_ns=1.5,
        end_ns=4.0 if end_enabled else None, max_analysis_frames=500,
        analyze_interactions=True,
    )
    page._frozen_big_thesis_request = BigThesisPlotRequest(
        tmp_path / "analysis", tmp_path / "analysis/analysis",
        tmp_path / "analysis/selected_residues", True, True, True, True, "both", 12345,
    )
    return page


def _assert_typed_equal(actual, expected):
    """Check all nested dataclass fields and their Python types."""
    assert type(actual) is type(expected)
    if is_dataclass(expected):
        for field in fields(expected):
            _assert_typed_equal(getattr(actual, field.name), getattr(expected, field.name))
    elif isinstance(expected, dict):
        assert actual.keys() == expected.keys()
        for key in expected:
            _assert_typed_equal(actual[key], expected[key])
    elif isinstance(expected, (tuple, list)):
        assert len(actual) == len(expected)
        for left, right in zip(actual, expected):
            _assert_typed_equal(left, right)
    else:
        assert actual == expected


@pytest.mark.parametrize("end_enabled", [True, False])
def test_disk_only_reconstruction_preserves_every_effective_field(
    tmp_path, monkeypatch, keep_qapplication_alive, end_enabled,
):
    from app.gui import main_window as gui

    page = _rich_page(tmp_path, end_enabled)
    snapshot = build_single_analysis_request(page)
    output = tmp_path / "analysis"
    output.mkdir()
    with acquire_output_lease(output, None) as lease:
        worker = AnalysisResumeIOWorker("freeze", snapshot, output, lease=lease)
        failures = []
        worker.failed.connect(failures.append)
        worker.run()
        assert not failures
    # No original page, worker, snapshot, or domain request remains available.
    del page, snapshot, worker, lease
    disk = read_frozen_request(output)
    expected = _rich_page(tmp_path, end_enabled)
    monkeypatch.setattr(
        "analysis.residue_selection.build_residue_catalog",
        lambda _topology: expected._frozen_residue_request.catalog,
    )
    decoded = decode_frozen_request(disk)
    # Independently construct expected values; never reuse pre-freeze objects.
    _assert_typed_equal(decoded["inputs"], expected._inputs)
    expected_residue = replace(
        expected._frozen_residue_request, active_vmd_pid=None,
        active_vmd_mode=None, active_vmd_signature=None,
        active_vmd_manifest=None, active_vmd_topology_fingerprint=None,
    )
    _assert_typed_equal(decoded["residue_request"], expected_residue)
    _assert_typed_equal(decoded["big_thesis_request"], expected._frozen_big_thesis_request)
    controls = {
        "selection": ["rmsd"], "start_ns": 1.5, "end_ns": 4.0 if end_enabled else None,
        "gmx": "gmx-custom", "language": "en", "animation_max_frames": 100,
        "animation_fps": 24, "max_analysis_frames": 500, "analysis_cpu_threads": 3,
        "generate_complex_only": True, "rmsd_reference_mode": "tpr", "multimer_mode": True,
        "aggregate_fingerprint": "multimer-sha256", "big_thesis_only": False,
    }
    assert set(decoded) == set(controls) | {"inputs", "residue_request", "big_thesis_request"}
    for key, value in controls.items():
        _assert_typed_equal(decoded[key], value)
    # Presentation choices are persisted, not scientific-worker kwargs.
    assert disk["request"] == {
        **{("report_language" if key == "language" else key): value for key, value in controls.items()},
        "inputs_snapshot": _analysis_request_json(expected._inputs),
        "residue_request": selected_residue_request_json(expected._frozen_residue_request),
        "big_thesis_request": _analysis_request_json(expected._frozen_big_thesis_request),
        "selected_flags": ["rmsd", "trajectory_animation"], "end_enabled": end_enabled,
        "sampling_mode": "balanced", "animation_enabled": True,
    }
    # A brand-new page has different controls and no original input objects.
    # Its startup consumes detached prepared data and checks disk identity.
    fresh = make_analysis_page(monkeypatch)
    fresh.start_ns.setValue(99.0)
    fresh.use_end.setChecked(not end_enabled)
    fresh.animation_fps.setValue(7)
    fresh.analysis_cpu_threads.setValue(1)
    fresh._inputs = None
    from app.gui.analysis_resume_worker import PreparedSingleAnalysis, decode_verified_execution_request
    fresh._frozen_single_request = disk
    fresh._prepared_single_execution = PreparedSingleAnalysis(disk, decode_verified_execution_request(disk, {}))
    fresh._analysis_output_lease = acquire_output_lease(output, disk["request_digest"])
    fresh._output_dir = output
    fresh._begin_analysis_log_run(output)
    fresh._analysis_log_run.owned_lease = fresh._analysis_output_lease
    fresh._prepare_analysis_session_log(output, ["rmsd"], append=True)
    transition_resume_state(output, "preparing_environment", request_digest=disk["request_digest"], lease=fresh._analysis_output_lease)
    captured = []

    def capture_worker(*args, **kwargs):
        captured.append((args, kwargs))
        return _ScientificProbe(lambda: None)

    monkeypatch.setattr(gui, "StandaloneAnalysisWorker", capture_worker)
    unexpected_dialogs = []
    monkeypatch.setattr(gui.QMessageBox, "critical", lambda *args: unexpected_dialogs.append(args[-1]))
    try:
        fresh._start_frozen_single_analysis()
        assert not unexpected_dialogs, unexpected_dialogs
        _wait_until(keep_qapplication_alive, lambda: fresh._thread is None)
        assert len(captured) == 1
        args, kwargs = captured[0]
        _assert_typed_equal(args, (
            decoded["inputs"], output, decoded["selection"], 1.5,
            4.0 if end_enabled else None, "gmx-custom", "en", 100, 24, 500, 3, True,
        ))
        _assert_typed_equal(kwargs, {key: decoded[key] for key in (
            "rmsd_reference_mode", "residue_request", "big_thesis_request",
            "big_thesis_only", "multimer_mode", "aggregate_fingerprint",
        )})
    finally:
        fresh.deleteLater()


def _wait_until(application, predicate):
    deadline = time.monotonic() + 10
    while not predicate() and time.monotonic() < deadline:
        application.processEvents()
        time.sleep(0.005)
    assert predicate(), "Qt handoff did not complete"


class _ScientificProbe(QObject):
    started = Signal()
    progress = Signal(str, float)
    timing = Signal(object)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, on_run):
        super().__init__()
        self.on_run = on_run

    @Slot()
    def run(self):
        self.on_run()
        self.cancelled.emit("test scientific worker stopped")


@pytest.mark.parametrize("environment_ready", [False, True])
def test_real_page_freezes_before_environment_and_scientific_start(
    tmp_path, monkeypatch, keep_qapplication_alive, environment_ready,
):
    from analysis import standalone
    from app.gui import main_window as gui

    # This handoff fixture supplies small identity sentinels, not an XTC stream.
    monkeypatch.setattr(standalone, "choose_analysis_sampling",
                        lambda *a, **k: {"selected_interval_frames": 100})
    page = make_analysis_page(monkeypatch)
    source = _page(tmp_path)
    page._inputs = source._inputs
    page.output.setText(str(tmp_path / "analysis"))
    from workflow.task_readiness import file_stamp

    runtime = tmp_path / "runtime"
    install = runtime / "install"
    install.mkdir(parents=True)
    tool = tmp_path / "gmx"
    tool.write_text("fixture")
    interpreter = runtime / ("python.exe" if gui.os.name == "nt" else "bin/python")
    interpreter.parent.mkdir(parents=True, exist_ok=True)
    interpreter.write_text("fixture")
    payload = {"gromacs_command": str(tool), "environment_prefix": str(runtime), "core_ready": True}
    (install / "installation.json").write_text(json.dumps(payload))
    record = install / "analysis-environment.json"
    record.write_text(json.dumps(payload))
    monkeypatch.setattr(gui, "RUNTIME_PREFIX", runtime)
    page._analysis_env_ready = True
    page._analysis_env_verified_identity = page._analysis_environment_identity()
    page._analysis_environment_record_stamp = file_stamp(record)
    if not environment_ready:
        initialize = page._initialize_single_freeze

        def expire_after_admission(*args):
            page._analysis_env_ready = False
            initialize(*args)

        monkeypatch.setattr(page, "_initialize_single_freeze", expire_after_admission)
    monkeypatch.setattr(page, "_selected_flags", lambda: ["rmsd"])
    monkeypatch.setattr(page, "_selected_residue_workflow_request", lambda *a, **k: None)
    events, errors = [], []
    output = tmp_path / "analysis"

    def observe(label, state):
        # Evidence is read from disk at the actual production callback.
        try:
            request = read_frozen_request(output)
            persisted = json.loads((output / "state.json").read_text())
            assert persisted["state"] == state
            assert persisted["request_digest"] == request["request_digest"]
            assert page._analysis_output_lease is not None
            events.append(label)
        except Exception as exc:
            errors.append(exc)

    def environment(**kwargs):
        observe("environment", "preparing_environment")
        assert kwargs == {"repair": False, "resume_analysis": True}
        # Only the external environment process is replaced; its completion
        # handler queues the real frozen scientific handoff.
        page._analysis_env_process = SimpleNamespace(deleteLater=lambda: None)
        page._run_after_env_repair = True
        monkeypatch.setattr(page, "_read_analysis_environment_output", lambda: None)
        page._analysis_env_request_identity = page._analysis_environment_identity()
        record.write_text(json.dumps(payload))
        page._analysis_environment_finished(0, False)

    monkeypatch.setattr(page, "_start_analysis_environment_process", environment)
    monkeypatch.setattr(gui, "StandaloneAnalysisWorker", lambda *a, **k: _ScientificProbe(
        lambda: observe("scientific", "running"),
    ))
    try:
        page._run()  # Real QThread and real freeze worker; no fake-thread fallback.
        _wait_until(keep_qapplication_alive, lambda: "scientific" in events or errors)
        _wait_until(keep_qapplication_alive, lambda: page._thread is None and page._analysis_resume_io_thread is None)
        assert not errors
        assert events == (["scientific"] if environment_ready else ["environment", "scientific"])
        assert json.loads((output / "state.json").read_text())["state"] == "cancelled"
    finally:
        page.deleteLater()


@pytest.mark.parametrize("outcome,backlog,log_fault", [
    ("trusted", False, None), ("tampered", False, None),
    ("missing", False, None), ("failed", False, None),
    ("cancelled", False, None), ("trusted", True, None),
    ("trusted", False, "reader"), ("failed", False, "reader"),
    ("cancelled", False, "reader"),
    ("trusted", False, "derived"), ("failed", False, "derived"),
    ("cancelled", False, "derived"),
])
def test_terminal_gui_handlers_persist_before_owner_release(
    tmp_path, monkeypatch, keep_qapplication_alive, outcome, backlog, log_fault,
):
    from analysis import legacy_result_adapter
    from analysis.resume import AnalysisOutputLease
    from app.gui import main_window as gui

    summary = _run(tmp_path, monkeypatch, selection=["rmsf"])
    output = tmp_path / "out"
    page = make_analysis_page(monkeypatch)
    source = _page(tmp_path)
    source._inputs = _project(tmp_path)[0]
    source._selected_flags = lambda: ["rmsf"]
    source._frozen_selection = ("rmsf",)
    source._resolved_analysis_output_dir = lambda: output
    lease = acquire_output_lease(output, None)
    worker = AnalysisResumeIOWorker("freeze", build_single_analysis_request(source), output, lease=lease)
    worker.run()
    request = read_frozen_request(output)
    page._frozen_single_request = request
    page._analysis_output_lease = lease
    page._output_dir = output
    if backlog or log_fault:
        page._begin_analysis_log_run(output)
        page._analysis_log_run.owned_lease = lease
        page._prepare_analysis_session_log(output, ["rmsf"])
        from test_analysis_command_log_v0634 import record_bytes
        command_log = output / "logs" / "commands.log"
        historical_commands = command_log.read_bytes() if command_log.exists() else b""
        new_commands = b"".join(record_bytes(command=["gmx", str(i)]) for i in range(80 if backlog else 1))
        with command_log.open("ab") as handle:
            handle.write(new_commands)
        assert command_log.read_bytes() == historical_commands + new_commands
    for target in ("preparing_environment", "running"):
        transition_resume_state(output, target, request_digest=request["request_digest"], lease=lease)
    expected = "completed" if outcome == "trusted" else ("cancelled" if outcome == "cancelled" else "failed")
    events = []
    original_load = legacy_result_adapter.load_snapshot_or_legacy

    def checked_load(root, *args, **kwargs):
        assert json.loads((output / "state.json").read_text())["state"] == "running"
        result = original_load(root, *args, **kwargs)
        events.append("trust:" + result.status.value)
        return result

    from app.gui import analysis_completion_validation
    monkeypatch.setattr(analysis_completion_validation, "load_snapshot_or_legacy", checked_load)
    monkeypatch.setattr(gui.QMessageBox, "critical", lambda *a: None)
    monkeypatch.setattr(page, "_write_analysis_failure_log", lambda detail: None)
    original_close = AnalysisOutputLease.close

    def checked_close(self):
        assert json.loads((output / "state.json").read_text())["state"] == expected
        events.append("close")
        original_close(self)

    monkeypatch.setattr(AnalysisOutputLease, "close", checked_close)
    fault_calls = []
    original_open = Path.open
    if log_fault:
        command_log = output / "logs" / "commands.log"
        live_log = output / "logs" / "analysis_live.log"

        def fault_open(self, mode="r", *args, **kwargs):
            if (log_fault == "reader" and self == command_log and mode == "rb") or (
                log_fault == "derived" and self == live_log and mode == "a"
            ):
                fault_calls.append((self, mode))
                raise PermissionError("test-owned presentation log fault")
            return original_open(self, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", fault_open)
    if outcome == "tampered":
        (output / "results/analysis_results.json").write_text("{}")
    elif outcome == "missing":
        (output / "manifest/artifact_manifest.json").unlink()
    try:
        if outcome == "failed":
            page._on_failed("scientific failure")
        elif outcome == "cancelled":
            page._on_analysis_cancelled("safe stop")
            page._on_failed("late failure cannot overwrite cancellation")
        else:
            page._on_done(summary)
            _wait_until(keep_qapplication_alive, lambda: read_state_terminal(output, expected))
        persisted = json.loads((output / "state.json").read_text())
        assert persisted["state"] == expected
        if log_fault:
            assert [entry["state"] for entry in persisted["history"]][-2:] == [
                "running", expected,
            ]
        assert page._analysis_output_lease is lease
        owner_path = output / ".analysis_cache/resume/owner.json"
        assert json.loads(owner_path.read_text())["state"] == "running"
        page._analysis_finished()
        if backlog or log_fault == "reader":
            assert page._analysis_output_lease is lease
            assert "close" not in events
            _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        else:
            _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        if backlog:
            live = (output / "logs" / "analysis_live.log").read_text(encoding="utf-8")
            assert live.count(
                "命令完成（退出码 0）"
            ) == 80
            for i in range(80):
                assert live.count(f"命令完成（退出码 0）：gmx {i}\n") == 1
        if log_fault == "reader":
            assert len(fault_calls) == 3
            assert "无法完整展示" in page.log.toPlainText()
            assert str(command_log) in page.log.toPlainText()
        elif log_fault == "derived":
            assert fault_calls
            assert "实时日志写入失败" in page.analysis_log_path_label.text()
            assert "gmx 0" in page.log.toPlainText()
        assert events[-1] == "close"
        assert events.count("close") == 1
        if outcome in {"trusted", "tampered"}:
            assert events[0] == ("trust:SUCCESS" if outcome == "trusted" else "trust:INVALID")
        owner = json.loads(owner_path.read_text())
        assert owner["state"] == "released"
        assert page._analysis_output_lease is None
        if backlog or log_fault:
            # Inspect preserved bytes outside the presentation-only injected fault.
            with original_open(command_log, "rb") as handle:
                assert handle.read() == historical_commands + new_commands
    finally:
        page.deleteLater()


def read_state_terminal(output, expected):
    return json.loads((output / "state.json").read_text())["state"] == expected


def test_checkpoint_reuse_regenerates_downstream_via_standalone_pipeline(tmp_path, monkeypatch):
    from analysis import standalone as sa
    from analysis.legacy_result_adapter import load_snapshot_or_legacy

    _patch_coordinator(monkeypatch)
    inputs, *_ = _project(tmp_path)
    output = tmp_path / "out"

    class NumericalRunner(CommandRunner):
        """Replace only executable argv; retain real checkpoint/launch machinery."""
        def run(self, command, **kwargs):
            paths = [str(Path(path)) for path in kwargs.get("expected_outputs", ())]
            script = (
                "from pathlib import Path; import sys; "
                "[(p.parent.mkdir(parents=True, exist_ok=True), "
                "p.write_text('@ xaxis label \"Time (ps)\"\\n0 0.1\\n10 0.2\\n20 0.3\\n' "
                "if p.suffix == '.xvg' else 'generated')) for p in map(Path, sys.argv[1:])]"
            )
            return super().run([sys.executable, "-c", script, *paths], **kwargs)

    first = NumericalRunner(output / "logs", resume=True)
    summary = sa.run_standalone_analysis(inputs, output, ["rmsf"], runner=first, max_analysis_frames=0)
    assert first.external_command_launches > 0
    numerical = {Path(path): Path(path).read_bytes() for path in summary["produced"] if str(path).endswith(".xvg")}
    assert numerical
    previous = load_snapshot_or_legacy(output)
    assert previous.status.value == 'SUCCESS'
    artifacts = [Path(summary["plots"][0]), Path(summary["csv_files"][0]), Path(summary["report"]["html"])]
    assert [path.suffix for path in artifacts] == [".png", ".csv", ".html"]
    derived_bytes = {path: path.read_bytes() for path in artifacts[:2]}
    for path in artifacts:
        path.unlink()
    admission = sa._enter_standalone_report_rebuild
    observed = []
    def enter(transaction):
        # Derived plot/CSV files are unregistered in this fixture. Check exact
        # regeneration before entry; production verifies all registered records.
        for path, content in derived_bytes.items():
            assert content and path.read_bytes() == content
        assert not artifacts[2].exists()
        observed.append(transaction)
        return admission(transaction)
    monkeypatch.setattr(sa, '_enter_standalone_report_rebuild', enter)
    second = NumericalRunner(output / "logs", resume=True)
    resumed = sa.run_standalone_analysis(inputs, output, ["rmsf"], runner=second, max_analysis_frames=0)
    assert resumed["cache_hit"] is False
    assert second.external_command_launches == 0
    assert second.command_checkpoint_hits == first.external_command_launches
    records = [json.loads(line) for line in first.command_log.read_text(encoding="utf-8").splitlines()]
    for path in numerical:
        commands = [record for record in records if str(path) in record["command"]]
        assert len(commands) == 2
        assert [record["resumed"] for record in commands] == [False, True]
    assert all(path.read_bytes() == content for path, content in numerical.items())
    assert all(path.is_file() and path.stat().st_size for path in artifacts)
    assert len(observed) == 1
    loaded = load_snapshot_or_legacy(output)
    assert loaded.status.value == 'SUCCESS'
    assert loaded.snapshot.run_id == previous.snapshot.run_id
    assert loaded.snapshot.execution_id != previous.snapshot.execution_id
    assert resumed['trust_snapshot']['result_set_digest'] == loaded.snapshot.result_set_digest
    assert [(item.key, item.status) for item in loaded.snapshot.results] == [
        (item.key, item.status) for item in previous.snapshot.results]
    # No test writes occur after deletion: CSV is real export, PNG/report are
    # existing injected renderers invoked by the production coordinator.
