"""Worker integration uses real publications; only scientific commands are synthetic."""

import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Slot

from analysis.legacy_result_adapter import load_snapshot_or_legacy


class _RelayDeliveryDeadline(QObject):
    def __init__(self, timer):
        super().__init__(timer)
        self.timer = timer

    @Slot(object)
    def on_finished(self, _summary):
        self.timer.start(3000)

    @Slot(str)
    def on_message(self, _message):
        self.timer.start(3000)


def test_relay_delivery_deadline_arms_before_terminal_receiver(keep_qapplication_alive):
    from PySide6.QtCore import QTimer, Signal

    class Emitter(QObject):
        finished = Signal(object)
        failed = Signal(str)
        cancelled = Signal(str)

    emitter, timer = Emitter(), QTimer()
    timer.setSingleShot(True)
    deadline = _RelayDeliveryDeadline(timer)
    observed = []
    for signal, arm, payload in ((emitter.finished, deadline.on_finished, {}),
                                 (emitter.failed, deadline.on_message, "failed"),
                                 (emitter.cancelled, deadline.on_message, "cancelled")):
        signal.connect(arm)
        signal.connect(lambda _payload: observed.append(timer.isActive()))
        assert not timer.isActive()
        signal.emit(payload)
        assert timer.interval() == 3000
        assert observed[-1] is True
        timer.stop()


def _run_bounded_child(command, directory, *, env=None, deadline=60, ready_path=None):
    directory.mkdir(parents=True, exist_ok=True)
    stdout_path, stderr_path = directory / "stdout.log", directory / "stderr.log"
    with stdout_path.open("w", encoding="utf-8") as stdout, stderr_path.open("w", encoding="utf-8") as stderr:
        child = subprocess.Popen(command, stdout=stdout, stderr=stderr, env=env)
        try:
            if ready_path is not None:
                ready_deadline = time.monotonic() + 5
                while not ready_path.exists() and child.poll() is None:
                    if time.monotonic() >= ready_deadline:
                        raise subprocess.TimeoutExpired(command, 5)
                    time.sleep(0.01)
            return child.wait(timeout=deadline)
        except subprocess.TimeoutExpired as exc:
            # Only this explicitly owned child is killed, at its deadline.
            child.kill()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                raise AssertionError(f"child deadline exceeded; exit not observed; stdout={stdout_path}; stderr={stderr_path}") from exc
            raise AssertionError(
                f"child deadline exceeded ({exc.timeout}s); exit={child.returncode}; "
                f"stdout={stdout_path}; stderr={stderr_path}"
            ) from exc


def _cleanup_relay_thread(root, worker_thread, lifetime, app, *, timed_out):
    from workflow.control import request_stop

    stop_errors = []

    def request_analysis_stop():
        try:
            request_stop(root, scope="analysis", reason="Relay test deadline exceeded")
        except Exception as exc:
            # A stop-file write failure must not replace the original timeout.
            stop_errors.append(repr(exc))

    if timed_out:
        request_analysis_stop()
    worker_thread.quit()
    stopped = worker_thread.wait(3000)
    if stopped:
        lifetime["page"].deleteLater()
    else:
        if not timed_out:
            request_analysis_stop()
        # The child keeps every Qt object alive until finished. Its parent has
        # a separate process deadline for an uninterruptible publication.
        retained = getattr(app, "_combined_relay_lifetimes", None)
        if retained is None:
            retained = app._combined_relay_lifetimes = []
        retained.append(lifetime)

        def release():
            if lifetime in retained:
                lifetime["page"].deleteLater()
                retained.remove(lifetime)

        worker_thread.finished.connect(release)
        if worker_thread.isFinished():
            release()
    app.processEvents()
    return stopped, stop_errors


def _drain_retained_relay(worker_thread, app):
    from PySide6.QtCore import QEventLoop, QTimer

    # This runs only in the isolated child. The parent's 60 s deadline ends
    # the child before this finite retention timer can expire with live work.
    loop, timer = QEventLoop(), QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    worker_thread.finished.connect(loop.quit)
    timer.start(60000)
    if worker_thread.isRunning():
        loop.exec()
    timer.stop()
    app.processEvents()


