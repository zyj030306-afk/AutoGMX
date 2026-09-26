"""Create a clickable AutoGMX launcher, shortcuts, and an uninstall entry.

After a successful install this produces, without admin rights:

* a windowless launcher (``AutoGMX-launch.cmd`` + ``Start-AutoGMX.vbs`` on Windows,
  ``autogmx-launch.sh`` on Linux) that starts the desktop GUI and appends all
  output to a single error log (``<prefix>/logs/autogmx.log``);
* Desktop and Start-Menu ``.lnk`` shortcuts (via PowerShell ``WScript.Shell``) on
  Windows, and a ``~/.local/share/applications/autogmx.desktop`` entry on Linux;
* an ``HKCU`` *Add/Remove Programs* registration whose Uninstall command runs
  ``uninstall.py``.

Content/command builders are pure and unit-tested; the functions that touch the
filesystem or run ``reg``/PowerShell accept an injectable ``run`` for testing.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Sequence

from .common import InstallerError, validate_private_directory

APP_NAME = "AutoGMX"
APP_DISPLAY_NAME = "AutoGMX Molecular Dynamics Studio"
_UNINSTALL_KEY = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoGMX"


# --------------------------------------------------------------------------- #
# Pure content / command builders
# --------------------------------------------------------------------------- #
def _batch_quote(value: str) -> str:
    text = str(value)
    if any(character in text for character in ('"', "\r", "\n")):
        raise ValueError("Windows 批处理参数不能包含双引号或换行符")
    return '"' + text.replace("%", "%%") + '"'


def windows_launch_cmd_content(argv: Sequence[str], cwd: str, log_path: str) -> str:
    """Batch file that runs the GUI and appends stdout/stderr to the error log."""
    quoted = " ".join(_batch_quote(str(item)) for item in argv)
    quoted_cwd = _batch_quote(cwd)
    quoted_log = _batch_quote(log_path)
    return (
        "@echo off\r\n"
        f"cd /d {quoted_cwd}\r\n"
        f"echo [%DATE% %TIME%] launching AutoGMX >> {quoted_log}\r\n"
        f"{quoted} >> {quoted_log} 2>&1\r\n"
    )


def windows_launcher_vbs_content(cmd_path: str) -> str:
    """VBScript that runs the launcher .cmd with a hidden window (windowless)."""
    safe_path = str(cmd_path).replace("%", "%%")
    if any(character in safe_path for character in ('"', "\r", "\n")):
        raise ValueError("Windows 启动脚本路径不能包含双引号或换行符")
    return f'CreateObject("WScript.Shell").Run "cmd /c ""{safe_path}""", 0, False\r\n'


def linux_launch_sh_content(argv: Sequence[str], cwd: str, log_path: str) -> str:
    import shlex
    quoted = " ".join(shlex.quote(str(item)) for item in argv)
    return (
        "#!/usr/bin/env bash\n"
        f'cd {shlex.quote(cwd)}\n'
        f'echo "[$(date)] launching AutoGMX" >> {shlex.quote(log_path)}\n'
        f'exec {quoted} >> {shlex.quote(log_path)} 2>&1\n'
    )


def linux_desktop_entry_content(exec_command: str, icon: str | None = None) -> str:
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_NAME}",
        "Comment=GROMACS Molecular Dynamics Studio",
        f"Exec={exec_command}",
        "Terminal=false",
        "Categories=Science;Education;Chemistry;",
    ]
    if icon:
        lines.insert(5, f"Icon={icon}")
    return "\n".join(lines) + "\n"


def windows_shortcut_powershell(lnk_path: str, target: str, arguments: str,
                                working_dir: str, icon: str | None = None) -> str:
    """PowerShell that creates a .lnk via WScript.Shell (no extra dependency)."""
    def esc(value: str) -> str:
        return str(value).replace("'", "''")

    script = (
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{esc(lnk_path)}');"
        f"$s.TargetPath = '{esc(target)}';"
        f"$s.Arguments = '{esc(arguments)}';"
        f"$s.WorkingDirectory = '{esc(working_dir)}';"
        f"$s.Description = '{esc(APP_DISPLAY_NAME)}';"
    )
    if icon:
        script += f"$s.IconLocation = '{esc(icon)}';"
    return script + "$s.Save()"


