"""Host-native GROMACS and file-selection regressions for 0.5.22."""

from __future__ import annotations

from pathlib import Path

from installer.models import SystemProfile
from installer.planner import plan_install


ROOT = Path(__file__).resolve().parents[1]


def _profile(os_name: str, **overrides: object) -> SystemProfile:
    values: dict[str, object] = {
        "os_name": os_name,
        "os_version": "test",
        "architecture": "amd64" if os_name == "Windows" else "x86_64",
        "distribution": "Test Linux" if os_name == "Linux" else None,
        "is_wsl": False,
        "cpu_model": "test",
        "cpu_cores": 8,
        "memory_gib": 16,
        "disk_free_gib": 100,
        "is_admin": False,
        "tools": {"wsl": None, "docker": None, "nvcc": None},
    }
    values.update(overrides)
    return SystemProfile(**values)  # type: ignore[arg-type]


def test_windows_auto_installs_to_selected_host_directory(tmp_path: Path) -> None:
    target = tmp_path / "native-gromacs"
    plan = plan_install(
        _profile("Windows"), tmp_path / "runtime", "auto", target,
    )
    assert plan.mode == "source"
    assert plan.gromacs_prefix == str(target.resolve())
    assert not plan.requires_admin
    assert all(command[0] != "wsl" for command in plan.commands)
    assert all(command[0] != "docker" for command in plan.commands)


def test_windows_reuses_verified_host_gmx() -> None:
    command = r"D:\gromacs-win-2025\bin\gmx.exe"
    plan = plan_install(
        _profile("Windows", gromacs_version="2025.1", gromacs_command=command),
        Path(r"D:\AutoGMX\runtime"),
    )
    assert plan.mode == "existing"
    assert plan.gromacs_command == command


def test_linux_and_macos_keep_native_cross_platform_routes(tmp_path: Path) -> None:
    for system in ("Linux", "Darwin"):
        plan = plan_install(_profile(system), tmp_path / system, "auto")
        assert plan.mode == "micromamba"
        assert plan.mode not in {"wsl", "docker"}


def test_explicit_wsl_compatibility_route_is_still_available(tmp_path: Path) -> None:
    profile = _profile(
        "Windows",
        tools={"wsl": "wsl.exe", "wsl_distribution": "Ubuntu-24.04", "nvcc": None},
    )
    plan = plan_install(profile, tmp_path / "runtime", "wsl")
    assert plan.mode == "wsl"
    assert any(command[0] == "wsl" for command in plan.commands)


def test_windows_source_uses_supported_fft_and_executable_layout() -> None:
    source = (ROOT / "installer" / "source_builder.py").read_text(encoding="utf-8")
    assert '"-DBUILD_TESTING=OFF"' in source
    assert source.index('"-DBUILD_TESTING=OFF"') < source.index('"-DGMX_BUILD_UNITTESTS=OFF"')
    assert '"-DGMX_FFT_LIBRARY=fftpack"' in source
    assert '"-DGMX_USE_HDF5=OFF"' in source
    assert '"gmx.exe" if native_windows else "gmx"' in source
    assert '"--config", "Release"' in source
    assert "不会回退到 WSL/虚拟机" in source
    environment = (ROOT / "environment-python-win.yml").read_text(encoding="utf-8")
    assert "cmake>=3.28" in environment


def test_gui_uses_host_file_dialogs_and_migrates_legacy_wsl_gui() -> None:
    window = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    launcher = (ROOT / "launcher.py").read_text(encoding="utf-8")
    startup = (ROOT / "Start-AutoGMX.ps1").read_text(encoding="utf-8")
    assert "def host_dialog_start" in window
    assert "从这台电脑选择对接复合物" in window
    assert "选择这台电脑上的项目目录" in window
    assert "旧版 WSL/虚拟机安装记录" in launcher
    assert "需要迁移为本机 AutoGMX 环境" in launcher
    assert "$record.installed_system -eq \"Linux\"" in startup
