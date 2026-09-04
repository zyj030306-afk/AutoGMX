from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_gui_exposes_one_project_output_picker() -> None:
    source = (ROOT / "app/gui/main_window.py").read_text(encoding="utf-8")
    assert source.count('essential_form.addRow("项目输出目录", output_row)') == 1
    assert 'essential_form.addRow("参数化文件目录"' not in source
    assert "def _choose_parameterization_output" not in source
    assert 'return Path(self.output.text()).expanduser().resolve() / "parameterization"' in source
    assert '"parameterization_output_directory": str(parameterization_output)' not in source


def test_workflow_routes_parameterization_under_project_root() -> None:
    pipeline = (ROOT / "workflow/pipeline.py").read_text(encoding="utf-8")
    heme = (ROOT / "workflow/heme_runner.py").read_text(encoding="utf-8")
    assert 'parameterization_root = root / "parameterization"' in pipeline
    assert 'else md_root / "parameterization"' in heme
