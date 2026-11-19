"""Planning and recoverable-state regressions for heme routes."""

from __future__ import annotations

from pathlib import Path

import pytest

from workflow.heme_plan import heme_route_capabilities, recommend_route, route_options
from workflow.project_requirements import project_environment_requirements
from workflow.state_machine import (
    ExecutionResult,
    NodeDefinition,
    WorkflowBlocked,
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowStore,
)
from workflow.state_machine.capabilities import GromacsCapabilities


def _confirmed_center() -> dict:
    return {
        "id": "component_2",
        "state_confirmed": True,
        "axial_ligands_confirmed": True,
        "heme_type": "b",
        "oxidation_state": 3,
        "spin_state": "low",
        "coordination_number": 5,
        "confirmed_ph": 7.4,
    }


def test_blocked_node_is_persisted_and_can_retry_on_next_explicit_run(
    tmp_path: Path,
) -> None:
    attempts = 0

    def gated(context):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise WorkflowBlocked("Gaussian executable is missing", "Select an executable")
        output = context.project_root / "result.dat"
        output.write_text("ok", encoding="utf-8")
        return ExecutionResult((output,), "QM result accepted")

    definition = WorkflowDefinition(
        "heme_test", "heme", 1,
        (NodeDefinition("qm", "qm", "QM"),),
    )
    engine = WorkflowEngine(tmp_path, definition, {"qm": gated})
    engine.initialize()
    with pytest.raises(WorkflowBlocked):
        engine.run()
    state = WorkflowStore(tmp_path).read_state()
    assert state["nodes"]["qm"]["status"] == "blocked"
    assert state["nodes"]["qm"]["error"]["remediation"] == "Select an executable"

    engine.run()
    assert WorkflowStore(tmp_path).read_state()["nodes"]["qm"]["status"] == "passed"


def test_route_recommendation_prefers_exact_template_then_mcpb_then_qmmm() -> None:
    center = _confirmed_center()
    template = route_options(center, {"template_exact": True}, "structure-md")
    assert recommend_route(template) == "forcefield-template"

    custom = route_options(
        center, {"template_exact": False, "mcpb": True}, "structure-md",
    )
    assert recommend_route(custom) == "mcpb"

    reaction = route_options(
        center, {"cp2k": True, "base_topology": True}, "reaction",
    )
    assert recommend_route(reaction) == "qmmm"


def test_unconfirmed_ph_blocks_all_routes_without_guessing() -> None:
    center = _confirmed_center()
    center["confirmed_ph"] = None
    options = route_options(
        center,
        {"template_exact": True, "mcpb": True, "cp2k": True, "base_topology": True},
    )
    assert {option.status for option in options} == {"unconfirmed"}
    assert recommend_route(options) is None


def test_explicit_cp2k_build_status_is_parsed_but_absence_is_unknown() -> None:
    enabled = GromacsCapabilities.parse(
        "GROMACS version: 2026.2\nCP2K QM/MM support: enabled\n",
    )
    assert enabled.qmmm_cp2k is True
    disabled = GromacsCapabilities.parse(
        "GROMACS version: 2026.2\nCP2K support: disabled\n",
    )
    assert disabled.qmmm_cp2k is False
    older = GromacsCapabilities.parse("GROMACS version: 2025.1\n")
    assert older.qmmm_cp2k is None


def test_mcpb_and_qmmm_requirements_are_separate() -> None:
    config = {"heme": {"centers": {
        "h1": {"route": "mcpb", "mcpb": {"qm_engine": "gaussian"}},
        "h2": {
            "route": "qmmm",
            "qmmm": {"base_topology_mode": "forcefield-template"},
        },
    }}}
    result = project_environment_requirements(config)
    assert result.needs_ligand_toolchain
    assert result.needs_mcpb_toolchain
    assert result.needs_external_qm
    assert result.needs_qmmm_cp2k


def test_route_capability_summary_distinguishes_unknown_cp2k(tmp_path: Path) -> None:
    template = tmp_path / "reviewed.ff"
    template.mkdir()
    config = {"heme": {"centers": {"h1": {
        "route": "qmmm", "template_directory": str(template),
        "qmmm": {"base_topology_mode": "forcefield-template"},
    }}}}
    environment = {
        "optional_tools": {"MCPB.py": "wsl:/bin/MCPB.py", "tleap": "wsl:/bin/tleap", "parmed": "wsl:/bin/parmed"},
        "gromacs_capabilities": {"qmmm_cp2k": None},
    }
    rows = heme_route_capabilities(config, environment)
    assert rows["forcefield-template"]["status"] == "available"
    assert rows["mcpb"]["status"] == "available"
    assert rows["qmmm"]["status"] == "unknown"
