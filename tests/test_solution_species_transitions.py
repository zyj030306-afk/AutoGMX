import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication
from app.gui.main_window import ProjectPage


@pytest.fixture
def page():
    app = QApplication.instance() or QApplication([])
    widget = ProjectPage()
    widget.solution_kind.setCurrentIndex(widget.solution_kind.findData("organic-solvent"))
    yield widget
    widget.deleteLater()
    app.processEvents()


@pytest.mark.parametrize("target,smiles", [("ethanol", "CCO"), ("custom solvent", "")])
def test_species_switch_clears_old_package(page, tmp_path, target, smiles):
    files = [tmp_path / f"dmso.{extension}" for extension in ("itp", "gro", "prm")]
    for path, field in zip(files, (page.solvent_itp, page.solvent_gro, page.solvent_prm)):
        path.write_text("user parameter")
        field.setText(str(path))
    page.solution_component.setCurrentText(target)
    assert page.solution_smiles.text() == smiles
    assert not page.solvent_itp.text() and not page.solvent_gro.text() and not page.solvent_prm.text()
    assert all(path.read_text() == "user parameter" for path in files)
    cfg = page._workflow_preview_config()["environment"]["solution"]
    assert cfg["component"] == target and cfg["smiles"] == smiles
    assert cfg["itp"] is None and cfg["gro"] is None


def test_mode_change_preserves_explicit_smiles(page):
    page.solution_smiles.setText("CS(=O)C")
    page.solution_parameterization.setCurrentIndex(page.solution_parameterization.findData("import"))
    page.solution_parameterization.setCurrentIndex(page.solution_parameterization.findData("acpype"))
    assert page.solution_smiles.text() == "CS(=O)C"


def test_category_change_does_not_leak_neutral_solvent_chemistry(page):
    page.solution_kind.setCurrentIndex(page.solution_kind.findData("molecular-ion"))
    assert page.solution_smiles.text() == "[NH4+]"
    assert page.solution_molecular_charge.value() == 1
    page.solution_kind.setCurrentIndex(page.solution_kind.findData("none"))
    assert page.solution_smiles.text() == ""
    page.solution_kind.setCurrentIndex(page.solution_kind.findData("organic-solvent"))
    assert page.solution_component.currentText() == "DMSO"
    assert page.solution_smiles.text() != "[NH4+]"


def test_alias_preserves_same_species_parameters(page):
    page.solution_component.setCurrentText("ethylene glycol")
    page.solvent_itp.setText("selected.itp")
    page.solution_component.setCurrentText("ethylene_glycol")
    assert page.solvent_itp.text() == "selected.itp"
    assert page.solution_smiles.text() == "OCCO"
