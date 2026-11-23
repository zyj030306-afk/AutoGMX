"""Contract checks for the V18 shell and its single existing task owners."""

from PySide6.QtCore import QPoint, QSettings
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QPushButton
import pytest

from analysis.standalone import PRESETS
from app.gui import main_window as gui


@pytest.fixture
def window(tmp_path, keep_qapplication_alive, monkeypatch):
    path = tmp_path / "settings.ini"
    monkeypatch.setattr(gui, "QSettings", lambda *_args: QSettings(str(path), QSettings.IniFormat))
    window = gui.MainWindow(start_background_checks=False)
    window.show()
    keep_qapplication_alive.processEvents()
    yield window
    window._workspace_timer.stop()
    window.close()
    window.deleteLater()
    keep_qapplication_alive.processEvents()


def test_workspace_navigation_reuses_owners_and_keeps_stop_action_reachable(window, keep_qapplication_alive):
    page = window.analysis_page
    controls = dict(page._checks)
    owners = (window.project_page, page, window.environment_page, window.console_page, window.docking_page)
    assert window.main_tabs.indexOf(page) == window._analysis_tab_index
    if window.prepared_md_page is not None:
        assert window.main_tabs.indexOf(window.prepared_md_page) >= 0
    window.resize(760, 560)
    page.stop_analysis_button.setEnabled(True)
    for button in window._navigation.findChildren(QPushButton):
        button.click()
        keep_qapplication_alive.processEvents()
        assert window.main_tabs.currentWidget() is not None
        if window.main_tabs.currentWidget() is page:
            stop = page.stop_analysis_button
            assert stop.isEnabled() and stop.isVisible()
            assert window.rect().contains(stop.mapTo(window, QPoint(0, 0)))
            assert window.rect().contains(stop.mapTo(window, stop.rect().bottomRight()))
    assert (window.project_page, window.analysis_page, window.environment_page,
            window.console_page, window.docking_page) == owners
    assert page._checks == controls
    assert set(controls) == set(gui.ANALYSIS_LABELS)
    categorized = [flag for _title, flags in gui.ANALYSIS_CATEGORIES for flag in flags]
    assert sorted(categorized) == sorted(controls)


def test_analysis_preset_selection_and_workspace_restore_only_presentation(window):
    page = window.analysis_page
    excluded = set(gui.SELECTED_RESIDUE_ANALYSIS_FLAGS) | {gui.BIG_THESIS_FLAG}
    for _label, preset in gui.ANALYSIS_PRESET_BUTTONS:
        page.preset_picker.setCurrentIndex(page.preset_picker.findData(preset))
        expected = (set(PRESETS[preset]) & set(gui.ANALYSIS_LABELS)) - excluded
        assert set(page._selected_flags()) == expected
        assert page.selected_analysis_count.text() == f"已选 {len(expected)} 项"
        page.open_workspace("inputs")
        page.open_workspace("metrics")
        assert set(page._selected_flags()) == expected
    page._checks["selected_residue_com"].setChecked(True)
    assert page.preset_picker.currentData() is None
    restored = gui.AnalysisPage(start_background_checks=False)
    assert restored.analysis_workspaces.current_key() == "metrics"
    assert not restored._checks["selected_residue_com"].isChecked()


def test_hidden_analysis_workspace_starts_scheduled_comparison(window, monkeypatch, keep_qapplication_alive):
    page = window.analysis_page
    request, datasets = object(), {}
    page.comparison_panel.auto_compare_checkbox.setChecked(True)
    page._pending_comparison_request = request
    launches = []
    monkeypatch.setattr(page, "_start_comparison", lambda req, data: launches.append((req, data)))
    window.main_tabs.setCurrentWidget(window.project_page)
    keep_qapplication_alive.processEvents()
    assert not page.isVisible()
    page._launch_scheduled_comparison(request, datasets, page._batch_generation, page._comparison_schedule_token)
    assert launches == [(request, datasets)]


def test_advanced_fold_retains_settings_and_window_close_guard(window, monkeypatch):
    page = window.project_page
    section = next(button for _index, key, button in page._advanced_sections if key == "stages")
    original = page.timestep.currentIndex()
    changed = (original + 1) % page.timestep.count()
    page.advanced_toggle.setChecked(True)
    section.setChecked(True)
    page.timestep.setCurrentIndex(changed)
    section.setChecked(False)
    assert page.timestep.isHidden()
    section.setChecked(True)
    assert page.timestep.currentIndex() == changed

    warned = []
    with monkeypatch.context() as m:
        m.setattr(page, "has_active_workflow", lambda: True)
        m.setattr(gui.QMessageBox, "warning", lambda *args: warned.append(args))
        event = QCloseEvent()
        window.closeEvent(event)
        assert not event.isAccepted() and warned


def test_result_actions_call_their_original_handlers(monkeypatch, keep_qapplication_alive):
    actions = {
        "open_analysis_report_button": "_open_analysis_report",
        "open_current_dataset_report_button": "_open_current_dataset_report",
        "open_batch_report_button": "_open_batch_report",
        "open_comparison_report_button": "_open_comparison_report",
        "open_selected_residue_plots_button": "_open_selected_residue_plots",
        "open_big_thesis_plots_button": "_open_big_thesis_plots",
        "open_output_button": "_open_output",
    }
    opened = []
    for action in actions.values():
        monkeypatch.setattr(gui.AnalysisPage, action, lambda _page, *_args, name=action: opened.append(name))
    page = gui.AnalysisPage(start_background_checks=False)
    page.open_workspace("results")
    page.show()
    keep_qapplication_alive.processEvents()
    for attr in actions:
        button = getattr(page, attr)
        assert button.isVisible() and not button.isEnabled()
        button.setEnabled(True)
        button.click()
    assert opened == list(actions.values())
    page.close()
