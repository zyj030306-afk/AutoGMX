"""Cross-machine installer UI and optional-WSL regressions for 0.5.19."""

from pathlib import Path

from install import _include_ligand_environment_in_plan
from installer.models import SystemProfile
from installer.planner import plan_install


ROOT = Path(__file__).resolve().parents[1]


def _existing_windows_profile(*, wsl_distribution: str | None = None) -> SystemProfile:
    return SystemProfile(
        os_name="Windows", os_version="11", architecture="amd64",
        distribution=None, is_wsl=False, cpu_model="test", cpu_cores=16,
        memory_gib=32, disk_free_gib=100, is_admin=False,
        tools={"wsl": "wsl.exe", "wsl_distribution": wsl_distribution},
        gromacs_version="2025.1",
        gromacs_command=r"D:\gromacs-win-2025\bin\gmx.exe",
    )


def test_existing_gromacs_core_route_needs_no_admin_or_reboot() -> None:
    profile = _existing_windows_profile(wsl_distribution=None)
    plan = plan_install(profile, Path(r"C:\Users\Admin\AppData\Local\AutoGMX\runtime"), "existing")
    core = _include_ligand_environment_in_plan(profile, plan, False)
    assert core.mode == "existing"
    assert core.gromacs_command == profile.gromacs_command
    assert core.requires_admin is False
    assert core.requires_reboot is False
    assert not any("--install" in command for command in core.commands)


def test_optional_ligand_route_adds_admin_only_when_explicit_and_wsl_missing() -> None:
    profile = _existing_windows_profile(wsl_distribution=None)
    plan = plan_install(profile, Path(r"C:\AutoGMX\runtime"), "existing")
    complete = _include_ligand_environment_in_plan(profile, plan, True)
    assert complete.requires_admin is True
    assert complete.requires_reboot is True
    assert ["wsl", "--install", "-d", "Ubuntu", "--no-launch"] in complete.commands


def test_existing_wsl_can_add_ligand_tools_without_windows_admin() -> None:
    profile = _existing_windows_profile(wsl_distribution="Ubuntu-24.04")
    plan = plan_install(profile, Path(r"C:\AutoGMX\runtime"), "existing")
    complete = _include_ligand_environment_in_plan(profile, plan, True)
    assert complete.requires_admin is False
    assert complete.requires_reboot is False


def test_both_visual_installers_expose_safe_optional_scope() -> None:
    tkinter_ui = (ROOT / "visual_installer.py").read_text(encoding="utf-8")
    qt_ui = (ROOT / "app" / "gui" / "install_wizard.py").read_text(encoding="utf-8")
    assert "self.install_ligand_environment = tk.BooleanVar(value=privileged_resume)" in tkinter_ui
    assert 'os.environ.get("AUTOGMX_VISUAL_ADMIN_RESUME", "") == "1"' in tkinter_ui
    assert "_review_optional_admin_scope" in tkinter_ui
    assert "_restart_elevated" in tkinter_ui and "ShellExecuteW" in tkinter_ui
    assert "AUTOGMX_VISUAL_EXISTING_GMX" in tkinter_ui
    assert "兼容路线" in tkinter_ui
    assert "可选：安装 WSL2 自动配体环境" in tkinter_ui
    assert 'args.append("--with-ligand-environment")' in qt_ui
    assert 'args.append("--allow-admin")' in qt_ui
    assert "self.with_ligand_environment.setChecked(False)" in qt_ui
    assert "兼容核心安装" in qt_ui
