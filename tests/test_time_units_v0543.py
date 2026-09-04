"""Regression checks for unit-bearing production durations (v0.5.43)."""

from __future__ import annotations

import copy
import os
from dataclasses import replace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

import app.gui.main_window as main_window
from app.gui.main_window import ProjectPage
from app.gui.workflow_graph import WorkflowGraphEditor
from workflow import simulation
from workflow.config import default_config_path, load_yaml
from workflow.state_machine.compiler import compile_workflow_definition
from workflow.state_machine.schema import NodeDefinition
from workflow.workflow_templates import apply_workflow_template


def _standard_config() -> dict:
    return apply_workflow_template(load_yaml(default_config_path()), "standard_md")


@pytest.mark.parametrize("value", [100, "100 ns", "0.1 us"])
def test_standard_template_normalizes_production_duration_to_ns(value) -> None:
    config = _standard_config()
    config["simulation"]["production_time_ns"] = value

    definition = compile_workflow_definition(config)

    durations = [
        node.params["duration_ns"]
        for node in definition.nodes
        if node.kind == "production_md"
    ]
    assert durations
    assert set(durations) == {100.0}


def test_expert_runtime_accepts_unit_bearing_node_duration() -> None:
    config = _standard_config()
    definition = compile_workflow_definition(config)
    changed_nodes = tuple(
        replace(node, params={**node.params, "duration_ns": "0.1 us"})
        if node.id == "md:r001" else node
        for node in definition.nodes
    )
    expert = replace(definition, nodes=changed_nodes)
    config["workflow"].update({
        "mode": "expert",
        "expert_definition": expert.to_dict(),
    })

    runtime = simulation._stage_runtime_config(
        config, compile_workflow_definition(config), "md", 1,
    )

    assert runtime["simulation"]["production_time_ns"] == 100.0


def test_expert_preview_accepts_unit_string_from_project_config() -> None:
    app = QApplication.instance() or QApplication([])
    editor = WorkflowGraphEditor()
    editor.project_config = _standard_config()
    editor.project_config["simulation"]["production_time_ns"] = "100 ns"
    node = NodeDefinition(
        "md:r001", "production_md", "Production MD", ("equilibration_gate:r001",),
        params={
            "timestep_fs": 2,
            "trajectory_interval_ps": 10,
            "energy_interval_ps": 2,
        },
    )

    preview = editor._node_execution_preview(node)

    assert "nsteps                    = 50000000" in preview
    editor.deleteLater()
    app.processEvents()


def test_template_controls_accept_unit_string_defaults(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    profile = copy.deepcopy(main_window.load_workflow_template("standard_md"))
    profile["defaults"]["simulation"]["production_time_ns"] = "100 ns"
    monkeypatch.setattr(main_window, "load_workflow_template", lambda _template_id: profile)

    page._apply_selected_workflow_template(reset_expert=True)

    assert page.duration_value.value() == 100
    assert page.duration_unit.currentData() == "ns"
    page.deleteLater()
    app.processEvents()

