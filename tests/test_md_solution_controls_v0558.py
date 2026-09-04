"""Merged MD solution controls and legacy neutralization compatibility."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication, QLabel

from app.gui.main_window import ProjectPage
from workflow.config import (
    default_config_path, load_yaml, salt_definition, solution_definition,
)


def _page() -> ProjectPage:
    QApplication.instance() or QApplication([])
    return ProjectPage()


def test_solution_composition_has_one_selector_for_each_scientific_role() -> None:
    page = _page()
    try:
        bulk_values = [page.salt_component.itemData(index) for index in range(page.salt_component.count())]
        assert bulk_values == ["NaCl", "KCl", None]
        assert "NH4Cl" not in [page.salt_component.itemText(index) for index in range(page.salt_component.count())]

        labels = [label.text() for label in page.findChildren(QLabel)]
        for text in ("水模型", "单原子体相盐", "体相盐浓度", "附加组分类型", "附加组分", "附加组分含量"):
            assert labels.count(text) == 1
    finally:
        page.deleteLater()


def test_nh4cl_uses_only_the_molecular_ion_control_and_can_coexist_with_bulk_salt() -> None:
    page = _page()
    try:
        page.solution_kind.setCurrentIndex(page.solution_kind.findData("molecular-ion"))
        page.solution_component.setCurrentText("NH4Cl")
        page.solution_amount.setValue(75)
        assert page.solution_parameterization.currentData() == "acpype"
        state = page._solution_ui_state()

        assert state["bulk_component"] == "NaCl"
        assert state["bulk_amount_mM"] == 150
        assert state["category"] == "ion"
        assert state["component"] == "NH4Cl"
        assert state["amount"] == 75
        assert state["molecular"] is True

        preview = page._workflow_preview_config()
        assert preview["environment"]["salt"] == {
            "component": "NaCl", "amount_mM": 150.0, "neutralize": True,
        }
        assert preview["environment"]["solution"]["component"] == "NH4Cl"
        assert preview["environment"]["solution"]["amount"] == 75.0
        assert "neutralize" not in preview["environment"]["solution"]

        page.forcefield.setCurrentText("charmm36-jul2022")
        assert page.solution_parameterization.currentData() == "import"
    finally:
        page.deleteLater()


def test_no_bulk_salt_preserves_neutralization_without_duplicate_target() -> None:
    page = _page()
    try:
        page.salt_component.setCurrentIndex(page.salt_component.findData(None))
        state = page._solution_ui_state()
        assert state["bulk_amount_mM"] == 0
        assert state["amount"] == 0
        assert state["neutralize"] is True
    finally:
        page.deleteLater()


def test_salt_is_single_neutralization_source_but_old_mirrors_remain_readable() -> None:
    conflicting = {
        "environment": {
            "salt": {"component": "KCl", "amount_mM": 80, "neutralize": False},
            "solution": {
                "category": "ion", "component": "KCl", "amount": 0,
                "unit": "mM", "incorporation": "automatic", "neutralize": True,
            },
            "ions": {"neutralize": True, "NaCl_mM": 0},
        }
    }
    assert salt_definition(conflicting)["neutralize"] is False
    assert solution_definition(conflicting)["neutralize"] is False

    old_solution_only = {
        "environment": {"solution": {
            "category": "ion", "component": "NaCl", "amount": 10,
            "unit": "mM", "incorporation": "automatic", "neutralize": False,
        }}
    }
    assert solution_definition(old_solution_only)["neutralize"] is False

    defaults = load_yaml(default_config_path())
    assert "neutralize" not in defaults["environment"]["solution"]
    assert "ions" not in defaults["environment"]
    assert salt_definition(defaults)["neutralize"] is True
    assert solution_definition(defaults)["neutralize"] is True
