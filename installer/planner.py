"""Choose a safe platform-specific installation route."""

from __future__ import annotations

from pathlib import Path

from config.version_policy import MIN_GROMACS_YEAR, is_supported_gromacs_version
from .gromacs_acceleration import (
    decide_gromacs_acceleration, gromacs_version_matches, normalize_gromacs_version_request,
)
from .models import InstallPlan, SystemProfile

def plan_install(
    profile: SystemProfile, prefix: Path, requested: str = "auto",
    gromacs_prefix: Path | None = None,
    acceleration: str = "auto",
    gromacs_version: str = "auto",
) -> InstallPlan:
    gromacs_prefix = gromacs_prefix.expanduser().resolve() if gromacs_prefix else None
    requested = requested.lower()
    allowed = {"auto", "existing", "micromamba", "system", "source", "docker", "wsl"}
    if requested not in allowed:
        raise ValueError(f"未知安装模式：{requested}")
    os_name = profile.os_name.lower()
    native_windows = os_name == "windows" and not profile.is_wsl
    version_request = normalize_gromacs_version_request(gromacs_version)
    reusable_gromacs = bool(
        profile.gromacs_command and is_supported_gromacs_version(profile.gromacs_version)
        and gromacs_version_matches(profile.gromacs_version, version_request)
    )
    acceleration_decision = decide_gromacs_acceleration(profile, acceleration)
    # A supported native gmx.exe remains the best GROMACS runtime on Windows.
    # The portable core route does not require WSL.  A separate WSL ligand
    # environment is appended only when the user explicitly requests it.
    if reusable_gromacs and requested in {"existing", "auto"}:
        warnings = []
        alternatives = ["micromamba", "source", "docker"]
        if native_windows:
            warnings.append(
                "复用原生 GROMACS；核心安装不要求 WSL2。只有显式选择自动配体参数化环境时，"
                "才另外检查或安装 WSL2 AmberTools/ACPYPE。"
            )
            alternatives = ["wsl", "docker"]
        return InstallPlan(
            "existing", f"检测到可复用的 GROMACS {profile.gromacs_version}", str(prefix),
            gromacs_prefix=str(gromacs_prefix) if gromacs_prefix else None,
            gromacs_command=profile.gromacs_command, warnings=warnings, alternatives=alternatives,
            gromacs_acceleration="existing",
            acceleration_reason="复用已有 GROMACS；安装后读取 gmx --version 判定其 CPU/CUDA 构建。",
            gromacs_version_request=version_request,
        )
    if requested == "existing":
        mismatch = bool(
            profile.gromacs_command
            and is_supported_gromacs_version(profile.gromacs_version)
            and not gromacs_version_matches(profile.gromacs_version, version_request)
        )
        return InstallPlan(
            "existing",
            (
                f"已有 GROMACS {profile.gromacs_version} 不符合请求版本 {version_request}"
                if mismatch else f"未找到 GROMACS {MIN_GROMACS_YEAR}+"
            ),
            str(prefix),
            gromacs_prefix=str(gromacs_prefix) if gromacs_prefix else None,
            warnings=[
                "请选择 auto 安装模式以安装指定版本，或把版本改为 auto 以复用已有 GROMACS。"
                if mismatch else "请安装合格版本或改用 auto 模式"
            ],
            gromacs_acceleration=acceleration_decision.selected,
            acceleration_reason=acceleration_decision.reason,
            gromacs_version_request=version_request,
        )

    mode = requested
    if requested == "auto":
        if native_windows:
            # Keep both the GUI and GROMACS on the host.  WSL remains an
            # optional ligand-tool backend and is never the automatic MD
            # runtime or file-selection environment.
            mode = "source"
        elif os_name in {"linux", "darwin"}:
            mode = "micromamba"
        else:
            mode = "docker"
    elif native_windows and requested == "micromamba":
        # conda-forge does not provide the project GROMACS environment for
        # win-64.  The Python/GUI environment still uses Micromamba, while the
        # verified GROMACS source is built into the selected Windows folder.
        mode = "source"

    if mode == "wsl":
        warnings = [
            "这是用户明确选择的旧版兼容路线：GROMACS 将位于 WSL2/Linux。"
            "如需从 Windows 原生文件对话框选择分子，请改用 auto、existing 或 source。"
        ]
        commands = [["wsl", "--status"], ["wsl", "--install", "-d", "Ubuntu"]]
        distribution = profile.tools.get("wsl_distribution")
        if distribution:
            commands[1] = ["wsl", "-d", str(distribution), "--exec", "bash", "-lc", "python3 install.py install --mode auto --yes"]
        return InstallPlan(mode, "显式使用 WSL2/Linux 兼容运行环境（自动模式不会选择此路线）", str(prefix),
                           gromacs_prefix=str(gromacs_prefix) if gromacs_prefix else None,
                           requires_admin=not bool(distribution), requires_reboot=not bool(distribution),
                           commands=commands, warnings=warnings, alternatives=["docker"],
                           gromacs_acceleration=acceleration_decision.selected,
                           acceleration_reason=(
                               acceleration_decision.reason
                               + " Windows 检测仅用于预选；进入 WSL 后会再次检测并允许自动回退 CPU。"
                           ), gromacs_version_request=version_request)
    if mode == "docker":
        if version_request != "auto":
            raise ValueError(
                "Docker 镜像当前只支持 auto 版本；请选择本机 source，或复用版本匹配的 existing GROMACS。"
            )
        return InstallPlan(mode, "容器可隔离依赖并提供可复现运行环境", str(prefix),
                           gromacs_prefix=str(gromacs_prefix) if gromacs_prefix else None, commands=[["docker", "compose", "build"], ["docker", "compose", "run", "--rm", "autogmx", "verify"]],
                           warnings=[] if profile.tools.get("docker") else ["未检测到 Docker；请先安装 Docker Engine/Desktop"],
                           alternatives=["micromamba", "source"],
                           gromacs_acceleration=acceleration_decision.selected,
                           acceleration_reason=acceleration_decision.reason,
                           gromacs_version_request=version_request)
    if mode == "system":
        if os_name == "linux":
            if profile.tools.get("apt-get"):
                commands = [["sudo", "apt-get", "update"], ["sudo", "apt-get", "install", "-y", "gromacs"]]
            elif profile.tools.get("dnf"):
                commands = [["sudo", "dnf", "install", "-y", "gromacs"]]
            elif profile.tools.get("yum"):
                commands = [["sudo", "yum", "install", "-y", "gromacs"]]
            elif profile.tools.get("zypper"):
                commands = [["sudo", "zypper", "--non-interactive", "install", "gromacs"]]
            elif profile.tools.get("pacman"):
                commands = [["sudo", "pacman", "-S", "--needed", "gromacs"]]
            else:
                commands = []
        elif os_name == "darwin":
            commands = [["brew", "install", "gromacs"]] if profile.tools.get("brew") else []
        else:
            commands = []
        return InstallPlan(mode, "使用操作系统包管理器", str(prefix),
                           gromacs_prefix=str(gromacs_prefix) if gromacs_prefix else None, requires_admin=os_name == "linux",
                           commands=commands, warnings=["发行版软件包可能不是最新 GROMACS；安装后仍会执行版本和功能验证"],
                           alternatives=["micromamba", "source"],
                           gromacs_acceleration="system",
                           acceleration_reason="系统包管理器决定构建类型；安装后读取 gmx --version 验证。",
                           gromacs_version_request=version_request)
    if mode == "source":
        source_install = gromacs_prefix or (
            prefix / ("gromacs-windows" if native_windows else "gromacs")
        )
        source_acceleration = acceleration_decision.selected
        source_reason = acceleration_decision.reason
        if source_acceleration == "cuda" and not profile.tools.get("nvcc"):
            if str(acceleration).lower() == "cuda":
                raise ValueError("源码 CUDA 构建需要实际运行环境中可用的 nvcc（CUDA Toolkit）。")
            source_acceleration = "cpu"
            source_reason += " 宿主机未检测到 nvcc；本地源码自动模式改用 CPU。"
        warnings = ["源码构建耗时较长，需要 CMake 3.28+ 和 C/C++ 编译器"]
        if native_windows:
            warnings = [
                "GROMACS 将从已校验的官方源码构建到 Windows 本地目录；不会安装到 WSL、Docker 或虚拟机。",
                "本机构建需要 Microsoft Visual Studio 2022 C++ Build Tools；FFT 使用兼容的内置 FFTPACK。",
            ]
        return InstallPlan(mode, "从已校验的官方源码构建宿主机本地版本", str(prefix),
                           gromacs_prefix=str(source_install),
                           commands=[["cmake", "-S", "<source>", "-B", "<build>", (
                               "-DGMX_FFT_LIBRARY=fftpack" if native_windows else "-DGMX_BUILD_OWN_FFTW=ON"
                           ), f"-DCMAKE_INSTALL_PREFIX={source_install}"],
                                     ["cmake", "--build", "<build>", "--parallel", str(profile.cpu_cores)],
                                     ["cmake", "--install", "<build>"]],
                           warnings=warnings, alternatives=["existing", "micromamba"],
                           gromacs_acceleration=source_acceleration,
                           acceleration_reason=source_reason,
                           gromacs_version_request=version_request)
    environment_prefix = gromacs_prefix or (prefix / "envs" / "autogmx")
    return InstallPlan("micromamba", "创建隔离、可复现且无需管理员权限的 GROMACS 科学环境", str(prefix),
                       gromacs_prefix=str(environment_prefix),
                       commands=[["micromamba", "create", "-y", "-p", str(environment_prefix), "-f", "environment.yml"]],
                       alternatives=["source", "docker"],
                       gromacs_acceleration=acceleration_decision.selected,
                       acceleration_reason=acceleration_decision.reason,
                       gromacs_version_request=version_request)
