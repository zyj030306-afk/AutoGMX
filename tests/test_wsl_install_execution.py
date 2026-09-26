"""Regression tests for the Windows-to-WSL installer execution path."""

from argparse import Namespace
from unittest import mock

import install
from installer.models import CommandResult, InstallPlan
from installer.wsl_support import WslDistribution, WslSelection


def test_wsl_install_uses_selected_distribution_and_forwards_custom_gromacs_path(tmp_path):
    """A stale plan hint must not prevent fallback or lose --gromacs-prefix."""
    plan = InstallPlan(
        mode="wsl",
        reason="test",
        prefix=str(tmp_path / "runtime"),
        gromacs_prefix=r"D:\gromacs",
        commands=[
            ["wsl", "--status"],
            ["wsl", "-d", "Ubuntu-22.04", "--", "bash", "-lc", "python3 install.py install --mode auto --yes"],
        ],
    )
    args = Namespace(
        prefix=str(tmp_path / "runtime"),
        offline=None,
        gromacs_prefix=r"D:\gromacs",
        run_smoke_test=False,
        configure_path=False,
        no_shortcuts=False,
        allow_admin=False,
    )
    selected = WslSelection("Ubuntu-24.04", "/mnt/c/AutoGMX", 2)
    installed = [
        WslDistribution("Ubuntu-22.04", 2),
        WslDistribution("Ubuntu-24.04", 2, default=True),
    ]

    translated_paths = iter(["/mnt/c/AutoGMX/runtime", "/mnt/d/gromacs"])

    def translate(_wsl, _distribution, _path):
        return next(translated_paths)

    completed = CommandResult(["wsl.exe"], 0, "", "")
    with mock.patch.object(install.shutil, "which", return_value=r"C:\Windows\System32\wsl.exe"), mock.patch.object(
        install, "select_usable_wsl_distribution", return_value=(selected, ["Ubuntu-22.04 unavailable"], installed)
    ), mock.patch.object(install, "_path_for_wsl", side_effect=translate), mock.patch.object(
        install, "run_command", return_value=completed
    ) as run:
        assert install._wsl_install(plan, args) == 0

    command = run.call_args.args[0]
    assert command[:3] == [r"C:\Windows\System32\wsl.exe", "-d", "Ubuntu-24.04"]
    assert command[3:6] == ["--exec", "bash", "-lc"]
    shell_payload = command[-1]
    assert "AUTOGMX_WSL_DISTRIBUTION=Ubuntu-24.04" in shell_payload
    assert "--prefix /mnt/c/AutoGMX/runtime" in shell_payload
    assert "--gromacs-prefix /mnt/d/gromacs" in shell_payload
