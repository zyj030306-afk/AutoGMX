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
        for text in ("力场 / 水模型", "体相盐 / 浓度", "附加组分类型", "附加组分", "附加组分含量"):
            assert labels.count(text) == 1
        for control in (page.water, page.salt_component, page.salt_amount):
            assert page.findChildren(type(control)).count(control) == 1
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
            "enabled": True, "component": "NaCl", "amount_mM": 150.0,
            "neutralize": True,
        }
        assert preview["environment"]["solution"]["component"] == "NH4Cl"
        assert preview["environment"]["solution"]["amount"] == 75.0
        assert "neutralize" not in preview["environment"]["solution"]

        page.forcefield.setCurrentText("charmm36-jul2022")
        # Keep the selected source visible; compatibility is a block, not a silent switch.
        assert page.solution_parameterization.currentData() == "acpype"
        assert page._solution_parameter_preflight()["status"] == "INCOMPATIBLE_FORCEFIELD"
    finally:
        page.deleteLater()


def test_organic_amber_recommends_auto_and_keeps_explicit_import():
    page = _page()
    try:
        page.solution_kind.setCurrentIndex(page.solution_kind.findData("organic-solvent"))
        assert page.solution_component.currentText() == "DMSO"
        assert page.solution_parameterization.currentData() == "acpype"
        assert page.solution_smiles.text()
        preview = page._workflow_preview_config()["environment"]["solution"]
        assert preview["parameterization"] == "acpype"
        assert preview["smiles"] == page.solution_smiles.text()
        assert page._solution_parameter_preflight()["status"] == "NEEDS_PARAMETERIZATION"
        assert "等待自动参数化" in page.solution_note.text()
        page.solution_parameterization.setCurrentIndex(page.solution_parameterization.findData("import"))
        page._solution_parameterization_selected()
        page.solution_component.setCurrentText("ethanol")
        result = page._solution_parameter_preflight()
        assert result["parameterization_mode"] == "import"
        assert result["recommended_mode"] == "acpype"
        assert "ACPYPE/GAFF2" in result["message"]
        page.solution_kind.setCurrentIndex(page.solution_kind.findData("molecular-ion"))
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