@pytest.mark.parametrize("timed_out", [False, True])
def test_failed_relay_wait_requests_stop_and_retains_lifetime(tmp_path, keep_qapplication_alive, timed_out):
    from PySide6.QtCore import QObject, Signal
    from workflow.control import stop_request_path, stop_requested

    class ThreadDouble(QObject):
        finished = Signal()

        def quit(self):
            calls.append("quit")

        def wait(self, milliseconds):
            calls.append(("wait", milliseconds))
            return False

        def isFinished(self):
            return False

    calls, page = [], Mock()
    thread = ThreadDouble()
    lifetime = {"thread": thread, "worker": object(), "page": page, "relay": object()}
    stopped, errors = _cleanup_relay_thread(
        tmp_path, thread, lifetime, keep_qapplication_alive, timed_out=timed_out,
    )
    assert not stopped and not errors
    assert calls == ["quit", ("wait", 3000)]
    assert stop_requested(stop_request_path(tmp_path, "analysis"))
    assert lifetime in keep_qapplication_alive._combined_relay_lifetimes
    page.deleteLater.assert_not_called()
    thread.finished.emit()
    keep_qapplication_alive.processEvents()
    assert lifetime not in keep_qapplication_alive._combined_relay_lifetimes
    page.deleteLater.assert_called_once_with()


def test_bounded_relay_child_deadline_preserves_output(tmp_path):
    ready = tmp_path / "ready"
    command = [sys.executable, "-c", (
        "import pathlib, sys, time; print('ready', flush=True); "
        "print('probe stderr', file=sys.stderr, flush=True); "
        "pathlib.Path(sys.argv[1]).touch(); time.sleep(30)"
    ), str(ready)]
    with pytest.raises(AssertionError, match="child deadline exceeded.*exit="):
        _run_bounded_child(command, tmp_path, deadline=0.1, ready_path=ready)
    assert ready.is_file()
    assert "ready" in (tmp_path / "stdout.log").read_text(encoding="utf-8")
    assert "probe stderr" in (tmp_path / "stderr.log").read_text(encoding="utf-8")


def make_worker(root, monkeypatch, *, residue=False, big=False, standard=True, request_root=None):
    from app.gui.main_window import StandaloneAnalysisWorker
    from analysis import standalone as sa

    monkeypatch.setattr(sa, "estimate_analysis_command_count", lambda *a, **k: 1)
    monkeypatch.setattr(sa, "estimate_analysis_operation_plan", lambda *a, **k: [])
    return StandaloneAnalysisWorker(
        SimpleNamespace(), root, ["rmsf"] if standard else [], 0.0, None,
        "gmx", "zh", 180, 20, 0, 1, False,
        residue_request=SimpleNamespace(output_dir=request_root or root, multimer_mode=False) if residue else None,
        big_thesis_request=SimpleNamespace(output_dir=request_root or root) if big else None,
        big_thesis_only=bool(big and not standard and not residue),
    )


def run_worker(root, monkeypatch, **kwargs):
    worker = make_worker(root, monkeypatch, **kwargs)
    done, failed, cancelled = [], [], []
    worker.finished.connect(done.append)
    worker.failed.connect(failed.append)
    worker.cancelled.connect(cancelled.append)
    worker.run()
    return done, failed, cancelled


