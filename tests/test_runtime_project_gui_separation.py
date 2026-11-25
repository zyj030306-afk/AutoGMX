import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from types import SimpleNamespace
import pytest
from PySide6.QtWidgets import QApplication
from app.gui import main_window as gui
from workflow.runtime_capabilities import CapabilityStatus


@pytest.fixture
def page():
    app = QApplication.instance() or QApplication([])
    widget = gui.ProjectPage()
    yield widget
    widget._runtime_process = None
    for timer in widget.findChildren(gui.QTimer):
        timer.stop()
    widget.deleteLater()
    app.processEvents()


def active_runtime():
    return SimpleNamespace(state=lambda: gui.QProcess.Running,
                           readAllStandardOutput=lambda: b"probe finished",
                           deleteLater=lambda: None)


def test_runtime_install_does_not_mark_project_busy(page):
    page._runtime_process = active_runtime()
    assert page.has_active_runtime_task()
    assert not page.has_active_workflow()
    assert page.can_edit_project()
    page._restore_project_actions()
    assert page.preflight_button.isEnabled()
    assert page.back_button.isEnabled()


def test_runtime_finish_does_not_defer_project_owner(page, monkeypatch):
    page._runtime_process = active_runtime()
    monkeypatch.setattr(page, "_defer_workflow_finish", lambda *args: pytest.fail("project owner gate used"))
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment", lambda _: SimpleNamespace(
        ok=True, tools={name: f"/test/{name}" for name in ("acpype", "obabel", "antechamber", "parmchk2", "tleap")},
    ))
    callbacks = []
    monkeypatch.setattr(gui.QTimer, "singleShot", lambda delay, callback: callbacks.append(callback))
    page._runtime_install_finished(0)
    assert page._runtime_process is None
    assert page._owned_process_error is None
    assert not page.has_active_workflow()
    assert page.runtime_capabilities.status("ACPYPE_GAFF2") == CapabilityStatus.READY
    assert callbacks


def test_exit_zero_without_valid_runtime_evidence_stays_failed(page, monkeypatch):
    page._runtime_process = active_runtime()
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment", lambda _: None)
    page._runtime_install_finished(0)
    assert page.runtime_capabilities.status("ACPYPE_GAFF2") == CapabilityStatus.FAILED
    assert page.can_edit_project()


def test_dependent_task_waits_without_creating_project_process(page, monkeypatch, tmp_path):
    page._runtime_process = active_runtime()
    page.config_path = tmp_path / "project.yaml"
    monkeypatch.setattr(gui, "load_config", lambda _: {
        "ligand": {"parameterization": "acpype"}})
    page._start_workflow_process([], "parameterize", "start", "start")
    assert page.process is None
    assert "PROJECT_EXECUTION_WAITING_FOR_RUNTIME" in page.stage_label.text()


def test_continuation_reads_latest_disk_config(page, monkeypatch, tmp_path):
    path = tmp_path / "project.yaml"
    page.config_path = path
    page._pending_preflight_config = (path, {"old": True})
    monkeypatch.setattr(gui, "load_config", lambda _: {"new": True})
    monkeypatch.setattr(page, "_append_preflight_gui_log", lambda *args: None)
    calls = []
    monkeypatch.setattr(page, "_launch_heme_or_preflight", lambda *args: calls.append(args))
    page._continue_preflight_after_environment()
    assert calls == [(path, {"new": True})]


def test_failed_runtime_blocks_dependent_start_but_not_edit(page, monkeypatch, tmp_path):
    page.config_path = tmp_path / "project.yaml"
    page.runtime_capabilities.capabilities["ACPYPE_GAFF2"] = CapabilityStatus.FAILED
    monkeypatch.setattr(gui, "load_config", lambda _: {"ligand": {"parameterization": "acpype"}})
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment", lambda _: None)
    page._start_workflow_process([], "parameterize", "start", "start")
    assert page.process is None
    assert page.can_edit_project()
    assert "PROJECT_EXECUTION_WAITING_FOR_RUNTIME" in page.stage_label.text()


def test_unknown_dependency_blocks_execution_not_diagnostic(page, monkeypatch):
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment", lambda _: None)
    config = {"ligand": {"parameterization": "acpype"}}
    assert not page.can_start_project_task("parameterize", config)
    assert page.can_start_project_task("validate", config)
    assert page.can_edit_project()


def test_unrelated_dependency_does_not_block(page):
    page.runtime_capabilities.capabilities["MCPB"] = CapabilityStatus.FAILED
    page.runtime_capabilities.capabilities["ACPYPE_GAFF2"] = CapabilityStatus.READY
    assert page.can_start_project_task("parameterize", {"ligand": {"parameterization": "acpype"}})


def test_different_wsl_environment_pass_record_not_reused(page, monkeypatch):
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment",
                        lambda _: SimpleNamespace(ok=True, distribution="Ubuntu"))
    config = {"ligand": {"parameterization": "acpype"}, "wsl": {"distribution": "Other"}}
    assert not page.can_start_project_task("parameterize", config)


def test_switching_backend_invalidates_previous_ready(page, monkeypatch):
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment", lambda _: None)
    config = {"ligand": {"parameterization": "acpype"}, "wsl": {"distribution": "Ubuntu"}}
    page.runtime_capabilities.capabilities["ACPYPE_GAFF2"] = CapabilityStatus.READY
    assert page.can_start_project_task("parameterize", config)
    config["wsl"] = {"distribution": "Other"}
    assert not page.can_start_project_task("parameterize", config)
    assert page.runtime_capabilities.status("ACPYPE_GAFF2") == CapabilityStatus.STALE


def test_native_mcpb_needs_its_own_tools(page, monkeypatch, tmp_path):
    from workflow import environment

    tools = {"MCPB.py", "tleap", "parmed"}
    monkeypatch.setattr(environment, "find_optional_tools",
                        lambda names: {name: name if name in tools else None for name in names})
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment",
                        lambda *_: pytest.fail("native route should not read WSL evidence"))
    config = {"execution": {"ligand_backend": "windows"}, "heme": {"centers": {"heme": {"route": "mcpb"}}}}
    calls = []
    monkeypatch.setattr(page, "_launch_heme_preparation", calls.append)
    config_path = tmp_path / "project.yaml"
    assert page.can_start_project_task("heme-prepare", config)
    page._begin_saved_preflight(config_path, config)
    assert calls == [config_path]
    tools.remove("parmed")
    assert not page.can_start_project_task("heme-prepare", config)
    page._begin_saved_preflight(config_path, config)
    assert calls == [config_path]
    assert "parmed" in page.stage_label.text()
