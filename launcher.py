#!/usr/bin/env python3
"""Launch the installed GUI/CLI with the private environment on PATH."""

from __future__ import annotations

import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from installer.common import sanitized_external_program_runtime
from installer.wsl_support import format_distribution_names, select_usable_wsl_distribution

ROOT = Path(os.environ.get("AUTOGMX_APP_ROOT", Path(__file__).resolve().parent)).expanduser().resolve()
RUNTIME_PREFIX = Path(os.environ.get("AUTOGMX_RUNTIME_PREFIX", ROOT / "runtime")).expanduser().resolve()


def _is_windows() -> bool:
    """Return whether the current runtime is Windows."""
    return platform.system() == "Windows"


def _is_wsl() -> bool:
    if platform.system() != "Linux":
        return False
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    try:
        return "microsoft" in platform.release().lower()
    except OSError:
        return False


def _run_external(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run a private-environment command without frozen-app DLL pollution."""
    with sanitized_external_program_runtime():
        return subprocess.run(command, **kwargs)


def _message_box(title: str, text: str) -> None:
    """Show a native message box on Windows so a windowless launch never fails silently."""
    if not _is_windows():
        print(f"{title}: {text}", file=sys.stderr)
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text[:1800], title, 0x10)
    except (AttributeError, OSError):
        print(f"{title}: {text}", file=sys.stderr)


def _private_environment(base: dict[str, str], env_prefix: Path, gmx: str | None) -> dict[str, str]:
    """Build an isolated, UTF-8 Qt/Python environment for the installed app."""
    env = base.copy()
    for name in (
        "PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH",
        "QML2_IMPORT_PATH", "QML_IMPORT_PATH",
    ):
        env.pop(name, None)
    env.update({
        "AUTOGMX_APP_ROOT": str(ROOT),
        "AUTOGMX_RUNTIME_PREFIX": str(RUNTIME_PREFIX),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONNOUSERSITE": "1",
    })
    # WSLg exposes both Wayland and X11. Some conda/PySide6 builds do not ship
    # libqwayland.so, so Qt's automatic Wayland choice opens a terminal error
    # instead of the GUI. The xcb plugin is part of the supported Qt build and
    # WSLg's X server accepts it.
    if _is_wsl() and env.get("DISPLAY"):
        env["QT_QPA_PLATFORM"] = "xcb"
        env["QT_X11_NO_MITSHM"] = "1"
    windows_layout = _is_windows() or (env_prefix / "Library" / "bin").is_dir() or (env_prefix / "Scripts").is_dir()
    if windows_layout:
        executable_dirs = [
            env_prefix,
            env_prefix / "Scripts",
            env_prefix / "Library" / "bin",
            env_prefix / "Library" / "usr" / "bin",
            env_prefix / "Library" / "mingw-w64" / "bin",
        ]
        plugin_roots = [
            env_prefix / "Lib" / "site-packages" / "PySide6" / "plugins",
            env_prefix / "Library" / "plugins",
        ]
        available_plugins = [str(path) for path in plugin_roots if path.is_dir()]
        if available_plugins:
            env["QT_PLUGIN_PATH"] = os.pathsep.join(available_plugins)
            platforms = next(
                (path / "platforms" for path in plugin_roots if (path / "platforms").is_dir()),
                None,
            )
            if platforms:
                env["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(platforms)
    else:
        executable_dirs = [env_prefix / "bin"]
    paths = [str(path) for path in executable_dirs if path.is_dir()]
    if gmx and Path(str(gmx)).is_file():
        paths.append(str(Path(gmx).parent))
    env["PATH"] = os.pathsep.join(paths + [env.get("PATH", "")])
    return env


def main(argv: list[str] | None = None) -> int:
    global RUNTIME_PREFIX
    config_path = RUNTIME_PREFIX / "install" / "installation.json"
    if not config_path.is_file():
        # Reuse a previously installed environment recorded in the stable pointer,
        # so re-extracting the source does not trigger a reinstall.
        try:
            from installer.runtime_pointer import resolve_runtime
            reused = resolve_runtime(RUNTIME_PREFIX)
        except Exception:  # noqa: BLE001
            reused = None
        if reused is not None:
            RUNTIME_PREFIX = reused
            config_path = RUNTIME_PREFIX / "install" / "installation.json"
            print(f"[AutoGMX] 复用已安装的运行环境：{RUNTIME_PREFIX}", file=sys.stderr)
        else:
            print("尚未安装。请先运行 python install.py install", file=sys.stderr)
            return 2
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config.get("mode") == "docker":
        docker = shutil.which("docker")
        if not docker:
            print("安装记录使用 Docker，但当前找不到 docker。", file=sys.stderr); return 2
        requested = argv or ["workflow", "--help"]
        if requested == ["gui"]:
            print("Docker 模式默认提供 CLI；桌面 GUI 请安装 WSL/Micromamba 模式。", file=sys.stderr); return 2
        return _run_external([docker, "compose", "run", "--rm", "autogmx", *requested], cwd=ROOT, check=False).returncode
    installed_system = config.get("installed_system")
    if platform.system() == "Windows" and installed_system == "Linux":
        requested = argv or ["gui"]
        if "gui" in requested:
            message = (
                "检测到旧版 WSL/虚拟机安装记录。为确保分子文件可直接从 Windows 电脑目录选择，"
                "AutoGMX 不再从该记录启动图形界面。\n\n"
                "请运行 Start-AutoGMX-Installer.bat，选择 Windows 本地 AutoGMX/GROMACS 目录；"
                "旧 WSL 环境不会被删除，命令行兼容入口仍保留。"
            )
            print(message, file=sys.stderr)
            _message_box("需要迁移为本机 AutoGMX 环境", message)
            return 3
        wsl = shutil.which("wsl") or shutil.which("wsl.exe")
        if not wsl:
            print("该环境安装在 WSL 中，但当前找不到 wsl.exe。", file=sys.stderr); return 2
        saved_distribution = config.get("wsl_distribution")
        selection, diagnostics, installed = select_usable_wsl_distribution(
            wsl, ROOT, preferred=str(saved_distribution) if saved_distribution else None,
        )
        if selection is None:
            detail = "；".join(diagnostics[-5:]) if diagnostics else "无可用发行版"
            print(
                "该环境安装在 WSL 中，但当前没有可用的 WSL2 发行版。"
                f"已检测：{format_distribution_names(installed)}；诊断：{detail}",
                file=sys.stderr,
            )
            return 2
        distribution = selection.distribution
        base = [wsl, "-d", distribution, "--exec"]
        if saved_distribution != distribution:
            config["wsl_distribution"] = distribution
            try:
                config_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
        proxy = config.get("windows_gmx_proxy") or {}
        proxy_command = Path(str(proxy.get("command") or ""))
        if not proxy_command.is_file():
            try:
                from installer.windows_gmx_proxy import install_windows_gmx_proxy
                proxy = install_windows_gmx_proxy(
                    RUNTIME_PREFIX, distribution, str(config.get("gromacs_command") or ""),
                    configure_path=True,
                )
                config["windows_gmx_proxy"] = proxy
                config_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
            except (OSError, ValueError) as exc:
                print(f"[AutoGMX] Windows gmx 命令自动修复失败：{exc}", file=sys.stderr)
        linux_prefix = str(config.get("prefix") or "runtime")
        command = (
            f"cd {shlex.quote(selection.linux_root)} && "
            f"AUTOGMX_RUNTIME_PREFIX={shlex.quote(linux_prefix)} python3 launcher.py "
            + " ".join(shlex.quote(item) for item in requested)
        )
        wsl_command = [*base, "bash", "-lc", command]
        if "gui" in requested:
            gui_log = RUNTIME_PREFIX / "logs" / "gui.log"
            gui_log.parent.mkdir(parents=True, exist_ok=True)
            with gui_log.open("w", encoding="utf-8", errors="replace") as handle:
                result = _run_external(
                    wsl_command,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                )
            if result.returncode != 0:
                try:
                    tail = gui_log.read_text(encoding="utf-8", errors="replace")[-2400:].strip()
                except OSError:
                    tail = ""
                print(
                    f"AutoGMX WSL 主界面启动失败（代码 {result.returncode}）。\n"
                    f"日志：{gui_log}\n{tail}",
                    file=sys.stderr,
                )
                _message_box(
                    "AutoGMX WSL 主界面启动失败",
                    f"主界面没有进入下一步（代码 {result.returncode}）。\n\n"
                    f"日志：{gui_log}\n\n{tail}",
                )
            return result.returncode
        return _run_external(
            wsl_command, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).returncode
    env_prefix = Path(config["environment_prefix"])
    gmx = config.get("gromacs_command")
    env = _private_environment(os.environ, env_prefix, gmx)
    env["PYTHONFAULTHANDLER"] = "1"  # surface native crashes (0xC0000409) in the log
    requested = argv or ["gui"]
    is_gui = "gui" in requested
    micromamba_value = config.get("micromamba")
    micromamba = Path(str(micromamba_value)) if micromamba_value else None
    if _is_windows():
        console = [env_prefix / "python.exe", env_prefix / "Scripts" / "python.exe"]
        windowless = [env_prefix / "pythonw.exe", env_prefix / "Scripts" / "pythonw.exe"]
        # GUI → windowless pythonw.exe (no black console box); CLI keeps python.exe.
        candidates = (windowless + console) if is_gui else console
    else:
        candidates = [env_prefix / "bin" / "python"]
    python = next((candidate for candidate in candidates if candidate.is_file()), None)
    creationflags = 0
    if os.name == "nt" and python is not None:
        # Launch the environment interpreter DIRECTLY (not `micromamba run`) so our
        # cleaned PATH decides DLL search order (fixes the 0xC0000409 crash).
        command = [str(python), "-m", "app.cli", *requested]
        if is_gui:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    elif micromamba and micromamba.is_file():
        command = [str(micromamba), "run", "-p", str(env_prefix), "python", "-m", "app.cli", *requested]
    elif python is not None:
        command = [str(python), "-m", "app.cli", *requested]
    else:
        expected = "、".join(str(candidate) for candidate in candidates)
        print(f"私有环境损坏，未找到 Python（已检查：{expected}）；请重新运行安装器。", file=sys.stderr)
        return 2
    print(f"[AutoGMX] 程序目录：{ROOT}", file=sys.stderr)
    print(f"[AutoGMX] 私有环境：{env_prefix}", file=sys.stderr)
    print(f"[AutoGMX] 启动命令：{' '.join(command)}", file=sys.stderr)
    if is_gui and os.name == "nt":
        # Windowless: capture output to a log; if the app exits with an error, show a
        # message box (never a silent "no response") pointing at that log.
        gui_log = RUNTIME_PREFIX / "logs" / "gui.log"
        gui_log.parent.mkdir(parents=True, exist_ok=True)
        with gui_log.open("w", encoding="utf-8", errors="replace") as handle:
            result = _run_external(command, cwd=ROOT, env=env, check=False,
                                   creationflags=creationflags, stdout=handle, stderr=handle)
        if result.returncode != 0:
            try:
                tail = gui_log.read_text(encoding="utf-8", errors="replace")[-1400:].strip()
            except OSError:
                tail = ""
            _message_box("AutoGMX 无法启动",
                         f"界面进程退出（代码 {result.returncode}）。\n日志：{gui_log}\n\n{tail}")
        return result.returncode
    return _run_external(command, cwd=ROOT, env=env, check=False, creationflags=creationflags).returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
