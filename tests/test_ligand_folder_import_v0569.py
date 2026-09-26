"""Reviewed ligand parameter-folder discovery and GUI import regressions."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from app.gui.main_window import ProjectPage
from workflow.param_discovery import discover_ligand_parameter_sets


def _itp(path: Path, molecule: str, residue: str, names=("C1", "O1")) -> Path:
    rows = "\n".join(
        f"{index} c3 1 {residue} {name} {index} 0.0 12.0"
        for index, name in enumerate(names, 1)
    )
    path.write_text(
        f"[ moleculetype ]\n{molecule} 3\n\n[ atoms ]\n{rows}\n",
        encoding="utf-8",
    )
    return path


def _gro(path: Path, residue: str, names=("C1", "O1")) -> Path:
    rows = "\n".join(
        f"{1:5d}{residue:<5}{name:>5}{index:5d}{0.1 * index:8.3f}{0.1:8.3f}{0.1:8.3f}"
        for index, name in enumerate(names, 1)
    )
    path.write_text(
        f"{residue}\n{len(names)}\n{rows}\n1 1 1\n",
        encoding="utf-8",
    )
    return path


def _pdb(path: Path) -> Path:
    path.write_text(
        "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \n"
        "HETATM    2  C1  L01 L   1       1.000   0.000   0.000  1.00  0.00           C  \n"
        "HETATM    3  O1  L01 L   1       1.100   0.000   0.000  1.00  0.00           O  \nEND\n",
        encoding="utf-8",
    )
    return path


def test_folder_scan_returns_only_atom_compatible_parameter_sets(tmp_path: Path) -> None:
    params = tmp_path / "reviewed" / "nested"
    params.mkdir(parents=True)
    _itp(params / "ligand_GMX.itp", "MOL", "L01")
    _gro(params / "ligand_GMX.gro", "L01")
    (params / "ligand_GMX.prm").write_text("[ atomtypes ]\n", encoding="utf-8")
    _itp(params / "wrong.itp", "WRONG", "BAD", names=("C1", "N1"))
    _gro(params / "wrong.gro", "BAD", names=("N1", "C1"))

    candidates = discover_ligand_parameter_sets(tmp_path / "reviewed", "L01", aliases=["L01"])
    assert len(candidates) == 1
    selected = candidates[0]
    assert Path(selected["itp"]).name == "ligand_GMX.itp"
    assert Path(selected["gro"]).name == "ligand_GMX.gro"
    assert Path(selected["prm"]).name == "ligand_GMX.prm"
    assert selected["atom_count"] == 2
    assert selected["name_matches"] == ["L01"]


def test_folder_scan_ranks_current_residue_but_preserves_real_ambiguity(tmp_path: Path) -> None:
    _itp(tmp_path / "other.itp", "OTHER", "ABC")
    _gro(tmp_path / "other.gro", "ABC")
    _itp(tmp_path / "current.itp", "MOL", "L01")
    _gro(tmp_path / "current.gro", "L01")
    candidates = discover_ligand_parameter_sets(tmp_path, "L01")
    assert len(candidates) == 2
    assert candidates[0]["residue_name"] == "L01"
    assert candidates[1]["residue_name"] == "ABC"


def test_folder_scan_rejects_missing_or_mismatched_coordinates(tmp_path: Path) -> None:
    _itp(tmp_path / "lig.itp", "LIG", "LIG")
    _gro(tmp_path / "lig.gro", "LIG", names=("O1", "C1"))
    assert discover_ligand_parameter_sets(tmp_path, "LIG") == []
    assert discover_ligand_parameter_sets(tmp_path / "missing", "LIG") == []


def test_gui_folder_button_fills_current_ligand_files(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    source = _pdb(tmp_path / "complex.pdb")
    params = tmp_path / "ligand-parameters"
    params.mkdir()
    itp = _itp(params / "L01.itp", "L01", "L01")
    gro = _gro(params / "L01.gro", "L01")

    page = ProjectPage()
    page.input.setText(str(source))
    page._scan()
    assert page.ligand_parameter_target.currentData() is not None
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory",
        staticmethod(lambda *_args, **_kwargs: str(params)),
    )
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *_args, **_kwargs: QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *_args, **_kwargs: QMessageBox.Ok))

    page._select_ligand_parameter_folder()
    assert Path(page.ligand_itp.text()) == itp.resolve()
    assert Path(page.ligand_gro.text()) == gro.resolve()
    assert Path(page.ligand_parameter_folder.text()) == params.resolve()
    identifier = str(page.ligand_parameter_target.currentData())
    assert page.ligand_parameter_configs[identifier]["parameter_folder"] == str(params.resolve())
    page.shutdown_network_lookup()
    page.deleteLater()
    app.processEvents()


def test_each_ligand_keeps_its_own_selected_parameter_folder(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "two_ligands.pdb"
    source.write_text(
        _pdb(tmp_path / "temporary.pdb").read_text(encoding="utf-8").replace(
            "END\n",
            "HETATM    4  C1  L02 M   2       2.000   0.000   0.000  1.00  0.00           C  \n"
            "HETATM    5  O1  L02 M   2       2.100   0.000   0.000  1.00  0.00           O  \nEND\n",
        ),
        encoding="utf-8",
    )
    folders = []
    for residue in ("L01", "L02"):
        folder = tmp_path / f"params-{residue}"
        folder.mkdir()
        _itp(folder / f"{residue}.itp", residue, residue)
        _gro(folder / f"{residue}.gro", residue)
        folders.append(folder)
    choices = iter(str(path) for path in folders)
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory",
        staticmethod(lambda *_args, **_kwargs: next(choices)),
    )
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *_args, **_kwargs: QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *_args, **_kwargs: QMessageBox.Ok))

    page = ProjectPage()
    page.input.setText(str(source))
    page._scan()
    assert page.ligand_parameter_target.count() == 2
    first_id = str(page.ligand_parameter_target.itemData(0))
    second_id = str(page.ligand_parameter_target.itemData(1))
    page.ligand_parameter_target.setCurrentIndex(0)
    page._select_ligand_parameter_folder()
    page.ligand_parameter_target.setCurrentIndex(1)
    page._select_ligand_parameter_folder()
    assert page.ligand_parameter_configs[first_id]["parameter_folder"] == str(folders[0].resolve())
    assert page.ligand_parameter_configs[second_id]["parameter_folder"] == str(folders[1].resolve())
    assert Path(page.ligand_itp.text()).parent == folders[1].resolve()
    page.shutdown_network_lookup()
    page.deleteLater()
    app.processEvents()
