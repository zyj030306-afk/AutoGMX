"""Output-directory mode contract regression tests for AutoGMX v0.6.24."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from analysis.batch_analysis import (
    AnalysisBatchState,
    BatchItemStatus,
    BatchRunItem,
)
from analysis.comparison import ComparisonRequest
from analysis.plan import planned_metric_definitions
from analysis.scientific_identity import GEOMETRY_UNFITTED_METRICS
from analysis.scientific_identity import (
    ANALYSIS_IMPLEMENTATION_GENERATION,
    SASA_IMAGE_POLICY_ID,
    SASA_MAPPING_DESCRIPTION,
)
from analysis.standalone import ALL_ANALYSES, PRESETS
from analysis.scientific_report import (
    FIGURE_TITLES,
    FIGURE_TITLES_EN,
    _contextual_title,
    build_figure_metadata,
)
from app.gui.main_window import ANALYSIS_LABELS, SELECTED_RESIDUE_ANALYSIS_FLAGS
from selected_residue_v0601_helpers import make_analysis_page
from test_selected_residue_analysis_gui_v0601 import (
    _FakeThread, _FakeWorker, _analysis_dataset, _two_dataset_discovery,
    _configure_page_residue_request,
)


def _install_batch_discovery(page, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(page, "_refresh_multimer_detection", lambda: None)
    monkeypatch.setattr(page, "_refresh_residue_catalog", lambda: None)
    page._install_dataset_discovery(_two_dataset_discovery(tmp_path))
    page.dataset_panel.item_for_dataset("one").setCheckState(
        0, Qt.CheckState.Checked,
    )
    page._checks["rmsd"].setChecked(True)


ORDINARY_FLAGS = (
    "rmsd", "rmsf", "gyration", "sasa", "hbond", "distance", "contacts",
    "secondary_structure", "pca", "clustering", "dccm",
    "residue_contact_matrix", "free_energy_landscape", "free_energy_basins",
    "trajectory_animation",
)


@pytest.mark.parametrize("flag", ORDINARY_FLAGS)
def test_each_ordinary_checkbox_preserves_its_canonical_flag(monkeypatch, flag: str) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        for check in page._checks.values():
            check.setChecked(False)
        assert page._selected_flags() == []
        page._checks[flag].setChecked(True)
        assert page._selected_flags() == [flag]
        page._checks[flag].setChecked(False)
        assert flag not in page._selected_flags()
    finally:
        page.deleteLater()


@pytest.mark.parametrize("preset", (*PRESETS, None))
def test_preset_and_clear_follow_backend_flag_lists(monkeypatch, preset: str | None) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        assert set(ORDINARY_FLAGS) == set(ALL_ANALYSES)
        page._apply_preset(preset)
        assert set(page._selected_flags()) == set(PRESETS[preset] if preset else ())
        assert not set(page._selected_flags()) - set(ORDINARY_FLAGS)
    finally:
        page.deleteLater()


def test_selected_residue_and_big_thesis_use_dedicated_request_builders(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        _configure_page_residue_request(page, tmp_path)
        for check in page._checks.values():
            check.setChecked(False)
        for flag in SELECTED_RESIDUE_ANALYSIS_FLAGS:
            page._checks[flag].setChecked(True)
        page._checks["big_thesis_plots"].setChecked(True)
        page.big_thesis_checks["standard_rmsd"].setChecked(True)
        flags = page._selected_flags()
        residue = page._selected_residue_workflow_request(flags, tmp_path / "out")
        thesis = page._big_thesis_request(flags, tmp_path / "out")
        assert residue.metrics == tuple(SELECTED_RESIDUE_ANALYSIS_FLAGS.values())
        assert thesis.plot_standard_rmsd is True
        assert thesis.plot_standard_rmsf is False
        assert not set(flags).intersection(ALL_ANALYSES)
    finally:
        page.deleteLater()


def test_analysis_defaults_match_backend_and_scientific_identity(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        assert page.start_ns.value() == 0.0
        assert not page.use_end.isChecked()
        assert page.report_language.currentData() == "zh"
        assert page.animation_max_frames.value() == 180
        assert page.animation_fps.value() == 20
        assert page.max_analysis_frames.value() == 5000
        assert page.analysis_cpu_threads.value() >= 1
        assert not page.multimer_mode.isChecked()
        assert not page.generate_complex_only.isChecked()
        assert page.rmsd_reference_mode.currentData() == "first_analyzed_frame"
        assert ANALYSIS_IMPLEMENTATION_GENERATION == "v0.6.27-trajectory-capability-v17"
    finally:
        page.deleteLater()


def test_batch_snapshot_freezes_window_cap_cpu_animation_and_complex_mode(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page._apply_preset(None)
        page._checks["rmsd"].setChecked(True)
        page.output.setText(str(tmp_path / "batch_output"))
        page.start_ns.setValue(2.5)
        page.use_end.setChecked(True)
        page.end_ns.setValue(9.5)
        page.animation_max_frames.setValue(240)
        page.animation_fps.setValue(24)
        page.max_analysis_frames.setValue(0)
        page.analysis_cpu_threads.setValue(1)
        page.generate_complex_only.setChecked(True)
        page.multimer_mode.setChecked(True)
        job = page._build_batch_plan()[0]
        page.start_ns.setValue(0)
        page.use_end.setChecked(False)
        page.max_analysis_frames.setValue(5000)
        page.generate_complex_only.setChecked(False)
        page.multimer_mode.setChecked(False)
        assert (job.start_ns, job.end_ns) == (2.5, 9.5)
        assert (job.animation_max_frames, job.animation_fps) == (240, 24)
        assert (job.max_analysis_frames, job.analysis_cpu_threads) == (0, 1)
        assert job.generate_complex_only is True
        assert job.multimer_mode is True
        assert job.dataset.dataset_id == "one"
        assert job.standard_selection == ("rmsd",)
    finally:
        page.deleteLater()


def test_comparison_request_uses_frozen_dataset_ids_and_canonical_metric(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page.output.setText(str(tmp_path / "batch_output"))
        page.dataset_panel.item_for_dataset("two").setCheckState(
            0, Qt.CheckState.Checked,
        )
        page.comparison_panel.set_checked_dataset_ids(("one", "two"))
        plan = page._build_batch_plan()
        request = page._build_comparison_request(plan)
        assert tuple(job.dataset.dataset_id for job in plan) == ("one", "two")
        assert request.reference_dataset_id == "one"
        assert request.comparator_dataset_ids == ("two",)
        assert request.metrics == tuple(page.comparison_panel.selected_metrics())
        assert {"distance_com", "contacts_minimum_distance", "contacts_contact_count"} <= set(request.metrics)
        assert request.output_root == (tmp_path / "batch_output" / "comparison").resolve()
    finally:
        page.deleteLater()


def test_geometry_and_sasa_plan_identity_reaches_report_copy(tmp_path: Path) -> None:
    assert {"distance", "contacts", "hbond"} <= GEOMETRY_UNFITTED_METRICS
    planned = planned_metric_definitions(
        ["distance", "sasa"], index=tmp_path / "analysis.ndx",
        ligand_groups=[], capabilities={"features": {}},
        contact_cutoff_nm=0.35, contact_atom_basis="heavy-atom",
    )
    assert planned["metric_trajectory_role"]["distance"] == "geometry"
    assert planned["metric_trajectory_role"]["sasa"] == "SASAAnalysisTrajectory"
    spatial = planned["sasa_spatial_definition"]
    assert spatial["trajectory_role"] == "SASAAnalysisTrajectory"
    assert spatial["fitting_applied"] is False
    assert spatial["image_policy_id"] == SASA_IMAGE_POLICY_ID == "PER_FRAME_NEAREST_IMAGE_ASSEMBLY"
    assert spatial["mapping_description"] == SASA_MAPPING_DESCRIPTION
    assert "no fit" in planned["trajectory_lineage"]["sasa"]
    geometry_metadata = build_figure_metadata(
        {"source": "distance/receptor_ligand_l01_com.xvg", "provenance": {
            "parameters": {"trajectory_role": planned["metric_trajectory_role"]["distance"]}}},
        {"trajectory_fit_selection": "Backbone"},
    )
    assert geometry_metadata["reference"]["trajectory_preprocessing"] == (
        "周期性边界校正后的 GeometryAnalysisTrajectory；此几何测量未执行指标专属拟合"
    )
    assert "trajectory_preprocess_fit" not in geometry_metadata["selections"]
    sasa_metadata = build_figure_metadata(
        {"source": "complex_sasa.xvg", "provenance": {
            "parameters": {"sasa_spatial_definition": spatial}}},
        {},
    )
    assert sasa_metadata["reference"]["sasa_image_policy_id"] == spatial["image_policy_id"]
    assert sasa_metadata["reference"]["sasa_periodic_image_policy"] == spatial["mapping_description"]


def test_scientific_metric_labels_match_the_observables() -> None:
    assert ANALYSIS_LABELS["distance"] == "受体–配体质心距离（COM）"
    assert ANALYSIS_LABELS["contacts"] == "最小距离 / 接触数"
    assert ANALYSIS_LABELS["hbond"] == "受体–配体氢键"
    assert ANALYSIS_LABELS["rmsf"] == "RMSF 涨落分析"
    assert FIGURE_TITLES["distance"] == "受体–配体质心距离（COM）"
    assert FIGURE_TITLES["contacts"] == "受体–配体最小距离 / 接触数"
    assert FIGURE_TITLES["hbond"] == "受体–配体氢键"
    assert FIGURE_TITLES_EN["distance"] == "Receptor-ligand center-of-mass distance (COM)"
    assert _contextual_title("distance", None, {}) == (
        "所选对象–所选对象质心距离（COM）",
        "所选对象-所选对象 center-of-mass distance (COM)",
    )


def test_rmsf_tooltip_describes_receptor_and_ligand_outputs(
    monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        tooltip = page._checks["rmsf"].toolTip()
        assert "受体" in tooltip
        assert "配体" in tooltip
        assert "逐原子" in tooltip
        assert "受体对齐" in tooltip
    finally:
        page.deleteLater()


def test_label_edits_leave_machine_metric_routing_unchanged() -> None:
    assert SELECTED_RESIDUE_ANALYSIS_FLAGS["selected_residue_com"] == "com_displacement"
    assert {"distance", "contacts", "hbond"} <= GEOMETRY_UNFITTED_METRICS


def test_analysis_execution_profile_tracks_manual_frame_cap_without_recursion(
    monkeypatch,
) -> None:
    """Preset and frame-cap controls remain synchronized in both directions."""
    QApplication.instance() or QApplication([])
    page = make_analysis_page(monkeypatch)
    changes: list[tuple[str, int]] = []
    try:
        page.analysis_execution_profile.currentIndexChanged.connect(
            lambda index: changes.append(("profile", index))
        )
        page.max_analysis_frames.valueChanged.connect(
            lambda value: changes.append(("cap", value))
        )

        balanced = page.analysis_execution_profile.findData(5000)
        long_trajectory = page.analysis_execution_profile.findData(2500)
        all_frames = page.analysis_execution_profile.findData(0)
        custom = page.analysis_execution_profile.findData(None)
        assert (balanced, long_trajectory, all_frames, custom) == (0, 1, 2, 3)

        page.analysis_execution_profile.setCurrentIndex(long_trajectory)
        assert page.max_analysis_frames.value() == 2500
        page.analysis_execution_profile.setCurrentIndex(all_frames)
        assert page.max_analysis_frames.value() == 0

        page.max_analysis_frames.setValue(800)
        assert page.analysis_execution_profile.currentIndex() == custom
        assert page.analysis_execution_profile.currentData() is None

        page.max_analysis_frames.setValue(5000)
        assert page.analysis_execution_profile.currentIndex() == balanced
        assert page.max_analysis_frames.value() == 5000
        assert changes == [
            ("cap", 2500),
            ("profile", long_trajectory),
            ("cap", 0),
            ("profile", all_frames),
            ("cap", 800),
            ("cap", 5000),
        ]
    finally:
        page.deleteLater()


def test_geometry_report_copy_does_not_claim_metric_fit() -> None:
    metadata = build_figure_metadata(
        {
            "source": "distance/receptor_ligand_l01_com.xvg",
            "provenance": {"parameters": {"trajectory_role": "geometry"}},
        },
        {"trajectory_fit_selection": "Backbone"},
    )
    assert metadata["reference"]["trajectory_preprocessing"] == (
        "周期性边界校正后的 GeometryAnalysisTrajectory；此几何测量未执行指标专属拟合"
    )
    assert "trajectory_preprocess_fit" not in metadata["selections"]


def test_output_copy_tracks_single_and_batch_modes(tmp_path: Path, monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        page._paths = [tmp_path]

        assert page.output_label.text() == "输出目录（可选）"
        assert page.output.placeholderText() == (
            "留空则在第一个输入文件同级创建 analysis_standalone/"
        )
        assert page._resolved_analysis_output_dir() == (
            tmp_path / "analysis_standalone"
        )

        _install_batch_discovery(page, monkeypatch, tmp_path)
        assert page.output_label.text() == "批量分析总输出目录（必选）"
        assert page.output.placeholderText() == "请选择批量分析的总输出目录"

        page._clear_dataset_state()
        assert page.output_label.text() == "输出目录（可选）"
        assert page.output.placeholderText() == (
            "留空则在第一个输入文件同级创建 analysis_standalone/"
        )
    finally:
        page.deleteLater()


def test_batch_empty_output_is_blocked_before_worker_creation(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    warnings = []
    started = []
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page._analysis_env_ready = True
        monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
        monkeypatch.setattr(
            QMessageBox,
            "warning",
            lambda *_args: warnings.append(_args[2]),
        )
        monkeypatch.setattr(
            page, "_start_batch", lambda *_args: started.append(True),
        )

        page._run()

        assert started == []
        assert warnings == ["请选择批量分析的总输出目录。"]
    finally:
        page.deleteLater()


def test_batch_explicit_output_reaches_batch_start(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    started = []
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page._analysis_env_ready = True
        monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
        page.output.setText(str(tmp_path / "batch_output"))
        monkeypatch.setattr(
            page,
            "_start_batch",
            lambda plan, comparison_request: started.append(
                (plan, comparison_request)
            ),
        )

        page._run()

        assert len(started) == 1
        assert len(started[0][0]) == 1
        assert started[0][0][0].output_dir.parent == (
            tmp_path / "batch_output"
        ).resolve()
    finally:
        page.deleteLater()


def _comparison_results(tmp_path: Path, reference_status="succeeded", comparator_status="succeeded"):
    return {
        "ref": SimpleNamespace(
            dataset_id="ref", label="Reference", output_dir=tmp_path / "ref",
            status=reference_status,
        ),
        "cmp": SimpleNamespace(
            dataset_id="cmp", label="Comparator", output_dir=tmp_path / "cmp",
            status=comparator_status,
        ),
    }


def _prepare_finalizable_batch(
    page, tmp_path: Path, request, statuses, dataset_ids=("ref", "cmp"),
) -> None:
    jobs = tuple(
        SimpleNamespace(
            dataset=SimpleNamespace(dataset_id=dataset_id, label=dataset_id),
            output_dir=tmp_path / dataset_id,
            details={},
            big_thesis_request=None,
        )
        for dataset_id in dataset_ids
    )
    state = AnalysisBatchState.create(tuple(
        BatchRunItem(job.dataset.dataset_id, job.dataset.label, job.output_dir)
        for job in jobs
    ))
    for status in statuses:
        assert state.begin_next() is not None
        state.finish_current(status)
    page._batch_state = state
    page._batch_jobs = jobs
    page._batch_jobs_by_id = {job.dataset.dataset_id: job for job in jobs}
    page._pending_comparison_request = request


def test_manual_comparison_click_uses_completed_snapshot(tmp_path: Path, monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    started = []
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page.comparison_panel.set_checked_dataset_ids(("one", "two"))
        assert not page.comparison_panel.run_comparison_button.isEnabled()
        _prepare_finalizable_batch(
            page, tmp_path, None,
            (BatchItemStatus.SUCCEEDED, BatchItemStatus.SUCCEEDED),
            dataset_ids=("one", "two"),
        )
        monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)
        page._finalize_batch()
        page.comparison_panel.set_system_color("one", "#112233")
        monkeypatch.setattr(page, "_start_comparison", lambda request, datasets: started.append((request, datasets)))
        assert page.comparison_panel.run_comparison_button.isEnabled()
        page.comparison_panel.run_comparison_button.click()
        assert len(started) == 1
        request, datasets = started[0]
        assert isinstance(request, ComparisonRequest)
        assert request.reference_dataset_id == "one"
        assert request.comparator_dataset_ids == ("two",)
        assert request.output_root == tmp_path / "comparison"
        assert request.color_for("one") == "#112233"
        assert set(datasets) == {"one", "two"}
        assert all(record.status == "succeeded" for record in datasets.values())
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


@pytest.mark.parametrize("invalid", ("reference_failed", "comparator_failed", "no_metrics", "analysis_active", "residue_active", "comparison_active"))
def test_manual_comparison_disabled_for_unavailable_state(tmp_path: Path, monkeypatch, invalid: str) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page.comparison_panel.set_checked_dataset_ids(("one", "two"))
        statuses = (
            BatchItemStatus.FAILED if invalid == "reference_failed" else BatchItemStatus.SUCCEEDED,
            BatchItemStatus.FAILED if invalid == "comparator_failed" else BatchItemStatus.SUCCEEDED,
        )
        _prepare_finalizable_batch(page, tmp_path, None, statuses, dataset_ids=("one", "two"))
        monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)
        page._finalize_batch()
        if invalid == "no_metrics":
            for row in range(page.comparison_panel.metrics_list.count()):
                page.comparison_panel.metrics_list.item(row).setCheckState(Qt.CheckState.Unchecked)
        elif invalid == "analysis_active":
            page._batch_active = True
        elif invalid == "residue_active":
            page._residue_dynamics_thread = object()
        elif invalid == "comparison_active":
            page._comparison_thread = object()
        page._update_manual_comparison_button()
        assert not page.comparison_panel.run_comparison_button.isEnabled()
        if invalid == "residue_active":
            page._residue_dynamics_finished()
            assert page.comparison_panel.run_comparison_button.isEnabled()
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


def test_manual_comparison_requires_every_selected_completed_result(tmp_path: Path, monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    started = []
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        _prepare_finalizable_batch(
            page, tmp_path, None,
            (BatchItemStatus.SUCCEEDED, BatchItemStatus.SUCCEEDED),
            dataset_ids=("one", "two"),
        )
        monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)
        page._finalize_batch()
        existing = page.comparison_panel._datasets
        page.comparison_panel.set_datasets((*existing, _analysis_dataset(tmp_path, "three", "replica_3")))
        page.comparison_panel.set_checked_dataset_ids(("one", "two", "three"))
        monkeypatch.setattr(page, "_start_comparison", lambda *_args: started.append(True))
        page._update_manual_comparison_button()
        assert not page.comparison_panel.run_comparison_button.isEnabled()
        page._run_manual_comparison()
        assert started == []
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


def test_auto_comparison_non_start_reasons_prioritize_auto_switch(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    request = ComparisonRequest("ref", ("cmp",), ("rmsd",), tmp_path / "comparison")
    try:
        page.comparison_panel.auto_compare_checkbox.setChecked(False)
        code, text = page._comparison_non_start_reason(
            request, _comparison_results(tmp_path, reference_status="failed"), True,
        )
        assert code == "auto_disabled"
        assert text == "比较已配置，但未启用‘自动比较’；本次分析完成后未自动运行比较。"

        page.comparison_panel.auto_compare_checkbox.setChecked(True)
        assert page._comparison_non_start_reason(
            request, _comparison_results(tmp_path), True,
        )[0] == "batch_stopped"
        assert page._comparison_non_start_reason(request, {"cmp": object()}, False)[0] == "reference_missing"
        assert page._comparison_non_start_reason(
            request, _comparison_results(tmp_path, reference_status="failed"), False,
        )[0] == "reference_failed"
        assert page._comparison_non_start_reason(
            request, _comparison_results(tmp_path, comparator_status="failed"), False,
        )[0] == "ANALYSIS_FAILED"
        assert page._comparison_non_start_reason(
            request, _comparison_results(tmp_path, comparator_status="pending"), False,
        )[0] == "comparator_unready"
        assert page._comparison_non_start_reason(
            request, {"ref": _comparison_results(tmp_path)["ref"]}, False,
        )[0] == "comparator_unready"
        page._comparison_thread = object()
        page._comparison_status = "running"
        assert page._comparison_non_start_reason(
            request, _comparison_results(tmp_path), False,
        )[0] == "comparison_running"
    finally:
        page.deleteLater()


def test_auto_comparison_off_reports_clear_reason_without_starting(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    started = []
    request = ComparisonRequest("ref", ("cmp",), ("rmsd",), tmp_path / "comparison")
    try:
        _prepare_finalizable_batch(
            page, tmp_path, request,
            (BatchItemStatus.SUCCEEDED, BatchItemStatus.SUCCEEDED),
        )
        page.comparison_panel.auto_compare_checkbox.setChecked(False)
        monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)
        monkeypatch.setattr(page, "_start_comparison", lambda *_args: started.append(True))

        page._finalize_batch()

        assert started == []
        assert page._comparison_status == "unavailable"
        assert page.stage_label.text() == (
            "比较未启动：比较已配置，但未启用‘自动比较’；本次分析完成后未自动运行比较。"
        )
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


@pytest.mark.parametrize(
    ("comparator_status", "expected_code"),
    [
        (BatchItemStatus.FAILED, "ANALYSIS_FAILED"),
        (BatchItemStatus.CANCELLED, "comparator_unready"),
    ],
)
def test_finalized_comparison_distinguishes_failed_comparator_analysis(
    tmp_path: Path, monkeypatch, comparator_status, expected_code: str,
) -> None:
    page = make_analysis_page(monkeypatch)
    request = ComparisonRequest("ref", ("cmp",), ("rmsd",), tmp_path / "comparison")
    try:
        _prepare_finalizable_batch(
            page, tmp_path, request,
            (BatchItemStatus.SUCCEEDED, comparator_status),
        )
        page.comparison_panel.auto_compare_checkbox.setChecked(True)
        monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)

        page._finalize_batch()

        assert page._comparison_status == "unavailable"
        assert page._comparison_non_start_reason_code == expected_code
        assert "Comparator" in page.stage_label.text()
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


def test_successful_comparator_still_starts_comparison_with_failed_peer(
    tmp_path: Path, monkeypatch,
) -> None:
    from app.gui import main_window

    page = make_analysis_page(monkeypatch)
    callbacks, started = [], []
    request = ComparisonRequest(
        "ref", ("good", "failed"), ("rmsd",), tmp_path / "comparison",
    )
    try:
        _prepare_finalizable_batch(
            page, tmp_path, request,
            (
                BatchItemStatus.SUCCEEDED,
                BatchItemStatus.SUCCEEDED,
                BatchItemStatus.FAILED,
            ),
            dataset_ids=("ref", "good", "failed"),
        )
        page.comparison_panel.auto_compare_checkbox.setChecked(True)
        monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)
        monkeypatch.setattr(page, "isVisible", lambda: True)
        monkeypatch.setattr(
            main_window.QTimer, "singleShot", lambda _ms, callback: callbacks.append(callback),
        )
        monkeypatch.setattr(
            page, "_start_comparison", lambda frozen_request, datasets: started.append((frozen_request, datasets)),
        )

        page._finalize_batch()

        assert len(callbacks) == 1
        callbacks.pop()()
        assert started[0][0] is request
        assert started[0][1]["good"].status == "succeeded"
        assert started[0][1]["failed"].status == "failed"
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


def test_comparison_configuration_failure_reaches_batch_completion_status(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        _prepare_finalizable_batch(
            page, tmp_path, None,
            (BatchItemStatus.SUCCEEDED, BatchItemStatus.SUCCEEDED),
        )
        page._comparison_configuration_error = "比较配置无效"
        monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)

        page._finalize_batch()

        assert page._comparison_status == "unavailable"
        assert page._comparison_non_start_reason_code == "COMPARISON_CONFIGURATION_FAILED"
        assert page.stage_label.text() == "比较未启动：比较配置无效。"
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


def test_batch_completion_distinguishes_comparison_not_configured(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        _prepare_finalizable_batch(
            page, tmp_path, None,
            (BatchItemStatus.SUCCEEDED, BatchItemStatus.SUCCEEDED),
        )
        monkeypatch.setattr(page, "_write_batch_summaries", lambda: None)

        page._finalize_batch()

        assert page._comparison_status == "unavailable"
        assert page._comparison_non_start_reason_code == "COMPARISON_NOT_CONFIGURED"
        assert page.stage_label.text() == "比较未启动：未配置比较请求。"
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


def test_batch_run_preserves_comparison_request_construction_error(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    warnings, started = [], []
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page._analysis_env_ready = True
        monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
        page.output.setText(str(tmp_path / "batch_output"))
        monkeypatch.setattr(
            page, "_build_comparison_request",
            lambda _plan: (_ for _ in ()).throw(ValueError("比较配置无效")),
        )
        monkeypatch.setattr(
            QMessageBox, "warning", lambda *_args: warnings.append(_args[2]),
        )
        monkeypatch.setattr(
            page, "_start_batch",
            lambda plan, request, error=None: started.append((plan, request, error)),
        )

        page._run()

        assert warnings == ["比较配置无效"]
        assert len(started) == 1
        assert started[0][1:] == (None, "比较配置无效")
    finally:
        page.deleteLater()


@pytest.mark.parametrize("mode", ("first_analyzed_frame", "tpr"))
def test_standalone_reference_mode_is_frozen_for_batch_worker(
    tmp_path: Path, monkeypatch, mode: str,
) -> None:
    from app.gui import main_window

    page = make_analysis_page(monkeypatch)
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page.output.setText(str(tmp_path / "batch_output"))
        page.rmsd_reference_mode.setCurrentIndex(
            page.rmsd_reference_mode.findData(mode)
        )
        plan = page._build_batch_plan()
        assert len(plan) == 1
        assert plan[0].rmsd_reference_mode == mode
        other = "tpr" if mode == "first_analyzed_frame" else "first_analyzed_frame"
        page.rmsd_reference_mode.setCurrentIndex(
            page.rmsd_reference_mode.findData(other)
        )
        _FakeThread.instances = []
        _FakeWorker.instances = []
        monkeypatch.setattr(main_window, "QThread", _FakeThread)
        monkeypatch.setattr(main_window, "StandaloneAnalysisWorker", _FakeWorker)
        page._start_batch(plan)
        assert _FakeWorker.instances[0].kwargs["rmsd_reference_mode"] == mode
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


@pytest.mark.parametrize("mode", ("first_analyzed_frame", "tpr"))
def test_standalone_reference_mode_reaches_single_worker(
    tmp_path: Path, monkeypatch, mode: str, keep_qapplication_alive,
) -> None:
    from app.gui import main_window
    from analysis import standalone
    from test_analysis_persistent_resume_v0627 import _page, _ScientificProbe, _wait_until

    page = make_analysis_page(monkeypatch)
    try:
        assert [
            (page.rmsd_reference_mode.itemText(i), page.rmsd_reference_mode.itemData(i))
            for i in range(page.rmsd_reference_mode.count())
        ] == [
            ("分析区间第一帧（推荐）", "first_analyzed_frame"),
            ("TPR 参考结构", "tpr"),
        ]
        page._analysis_env_ready = True
        monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
        page._inputs = _page(tmp_path)._inputs
        page._paths = [tmp_path]
        page.output.setText(str(tmp_path / "analysis_standalone"))
        page._checks["rmsd"].setChecked(True)
        page.rmsd_reference_mode.setCurrentIndex(
            page.rmsd_reference_mode.findData(mode)
        )
        captured = []
        monkeypatch.setattr(standalone, 'choose_analysis_sampling',
                            lambda *a, **k: {'selected_interval_frames': 100})
        monkeypatch.setattr(main_window, "StandaloneAnalysisWorker",
                            lambda *a, **k: _ScientificProbe(lambda: captured.append(k)))
        page._run()
        _wait_until(keep_qapplication_alive, lambda: bool(captured) and not page.has_active_work())
        assert len(captured) == 1
        assert captured[0]["rmsd_reference_mode"] == mode
    finally:
        page._analysis_log_timer.stop()
        page._analysis_eta_timer.stop()
        page.deleteLater()


def test_standalone_reference_mode_rejects_invalid_selection_before_batch_plan(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page.output.setText(str(tmp_path / "batch_output"))
        page.rmsd_reference_mode.addItem("invalid", "invalid")
        page.rmsd_reference_mode.setCurrentIndex(
            page.rmsd_reference_mode.findData("invalid")
        )
        with pytest.raises(ValueError, match="RMSD"):
            page._build_batch_plan()
    finally:
        page.deleteLater()


def test_standalone_reference_mode_rejects_invalid_single_selection(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    warnings = []
    try:
        page._analysis_env_ready = True
        monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
        page._inputs = SimpleNamespace(runnable=lambda: (True, []))
        page._checks["rmsd"].setChecked(True)
        page.rmsd_reference_mode.addItem("invalid", "invalid")
        page.rmsd_reference_mode.setCurrentIndex(
            page.rmsd_reference_mode.findData("invalid")
        )
        monkeypatch.setattr(
            QMessageBox, "warning", lambda *_args: warnings.append(_args[2]),
        )
        page._run()
        assert warnings == ["请选择有效的 RMSD 参考构象。"]
        assert page._thread is None
    finally:
        page.deleteLater()


def test_standalone_worker_passes_tpr_explicitly_to_backend(
    tmp_path: Path, monkeypatch,
) -> None:
    from app.gui.main_window import StandaloneAnalysisWorker
    import analysis.standalone as standalone

    captured = []
    monkeypatch.setattr(
        standalone, "estimate_analysis_command_count", lambda *_a, **_k: 1,
    )
    monkeypatch.setattr(
        standalone, "estimate_analysis_operation_plan", lambda *_a, **_k: [],
    )
    monkeypatch.setattr(
        standalone, "run_standalone_analysis",
        lambda *_a, **kwargs: captured.append(kwargs) or {"warnings": []},
    )
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(), tmp_path, ["rmsd"], 0.0, None, "gmx", "zh",
        180, 20, 5000, 1, False, rmsd_reference_mode="tpr",
    )
    failures = []
    worker.failed.connect(failures.append)
    worker.run()
    assert failures == []
    assert captured[0]["rmsd_reference_mode"] == "tpr"


def test_standalone_worker_rejects_invalid_reference_mode(tmp_path: Path) -> None:
    from app.gui.main_window import StandaloneAnalysisWorker

    with pytest.raises(ValueError, match="RMSD"):
        StandaloneAnalysisWorker(
            SimpleNamespace(), tmp_path, ["rmsd"], 0.0, None, "gmx", "zh",
            180, 20, 5000, 1, False, rmsd_reference_mode="invalid",
        )


def test_tpr_backend_failure_is_reported_without_fallback(
    tmp_path: Path, monkeypatch,
) -> None:
    from app.gui.main_window import StandaloneAnalysisWorker
    import analysis.standalone as standalone

    calls = []
    monkeypatch.setattr(
        standalone, "estimate_analysis_command_count", lambda *_a, **_k: 1,
    )
    monkeypatch.setattr(
        standalone, "estimate_analysis_operation_plan", lambda *_a, **_k: [],
    )

    def fail_missing_tpr(*_args, **kwargs):
        calls.append(kwargs["rmsd_reference_mode"])
        raise standalone.StandaloneAnalysisError("TPR 参考坐标不可用")

    monkeypatch.setattr(standalone, "run_standalone_analysis", fail_missing_tpr)
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(), tmp_path, ["rmsd"], 0.0, None, "gmx", "zh",
        180, 20, 5000, 1, False, rmsd_reference_mode="tpr",
    )
    failures = []
    worker.failed.connect(failures.append)
    worker.run()
    assert calls == ["tpr"]
    assert failures == ["TPR 参考坐标不可用"]
