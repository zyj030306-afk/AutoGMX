"""V19 presentation contracts for the original workflow owners."""

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtWidgets import QPushButton

import pytest

from app.gui import main_window as gui
from app.gui.safe_inputs import WheelSafeDoubleSpinBox


@pytest.fixture
def window(tmp_path, keep_qapplication_alive, monkeypatch):
    settings_path = str(tmp_path / "v18-settings.ini")
    settings = QSettings(settings_path, QSettings.IniFormat)
    settings.setValue("ui/v18_analysis_workspace", "execution")
    settings.setValue("ui/v18_md_advanced/stages", True)
    settings.sync()
    monkeypatch.setattr(gui, "QSettings", lambda *_args: QSettings(settings_path, QSettings.IniFormat))
    visible = gui.MainWindow(start_background_checks=False)
    visible.resize(760, 560)
    visible.show()
    keep_qapplication_alive.processEvents()
    try:
        yield visible
    finally:
        visible._workspace_timer.stop()
        visible.close()
        visible.deleteLater()
        keep_qapplication_alive.processEvents()


def test_workspace_steps_and_shortcuts_share_original_owners(window, monkeypatch, keep_qapplication_alive):
    analysis = window.analysis_page
    md = window.project_page
    window.main_tabs.setCurrentWidget(analysis)
    assert analysis.analysis_workspaces.current_key() == "execution"
    assert analysis.analysis_steps.steps["execution"].isChecked()
    assert tuple(analysis.analysis_steps.steps) == ("inputs", "metrics", "execution", "run", "results")
    assert all(button.focusPolicy() & Qt.TabFocus for button in analysis.analysis_steps.steps.values())
    checkbox_objects = dict(analysis._checks)
    selected = analysis._selected_flags()
    monkeypatch.setattr(analysis, "_scan_vmd", lambda: pytest.fail("Navigation scanned VMD"))
    for button in window._navigation.findChildren(QPushButton):
        button.click()
        keep_qapplication_alive.processEvents()
    assert window.analysis_page is analysis
    assert window.project_page is md
    assert analysis._checks == checkbox_objects and analysis._selected_flags() == selected
    assert analysis.vmd_multimer_mode is analysis.multimer_mode
    for key in ("inputs", "metrics", "execution", "residues", "comparison", "vmd", "run", "results", "environment"):
        window._show_analysis_workspace(key)
        keep_qapplication_alive.processEvents()
        assert analysis.analysis_workspaces.current_key() == key
        assert window.rect().contains(analysis.stop_analysis_button.mapTo(window, QPoint(0, 0)))


def test_md_and_analysis_summaries_read_original_fields(window, keep_qapplication_alive):
    project = window.project_page
    window.main_tabs.setCurrentWidget(project)
    previous = project.timestep.currentIndex()
    stage = next(button for _row, key, button in project._advanced_sections if key == "stages")
    assert stage.isChecked()
    for button in project.md_section_buttons.values():
        button.click()
        keep_qapplication_alive.processEvents()
    assert project.timestep.currentIndex() == previous and stage.isChecked()
    page = window.analysis_page
    window._show_analysis_workspace("execution")
    page.start_ns.setValue(15.0)
    page.use_end.setChecked(True)
    page.end_ns.setValue(30.0)
    page.max_analysis_frames.setValue(2500)
    page.output.setText("D:/example/output")
    summary = page.analysis_setup_summary.text()
    assert "15 ns → 30 ns" in summary and "2500" in summary and "D:/example/output" in summary


def test_docking_navigation_keeps_parameters_and_fixed_safety_actions(window, keep_qapplication_alive):
    page = window.docking_page
    window.main_tabs.setCurrentWidget(page)
    assert isinstance(page.size[0], WheelSafeDoubleSpinBox)
    page.center[0].setText("27.5")
    page.exhaustiveness.setValue(64)
    for key, step in page.steps.steps.items():
        step.click()
        keep_qapplication_alive.processEvents()
        assert page.workspaces.current_key() == key
        for button in (page.start, page.stop, page.open_output):
            assert button.isVisible() and button.width() >= button.sizeHint().width()
            assert window.rect().contains(button.mapTo(window, button.rect().bottomRight()))
    assert page.center[0].text() == "27.5"
    assert page.exhaustiveness.value() == 64
    assert page.results_splitter.count() == 2


def test_active_md_can_be_located_from_another_page(window, monkeypatch):
    project = window.project_page
    with monkeypatch.context() as patch:
        patch.setattr(project, "has_active_workflow", lambda: True)
        window._workspace_timer.timeout.emit()
        assert not window.workspace_task_button.isHidden()
        active_entries = [action for action in window.workspace_task_menu.actions() if action.isVisible()]
        assert [entry.text() for entry in active_entries] == ["MD 模拟"]
        active_entries[0].trigger()
        assert window.main_tabs.currentWidget() is project
        assert project.workflow_tabs.currentIndex() == 1


def test_find_function_navigates_without_changing_parameters(window, keep_qapplication_alive):
    from PySide6.QtTest import QTest

    project = window.project_page
    project.nvt_time.setValue(222)
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window, 2000)
    QTest.keyClick(window, Qt.Key_K, Qt.ControlModifier)
    keep_qapplication_alive.processEvents()
    finder = keep_qapplication_alive.activeModalWidget()
    assert finder and finder.isVisible()
    finder.query.setText("zz_nonexistent")
    assert finder.empty.isVisible() and finder.results.count() == 0
    finder.query.setText("MD nvt")
    assert finder.results.count() == 1
    QTest.keyClick(finder.query, Qt.Key_Return)
    keep_qapplication_alive.processEvents()
    assert window.main_tabs.currentWidget() is project
    assert project.nvt_time.value() == 222 and project.nvt_time.isVisible()
    assert project.workflow_tabs.currentIndex() == 0
    window.find_workspace.click()
    keep_qapplication_alive.processEvents()
    finder = keep_qapplication_alive.activeModalWidget()
    finder.query.setText("RMSD")
    QTest.keyClick(finder.query, Qt.Key_Return)
    assert window.main_tabs.currentWidget() is window.analysis_page
    assert window.analysis_page.analysis_workspaces.current_key() == "metrics"


def test_sampling_summary_updates_for_replicas_and_sparse_output(window):
    page = window.project_page
    page.duration_unit.setCurrentIndex(page.duration_unit.findData("ps"))
    page.duration_value.setValue(2)
    page.trajectory_interval.setValue(10)
    page.replicas.setValue(4)
    assert "4 个独立重复" in page.duration_summary.text()
    assert "可能只有初始帧" in page.duration_summary.text()
    page.replicas.setValue(1)
    page.estimate_trajectory_interval.click()
    assert "合计采样" not in page.duration_summary.text()
    assert "可能只有初始帧" not in page.duration_summary.text()


def test_damaged_environment_records_allow_startup(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "RUNTIME_PREFIX", tmp_path)
    install = tmp_path / "install"
    install.mkdir()
    record = install / "installation.json"
    record.write_text("[]")
    assert "尚无可读取" in gui._installed_gromacs_summary()
    assert not gui._installed_gromacs_has_cuda()
    record.write_text('{"hardware_selection": true, "windows_gmx_proxy": "obsolete"}')
    (install / "installation-report.json").write_text('{"checks": [null]}')
    assert "版本未记录" in gui._installed_gromacs_summary()
    assert not gui._installed_gromacs_has_cuda()
