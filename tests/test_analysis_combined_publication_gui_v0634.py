"""Worker integration uses real publications; only scientific commands are synthetic."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
from pathlib import Path

import pytest

from analysis.legacy_result_adapter import load_snapshot_or_legacy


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
    page = main_window.AnalysisPage()
    terminal, errors = [], []
    page._frozen_single_request = {"output_dir": str(root), "request": {"selection": ["rmsf"]}}
    monkeypatch.setattr(page, "_single_state_terminal", terminal.append)
    monkeypatch.setattr(page, "_on_failed", errors.append)
    try:
        page._on_done(done[0])
        assert terminal == ["completed"]
        assert not errors
    finally:
        page.deleteLater()
        keep_qapplication_alive.processEvents()


@pytest.mark.parametrize("publish_fails", [False, True])
def test_real_worker_batch_relay_observes_committed_publication_and_frozen_identity(
    tmp_path, monkeypatch, keep_qapplication_alive, publish_fails,
):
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
                        marker_phase=read_publication_marker(root)["phase"], snapshot=loaded.snapshot)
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
    for signal, slot in ((worker.finished, relay.on_finished), (worker.failed, relay.on_failed),
                         (worker.cancelled, relay.on_cancelled)):
        signal.connect(slot)
        signal.connect(worker_thread.quit)
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(event_loop.quit)
    try:
        timeout.start(3000)
        worker_thread.start()
        event_loop.exec()
    finally:
        timeout.stop()
        worker_thread.quit()
        stopped = worker_thread.wait(3000)
        page.deleteLater()
        keep_qapplication_alive.processEvents()
    assert stopped, "worker QThread did not stop within the cleanup bound"
    assert len(terminals) == 1, "expected exactly one relayed terminal signal"
    assert terminals[0][0] == ("failed" if publish_fails else "done")
    if publish_fails:
        assert "batch publish failure" in terminals[0][1]
    else:
        assert terminals[0][1] == json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    assert observed["thread"] == keep_qapplication_alive.thread()
    assert observed["thread"] != worker_thread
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


@pytest.mark.parametrize("request_path", ["matching", "mismatch", "traversal", "reparse"])
def test_preflight_rejection_preserves_existing_traceback_log(tmp_path, monkeypatch, request_path):
    from combined_publication_helpers import publication_case

    root, _ = publication_case(tmp_path, monkeypatch)
    traceback_path = root / "logs/analysis_traceback.log"
    traceback_path.parent.mkdir(exist_ok=True)
    traceback_path.write_bytes(b"preserved diagnostic evidence")
    manifest_before = (root / "manifest/artifact_manifest.json").read_bytes()
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
    writer = Mock(side_effect=AssertionError("must not write protected diagnostic"))
    runner = Mock(side_effect=AssertionError("must not run"))
    monkeypatch.setattr("analysis.failure_diagnostics.write_analysis_traceback", writer)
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
    done, failed, cancelled = run_worker(root, monkeypatch, residue=True, big=True,
                                          standard=False, request_root=request_root)
    assert failed and not done and not cancelled
    assert expected_error in failed[0]
    writer.assert_not_called()
    runner.assert_not_called()
    assert traceback_path.read_bytes() == b"preserved diagnostic evidence"
    assert (root / "manifest/artifact_manifest.json").read_bytes() == manifest_before
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"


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
