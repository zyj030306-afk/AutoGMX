"""Safe ligand and GPU defaults introduced in AutoGMX 0.5.46."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

import app.gui.main_window as main_window
from app.gui.main_window import ProjectPage
from workflow.benchmark import benchmark_candidates
from workflow.config import deep_merge, default_config_path, load_yaml


def _pdb_line(
    record: str, serial: int, atom: str, residue: str, chain: str, resid: int,
    x: float, element: str,
) -> str:
    return (
        f"{record:<6}{serial:>5} {atom:^4} {residue:>3} {chain}{resid:>4}    "
        f"{x:>8.3f}{0.0:>8.3f}{0.0:>8.3f}{1.0:>6.2f}{20.0:>6.2f}          "
        f"{element:>2}\n"
    )


def _multi_ligand_pdb(path: Path) -> None:
    rows = [
        _pdb_line("ATOM", 1, "N", "ALA", "A", 1, 0.0, "N"),
        _pdb_line("ATOM", 2, "CA", "ALA", "A", 1, 0.1, "C"),
        _pdb_line("ATOM", 3, "C", "ALA", "A", 1, 0.2, "C"),
        _pdb_line("ATOM", 4, "O", "ALA", "A", 1, 0.3, "O"),
        _pdb_line("HETATM", 5, "C1", "L01", "L", 1, 1.0, "C"),
        _pdb_line("HETATM", 6, "O1", "L01", "L", 1, 1.1, "O"),
        _pdb_line("HETATM", 7, "C1", "L02", "M", 2, 2.0, "C"),
        _pdb_line("HETATM", 8, "N1", "L02", "M", 2, 2.1, "N"),
        _pdb_line("HETATM", 9, "FE", "HEM", "H", 3, 3.0, "FE"),
        _pdb_line("HETATM", 10, "NA", "NA", "I", 4, 4.0, "NA"),
        "END\n",
    ]
    path.write_text("".join(rows), encoding="utf-8")


def test_scan_selects_all_small_molecule_ligands_but_not_cofactor_or_ion(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "multi_ligand.pdb"
    _multi_ligand_pdb(source)
    page = ProjectPage()
    page.input.setText(str(source))

    page._scan()
    expected = [item.id for item in page.components if item.kind == "small-molecule ligand"]
    cofactor_ids = [item.id for item in page.components if item.kind == "cofactor"]

    assert len(expected) == 2
    assert page._ligand_ids() == expected
    assert not set(cofactor_ids) & set(page._ligand_ids())
    page.deleteLater()
    app.processEvents()


def test_user_can_uncheck_one_automatic_ligand_without_it_returning(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "multi_ligand.pdb"
    _multi_ligand_pdb(source)
    page = ProjectPage()
    page.input.setText(str(source))
    page._scan()
    initially_selected = page._ligand_ids()
    page.ligand_component.set_checked_ids({initially_selected[1]})
    page._component_selection_changed()
    assert page._ligand_ids() == [initially_selected[1]]
    gui_source = (Path(main_window.__file__).resolve()).read_text(encoding="utf-8")
    assert gui_source.count("default_selected_ligand_ids(") == 1
    page.deleteLater()
    app.processEvents()


def test_old_gpu_target_overrides_new_packaged_default() -> None:
    defaults = load_yaml(default_config_path())
    assert defaults["hardware"]["gpu_target_percent"] == 100
    merged = deep_merge(defaults, {"hardware": {"gpu_target_percent": 60}})
    assert merged["hardware"]["gpu_target_percent"] == 60


def test_gpu_priority_benchmark_candidate_uses_target_100() -> None:
    config = {"hardware": {
        "use_gpu": True,
        "gpu_target_percent": 100,
        "gpu_id": 0,
        "mpi_ranks": 1,
        "openmp_threads": 12,
    }}
    candidate = next(
        item for item in benchmark_candidates(config)
        if item.label.startswith("GPU 优先")
    )
    assert candidate.gpu_target_percent == 100


def test_cuda_detection_controls_enablement_not_numeric_default(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(main_window, "_installed_gromacs_has_cuda", lambda: False)
    page = ProjectPage()
    assert not page.gpu.isChecked()
    assert not page.gpu_target_percent.isEnabled()
    assert page.gpu_target_percent.value() == 100
    assert not page.benchmark_cuda_graphs.isChecked()
    assert not page.production_cuda_graphs.isChecked()
    assert not page.production_cuda_graphs.isEnabled()
    page.deleteLater()
    app.processEvents()


def test_verified_cuda_defaults_to_enabled_with_target_100(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(main_window, "_installed_gromacs_has_cuda", lambda: True)
    page = ProjectPage()
    assert page.gpu.isChecked()
    assert page.gpu_target_percent.isEnabled()
    assert page.gpu_target_percent.value() == 100
    assert page.benchmark_cuda_graphs.isChecked()
    assert page.production_cuda_graphs.isChecked()
    assert page.production_cuda_graphs.isEnabled()
    page.deleteLater()
    app.processEvents()
