"""GROMACS version selection and visible GUI hand-off regressions (0.5.13)."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import install
from installer.models import CommandResult
from installer.verification import check_gromacs


ROOT = Path(__file__).resolve().parents[1]


def test_cli_accepts_auto_year_and_exact_gromacs_versions() -> None:
    parser = install.build_parser()
    exact = parser.parse_args([
        "install", "--gromacs-version", "2025.4", "--gromacs-acceleration", "cuda",
    ])
    assert exact.gromacs_version == "2025.4"
    assert exact.gromacs_acceleration == "cuda"
    year = parser.parse_args(["plan", "--gromacs-version", "2025"])
    assert year.gromacs_version == "2025"


def test_post_install_check_rejects_wrong_explicit_version() -> None:
    def fake_run(command, **_kwargs):
        argv = [str(item) for item in command]
        if "--version" in argv:
            return CommandResult(argv, 0, "GROMACS version: 2026.0\nGPU support: CUDA\n", "")
        return CommandResult(argv, 0, "mdrun help", "")

    with mock.patch("installer.verification.run_command", side_effect=fake_run):
        checks = check_gromacs("gmx", expected_acceleration="cuda", expected_version="2025.4")
    version = next(item for item in checks if item.name == "GROMACS 请求版本")
    assert version.required and not version.ok
    assert "实际 2026.0" in version.detail and "请求 2025.4" in version.detail


def test_hidden_wsl_launch_has_visible_failure_and_retry_paths() -> None:
    launcher = (ROOT / "launcher.py").read_text(encoding="utf-8")
    assert "AutoGMX WSL 主界面启动失败" in launcher
    assert 'RUNTIME_PREFIX / "logs" / "gui.log"' in launcher
    assert "CREATE_NO_WINDOW" in launcher

    visual = (ROOT / "visual_installer.py").read_text(encoding="utf-8")
    assert "重试：进入模拟设置" in visual
    assert "WSL/Qt 日志" in visual

    powershell = (ROOT / "Start-AutoGMX.ps1").read_text(encoding="ascii")
    assert "$process.HasExited" in powershell
    assert "Opening the visual repair/check page" in powershell
    assert "Start-AutoGMXVisualInstaller $Python $RuntimePrefix" in powershell


def test_windows_verify_delegates_linux_runtime_back_to_wsl() -> None:
    source = (ROOT / "install.py").read_text(encoding="utf-8")
    assert 'config.get("installed_system") == "Linux"' in source
    assert "python3 install.py verify --prefix" in source
    assert "select_usable_wsl_distribution" in source
