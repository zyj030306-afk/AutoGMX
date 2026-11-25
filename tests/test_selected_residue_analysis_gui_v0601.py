"""Main-worker orchestration tests for selected-residue analysis (v0.6.01)."""

from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEventLoop, QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QApplication, QMessageBox
import shiboken6

from analysis.input_datasets import (
    AnalysisDataset,
    AnalysisDatasetDiscovery,
    DatasetStatus,
)
from analysis.standalone import AnalysisInputs, _load_complete_analysis_cache
from analysis.trajectory import MULTIMER_PBC_PIPELINE

from app.gui.main_window import (
    SELECTED_RESIDUE_ANALYSIS_FLAGS,
    StandaloneAnalysisWorker,
    _topology_content_fingerprint,
)
from app.gui.residue_focus import ResidueFocusDraft
from selected_residue_v0601_helpers import (
    make_analysis_page,
    make_catalog,
    make_workflow_request,
)


SELECTED_FLAGS = tuple(SELECTED_RESIDUE_ANALYSIS_FLAGS)


def _patch_orchestration_publication(monkeypatch):
    """Synthetic summaries cover merge order; real trust is tested separately."""
    from analysis import combined_publication as cp
    from app.gui.main_window import _write_analysis_summary_atomic

    monkeypatch.setattr(cp, "capture_combined_publication", lambda root: SimpleNamespace(
        manifest=SimpleNamespace(artifacts=(), run_manifest_relative_path="manifest/run_manifest.json",
                                 results_relative_path="results/analysis_results.json"),
        provenance=SimpleNamespace(**dict.fromkeys(("input_structure", "tpr", "source_trajectory",
                                                   "analysis_trajectory", "energy", "user_index"))),
    ))

    def publish(root, summary, **kwargs):
        _write_analysis_summary_atomic(root, summary)
        return summary

    monkeypatch.setattr(cp, "publish_combined_analysis", publish)


def _analysis_dataset(
    root: Path,
    dataset_id: str,
    directory_name: str,
    prefix: str = "md",
) -> AnalysisDataset:
    directory = root / directory_name
    directory.mkdir()
    topology = directory / f"{prefix}.tpr"
    trajectory = directory / f"{prefix}.xtc"
    topology.write_bytes(f"tpr-{dataset_id}".encode())
    trajectory.write_bytes(f"xtc-{dataset_id}".encode())
    return AnalysisDataset(
        dataset_id=dataset_id,
        label=f"{directory_name} / {prefix}",
        source_root=root.resolve(),
        directory=directory.resolve(),
        relative_directory=directory_name,
        prefix=prefix,
        inputs=AnalysisInputs(
            topology=topology.resolve(), trajectory=trajectory.resolve(),
        ),
        status=DatasetStatus.READY,
        reasons=(),
        output_slug=f"{directory_name}-{prefix}",
    )


def _two_dataset_discovery(tmp_path: Path) -> AnalysisDatasetDiscovery:
    return AnalysisDatasetDiscovery(
        datasets=(
            _analysis_dataset(tmp_path, "one", "replica_1"),
            _analysis_dataset(tmp_path, "two", "replica_2"),
        ),
        selected_roots=(str(tmp_path.resolve()),),
        scan_summary={"scanned_directories": 3, "max_depth": 4},
    )


def _install_discovery_without_workers(page, monkeypatch, discovery) -> None:
    monkeypatch.setattr(page, "_refresh_multimer_detection", lambda: None)
    monkeypatch.setattr(page, "_refresh_residue_catalog", lambda: None)
    page._install_dataset_discovery(discovery)


def _cache_catalog(page, dataset_id: str, catalog) -> None:
    dataset = page._datasets_by_id[dataset_id]
    draft = page._dataset_drafts[dataset_id]
    draft.catalog = catalog
    draft.topology_fingerprint = _topology_content_fingerprint(
        dataset.inputs.topology
    )


def assert_residue_controls_enabled(page, expected: bool) -> None:
    panel = page.residue_focus_panel
    for widget in (
        panel.search_input,
        panel.residue_table,
        panel.manual_input,
        panel.reference_mode,
    ):
        assert widget.isEnabled() is expected


def test_input_section_precedes_residue_selection(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)

    tabs = page.analysis_workspaces
    assert [tabs.tabText(index) for index in range(4)] == [
        "数据导入", "分析项目", "残基专题", "执行设置",
    ]
    assert tabs.scroll_for("inputs").widget().isAncestorOf(page.dataset_panel)
    assert tabs.scroll_for("residues").widget().isAncestorOf(page.residue_focus_panel)
    assert tabs.scroll_for("metrics").widget().isAncestorOf(page.analysis_checks_group)
    assert tabs.scroll_for("execution").widget().isAncestorOf(page.max_analysis_frames)
    assert page.isAncestorOf(page.residue_focus_panel)
    assert not page.vmd_group.isAncestorOf(page.residue_focus_panel)
    page.deleteLater()


def test_residue_controls_wait_for_input_and_current_dataset(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)

    assert page.residue_focus_panel.catalog is None
    assert_residue_controls_enabled(page, False)
    assert "请先添加输入文件或项目文件夹" in (
        page.residue_focus_panel.catalog_status.text()
    )
    page.deleteLater()


def test_scanned_datasets_require_click_before_residue_selection(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)

    _install_discovery_without_workers(page, monkeypatch, discovery)

    assert page._current_dataset_id is None
    assert_residue_controls_enabled(page, False)
    assert "请先在组合列表中选择一套完整组合" in (
        page.residue_focus_panel.catalog_status.text()
    )

    _cache_catalog(page, "one", make_catalog())
    page._set_current_dataset("one")

    assert page.residue_focus_panel.catalog is not None
    assert page.residue_focus_panel.checked_keys() == ()
    assert_residue_controls_enabled(page, True)
    page.deleteLater()


@pytest.mark.parametrize("blocked_status", [None, DatasetStatus.INCOMPLETE,
                                             DatasetStatus.AMBIGUOUS])
def test_discovery_without_ready_dataset_does_not_request_impossible_click(
    tmp_path: Path, monkeypatch, blocked_status,
) -> None:
    page = make_analysis_page(monkeypatch)
    datasets = ()
    if blocked_status is not None:
        blocked = replace(
            _analysis_dataset(tmp_path, "blocked", "replica_blocked"),
            status=blocked_status,
            reasons=("输入不完整或有歧义",),
        )
        datasets = (blocked,)
    discovery = AnalysisDatasetDiscovery(
        datasets=datasets,
        selected_roots=(str(tmp_path.resolve()),),
        scan_summary={"scanned_directories": 1, "max_depth": 4},
    )

    _install_discovery_without_workers(page, monkeypatch, discovery)

    assert discovery.ready_count == 0
    assert page._inputs is None
    assert page.residue_focus_panel.catalog is None
    assert_residue_controls_enabled(page, False)
    assert page.residue_focus_panel.catalog_status.text() == (
        "未发现完整可分析组合，请检查或重新添加输入文件/项目文件夹。"
    )
    assert "选择一套完整组合" not in (
        page.residue_focus_panel.catalog_status.text()
    )
    page.deleteLater()