def test_committed_worker_result_passes_real_single_completion_gate(
    tmp_path, monkeypatch, keep_qapplication_alive,
):
    from app.gui import main_window
    from analysis.publication_transaction import read_publication_marker
    from combined_publication_helpers import publication_case

    root, summary = publication_case(tmp_path, monkeypatch)
    frozen = load_snapshot_or_legacy(root).snapshot
    monkeypatch.setattr("analysis.standalone.run_standalone_analysis", lambda *a, **k: deepcopy(summary))
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow",
                        lambda *a, **k: {"status": "complete", "plot_paths": [], "warnings": []})
    done, failed, cancelled = run_worker(root, monkeypatch, residue=True)
    assert len(done) == 1 and not failed and not cancelled
    assert read_publication_marker(root)["phase"] == "committed"
    assert load_snapshot_or_legacy(root).snapshot == frozen

    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda *_args: None)
    from selected_residue_v0601_helpers import make_analysis_page
    from test_analysis_persistent_resume_v0627 import _page, _project, _wait_until
    from analysis.resume import acquire_output_lease, read_frozen_request, transition_resume_state
    from app.gui.analysis_resume_worker import AnalysisResumeIOWorker
    page = make_analysis_page(monkeypatch)
    terminal, errors = [], []
    source = _page(tmp_path)
    source._inputs = _project(tmp_path)[0]
    source._selected_flags = lambda: ["rmsf"]
    source._frozen_selection = ("rmsf",)
    source._resolved_analysis_output_dir = lambda: root
    lease = acquire_output_lease(root, None)
    freeze = AnalysisResumeIOWorker("freeze", main_window.build_single_analysis_request(source), root, lease=lease)
    freeze.failed.connect(errors.append)
    freeze.run()
    assert not errors
    page._frozen_single_request = request = read_frozen_request(root)
    page._analysis_output_lease = lease
    page._output_dir = root
    page._begin_analysis_log_run(root)
    page._analysis_log_run.owned_lease = lease
    for state in ("preparing_environment", "running"):
        transition_resume_state(root, state, request_digest=request["request_digest"], lease=lease)
    persist = page._single_state_terminal
    def terminal_state(state):
        persist(state)
        terminal.append(state)
    monkeypatch.setattr(page, "_single_state_terminal", terminal_state)
    monkeypatch.setattr(main_window.QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    try:
        page._on_done(done[0])
        _wait_until(keep_qapplication_alive, lambda: bool(terminal or errors))
        _wait_until(keep_qapplication_alive, lambda: page._completion_validation_job is None)
        assert terminal == ["completed"]
        assert not errors
        assert json.loads((root / "state.json").read_text())["state"] == "completed"
        assert load_snapshot_or_legacy(root).snapshot == frozen
    finally:
        page._analysis_finished()
        _wait_until(keep_qapplication_alive, lambda: page._analysis_output_lease is None)
        page.deleteLater()
        keep_qapplication_alive.processEvents()


@pytest.mark.parametrize("publish_fails", [False, True])
def test_real_worker_batch_relay_observes_committed_publication_and_frozen_identity(
    tmp_path, monkeypatch, keep_qapplication_alive, publish_fails, request,
):
    child_flag = "AUTOGMX_COMBINED_RELAY_CHILD"
    if os.environ.get(child_flag) != request.node.nodeid:
        child_root = tmp_path / "relay-child"
        env = dict(os.environ, **{child_flag: request.node.nodeid})
        for name, relative in {
            "TEMP": "tmp", "TMP": "tmp", "MPLCONFIGDIR": "cache/matplotlib",
            "PYTHONPYCACHEPREFIX": "cache/python", "NUMBA_CACHE_DIR": "cache/numba",
            "XDG_CACHE_HOME": "cache",
        }.items():
            path = child_root / relative
            path.mkdir(parents=True, exist_ok=True)
            env[name] = str(path)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        command = [sys.executable, "-m", "pytest", request.node.nodeid, "-q",
                   "--basetemp", str(child_root / "basetemp"),
                   "--junitxml", str(child_root / "results.xml"),
                   "-o", f"cache_dir={child_root / 'cache'}",
                   "--log-file", str(child_root / "pytest.log")]
        code = _run_bounded_child(command, child_root, env=env)
        stdout = (child_root / "stdout.log").read_text(encoding="utf-8", errors="replace")
        stderr = (child_root / "stderr.log").read_text(encoding="utf-8", errors="replace")
        assert code == 0, f"relay child exit={code}; artifacts={child_root}\n{stdout}\n{stderr}"
        assert (child_root / "results.xml").is_file(), f"relay child produced no JUnit: {child_root}"
        suite = ET.parse(child_root / "results.xml").getroot().find("testsuite")
        assert suite is not None
        assert {key: suite.get(key) for key in ("tests", "failures", "errors", "skipped")} == {
            "tests": "1", "failures": "0", "errors": "0", "skipped": "0",
        }
        return

    from PySide6.QtCore import QEventLoop, QThread, QTimer
    from app.gui import main_window
    from analysis import combined_publication as cp
    from analysis.publication_transaction import read_publication_marker
    from combined_publication_helpers import publication_case

    # Prepare reports before starting the bounded Qt delivery/cleanup loop.
    # The worker performs a real residue-summary publication without rendering.
    root, summary = publication_case(tmp_path, monkeypatch)
    frozen = load_snapshot_or_legacy(root).snapshot
    monkeypatch.setattr("analysis.standalone.run_standalone_analysis", lambda *a, **k: deepcopy(summary))
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow",
                        lambda *a, **k: {"status": "complete", "plot_paths": [], "warnings": []})
    if publish_fails:
        monkeypatch.setattr(cp, "publish_combined_analysis", Mock(side_effect=OSError("batch publish failure")))
    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda *_args: None)
    page = main_window.AnalysisPage()
    generation, dataset_id = 23, "combined-publication"
    page._batch_active = True
    page._batch_generation = generation
    page._active_batch_terminal = False
    page._active_batch_job = SimpleNamespace(dataset=SimpleNamespace(dataset_id=dataset_id))
    assert not page._accept_batch_terminal(generation - 1, dataset_id)
    assert not page._accept_batch_terminal(generation, "other-dataset")
    assert page._accept_batch_terminal(generation, dataset_id)

    event_loop = QEventLoop()
    observed, terminals = {}, []

    def receive(payload, received_generation, received_dataset, signal):
        loaded = load_snapshot_or_legacy(root)
        observed.update(thread=QThread.currentThread(), generation=received_generation,
                        dataset_id=received_dataset, publication_status=loaded.status.value,
                        marker_phase=read_publication_marker(root)["phase"], snapshot=loaded.snapshot,
                        deadline_active=timeout.isActive())
        terminals.append((signal, payload))
        event_loop.quit()

    monkeypatch.setattr(page, "_on_batch_item_done",
                        lambda summary, generation, dataset_id: receive(summary, generation, dataset_id, "done"))
    monkeypatch.setattr(page, "_on_batch_item_failed",
                        lambda message, generation, dataset_id: receive(message, generation, dataset_id, "failed"))
    monkeypatch.setattr(page, "_on_batch_item_cancelled",
                        lambda message, generation, dataset_id: receive(message, generation, dataset_id, "cancelled"))
    relay = main_window.BatchTerminalRelay(page, generation, dataset_id)
    worker = make_worker(root, monkeypatch, residue=True)
    worker_thread = QThread()
    worker.moveToThread(worker_thread)
    worker_thread.started.connect(worker.run)
    worker_thread.finished.connect(worker.deleteLater)
    timeout = QTimer()
    timeout.setSingleShot(True)
    deadline = _RelayDeliveryDeadline(timeout)
    for signal, arm, slot in ((worker.finished, deadline.on_finished, relay.on_finished),
                              (worker.failed, deadline.on_message, relay.on_failed),
                              (worker.cancelled, deadline.on_message, relay.on_cancelled)):
        signal.connect(arm)
        signal.connect(slot)
        signal.connect(worker_thread.quit)
    timed_out = []

    def delivery_timeout():
        timed_out.append(True)
        event_loop.quit()

    timeout.timeout.connect(delivery_timeout)
    try:
        assert not timeout.isActive()
        worker_thread.start()
        event_loop.exec()
    finally:
        timeout.stop()
        lifetime = {"thread": worker_thread, "worker": worker, "page": page, "relay": relay}
        stopped, stop_errors = _cleanup_relay_thread(
            root, worker_thread, lifetime, keep_qapplication_alive, timed_out=bool(timed_out),
        )
        if not stopped:
            _drain_retained_relay(worker_thread, keep_qapplication_alive)
    assert not timed_out, f"relay delivery timed out after 3000 ms; stop errors={stop_errors}"
    assert stopped, f"worker QThread did not stop within 3000 ms; stop errors={stop_errors}"
    assert len(terminals) == 1, "expected exactly one relayed terminal signal"
    assert terminals[0][0] == ("failed" if publish_fails else "done")
    if publish_fails:
        assert "batch publish failure" in terminals[0][1]
    else:
        assert terminals[0][1] == json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    assert observed["thread"] == keep_qapplication_alive.thread()
    assert observed["thread"] != worker_thread
    assert observed["deadline_active"] is True
    assert observed["generation"] == generation and observed["dataset_id"] == dataset_id
    assert observed["publication_status"] == "SUCCESS"
    assert observed["marker_phase"] == "committed"
    assert observed["snapshot"] == frozen


