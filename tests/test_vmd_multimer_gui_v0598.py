"""GUI regressions for AutoGMX 0.5.98 multimer VMD display."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.vmd_integration import ProteinChainDetection
from test_analysis_single_startup_ownership import wait_until


ROOT = Path(__file__).resolve().parents[1]
GUI_SOURCE = (ROOT / "app" / "gui" / "main_window.py").read_text(
    encoding="utf-8",
)


def _section(start: str, end: str) -> str:
    begin = GUI_SOURCE.index(start)
    finish = GUI_SOURCE.index(end, begin)
    return GUI_SOURCE[begin:finish]


def test_multimer_option_is_wired_through_shared_analysis_and_vmd_worker() -> None:
    worker = _section("class VmdSessionWorker(QObject):", "class AnalysisPage(QWidget):")
    startup = _section(
        "    def _start_vmd_session(\n",
        "    @Slot(str, float)\n    def _on_vmd_progress",
    )

    assert (
        'self.multimer_mode = QCheckBox(\n'
        '            "多聚体分析与显示（全部蛋白链＋配体聚合）"'
        in GUI_SOURCE
    )
    assert "self.vmd_multimer_mode = self.multimer_mode" in GUI_SOURCE
    assert "self.multimer_mode.setEnabled(not scientific_busy)" in GUI_SOURCE
    assert "viewer_multimer_mode" in worker
    assert "detected_protein_chain_count" in worker
    assert "multimer_detection_source" in worker
    assert "self.multimer_mode.isChecked()" in startup
    assert "worker.started.connect(lambda" not in startup


def test_raw_mode_contains_explicit_multimer_warning() -> None:
    startup = _section(
        "    def _start_vmd_session(\n",
        "    @Slot(str, float)\n    def _on_vmd_progress",
    )

    assert "原始轨迹不会聚合多聚体" in startup
    assert "原始模式不会执行多聚体聚合或 PBC 修复" in startup
    assert "multimer_mode = False" in startup


@pytest.fixture
def analysis_page(monkeypatch: pytest.MonkeyPatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from app.gui.main_window import AnalysisPage

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(AnalysisPage, "_check_analysis_environment", lambda _self: None)
    monkeypatch.setattr(AnalysisPage, "_scan_vmd", lambda _self: None)
    page = AnalysisPage()
    yield page
    page.deleteLater()
    app.processEvents()


def test_multimer_checkbox_has_safe_default_and_exact_explanation(analysis_page) -> None:
    assert analysis_page.multimer_mode.isChecked() is False
    assert analysis_page.multimer_mode.toolTip() == (
        "同一设置用于普通分析、所选氨基酸分析和 processed VMD："
        "按 whole → cluster(Multimer_Aggregate) → mol-center → rot+trans fit "
        "处理周期性边界；不增加链间约束，也不能单独证明多聚体保持结合。"
    )
    assert analysis_page.vmd_multimer_status.text() == "尚未检测蛋白链数量。"


def _detect_chains(page, monkeypatch, topology, detection):
    from PySide6.QtWidgets import QApplication
    from app.gui.analysis_input_reader import TopologyDiscoveryRead, topology_version

    page._inputs = SimpleNamespace(topology=topology, trajectory=None)
    monkeypatch.setattr(
        "app.gui.main_window.read_topology_discovery",
        lambda path, *_: TopologyDiscoveryRead(path, topology_version(path), detection, None, None),
    )
    page._refresh_multimer_detection()
    wait_until(QApplication.instance(), lambda: not page._topology_reader.busy)


def test_two_detected_chains_default_on_and_allow_manual_cancel(
    analysis_page,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    _detect_chains(analysis_page, monkeypatch, topology, ProteinChainDetection(2, "protein_segments"))

    assert analysis_page.vmd_multimer_mode.isChecked() is True
    assert "检测到 2 条蛋白链" in analysis_page.vmd_multimer_status.text()
    analysis_page.vmd_multimer_mode.setChecked(False)
    assert analysis_page.vmd_multimer_mode.isChecked() is False


@pytest.mark.parametrize(
    ("detection", "expected_text"),
    [
        (ProteinChainDetection(1, "protein_segments"), "检测到 1 条蛋白链，按单体分析与显示。"),
        (
            ProteinChainDetection(None, "unavailable", "unsupported TPR"),
            "未能确认蛋白链数量；可手动开启多聚体分析与显示。",
        ),
    ],
)
def test_single_or_unknown_chain_defaults_off(
    analysis_page,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    detection: ProteinChainDetection,
    expected_text: str,
) -> None:
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    _detect_chains(analysis_page, monkeypatch, topology, detection)

    assert analysis_page.vmd_multimer_mode.isChecked() is False
    assert analysis_page.vmd_multimer_status.text() == expected_text
