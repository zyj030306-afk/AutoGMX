"""GUI surface for the RMSD reference policy (spec §17, §64)."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.gui.main_window import ProjectPage
from app.gui.restart_support import (
    RESTART_FIELDS, hydrate_restart_controls, restart_proposal,
)


def _page():
    app = QApplication.instance() or QApplication([])
    return app, ProjectPage()


def test_gui_default_is_first_analyzed_frame_not_tpr():
    app, page = _page()
    try:
        assert page.rmsd_reference_mode.currentData() == "first_analyzed_frame"
        labels = [page.rmsd_reference_mode.itemText(i)
                  for i in range(page.rmsd_reference_mode.count())]
        assert "分析区间第一帧" in labels[0]
        assert any("TPR" in label for label in labels)
    finally:
        page.deleteLater()
        app.processEvents()


def test_gui_value_reaches_the_saved_configuration():
    app, page = _page()
    try:
        config = page._workflow_preview_config(mode="template")
        assert config["analysis"]["rmsd_reference_mode"] == "first_analyzed_frame"
        index = page.rmsd_reference_mode.findData("tpr")
        page.rmsd_reference_mode.setCurrentIndex(index)
        config = page._workflow_preview_config(mode="template")
        assert config["analysis"]["rmsd_reference_mode"] == "tpr"
    finally:
        page.deleteLater()
        app.processEvents()


def test_reference_mode_is_a_restart_field():
    assert RESTART_FIELDS["rmsd_reference_mode"] == ("analysis", "rmsd_reference_mode")


def test_restart_hydration_restores_and_reproposes_the_mode(monkeypatch):
    app, page = _page()
    try:
        # restart_proposal re-validates the whole merged config, which needs a
        # real input structure; this test targets the field mapping only.
        import app.gui.restart_support as support
        monkeypatch.setattr(support, "validate_config", lambda *a, **k: None)
        baseline = {"analysis": {"rmsd_reference_mode": "tpr"}, "simulation": {}}
        displayed = hydrate_restart_controls(page, baseline)
        assert page.rmsd_reference_mode.currentData() == "tpr"
        assert displayed["rmsd_reference_mode"] == "tpr"

        page.rmsd_reference_mode.setCurrentIndex(
            page.rmsd_reference_mode.findData("first_analyzed_frame")
        )
        proposed = restart_proposal(page, baseline, displayed)
        assert proposed["analysis"]["rmsd_reference_mode"] == "first_analyzed_frame"
        assert baseline["analysis"]["rmsd_reference_mode"] == "tpr"
    finally:
        page.deleteLater()
        app.processEvents()