@pytest.mark.parametrize("residue,big", [(True, False), (False, True), (True, True)])
def test_worker_optional_stages_leave_valid_publication(tmp_path, monkeypatch, residue, big):
    from analysis import standalone as sa, residue_workflow, big_thesis_plotting
    from combined_publication_helpers import publication_case

    root, summary = publication_case(tmp_path, monkeypatch)
    frozen = load_snapshot_or_legacy(root).snapshot
    monkeypatch.setattr(sa, "run_standalone_analysis", lambda *a, **k: deepcopy(summary))
    monkeypatch.setattr(residue_workflow, "run_selected_residue_workflow",
                        lambda *a, **k: {"status": "complete", "plot_paths": [], "csv_files": [], "warnings": []})
    monkeypatch.setattr(big_thesis_plotting, "run_big_thesis_plots",
                        lambda *a, **k: {"status": "complete", "plot_paths": [], "warnings": []})
    done, failed, cancelled = run_worker(root, monkeypatch, residue=residue, big=big)
    assert not failed and not cancelled and len(done) == 1
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
    assert load_snapshot_or_legacy(root).snapshot == frozen


@pytest.mark.parametrize("stage", ["selected_residues", "big_thesis_plots"])
def test_optional_summary_add_repeat_remove_uses_committed_summary(tmp_path, monkeypatch, stage):
    from analysis import combined_publication as cp, standalone as sa
    from combined_publication_helpers import publication_case

    root, current = publication_case(tmp_path, monkeypatch)
    original = deepcopy(current)
    frozen = load_snapshot_or_legacy(root).snapshot
    renders = []
    real_render = cp.generate_scientific_report

    def render(*args, **kwargs):
        renders.append(kwargs["result_snapshot"])
        return real_render(*args, **kwargs)

    monkeypatch.setattr(cp, "generate_scientific_report", render)
    monkeypatch.setattr(sa, "run_standalone_analysis", lambda *a, **k: deepcopy(current))
    optional = {"status": "complete", "plot_paths": ["optional.png"],
                "csv_files": ["optional.csv"], "warnings": ["optional warning"]}
    target = ("analysis.residue_workflow.run_selected_residue_workflow" if stage == "selected_residues"
              else "analysis.big_thesis_plotting.run_big_thesis_plots")
    monkeypatch.setattr(target, lambda *a, **k: deepcopy(optional))
    for requested in (True, True, False):
        done, failed, cancelled = run_worker(
            root, monkeypatch, residue=requested and stage == "selected_residues",
            big=requested and stage == "big_thesis_plots",
        )
        assert not failed and not cancelled and len(done) == 1
        current = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
        assert current == done[0]
        loaded = load_snapshot_or_legacy(root)
        assert loaded.status.value == "SUCCESS" and loaded.snapshot == frozen
        assert (stage in current) is requested
        assert current["plots"].count("optional.png") == int(requested)
        assert current["warnings"].count("optional warning") == int(requested)
    assert current["plots"] == original["plots"]
    assert current["warnings"] == original["warnings"]
    assert renders == ([frozen] * 3 if stage == "big_thesis_plots" else [])


