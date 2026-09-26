import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from app.gui.main_window import ProjectPage


@pytest.fixture
def page():
    app = QApplication.instance() or QApplication([])
    widget = ProjectPage()
    yield widget
    widget.deleteLater()
    app.processEvents()


def test_auto_acpype_keeps_mode_and_never_prompts(page, monkeypatch):
    prompted = []
    monkeypatch.setattr(
        page, "_confirm_ligand_formal_charge",
        lambda *a, **k: prompted.append(a) or pytest.fail("AUTO must not prompt"),
    )
    assert page._finalize_ligand_state_request(
        "L01", "ligand", parameterization="acpype", mode="auto", override=None,
    ) == ("auto", None)
    assert prompted == []


def test_auto_clears_a_stale_override_without_prompting(page, monkeypatch):
    monkeypatch.setattr(
        page, "_confirm_ligand_formal_charge",
        lambda *a, **k: pytest.fail("AUTO must not prompt"),
    )
    assert page._finalize_ligand_state_request(
        "L01", "ligand", parameterization="acpype", mode="auto", override=-1,
    ) == ("auto", None)


def test_explicit_override_becomes_manual_without_prompting(page, monkeypatch):
    monkeypatch.setattr(
        page, "_confirm_ligand_formal_charge",
        lambda *a, **k: pytest.fail("existing override must not re-prompt"),
    )
    assert page._finalize_ligand_state_request(
        "L01", "ligand", parameterization="acpype", mode="manual", override=0,
    ) == ("manual", 0)


def test_manual_without_override_prompts_once(page, monkeypatch):
    calls = []
    monkeypatch.setattr(
        page, "_confirm_ligand_formal_charge",
        lambda *a, **k: calls.append(a) or -1,
    )
    assert page._finalize_ligand_state_request(
        "L01", "ligand", parameterization="acpype", mode="manual", override=None,
    ) == ("manual", -1)
    assert len(calls) == 1


def test_non_acpype_is_left_untouched(page):
    assert page._finalize_ligand_state_request(
        "L01", "ligand", parameterization="import", mode="auto", override=None,
    ) == ("auto", None)
