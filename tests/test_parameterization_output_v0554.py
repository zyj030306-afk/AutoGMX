"""Legacy module retained for unified project-output compatibility."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from app.gui.main_window import ProjectPage


def test_parameterization_output_is_derived_under_the_selected_project(
    tmp_path: Path,
) -> None:
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "complex.pdb"
    source.write_text("END\n", encoding="utf-8")
    page = ProjectPage()
    page.input.setText(str(source))
    chosen = tmp_path / "project"
    page.output.setText(str(chosen))
    assert page._parameterization_base_dir() == (chosen / "parameterization").resolve()
    page.shutdown_network_lookup()
    page.deleteLater()
    app.processEvents()


def test_parameterization_has_no_second_output_picker() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    assert 'essential_form.addRow("参数化文件目录"' not in source
    assert source.count('essential_form.addRow("项目输出目录", output_row)') == 1
    assert source.count("self._parameterization_base_dir()") >= 4
    assert '"parameterization_output_directory": str(parameterization_output)' not in source