def test_unchanged_standard_does_not_capture_or_publish(tmp_path, monkeypatch):
    from analysis import combined_publication as cp, standalone as sa
    from combined_publication_helpers import publication_case

    root, summary = publication_case(tmp_path, monkeypatch)
    before = (root / "manifest/artifact_manifest.json").read_bytes()
    monkeypatch.setattr(sa, "run_standalone_analysis", lambda *a, **k: deepcopy(summary))
    monkeypatch.setattr(cp, "capture_combined_publication", Mock(side_effect=AssertionError("must not capture")))
    monkeypatch.setattr(cp, "publish_combined_analysis", Mock(side_effect=AssertionError("must not publish")))
    done, failed, cancelled = run_worker(root, monkeypatch)
    assert len(done) == 1 and not failed and not cancelled
    assert (root / "manifest/artifact_manifest.json").read_bytes() == before


@pytest.mark.parametrize("partial", [False, True])
def test_optional_only_rejects_trusted_or_partial_root_before_runners(tmp_path, monkeypatch, partial):
    from combined_publication_helpers import publication_case

    root, _ = publication_case(tmp_path, monkeypatch)
    if partial:
        (root / "manifest/artifact_manifest.json").unlink()
    manifest_path = root / "manifest/run_manifest.json"
    before = manifest_path.read_bytes()
    optional_runner = Mock(side_effect=AssertionError("must not run"))
    big_runner = Mock(side_effect=AssertionError("must not run"))
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow", optional_runner)
    monkeypatch.setattr("analysis.big_thesis_plotting.run_big_thesis_plots", big_runner)
    done, failed, cancelled = run_worker(root, monkeypatch, residue=True, big=True, standard=False)
    assert failed and not done and not cancelled
    assert "独立输出目录或运行标准分析" in failed[0]
    optional_runner.assert_not_called()
    big_runner.assert_not_called()
    assert manifest_path.read_bytes() == before


def test_standard_missing_manifest_never_falls_back_to_legacy(tmp_path, monkeypatch):
    monkeypatch.setattr("analysis.standalone.run_standalone_analysis", lambda *a, **k: {})
    optional = Mock(side_effect=AssertionError("must not run"))
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow", optional)
    done, failed, cancelled = run_worker(tmp_path, monkeypatch, residue=True)
    assert failed and not done and not cancelled
    optional.assert_not_called()
    assert not (tmp_path / "analysis_summary.json").exists()


