"""V20 admission, asynchronous evidence and independent navigation."""
import json
import sys
from types import SimpleNamespace

import pytest

from analysis.standalone import AnalysisInputs
from app.gui import docking_page, main_window as gui
from workflow.docking import DockingBox, find_executable, save_docking_results, selected_docking_pose
from workflow.runtime_capabilities import CapabilityStatus
from workflow.task_readiness import executable_stamp


@pytest.fixture
def analysis(keep_qapplication_alive):
    yield gui.AnalysisPage(start_background_checks=False)


@pytest.fixture
def docking(tmp_path, keep_qapplication_alive):
    page = docking_page.DockingPage()
    receptor, ligand = tmp_path / "receptor.pdbqt", tmp_path / "ligand.pdbqt"
    receptor.write_text("ATOM      1  C1  REC A   1\n")
    ligand.write_text("ROOT\nATOM      1  C1  LIG A   1\nENDROOT\nTORSDOF 0\n")
    page.receptor.setText(str(receptor))
    page.ligand.setText(str(ligand))
    page.vina.setText(sys.executable)
    page.output.setText(str(tmp_path / "out"))
    page._show_box(DockingBox((0, 0, 0), (12, 12, 12)))
    return page


@pytest.mark.parametrize("order", ("env-first", "inputs-first"))
def test_analysis_readiness_has_one_decision(analysis, tmp_path, monkeypatch, order):
    page = analysis
    topology, trajectory = tmp_path / "run.tpr", tmp_path / "run.xtc"
    topology.write_bytes(b"fixture tpr")
    trajectory.write_bytes(b"fixture xtc")
    inputs = AnalysisInputs(topology=topology, trajectory=trajectory)
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    assert not page.run_button.isEnabled()
    if order == "env-first":
        page._analysis_env_ready = True
    else:
        page._inputs = inputs
    page._update_vmd_buttons()
    page._refresh_analysis_start()
    assert not page.run_button.isEnabled()
    page._analysis_env_ready = True
    page._inputs = inputs
    page._refresh_analysis_start()
    assert page.run_button.isEnabled()
    assert not page.open_raw_vmd_button.isEnabled()
    trajectory.unlink()
    page._update_vmd_buttons()
    page._refresh_analysis_start()
    assert not page.run_button.isEnabled()
    monkeypatch.setattr(gui, "build_single_analysis_request", lambda *_: pytest.fail("started without input"))
    page.run_button.setEnabled(True)
    page._run()
    assert page._analysis_output_lease is None


def test_direct_analysis_call_does_not_start_probe_or_calculation(analysis, tmp_path, monkeypatch):
    source = tmp_path / "input.tpr"
    source.write_bytes(b"fixture")
    analysis._inputs = AnalysisInputs(topology=source, coordinates=source)
    monkeypatch.setattr(analysis, "_start_analysis_environment_process", lambda **_: pytest.fail("unexpected probe"))
    monkeypatch.setattr(gui, "build_single_analysis_request", lambda *_: pytest.fail("unexpected worker"))
    analysis._run_admitted()
    assert analysis._analysis_output_lease is None


def test_docking_probe_identity_and_terminal_refresh(docking, tmp_path, monkeypatch):
    page = docking
    monkeypatch.setattr(docking_page, "create_docking_job", lambda *_a, **_k: pytest.fail("started"))
    page._start()
    assert not page.busy()
    assert not (tmp_path / "out").exists()
    assert set(page._required_tools()) == {"Vina"}

    name = "Vina"
    program = find_executable(sys.executable, "vina", name)
    args = ("--version",)
    identity = page._tool_identity(name, program, args)
    old = page.capabilities.begin_check(name, identity)
    current = page.capabilities.begin_check(name, identity)
    assert not page.capabilities.publish_check(name, identity, old, CapabilityStatus.READY)
    assert page.capabilities.publish_check(name, identity, current, CapabilityStatus.READY)
    page._refresh_readiness()
    assert page.start.isEnabled()
    page._job = object()
    page.vina.setText(str(tmp_path / "changed.exe"))
    page._finish("fixture finished")
    assert not page.start.isEnabled()
    page.workspaces.open_workspace("box")
    assert page.steps.steps["box"].isChecked()
    page._start()
    assert not (tmp_path / "out").exists()


def test_selected_pose_export_uses_published_rank(tmp_path):
    first = "MODEL 1\nREMARK VINA RESULT: -4 0 0\nATOM      1\nENDMDL\n"
    second = "MODEL 2\nREMARK VINA RESULT: -3 1 1\nATOM      2\nENDMDL\n"
    (tmp_path / "poses.pdbqt").write_text(first + second)
    assert len(save_docking_results(tmp_path)) == 2
    assert selected_docking_pose(tmp_path, 2) == second


