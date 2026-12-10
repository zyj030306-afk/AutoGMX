#!/usr/bin/env python3
"""AutoGMX zero-dependency bootstrap installer.

No arguments opens a small guided terminal flow. Every mutating route first
prints a plan; administrative commands additionally require --allow-admin.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import shlex
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if sys.version_info < (3, 10):
    version = ".".join(map(str, sys.version_info[:3]))
    raise SystemExit(f"AutoGMX 安装器需要 Python 3.10 或更高版本；当前解释器为 {version}。Windows 用户可直接双击 AutoGMX.bat 创建私有 Python 环境。")

from config.version_policy import MIN_GROMACS_YEAR
from installer.analysis_environment import ensure_analysis_environment
from installer.common import AnalysisEnvironmentCancelled, InstallerError, run_command, validate_private_directory
from installer.compatibility import generate_compatibility_report
from installer.conda_cleanup import (
    remove_selected_conda_environment,
    write_conda_environment_candidates,
)
from installer.environment_manager import EnvironmentManager, bundled_micromamba_asset
from installer.environment_cleanup import remove_old_private_environment
from installer.gromacs_cleanup import remove_owned_gromacs
from installer.installation_scanner import save_scan_report, scan_installations, verify_gromacs
from installer.install_progress import InstallProgress, read_install_progress
from installer.manifest import load_manifest
from installer.models import CheckResult, InstallPlan
from installer.offline import prepare_offline_bundle, verify_offline_bundle
from installer.planner import plan_install
from installer.python_compatibility import (
    discover_python_interpreters, inspect_python_interpreter, run_python_isolation_test,
    select_python_interpreter,
)
from installer.source_builder import SourceBuilder
from installer.system_detector import detect_system, save_profile
from installer.verification import check_gromacs, probe_gromacs_runtime, write_install_record
from installer.wsl_ligand_installer import ensure_wsl_ligand_environment
from installer.windows_msvc import (
    BUILD_TOOLS_BOOTSTRAPPER_URL, VC_WORKLOAD,
    install_msvc_build_tools, winget_build_tools_command,
)
from installer.wsl_support import (
    format_distribution_names, manual_windows_to_wsl_path, select_usable_wsl_distribution,
)

ROOT = Path(os.environ.get("AUTOGMX_APP_ROOT", Path(__file__).resolve().parent)).expanduser().resolve()
DEFAULT_PREFIX = ROOT / "runtime"
LOG = logging.getLogger("autogmx.installer")


def resolve_gromacs_prefix(
    value: str | None,
    *,
    runtime_prefix: Path | None = None,
    source_root: Path | None = None,
) -> Path | None:
    """Resolve a selected GROMACS directory and reject conflicting scopes."""
    if not value or not value.strip():
        return None
    target = validate_private_directory(value, "GROMACS 安装目录")
    allowed_runtime_child = False
    if runtime_prefix is not None:
        runtime = Path(runtime_prefix).expanduser().resolve()
        if target == runtime or target in runtime.parents:
            raise InstallerError(
                f"GROMACS 安装目录不能等于或包含 AutoGMX 运行环境：{target}"
            )
        if runtime in target.parents:
            relative = target.relative_to(runtime)
            reserved = {
                "bin", "cache", "envs", "install", "logs", "mamba-root",
                "pkgs", "self-test",
            }
            if relative.parts and relative.parts[0].lower() in reserved:
                raise InstallerError(
                    "GROMACS 安装目录与 AutoGMX 私有 Python/缓存/日志目录冲突："
                    f"{target}"
                )
            allowed_runtime_child = True
    source = Path(source_root or ROOT).expanduser().resolve()
    if not allowed_runtime_child and (
        target == source
        or target in source.parents
        or source in target.parents
    ):
        raise InstallerError(
            f"GROMACS 安装目录不能与 AutoGMX 源码目录重叠：{target} 与 {source}"
        )
    return target


def configure_logging(prefix: Path, verbose: bool = False) -> Path:
    log_path = prefix / "install" / "install.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_path, encoding="utf-8")],
        force=True,
    )
    return log_path


def _print_json(value: Any, *, ascii_only: bool = False) -> None:
    # Windows PowerShell 5.1 may decode native UTF-8 stdout with the active
    # Chinese OEM code page. A multibyte tail can then consume the following
    # ASCII quote and turn valid JSON into "expected ','". Machine consumers
    # opt into ASCII-only \u escapes; reports and the graphical UI stay UTF-8.
    ascii_only = ascii_only or os.environ.get("AUTOGMX_ASCII_JSON", "").strip() == "1"
    rendered = json.dumps(value, indent=2, ensure_ascii=ascii_only)
    try:
        print(rendered)
    except UnicodeEncodeError:
        # Direct invocation from legacy Chinese Windows consoles may still use
        # GBK even though external tools emitted UTF-8 replacement characters.
        # The UTF-8 report files remain authoritative; escaped console JSON is
        # preferable to aborting after a successful read-only scan.
        print(json.dumps(value, indent=2, ensure_ascii=True))


def apply_existing_gromacs(profile, selected: str | None):
    """Apply a user-selected, independently verified GROMACS executable."""
    if not selected:
        return profile
    candidate = verify_gromacs(Path(selected))
    if not candidate.valid:
        raise InstallerError(f"所选 GROMACS 无法执行 gmx --version：{candidate.path}\n{candidate.detail}")
    if not candidate.supported:
        raise InstallerError(
            f"所选 GROMACS 版本不受支持（{candidate.version or '未知'}）；需要 {MIN_GROMACS_YEAR} 或更高版本。"
        )
    profile.gromacs_version = candidate.version
    profile.gromacs_command = candidate.path
    profile.tools["gmx_selected"] = candidate.path
    known = {str(item.get("path", "")).lower() for item in profile.installed_candidates}
    if candidate.path.lower() not in known:
        profile.installed_candidates.insert(0, candidate.to_dict())
    return profile


def _confirm(plan: InstallPlan, yes: bool) -> None:
    _print_json(plan.to_dict())
    if plan.requires_admin:
        print("注意：此方案包含需要管理员权限的系统命令，安装器不会静默提权。")
    if yes:
        return
    if not sys.stdin.isatty() or input("执行以上安装计划？[y/N] ").strip().lower() not in {"y", "yes"}:
        raise InstallerError("用户取消；未执行安装计划。")


def _include_ligand_environment_in_plan(profile, plan: InstallPlan, enabled: bool) -> InstallPlan:
    """Describe the native-Windows plus WSL ligand hybrid route in one plan."""
    native_windows = profile.os_name.lower() == "windows" and not profile.is_wsl
    if not enabled or not native_windows or plan.mode == "wsl":
        return plan
    note = "同时安装并验证 WSL2 Miniforge、AmberTools、ACPYPE 与 Open Babel 配体环境。"
    if note not in plan.warnings:
        plan.warnings.append(note)
    if not profile.tools.get("wsl_distribution"):
        plan.requires_admin = True
        plan.requires_reboot = True
        command = ["wsl", "--install", "-d", "Ubuntu", "--no-launch"]
        if command not in plan.commands:
            plan.commands.append(command)
    return plan


def _include_windows_build_tools_in_plan(
    profile, plan: InstallPlan, enabled: bool,
) -> InstallPlan:
    """Expose the native compiler prerequisite before any long source download."""
    native_windows_source = (
        profile.os_name.lower() == "windows" and not profile.is_wsl and plan.mode == "source"
    )
    if not native_windows_source:
        return plan
    if profile.tools.get("msvc"):
        plan.warnings.append(
            f"已检测到 VS 2022 C++ Build Tools：{profile.tools['msvc']}；"
            "CMake 将使用 Visual Studio 17 2022 x64 生成器。"
        )
        return plan
    if not enabled:
        plan.warnings.append(
            "未检测到 VS 2022 C++ Build Tools；开始安装前必须勾选自动安装，"
            "或手动添加 Desktop development with C++。"
        )
        return plan
    plan.requires_admin = True
    winget = profile.tools.get("winget")
    command = (
        winget_build_tools_command(str(winget))
        if winget else
        ["AutoGMX-Python", "download", BUILD_TOOLS_BOOTSTRAPPER_URL,
         "--verify-authenticode", "--add", VC_WORKLOAD]
    )
    if command not in plan.commands:
        plan.commands.insert(0, command)
    plan.warnings.append(
        "缺少 Windows C/C++ 工具链；有 winget 时优先使用，缺少或失败时由 Python 下载"
        "微软官方签名引导器并安装 Desktop development with C++，完成后再配置 GROMACS。"
    )
    return plan


def _python_checks(
    manager: EnvironmentManager,
    *,
    bootstrap: bool = True,
    micromamba: str | Path | None = None,
) -> list[CheckResult]:
    result = manager.run_in_environment(
        ["python", "-m", "installer.probe"], timeout=120,
        bootstrap=bootstrap, micromamba=micromamba,
    )
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
        return [CheckResult(**item) for item in data]
    except (json.JSONDecodeError, IndexError, TypeError) as exc:
        return [CheckResult("Python environment", False, (result.stderr or result.stdout or str(exc))[-1000:])]


def _gui_check(
    manager: EnvironmentManager,
    *,
    bootstrap: bool = True,
    micromamba: str | Path | None = None,
) -> CheckResult:
    """Load Qt and construct the real main window inside the target env."""
    result = manager.run_in_environment(
        ["python", "-m", "installer.gui_probe"], timeout=120,
        bootstrap=bootstrap, micromamba=micromamba,
    )
    if not result.ok:
        detail = (result.stderr or result.stdout or "GUI 自检进程没有输出")[-2400:]
        return CheckResult("AutoGMX desktop GUI", False, detail)
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
        ok = bool(data.get("ok"))
        detail = (
            f"Qt {data.get('qt_version', 'unknown')}；平台 {data.get('platform', 'unknown')}；"
            f"窗口：{data.get('window_title', 'unknown')}；插件：{data.get('plugin_path', 'unknown')}；"
            f"中文字体：{'通过' if data.get('cjk_font_ok') else '失败'}"
            f"（{data.get('cjk_font_family', 'unknown')}）"
        )
        return CheckResult("AutoGMX desktop GUI", ok, detail)
    except (json.JSONDecodeError, IndexError, TypeError, AttributeError) as exc:
        return CheckResult(
            "AutoGMX desktop GUI", False,
            (result.stderr or result.stdout or str(exc))[-2400:],
        )


def _write_runtime_config(
    prefix: Path, plan: InstallPlan, manager: EnvironmentManager | None, gmx: str | None,
    extra: dict[str, Any] | None = None,
) -> Path:
    owned_gromacs = plan.mode in {"micromamba", "source"}
    removal_scope = str(plan.gromacs_prefix or "").strip() or None
    if removal_scope and platform.system() != "Linux":
        removal_scope = str(Path(removal_scope).expanduser().resolve())
    payload = {
        "schema_version": 1, "mode": plan.mode, "project_root": str(ROOT), "prefix": str(prefix),
        "installed_system": platform.system(), "wsl_distribution": os.environ.get("AUTOGMX_WSL_DISTRIBUTION"),
        "environment_prefix": str(manager.env_prefix) if manager else None,
        "micromamba": str(manager.bootstrap_micromamba()) if manager else None,
        "gromacs_command": gmx,
        "gromacs_install_prefix": plan.gromacs_prefix,
        "gromacs_ownership": {
            "owned_by_autogmx": owned_gromacs,
            "active": bool(gmx),
            "install_mode": plan.mode,
            "removal_scope": removal_scope if owned_gromacs else None,
            "policy": (
                "removable-after-explicit-confirmation"
                if owned_gromacs else "external-or-system-protected"
            ),
        },
    }
    if extra:
        payload.update(extra)
    path = prefix / "install" / "installation.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    preserved = path.parent / "gromacs-installation.json"
    if preserved.is_file():
        preserved.unlink()
    return path


def _environment_completion(
    manager: EnvironmentManager,
) -> tuple[str, str, dict[str, Any]]:
    """Describe whether the private environment was reused, repaired, or created."""
    try:
        state = dict(manager.environment_state)
    except (AttributeError, TypeError, ValueError):
        state = {}
    action = str(
        state.get("last_action")
        or getattr(manager, "last_action", "")
        or "fresh-create"
    )
    stage_by_action = {
        "reuse": "已复用并验证现有 Python/科学计算环境",
        "repair-in-place": "已原位修复现有 Python/科学计算环境",
        "fresh-create": "已新建 Python/科学计算环境",
        "recover-non-conda-once": "已隔离残留并重建 Python/科学计算环境",
        "recover-package-cache-once": "已修复私有包缓存和 Python 环境",
    }
    stage = stage_by_action.get(
        action, "Python/科学计算环境已准备完成",
    )
    classification = str(
        state.get("initial_classification")
        or state.get("classification")
        or "unknown"
    )
    final_classification = str(state.get("classification") or "unknown")
    detail_parts = [
        f"动作：{action}",
        f"安装前状态：{classification}",
        f"完成后状态：{final_classification}",
        f"环境：{manager.env_prefix}",
    ]
    quarantine_path = state.get("quarantine_path")
    if quarantine_path:
        detail_parts.append(f"隔离残留：{quarantine_path}")
    detail = "；".join(detail_parts)
    state.setdefault("last_action", action)
    state.setdefault("environment_prefix", str(manager.env_prefix))
    return stage, detail, state


def _plan_preferred_wsl_distribution(plan: InstallPlan) -> str | None:
    """Read a non-install ``-d <name>`` hint from a generated plan."""
    for command in plan.commands:
        if "--install" in command:
            continue
        try:
            index = command.index("-d")
        except ValueError:
            continue
        if index + 1 < len(command):
            return command[index + 1]
    return None


def _path_for_wsl(wsl: str, distribution: str, path: str | Path) -> str:
    translated = run_command(
        [wsl, "-d", distribution, "--exec", "wslpath", "-a", str(path)], timeout=45,
    )
    value = translated.stdout.strip().replace("\x00", "") if translated.ok else ""
    return value if value.startswith("/") else manual_windows_to_wsl_path(path)


def _write_wsl_install_state(
    prefix: Path, status: str, detail: str, distribution: str | None = None,
) -> Path:
    path = prefix / "install" / "wsl-installation-state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "status": status,
        "detail": detail,
        "distribution": distribution,
        "checked_utc": datetime.now(timezone.utc).isoformat(),
    }
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)
    return path


def _wsl_install(plan: InstallPlan, args: argparse.Namespace) -> int:
    prefix = Path(args.prefix).expanduser().resolve()
    wsl = shutil.which("wsl") or shutil.which("wsl.exe")
    if not wsl:
        _write_wsl_install_state(prefix, "FAIL", "找不到 wsl.exe；无法继续完整 WSL 安装。")
        raise InstallerError("找不到 wsl.exe；请先启用 WSL2，或选择 Docker 模式。")

    preferred = (
        os.environ.get("AUTOGMX_WSL_DISTRIBUTION")
        or _plan_preferred_wsl_distribution(plan)
    )
    selection, diagnostics, installed = select_usable_wsl_distribution(
        wsl, ROOT, preferred=preferred,
    )

    if selection is None:
        if installed:
            wsl1 = [item.name for item in installed if item.version == 1]
            if wsl1 and len(wsl1) == len(installed):
                commands = "；".join("wsl --set-version {} 2".format(name) for name in wsl1)
                _write_wsl_install_state(prefix, "FAIL", f"检测到的发行版均为 WSL1：{commands}")
                raise InstallerError(
                    "检测到 Linux 发行版，但均为 WSL1：{}。请转换为 WSL2：{}".format(
                        format_distribution_names(installed), commands,
                    )
                )
            detail = "；".join(diagnostics[-5:]) if diagnostics else "发行版无法启动或缺少 bash/python3"
            _write_wsl_install_state(prefix, "NEEDS_INITIALIZATION", detail)
            raise InstallerError(
                "检测到 WSL 发行版（{}），但没有可用于 AutoGMX 的发行版。"
                "支持 Ubuntu 22.04、24.04 及后续版本，也支持具备 bash/python3 的其他 WSL2 发行版。"
                "诊断：{}".format(format_distribution_names(installed), detail)
            )

        if not args.allow_admin:
            _write_wsl_install_state(prefix, "MISSING", "尚未安装 Linux 发行版；需要管理员授权。")
            raise InstallerError(
                "WSL 可执行但尚未安装 Linux 发行版。请以管理员身份运行 "
                "`wsl --install -d Ubuntu`（Ubuntu 通用名称会安装当前受支持版本），"
                "重启并完成首次用户名设置后再运行；或重新执行安装命令并添加 --allow-admin。"
            )
        install_distribution = os.environ.get("AUTOGMX_WSL_INSTALL_DISTRIBUTION", "Ubuntu").strip() or "Ubuntu"
        _write_wsl_install_state(prefix, "IN_PROGRESS", "正在请求安装 WSL2 Linux 发行版。", install_distribution)
        run_command([wsl, "--install", "-d", install_distribution, "--no-launch"], timeout=1800, check=True)
        _write_wsl_install_state(
            prefix, "PENDING_REBOOT",
            "WSL2 安装已请求；重启 Windows 后再次点击 AutoGMX.bat 将继续。",
            install_distribution,
        )
        print(
            "WSL2/{} 已请求安装。请按系统提示重启，首次启动该发行版完成用户名设置，然后重新运行安装器。"
            .format(install_distribution)
        )
        return 0

    distribution = selection.distribution
    linux_root = selection.linux_root
    LOG.info(
        "选择 WSL 发行版：%s%s", distribution,
        " (WSL{})".format(selection.version) if selection.version else "",
    )
    command = (
        f"cd {shlex.quote(linux_root)} && "
        f"AUTOGMX_WSL_DISTRIBUTION={shlex.quote(distribution)} python3 install.py install --mode auto --yes"
    )
    default_prefix = str(DEFAULT_PREFIX.resolve())
    if str(Path(args.prefix).expanduser().resolve()) != default_prefix:
        linux_prefix = _path_for_wsl(wsl, distribution, Path(args.prefix).expanduser().resolve())
        command += f" --prefix {shlex.quote(linux_prefix)}"
    if args.offline:
        offline_path = _path_for_wsl(wsl, distribution, args.offline)
        command += f" --offline {shlex.quote(offline_path)}"
    if getattr(args, "gromacs_prefix", None):
        linux_gromacs_prefix = _path_for_wsl(wsl, distribution, args.gromacs_prefix)
        command += f" --gromacs-prefix {shlex.quote(linux_gromacs_prefix)}"
    command += " --gromacs-acceleration " + shlex.quote(
        str(getattr(args, "gromacs_acceleration", "auto") or "auto")
    )
    command += " --gromacs-version " + shlex.quote(
        str(getattr(args, "gromacs_version", "auto") or "auto")
    )
    if args.run_smoke_test:
        command += " --run-smoke-test"
    if getattr(args, "configure_path", False):
        command += " --configure-path"
    if getattr(args, "no_shortcuts", False):
        command += " --no-shortcuts"
    _write_wsl_install_state(prefix, "IN_PROGRESS", "正在 WSL2 中创建完整 AutoGMX 科学环境。", distribution)
    try:
        result = run_command(
            [wsl, "-d", distribution, "--exec", "bash", "-lc", command], timeout=7200, check=True,
        )
    except (InstallerError, OSError) as exc:
        _write_wsl_install_state(prefix, "FAIL", str(exc)[-2000:], distribution)
        raise
    # The inner installer configures Linux PATH.  Windows still needs a small
    # proxy because a Linux executable can never be discovered by PowerShell's
    # PATH search directly.
    if os.name == "nt":
        try:
            runtime_path = prefix / "install" / "installation.json"
            runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
            linux_gmx = str(runtime.get("gromacs_command") or "")
            if not linux_gmx:
                raise InstallerError("WSL 安装记录没有 gromacs_command，无法创建 Windows gmx 命令。")
            from installer.windows_gmx_proxy import install_windows_gmx_proxy
            proxy = install_windows_gmx_proxy(
                prefix, distribution, linux_gmx,
                configure_path=bool(getattr(args, "configure_path", False)),
            )
            runtime["windows_gmx_proxy"] = proxy
            runtime_path.write_text(json.dumps(runtime, indent=2, ensure_ascii=False), encoding="utf-8")
            if proxy.get("user_path", {}).get("applied"):
                LOG.info("Windows gmx 命令已配置：%s", proxy.get("command"))
            else:
                LOG.warning("Windows gmx 代理已创建但用户 PATH 未更新：%s", proxy.get("user_path"))
        except (InstallerError, OSError, ValueError, json.JSONDecodeError) as exc:
            LOG.warning("无法创建 Windows gmx 命令代理；AutoGMX GUI 仍可使用：%s", exc)
    _write_wsl_install_state(prefix, "PASS", "完整 WSL2 AutoGMX 环境已安装并验证。", distribution)
    return result.returncode


def _smoke_test(manager: EnvironmentManager, prefix: Path, gmx: str) -> CheckResult:
    config = (ROOT / "examples" / "minimal.yaml").read_text(encoding="utf-8")
    test_root = prefix / "self-test"
    test_root.mkdir(parents=True, exist_ok=True)
    test_dir = Path(tempfile.mkdtemp(prefix="run-", dir=test_root))
    output = test_dir / "project"
    config = config.replace("input_structure: two_peptide_complex.pdb", f"input_structure: {(ROOT / 'examples' / 'two_peptide_complex.pdb').as_posix()}")
    config = config.replace("output_directory: demo_project", f"output_directory: {output.as_posix()}")
    config = config.replace("hardware:\n", f"hardware:\n  gmx_executable: {Path(gmx).as_posix()}\n", 1)
    config_path = test_dir / "smoke-test.yaml"
    config_path.write_text(config, encoding="utf-8")
    result = manager.run_in_environment(
        ["python", str(ROOT / "md_workflow.py"), "resume", "--config", str(config_path), "--skip-free-energy"],
        timeout=7200,
    )
    return CheckResult("10 ps minimal MD", result.ok, "最小双肽体系完成" if result.ok else (result.stderr or result.stdout)[-1500:])


def _app_version() -> str:
    try:
        from app import __version__
        return str(__version__)
    except Exception:  # noqa: BLE001
        return "0.5.90"


def _create_desktop_integration(prefix: Path, plan: InstallPlan, manager: EnvironmentManager | None,
                                *, enabled: bool) -> dict[str, Any]:
    """Create a clickable launcher, Desktop/Start-Menu shortcut, error log and uninstaller."""
    from installer import shortcuts
    error_log = prefix / "logs" / "autogmx.log"
    error_log.parent.mkdir(parents=True, exist_ok=True)
    outcome: dict[str, Any] = {"enabled": enabled, "error_log": str(error_log)}
    if not enabled or plan.mode == "docker" or manager is None:
        outcome["skipped"] = "docker/命令行模式或未创建私有环境，跳过桌面集成"
        return outcome
    if os.name == "nt":
        env_python = manager.env_prefix / "pythonw.exe"
        if not env_python.exists():
            env_python = manager.env_prefix / "python.exe"
        env_python_console = manager.env_prefix / "python.exe"
    else:
        env_python = manager.env_prefix / "bin" / "python"
        env_python_console = env_python
    launch_argv = [str(env_python), str(ROOT / "launcher.py"), "gui"]
    try:
        scripts = shortcuts.write_launcher_scripts(prefix, launch_argv, ROOT, error_log)
        outcome["launcher"] = scripts
        if os.name == "nt":
            outcome["shortcuts"] = shortcuts.create_windows_shortcuts(Path(scripts["vbs"]))
            uninstall_cmd = prefix / "Uninstall-AutoGMX.cmd"
            uninstall_cmd.write_text(
                shortcuts.windows_uninstall_cmd_content(str(env_python_console), str(ROOT), str(prefix)),
                encoding="utf-8",
            )
            outcome["uninstall_cmd"] = str(uninstall_cmd)
            outcome["uninstall_registered"] = shortcuts.register_windows_uninstall(
                prefix, _app_version(), f'cmd /c "{uninstall_cmd}"',
            )
        else:
            outcome["desktop_entry"] = shortcuts.create_linux_desktop_entry(Path(scripts["sh"]))
            outcome["uninstall_cmd"] = f'"{env_python_console}" "{ROOT / "uninstall.py"}" --prefix "{prefix}"'
    except Exception as exc:  # noqa: BLE001 - never fail the install over shortcuts
        outcome["error"] = str(exc)
    return outcome


def _desktop_summary(outcome: dict[str, Any]) -> str:
    if outcome.get("skipped"):
        return str(outcome["skipped"]) + f"；错误日志：{outcome.get('error_log')}"
    parts = [f"错误日志：{outcome.get('error_log')}"]
    shortcuts_made = outcome.get("shortcuts") or ([outcome["desktop_entry"]] if outcome.get("desktop_entry") else [])
    parts.append(f"快捷方式：{len(shortcuts_made) if shortcuts_made else 0} 个")
    if outcome.get("uninstall_cmd"):
        parts.append("卸载入口已创建" + ("（含 Add/Remove Programs）" if outcome.get("uninstall_registered") else ""))
    if outcome.get("error"):
        parts.append(f"部分失败：{outcome['error']}")
    return "；".join(parts)


def command_install(args: argparse.Namespace, progress: InstallProgress | None = None) -> int:
    prefix = validate_private_directory(args.prefix, "AutoGMX 运行环境目录")
    progress = progress or InstallProgress(prefix)
    progress.update(2, "初始化安装任务", f"运行环境目录：{prefix}")
    configure_logging(prefix, args.verbose)
    # Preserve the reference package's restart/resume contract, but keep the
    # state inside the selected runtime (not a shared machine-global file).
    # Environment checkpoints are informational: create_environment() still
    # performs a real health probe before it decides to reuse anything.
    from installer.install_state import InstallState, clear_state, load_state, save_state
    state_path = prefix / "install" / "installer-state.json"
    state = load_state(state_path) or InstallState(stage="running")
    state.stage = "running"
    save_state(state, state_path)

    def _checkpoint(component: str) -> None:
        state.mark_completed(component)
        try:
            save_state(state, state_path)
        except OSError:
            LOG.debug("无法写入安装续做记录", exc_info=True)

    def _finish_resume_state(success: bool) -> None:
        state.stage = "completed" if success else "failed"
        try:
            if success:
                clear_state(state_path)
            else:
                save_state(state, state_path)
        except OSError:
            LOG.debug("无法更新安装续做记录", exc_info=True)

    offline = Path(args.offline).expanduser().resolve() if args.offline else None
    if offline:
        progress.update(5, "校验离线安装包")
        failures = verify_offline_bundle(offline)
        if failures:
            raise InstallerError("离线包完整性校验失败：\n" + "\n".join(failures))
    progress.update(10, "检测系统、硬件和已有 GROMACS")
    profile = detect_system(
        prefix, network=not bool(offline), proxy=args.proxy,
        full_scan=args.full_scan,
        scan_roots=[Path(item).expanduser().resolve() for item in args.scan_root] if args.scan_root else None,
    )
    profile = apply_existing_gromacs(profile, args.existing_gmx)
    save_profile(profile, prefix / "install" / "system-profile.json")
    progress.update(
        18, "系统检测完成",
        f"GROMACS：{profile.gromacs_version or '未发现可复用版本'}",
    )
    compatibility, compatibility_paths = generate_compatibility_report(
        prefix, profile=profile, user_python=getattr(args, "python_path", None),
        gromacs=profile.gromacs_command,
    )
    LOG.info("兼容性报告：%s", ", ".join(str(path) for path in compatibility_paths))
    if profile.gromacs_command and not compatibility["gromacs"].get("supported", False):
        raise InstallerError(
            f"检测到的 GROMACS 未通过 {MIN_GROMACS_YEAR}+ 版本与所需子命令能力测试；"
            f"详见 {compatibility_paths[0]}"
        )
    gromacs_prefix = resolve_gromacs_prefix(
        getattr(args, "gromacs_prefix", None), runtime_prefix=prefix,
    )
    plan = plan_install(
        profile, prefix, args.mode, gromacs_prefix,
        acceleration=getattr(args, "gromacs_acceleration", "auto"),
        gromacs_version=getattr(args, "gromacs_version", "auto"),
    )
    plan = _include_ligand_environment_in_plan(
        profile, plan, bool(getattr(args, "with_ligand_environment", False)),
    )
    plan = _include_windows_build_tools_in_plan(
        profile, plan, bool(getattr(args, "install_build_tools", False)),
    )
    progress.update(
        23, "安装方案已确定",
        f"模式：{plan.mode}；版本：{plan.gromacs_version_request}；"
        f"GROMACS：{plan.gromacs_acceleration.upper()}；{plan.acceleration_reason}",
    )
    _confirm(plan, args.yes)
    if plan.mode == "existing" and not plan.gromacs_command:
        raise InstallerError(plan.reason + ("；" + "；".join(plan.warnings) if plan.warnings else ""))
    if plan.mode == "wsl":
        # Re-check installed distributions at execution time.  A usable Ubuntu
        # 24.04/future distro may exist even when the earlier plan could not
        # identify it; only actual WSL installation requires --allow-admin.
        progress.update(30, "在 WSL2 中安装 GROMACS 与科学环境")
        result = _wsl_install(plan, args)
        progress.update(98, "WSL2 安装与检查完成")
        if result == 0:
            # The inner Linux installer writes its pointer inside WSL. Also
            # persist the selected Windows runtime so the next AutoGMX.bat
            # finds custom install locations without reinstalling.
            try:
                from installer.runtime_pointer import save_pointer
                save_pointer(prefix, ROOT, _app_version())
            except Exception:  # noqa: BLE001 - convenience only
                LOG.debug("无法写入 Windows 运行环境位置记录", exc_info=True)
        _finish_resume_state(result == 0)
        return result
    if plan.requires_admin and not args.allow_admin:
        if plan.mode == "existing" and bool(getattr(args, "with_ligand_environment", False)):
            raise InstallerError(
                "已有 GROMACS 可以直接复用；失败仅来自可选的 WSL2 自动配体环境。"
                "返回安装界面取消勾选“安装 WSL2 自动配体环境”即可完成无需管理员权限、"
                "无需重启的核心安装；如确实需要 ACPYPE/AmberTools，再明确允许管理员操作，"
                "或安装完成后从“环境管理”单独添加。"
            )
        raise InstallerError(
            "该方案需要管理员权限；请在可视安装器中明确勾选“允许管理员操作”，"
            "或返回选择不需要系统修改的兼容路线。"
        )
    native_windows_source = (
        profile.os_name.lower() == "windows" and not profile.is_wsl and plan.mode == "source"
    )
    if native_windows_source and not profile.tools.get("msvc"):
        if not bool(getattr(args, "install_build_tools", False)):
            raise InstallerError(
                "Windows 本机源码构建缺少 VS 2022 C++ Build Tools。"
                "请返回安装界面勾选“缺少时自动安装 VS 2022 C++ Build Tools”，"
                "并允许管理员操作；该检查现在发生在 GROMACS 下载和配置之前。"
            )
        progress.update(
            26, "安装 Windows C/C++ 构建工具",
            "优先使用 winget；不可用时由 Python 下载并验证微软签名引导器。此组件较大，请勿关闭安装窗口。",
        )
        installation = install_msvc_build_tools(
            cache_dir=prefix / "downloads", proxy=getattr(args, "proxy", None),
        )
        profile.tools["msvc"] = str(installation.root)
        save_profile(profile, prefix / "install" / "system-profile.json")
        progress.update(29, "Windows C/C++ 构建工具已验证", str(installation.root))
    if plan.mode == "docker":
        if not profile.tools.get("docker"):
            raise InstallerError("未检测到 Docker。请先安装 Docker Engine/Desktop，或改用其他模式。")
        progress.update(30, "构建包含 GROMACS 的 Docker 镜像")
        run_command(["docker", "compose", "build"], cwd=ROOT, timeout=7200, check=True)
        progress.update(75, "检查容器内 GROMACS")
        run_command(["docker", "compose", "run", "--rm", "--entrypoint", "gmx", "autogmx", "--version"], cwd=ROOT, timeout=120, check=True)
        checks = [CheckResult("Docker image", True, "镜像构建完成且容器内 gmx --version 成功")]
        progress.check(checks[0].name, checks[0].ok, checks[0].detail)
        _write_runtime_config(prefix, plan, None, "docker compose run --rm autogmx")
        write_install_record(prefix / "install", profile, plan, checks)
        progress.update(98, "写入 Docker 安装与检查报告")
        _finish_resume_state(True)
        return 0

    environment_override = gromacs_prefix if plan.mode == "micromamba" else None
    manager = EnvironmentManager(
        prefix, ROOT, proxy=args.proxy, offline=offline, env_prefix=environment_override,
    )
    gmx: str | None
    progress.update(30, "创建或修复 AutoGMX 私有科学环境", f"模式：{plan.mode}")
    if plan.mode == "micromamba":
        try:
            manager.create_environment(
                include_gromacs=True,
                gromacs_acceleration=plan.gromacs_acceleration,
                gromacs_version=plan.gromacs_version_request,
            )
        except InstallerError as cuda_error:
            if (
                str(getattr(args, "gromacs_acceleration", "auto")).lower() != "auto"
                or plan.gromacs_acceleration != "cuda"
            ):
                raise
            progress.update(
                42, "CUDA 环境不可用，自动回退 CPU",
                "CUDA 软件包解析/创建失败；正在清理 AutoGMX 私有环境并安装 CPU 构建。",
            )
            manager.reset_environment_for_variant_retry()
            plan.warnings.append(f"CUDA 自动安装失败，已回退 CPU：{str(cuda_error)[-1200:]}")
            plan.gromacs_acceleration = "cpu"
            plan.acceleration_reason += " CUDA 环境创建失败，自动回退并重新创建 CPU 环境。"
            try:
                manager.create_environment(
                    include_gromacs=True, gromacs_acceleration="cpu",
                    gromacs_version=plan.gromacs_version_request,
                )
            except InstallerError as cpu_error:
                raise InstallerError(
                    "CUDA 环境创建失败，CPU 自动回退也失败。\n"
                    f"CUDA：{str(cuda_error)[-1200:]}\nCPU：{str(cpu_error)[-1200:]}"
                ) from cpu_error
        gmx_path = manager.env_prefix / ("Library/bin/gmx.exe" if os.name == "nt" else "bin/gmx")
        gmx = str(gmx_path)
    elif plan.mode == "source":
        manager.create_environment(include_gromacs=False)
        build_tool_dirs = [
            manager.env_prefix,
            manager.env_prefix / "Scripts",
            manager.env_prefix / "Library" / "bin",
            manager.env_prefix / "bin",
        ]
        cmake_candidates = [
            manager.env_prefix / "Library" / "bin" / "cmake.exe",
            manager.env_prefix / "Scripts" / "cmake.exe",
            manager.env_prefix / "bin" / "cmake",
        ]
        private_cmake = next((path for path in cmake_candidates if path.is_file()), None)
        build_env = {
            "PATH": os.pathsep.join(
                [str(path) for path in build_tool_dirs if path.is_dir()]
                + [os.environ.get("PATH", "")]
            ),
        }
        source_install_prefix = (
            Path(plan.gromacs_prefix).expanduser().resolve()
            if plan.gromacs_prefix else gromacs_prefix
        )
        gmx = str(SourceBuilder(
            prefix, profile, proxy=args.proxy, offline=offline, install_prefix=source_install_prefix,
            acceleration=plan.gromacs_acceleration,
            gromacs_version=plan.gromacs_version_request,
            cmake_executable=private_cmake,
            build_env=build_env,
        ).build())
    elif plan.mode == "system":
        if not plan.commands:
            raise InstallerError("当前平台没有受支持的系统包安装命令。")
        for command in plan.commands:
            run_command(command, timeout=3600, check=True, interactive=plan.requires_admin)
        refreshed = detect_system(prefix, network=False)
        gmx = refreshed.gromacs_command
        manager.create_environment(include_gromacs=False)
    else:
        gmx = plan.gromacs_command
        manager.create_environment(include_gromacs=False)
    environment_stage, environment_detail, python_environment_state = (
        _environment_completion(manager)
    )
    progress.update(58, environment_stage, environment_detail)
    environment_check = CheckResult(
        "AutoGMX 私有 Python 环境",
        True,
        environment_detail,
    )
    progress.check(
        environment_check.name,
        environment_check.ok,
        environment_check.detail,
    )
    _checkpoint(f"environment:{plan.mode}")
    if not gmx:
        raise InstallerError("安装结束后未找到 GROMACS 命令。")
    progress.update(64, "检查 GROMACS 版本与 mdrun 命令", str(gmx))
    expected_acceleration = (
        plan.gromacs_acceleration if plan.mode in {"micromamba", "source"} else None
    )
    gromacs_checks = check_gromacs(
        gmx, expected_acceleration=expected_acceleration,
        expected_version=plan.gromacs_version_request,
    )
    for item in gromacs_checks:
        progress.check(item.name, item.ok, item.detail)
    progress.update(
        68, "自动下载并检查分析环境",
        "检查绘图、统计、报告、轨迹读取库及 GROMACS 分析子命令；缺失包会安装到 AutoGMX 私有环境。",
    )
    analysis_environment, analysis_checks = ensure_analysis_environment(
        manager, gmx, repair=True,
    )
    for item in analysis_checks:
        progress.check(item.name, item.ok, item.detail)
    progress.update(74, "检查 Python 科学依赖与桌面界面")
    python_gui_checks = _python_checks(manager) + [_gui_check(manager)]
    for item in python_gui_checks:
        progress.check(item.name, item.ok, item.detail)
    checks = [environment_check] + python_gui_checks + gromacs_checks + analysis_checks
    ligand_environment: dict[str, Any] | None = None
    native_windows = platform.system() == "Windows" and not profile.is_wsl
    if (
        bool(getattr(args, "with_ligand_environment", False))
        and native_windows
        and plan.mode != "wsl"
    ):
        progress.update(80, "检查或安装 WSL2 配体参数化环境")
        try:
            ligand_result = ensure_wsl_ligand_environment(
                prefix,
                ROOT,
                proxy=args.proxy,
                force=bool(getattr(args, "force_ligand_environment", False)),
                allow_wsl_install=bool(args.allow_admin),
                preferred=profile.tools.get("wsl_distribution"),
            )
            ligand_environment = ligand_result.to_dict()
            if ligand_result.ok:
                _checkpoint("ligand_environment")
            checks.append(CheckResult(
                "WSL 配体参数化环境",
                ligand_result.ok,
                f"{ligand_result.status}：{ligand_result.detail}",
            ))
        except InstallerError as exc:
            record = prefix / "install" / "wsl-ligand-environment.json"
            try:
                ligand_environment = json.loads(record.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                ligand_environment = {"status": "FAIL", "detail": str(exc), "record_path": str(record)}
            checks.append(CheckResult("WSL 配体参数化环境", False, str(exc)[-2000:]))
        progress.check(checks[-1].name, checks[-1].ok, checks[-1].detail)
    if args.run_smoke_test:
        progress.update(88, "运行 10 ps GROMACS 冒烟测试")
        checks.append(_smoke_test(manager, prefix, gmx))
        progress.check(checks[-1].name, checks[-1].ok, checks[-1].detail)
    # Post-install PATH: always write activation scripts; --configure-path also
    # updates the user's shell profile (Linux/WSL) or user PATH (Windows).
    from installer.path_configurator import configure_path, summarize
    path_bin_dirs: list[str] = []
    if manager is not None:
        path_bin_dirs.append(str(manager.env_prefix / ("Library/bin" if os.name == "nt" else "bin")))
    path_bin_dirs.append(str(Path(gmx).parent))
    progress.update(92, "配置启动路径和桌面入口")
    path_outcome = configure_path(
        prefix / "install", path_bin_dirs, apply_profile=getattr(args, "configure_path", False),
    )
    checks.append(CheckResult("PATH 配置", True, summarize(path_outcome), required=False))
    progress.check(checks[-1].name, checks[-1].ok, checks[-1].detail)
    desktop_outcome = _create_desktop_integration(
        prefix, plan, manager, enabled=not getattr(args, "no_shortcuts", False),
    )
    checks.append(CheckResult("桌面快捷方式与卸载项", True, _desktop_summary(desktop_outcome), required=False))
    progress.check(checks[-1].name, checks[-1].ok, checks[-1].detail)
    gromacs_runtime = probe_gromacs_runtime(gmx)
    _write_runtime_config(prefix, plan, manager, gmx, extra={
        "gromacs_version": gromacs_runtime.get("version"),
        "gromacs_version_request": plan.gromacs_version_request,
        "gromacs_acceleration": gromacs_runtime.get("acceleration"),
        "gromacs_version_output": gromacs_runtime.get("raw_version_output"),
        "hardware_selection": {
            "gpu_vendor": profile.gpu_vendor,
            "gpu_model": profile.gpu_model,
            "gpu_memory_mib": profile.gpu_memory_mib,
            "cuda_version": profile.cuda_version,
            "requested": getattr(args, "gromacs_acceleration", "auto"),
            "selected": plan.gromacs_acceleration,
            "reason": plan.acceleration_reason,
            "requested_gromacs_version": plan.gromacs_version_request,
            "installed_gromacs_version": gromacs_runtime.get("version"),
        },
        "path_configuration": path_outcome,
        "desktop_integration": desktop_outcome,
        "wsl_ligand_environment_requested": bool(getattr(args, "with_ligand_environment", False)),
        "wsl_ligand_environment": ligand_environment,
        "analysis_environment": {
            "core_ready": analysis_environment.get("core_ready"),
            "record_path": analysis_environment.get("record_path"),
        },
        "python_environment": python_environment_state,
    })
    # Record this runtime in a stable per-user pointer so a later launch (even from
    # a re-extracted source folder) reuses it instead of reinstalling.
    required_success = all(item.ok for item in checks if item.required)
    if required_success:
        try:
            from installer.runtime_pointer import save_pointer
            try:
                from version import __version__ as _v
            except Exception:  # noqa: BLE001
                _v = ""
            save_pointer(prefix, ROOT, _v)
        except Exception:  # noqa: BLE001 - pointer is a convenience, never fatal
            pass
    progress.update(98, "写入安装记录和完整自检报告")
    reports = write_install_record(prefix / "install", profile, plan, checks, plan.commands)
    _finish_resume_state(required_success)
    print("安装与自检完成：")
    for report in reports:
        print(report)
    return 0 if required_success else 2


def command_verify(args: argparse.Namespace) -> int:
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    config_path = prefix / "install" / "installation.json"
    if not config_path.is_file():
        raise InstallerError(f"没有安装记录：{config_path}")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if os.name == "nt" and config.get("installed_system") == "Linux":
        wsl = shutil.which("wsl") or shutil.which("wsl.exe")
        if not wsl:
            raise InstallerError("安装记录位于 WSL，但 Windows 当前找不到 wsl.exe。")
        selection, diagnostics, installed = select_usable_wsl_distribution(
            wsl, ROOT, preferred=str(config.get("wsl_distribution") or "") or None,
        )
        if selection is None:
            raise InstallerError(
                "没有可用于检查已有环境的 WSL2 发行版。已检测："
                f"{format_distribution_names(installed)}；诊断：{'；'.join(diagnostics[-5:])}"
            )
        linux_prefix = str(config.get("prefix") or "").strip()
        if not linux_prefix.startswith("/"):
            linux_prefix = _path_for_wsl(wsl, selection.distribution, prefix)
        command = (
            f"cd {shlex.quote(selection.linux_root)} && "
            f"python3 install.py verify --prefix {shlex.quote(linux_prefix)}"
        )
        result = run_command(
            [wsl, "-d", selection.distribution, "--exec", "bash", "-lc", command],
            timeout=1200,
        )
        if result.stdout:
            print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
        if result.stderr:
            print(result.stderr, file=sys.stderr, end="" if result.stderr.endswith("\n") else "\n")
        if result.ok:
            try:
                from installer.windows_gmx_proxy import install_windows_gmx_proxy
                proxy = install_windows_gmx_proxy(
                    prefix, selection.distribution, str(config.get("gromacs_command") or ""),
                    configure_path=True,
                )
                config["windows_gmx_proxy"] = proxy
                config_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
            except (OSError, ValueError) as exc:
                LOG.warning("已有 WSL 环境通过，但 Windows gmx 命令修复失败：%s", exc)
        return result.returncode
    profile = detect_system(prefix, network=False)
    saved_gromacs_prefix = resolve_gromacs_prefix(
        config.get("gromacs_install_prefix"), runtime_prefix=prefix,
    )
    plan = plan_install(
        profile, prefix, config.get("mode", "existing"), saved_gromacs_prefix,
        acceleration=str(config.get("gromacs_acceleration") or "auto"),
        gromacs_version=str(config.get("gromacs_version_request") or "auto"),
    )
    manager = (
        EnvironmentManager(
            prefix, ROOT,
            env_prefix=Path(config["environment_prefix"]) if config.get("environment_prefix") else None,
        )
        if config.get("environment_prefix") else None
    )
    existing_micromamba = config.get("micromamba")
    checks = (
        _python_checks(manager, bootstrap=False, micromamba=existing_micromamba)
        + [_gui_check(manager, bootstrap=False, micromamba=existing_micromamba)]
    ) if manager else []
    gmx = config.get("gromacs_command")
    if config.get("mode") == "docker":
        docker = shutil.which("docker")
        if not docker:
            checks.append(CheckResult("Docker/GROMACS", False, "安装记录为 Docker，但找不到 docker"))
        else:
            result = run_command([docker, "compose", "run", "--rm", "--entrypoint", "gmx", "autogmx", "--version"], cwd=ROOT, timeout=120)
            checks.append(CheckResult("Docker/GROMACS", result.ok and "GROMACS version" in (result.stdout + result.stderr),
                                      "容器内 gmx --version 成功" if result.ok else (result.stderr or result.stdout)[-1000:]))
    elif gmx:
        expected = str(config.get("gromacs_acceleration") or "").lower()
        checks.extend(check_gromacs(
            gmx, expected_acceleration=expected if expected in {"cpu", "cuda"} else None,
            expected_version=str(config.get("gromacs_version_request") or "auto"),
        ))
    if manager and gmx:
        _analysis, analysis_checks = ensure_analysis_environment(
            manager, gmx, repair=False, micromamba=existing_micromamba,
        )
        checks.extend(analysis_checks)
    if config.get("wsl_ligand_environment_requested"):
        record = prefix / "install" / "wsl-ligand-environment.json"
        try:
            ligand_environment = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            ligand_environment = config.get("wsl_ligand_environment") or {}
        status = str(ligand_environment.get("status") or "MISSING")
        detail = str(ligand_environment.get("detail") or f"找不到检查记录：{record}")
        checks.append(CheckResult("WSL 配体参数化环境记录", status == "PASS", f"{status}：{detail}"))
    reports = write_install_record(prefix / "install", profile, plan, checks)
    print("\n".join(str(path) for path in reports))
    return 0 if all(item.ok for item in checks if item.required) else 2


def command_install_progress(args: argparse.Namespace) -> int:
    """Print the durable installation progress/check snapshot without mutation."""
    prefix = Path(args.prefix).expanduser().resolve()
    payload = read_install_progress(prefix)
    if payload is None:
        raise InstallerError(f"尚无安装进度记录：{prefix / 'install' / 'install-progress.json'}")
    _print_json(payload)
    return 0


def command_analysis_environment(args: argparse.Namespace) -> int:
    """Check or repair the recorded private core-analysis environment."""
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    progress = InstallProgress(prefix, action="analysis-environment")
    cancel_file = getattr(args, "cancel_file", None)
    try:
        if getattr(args, "own_windows_process_tree", False):
            from installer.windows_job import bind_windows_analysis_process_tree

            try:
                bind_windows_analysis_process_tree()
            except OSError as exc:
                raise InstallerError(f"无法为分析环境任务建立 Windows 进程隔离：{exc}") from exc
        AnalysisEnvironmentCancelled.check(cancel_file)
        progress.update(3, "读取 AutoGMX 安装记录", str(prefix))
        config_path = prefix / "install" / "installation.json"
        if not config_path.is_file():
            raise InstallerError(f"没有安装记录：{config_path}")
        config = json.loads(config_path.read_text(encoding="utf-8"))
        environment_prefix = config.get("environment_prefix")
        if not environment_prefix:
            raise InstallerError("安装记录没有 Python environment_prefix，无法管理分析环境。")
        manager = EnvironmentManager(
            prefix, ROOT, proxy=getattr(args, "proxy", None),
            env_prefix=Path(str(environment_prefix)),
        )
        payload, _checks = ensure_analysis_environment(
            manager,
            config.get("gromacs_command"),
            repair=bool(getattr(args, "repair", False)),
            micromamba=config.get("micromamba"),
            progress=progress.update,
            cancel_file=cancel_file,
        )
    except AnalysisEnvironmentCancelled as exc:
        progress.cancel(str(exc))
        return exc.exit_code
    except Exception as exc:
        progress.finish(False, str(exc)[-1000:])
        raise
    progress.finish(
        bool(payload.get("core_ready")),
        "分析环境已就绪" if payload.get("core_ready") else "仍有必需组件或 GROMACS 命令未通过",
    )
    _print_json(payload)
    return 0 if payload.get("core_ready") else 2


def command_configure_gmx_command(args: argparse.Namespace) -> int:
    """Create/repair the Windows ``gmx`` proxy for an existing WSL runtime."""
    if os.name != "nt":
        raise InstallerError("configure-gmx-command 仅用于 Windows→WSL 命令转接。")
    prefix = Path(args.prefix).expanduser().resolve()
    config_path = prefix / "install" / "installation.json"
    if not config_path.is_file():
        raise InstallerError(f"没有安装记录：{config_path}")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config.get("installed_system") != "Linux":
        raise InstallerError("当前安装不是 WSL/Linux 运行时；原生 gmx.exe 应直接加入 PATH。")
    distribution = str(config.get("wsl_distribution") or "").strip()
    gmx = str(config.get("gromacs_command") or "").strip()
    if not distribution or not gmx:
        raise InstallerError("安装记录缺少 WSL 发行版或 gromacs_command。")
    from installer.windows_gmx_proxy import install_windows_gmx_proxy
    proxy = install_windows_gmx_proxy(
        prefix, distribution, gmx, configure_path=not bool(args.no_path),
    )
    config["windows_gmx_proxy"] = proxy
    config_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    _print_json(proxy, ascii_only=True)
    return 0 if proxy.get("ok") else 2


def command_install_ligand_environment(args: argparse.Namespace) -> int:
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    result = ensure_wsl_ligand_environment(
        prefix,
        ROOT,
        proxy=args.proxy,
        force=args.force,
        allow_wsl_install=args.allow_admin,
        preferred=args.distribution,
    )
    _print_json(result.to_dict())
    return 0 if result.ok else 2


def command_scan(args: argparse.Namespace) -> int:
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    roots = [Path(item).expanduser().resolve() for item in args.root] if args.root else None
    report = scan_installations(
        prefix, full=args.full, roots=roots, max_depth=args.max_depth,
        max_directories=args.max_directories, timeout_seconds=args.timeout,
    )
    output = prefix / "install" / "disk-scan-report.json"
    save_scan_report(report, output)
    _print_json(report.to_dict())
    print(f"扫描报告：{output}", file=sys.stderr)
    return 0


def command_check_resources() -> int:
    """Verify that frozen/source execution resolves persistent payload files."""
    manifest = load_manifest()
    required = [
        ROOT / "environment.yml",
        ROOT / "environment-python.yml",
        ROOT / "environment-python-win.yml",
        ROOT / "config" / "analysis_environment.json",
    ]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise InstallerError("安装包资源缺失：" + ", ".join(missing))
    micromamba = manifest.get("artifacts", {}).get("micromamba", {})
    asset_name = micromamba.get("assets", {}).get("win-64")
    expected = micromamba.get("sha256", {}).get(asset_name)
    bundled = bundled_micromamba_asset(ROOT, asset_name, expected) if asset_name else None
    if bundled is None:
        raise InstallerError("安装包缺少内置 Windows Micromamba 启动器")
    _print_json({
        "ok": True,
        "app_root": str(ROOT),
        "manifest_schema": manifest.get("schema_version"),
        "gromacs_source": manifest.get("artifacts", {}).get("gromacs_source", {}).get("version"),
        "environment_files": [str(path) for path in required],
        "bundled_micromamba": str(bundled),
        "bundled_micromamba_sha256": expected,
    })
    return 0


def command_python_scan(args: argparse.Namespace) -> int:
    """Discover and inspect Python interpreters without changing any of them."""
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    candidates = discover_python_interpreters(user_path=args.python_path)
    selected = select_python_interpreter(candidates)
    payload = {
        "read_only": True,
        "candidates": [item.to_dict() for item in candidates],
        "selected_bootstrap": selected.to_dict() if selected else None,
        "scientific_runtime": "private scientific Python",
    }
    output = prefix / "logs" / "python_scan.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    _print_json(payload)
    print(f"Python 扫描报告：{output}", file=sys.stderr)
    return 0 if selected else 2


def command_python_check(args: argparse.Namespace) -> int:
    """Run the standard-library and python -m pip probe for one interpreter."""
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    target = args.python_path or sys.executable
    result = inspect_python_interpreter(
        target, "user-selected" if args.python_path else "current interpreter",
    )
    output = prefix / "logs" / "python_compatibility.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    _print_json(result.to_dict())
    return 0 if result.valid and result.supported_bootstrap else 2


def command_python_plan(args: argparse.Namespace) -> int:
    """Explain interpreter choice and fallback without creating an environment."""
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    candidates = discover_python_interpreters(user_path=args.python_path)
    selected = select_python_interpreter(candidates)
    payload = {
        "read_only": True,
        "bootstrap_python": selected.to_dict() if selected else None,
        "private_environment": str(prefix / "envs" / "autogmx"),
        "private_python_version": "3.12",
        "dependency_definition": str(
            ROOT / ("environment-python-win.yml" if os.name == "nt" else "environment-python.yml")
        ),
        "fallback": (
            "Use bundled SHA256-pinned Micromamba; never install into or remove the system Python."
        ),
    }
    _print_json(payload)
    return 0 if selected or os.name == "nt" else 2


def command_python_test(args: argparse.Namespace) -> int:
    """Exercise one interpreter in a disposable AutoGMX-owned virtual environment."""
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    target = args.python_path or sys.executable
    result = run_python_isolation_test(target, prefix / "cache" / "python-tests")
    output = prefix / "logs" / "python_isolation_test.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    _print_json({"result": result, "report": str(output)})
    return 0 if result.get("passed") else 2


def command_python_repair(args: argparse.Namespace) -> int:
    """Repair only AutoGMX's private scientific Python environment, never user Python."""
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    if not args.yes:
        raise InstallerError(
            "python-repair 只会重建或修复 AutoGMX 私有环境，但属于写操作；确认后请增加 --yes。"
        )
    manager = EnvironmentManager(
        prefix, ROOT, proxy=args.proxy,
        offline=Path(args.offline).expanduser().resolve() if args.offline else None,
    )
    environment = manager.create_environment(include_gromacs=False)
    check = manager.run_in_environment(
        ["python", "-c", "import yaml;print('AUTOGMX_PRIVATE_PYTHON_OK')"],
        timeout=120, check=False,
    )
    payload = {
        "ok": bool(check.ok and "AUTOGMX_PRIVATE_PYTHON_OK" in check.stdout),
        "private_environment": str(environment),
        "python_version_policy": "3.12",
        "user_python_modified": False,
        "verification": check.to_dict(),
    }
    output = prefix / "logs" / "python_repair.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    _print_json({"result": payload, "report": str(output)})
    return 0 if payload["ok"] else 2


