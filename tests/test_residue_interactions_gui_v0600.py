"""GUI contracts for opt-in selected-residue interaction analysis."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import inspect
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from analysis.residue_selection import ResidueCatalog, ResidueCatalogEntry
from analysis.residue_dynamics import ReferenceFrameRequest
from app.gui.residue_focus import ResidueFocusPanel


def _entry(index: int, chain: str, resid: int) -> ResidueCatalogEntry:
    return ResidueCatalogEntry(
        key=f"residue:{index}",
        chain_label=chain,
        segid=chain,
        chain_id=chain,
        resid=resid,
        insertion_code="",
        resname="MET",
        residue_index=index,
        atom_indices=(index * 3, index * 3 + 1, index * 3 + 2),
        heavy_atom_indices=(index * 3, index * 3 + 1),
        atom_names=("N", "CA", "H"),
        atom_masses=(14.0, 12.0, 1.0),
        dihedrals=(),
    )


def _catalog_two_chains() -> ResidueCatalog:
    return ResidueCatalog(
        entries=(_entry(0, "A", 45), _entry(1, "B", 45)),
        topology_atom_count=6,
        chain_source="segid",
    )


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def panel(app):
    widget = ResidueFocusPanel()
    yield widget
    widget.deleteLater()
    app.processEvents()


def test_interaction_checkbox_is_default_off_and_requires_two_selected(
    panel: ResidueFocusPanel,
) -> None:
    panel.set_catalog(_catalog_two_chains())

    assert panel.interaction_checkbox.isChecked() is False
    assert panel.interaction_checkbox.isEnabled() is False

    panel.set_checked_keys(("residue:0", "residue:1"))
    assert panel.interaction_checkbox.isEnabled() is True
    assert panel.snapshot().analyze_interactions is False

    panel.interaction_checkbox.setChecked(True)
    snapshot = panel.snapshot()
    assert snapshot.analyze_interactions is True
    assert tuple(entry.key for entry in snapshot.entries) == (
        "residue:0",
        "residue:1",
    )


def test_falling_below_two_clears_only_interaction_option(
    panel: ResidueFocusPanel,
) -> None:
    panel.set_catalog(_catalog_two_chains())
    panel.set_checked_keys(("residue:0", "residue:1"))
    panel.interaction_checkbox.setChecked(True)

    panel.set_checked_keys(("residue:0",))

    assert panel.interaction_checkbox.isChecked() is False
    assert panel.interaction_checkbox.isEnabled() is False
    assert panel.snapshot().focus is not None
    assert not hasattr(panel, "analyze_button")
    assert panel.snapshot().analyze_interactions is False


def test_busy_disables_checkbox_without_changing_valid_value(
    panel: ResidueFocusPanel,
) -> None:
    panel.set_catalog(_catalog_two_chains())
    panel.set_checked_keys(("residue:0", "residue:1"))
    panel.interaction_checkbox.setChecked(True)

    panel.set_busy(True)
    assert panel.interaction_checkbox.isEnabled() is False
    assert panel.interaction_checkbox.isChecked() is True
    assert panel.snapshot().analyze_interactions is True

    panel.set_busy(False)
    assert panel.interaction_checkbox.isEnabled() is True
    assert panel.interaction_checkbox.isChecked() is True


def test_clear_catalog_restores_interaction_default(
    panel: ResidueFocusPanel,
) -> None:
    panel.set_catalog(_catalog_two_chains())
    panel.set_checked_keys(("residue:0", "residue:1"))
    panel.interaction_checkbox.setChecked(True)

    panel.clear_catalog()

    assert panel.interaction_checkbox.isChecked() is False
    assert panel.interaction_checkbox.isEnabled() is False
    assert panel.snapshot().analyze_interactions is False


def test_snapshot_freezes_interaction_choice_on_gui_thread(
    panel: ResidueFocusPanel,
) -> None:
    panel.set_catalog(_catalog_two_chains())
    panel.set_checked_keys(("residue:0", "residue:1"))
    panel.interaction_checkbox.setChecked(True)
    snapshot = panel.snapshot()

    panel.interaction_checkbox.setChecked(False)

    assert snapshot.analyze_interactions is True
    assert panel.snapshot().analyze_interactions is False
    with pytest.raises(FrozenInstanceError):
        snapshot.analyze_interactions = False  # type: ignore[misc]


def _interaction_worker(tmp_path: Path, analyze_interactions: object):
    from app.gui.main_window import (
        ResidueDynamicsWorker,
        _topology_content_fingerprint,
    )

    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    return ResidueDynamicsWorker(
        topology=topology,
        trajectory=trajectory,
        coordinates=None,
        ligand_resnames=(),
        catalog=_catalog_two_chains(),
        selected_keys=("residue:0", "residue:1"),
        reference=ReferenceFrameRequest("first", None),
        topology_fingerprint=_topology_content_fingerprint(topology),
        active_vmd_pid=None,
        active_vmd_mode=None,
        active_vmd_signature=None,
        active_vmd_manifest=None,
        active_vmd_topology_fingerprint=None,
        analysis_output_dir=tmp_path / "analysis",
        gmx="gmx",
        multimer_mode=True,
        detected_protein_chain_count=2,
        multimer_detection_source="test",
        analyze_interactions=analyze_interactions,
    )


def test_worker_builds_request_without_accessing_widgets(tmp_path: Path) -> None:
    from app.gui.main_window import ResidueDynamicsWorker

    source = inspect.getsource(ResidueDynamicsWorker)
    assert "self.analyze_interactions" in source
    assert "analyze_interactions=self.analyze_interactions" in source
    assert "正在分析所选氨基酸之间的距离、接触和氢键" in source
    assert "interaction_checkbox" not in source
    assert ".snapshot()" not in source

    worker = _interaction_worker(tmp_path, analyze_interactions=1)
    assert worker.analyze_interactions is True
    assert type(worker.analyze_interactions) is bool


def _completion_probe():
    return SimpleNamespace(
        progress=Mock(),
        stage_label=Mock(),
        residue_focus_panel=Mock(),
        residue_analysis_status=Mock(),
        open_output_button=Mock(),
        _append_analysis_log=Mock(),
    )


def test_interaction_completion_logs_nested_outputs_and_counts() -> None:
    from app.gui.main_window import AnalysisPage

    page = _completion_probe()
    summary = {
        "interactions": {
            "requested": True,
            "status": "complete",
            "manifest": "interactions/interaction_manifest.json",
            "report": "interactions/SELECTED_RESIDUE_INTERACTION_REPORT.md",
            "pair_count": 3,
            "outputs": [
                "plots/contact_occupancy_heatmap.png",
                "plots/contact_occupancy_heatmap.pdf",
                "data/selected_pair_summary.csv",
            ],
            "cache_reused": True,
        },
        "warnings": ["所选残基缺少显式键合氢；氢键状态为 unavailable。"],
        "cache_reused": True,
        "plot_paths": [],
    }

    AnalysisPage._on_residue_dynamics_done(page, summary)

    page.residue_analysis_status.setText.assert_called_with(
        "所选残基的 RMSD、RMSF、质心位移、二面角及已勾选的残基间相互作用分析已生成。"
    )
    log_text = "\n".join(
        str(call.args[0]) for call in page._append_analysis_log.call_args_list
    )
    assert "interaction_manifest.json" in log_text
    assert "SELECTED_RESIDUE_INTERACTION_REPORT.md" in log_text
    assert "配对 3 对" in log_text
    assert "图表 2 个" in log_text
    assert "缓存复用=是" in log_text
    assert "unavailable" in log_text


def test_default_off_completion_keeps_legacy_text() -> None:
    from app.gui.main_window import AnalysisPage

    page = _completion_probe()
    AnalysisPage._on_residue_dynamics_done(
        page,
        {
            "interactions": {"requested": False, "status": "not_requested"},
            "cache_reused": False,
            "plot_paths": [],
        },
    )

    page.residue_analysis_status.setText.assert_called_with(
        "重点残基数值、nm/Å/双单位图和角度图已生成。"
    )
    log_text = "\n".join(
        str(call.args[0]) for call in page._append_analysis_log.call_args_list
    )
    assert "残基间相互作用分析已生成" not in log_text