def test_md_old_preflight_does_not_unlock_new_configuration(tmp_path, monkeypatch, keep_qapplication_alive):
    page = gui.ProjectPage()
    source, config = tmp_path / "input.pdb", tmp_path / "project.yaml"
    source.write_text("fixture")
    config.write_text("fixture")
    page.input.setText(str(source))
    page.output.setText(str(tmp_path))
    page.config_path, page.project_root = config, tmp_path
    page.active_config = {"project": {"input_structure": str(source)}, "hardware": {"gmx_executable": sys.executable}}
    monkeypatch.setattr(page, "_protein_ids", lambda: ["fixture"])
    stamp = page._md_preflight_identity(page.active_config, config)
    assert stamp[2] == executable_stamp(sys.executable)
    page._md_preflight_dispatch = stamp
    page.temperature.setValue(page.temperature.value() + 1)
    assert not page._accept_md_preflight()
    page._md_preflight_ticket = stamp
    page._refresh_md_start()
    assert not page.start_button.isEnabled()
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *_: pytest.fail("opened execution dialog"))
    page._create_and_launch(True)
    page._start_workflow_process(
        ["md_workflow.py", "resume", "--config", str(config)], "full", "fixture", "fixture",
    )
    assert page.process is None


def test_pure_md_and_project_tools_are_independent(monkeypatch, keep_qapplication_alive):
    page = gui.ProjectPage()
    monkeypatch.setattr(page, "_verified_wsl_environment", lambda *_: None)
    assert page.can_start_project_task("full", {})
    assert not page.can_start_project_task("parameterize", {"ligand": {"parameterization": "acpype"}})
    page._publish_wsl_tool_evidence(SimpleNamespace(ok=True, tools={"MCPB.py": "/test/mcpb", "parmed": "/test/parmed"}))
    assert page.runtime_capabilities.status("MCPB") == CapabilityStatus.FAILED
    assert page.runtime_capabilities.status("ACPYPE_GAFF2") == CapabilityStatus.FAILED



def test_existing_comparison_batch_requires_published_results(tmp_path, monkeypatch, analysis):
    from analysis.result_model import AnalysisStatus
    from app.gui import comparison_worker

    statuses = {"reference": AnalysisStatus.SUCCESS, "variant": AnalysisStatus.SUCCESS,
                "incomplete": AnalysisStatus.INVALID}
    rows = []
    for key in statuses:
        child = tmp_path / key
        child.mkdir()
        (child / "analysis_summary.json").write_text("{}")
        rows.append({"dataset_id": key, "label": key, "status": "succeeded", "output_dir": key})
    summary = tmp_path / "batch_analysis_summary.json"
    summary.write_text(json.dumps({"schema_version": 1, "items": rows}))
    monkeypatch.setattr(comparison_worker, "load_snapshot_or_legacy", lambda root: SimpleNamespace(
        status=statuses[root.name], snapshot=object() if statuses[root.name] == AnalysisStatus.SUCCESS else None,
    ))
    result = comparison_worker.read_completed_comparison_batch(summary, analysis._safe_contained_regular_file)
    analysis._on_comparison_batch_read(result, "")
    assert set(analysis._manual_comparison_datasets()) == {"reference", "variant"}
    assert not analysis.dataset_panel.checked_dataset_ids()
    assert analysis.comparison_panel.run_comparison_button.isEnabled()
    rows[1]["output_dir"] = "../elsewhere"
    summary.write_text(json.dumps({"schema_version": 1, "items": rows}))
    with pytest.raises(ValueError, match="输出路径"):
        comparison_worker.read_completed_comparison_batch(summary, analysis._safe_contained_regular_file)



def test_md_handoff_uses_completed_stage_file_fingerprints(tmp_path):
    from app.gui.analysis_input_reader import read_completed_md_discovery
    from workflow.checkpoint import file_fingerprints, output_fingerprints
    from workflow.state_machine.compiler import compile_workflow_definition
    from workflow.state_machine.store import WorkflowStore

    store = WorkflowStore(tmp_path)
    definition = compile_workflow_definition({"simulation": {"replicas": 1}})
    store.initialize(definition)
    node = next(item for item in definition.nodes if item.kind == "production_md")
    store.transition(node.id, "passed", force=True)
    production = tmp_path / "production"
    production.mkdir()
    topology, trajectory = production / "sample.tpr", production / "sample.xtc"
    topology.write_bytes(b"TPR fixture")
    trajectory.write_bytes(b"XTC fixture")
    markers = tmp_path / ".checkpoints"
    markers.mkdir()
    marker = markers / "md_r001.json"
    marker.write_text(json.dumps({
        "step": marker.stem, "metadata": {"replica": 1}, "inputs": file_fingerprints([topology]),
        "output_fingerprints": output_fingerprints([trajectory]),
    }))
    result = read_completed_md_discovery(tmp_path)
    dataset, = result.discovery.datasets
    assert dataset.inputs.topology == topology.resolve()
    assert dataset.inputs.trajectory == trajectory.resolve()

    trajectory.write_bytes(b"Changed trajectory")
    with pytest.raises(ValueError, match="没有与有效生产阶段"):
        read_completed_md_discovery(tmp_path)
