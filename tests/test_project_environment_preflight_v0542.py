"""Project-aware environment repair and visible preflight startup (0.5.42)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from workflow.project_requirements import project_environment_requirements

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QApplication, QMessageBox

from app.gui import main_window as gui
from app.gui.main_window import ProjectPage


def test_imported_ligands_do_not_require_wsl_toolchain() -> None:
    config = {"ligands": {"component_3": {"parameterization": "import"}}}
    result = project_environment_requirements(config)
    assert not result.needs_ligand_toolchain
    assert result.reasons == ()


def test_unselected_acpype_configuration_does_not_trigger_install() -> None:
    config = {
        "components": {"ligands": ["component_3"]},
        "ligands": {
            "component_3": {"parameterization": "import"},
            "component_4": {"parameterization": "acpype"},
        },
    }
    result = project_environment_requirements(config)
    assert not result.needs_ligand_toolchain


def test_acpype_ligands_and_nh4cl_report_every_reason() -> None:
    config = {
        "ligands": {
            "component_4": {"parameterization": "acpype"},
            "component_5": {"parameterization": "ACPYPE"},
        },
        "environment": {"solution": {
            "category": "ion",
            "component": "NH4Cl",
            "amount": 1000,
            "parameterization": "acpype",
        }},
    }
    result = project_environment_requirements(config)
    assert result.needs_ligand_toolchain
    assert result.reasons == (
        "Ligand component_4", "Ligand component_5", "溶液组分 NH4Cl",
    )


def test_zero_amount_or_malformed_optional_sections_do_not_trigger_install() -> None:
    for config in (
        {},
        {"ligands": None, "environment": {"solution": []}},
        {"environment": {"solution": {
            "component": "DMSO", "amount": 0, "parameterization": "acpype",
        }}},
    ):
        result = project_environment_requirements(config)
        assert not result.needs_ligand_toolchain
        assert result.reasons == ()


def test_automatic_organic_cosolvent_requires_toolchain() -> None:
    config = {"environment": {"solution": {
        "category": "organic-solvent",
        "component": "DMSO",
        "amount": 5,
        "parameterization": "acpype",
    }}}
    result = project_environment_requirements(config)
    assert result.needs_ligand_toolchain
    assert result.reasons == ("溶液组分 DMSO",)


def _page() -> tuple[QApplication, ProjectPage]:
    app = QApplication.instance() or QApplication([])
    return app, ProjectPage()


def test_preflight_button_uses_explicit_guarded_slot() -> None:
    app, page = _page()
    calls: list[bool] = []
    page._guarded_create_and_launch = lambda full_run: calls.append(full_run)  # type: ignore[method-assign]
    page._write_project = lambda: None  # type: ignore[method-assign]
    page.preflight_button.click()
    app.processEvents()
    assert calls == [False]
    page.deleteLater()
    app.processEvents()


def test_missing_required_environment_starts_audited_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, page = _page()
    config_path = tmp_path / "config" / "project.yaml"
    config = {"ligands": {"component_4": {"parameterization": "acpype"}}}
    page.project_root = tmp_path
    monkeypatch.setattr(page, "_write_project", lambda: (config_path, config))
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment", lambda _prefix: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)
    started: list[tuple] = []
    monkeypatch.setattr(
        QProcess, "start",
        lambda process, program, args: started.append((process, program, args)),
    )

    page._preflight_clicked()

    process, program, command = started[0]
    assert any(item.endswith("install.py") for item in command)
    assert "install-ligand-environment" in command and "--prefix" in command
    assert "--allow-admin" not in command
    assert process is page._runtime_process
    assert page.process is None
    assert page._pending_preflight_config == (config_path, config)
    page.deleteLater()
    app.processEvents()


def test_project_without_auto_parameterization_starts_validate_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, page = _page()
    config_path = tmp_path / "config" / "project.yaml"
    config = {"ligands": {"component_3": {"parameterization": "import"}}}
    page.project_root = tmp_path
    monkeypatch.setattr(page, "_write_project", lambda: (config_path, config))
    started: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(
        page, "_start_workflow_process",
        lambda *args, **kwargs: started.append((args, kwargs)),
    )

    page._preflight_clicked()

    command = started[0][0][0]
    assert command[0].endswith("md_workflow.py")
    assert command[1:3] == ["validate", "--config"]
    assert started[0][0][1] == "validate"
    page.deleteLater()
    app.processEvents()


@pytest.mark.parametrize("windows,backend,missing", [
    (True, "windows", ()),
    (True, "windows", ("antechamber",)),
    (False, "auto", ()),
    (False, "auto", ("antechamber",)),
    (True, "auto", ()),
])
def test_native_ligand_preflight_uses_cli_without_wsl_prompt(
    tmp_path, monkeypatch, windows, backend, missing,
):
    from workflow import environment, wsl_backend

    app, page = _page()
    config_path = tmp_path / "project.yaml"
    config = {"execution": {"ligand_backend": backend}, "ligand": {"parameterization": "acpype"}}
    monkeypatch.setattr(gui, "should_use_wsl_for_ligand",
                        lambda config: wsl_backend.should_use_wsl_for_ligand(config, windows=windows))
    monkeypatch.setattr(environment, "find_optional_tools",
                        lambda names: {name: None if name in missing else name for name in names})
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment",
                        lambda *_: pytest.fail("native route should not read WSL evidence"))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: pytest.fail("unexpected install prompt"))
    calls = []
    monkeypatch.setattr(page, "_start_workflow_process", lambda *args: calls.append(args))

    page._begin_saved_preflight(config_path, config)

    assert calls and calls[0][1] == "validate"
    assert page.can_start_project_task("parameterize", config) is not bool(missing)
    assert page.can_start_project_task("validate", config)
    if missing:
        assert "原生环境缺少命令：antechamber" in page.log.toPlainText()
    page.deleteLater()
    app.processEvents()


def test_recent_verified_ligand_environment_skips_install_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, page = _page()
    config_path = tmp_path / "config" / "project.yaml"
    config = {"ligands": {"component_4": {"parameterization": "acpype"}}}
    page.project_root = tmp_path
    monkeypatch.setattr(page, "_write_project", lambda: (config_path, config))
    monkeypatch.setattr(
        gui, "recent_wsl_ligand_environment",
        lambda _prefix: SimpleNamespace(
            ok=True, distribution="Ubuntu", detail="verified cache",
        ),
    )
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *args, **kwargs: pytest.fail("current PASS must not prompt"),
    )
    started: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(
        page, "_start_workflow_process",
        lambda *args, **kwargs: started.append((args, kwargs)),
    )

    page._preflight_clicked()

    command = started[0][0][0]
    assert command[0].endswith("md_workflow.py")
    assert command[1] == "validate"
    page.deleteLater()
    app.processEvents()


def test_user_declining_environment_install_restores_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, page = _page()
    config_path = tmp_path / "config" / "project.yaml"
    config = {"ligands": {"component_4": {"parameterization": "acpype"}}}
    page.project_root = tmp_path
    monkeypatch.setattr(page, "_write_project", lambda: (config_path, config))
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment", lambda _prefix: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.No)

    page._preflight_clicked()

    assert page.preflight_button.isEnabled()
    # Restoring the page must not bypass the scientific prerequisite gate.
    assert not page.parameterize_button.isEnabled()
    assert not page.parameterization_conditions_confirmed.isChecked()
    assert "未安装" in page.stage_label.text()
    page.deleteLater()
    app.processEvents()


def test_verified_wsl_environment_matches_default_home_relative_conda(tmp_path, monkeypatch):
    cached = SimpleNamespace(
        ok=True, distribution="Ubuntu", conda_root="/home/test/miniforge3",
        resolved_home="/home/test", conda_environment="autogmx-ligand",
    )
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment", lambda _prefix: cached)
    setup = {"distribution": "Ubuntu", "conda_root": "~/miniforge3",
             "conda_environment": "autogmx-ligand"}
    assert ProjectPage._verified_wsl_environment({"wsl": setup}) is cached
    assert ProjectPage._verified_wsl_environment({"wsl": {**setup, "conda_root": "~/other"}}) is None


def test_failed_to_start_is_visible_and_restores_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, page = _page()
    page.project_root = tmp_path
    page.process = QProcess(page)
    page._current_process_program = "missing-python.exe"
    monkeypatch.setattr(page.process, "errorString", lambda: "program not found")
    messages: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "critical",
        lambda _parent, _title, message: messages.append(message),
    )

    page._project_process_error(QProcess.ProcessError.FailedToStart)

    assert page.preflight_button.isEnabled()
    assert not page.stop_button.isEnabled()
    assert "无法启动" in page.stage_label.text()
    assert "missing-python.exe" in page.log.toPlainText()
    assert messages and "program not found" in messages[0]
    page.deleteLater()
    app.processEvents()


def test_successful_environment_install_continues_saved_preflight_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, page = _page()
    config_path = tmp_path / "config" / "project.yaml"
    page.project_root = tmp_path
    page._pending_preflight_config = (config_path, {"ligands": {}})
    page._runtime_process = QProcess(page)
    monkeypatch.setattr(gui, "load_config", lambda _: {"ligands": {}})
    monkeypatch.setattr(
        gui, "recent_wsl_ligand_environment",
        lambda _prefix: SimpleNamespace(ok=True, detail="probe passed"),
    )
    continued: list[Path] = []
    monkeypatch.setattr(page, "_launch_saved_preflight", continued.append)

    page._runtime_install_finished(0)
    app.processEvents()

    assert continued == [config_path]
    assert page._environment_install_continuations == 1
    page.deleteLater()
    app.processEvents()


def test_environment_install_failure_restores_preflight_without_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, page = _page()
    page.project_root = tmp_path
    page.run_mode = "project-environment"
    page.process = QProcess(page)
    messages: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "critical",
        lambda _parent, _title, message: messages.append(message),
    )

    page._process_finished(2)

    assert page.preflight_button.isEnabled()
    assert not page.start_button.isEnabled()
    assert messages and "退出码 2" in messages[0]
    assert page._environment_install_continuations == 0
    page.deleteLater()
    app.processEvents()
