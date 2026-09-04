"""CLI, GUI preflight and topology-adoption integration for heme routes."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

import md_workflow
from app.gui import main_window as gui
from app.gui.main_window import ProjectPage
from workflow.heme import active_qmmm_center
from workflow.heme_runner import heme_route_workspace
from workflow.pipeline import _materialize_mcpb_topology
from workflow.progress import HemeRouteProgress, collect_heme_route_progress
from workflow.state_machine import NodeDefinition, WorkflowDefinition, WorkflowStore


def test_heme_cli_dispatches_preflight_phase(monkeypatch, tmp_path: Path) -> None:
    config = {
        "project": {
            "input_structure": str(tmp_path / "input.pdb"),
            "output_directory": str(tmp_path / "project"),
        },
    }
    (tmp_path / "input.pdb").write_text("END\n", encoding="ascii")
    calls: list[str] = []
    monkeypatch.setattr(md_workflow, "load_config", lambda *_args, **_kwargs: config)
    monkeypatch.setattr(
        md_workflow, "prepare_heme_routes",
        lambda _config, phase="preflight", force=False: calls.append(phase) or {"ok": True},
    )
    assert md_workflow.main(["heme", "--config", str(tmp_path / "project.yaml")]) == 0
    assert calls == ["preflight"]


def test_gui_routes_heme_projects_before_validate(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    calls: list[str] = []
    monkeypatch.setattr(page, "_launch_heme_preparation", lambda _path: calls.append("heme"))
    monkeypatch.setattr(page, "_launch_saved_preflight", lambda _path: calls.append("validate"))
    config = {"heme": {"centers": {"h1": {"route": "mcpb"}}}}
    page._launch_heme_or_preflight(Path("project.yaml"), config)
    assert calls == ["heme"]
    page._launch_heme_or_preflight(Path("project.yaml"), {"heme": {"centers": {}}})
    assert calls == ["heme", "validate"]
    page.close()
    app.processEvents()


def test_complete_mcpb_bundle_is_materialized_without_per_component_charge_guess(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    topology = source / "system.top"
    topology.write_text(
        '#include "heme.itp"\n\n[ system ]\nMCPB\n\n[ molecules ]\nSystem 1\n',
        encoding="utf-8",
    )
    (source / "heme.itp").write_text(
        "[ moleculetype ]\nSystem 3\n", encoding="utf-8",
    )
    coordinates = source / "system.gro"
    coordinates.write_text(
        "MCPB\n1\n    1HEM     FE    1   0.000   0.000   0.000\n"
        "   1.00000   1.00000   1.00000\n",
        encoding="utf-8",
    )
    result = _materialize_mcpb_topology({
        "center_id": "h1", "gromacs_topology": str(topology),
        "gromacs_coordinates": str(coordinates),
    }, tmp_path / "02_topology")
    assert result["mcpb_complete_system"] is True
    assert result["component_charges"] == []
    assert (tmp_path / "02_topology" / "heme.itp").is_file()


@pytest.mark.parametrize(
    "config, expected",
    [
        ({"components": {"proteins": ["p1"], "ligands": ["h1", "drug"]}}, "ordinary ligand"),
        ({"environment": {"buffer": {"name": "phosphate", "explicit": True}}}, "explicit buffer"),
        ({"environment": {"solution": {
            "category": "organic-solvent", "component": "methanol", "amount": 5,
        }}}, "methanol"),
    ],
)
def test_complete_mcpb_bundle_never_silently_drops_unmerged_species(
    tmp_path: Path, config: dict, expected: str,
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    topology = source / "system.top"
    coordinates = source / "system.gro"
    topology.write_text("[ molecules ]\nSystem 1\n", encoding="utf-8")
    coordinates.write_text(
        "MCPB\n1\n    1HEM     FE    1   0.000   0.000   0.000\n"
        "   1.00000   1.00000   1.00000\n",
        encoding="utf-8",
    )
    with pytest.raises(Exception, match=expected):
        _materialize_mcpb_topology({
            "center_id": "h1", "gromacs_topology": str(topology),
            "gromacs_coordinates": str(coordinates),
        }, tmp_path / "02_topology", config)


def test_only_one_qmmm_center_is_allowed() -> None:
    assert active_qmmm_center({"heme": {"centers": {"h1": {"route": "qmmm"}}}})["id"] == "h1"


def test_mcpb_eta_uses_persisted_node_progress(tmp_path: Path) -> None:
    input_path = tmp_path / "input.pdb"
    input_path.write_text("END\n", encoding="ascii")
    config = {
        "project": {
            "input_structure": str(input_path),
            "output_directory": str(tmp_path / "md"),
            "parameterization_output_directory": str(tmp_path / "parameters"),
        },
        "heme": {"centers": {"h1": {"route": "mcpb"}}},
    }
    workspace = heme_route_workspace(config, "h1")
    definition = WorkflowDefinition(
        "heme_h1", "heme_mcpb", 1,
        tuple(NodeDefinition(node_id, node_id, node_id) for node_id in (
            "chemistry_review", "mcpb_model", "mcpb_step1", "mcpb_step2",
            "mcpb_qm", "mcpb_step3", "mcpb_step4", "mcpb_convert", "mcpb_validate",
        )),
    )
    store = WorkflowStore(workspace)
    store.initialize(definition)
    store.transition("chemistry_review", "passed", force=True)
    store.transition("mcpb_model", "passed", force=True)
    store.transition("mcpb_step1", "running", force=True)
    store.update_progress("mcpb_step1", 5, 10, "cycles", detail="5/10")
    progress = collect_heme_route_progress(config)[0]
    assert progress.percent == pytest.approx(10.0)
    assert progress.eta_low_seconds is not None
    assert progress.eta_high_seconds >= progress.eta_low_seconds


def test_heme_progress_bar_keeps_numeric_eta_visible(monkeypatch, tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    page.project_root = tmp_path
    page.active_config = {"project": {"output_directory": str(tmp_path)}}
    page.run_mode = "heme-prepare"
    page.started_at = 0.0
    monkeypatch.setattr(page, "_update_resource_usage", lambda: None)
    monkeypatch.setattr(page, "_refresh_benchmark_status", lambda: None)
    monkeypatch.setattr(gui, "collect_heme_route_progress", lambda _config: (
        HemeRouteProgress("h1", "mcpb", "mcpb_qm", 0.4, 1.0, 40.0, 600.0, 1200.0, "SCF"),
    ))
    page._update_progress()
    assert "预计剩余" in page.progress.format()
    assert "计算中" not in page.progress.format()
    page.close()
    app.processEvents()