def windows_uninstall_cmd_content(python: str, root: str, runtime_prefix: str) -> str:
    """Batch uninstaller: run uninstall.py (no runtime delete), then rmdir the runtime.

    The final ``rmdir`` runs from cmd.exe (outside the runtime), so the runtime's
    own Python interpreter is never deleted while it is running.
    """
    runtime = PureWindowsPath(runtime_prefix)
    if not runtime.is_absolute() or runtime == PureWindowsPath(runtime.anchor):
        raise InstallerError(f"拒绝生成会删除非绝对路径或磁盘根目录的卸载脚本：{runtime}")
    if os.name == "nt":
        validate_private_directory(runtime_prefix, "AutoGMX 运行环境目录")
    marker = runtime / "install" / "installation.json"
    python_arg = _batch_quote(python)
    uninstall_arg = _batch_quote(str(PureWindowsPath(root) / "uninstall.py"))
    runtime_arg = _batch_quote(str(runtime))
    marker_arg = _batch_quote(str(marker))
    return (
        "@echo off\r\n"
        f"{python_arg} {uninstall_arg} --prefix {runtime_arg} --yes --no-runtime-delete\r\n"
        "if errorlevel 1 exit /b %errorlevel%\r\n"
        f"if not exist {marker_arg} (\r\n"
        "  echo Refusing to delete a directory without an AutoGMX installation record.\r\n"
        "  exit /b 2\r\n"
        ")\r\n"
        "timeout /t 1 >nul\r\n"
        f"rmdir /s /q {runtime_arg}\r\n"
        "echo AutoGMX has been uninstalled.\r\n"
    )


def uninstall_registry_commands(prefix: Path, version: str, uninstall_string: str,
                                icon: str | None = None) -> list[list[str]]:
    """Return `reg add` argv lists that register AutoGMX in Add/Remove Programs (HKCU)."""
    values = {
        "DisplayName": ("REG_SZ", APP_DISPLAY_NAME),
        "DisplayVersion": ("REG_SZ", str(version)),
        "Publisher": ("REG_SZ", "AutoGMX Project"),
        "InstallLocation": ("REG_SZ", str(prefix)),
        "UninstallString": ("REG_SZ", uninstall_string),
        "NoModify": ("REG_DWORD", "1"),
        "NoRepair": ("REG_DWORD", "1"),
    }
    if icon:
        values["DisplayIcon"] = ("REG_SZ", icon)
    commands = [
        ["reg", "add", _UNINSTALL_KEY, "/v", name, "/t", kind, "/d", data, "/f"]
        for name, (kind, data) in values.items()
    ]
    return commands


# --------------------------------------------------------------------------- #
# Filesystem / OS actions
# --------------------------------------------------------------------------- #
def _run(command: Sequence[str], run: Callable[..., Any] | None) -> Any:
    # errors="replace": PowerShell/reg emit GBK on Chinese Windows, but PYTHONUTF8
    # makes text mode UTF-8 strict, which would crash the pipe reader thread.
    return (run or subprocess.run)(
        list(command), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )


def _known_folder(run: Callable[..., Any] | None, folder: str) -> Path | None:
    """Resolve a Windows shell folder (Desktop/Programs) without hardcoding paths."""
    script = f"[Environment]::GetFolderPath('{folder}')"
    try:
        proc = _run(["powershell", "-NoProfile", "-Command", script], run)
    except (OSError, subprocess.SubprocessError):
        return None
    out = (getattr(proc, "stdout", "") or "").strip()
    return Path(out) if out and getattr(proc, "returncode", 1) == 0 else None


