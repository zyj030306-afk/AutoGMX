"""Regression checks for input panes with real Qt delivery and background reads."""

import threading

from PySide6.QtCore import QCoreApplication, QEvent, QThread, QThreadPool, QTimer
from shiboken6 import isValid

from app.gui import analysis_input_reader as reader
from app.gui import main_window as gui
from analysis.vmd_integration import ProteinChainDetection
from selected_residue_v0601_helpers import make_analysis_page
from test_analysis_single_startup_ownership import wait_until


def _make_replicas(root, count):
    for number in range(count):
        directory = root / f"replica-{number:02d}"
        directory.mkdir(parents=True)
        (directory / "md.tpr").write_bytes(b"test topology")
        (directory / "md.xtc").write_bytes(b"test trajectory")
    return root


def test_latest_scan_stays_responsive_and_inserts_rows_in_batches(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    old = _make_replicas(tmp_path / "old", 1)
    latest = _make_replicas(tmp_path / "latest", 37)
    page = make_analysis_page(monkeypatch)
    entered, release = threading.Event(), threading.Event()
    calls, heartbeats, batches = [], [], []
    timer = QTimer(page)
    timer.setInterval(5)
    timer.timeout.connect(lambda: heartbeats.append(1))
    timer.start()

    def delayed_scan(paths):
        assert QThread.currentThread() is not app.thread()
        calls.append(paths)
        if paths == (old,):
            entered.set()
            assert release.wait(4)
        return reader.read_dataset_discovery(paths)

    append = page.dataset_panel.append_discovery_rows

    def track_batch(size):
        before = page.dataset_panel.tree.topLevelItemCount()
        finished = append(size)
        batches.append(page.dataset_panel.tree.topLevelItemCount() - before)
        return finished

    monkeypatch.setattr(gui, "read_dataset_discovery", delayed_scan)
    monkeypatch.setattr(page.dataset_panel, "append_discovery_rows", track_batch)
    try:
        page._paths = [old]
        page._refresh_detection()
        wait_until(app, lambda: entered.is_set() and len(heartbeats) >= 4)
        assert page._dataset_discovery is None
        page._clear_files()
        page._paths = [old]
        page._refresh_detection()
        page._paths = [latest]
        page._refresh_detection()
        page._run()
        assert page._analysis_output_lease is None
        assert not page.dataset_panel.tree.isEnabled()
        release.set()
        wait_until(app, lambda: page.dataset_panel.tree.isEnabled())
        assert calls == [(old,), (latest,)]
        assert page._dataset_discovery.ready_count == 37
        assert len(batches) > 1 and 0 < max(batches) <= 12 and sum(batches) == 37
        assert "latest" in page.detected.toPlainText()
    finally:
        release.set()
        timer.stop()
        page.deleteLater()
        del page
        app.processEvents()


def test_switching_topology_ignores_old_result_and_preserves_manual_choice(
    tmp_path, monkeypatch, keep_qapplication_alive,
):
    import MDAnalysis as mda

    app = keep_qapplication_alive
    root = _make_replicas(tmp_path / "inputs", 2)
    discovery = reader.read_dataset_discovery((root,)).discovery
    first, second = discovery.datasets
    page = make_analysis_page(monkeypatch)
    page._install_dataset_discovery(discovery)
    started, release = threading.Event(), threading.Event()
    opens = []

    def read_universe(path, topology_format):
        assert topology_format == "TPR"
        assert QThread.currentThread() is not app.thread()
        opens.append(path)
        if path == str(first.inputs.topology):
            started.set()
            assert release.wait(4)
        return path

    monkeypatch.setattr(mda, "Universe", read_universe)
    monkeypatch.setattr(reader, "protein_chains_from_universe",
                        lambda path: ProteinChainDetection(4 if path == str(first.inputs.topology) else 2, "protein_segments"))

    class Contract:
        source = "tpr-auto"
        aggregate_fingerprint = "aggregate"

    monkeypatch.setattr(reader, "multimer_from_universe", lambda *_: Contract())
    monkeypatch.setattr(page, "_refresh_residue_catalog", lambda: None)
    try:
        page._set_current_dataset(first.dataset_id)
        wait_until(app, started.is_set)
        page._set_current_dataset(second.dataset_id)
        assert page._vmd_protein_chain_detection is None
        page.multimer_mode.setChecked(True)
        page.multimer_mode.setChecked(False)
        release.set()
        wait_until(app, lambda: not page._topology_reader.busy)
        assert opens == [str(first.inputs.topology), str(second.inputs.topology)]
        assert page._dataset_drafts[first.dataset_id].detected_protein_chain_count is None
        draft = page._dataset_drafts[second.dataset_id]
        assert draft.detected_protein_chain_count == 2
        assert draft.aggregate_fingerprint == "aggregate"
        assert draft.multimer_user_override and not page.multimer_mode.isChecked()
    finally:
        release.set()
        page.deleteLater()
        del page
        app.processEvents()


def test_destroying_page_with_pending_discovery_drops_background_result(
    tmp_path, monkeypatch, keep_qapplication_alive,
):
    app = keep_qapplication_alive
    root = _make_replicas(tmp_path / "inputs", 1)
    page = make_analysis_page(monkeypatch)
    entered, release = threading.Event(), threading.Event()
    delivered = []

    def delayed_scan(paths):
        entered.set()
        assert release.wait(4)
        return reader.read_dataset_discovery(paths)

    monkeypatch.setattr(gui, "read_dataset_discovery", delayed_scan)
    page._discovery_reader.completed.connect(lambda *result: delivered.append(result))
    try:
        page._paths = [root]
        page._refresh_detection()
        wait_until(app, entered.is_set)
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(page)
        release.set()
        assert QThreadPool.globalInstance().waitForDone(4000)
        app.processEvents()
        assert not delivered
    finally:
        release.set()
        if isValid(page):
            page.deleteLater()
        del page
        app.processEvents()
