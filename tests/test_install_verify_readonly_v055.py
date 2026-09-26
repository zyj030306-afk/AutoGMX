"""The verify command checks recorded environments without installing them."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest import mock

import install
from installer.models import CheckResult, SystemProfile


def _profile(gmx: str) -> SystemProfile:
    return SystemProfile(
        os_name="Windows", os_version="11", architecture="amd64", distribution=None,
        is_wsl=False, cpu_model="test", cpu_cores=8, memory_gib=16,
        disk_free_gib=100, is_admin=False, tools={},
        gromacs_version="2025.1", gromacs_command=gmx,
    )


def test_command_verify_never_bootstraps_or_installs(tmp_path):
    prefix = tmp_path / "runtime"
    install_dir = prefix / "install"
    install_dir.mkdir(parents=True)
    environment_prefix = prefix / "envs" / "autogmx"
    gmx = str(tmp_path / "gmx.exe")
    (install_dir / "installation.json").write_text(json.dumps({
        "mode": "existing",
        "project_root": str(tmp_path),
        "environment_prefix": str(environment_prefix),
        "micromamba": str(prefix / "bin" / "micromamba.exe"),
        "gromacs_command": gmx,
        "gromacs_install_prefix": None,
        "wsl_ligand_environment_requested": True,
    }), encoding="utf-8")
    (install_dir / "wsl-ligand-environment.json").write_text(json.dumps({
        "status": "PASS", "detail": "recorded ready",
    }), encoding="utf-8")
    manager = mock.Mock(name="existing-manager")

    def python_checks(received, **kwargs):
        assert received is manager
        assert kwargs["bootstrap"] is False
        return [CheckResult("Python record", True, "checked without bootstrap")]

    args = SimpleNamespace(prefix=str(prefix), verbose=False)
    with mock.patch.object(install, "detect_system", return_value=_profile(gmx)), mock.patch.object(
        install, "EnvironmentManager", return_value=manager,
    ), mock.patch.object(install, "_python_checks", side_effect=python_checks), mock.patch.object(
        install, "_gui_check", return_value=CheckResult("GUI", True, "ok"),
    ), mock.patch.object(
        install, "check_gromacs", return_value=[CheckResult("GROMACS", True, "2025.1")],
    ), mock.patch.object(
        install, "ensure_analysis_environment",
        return_value=({"core_ready": True}, [CheckResult("Analysis", True, "read-only probe")]),
    ) as analysis_probe, mock.patch.object(
        manager, "install_conda_packages",
    ), mock.patch.object(
        install, "write_install_record", return_value=(tmp_path / "a", tmp_path / "b", tmp_path / "c"),
    ), mock.patch.object(install, "ensure_wsl_ligand_environment") as installer:
        assert install.command_verify(args) == 0

    installer.assert_not_called()
    manager.install_conda_packages.assert_not_called()
    assert analysis_probe.call_args.kwargs["repair"] is False
    manager.bootstrap_micromamba.assert_not_called()
    manager.create_environment.assert_not_called()
