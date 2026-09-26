from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from app.gui.main_window import ProjectPage
from workflow.config import default_config_path, load_yaml
from workflow.reporting import generate_report


def test_no_external_salt_shortcut_disables_bulk_and_extra() -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    assert page.salt_amount.value() == 150
    page._apply_no_external_salt()
    app.processEvents()
    state = page._solution_ui_state()
    assert page.no_external_salt.isChecked()
    assert state["bulk_enabled"] is False
    assert state["bulk_amount_mM"] == 0.0
    assert state["ui_category"] == "none"
    assert page.salt_neutralize.isChecked()
    page.deleteLater()
    app.processEvents()


def test_manual_solution_change_clears_shortcut() -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    page._apply_no_external_salt()
    page.solution_kind.setCurrentIndex(page.solution_kind.findData("molecular-ion"))
    app.processEvents()
    assert not page.no_external_salt.isChecked()
    page.deleteLater()
    app.processEvents()


def test_disabled_salt_is_reported_as_no_bulk_salt(tmp_path) -> None:
    config = load_yaml(default_config_path())
    config["environment"]["salt"].update({
        "enabled": False,
        "component": None,
        "amount_mM": 0,
    })
    markdown, html = generate_report(tmp_path, config)
    text = markdown.read_text(encoding="utf-8")
    assert "Bulk salt: 无体相盐（0 mM）" in text
    assert "Bulk salt: NaCl" not in text
    assert html.is_file()