@pytest.mark.parametrize("residue,big", [(True, False), (False, True), (True, True)])
def test_legacy_optional_only_keeps_unverified_identity(tmp_path, monkeypatch, residue, big):
    optional = {"status": "complete", "plot_paths": [], "csv_files": [], "warnings": ["legacy warning"]}
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow", lambda *a, **k: optional)
    monkeypatch.setattr("analysis.big_thesis_plotting.run_big_thesis_plots", lambda *a, **k: optional)
    done, failed, cancelled = run_worker(tmp_path, monkeypatch, residue=residue, big=big, standard=False)
    assert len(done) == 1 and not failed and not cancelled
    assert load_snapshot_or_legacy(tmp_path).status.value == "LEGACY_UNVERIFIED"
    assert "legacy warning" in done[0]["warnings"]
    assert Path(done[0]["summary_json"]).is_file()
    assert not (tmp_path / "manifest/artifact_manifest.json").exists()
    assert "trust_snapshot" not in done[0]


def test_preflight_protects_numerical_source_and_all_control_paths(tmp_path, monkeypatch):
    from analysis import combined_publication as cp
    from analysis.artifact_manifest import PUBLICATION_CONTROL_PATHS, FINAL_REPORT_CONTROL_PATHS
    from analysis.publication_transaction import DEFAULT_CONTROL_PATHS, MARKER_PATH, OWNER_PATH
    from combined_publication_helpers import publication_case

    root, _ = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    record = next(r for r in baseline.manifest.artifacts if r.analysis_id != "publication_control")
    artifact = root / record.relative_path
    before = artifact.read_bytes()
    manifest_before = (root / "manifest/artifact_manifest.json").read_bytes()
    protected = set(DEFAULT_CONTROL_PATHS) | set(PUBLICATION_CONTROL_PATHS.values()) | set(FINAL_REPORT_CONTROL_PATHS.values())
    protected.update((MARKER_PATH, OWNER_PATH, record.relative_path, artifact.parent))
    protected.update(source.relative_path for source in (
        baseline.provenance.input_structure, baseline.provenance.tpr,
        baseline.provenance.source_trajectory, baseline.provenance.analysis_trajectory,
        baseline.provenance.energy, baseline.provenance.user_index,
    ) if source is not None and source.path_scope == "root" and source.relative_path)
    for path in protected:
        with pytest.raises(ValueError):
            cp.preflight_optional_publication(root, has_standard=True, optional_output_roots=[path])
    assert artifact.read_bytes() == before
    assert (root / "manifest/artifact_manifest.json").read_bytes() == manifest_before
    assert cp.preflight_optional_publication(root, has_standard=True, optional_output_roots=[
        "selected_residues", "big_thesis_plots", "vmd_session", ".analysis_cache/vmd_commands",
        "logs", ".autogmx-control/runtime.lock",
    ]) == baseline
    # These real external inputs live outside root; their basenames are not local sources.
    external = [source.logical_path for source in (
        baseline.provenance.input_structure, baseline.provenance.tpr,
        baseline.provenance.source_trajectory,
    ) if source is not None and source.path_scope == "external_input"]
    assert external
    assert cp.preflight_optional_publication(root, has_standard=True,
                                             optional_output_roots=external) == baseline


@pytest.mark.parametrize("target", [".", "..", "../escape", "selected_residues/../escape"])
def test_preflight_rejects_unsafe_targets(tmp_path, target):
    from analysis.combined_publication import preflight_optional_publication

    with pytest.raises(ValueError):
        preflight_optional_publication(tmp_path, has_standard=False, optional_output_roots=[target])


def test_preflight_rejects_external_and_reparse_targets(tmp_path, monkeypatch):
    from analysis.combined_publication import preflight_optional_publication

    with pytest.raises(ValueError):
        preflight_optional_publication(tmp_path, has_standard=False, optional_output_roots=[tmp_path.parent / "outside"])
    real_stat = Path.lstat

    def lstat(path, *args, **kwargs):
        if path == tmp_path / "logs":
            return SimpleNamespace(st_mode=0, st_file_attributes=0x400)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(ValueError, match="reparse"):
        preflight_optional_publication(tmp_path, has_standard=False, optional_output_roots=["logs"])


