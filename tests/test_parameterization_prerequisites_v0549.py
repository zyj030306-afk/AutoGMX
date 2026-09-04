"""Parameterization must not start before its scientific conditions are reviewed."""

from __future__ import annotations

import inspect
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

import app.gui.main_window as main_window
from app.gui.main_window import ProjectPage


def _small_complex(path: Path) -> None:
    path.write_text(
        "ATOM      1  N   ALA A   1       0.000   0.000   0.000  1.00 20.00           N\n"
        "ATOM      2  CA  ALA A   1       0.100   0.000   0.000  1.00 20.00           C\n"
        "ATOM      3  C   ALA A   1       0.200   0.000   0.000  1.00 20.00           C\n"
        "ATOM      4  O   ALA A   1       0.300   0.000   0.000  1.00 20.00           O\n"
        "HETATM    5  C1  L01 L   1       1.000   0.000   0.000  1.00 20.00           C\n"
        "HETATM    6  O1  L01 L   1       1.100   0.000   0.000  1.00 20.00           O\n"
        "END\n",
        encoding="utf-8",
    )


def _page_with_complex(tmp_path: Path) -> tuple[QApplication, ProjectPage]:
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "complex.pdb"
    _small_complex(source)
    page = ProjectPage()
    page.input.setText(str(source))
    page._scan()
    return app, page


def test_parameterization_actions_require_explicit_condition_confirmation(tmp_path: Path) -> None:
    app, page = _page_with_complex(tmp_path)

    assert not page.parameterization_conditions_confirmed.isChecked()
    assert not page.parameterize_button.isEnabled()
    assert not page.ligand_auto_parameterize_button.isEnabled()
    assert not page.rcsb_button.isEnabled()
    assert not page.smiles_button.isEnabled()

    page.parameterization_conditions_confirmed.setChecked(True)
    assert page.parameterize_button.isEnabled()
    assert page.ligand_auto_parameterize_button.isEnabled()
    assert page.rcsb_button.isEnabled()
    assert page.smiles_button.isEnabled()

    page.ph.setValue(6.5)
    assert not page.parameterization_conditions_confirmed.isChecked()
    assert not page.parameterize_button.isEnabled()
    assert not page.ligand_auto_parameterize_button.isEnabled()

    page.deleteLater()
    app.processEvents()


def test_condition_gate_explains_fixed_protonation_not_constant_ph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, page = _page_with_complex(tmp_path)
    messages: list[tuple[str, str]] = []
    monkeypatch.setattr(
        main_window.QMessageBox,
        "warning",
        lambda _parent, title, message: messages.append((title, message)),
        raising=False,
    )

    assert page._require_parameterization_conditions() is False
    assert messages
    assert "pH" in messages[0][1]
    assert "固定质子化" in messages[0][1]
    assert "恒 pH" in messages[0][1]

    page.deleteLater()
    app.processEvents()


def test_rcsb_worker_receives_a_defined_user_confirmed_charge() -> None:
    source = inspect.getsource(ProjectPage._fetch_rcsb_ligand)
    assignment = source.index("net_charge = self._confirm_ligand_formal_charge")
    worker = source.index("RcsbLigandWorker(code, output_dir, config, identity, net_charge)")

    assert assignment < worker