def command_compatibility_report(args: argparse.Namespace) -> int:
    """Write JSON, Markdown and plain-text compatibility reports."""
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    profile = detect_system(prefix, network=False, full_scan=args.full_scan)
    save_profile(profile, prefix / "install" / "system-profile.json")
    report, paths = generate_compatibility_report(
        prefix, profile=profile, user_python=args.python_path,
        gromacs=args.existing_gmx or profile.gromacs_command,
    )
    _print_json({"report": report, "files": [str(path) for path in paths]})
    return 0


def command_remove_old_environment(args: argparse.Namespace) -> int:
    """Remove only AutoGMX-owned Python/Micromamba state after confirmation."""
    if not bool(getattr(args, "yes", False)):
        raise InstallerError(
            "卸载旧环境会删除所选 runtime 的私有 Python、Micromamba 状态和包缓存；"
            "确认已关闭 AutoGMX 后增加 --yes。外部 GROMACS、WSL、系统 Python 和项目不会删除。"
        )
    prefix = validate_private_directory(args.prefix, "旧 AutoGMX 运行环境目录")
    report = remove_old_private_environment(
        prefix,
        ROOT,
        remove_package_cache=not bool(getattr(args, "keep_package_cache", False)),
    )
    _print_json(report)
    return 0


def command_list_conda_environments(args: argparse.Namespace) -> int:
    """List selectable Conda/Miniforge environments without changing them."""
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    rows, report = write_conda_environment_candidates(prefix, ROOT)
    _print_json({
        "environments": [item.to_dict() for item in rows],
        "report": str(report),
    })
    return 0


