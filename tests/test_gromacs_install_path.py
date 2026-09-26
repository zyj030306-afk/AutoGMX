from __future__ import annotations

from pathlib import Path

import pytest

from install import build_parser, resolve_gromacs_prefix
from installer.environment_manager import EnvironmentManager
from installer.models import SystemProfile
from installer.planner import plan_install


def profile(os_name: str = "Linux") -> SystemProfile:
    return SystemProfile(
        os_name=os_name,
        os_version="test",
        architecture="x86_64",
        distribution="test" if os_name == "Linux" else None,
        is_wsl=False,
        cpu_model="test",
        cpu_cores=8,
        memory_gib=16.0,
        disk_free_gib=100.0,
        is_admin=False,
        tools={"wsl_distribution": "Ubuntu-24.04" if os_name == "Windows" else None},
    )


def test_micromamba_plan_uses_selected_gromacs_directory(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    target = tmp_path / "software" / "gromacs-env"
    plan = plan_install(profile(), runtime, "micromamba", target)
    assert plan.gromacs_prefix == str(target.resolve())
    assert plan.commands[0][plan.commands[0].index("-p") + 1] == str(target.resolve())


def test_source_plan_uses_selected_cmake_install_prefix(tmp_path: Path) -> None:
    target = tmp_path / "gromacs-2026"
    plan = plan_install(profile(), tmp_path / "runtime", "source", target)
    assert plan.gromacs_prefix == str(target.resolve())
    assert f"-DCMAKE_INSTALL_PREFIX={target.resolve()}" in plan.commands[0]


def test_wsl_plan_records_selected_windows_directory(tmp_path: Path) -> None:
    target = tmp_path / "gromacs-wsl"
    plan = plan_install(profile("Windows"), tmp_path / "runtime", "wsl", target)
    assert plan.mode == "wsl"
    assert plan.gromacs_prefix == str(target.resolve())


def test_environment_manager_accepts_external_environment_prefix(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    target = tmp_path / "custom" / "gromacs-env"
    manager = EnvironmentManager(runtime, Path(__file__).resolve().parents[1], env_prefix=target)
    assert manager.env_prefix == target.resolve()
    assert manager.prefix == runtime.resolve()


def test_cli_accepts_gromacs_prefix() -> None:
    args = build_parser().parse_args([
        "install", "--mode", "micromamba", "--gromacs-prefix", "D:/GROMACS", "--yes",
    ])
    assert args.gromacs_prefix == "D:/GROMACS"


def test_rejects_filesystem_root_and_home() -> None:
    with pytest.raises(Exception):
        resolve_gromacs_prefix(str(Path(Path.cwd().anchor)))
    with pytest.raises(Exception):
        resolve_gromacs_prefix(str(Path.home()))


def test_gromacs_path_rejects_source_and_private_runtime_conflicts(
    tmp_path: Path,
) -> None:
    source = tmp_path / "AutoGMX-source"
    runtime = tmp_path / "runtime"
    source.mkdir()
    runtime.mkdir()
    with pytest.raises(Exception, match="源码目录重叠"):
        resolve_gromacs_prefix(
            str(source / "gromacs"), runtime_prefix=runtime, source_root=source,
        )
    with pytest.raises(Exception, match="私有 Python/缓存/日志目录冲突"):
        resolve_gromacs_prefix(
            str(runtime / "envs" / "autogmx"),
            runtime_prefix=runtime,
            source_root=source,
        )
    allowed = runtime / "gromacs-windows"
    assert resolve_gromacs_prefix(
        str(allowed), runtime_prefix=runtime, source_root=source,
    ) == allowed.resolve()
    portable_runtime = source / "runtime"
    portable_allowed = portable_runtime / "gromacs-windows"
    assert resolve_gromacs_prefix(
        str(portable_allowed),
        runtime_prefix=portable_runtime,
        source_root=source,
    ) == portable_allowed.resolve()


def test_both_installers_expose_and_preserve_selected_gromacs_path() -> None:
    root = Path(__file__).resolve().parents[1]
    tkinter_source = (root / "visual_installer.py").read_text(encoding="utf-8")
    qt_source = (root / "app" / "gui" / "install_wizard.py").read_text(encoding="utf-8")
    main_source = (root / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")

    assert '"GROMACS 新安装位置"' in tkinter_source
    assert 'profile_tab,' in tkinter_source
    assert "AUTOGMX_VISUAL_GROMACS_PREFIX" in tkinter_source
    assert '"--gromacs-prefix"' in tkinter_source
    assert '"--gromacs-prefix"' in qt_source
    assert '"--prefix", str(runtime_prefix)' in qt_source
    assert "default_gromacs_prefix" in qt_source
    assert "InstallWizard(self, runtime_prefix=RUNTIME_PREFIX)" in main_source
