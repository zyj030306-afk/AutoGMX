"""VMD solvent/ion visibility GUI regressions for AutoGMX 0.5.97."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
GUI_SOURCE = (ROOT / "app" / "gui" / "main_window.py").read_text(
    encoding="utf-8",
)


def _section(start: str, end: str) -> str:
    begin = GUI_SOURCE.index(start)
    finish = GUI_SOURCE.index(end, begin)
    return GUI_SOURCE[begin:finish]


def test_visibility_option_is_wired_through_the_shared_vmd_entry_point() -> None:
    worker = _section("class VmdSessionWorker(QObject):", "class AnalysisPage(QWidget):")
    startup = _section(
        "    def _start_vmd_session(\n",
        "    @Slot(str, float)\n    def _on_vmd_progress",
    )

    assert (
        'self.vmd_show_solvent_ions = QCheckBox("打开 VMD 时显示溶剂和离子")'
        in GUI_SOURCE
    )
    assert "self.vmd_show_solvent_ions.setChecked(False)" in GUI_SOURCE
    assert "self.vmd_show_solvent_ions.setEnabled(not scientific_busy)" in GUI_SOURCE
    assert "viewer_show_solvent_and_ions" in worker
    assert "self.vmd_show_solvent_ions.isChecked()" in startup
    assert "worker.started.connect(lambda" not in startup


def test_visibility_and_autoplay_are_reported_before_and_after_launch() -> None:
    startup = _section(
        "    def _start_vmd_session(\n",
        "    @Slot(str, float)\n    def _on_vmd_progress",
    )
    completed = _section(
        "    def _on_vmd_done(self, result) -> None:",
        "    @Slot(str)\n    def _on_vmd_failed",
    )

    assert "溶剂和离子初始显示" in startup
    assert "多帧轨迹将自动播放" in startup
    assert "viewer_show_solvent_and_ions" in completed
    assert "viewer_autoplay" in completed
    assert "自动播放" in completed


def test_visibility_checkbox_defaults_to_hidden_with_exact_explanation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")

    from PySide6.QtWidgets import QApplication

    from app.gui.main_window import AnalysisPage

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(AnalysisPage, "_check_analysis_environment", lambda _self: None)
    monkeypatch.setattr(AnalysisPage, "_scan_vmd", lambda _self: None)
    page = AnalysisPage()

    assert page.vmd_show_solvent_ions.text() == "打开 VMD 时显示溶剂和离子"
    assert page.vmd_show_solvent_ions.isChecked() is False
    assert page.vmd_show_solvent_ions.toolTip() == (
        "只改变初始显示，不减少轨迹文件或内存；可在 VMD 表示列表中再次切换。"
    )

    page.deleteLater()
    app.processEvents()