def command_remove_conda_environment(args: argparse.Namespace) -> int:
    """Remove one selected environment after current-state revalidation."""
    if not bool(getattr(args, "yes", False)):
        raise InstallerError(
            "必须先列出环境并选择一个 environment-id；确认删除后增加 --yes。"
        )
    prefix = Path(args.prefix).expanduser().resolve()
    configure_logging(prefix, args.verbose)
    report = remove_selected_conda_environment(
        prefix, ROOT, str(args.environment_id),
        allow_external=bool(getattr(args, "allow_external", False)),
        allow_base=bool(getattr(args, "allow_base", False)),
    )
    _print_json(report)
    return 0


def command_remove_gromacs(args: argparse.Namespace) -> int:
    """Remove only a GROMACS directory proven to be owned by AutoGMX."""
    if not bool(getattr(args, "yes", False)):
        raise InstallerError(
            "卸载 GROMACS 会删除安装记录确认由 AutoGMX 创建的完整 GROMACS 目录；"
            "确认已停止全部 gmx/mdrun 后增加 --yes。复用的外部/系统 GROMACS 永远不会删除。"
        )
    prefix = validate_private_directory(args.prefix, "AutoGMX 运行环境目录")
    report = remove_owned_gromacs(prefix, ROOT)
    _print_json(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AutoGMX 环境与 GROMACS 安装器")
    parser.add_argument("--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command")
    detect = sub.add_parser("detect", help="检测系统、硬件、工具与网络")
    detect.add_argument("--prefix", default=str(DEFAULT_PREFIX)); detect.add_argument("--proxy"); detect.add_argument("--no-network", action="store_true")
    detect.add_argument("--full-scan", action="store_true", help="同时执行有边界的全盘扫描")
    detect.add_argument("--scan-root", action="append", help="只递归扫描指定目录，可重复")
    plan = sub.add_parser("plan", help="只生成安装计划，不修改系统")
    plan.add_argument("--prefix", default=str(DEFAULT_PREFIX)); plan.add_argument("--proxy"); plan.add_argument("--mode", default="auto", choices=["auto", "existing", "micromamba", "system", "source", "docker", "wsl"])
    plan.add_argument("--existing-gmx", help="直接复用指定且验证通过的 gmx/gmx_mpi 可执行文件")
    plan.add_argument("--gromacs-prefix", help="指定新安装的 GROMACS 目录；Micromamba 模式会把包含 GROMACS 的科学环境放在此目录")
    plan.add_argument(
        "--gromacs-acceleration", default="auto", choices=["auto", "cuda", "cpu"],
        help="GROMACS 构建类型；auto 会在实际运行环境中检测 NVIDIA/CUDA，失败自动回退 CPU",
    )
    plan.add_argument(
        "--gromacs-version", default="auto",
        help="要安装的 GROMACS 版本：latest、auto、年份（如 2025）或完整版本（如 2025.4）",
    )
    plan.add_argument("--with-ligand-environment", action="store_true",
                      help="把 WSL2 AmberTools/ACPYPE/Open Babel 环境纳入完整安装计划")
    plan.add_argument(
        "--install-build-tools", action="store_true",
        help="Windows 本机源码模式缺少 MSVC 时，计划通过 winget 或 Python 官方签名下载安装 VS 2022 C++ Build Tools",
    )
    plan.add_argument("--full-scan", action="store_true"); plan.add_argument("--scan-root", action="append")
    install = sub.add_parser("install", help="执行经确认的安装计划")
    install.add_argument("--prefix", default=str(DEFAULT_PREFIX)); install.add_argument("--proxy"); install.add_argument("--offline")
    install.add_argument("--mode", default="auto", choices=["auto", "existing", "micromamba", "system", "source", "docker", "wsl"])
    install.add_argument("--existing-gmx", help="直接复用指定且验证通过的 gmx/gmx_mpi 可执行文件")
    install.add_argument("--python-path", help="只用于兼容性扫描；科学依赖仍安装到 AutoGMX 私有环境")
    install.add_argument("--gromacs-prefix", help="指定新安装的 GROMACS 目录；支持 Micromamba、源码及 WSL 模式")
    install.add_argument(
        "--gromacs-acceleration", default="auto", choices=["auto", "cuda", "cpu"],
        help="GROMACS 构建类型；auto 会在实际运行环境中检测 NVIDIA/CUDA，失败自动回退 CPU",
    )
    install.add_argument(
        "--gromacs-version", default="auto",
        help="要安装的 GROMACS 版本：latest、auto、年份（如 2025）或完整版本（如 2025.4）",
    )
    install.add_argument("--yes", action="store_true"); install.add_argument("--allow-admin", action="store_true"); install.add_argument("--run-smoke-test", action="store_true")
    install.add_argument("--with-ligand-environment", action="store_true",
                         help="在原生 Windows 安装中同时安装并验证 WSL2 配体参数化环境")
    install.add_argument(
        "--install-build-tools", action="store_true",
        help="显式允许在 Windows 本机源码模式缺少 MSVC 时通过 winget 或 Python 官方签名下载安装 VS 2022 C++ Build Tools",
    )
    install.add_argument("--force-ligand-environment", action="store_true",
                         help="忽略 24 小时成功缓存，重新检查并修复 WSL2 配体环境")
    install.add_argument("--configure-path", action="store_true",
                         help="安装后把 GROMACS 加入用户 PATH：Linux/WSL 写入 shell 配置，Windows 更新用户 PATH；默认只生成可 source 的激活脚本")
    install.add_argument("--no-shortcuts", action="store_true",
                         help="不创建桌面/开始菜单快捷方式与卸载项（默认会创建可点击启动器、错误日志和卸载入口）")
    install.add_argument("--full-scan", action="store_true", help="安装前扫描所有本地固定磁盘")
    install.add_argument("--scan-root", action="append", help="安装前扫描指定目录，可重复")
    install.add_argument(
        "--remove-old-environment", action="store_true",
        help="安装前安全卸载所选 runtime 的旧私有 Python/Micromamba 环境；保留外部 GROMACS、WSL 和项目",
    )
    verify = sub.add_parser("verify", help="重新执行安装自检")
    verify.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    progress = sub.add_parser("progress", aliases=["install-status"], help="只读查看安装百分比、阶段、耗时和检查结果")
    progress.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    analysis_environment = sub.add_parser(
        "analysis-environment",
        help="检查绘图、统计、报告、轨迹读取及 GROMACS 分析环境；可显式请求修复",
    )
    analysis_environment.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    analysis_environment.add_argument("--proxy")
    analysis_environment.add_argument("--cancel-file", type=Path,
                                      help="出现此文件时，在当前步骤安全结束后停止")
    analysis_environment.add_argument("--own-windows-process-tree", action="store_true",
                                      help=argparse.SUPPRESS)
    analysis_environment.add_argument(
        "--repair", action="store_true",
        help="联网下载缺失的核心分析包到 AutoGMX 私有环境",
    )
    gmx_command = sub.add_parser(
        "configure-gmx-command", help="为已有 WSL 安装创建/修复 Windows PowerShell gmx 命令",
    )
    gmx_command.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    gmx_command.add_argument("--no-path", action="store_true", help="只生成代理，不更新用户 PATH")
    ligand = sub.add_parser("install-ligand-environment", help="安装或修复 WSL2 配体参数化环境")
    ligand.add_argument("--prefix", default=str(DEFAULT_PREFIX)); ligand.add_argument("--proxy")
    ligand.add_argument("--distribution", help="优先使用的 WSL2 发行版名称")
    ligand.add_argument("--force", action="store_true"); ligand.add_argument("--allow-admin", action="store_true")
    offline = sub.add_parser("prepare-offline-package", help="下载并生成当前平台离线安装包")
    offline.add_argument("--output", required=True); offline.add_argument("--proxy")
    scan = sub.add_parser("scan", help="扫描磁盘中已有的 GROMACS/Conda/Micromamba")
    scan.add_argument("--prefix", default=str(DEFAULT_PREFIX)); scan.add_argument("--full", action="store_true")
    scan.add_argument("--root", action="append", help="指定扫描根目录，可重复")
    scan.add_argument("--max-depth", type=int, default=8); scan.add_argument("--max-directories", type=int, default=50_000)
    scan.add_argument("--timeout", type=int, default=120, help="最大扫描秒数")
    python_scan = sub.add_parser("python-scan", help="只读发现并验证全部 Python 解释器")
    python_scan.add_argument("--prefix", default=str(DEFAULT_PREFIX)); python_scan.add_argument("--python-path")
    python_check = sub.add_parser("python-check", help="检查指定或当前 Python 的实际能力")
    python_check.add_argument("--prefix", default=str(DEFAULT_PREFIX)); python_check.add_argument("--python-path")
    python_plan = sub.add_parser("python-plan", help="显示解释器选择、隔离环境和回退方案")
    python_plan.add_argument("--prefix", default=str(DEFAULT_PREFIX)); python_plan.add_argument("--python-path")
    python_test = sub.add_parser("python-test", help="在临时 venv 中测试指定或当前 Python，完成后清理")
    python_test.add_argument("--prefix", default=str(DEFAULT_PREFIX)); python_test.add_argument("--python-path")
    python_repair = sub.add_parser("python-repair", help="只修复 AutoGMX 私有科学 Python 环境")
    python_repair.add_argument("--prefix", default=str(DEFAULT_PREFIX)); python_repair.add_argument("--proxy")
    python_repair.add_argument("--offline"); python_repair.add_argument("--yes", action="store_true")
    remove_old = sub.add_parser(
        "remove-old-environment",
        help="卸载旧 AutoGMX 私有环境；保留外部 GROMACS、WSL、系统 Python、源码和模拟项目",
    )
    remove_old.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    remove_old.add_argument("--yes", action="store_true", help="确认执行删除")
    remove_old.add_argument(
        "--keep-package-cache", action="store_true",
        help="保留该 runtime 对应的短包缓存；排查缓存损坏时不要使用",
    )
    list_conda = sub.add_parser(
        "list-conda-environments",
        help="只读扫描 Windows/WSL Conda 环境，并标记可卸载或受保护",
    )
    list_conda.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    remove_conda = sub.add_parser(
        "remove-conda-environment",
        help="按扫描得到的 environment-id 精确卸载一个可删除环境",
    )
    remove_conda.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    remove_conda.add_argument("--environment-id", required=True)
    remove_conda.add_argument("--yes", action="store_true", help="确认执行删除")
    remove_conda.add_argument(
        "--allow-external", action="store_true",
        help="确认删除不是 AutoGMX 创建的外部 Conda 环境",
    )
    remove_conda.add_argument(
        "--allow-base", action="store_true",
        help="确认删除整个 Conda/Miniconda/Miniforge 基座及其中全部环境",
    )
    remove_gromacs = sub.add_parser(
        "remove-gromacs",
        help="只卸载安装记录确认由 AutoGMX 创建的 GROMACS；外部/系统版本受保护",
    )
    remove_gromacs.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    remove_gromacs.add_argument("--yes", action="store_true", help="确认执行删除")
    compatibility = sub.add_parser(
        "compatibility-report", aliases=["python-report"], help="生成完整只读兼容性报告",
    )
    compatibility.add_argument("--prefix", default=str(DEFAULT_PREFIX)); compatibility.add_argument("--python-path")
    compatibility.add_argument("--existing-gmx"); compatibility.add_argument("--full-scan", action="store_true")
    sub.add_parser("check-resources", help="检查安装包清单和环境定义能否正确定位")
    return parser


def interactive_command() -> list[str]:
    print("AutoGMX 安装向导（不会静默获取管理员权限）")
    print(
        "1. 检测系统  2. 查看推荐计划  3. 安装  4. 自检  "
        "5. 扫描已有安装  6. 卸载旧环境  7. 卸载 AutoGMX 安装的 GROMACS  "
        "8. 列出可选择的 Conda 环境"
    )
    choice = input("请选择 [1]: ").strip() or "1"
    return {
        "1": ["detect"], "2": ["plan"], "3": ["install"], "4": ["verify"],
        "5": ["scan"], "6": ["remove-old-environment"], "7": ["remove-gromacs"],
        "8": ["list-conda-environments"],
    }.get(choice, ["detect"])


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = interactive_command() if sys.stdin.isatty() else ["detect", "--no-network"]
    parser = build_parser()
    args = parser.parse_args(argv)
    install_progress: InstallProgress | None = None
    try:
        if args.command == "detect":
            prefix = Path(args.prefix).expanduser().resolve(); configure_logging(prefix, args.verbose)
            profile = detect_system(
                prefix, network=not args.no_network, proxy=args.proxy, full_scan=args.full_scan,
                scan_roots=[Path(item).expanduser().resolve() for item in args.scan_root] if args.scan_root else None,
            )
            save_profile(profile, prefix / "install" / "system-profile.json")
            _report, paths = generate_compatibility_report(
                prefix, profile=profile, gromacs=profile.gromacs_command,
            )
            payload = profile.to_dict()
            payload["compatibility_reports"] = [str(path) for path in paths]
            _print_json(payload); return 0
        if args.command == "plan":
            prefix = Path(args.prefix).expanduser().resolve(); configure_logging(prefix, args.verbose)
            profile = detect_system(
                prefix, network=True, proxy=args.proxy, full_scan=args.full_scan,
                scan_roots=[Path(item).expanduser().resolve() for item in args.scan_root] if args.scan_root else None,
            )
            profile = apply_existing_gromacs(profile, args.existing_gmx)
            gromacs_prefix = resolve_gromacs_prefix(
                args.gromacs_prefix,
                runtime_prefix=Path(args.prefix).expanduser().resolve(),
            )
            install_plan = plan_install(
                profile, prefix, args.mode, gromacs_prefix,
                acceleration=args.gromacs_acceleration,
                gromacs_version=args.gromacs_version,
            )
            install_plan = _include_ligand_environment_in_plan(
                profile, install_plan, bool(args.with_ligand_environment),
            )
            install_plan = _include_windows_build_tools_in_plan(
                profile, install_plan, bool(args.install_build_tools),
            )
            _report, paths = generate_compatibility_report(
                prefix, profile=profile, gromacs=profile.gromacs_command,
            )
            install_plan.warnings.append(
                "兼容性报告（安装前只读）：" + ", ".join(str(path) for path in paths)
            )
            _print_json(install_plan.to_dict(), ascii_only=True); return 0
        if args.command == "install":
            prefix = Path(args.prefix).expanduser().resolve()
            if bool(getattr(args, "remove_old_environment", False)):
                if not bool(args.yes):
                    raise InstallerError("安装前卸载旧环境属于删除操作；确认后增加 --yes。")
                removal = remove_old_private_environment(prefix, ROOT, remove_package_cache=True)
                _print_json({"old_environment_removed": removal})
            install_progress = InstallProgress(prefix)
            result = command_install(args, install_progress)
            install_progress.finish(result == 0, "全部必需检查通过" if result == 0 else "存在未通过的必需检查")
            return result
        if args.command == "verify":
            return command_verify(args)
        if args.command in {"progress", "install-status"}:
            return command_install_progress(args)
        if args.command == "analysis-environment":
            return command_analysis_environment(args)
        if args.command == "configure-gmx-command":
            return command_configure_gmx_command(args)
        if args.command == "install-ligand-environment":
            return command_install_ligand_environment(args)
        if args.command == "prepare-offline-package":
            output = prepare_offline_bundle(ROOT, Path(args.output), proxy=args.proxy); print(output); return 0
        if args.command == "scan":
            return command_scan(args)
        if args.command == "python-scan":
            return command_python_scan(args)
        if args.command == "python-check":
            return command_python_check(args)
        if args.command == "python-plan":
            return command_python_plan(args)
        if args.command == "python-test":
            return command_python_test(args)
        if args.command == "python-repair":
            return command_python_repair(args)
        if args.command == "remove-old-environment":
            return command_remove_old_environment(args)
        if args.command == "list-conda-environments":
            return command_list_conda_environments(args)
        if args.command == "remove-conda-environment":
            return command_remove_conda_environment(args)
        if args.command == "remove-gromacs":
            return command_remove_gromacs(args)
        if args.command in {"compatibility-report", "python-report"}:
            return command_compatibility_report(args)
        if args.command == "check-resources":
            return command_check_resources()
        parser.print_help(); return 1
    except (InstallerError, OSError, ValueError) as exc:
        if install_progress is not None:
            try:
                install_progress.finish(False, str(exc)[-2000:])
            except OSError:
                pass
        logging.getLogger("autogmx.installer").error("%s", exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
