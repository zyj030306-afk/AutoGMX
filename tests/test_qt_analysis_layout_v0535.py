"""Actual offscreen Qt checks for the responsive standalone-analysis page."""

from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from app.gui.main_window import AnalysisPage


@pytest.mark.parametrize(
    ("width", "height", "expected_columns"),
    [(1920, 1080, 4), (1120, 900, 3), (760, 650, 2)],
)
def test_analysis_page_reflows_without_horizontal_clipping(
    width: int,
    height: int,
    expected_columns: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(AnalysisPage, "_check_analysis_environment", lambda _self: None)
    monkeypatch.setattr(AnalysisPage, "_scan_vmd", lambda _self: None)
    page = AnalysisPage()
    page.open_workspace("metrics")
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setWidget(page)
    scroll.resize(width, height)
    scroll.show()
    app.processEvents()

    group = page.analysis_checks_group
    group.reflow_for_width(scroll.viewport().width())
    app.processEvents()
    section = page.analysis_workspaces.scroll_for("metrics")
    assert section.horizontalScrollBar().maximum() == 0
    assert group.isVisible()
    assert group._columns == expected_columns
    oversized = [
        (
            type(widget).__name__,
            getattr(widget, "text", lambda: "")(),
            widget.minimumSizeHint().width(),
            widget.sizeHint().width(),
        )
        for widget in page.findChildren(QWidget)
        if widget.minimumSizeHint().width() > scroll.viewport().width() - 48
    ]
    layout_widths = [
        (index, page.layout().itemAt(index).minimumSize().width(),
         page.layout().itemAt(index).sizeHint().width())
        for index in range(page.layout().count())
    ]
    assert scroll.horizontalScrollBar().maximum() == 0, {
        "page_minimum": page.minimumSizeHint().width(),
        "children": oversized,
        "widest_layout_item": max(layout_widths, key=lambda item: item[1]),
    }
    assert group.minimumHeight() >= group.sizeHint().height()
    assert all(check.height() >= check.sizeHint().height() for check in page._checks.values())
    assert page.detected.minimumHeight() >= 110
    assert page.log.minimumHeight() >= 160

    scroll.close()
    page.deleteLater()
    app.processEvents()


def test_analysis_eta_and_status_only_progress_render_correctly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(AnalysisPage, "_check_analysis_environment", lambda _self: None)
    monkeypatch.setattr(AnalysisPage, "_scan_vmd", lambda _self: None)
    page = AnalysisPage()
    now = time.monotonic()
    page._analysis_started_monotonic = now - 10.0
    page._analysis_progress_percent = 32.8
    page._on_analysis_timing({
        "event": "started",
        "operation": "sasa",
        "remaining_seconds": 120.0,
        "recorded_monotonic": now,
        "confidence": "medium",
    })
    assert "置信度 中" in page.analysis_timing.text()

    page._on_progress(
        "重型分析共享加速轨迹：PCA、聚类、DCCM 与残基距离矩阵共同使用 1000 帧",
        -1.0,
    )
    assert page._analysis_progress_percent == 32.8
    assert page.progress.value() == 328

    page._analysis_progress_percent = 100.0
    page._update_analysis_timing()
    assert "已完成" in page.analysis_timing.text()
    page.deleteLater()
    app.processEvents()
