"""Offscreen checks for the new MD scientific controls."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from app.gui.main_window import ProjectPage
from app.gui.workflow_graph import WorkflowGraphEditor
from workflow.config import default_config_path, load_yaml, save_yaml
from workflow.mdp import render_mdp
from workflow.md_planning import build_md_execution_plan
from workflow.workflow_templates import apply_workflow_template


def test_md_controls_expose_box_hmr_and_quality_gates() -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    assert page.box_type.currentData() == "auto"
    assert page.box_distance.value() == 1.2
    assert page.require_stable_npt.isChecked()
    assert not page.production_restraints.isChecked()

    page.timestep.setCurrentIndex(page.timestep.findData(4.0))
    app.processEvents()
    assert page.hmr.isEnabled() and page.hmr.isChecked()
    assert "4 fs" in page.duration_summary.text()

    page.production_restraints.setChecked(True)
    app.processEvents()
    assert page.production_restraint_reason.isEnabled()
    page.deleteLater()
    app.processEvents()


def test_template_and_expert_workflow_modes_share_the_standard_defaults() -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    assert page.workflow_template.currentData() == "standard_md"
    assert page.temperature.value() == 300
    assert page.nvt_time.value() == 1000
    assert page.npt_time.value() == 2000
    assert page.replicas.value() == 3
    assert page.combine_replicates.isChecked()
    assert page.combine_replicates.isEnabled()
    assert page.generate_combined_replica_trajectory.isChecked()
    assert page.duration_value.value() == 100

    quick = page.workflow_template.findData("quick_check")
    page.workflow_template.setCurrentIndex(quick)
    app.processEvents()
    assert page.replicas.value() == 1
    assert not page.combine_replicates.isEnabled()
    assert page.duration_value.value() == 10

    expert = page.workflow_mode.findData("expert")
    page.workflow_mode.setCurrentIndex(expert)
    app.processEvents()
    assert page.workflow_graph.editable
    assert page._expert_workflow_definition is not None
    assert page.workflow_tabs.currentWidget() is page.workflow_graph
    page.deleteLater()
    app.processEvents()


def test_md_sampling_preview_and_mdp_use_the_same_settings(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    page.duration_unit.setCurrentIndex(page.duration_unit.findData("ps"))
    page.duration_value.setValue(2)
    page.timestep.setCurrentIndex(page.timestep.findData(4.0))
    page.trajectory_interval.setValue(0.01)
    assert "轨迹输出间隔必须是 4 fs 的整数倍" in page.duration_summary.text()

    page.estimate_trajectory_interval.click()
    assert page.trajectory_interval.value() == pytest.approx(0.008)
    assert "500 步" in page.duration_summary.text()
    assert "约 251 帧" in page.duration_summary.text()

    path = tmp_path / "config.yaml"
    save_yaml(page._workflow_preview_config(), path)
    saved = load_yaml(path)
    mdp = dict(
        (key.strip(), value.strip())
        for line in render_mdp("md", saved).splitlines()
        if not line.startswith(";") and "=" in line
        for key, value in (line.split("=", 1),)
    )
    assert mdp["nsteps"] == "500"
    assert mdp["nstxout-compressed"] == "2"
    assert mdp["mass-repartition-factor"] == "3"
    assert build_md_execution_plan(saved, [])["estimated_trajectory_frames_per_replica"] == 251

    page.trajectory_interval.setValue(0.012)
    page.duration_value.setValue(0.036)
    assert "约 4 帧" in page.duration_summary.text()
    config = page._workflow_preview_config()
    assert config["simulation"]["trajectory_interval_ps"] == pytest.approx(0.012)
    assert build_md_execution_plan(config, [])["estimated_trajectory_frames_per_replica"] == 4

    page.deleteLater()
    app.processEvents()


def test_expert_graph_save_persists_project_yaml(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    config = apply_workflow_template(load_yaml(default_config_path()), "standard_md")
    config_path = tmp_path / "config" / "project.yaml"
    config_path.parent.mkdir(parents=True)
    save_yaml(config, config_path)
    editor = WorkflowGraphEditor()
    editor.load_project(config, tmp_path)
    editor.enable_expert_editing()
    editor.save_project_definition()
    saved = load_yaml(config_path)
    assert saved["workflow"]["mode"] == "expert"
    assert saved["workflow"]["expert_definition"]["nodes"]
    assert (tmp_path / "config" / "workflow_definition.yaml").is_file()
    assert (tmp_path / "workflow_state.json").is_file()
    editor.deleteLater()
    app.processEvents()