@pytest.mark.parametrize("fence", ["owner", "pending"])
def test_legacy_preflight_rejects_publication_fences(tmp_path, monkeypatch, fence):
    from analysis.combined_publication import preflight_optional_publication
    from analysis import publication_transaction as pt

    if fence == "owner":
        (tmp_path / "manifest").mkdir()
        (tmp_path / pt.OWNER_PATH).write_bytes(b"owner")
    else:
        monkeypatch.setattr(pt, "read_publication_marker", lambda root: {"phase": "pending"})
    with pytest.raises(ValueError):
        preflight_optional_publication(tmp_path, has_standard=False, optional_output_roots=["selected_residues"])


def test_request_root_mismatch_rejected_before_optional_runner(tmp_path, monkeypatch):
    runner = Mock(side_effect=AssertionError("must not run"))
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow", runner)
    monkeypatch.setattr("analysis.big_thesis_plotting.run_big_thesis_plots", runner)
    done, failed, cancelled = run_worker(tmp_path, monkeypatch, residue=True, big=True,
                                          standard=False, request_root=tmp_path / "other")
    assert failed and not done and not cancelled
    assert "相同的输出目录" in failed[0]
    runner.assert_not_called()


def test_existing_cancel_is_accepted_before_optional_runner(tmp_path, monkeypatch):
    runner = Mock(side_effect=AssertionError("must not run"))
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow", runner)
    monkeypatch.setattr("app.gui.main_window.stop_requested", lambda path: True)
    done, failed, cancelled = run_worker(tmp_path, monkeypatch, residue=True, standard=False)
    assert cancelled and not failed and not done
    runner.assert_not_called()


@pytest.mark.parametrize("request_path", [
    "matching", "mismatch", "traversal", "reparse",
    "mode_missing", "mode_nonbool", "mode_mismatch", "input_missing", "input_changed",
])
def test_preflight_rejection_preserves_existing_traceback_log(tmp_path, monkeypatch, request_path):
    from analysis.failure_diagnostics import write_analysis_traceback
    from analysis.resume import hash_input
    from combined_publication_helpers import publication_case

    root, _ = publication_case(tmp_path, monkeypatch)
    traceback_path = root / "logs/analysis_traceback.log"
    traceback_path.parent.mkdir(exist_ok=True)
    traceback_path.write_bytes(b"preserved diagnostic evidence")
    before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS"
    frozen = loaded.snapshot
    writer = Mock(wraps=write_analysis_traceback)
    runner = Mock(side_effect=AssertionError("must not run"))
    standard = Mock(side_effect=AssertionError("standard must not run"))
    monkeypatch.setattr("analysis.failure_diagnostics.write_analysis_traceback", writer)
    monkeypatch.setattr("analysis.standalone.run_standalone_analysis", standard)
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow", runner)
    monkeypatch.setattr("analysis.big_thesis_plotting.run_big_thesis_plots", runner)
    request_root = root
    expected_error = "独立输出目录或运行标准分析"
    if request_path == "mismatch":
        request_root = root / "other"
        expected_error = "相同的输出目录"
    elif request_path == "traversal":
        request_root = root / ".." / root.name
        expected_error = "相同的输出目录"
    elif request_path == "reparse":
        request_root = root / "reparse"
        expected_error = "reparse point"
        real_lstat = Path.lstat

        def lstat(path, *args, **kwargs):
            if path == request_root:
                return SimpleNamespace(st_mode=0, st_file_attributes=0x400)
            return real_lstat(path, *args, **kwargs)

        monkeypatch.setattr(Path, "lstat", lstat)
    worker = make_worker(
        root, monkeypatch, residue=True, big=True,
        standard=request_path.startswith(("mode_", "input_")), request_root=request_root,
    )
    if request_path.startswith("mode_"):
        expected_error = (
            "普通分析与所选氨基酸分析的多聚体设置不一致；"
            "已停止所有分析阶段，大论文图不会继续。"
        )
        if request_path == "mode_missing":
            del worker.residue_request.multimer_mode
        else:
            worker.residue_request.multimer_mode = 0 if request_path == "mode_nonbool" else True
    elif request_path.startswith("input_"):
        # A separate frozen probe exercises real inspection without changing
        # the valid publication's own provenance inputs or registered bytes.
        probe = tmp_path / "frozen_probe.tpr"
        probe.write_bytes(b"frozen input")
        worker.frozen_input_records = [asdict(hash_input("tpr", probe))]
        if request_path == "input_missing":
            probe.unlink()
            expected_error = "SELECTED_SOURCE_INPUT_MISSING: frozen tpr"
        else:
            probe.write_bytes(b"changed input")
            expected_error = "INPUT_CHANGED_DURING_RUN: frozen tpr"
    done, failed, cancelled = [], [], []
    worker.finished.connect(done.append)
    worker.failed.connect(failed.append)
    worker.cancelled.connect(cancelled.append)
    worker.run()
    assert len(failed) == 1 and not done and not cancelled
    assert expected_error in failed[0]
    if request_path.startswith(("mode_", "input_")):
        assert failed[0] == expected_error
    writer.assert_not_called()
    standard.assert_not_called()
    runner.assert_not_called()
    assert traceback_path.read_bytes() == b"preserved diagnostic evidence"
    assert {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()} == before
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS" and loaded.snapshot == frozen