def test_blocked_row_without_any_ready_dataset_keeps_reason_and_actionable_hint(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    blocked = replace(
        _analysis_dataset(tmp_path, "blocked", "replica_blocked"),
        status=DatasetStatus.INCOMPLETE,
        reasons=("缺少轨迹",),
    )
    discovery = AnalysisDatasetDiscovery(
        datasets=(blocked,),
        selected_roots=(str(tmp_path.resolve()),),
        scan_summary={"scanned_directories": 1, "max_depth": 4},
    )
    _install_discovery_without_workers(page, monkeypatch, discovery)

    page._set_current_dataset("blocked")

    status = page.residue_focus_panel.catalog_status.text()
    assert page._inputs is None
    assert page.residue_focus_panel.catalog is None
    assert_residue_controls_enabled(page, False)
    assert "当前组合不可分析" in status
    assert "缺少轨迹" in status
    assert "请选择一套完整组合" not in status
    assert "检查或重新添加输入文件/项目文件夹" in status

    page._set_current_dataset(None)

    assert page._current_dataset_id is None
    assert page.residue_focus_panel.catalog_status.text() == (
        "未发现完整可分析组合，请检查或重新添加输入文件/项目文件夹。"
    )
    page.deleteLater()


def test_blocked_row_with_ready_dataset_still_points_to_complete_combination(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    ready = _analysis_dataset(tmp_path, "ready", "replica_ready")
    blocked = replace(
        _analysis_dataset(tmp_path, "blocked", "replica_blocked"),
        status=DatasetStatus.AMBIGUOUS,
        reasons=("轨迹有歧义",),
    )
    discovery = AnalysisDatasetDiscovery(
        datasets=(ready, blocked),
        selected_roots=(str(tmp_path.resolve()),),
        scan_summary={"scanned_directories": 2, "max_depth": 4},
    )
    _install_discovery_without_workers(page, monkeypatch, discovery)

    page._set_current_dataset("blocked")

    status = page.residue_focus_panel.catalog_status.text()
    assert page._inputs is None
    assert page.residue_focus_panel.catalog is None
    assert_residue_controls_enabled(page, False)
    assert "轨迹有歧义" in status
    assert "请选择一套完整组合" in status
    page.deleteLater()


def test_current_dataset_drives_inputs_without_checking_batch_box(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)

    page.dataset_panel.set_current_dataset_id("one")

    assert page._current_dataset_id == "one"
    assert page._inputs is discovery.datasets[0].inputs
    assert page.dataset_panel.checked_dataset_ids() == ()
    page.deleteLater()


def test_primary_ligand_selection_is_independent_per_dataset(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    discovery.datasets[0].inputs.ligand_resnames = ["L01", "L02"]
    discovery.datasets[0].inputs.primary_ligand_resname = "L01"
    discovery.datasets[1].inputs.ligand_resnames = ["L03", "L04"]
    discovery.datasets[1].inputs.primary_ligand_resname = "L03"
    _install_discovery_without_workers(page, monkeypatch, discovery)

    page._set_current_dataset("one")
    assert page.analysis_primary_ligand.isEnabled()
    assert page.analysis_primary_ligand.currentData() == "L01"
    page.analysis_primary_ligand.setCurrentIndex(
        page.analysis_primary_ligand.findData("L02")
    )

    page._set_current_dataset("two")
    assert page.analysis_primary_ligand.currentData() == "L03"
    page._set_current_dataset("one")

    assert page.analysis_primary_ligand.currentData() == "L02"
    assert page._dataset_drafts["one"].primary_ligand_resname == "L02"
    assert discovery.datasets[0].inputs.primary_ligand_resname == "L02"
    page.deleteLater()


def test_primary_ligand_control_is_disabled_without_ligands(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)

    page._set_current_dataset("one")

    assert not page.analysis_primary_ligand.isEnabled()
    assert page.analysis_primary_ligand.currentData() is None
    assert "未检测到配体" in page.analysis_primary_ligand.currentText()
    page.deleteLater()


def test_analysis_multimer_control_applies_to_analysis_and_vmd(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)

    assert page.multimer_mode.text() == "多聚体分析与显示（全部蛋白链＋配体聚合）"
    assert "普通分析" in page.multimer_mode.toolTip()
    assert "所选氨基酸" in page.multimer_mode.toolTip()
    assert "VMD" in page.multimer_mode.toolTip()
    assert page.vmd_multimer_mode is page.multimer_mode
    page.deleteLater()


def test_batch_job_freezes_dataset_multimer_value(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    for check in page._checks.values():
        check.setChecked(False)
    page._checks["rmsd"].setChecked(True)
    page.output.setText(str(tmp_path / "batch-out"))

    page._set_current_dataset("one")
    page.multimer_mode.setChecked(True)
    page._save_current_dataset_draft()
    first = page._dataset_drafts["one"]
    first.detected_protein_chain_count = 2
    first.multimer_detection_source = "protein_segments"
    first.aggregate_fingerprint = "fingerprint-one"
    page.dataset_panel.item_for_dataset("one").setCheckState(
        page.dataset_panel.CHECK_COLUMN, Qt.CheckState.Checked,
    )

    plan = page._build_batch_plan()
    page.multimer_mode.setChecked(False)

    assert len(plan) == 1
    assert plan[0].multimer_mode is True
    assert plan[0].detected_protein_chain_count == 2
    assert plan[0].multimer_detection_source == "protein_segments"
    assert plan[0].aggregate_fingerprint == "fingerprint-one"
    assert plan[0].residue_request is None
    page.deleteLater()


def test_selected_residue_request_uses_canonical_multimer_mode(tmp_path: Path) -> None:
    request = make_workflow_request(tmp_path, multimer_mode=True)

    assert request.multimer_mode is True
    assert request.viewer_multimer_mode is True  # read-only legacy access
    with pytest.raises((AttributeError, TypeError)):
        request.viewer_multimer_mode = False


def test_batch_plan_requires_explicit_checked_dataset_and_output_root(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    for check in page._checks.values():
        check.setChecked(False)
    page._checks["rmsd"].setChecked(True)

    with pytest.raises(ValueError, match="至少勾选一套完整可分析组合"):
        page._build_batch_plan()

    page.dataset_panel.item_for_dataset("one").setCheckState(
        page.dataset_panel.CHECK_COLUMN, Qt.CheckState.Checked,
    )
    with pytest.raises(ValueError, match="总输出目录"):
        page._build_batch_plan()
    page.deleteLater()


def test_batch_plan_freezes_checked_jobs_in_table_order(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    for check in page._checks.values():
        check.setChecked(False)
    page._checks["rmsd"].setChecked(True)
    page.output.setText(str(tmp_path / "batch-out"))
    for dataset_id in ("one", "two"):
        page.dataset_panel.item_for_dataset(dataset_id).setCheckState(
            page.dataset_panel.CHECK_COLUMN, Qt.CheckState.Checked,
        )

    plan = page._build_batch_plan()

    assert [job.dataset.dataset_id for job in plan] == ["one", "two"]
    assert [job.standard_selection for job in plan] == [("rmsd",), ("rmsd",)]
    assert plan[0].output_dir.parent == (tmp_path / "batch-out").resolve()
    assert plan[0].details["inputs"]["topology"].endswith("md.tpr")
    page.deleteLater()


def test_batch_report_buttons_have_independent_exact_labels(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)

    assert page.open_current_dataset_report_button.text() == "打开当前组合报告"
    assert page.open_batch_report_button.text() == "打开批量汇总报告"
    assert not page.open_current_dataset_report_button.isEnabled()
    assert not page.open_batch_report_button.isEnabled()
    page.deleteLater()


def test_batch_report_button_tracks_current_row_and_revalidates_deletion(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    page.output.setText(str(tmp_path / "out"))
    for check in page._checks.values():
        check.setChecked(False)
    page._checks["rmsd"].setChecked(True)
    for dataset_id in ("one", "two"):
        page.dataset_panel.item_for_dataset(dataset_id).setCheckState(
            page.dataset_panel.CHECK_COLUMN, Qt.CheckState.Checked,
        )
    plan = page._build_batch_plan()
    page._batch_jobs = plan
    page._batch_active = True
    page._batch_jobs_by_id = {
        job.dataset.dataset_id: job for job in plan
    }
    report = plan[0].output_dir / "analysis" / "report.html"
    report.parent.mkdir(parents=True)
    report.write_text("<html></html>", encoding="utf-8")
    page._dataset_reports["one"] = report

    page.dataset_panel.set_current_dataset_id("one")
    page._update_batch_report_buttons()
    assert page.open_current_dataset_report_button.isEnabled()
    page.dataset_panel.set_current_dataset_id("two")
    assert not page.open_current_dataset_report_button.isEnabled()

    page.dataset_panel.set_current_dataset_id("one")
    report.unlink()
    opened = []
    monkeypatch.setattr(
        "app.gui.main_window.QDesktopServices.openUrl",
        lambda value: opened.append(value),
    )
    monkeypatch.setattr(
        "app.gui.main_window.QMessageBox.information",
        lambda *_args, **_kwargs: None,
    )
    page._open_current_dataset_report()
    assert opened == []
    assert not page.open_current_dataset_report_button.isEnabled()
    page.deleteLater()


def test_batch_plan_uses_each_draft_and_rejects_checked_empty_job(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    for check in page._checks.values():
        check.setChecked(False)
    page.output.setText(str(tmp_path / "out"))
    for dataset_id in ("one", "two"):
        page.dataset_panel.item_for_dataset(dataset_id).setCheckState(
            page.dataset_panel.CHECK_COLUMN, Qt.CheckState.Checked,
        )
    _cache_catalog(page, "one", make_catalog())
    page._dataset_drafts["one"].residue = ResidueFocusDraft(
        table_checked_keys=("residue:1",),
    )
    page._dataset_drafts["one"].selected_residue_flags = (
        "selected_residue_rmsd",
    )

    with pytest.raises(ValueError, match="replica_2.*未选择任何可执行分析项目"):
        page._build_batch_plan()
    page.deleteLater()


def test_batch_job_freezes_all_worker_parameters(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    for check in page._checks.values():
        check.setChecked(False)
    page._checks["rmsd"].setChecked(True)
    page.output.setText(str(tmp_path / "out"))
    page.dataset_panel.item_for_dataset("one").setCheckState(
        page.dataset_panel.CHECK_COLUMN, Qt.CheckState.Checked,
    )
    page.animation_max_frames.setValue(123)
    page.animation_fps.setValue(17)
    page.max_analysis_frames.setValue(456)
    page.analysis_cpu_threads.setValue(3)
    page.generate_complex_only.setChecked(True)

    job = page._build_batch_plan()[0]
    page.animation_max_frames.setValue(9)
    page.animation_fps.setValue(2)
    page.max_analysis_frames.setValue(10)
    page.analysis_cpu_threads.setValue(1)
    page.generate_complex_only.setChecked(False)

    assert (
        job.animation_max_frames, job.animation_fps,
        job.max_analysis_frames, job.analysis_cpu_threads,
        job.generate_complex_only,
    ) == (123, 17, 456, 3, True)
    assert job.gmx and job.language
    page.deleteLater()


@pytest.mark.skipif(os.name != "nt", reason="Windows junction behavior")
def test_batch_plan_rejects_existing_junction_output_component(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    for check in page._checks.values():
        check.setChecked(False)
    page._checks["rmsd"].setChecked(True)
    root = tmp_path / "out"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    page.output.setText(str(root))
    page.dataset_panel.item_for_dataset("one").setCheckState(
        page.dataset_panel.CHECK_COLUMN, Qt.CheckState.Checked,
    )
    output = page.dataset_panel.output_subdirectory("one")
    assert output is not None
    completed = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(output), str(outside)],
        capture_output=True, text=True, check=False,
    )
    if completed.returncode != 0:
        pytest.skip("junction creation unavailable: " + completed.stderr.strip())
    try:
        with pytest.raises(ValueError, match="输出子目录"):
            page._build_batch_plan()
    finally:
        os.rmdir(output)
    page.deleteLater()


class _FakeSignal:
    def __init__(self) -> None:
        self.callbacks = []

    def connect(self, callback) -> None:
        self.callbacks.append(callback)

    def emit(self, *args) -> None:
        for callback in tuple(self.callbacks):
            callback(*args)


class _FakeThread(QObject):
    """Controlled synchronous producer with real Qt sender/property semantics."""
    started = Signal()
    finished = Signal()
    instances = []

    def __init__(self, _parent=None) -> None:
        super().__init__(_parent)
        self.quit_called = False
        self.was_started = False
        self._running = False
        self.instances.append(self)

    def start(self) -> None:
        self.was_started = self._running = True
        self.started.emit()

    def isRunning(self) -> bool:
        return self._running

    def finish(self) -> None:
        assert self.was_started
        if self._running:
            self._running = False
            self.finished.emit()

    def wait(self, _milliseconds) -> bool:
        return not self._running

    def quit(self, *_args) -> None:
        self.quit_called = True

    def deleteLater(self, *_args) -> None:
        pass

    def requestInterruption(self) -> None:
        pass


def _wait_for(predicate, milliseconds=5000):
    loop, tick, deadline = QEventLoop(), QTimer(), QTimer()
    tick.setInterval(5)
    deadline.setSingleShot(True)
    tick.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline.timeout.connect(loop.quit)
    try:
        tick.start()
        deadline.start(milliseconds)
        if not predicate():
            loop.exec()
        assert predicate(), "bounded Qt handoff deadline exceeded"
    finally:
        tick.stop()
        deadline.stop()


@pytest.fixture
def fake_thread_pages():
    pages = []
    try:
        yield pages
    finally:
        for page in pages:
            if not shiboken6.isValid(page):
                continue
            page._closing = True
            page._analysis_log_timer.stop()
            page._analysis_eta_timer.stop()
            for thread in _FakeThread.instances:
                if shiboken6.isValid(thread) and thread.parent() is page and thread.isRunning():
                    thread.quit()
                    thread.finish()
                    assert thread.wait(3000)
            run = page._analysis_log_run
            if run is not None and run.owned_lease is not None:
                run.owned_lease.close()
                run.owned_lease = None
            page.deleteLater()


class _FakeWorker:
    instances = []

    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.kwargs = kwargs
        self.started = _FakeSignal()
        self.progress = _FakeSignal()
        self.timing = _FakeSignal()
        self.finished = _FakeSignal()
        self.failed = _FakeSignal()
        self.cancelled = _FakeSignal()
        self.instances.append(self)

    def moveToThread(self, _thread) -> None:
        pass

    def run(self) -> None:
        self.started.emit()

    def deleteLater(self, *_args) -> None:
        pass


def _fake_two_job_batch(page, tmp_path, monkeypatch):
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    for check in page._checks.values():
        check.setChecked(False)
    page._checks["rmsd"].setChecked(True)
    page.output.setText(str(tmp_path / "out"))
    for dataset_id in ("one", "two"):
        page.dataset_panel.item_for_dataset(dataset_id).setCheckState(
            page.dataset_panel.CHECK_COLUMN, Qt.CheckState.Checked,
        )
    return page._build_batch_plan()


def test_fake_workers_are_serial_and_late_terminal_is_ignored(
    tmp_path: Path, monkeypatch, fake_thread_pages,
) -> None:
    from app.gui import main_window

    page = make_analysis_page(monkeypatch)
    fake_thread_pages.append(page)
    plan = _fake_two_job_batch(page, tmp_path, monkeypatch)
    _FakeThread.instances = []
    _FakeWorker.instances = []
    monkeypatch.setattr(main_window, "QThread", _FakeThread)
    monkeypatch.setattr(main_window, "StandaloneAnalysisWorker", _FakeWorker)
    page._start_batch(plan)
    assert len(_FakeWorker.instances) == 1
    first = _FakeWorker.instances[0]
    first.failed.emit("first failed")
    first.failed.emit("duplicate")
    first_run = page._analysis_log_run
    assert _FakeThread.instances[0].isRunning()
    assert first_run.producer_threads == {_FakeThread.instances[0]}
    assert not first_run.worker_finished and not first_run.cleanup_started
    assert len(_FakeWorker.instances) == 1
    assert page._batch_state.records[0].message == "first failed"
    partial = json.loads(
        (tmp_path / "out" / "batch_analysis_summary.json").read_text("utf-8")
    )
    assert [row["status"] for row in partial["items"]] == ["failed", "pending"]
    assert (tmp_path / "out" / "batch_analysis_report.html").is_file()

    page.animation_fps.setValue(2)
    _FakeThread.instances[0].finish()
    _wait_for(lambda: len(_FakeWorker.instances) == 2)
    assert first_run.worker_finished and first_run.cleanup_started
    assert not _FakeThread.instances[0].isRunning()
    assert len(_FakeWorker.instances) == 2
    second = _FakeWorker.instances[1]
    assert second.args[8] == plan[1].animation_fps
    first.finished.emit({"report": {}})
    assert page._batch_state.records[1].status.value == "running"

    second.finished.emit({"plots": [], "csv_files": [], "warnings": []})
    second_run = page._analysis_log_run
    assert not second_run.worker_finished and not second_run.cleanup_started
    _FakeThread.instances[1].finish()
    _wait_for(lambda: not page._batch_active)
    assert second_run.worker_finished and second_run.cleanup_started
    assert not page._batch_active
    assert page._batch_state is None
    assert page._batch_jobs == ()
    assert page._active_batch_job is None
    assert [record.status.value for record in page._completed_batch_records] == [
        "failed", "succeeded",
    ]
    final = json.loads(
        (tmp_path / "out" / "batch_analysis_summary.json").read_text("utf-8")
    )
    assert final["counts"]["failed"] == 1
    assert final["counts"]["succeeded"] == 1
    page._analysis_finished()
    QApplication.processEvents()
    assert len(_FakeWorker.instances) == 2
    page.deleteLater()


def test_offscreen_batch_acceptance_covers_first_section_independent_drafts_and_reports(
    tmp_path: Path, monkeypatch, fake_thread_pages,
) -> None:
    """Exercise the approved batch workflow as one durable GUI acceptance."""
    from app.gui import main_window

    page = make_analysis_page(monkeypatch)
    fake_thread_pages.append(page)
    page.open_workspace("inputs")
    assert page.analysis_workspaces.current_key() == "inputs"
    assert page.analysis_workspaces.currentWidget().isAncestorOf(page.dataset_panel)
    page.open_workspace("residues")
    assert page.analysis_workspaces.currentWidget().isAncestorOf(page.residue_focus_panel)

    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    assert page.dataset_panel.checked_dataset_ids() == ()
    _cache_catalog(page, "one", make_catalog())
    _cache_catalog(page, "two", make_catalog())

    page._set_current_dataset("one")
    page.residue_focus_panel.set_checked_keys(("residue:1",))
    page._checks["selected_residue_rmsd"].setChecked(True)
    page._set_current_dataset("two")
    page.residue_focus_panel.set_checked_keys(("residue:0",))
    page._checks["selected_residue_rmsf"].setChecked(True)
    page._set_current_dataset("one")
    assert page.residue_focus_panel.checked_keys() == ("residue:1",)
    assert page._checks["selected_residue_rmsd"].isChecked()
    assert not page._checks["selected_residue_rmsf"].isChecked()

    for check in page._checks.values():
        if check not in (
            page._checks["selected_residue_rmsd"],
            page._checks["selected_residue_rmsf"],
        ):
            check.setChecked(False)
    page.output.setText(str(tmp_path / "out"))
    for dataset_id in ("one", "two"):
        page.dataset_panel.item_for_dataset(dataset_id).setCheckState(
            page.dataset_panel.CHECK_COLUMN, Qt.CheckState.Checked,
        )
    plan = page._build_batch_plan()

    _FakeThread.instances = []
    _FakeWorker.instances = []
    monkeypatch.setattr(main_window, "QThread", _FakeThread)
    monkeypatch.setattr(main_window, "StandaloneAnalysisWorker", _FakeWorker)
    page._start_batch(plan)
    _FakeWorker.instances[0].failed.emit("first failed")
    _FakeThread.instances[0].finish()
    _wait_for(lambda: len(_FakeWorker.instances) == 2)
    assert len(_FakeWorker.instances) == 2

    successful_report = plan[1].output_dir / "analysis" / "report.html"
    successful_report.parent.mkdir(parents=True, exist_ok=True)
    successful_report.write_text("<html>two</html>", encoding="utf-8")
    _FakeWorker.instances[1].finished.emit({
        "plots": [],
        "csv_files": [],
        "warnings": [],
        "report": {"html": str(successful_report)},
    })
    _FakeThread.instances[1].finish()
    _wait_for(lambda: not page._batch_active)

    root = tmp_path / "out"
    payload = json.loads(
        (root / "batch_analysis_summary.json").read_text(encoding="utf-8")
    )
    html = (root / "batch_analysis_report.html").read_text(encoding="utf-8")
    assert payload["counts"]["failed"] == 1
    assert payload["counts"]["succeeded"] == 1
    assert "成功 1" in html and "失败 1" in html

    page.dataset_panel.set_current_dataset_id("one")
    assert not page.open_current_dataset_report_button.isEnabled()
    page.dataset_panel.set_current_dataset_id("two")
    assert page.open_current_dataset_report_button.isEnabled()
    assert page.open_batch_report_button.isEnabled()
    assert page._completed_batch_report == (root / "batch_analysis_report.html").resolve()
    page.deleteLater()


def test_fake_stop_skips_pending_and_never_starts_it(
    tmp_path: Path, monkeypatch, fake_thread_pages,
) -> None:
    from app.gui import main_window

    page = make_analysis_page(monkeypatch)
    fake_thread_pages.append(page)
    plan = _fake_two_job_batch(page, tmp_path, monkeypatch)
    _FakeThread.instances = []
    _FakeWorker.instances = []
    stopped = []
    monkeypatch.setattr(main_window, "QThread", _FakeThread)
    monkeypatch.setattr(main_window, "StandaloneAnalysisWorker", _FakeWorker)
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    # The analysis page routes its stop through the legacy scope-based helper
    # (``workflow.control.request_stop``, imported as legacy_request_stop), not
    # the v2 runtime-state helper that shares the ``request_stop`` name.
    monkeypatch.setattr(
        main_window, "legacy_request_stop",
        lambda path, **_k: stopped.append(Path(path)),
    )
    page._start_batch(plan)
    page._stop_analysis()
    assert stopped == [plan[0].output_dir]
    assert page._batch_state.skipped_dataset_ids == ("two",)
    _FakeWorker.instances[0].cancelled.emit("stopped")
    run = page._analysis_log_run
    assert not run.worker_finished and not run.cleanup_started
    _FakeThread.instances[0].finish()
    _wait_for(lambda: not page._batch_active)
    assert run.worker_finished and run.cleanup_started
    assert len(_FakeWorker.instances) == 1
    assert not page._batch_active
    page.deleteLater()


def test_switching_datasets_restores_independent_residue_flags(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    _cache_catalog(page, "one", make_catalog())
    _cache_catalog(page, "two", make_catalog())

    page._set_current_dataset("one")
    page.residue_focus_panel.set_checked_keys(("residue:1",))
    page._checks["selected_residue_rmsd"].setChecked(True)
    page._set_current_dataset("two")

    assert page.residue_focus_panel.checked_keys() == ()
    assert not page._checks["selected_residue_rmsd"].isChecked()
    page.residue_focus_panel.set_checked_keys(("residue:0",))
    page._checks["selected_residue_rmsf"].setChecked(True)

    page._set_current_dataset("one")

    assert page.residue_focus_panel.checked_keys() == ("residue:1",)
    assert page._checks["selected_residue_rmsd"].isChecked()
    assert not page._checks["selected_residue_rmsf"].isChecked()
    page.deleteLater()


def test_stale_catalog_result_for_previous_dataset_cannot_overwrite_current(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    _cache_catalog(page, "two", make_catalog())
    page._set_current_dataset("two")
    current_catalog = page._residue_catalog
    current_generation = page._residue_catalog_generation

    page._on_residue_catalog_ready(
        "one",
        current_generation,
        _topology_content_fingerprint(discovery.datasets[0].inputs.topology),
        make_catalog(),
    )

    assert page._current_dataset_id == "two"
    assert page._residue_catalog is current_catalog
    assert page.residue_focus_panel.catalog is current_catalog
    page.deleteLater()


def test_legacy_catalog_ready_cannot_overwrite_current_dataset(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    current_catalog = make_catalog()
    _cache_catalog(page, "one", current_catalog)
    page._set_current_dataset("one")

    page._on_residue_catalog_ready(
        page._residue_catalog_generation,
        _topology_content_fingerprint(discovery.datasets[0].inputs.topology),
        make_catalog(),
    )

    assert page._residue_catalog is current_catalog
    assert page.residue_focus_panel.catalog is current_catalog
    assert page._dataset_drafts["one"].catalog is current_catalog
    page.deleteLater()


def test_legacy_catalog_failure_cannot_clear_current_dataset(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    current_catalog = make_catalog()
    _cache_catalog(page, "one", current_catalog)
    page._set_current_dataset("one")
    current_fingerprint = page._residue_catalog_fingerprint
    current_status = page.residue_focus_panel.catalog_status.text()

    page._on_residue_catalog_failed(
        page._residue_catalog_generation,
        "legacy worker failed",
    )

    assert page._residue_catalog is current_catalog
    assert page._residue_catalog_fingerprint == current_fingerprint
    assert page.residue_focus_panel.catalog is current_catalog
    assert page.residue_focus_panel.catalog_status.text() == current_status
    page.deleteLater()


def test_invalid_current_dataset_clears_previous_residue_catalog(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    valid = _analysis_dataset(tmp_path, "one", "replica_1")
    invalid = replace(
        _analysis_dataset(tmp_path, "broken", "replica_broken"),
        status=DatasetStatus.INCOMPLETE,
        reasons=("缺少轨迹",),
    )
    discovery = AnalysisDatasetDiscovery(
        datasets=(valid, invalid),
        selected_roots=(str(tmp_path.resolve()),),
        scan_summary={"scanned_directories": 3, "max_depth": 4},
    )
    _install_discovery_without_workers(page, monkeypatch, discovery)
    _cache_catalog(page, "one", make_catalog())
    page._set_current_dataset("one")
    assert page.residue_focus_panel.catalog is not None

    page._set_current_dataset("broken")

    assert page.residue_focus_panel.catalog is None
    assert_residue_controls_enabled(page, False)
    assert "当前组合不可分析" in (
        page.residue_focus_panel.catalog_status.text()
    )
    assert "缺少轨迹" in page.residue_focus_panel.catalog_status.text()
    page.deleteLater()


def test_clear_files_clears_datasets_current_row_and_all_drafts(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    page._set_current_dataset("one")
    page._dataset_drafts["one"].selected_residue_flags = (
        "selected_residue_rmsd",
    )
    page._batch_active = True
    page._batch_state = object()
    page._completed_batch_root = tmp_path

    page._clear_files()

    assert page._dataset_discovery is None
    assert page._datasets_by_id == {}
    assert page._dataset_drafts == {}
    assert page._current_dataset_id is None
    assert page.dataset_panel.current_dataset_id() is None
    assert page.dataset_panel.checked_dataset_ids() == ()
    assert not page._batch_active
    assert page._batch_state is None
    assert page._completed_batch_root is None
    assert page.residue_focus_panel.catalog is None
    assert_residue_controls_enabled(page, False)
    assert "请先添加输入文件或项目文件夹" in (
        page.residue_focus_panel.catalog_status.text()
    )
    page.deleteLater()


def test_refresh_detection_lists_all_combinations_without_selecting_first(
    tmp_path: Path, monkeypatch,
) -> None:
    for directory_name in ("replica_1", "replica_2"):
        directory = tmp_path / directory_name
        directory.mkdir()
        (directory / "md.tpr").write_bytes(b"tpr")
        (directory / "md.xtc").write_bytes(b"xtc")
    orphan = tmp_path / "orphan"
    orphan.mkdir()
    (orphan / "only.tpr").write_bytes(b"tpr")
    page = make_analysis_page(monkeypatch)
    monkeypatch.setattr(page, "_refresh_multimer_detection", lambda: None)
    page._paths = [tmp_path]

    page._refresh_detection()
    _wait_for(lambda: not page._input_read_pending())

    detail = page.detected.toPlainText()
    assert "发现 2 套完整可分析组合，1 套不完整或有歧义组合" in detail
    assert "replica_1/md.tpr" in detail
    assert "replica_2/md.xtc" in detail
    assert "[已选]" not in detail
    assert "当前推荐" not in detail
    assert page._inputs is None
    assert page.dataset_panel.current_dataset_id() is None
    assert page.dataset_panel.checked_dataset_ids() == ()
    page.deleteLater()


def test_cached_catalog_is_reused_when_returning_to_same_unchanged_tpr(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    refreshes = []
    monkeypatch.setattr(page, "_refresh_multimer_detection", lambda: None)
    monkeypatch.setattr(
        page, "_refresh_residue_catalog", lambda: refreshes.append("read")
    )
    page._install_dataset_discovery(discovery)
    _cache_catalog(page, "one", make_catalog())
    _cache_catalog(page, "two", make_catalog())

    page._set_current_dataset("one")
    page._set_current_dataset("two")
    page._set_current_dataset("one")

    assert refreshes == []
    assert page._residue_catalog is page._dataset_drafts["one"].catalog
    page.deleteLater()


def test_selected_residue_flags_are_visible_independent_and_default_off(
    monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)

    assert SELECTED_RESIDUE_ANALYSIS_FLAGS == {
        "selected_residue_rmsd": "rmsd",
        "selected_residue_rmsf": "rmsf",
        "selected_residue_com": "com_displacement",
        "selected_residue_dihedrals": "dihedrals",
    }
    assert all(flag in page._checks for flag in SELECTED_FLAGS)
    assert all(not page._checks[flag].isChecked() for flag in SELECTED_FLAGS)

    page._checks["selected_residue_rmsd"].setChecked(True)
    assert page._checks["selected_residue_rmsd"].isChecked()
    assert all(
        not page._checks[flag].isChecked()
        for flag in SELECTED_FLAGS
        if flag != "selected_residue_rmsd"
    )
    page.deleteLater()


@pytest.mark.parametrize(
    "preset",
    (
        "quick",
        "standard_paper",
        "enzyme",
        "protein_ligand",
        "protein_stability",
        "all",
    ),
)
def test_presets_never_enable_selected_residue_flags(
    monkeypatch, preset: str,
) -> None:
    page = make_analysis_page(monkeypatch)
    page._checks["selected_residue_rmsd"].setChecked(True)

    page._apply_preset(preset)

    assert all(not page._checks[flag].isChecked() for flag in SELECTED_FLAGS)
    page.deleteLater()


def test_selected_residue_flags_are_not_standard_analysis_flags() -> None:
    from analysis.standalone import ALL_ANALYSES, PRESETS

    assert not set(SELECTED_FLAGS).intersection(ALL_ANALYSES)
    assert all(
        not set(SELECTED_FLAGS).intersection(flags)
        for flags in PRESETS.values()
    )


def test_residue_metric_without_residue_is_blocked(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    page._checks["selected_residue_rmsd"].setChecked(True)

    with pytest.raises(ValueError, match="请选择 1–50 个蛋白残基"):
        page._selected_residue_workflow_request(
            page._selected_flags(), tmp_path / "analysis_standalone"
        )

    page.deleteLater()


def _configure_page_residue_request(
    page, tmp_path: Path, *, selected_keys=("residue:1",),
) -> tuple[Path, Path]:
    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    catalog = make_catalog()
    fingerprint = _topology_content_fingerprint(topology)
    page._inputs = SimpleNamespace(
        topology=topology,
        trajectory=trajectory,
        coordinates=None,
        ligand_resnames=(),
    )
    page._residue_catalog = catalog
    page._residue_catalog_fingerprint = fingerprint
    page._residue_catalog_topology = topology.resolve()
    page.residue_focus_panel.set_catalog(catalog)
    page.residue_focus_panel.set_checked_keys(selected_keys)
    page._vmd_protein_chain_detection = SimpleNamespace(
        count=2, source="test"
    )
    return topology, trajectory


def test_workflow_request_freezes_metrics_window_and_catalog_fingerprint(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    topology, trajectory = _configure_page_residue_request(page, tmp_path)
    page._checks["selected_residue_rmsd"].setChecked(True)
    page._checks["selected_residue_com"].setChecked(True)
    page.start_ns.setValue(2.5)
    page.use_end.setChecked(True)
    page.end_ns.setValue(8.5)
    page.max_analysis_frames.setValue(321)

    request = page._selected_residue_workflow_request(
        page._selected_flags(), tmp_path / "analysis_standalone"
    )

    assert request is not None
    assert request.topology == topology.resolve()
    assert request.trajectory == trajectory.resolve()
    assert request.catalog is page._residue_catalog
    assert request.selected_keys == ("residue:1",)
    assert request.metrics == ("rmsd", "com_displacement")
    assert request.start_ns == pytest.approx(2.5)
    assert request.end_ns == pytest.approx(8.5)
    assert request.max_analysis_frames == 321
    assert not request.analyze_interactions
    page.deleteLater()


def test_stale_catalog_fingerprint_blocks_residue_request(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    topology, _trajectory = _configure_page_residue_request(page, tmp_path)
    page._checks["selected_residue_rmsf"].setChecked(True)
    topology.write_bytes(b"changed-tpr")

    with pytest.raises(ValueError, match="残基目录不一致"):
        page._selected_residue_workflow_request(
            page._selected_flags(), tmp_path / "analysis_standalone"
        )

    page.deleteLater()


def test_interaction_request_requires_two_selected_residues(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    _configure_page_residue_request(page, tmp_path)
    page.residue_focus_panel.interaction_checkbox.setChecked(True)

    with pytest.raises(ValueError, match="至少选择 2 个蛋白残基"):
        page._selected_residue_workflow_request(
            page._selected_flags(), tmp_path / "analysis_standalone"
        )

    page.deleteLater()


def test_interaction_only_request_is_allowed(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    _configure_page_residue_request(
        page, tmp_path, selected_keys=("residue:0", "residue:1")
    )
    page.residue_focus_panel.interaction_checkbox.setChecked(True)

    request = page._selected_residue_workflow_request(
        page._selected_flags(), tmp_path / "analysis_standalone"
    )

    assert request is not None
    assert request.metrics == ()
    assert request.analyze_interactions
    assert request.selected_keys == ("residue:0", "residue:1")
    page.deleteLater()


def test_main_run_splits_gui_only_flag_from_standard_worker_selection(
    tmp_path: Path, monkeypatch, keep_qapplication_alive,
) -> None:
    from analysis.standalone import AnalysisInputs
    from test_analysis_persistent_resume_v0627 import _ScientificProbe
    from test_analysis_single_startup_ownership import wait_until

    page = make_analysis_page(monkeypatch)
    topology, trajectory = _configure_page_residue_request(page, tmp_path)
    page._inputs = AnalysisInputs(topology=topology, trajectory=trajectory)
    page._analysis_env_ready = True
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    page.output.setText(str(tmp_path / "analysis_standalone"))
    page._apply_preset(None)
    page._checks["selected_residue_rmsd"].setChecked(True)
    captured = []
    monkeypatch.setattr("analysis.residue_selection.build_residue_catalog", lambda path: make_catalog())
    monkeypatch.setattr(
        "app.gui.main_window.StandaloneAnalysisWorker",
        lambda *a, **k: _ScientificProbe(lambda: captured.append((a, k))),
    )
    try:
        page._run()
        wait_until(keep_qapplication_alive, lambda: bool(captured) and not page.has_active_work())
        args, kwargs = captured[0]
        assert args[2] == []
        residue_request = kwargs["residue_request"]
        assert residue_request.metrics == ("rmsd",)
        assert residue_request.selected_keys == ("residue:1",)
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()
        keep_qapplication_alive.processEvents()


def test_on_done_enables_and_opens_only_existing_selected_residue_plots(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    output_dir = tmp_path / "analysis_standalone"
    plot_dir = output_dir / "selected_residues" / "plots" / "combined"
    plot_dir.mkdir(parents=True)
    plot = plot_dir / "rmsd_nm.png"
    plot.write_bytes(b"png")
    page._output_dir = output_dir
    opened = []
    monkeypatch.setattr(
        "app.gui.main_window.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )

    page._on_done(
        {
            "plots": [str(plot)],
            "csv_files": [],
            "warnings": [],
            "selected_residues": {
                "status": "numeric_complete_plots_partial",
                "plot_paths": [str(plot)],
                "warnings": ["one plot failed"],
            },
        }
    )

    assert page.open_selected_residue_plots_button.isEnabled()
    assert "数值完成、图表部分失败" in page.residue_analysis_status.text()
    assert str((output_dir / "selected_residues" / "plots").resolve()) in (
        page.log.toPlainText()
    )
    page._open_selected_residue_plots()
    assert len(opened) == 1
    assert Path(opened[0]) == (
        output_dir / "selected_residues" / "plots"
    ).resolve()
    page.deleteLater()


def test_on_done_does_not_enable_plot_button_for_missing_listed_file(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    output_dir = tmp_path / "analysis_standalone"
    unlisted = output_dir / "selected_residues" / "plots" / "old.png"
    unlisted.parent.mkdir(parents=True)
    unlisted.write_bytes(b"old")
    page._output_dir = output_dir

    page._on_done(
        {
            "plots": [],
            "csv_files": [],
            "warnings": [],
            "selected_residues": {
                "status": "complete",
                "plot_paths": [
                    str(
                        output_dir
                        / "selected_residues"
                        / "plots"
                        / "missing.svg"
                    )
                ],
                "warnings": [],
            },
        }
    )

    assert not page.open_selected_residue_plots_button.isEnabled()
    page.deleteLater()


def test_residue_selector_is_not_a_child_of_vmd_group(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)

    assert page.isAncestorOf(page.residue_focus_panel)
    assert not page.vmd_group.isAncestorOf(page.residue_focus_panel)
    assert not hasattr(page.residue_focus_panel, "apply_button")
    assert not hasattr(page.residue_focus_panel, "open_button")
    assert not hasattr(page.residue_focus_panel, "analyze_button")
    assert not hasattr(page.residue_focus_panel, "focus_mode")

    page.deleteLater()


def test_vmd_buttons_share_selector_snapshot(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    page.residue_focus_panel.set_catalog(make_catalog())
    page.residue_focus_panel.set_checked_keys(("residue:0",))

    snapshot = page._selected_residue_snapshot_for_vmd()

    assert tuple(entry.key for entry in snapshot.entries) == ("residue:0",)
    assert snapshot.focus is not None
    assert snapshot.focus.mode == "context"

    page.vmd_residue_mode.setCurrentIndex(
        page.vmd_residue_mode.findData("selected_only")
    )
    assert page._selected_residue_snapshot_for_vmd().focus.mode == "selected_only"

    page.deleteLater()


def test_vmd_and_residue_analysis_status_are_independent(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    page.vmd_residue_status.setText("VMD revision 2")

    page._on_residue_dynamics_progress("正在计算所选残基 RMSD", 25.0)

    assert page.vmd_residue_status.text() == "VMD revision 2"
    assert page.residue_analysis_status.text() == "正在计算所选残基 RMSD"

    page.deleteLater()


def test_selected_residue_workflow_forwards_metrics_and_window(
    tmp_path: Path, monkeypatch,
) -> None:
    from analysis.residue_workflow import run_selected_residue_workflow

    captured = {}
    workflow_request = make_workflow_request(tmp_path)

    def fake_session(*args, **kwargs):
        viewer = tmp_path / "viewer_full.xtc"
        viewer.write_bytes(b"viewer")
        return {"trajectory": str(viewer)}

    monkeypatch.setattr("analysis.residue_workflow.prepare_vmd_session", fake_session)
    monkeypatch.setattr(
        "analysis.residue_workflow._topology_content_fingerprint",
        lambda _path: workflow_request.topology_fingerprint,
    )
    monkeypatch.setattr(
        "analysis.residue_workflow._scan_reference",
        lambda *_args, **_kwargs: None,
    )

    def fake_run(request, **kwargs):
        captured["request"] = request
        return {"status": "complete", "plot_paths": []}

    monkeypatch.setattr("analysis.residue_workflow.run_residue_dynamics", fake_run)
    run_selected_residue_workflow(workflow_request)
    forwarded = captured["request"]
    assert forwarded.metrics == ("rmsd",)
    assert forwarded.start_ns == 10.0
    assert forwarded.end_ns == 20.0
    assert forwarded.max_analysis_frames == 500


def test_main_worker_skips_standard_pipeline_for_residue_only(
    tmp_path: Path, monkeypatch,
) -> None:
    workflow_request = make_workflow_request(tmp_path, output_dir=tmp_path, multimer_mode=True)
    stale_manifest = tmp_path / ".analysis_cache" / "analysis_manifest.json"
    stale_manifest.parent.mkdir(parents=True)
    stale_manifest.write_text('{"stale": true}', encoding="utf-8")
    standard = Mock(side_effect=AssertionError("standard pipeline must not run"))
    residue = Mock(
        return_value={
            "status": "complete",
            "plot_paths": [
                "selected_residues/plots/combined/rmsd_nm.png"
            ],
            "csv_files": [
                "selected_residues/data/selected_residue_timeseries.csv"
            ],
            "warnings": [],
            "selected_residues": [{"key": "residue:1"}],
        }
    )
    monkeypatch.setattr(
        "analysis.standalone.run_standalone_analysis", standard
    )
    monkeypatch.setattr(
        "analysis.residue_workflow.run_selected_residue_workflow", residue
    )
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(),
        tmp_path,
        [],
        0.0,
        None,
        "gmx",
        "zh",
        180,
        20,
        5000,
        1,
        False,
        residue_request=workflow_request,
        multimer_mode=True,
        aggregate_fingerprint="aggregate-test-fingerprint",
    )
    emitted = []
    failures = []
    worker.finished.connect(emitted.append)
    worker.failed.connect(failures.append)

    worker.run()

    assert failures == []
    standard.assert_not_called()
    residue.assert_called_once()
    assert emitted[0]["selected_residues"]["status"] == "complete"
    assert emitted[0]["plots"] == [
        "selected_residues/plots/combined/rmsd_nm.png"
    ]
    assert emitted[0]["csv_files"] == [
        "selected_residues/data/selected_residue_timeseries.csv"
    ]
    assert emitted[0]["multimer_mode"] is True
    assert emitted[0]["aggregate_group"] == "Multimer_Aggregate"
    assert emitted[0]["aggregate_fingerprint"] == "aggregate-test-fingerprint"
    assert emitted[0]["pbc_pipeline"] == MULTIMER_PBC_PIPELINE
    summary_path = tmp_path / "analysis_summary.json"
    assert json.loads(summary_path.read_text(encoding="utf-8")) == emitted[0]
    assert Path(emitted[0]["summary_json"]).is_file()
    assert not stale_manifest.exists()
    assert _load_complete_analysis_cache(tmp_path, "stale", {}) is None


def test_main_worker_rejects_mismatched_frozen_multimer_mode_before_all_stages(
    tmp_path: Path, monkeypatch,
) -> None:
    workflow_request = make_workflow_request(tmp_path, multimer_mode=False)
    standard = Mock(side_effect=AssertionError("standard stage must not run"))
    residue = Mock(side_effect=AssertionError("residue stage must not run"))
    big = Mock(side_effect=AssertionError("big-thesis stage must not run"))
    monkeypatch.setattr(
        "analysis.standalone.run_standalone_analysis", standard
    )
    monkeypatch.setattr(
        "analysis.residue_workflow.run_selected_residue_workflow", residue
    )
    monkeypatch.setattr(
        "analysis.big_thesis_plotting.run_big_thesis_plots", big
    )
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(),
        tmp_path,
        ["rmsd"],
        0.0,
        None,
        "gmx",
        "zh",
        180,
        20,
        5000,
        1,
        False,
        multimer_mode=True,
        residue_request=workflow_request,
        big_thesis_request=SimpleNamespace(),
    )
    failures = []
    worker.failed.connect(failures.append)

    worker.run()

    assert len(failures) == 1
    assert "多聚体设置不一致" in failures[0]
    standard.assert_not_called()
    residue.assert_not_called()
    big.assert_not_called()


def test_main_worker_runs_standard_then_residue_and_merges_warnings(
    tmp_path: Path, monkeypatch,
) -> None:
    _patch_orchestration_publication(monkeypatch)
    workflow_request = make_workflow_request(tmp_path, output_dir=tmp_path, multimer_mode=True)
    calls = []
    standard_kwargs = {}

    def standard(*_args, **kwargs):
        calls.append("standard")
        standard_kwargs.update(kwargs)
        return {
            "plots": ["standard.png"],
            "csv_files": ["standard.csv"],
            "warnings": ["standard warning"],
        }

    def residue(*_args, **_kwargs):
        calls.append("residue")
        return {
            "status": "numeric_complete_plots_partial",
            "plot_paths": ["residue.png"],
            "csv_files": ["residue.csv"],
            "warnings": ["residue warning"],
            "selected_residues": [{"key": "residue:1"}],
        }

    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_command_count", lambda *_a, **_k: 1
    )
    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_operation_plan", lambda *_a, **_k: []
    )
    monkeypatch.setattr("analysis.standalone.run_standalone_analysis", standard)
    monkeypatch.setattr(
        "analysis.residue_workflow.run_selected_residue_workflow", residue
    )
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(),
        tmp_path,
        ["rmsd"],
        0.0,
        None,
        "gmx",
        "zh",
        180,
        20,
        5000,
        1,
        False,
        multimer_mode=True,
        residue_request=workflow_request,
    )
    emitted = []
    worker.finished.connect(emitted.append)

    worker.run()

    assert calls == ["standard", "residue"]
    assert standard_kwargs["multimer_mode"] is True
    assert emitted[0]["plots"] == ["standard.png", "residue.png"]
    assert emitted[0]["csv_files"] == ["standard.csv", "residue.csv"]
    assert emitted[0]["warnings"] == ["standard warning", "residue warning"]
    assert emitted[0]["selected_residues"]["status"] == (
        "numeric_complete_plots_partial"
    )


def test_interaction_only_workflow_skips_reference_scan(
    tmp_path: Path, monkeypatch,
) -> None:
    from analysis.residue_workflow import run_selected_residue_workflow

    workflow_request = make_workflow_request(
        tmp_path, metrics=(), analyze_interactions=True
    )
    viewer = tmp_path / "viewer_full.xtc"
    viewer.write_bytes(b"viewer")
    monkeypatch.setattr(
        "analysis.residue_workflow._topology_content_fingerprint",
        lambda _path: workflow_request.topology_fingerprint,
    )
    monkeypatch.setattr(
        "analysis.residue_workflow.prepare_vmd_session",
        lambda *_args, **_kwargs: {"trajectory": str(viewer)},
    )
    reference_scan = Mock(
        side_effect=AssertionError("interaction-only must not scan reference")
    )
    monkeypatch.setattr(
        "analysis.residue_workflow._scan_reference", reference_scan
    )
    monkeypatch.setattr(
        "analysis.residue_workflow.run_residue_dynamics",
        lambda request, **_kwargs: {
            "status": "complete",
            "plot_paths": [],
            "timeseries_csv": None,
            "rmsf_csv": None,
            "warnings": [],
        },
    )

    summary = run_selected_residue_workflow(workflow_request)

    reference_scan.assert_not_called()
    assert summary["csv_files"] == []


def test_active_vmd_with_invalid_manifest_refuses_prepare(
    tmp_path: Path, monkeypatch,
) -> None:
    from analysis.residue_workflow import run_selected_residue_workflow

    manifest = tmp_path / "viewer_session.json"
    manifest.write_text("{}", encoding="utf-8")
    workflow_request = make_workflow_request(
        tmp_path,
        active_vmd_pid=123,
        active_vmd_mode="processed",
        active_vmd_signature="same-signature",
        active_vmd_manifest=manifest,
        active_vmd_topology_fingerprint=(
            str((tmp_path / "md.tpr").resolve()), 3, "test-hash"
        ),
    )
    monkeypatch.setattr(
        "analysis.residue_workflow._topology_content_fingerprint",
        lambda _path: workflow_request.topology_fingerprint,
    )
    monkeypatch.setattr(
        "analysis.residue_workflow._process_is_alive", lambda _pid: True
    )
    monkeypatch.setattr(
        "analysis.residue_workflow._session_signature",
        lambda *_args, **_kwargs: (
            "same-signature",
            {"schema_version": 1},
        ),
    )
    monkeypatch.setattr(
        "analysis.residue_workflow._valid_cached_session",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "analysis.residue_workflow.prepare_vmd_session",
        lambda *_args, **_kwargs: pytest.fail(
            "invalid active manifest must block before prepare"
        ),
    )

    with pytest.raises(ValueError, match="缓存未通过全部输出指纹校验"):
        run_selected_residue_workflow(workflow_request)


def test_main_worker_rejects_missing_standard_and_residue_request(
    tmp_path: Path,
) -> None:
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(),
        tmp_path,
        [],
        0.0,
        None,
        "gmx",
        "zh",
        180,
        20,
        5000,
        1,
        False,
    )
    failures = []
    finished = []
    worker.failed.connect(failures.append)
    worker.finished.connect(finished.append)

    worker.run()

    assert finished == []
    assert failures == ["至少选择一个普通分析或所选氨基酸分析项目。"]


def test_main_worker_rejects_non_list_merge_fields(
    tmp_path: Path, monkeypatch,
) -> None:
    workflow_request = make_workflow_request(tmp_path, output_dir=tmp_path)
    monkeypatch.setattr(
        "analysis.residue_workflow.run_selected_residue_workflow",
        lambda *_args, **_kwargs: {
            "status": "complete",
            "plot_paths": "not-a-list",
            "csv_files": None,
            "warnings": [],
        },
    )
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(),
        tmp_path,
        [],
        0.0,
        None,
        "gmx",
        "zh",
        180,
        20,
        5000,
        1,
        False,
        residue_request=workflow_request,
    )
    failures = []
    worker.failed.connect(failures.append)

    worker.run()

    assert len(failures) == 1
    assert "字段 plot_paths 必须是列表或 null" in failures[0]


def test_cached_combined_summary_does_not_duplicate_residue_suffix(
    tmp_path: Path, monkeypatch,
) -> None:
    _patch_orchestration_publication(monkeypatch)
    workflow_request = make_workflow_request(tmp_path, output_dir=tmp_path)
    cached = {
        "plots": ["standard.png"],
        "csv_files": ["standard.csv"],
        "warnings": ["standard warning"],
    }
    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_command_count", lambda *_a, **_k: 1
    )
    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_operation_plan", lambda *_a, **_k: []
    )
    monkeypatch.setattr(
        "analysis.standalone.run_standalone_analysis",
        lambda *_args, **_kwargs: cached,
    )
    monkeypatch.setattr(
        "analysis.residue_workflow.run_selected_residue_workflow",
        lambda *_args, **_kwargs: {
            "status": "complete",
            "plot_paths": ["residue.png"],
            "csv_files": ["residue.csv"],
            "warnings": ["residue warning"],
        },
    )

    def run(residue_request):
        worker = StandaloneAnalysisWorker(
            SimpleNamespace(),
            tmp_path,
            ["rmsd"],
            0.0,
            None,
            "gmx",
            "zh",
            180,
            20,
            5000,
            1,
            False,
            residue_request=residue_request,
        )
        emitted = []
        failures = []
        worker.finished.connect(emitted.append)
        worker.failed.connect(failures.append)
        worker.run()
        assert not failures, failures
        return emitted[0]

    first = run(workflow_request)
    cached = first
    second = run(workflow_request)

    assert second["plots"] == ["standard.png", "residue.png"]
    assert second["csv_files"] == ["standard.csv", "residue.csv"]
    assert second["warnings"] == ["standard warning", "residue warning"]

    cached = second
    standard_only = run(None)
    assert "selected_residues" not in standard_only
    assert standard_only["plots"] == ["standard.png"]
    assert standard_only["csv_files"] == ["standard.csv"]
    assert standard_only["warnings"] == ["standard warning"]
