"""Opening a project must restore the RMSD reference control (spec §42–§47)."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from app.gui.main_window import ProjectPage


@pytest.fixture
def page():
    app = QApplication.instance() or QApplication([])
    widget = ProjectPage()
    yield widget
    for timer in widget.findChildren(type(widget._workflow_stop_fallback)):
        timer.stop()
    widget.deleteLater()
    app.processEvents()


def test_open_tpr_project_shows_tpr(page):
    page.hydrate_analysis_controls({"analysis": {"rmsd_reference_mode": "tpr"}})
    assert page.rmsd_reference_mode.currentData() == "tpr"


def test_open_first_frame_project_shows_first_frame(page):
    page.hydrate_analysis_controls(
        {"analysis": {"rmsd_reference_mode": "first_analyzed_frame"}})
    assert page.rmsd_reference_mode.currentData() == "first_analyzed_frame"


def test_legacy_project_without_setting_uses_execution_default(page):
    page.hydrate_analysis_controls({"analysis": {}})
    assert page.rmsd_reference_mode.currentData() == "first_analyzed_frame"
    page.hydrate_analysis_controls({})
    assert page.rmsd_reference_mode.currentData() == "first_analyzed_frame"


def test_unrelated_save_preserves_a_stored_tpr_policy(page):
    """Spec §45: the accidental-overwrite guard."""
    page.hydrate_analysis_controls({"analysis": {"rmsd_reference_mode": "tpr"}})
    # Simulate the user changing an unrelated setting and saving.
    page.replicas.setValue(5)
    saved = page._workflow_preview_config(mode="template")
    assert saved["analysis"]["rmsd_reference_mode"] == "tpr"
    assert saved["simulation"]["replicas"] == 5


def test_unrelated_save_preserves_a_stored_first_frame_policy(page):
    page.hydrate_analysis_controls(
        {"analysis": {"rmsd_reference_mode": "first_analyzed_frame"}})
    page.replicas.setValue(2)
    saved = page._workflow_preview_config(mode="template")
    assert saved["analysis"]["rmsd_reference_mode"] == "first_analyzed_frame"


def test_unrecognised_stored_value_is_surfaced_not_silently_rewritten(page):
    """A config we do not understand must be visible, not quietly replaced."""
    page.hydrate_analysis_controls({"analysis": {"rmsd_reference_mode": "tpr_legacy"}})
    assert page.rmsd_reference_mode.currentData() == "tpr_legacy"
    saved = page._workflow_preview_config(mode="template")
    assert saved["analysis"]["rmsd_reference_mode"] == "tpr_legacy"


def test_hydration_does_not_fire_change_signals(page):
    fired = []
    page.rmsd_reference_mode.currentIndexChanged.connect(lambda _: fired.append(1))
    page.hydrate_analysis_controls({"analysis": {"rmsd_reference_mode": "tpr"}})
    assert fired == []
    assert page.rmsd_reference_mode.currentData() == "tpr"


def test_gui_hydration_matches_config_round_trip(page):
    """open → hydrate → save must be a fixed point for the policy."""
    for mode in ("tpr", "first_analyzed_frame"):
        page.hydrate_analysis_controls({"analysis": {"rmsd_reference_mode": mode}})
        saved = page._workflow_preview_config(mode="template")
        assert saved["analysis"]["rmsd_reference_mode"] == mode