@pytest.mark.parametrize("stage", ["standard", "residue"])
def test_admitted_execution_failure_retains_real_diagnostic(tmp_path, monkeypatch, stage):
    from analysis.failure_diagnostics import write_analysis_traceback
    from combined_publication_helpers import publication_case

    root, summary = publication_case(tmp_path, monkeypatch)
    frozen = load_snapshot_or_legacy(root).snapshot
    traceback_path = root / "logs/analysis_traceback.log"
    traceback_path.parent.mkdir(exist_ok=True)
    traceback_path.write_bytes(b"previous diagnostic")
    error = OSError(f"admitted {stage} failure")
    standard = Mock(side_effect=error) if stage == "standard" else Mock(return_value=deepcopy(summary))
    residue = Mock(side_effect=error)
    big = Mock(side_effect=AssertionError("big must not run"))
    writer = Mock(wraps=write_analysis_traceback)
    monkeypatch.setattr("analysis.standalone.run_standalone_analysis", standard)
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow", residue)
    monkeypatch.setattr("analysis.big_thesis_plotting.run_big_thesis_plots", big)
    monkeypatch.setattr("analysis.failure_diagnostics.write_analysis_traceback", writer)
    done, failed, cancelled = run_worker(root, monkeypatch, residue=True, big=True)
    assert not done and not cancelled and failed == [str(error)]
    standard.assert_called_once()
    if stage == "standard":
        residue.assert_not_called()
    else:
        residue.assert_called_once()
    big.assert_not_called()
    writer.assert_called_once_with(root, error)
    diagnostic = traceback_path.read_text(encoding="utf-8")
    assert "Traceback (most recent call last)" in diagnostic
    assert f"OSError: admitted {stage} failure" in diagnostic
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS" and loaded.snapshot == frozen


@pytest.mark.parametrize("cancel", [False, True])
def test_worker_publish_failure_or_accepted_cancel_never_finishes(tmp_path, monkeypatch, cancel):
    from analysis import combined_publication as cp
    from combined_publication_helpers import publication_case
    from workflow.errors import WorkflowCancelled

    root, summary = publication_case(tmp_path, monkeypatch)
    before = (root / "manifest/artifact_manifest.json").read_bytes()
    monkeypatch.setattr("analysis.standalone.run_standalone_analysis", lambda *a, **k: deepcopy(summary))
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow",
                        lambda *a, **k: {"status": "complete", "plot_paths": [], "warnings": []})
    exc = WorkflowCancelled("accepted cancel") if cancel else OSError("publish failure")
    monkeypatch.setattr(cp, "publish_combined_analysis", Mock(side_effect=exc))
    done, failed, cancelled = run_worker(root, monkeypatch, residue=True)
    assert not done and len(cancelled) == int(cancel) and len(failed) == int(not cancel)
    assert (root / "manifest/artifact_manifest.json").read_bytes() == before
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"


def test_stop_after_successful_commit_does_not_revoke_worker_completion(tmp_path, monkeypatch):
    from analysis import combined_publication as cp
    from combined_publication_helpers import publication_case

    root, summary = publication_case(tmp_path, monkeypatch)
    monkeypatch.setattr("analysis.standalone.run_standalone_analysis", lambda *a, **k: deepcopy(summary))
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow",
                        lambda *a, **k: {"status": "complete", "plot_paths": [], "warnings": []})
    real_publish = cp.publish_combined_analysis

    def publish(*args, **kwargs):
        result = real_publish(*args, **kwargs)
        monkeypatch.setattr("app.gui.main_window.stop_requested", lambda path: True)
        return result

    monkeypatch.setattr(cp, "publish_combined_analysis", publish)
    done, failed, cancelled = run_worker(root, monkeypatch, residue=True)
    assert len(done) == 1 and not failed and not cancelled
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
