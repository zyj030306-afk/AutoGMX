"""Safe uninstall of only AutoGMX-owned GROMACS installations."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import install
from installer.common import InstallerError
from installer.environment_cleanup import remove_old_private_environment
from installer.environment_manager import EnvironmentManager
from installer.gromacs_cleanup import plan_gromacs_removal, remove_owned_gromacs
from installer.models import CommandResult


def _record(prefix: Path, payload: dict) -> Path:
    path = prefix / "install" / "installation.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_existing_gromacs_is_protected_even_with_an_install_prefix(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    external = tmp_path / "external-gromacs"
    gmx = external / "bin" / "gmx.exe"
    gmx.parent.mkdir(parents=True)
    gmx.write_bytes(b"external")
    _record(runtime, {
        "mode": "existing", "installed_system": "Windows",
        "gromacs_command": str(gmx), "gromacs_install_prefix": str(external),
    })

    plan = plan_gromacs_removal(runtime, host_os="Windows")

    assert not plan["removable"]
    assert plan["status"] == "PROTECTED_EXTERNAL"
    with pytest.raises(InstallerError, match="复用|外部|保护"):
        remove_owned_gromacs(runtime, tmp_path, host_os="Windows")
    assert gmx.is_file()


def test_local_autogmx_source_gromacs_is_removed_and_recorded(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    target = tmp_path / "owned" / "gromacs"
    gmx = target / "bin" / "gmx.exe"
    gmx.parent.mkdir(parents=True)
    gmx.write_bytes(b"owned")
    (target / "share").mkdir()
    project = tmp_path / "project" / "md.xtc"
    project.parent.mkdir()
    project.write_bytes(b"trajectory")
    record = _record(runtime, {
        "schema_version": 1,
        "mode": "source", "installed_system": "Windows",
        "gromacs_command": str(gmx), "gromacs_install_prefix": str(target),
    })

    plan = plan_gromacs_removal(runtime, host_os="Windows")
    assert plan["removable"] and plan["ownership_basis"] == "legacy-install-record"

    report = remove_owned_gromacs(runtime, tmp_path, host_os="Windows")

    assert report["status"] == "PASS"
    assert not target.exists()
    assert project.is_file()
    updated = json.loads(record.read_text(encoding="utf-8"))
    assert updated["gromacs_command"] is None
    assert updated["gromacs_removal"]["status"] == "PASS"
    assert Path(report["report_path"]).is_file()


def test_wsl_owned_gromacs_uses_explicit_exec_python_and_cleans_proxy(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    proxy = runtime / "bin" / "gmx.cmd"
    ps1 = runtime / "bin" / "gmx-proxy.ps1"
    proxy.parent.mkdir(parents=True)
    proxy.write_text("proxy", encoding="utf-8")
    ps1.write_text("proxy", encoding="utf-8")
    _record(runtime, {
        "schema_version": 1,
        "mode": "micromamba", "installed_system": "Linux",
        "wsl_distribution": "Ubuntu-22.04",
        "environment_prefix": "/mnt/d/gromacs",
        "gromacs_command": "/mnt/d/gromacs/bin/gmx",
        "gromacs_install_prefix": "/mnt/d/gromacs",
        "windows_gmx_proxy": {
            "command": str(proxy), "powershell_proxy": str(ps1),
            "linux_gromacs": "/mnt/d/gromacs/bin/gmx",
        },
    })
    commands: list[list[str]] = []

    def runner(command, **_kwargs):
        command = list(map(str, command))
        commands.append(command)
        return CommandResult(command, 0, json.dumps({"status": "PASS", "removed": "/mnt/d/gromacs"}), "")

    report = remove_owned_gromacs(
        runtime, tmp_path, host_os="Windows", runner=runner,
        wsl_executable="wsl.exe",
    )

    assert report["status"] == "PASS"
    assert commands[0][:6] == [
        "wsl.exe", "-d", "Ubuntu-22.04", "--exec", "python3", "-c",
    ]
    assert commands[0][-1] == "/mnt/d/gromacs"
    assert "rm -rf" not in " ".join(commands[0])
    assert not proxy.exists() and not ps1.exists()


def test_remove_gromacs_cli_requires_confirmation_and_is_exposed() -> None:
    parser = install.build_parser()
    args = parser.parse_args(["remove-gromacs", "--prefix", "C:/AutoGMX/runtime"])
    with pytest.raises(InstallerError, match="--yes"):
        install.command_remove_gromacs(args)

    root = Path(__file__).resolve().parents[1]
    visual = (root / "visual_installer.py").read_text(encoding="utf-8")
    assert "卸载 GROMACS…" in visual
    assert '"remove-gromacs"' in visual


def test_runtime_config_records_gromacs_ownership(tmp_path: Path) -> None:
    target = tmp_path / "gromacs"
    plan = SimpleNamespace(
        mode="source", prefix=str(tmp_path / "runtime"),
        gromacs_prefix=str(target),
    )
    path = install._write_runtime_config(
        tmp_path / "runtime", plan, None, str(target / "bin" / "gmx.exe"),
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["gromacs_ownership"]["owned_by_autogmx"] is True
    assert payload["gromacs_ownership"]["removal_scope"] == str(target.resolve())


def test_maintenance_wizard_uses_bootstrap_python_not_installed_environment() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "Start-AutoGMX.ps1").read_text(encoding="utf-8")
    assert "if ($Wizard)" in source
    assert "Get-AutoGMXBootstrapPython" in source
    assert "MaintenanceWizardUsesBootstrap" in source


def test_old_environment_removal_preserves_gromacs_ownership_for_later_uninstall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = tmp_path / "runtime"
    source = tmp_path / "source"
    source.mkdir()
    target = tmp_path / "owned" / "gromacs"
    gmx = target / "bin" / "gmx.exe"
    gmx.parent.mkdir(parents=True)
    gmx.write_bytes(b"owned")
    monkeypatch.setattr(
        EnvironmentManager, "_short_windows_cache",
        lambda self: runtime / "short-cache",
    )
    _record(runtime, {
        "schema_version": 1,
        "mode": "source", "installed_system": "Windows",
        "environment_prefix": str(runtime / "envs" / "autogmx"),
        "gromacs_command": str(gmx), "gromacs_install_prefix": str(target),
    })

    remove_old_private_environment(runtime, source)

    assert not (runtime / "install" / "installation.json").exists()
    assert (runtime / "install" / "gromacs-installation.json").is_file()
    plan = plan_gromacs_removal(runtime, host_os="Windows")
    assert plan["removable"] and plan["target"] == str(target.resolve())


def test_old_environment_removal_preserves_wsl_gromacs_after_proxy_is_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = tmp_path / "runtime"
    source = tmp_path / "source"
    source.mkdir()
    proxy_command = runtime / "bin" / "gmx.cmd"
    proxy_script = runtime / "bin" / "gmx-proxy.ps1"
    proxy_command.parent.mkdir(parents=True)
    proxy_command.write_text("proxy", encoding="utf-8")
    proxy_script.write_text("proxy", encoding="utf-8")
    _record(runtime, {
        "mode": "source",
        "installed_system": "Linux",
        "wsl_distribution": "Ubuntu-22.04",
        "gromacs_command": "/mnt/d/gromacs/bin/gmx",
        "gromacs_install_prefix": "/mnt/d/gromacs",
        "gromacs_ownership": {
            "owned_by_autogmx": True,
            "removal_scope": "/mnt/d/gromacs",
        },
        "windows_gmx_proxy": {
            "command": str(proxy_command),
            "powershell_proxy": str(proxy_script),
            "linux_gromacs": "/mnt/d/gromacs/bin/gmx",
        },
    })
    monkeypatch.setattr(
        EnvironmentManager, "_short_windows_cache",
        lambda self: runtime / "short-cache",
    )

    remove_old_private_environment(runtime, source)

    assert not proxy_command.exists()
    preserved = runtime / "install" / "gromacs-installation.json"
    assert preserved.is_file()
    plan = plan_gromacs_removal(runtime, host_os="Windows")
    assert plan["removable"] is True
    assert plan["backend"] == "wsl"
    assert plan["target"] == "/mnt/d/gromacs"


def test_interactive_menu_exposes_gromacs_removal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _prompt: "7")
    assert install.interactive_command() == ["remove-gromacs"]
