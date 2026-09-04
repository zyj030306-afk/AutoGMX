"""Selectable Conda/Miniforge environment removal and protection boundaries."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import install
from installer.common import InstallerError
from installer.conda_cleanup import (
    CondaEnvironmentCandidate,
    _local_conda_executables,
    discover_conda_environments,
    remove_selected_conda_environment,
)
from installer.models import CommandResult


def _result(command, stdout: str = "", returncode: int = 0) -> CommandResult:
    return CommandResult(list(command), returncode, stdout=stdout)


def test_scan_lists_multiple_wsl_environments_with_explicit_external_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = tmp_path / "runtime"
    source = tmp_path / "source"
    source.mkdir()
    private = runtime / "envs" / "autogmx"
    private.mkdir(parents=True)
    record = runtime / "install" / "wsl-ligand-environment.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({
        "status": "PASS",
        "distribution": "Ubuntu-22.04",
        "resolved_home": "/home/zyj",
        "conda_root": "/home/zyj/miniforge3",
        "conda_environment": "autogmx-ligand",
    }), encoding="utf-8")
    monkeypatch.setattr("installer.conda_cleanup.shutil.which", lambda _name: None)
    monkeypatch.setattr("installer.conda_cleanup._windows_registered_conda_bases", lambda: [])

    def runner(command, **_kwargs):
        assert command[:3] == ["wsl.exe", "-d", "Ubuntu-22.04"]
        return _result(command, json.dumps([
            {"name": "base", "path": "/home/zyj/miniforge3", "is_base": True},
            {
                "name": "autogmx-ligand",
                "path": "/home/zyj/miniforge3/envs/autogmx-ligand",
                "is_base": False,
            },
            {
                "name": "research",
                "path": "/home/zyj/miniforge3/envs/research",
                "is_base": False,
            },
        ]))

    rows = discover_conda_environments(
        runtime, source, runner=runner, wsl_executable="wsl.exe",
    )
    assert len(rows) == 4
    assert next(item for item in rows if item.kind == "autogmx-private").removable
    base = next(item for item in rows if item.path == "/home/zyj/miniforge3")
    ligand = next(item for item in rows if item.conda_environment == "autogmx-ligand")
    research = next(item for item in rows if item.conda_environment == "research")
    assert base.removable and base.ownership == "external"
    assert base.base_environment and base.action == "remove-wsl-base"
    assert ligand.removable and ligand.action == "remove-wsl-environment"
    assert research.removable and research.ownership == "external"
    assert len({item.environment_id for item in rows}) == len(rows)


def test_nonstandard_wsl_base_name_is_listed_but_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = tmp_path / "runtime"
    source = tmp_path / "source"
    source.mkdir()
    record = runtime / "install" / "wsl-ligand-environment.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({
        "status": "PASS",
        "distribution": "Ubuntu",
        "conda_root": "/home/u/arbitrary-data",
    }), encoding="utf-8")
    monkeypatch.setattr("installer.conda_cleanup.shutil.which", lambda _name: None)
    monkeypatch.setattr("installer.conda_cleanup._windows_registered_conda_bases", lambda: [])

    def runner(command, **_kwargs):
        return _result(command, json.dumps([
            {"name": "base", "path": "/home/u/arbitrary-data", "is_base": True},
        ]))

    rows = discover_conda_environments(
        runtime, source, runner=runner, wsl_executable="wsl.exe",
    )
    base = next(item for item in rows if item.base_environment)
    assert not base.removable
    assert base.action == "protected"
    assert "避免递归误删" in base.reason


def test_scan_lists_windows_base_and_child_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = tmp_path / "Miniconda3"
    child = base / "envs" / "research"
    conda = base / "Scripts" / "conda.exe"
    uninstaller = base / "Uninstall-Miniconda3.exe"
    for path in (child / "conda-meta", conda.parent):
        path.mkdir(parents=True, exist_ok=True)
    conda.write_bytes(b"conda")
    uninstaller.write_bytes(b"uninstall")
    monkeypatch.setattr(
        "installer.conda_cleanup.shutil.which",
        lambda name: str(conda) if name.lower().startswith("conda") else None,
    )

    def runner(command, **_kwargs):
        return _result(command, json.dumps({
            "root_prefix": str(base),
            "envs": [str(base), str(child)],
        }))

    rows = discover_conda_environments(
        tmp_path / "runtime", tmp_path / "source", runner=runner,
    )
    base_row = next(item for item in rows if item.base_environment)
    child_row = next(item for item in rows if item.path == str(child.resolve()))
    assert base_row.action == "remove-local-base" and base_row.removable
    assert base_row.manager_executable == str(uninstaller)
    assert child_row.action == "remove-local-environment" and child_row.removable
    assert child_row.manager_executable == str(conda)


def test_windows_registered_custom_drive_conda_is_discovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = tmp_path / "custom-drive" / "Miniconda3"
    conda = base / "Scripts" / "conda.exe"
    conda.parent.mkdir(parents=True)
    conda.write_bytes(b"conda")
    monkeypatch.setattr("installer.conda_cleanup.shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "installer.conda_cleanup._windows_registered_conda_bases",
        lambda: [base],
    )
    assert _local_conda_executables() == [str(conda.resolve())]


def test_read_only_environment_scan_does_not_recreate_mamba_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = tmp_path / "runtime"
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setattr("installer.conda_cleanup.shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "installer.conda_cleanup._windows_registered_conda_bases", lambda: [],
    )

    assert discover_conda_environments(runtime, source) == []
    assert not (runtime / "mamba-root").exists()
    assert not (runtime / "cache").exists()


def test_scan_exposes_private_residual_for_retry_without_recreating_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = tmp_path / "runtime"
    source = tmp_path / "source"
    source.mkdir()
    residual = runtime / "mamba-root"
    residual.mkdir(parents=True)
    (residual / "locked.bin").write_bytes(b"locked")
    monkeypatch.setattr("installer.conda_cleanup.shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "installer.conda_cleanup._windows_registered_conda_bases", lambda: [],
    )

    rows = discover_conda_environments(runtime, source)

    assert len(rows) == 1
    assert rows[0].kind == "autogmx-private-residuals"
    assert rows[0].action == "remove-private-runtime"
    assert rows[0].removable is True
    assert "待清理残留" in rows[0].display_name
    assert not (runtime / "envs" / "autogmx").exists()
    assert not (runtime / "cache").exists()


def test_private_removal_propagates_deferred_cleanup_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = tmp_path / "runtime"
    source = tmp_path / "source"
    source.mkdir()
    candidate = CondaEnvironmentCandidate(
        "private", "AutoGMX residual", "Windows/local",
        "autogmx-private-residuals", str(runtime), "autogmx", True,
        "pending", "remove-private-runtime",
    )
    deferred = [{"path": str(runtime / "pending"), "cleanup_pid": 4242}]
    monkeypatch.setattr(
        "installer.conda_cleanup.remove_old_private_environment",
        lambda *_args, **_kwargs: {
            "status": "PASS_WITH_DEFERRED_CLEANUP",
            "cleanup_complete": False,
            "deferred_cleanup": deferred,
        },
    )

    report = remove_selected_conda_environment(
        runtime, source, candidate.environment_id, candidates=[candidate],
    )

    assert report["status"] == "PASS_WITH_DEFERRED_CLEANUP"
    assert report["deferred_cleanup"] == deferred


def test_remove_selected_wsl_environment_uses_exact_argument_array(
    tmp_path: Path,
) -> None:
    runtime = tmp_path / "runtime"
    source = tmp_path / "source"
    source.mkdir()
    record = runtime / "install" / "wsl-ligand-environment.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({
        "status": "PASS",
        "distribution": "Ubuntu",
        "conda_root": "/home/u/miniforge3",
        "conda_environment": "autogmx-ligand",
        "tools": {"acpype": "/tool"},
    }), encoding="utf-8")
    candidate = CondaEnvironmentCandidate(
        "conda-test", "AutoGMX ligand", "WSL2/Ubuntu", "wsl-conda-environment",
        "/home/u/miniforge3/envs/autogmx-ligand", "autogmx", True, "recorded",
        "remove-wsl-environment", distribution="Ubuntu",
        conda_root="/home/u/miniforge3", conda_environment="autogmx-ligand",
    )
    commands: list[list[str]] = []

    def runner(command, **_kwargs):
        commands.append(list(command))
        if "env" in command:
            return _result(command)
        return _result(command, '{"exists": false}')

    report = remove_selected_conda_environment(
        runtime, source, candidate.environment_id,
        runner=runner, wsl_executable="wsl.exe", candidates=[candidate],
    )
    assert commands[0] == [
        "wsl.exe", "-d", "Ubuntu", "--exec", "/home/u/miniforge3/bin/conda",
        "env", "remove", "--yes", "--prefix",
        "/home/u/miniforge3/envs/autogmx-ligand",
    ]
    assert commands[1][:5] == ["wsl.exe", "-d", "Ubuntu", "--exec", "python3"]
    assert report["status"] == "PASS"
    assert report["wsl_ligand_record_invalidated"] is True
    assert json.loads(record.read_text(encoding="utf-8"))["status"] == "REMOVED"
    assert Path(report["report_path"]).is_file()


def test_external_environment_requires_extra_confirmation_flag(tmp_path: Path) -> None:
    candidate = CondaEnvironmentCandidate(
        "external", "Research", "WSL2/Ubuntu", "wsl-conda-environment",
        "/home/u/miniforge3/envs/research", "external", True,
        "user environment", "remove-wsl-environment", distribution="Ubuntu",
        conda_root="/home/u/miniforge3", conda_environment="research",
    )
    with pytest.raises(InstallerError, match="--allow-external"):
        remove_selected_conda_environment(
            tmp_path / "runtime", tmp_path / "source", "external",
            candidates=[candidate],
        )


def test_external_base_requires_external_and_base_confirmation(tmp_path: Path) -> None:
    candidate = CondaEnvironmentCandidate(
        "base", "Miniforge base", "WSL2/Ubuntu", "wsl-conda-base",
        "/home/u/miniforge3", "external", True,
        "external base", "remove-wsl-base", distribution="Ubuntu",
        conda_root="/home/u/miniforge3", base_environment=True,
    )
    with pytest.raises(InstallerError, match="--allow-base"):
        remove_selected_conda_environment(
            tmp_path / "runtime", tmp_path / "source", "base",
            candidates=[candidate], allow_external=True,
        )


def test_external_wsl_base_removal_requires_both_flags_and_exact_path(
    tmp_path: Path,
) -> None:
    candidate = CondaEnvironmentCandidate(
        "base", "Miniforge base", "WSL2/Ubuntu", "wsl-conda-base",
        "/home/u/miniforge3", "external", True,
        "external base", "remove-wsl-base", distribution="Ubuntu",
        conda_root="/home/u/miniforge3", base_environment=True,
    )
    commands: list[list[str]] = []

    def runner(command, **_kwargs):
        commands.append(list(command))
        return _result(command, '{"exists": false}')

    report = remove_selected_conda_environment(
        tmp_path / "runtime", tmp_path / "source", "base",
        candidates=[candidate], runner=runner, wsl_executable="wsl.exe",
        allow_external=True, allow_base=True,
    )
    assert commands[0][-2:] == ["/home/u/miniforge3", "/home/u/miniforge3"]
    assert commands[0][:5] == ["wsl.exe", "-d", "Ubuntu", "--exec", "python3"]
    assert report["status"] == "PASS"


def test_refuses_to_remove_local_environment_running_current_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment = tmp_path / "Miniconda3" / "envs" / "active"
    manager = tmp_path / "Miniconda3" / "Scripts" / "conda.exe"
    python = environment / "python.exe"
    environment.mkdir(parents=True)
    manager.parent.mkdir(parents=True)
    manager.write_bytes(b"conda")
    python.write_bytes(b"python")
    candidate = CondaEnvironmentCandidate(
        "active", "Active", "Windows", "local-conda-environment",
        str(environment), "external", True, "detected",
        "remove-local-environment", manager_executable=str(manager),
    )
    monkeypatch.setattr("installer.conda_cleanup.sys.executable", str(python))

    with pytest.raises(InstallerError, match="正在运行当前 AutoGMX/Python"):
        remove_selected_conda_environment(
            tmp_path / "runtime", tmp_path / "source", "active",
            candidates=[candidate], allow_external=True,
        )


def test_remove_conda_cli_requires_explicit_id_and_yes() -> None:
    parser = install.build_parser()
    args = parser.parse_args([
        "remove-conda-environment", "--prefix", "C:/AutoGMX/runtime",
        "--environment-id", "conda-test",
    ])
    with pytest.raises(InstallerError, match="--yes"):
        install.command_remove_conda_environment(args)


def test_remove_conda_cli_parses_external_and_base_confirmations() -> None:
    args = install.build_parser().parse_args([
        "remove-conda-environment", "--prefix", "C:/AutoGMX/runtime",
        "--environment-id", "conda-base", "--yes",
        "--allow-external", "--allow-base",
    ])
    assert args.yes and args.allow_external and args.allow_base


def test_both_visual_surfaces_expose_selectable_removal() -> None:
    root = Path(__file__).resolve().parents[1]
    tkinter_source = (root / "visual_installer.py").read_text(encoding="utf-8")
    main_source = (root / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    assert "选择并卸载环境…" in tkinter_source
    assert "list-conda-environments" in tkinter_source
    assert "remove-conda-environment" in tkinter_source
    assert "--allow-external" in tkinter_source and "--allow-base" in tkinter_source
    assert "选择并卸载环境…" in main_source
    assert "list-conda-environments" in main_source
    assert "remove-conda-environment" in main_source
    assert "--allow-external" in main_source and "--allow-base" in main_source