def write_launcher_scripts(prefix: Path, launch_argv: Sequence[str], cwd: Path, log_path: Path,
                           *, windows: bool | None = None) -> dict[str, str]:
    """Write the windowless launcher script(s); return the paths written."""
    windows = (os.name == "nt") if windows is None else windows
    prefix = Path(prefix)
    prefix.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}
    if windows:
        cmd = prefix / "AutoGMX-launch.cmd"
        cmd.write_text(windows_launch_cmd_content(launch_argv, str(cwd), str(log_path)), encoding="utf-8")
        vbs = prefix / "Start-AutoGMX.vbs"
        vbs.write_text(windows_launcher_vbs_content(str(cmd)), encoding="utf-8")
        written = {"cmd": str(cmd), "vbs": str(vbs)}
    else:
        sh = prefix / "autogmx-launch.sh"
        sh.write_text(linux_launch_sh_content(launch_argv, str(cwd), str(log_path)), encoding="utf-8")
        try:
            os.chmod(sh, 0o755)
        except OSError:
            pass
        written = {"sh": str(sh)}
    return written


def create_windows_shortcuts(vbs_path: Path, icon: str | None = None,
                             *, run: Callable[..., Any] | None = None) -> list[str]:
    """Create Desktop and Start-Menu shortcuts pointing at the launcher .vbs."""
    created: list[str] = []
    wscript = "wscript.exe"
    for folder, subdir in (("Desktop", ""), ("Programs", APP_NAME)):
        base = _known_folder(run, folder)
        if base is None:
            continue
        target_dir = base / subdir if subdir else base
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        lnk = target_dir / f"{APP_NAME}.lnk"
        script = windows_shortcut_powershell(str(lnk), wscript, f'"{vbs_path}"', str(Path(vbs_path).parent), icon)
        try:
            proc = _run(["powershell", "-NoProfile", "-Command", script], run)
        except (OSError, subprocess.SubprocessError):
            continue
        if getattr(proc, "returncode", 1) == 0:
            created.append(str(lnk))
    return created


def create_linux_desktop_entry(sh_path: Path, home: Path | None = None) -> str | None:
    """Write a .desktop entry into the user's applications directory."""
    home = Path(home) if home else Path.home()
    apps = home / ".local" / "share" / "applications"
    try:
        apps.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    entry = apps / "autogmx.desktop"
    entry.write_text(linux_desktop_entry_content(str(sh_path)), encoding="utf-8")
    return str(entry)


def register_windows_uninstall(prefix: Path, version: str, uninstall_string: str,
                               icon: str | None = None, *, run: Callable[..., Any] | None = None) -> bool:
    """Register AutoGMX in HKCU Add/Remove Programs; return True on success."""
    ok = True
    for command in uninstall_registry_commands(prefix, version, uninstall_string, icon):
        try:
            proc = _run(command, run)
        except (OSError, subprocess.SubprocessError):
            return False
        ok = ok and getattr(proc, "returncode", 1) == 0
    return ok


def remove_windows_shortcuts(*, run: Callable[..., Any] | None = None) -> list[str]:
    """Delete the Desktop/Start-Menu shortcuts; return the ones removed."""
    removed: list[str] = []
    for folder, subdir in (("Desktop", ""), ("Programs", APP_NAME)):
        base = _known_folder(run, folder)
        if base is None:
            continue
        lnk = (base / subdir / f"{APP_NAME}.lnk") if subdir else (base / f"{APP_NAME}.lnk")
        try:
            if lnk.is_file():
                lnk.unlink()
                removed.append(str(lnk))
            if subdir and (base / subdir).is_dir():
                try:
                    (base / subdir).rmdir()
                except OSError:
                    pass
        except OSError:
            continue
    return removed


def unregister_windows_uninstall(*, run: Callable[..., Any] | None = None) -> bool:
    try:
        proc = _run(["reg", "delete", _UNINSTALL_KEY, "/f"], run)
    except (OSError, subprocess.SubprocessError):
        return False
    return getattr(proc, "returncode", 1) == 0
