"""Program and per-user data directories for the installed app.

Keeps user data out of ``C:\\Program Files``: logs and cache go under
``%LOCALAPPDATA%\\AutoGMX`` and configuration under ``%APPDATA%\\AutoGMX\\config``
(XDG equivalents on Linux/macOS). User molecular-dynamics projects are NOT stored
here — they live wherever the user chooses — so an uninstall never removes them.

Overridable with ``AUTOGMX_DATA_DIR`` / ``AUTOGMX_CONFIG_DIR`` for tests and
portable installs.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "AutoGMX"


def is_frozen() -> bool:
    """True when running from a PyInstaller-built executable."""
    return bool(getattr(sys, "frozen", False))


def script_process_command(arguments: list[str]) -> tuple[str, list[str]]:
    """Return a valid child-process command for source and frozen GUI builds.

    A frozen ``AutoGMX.exe`` is not a Python interpreter.  Passing
    ``md_workflow.py`` or ``install.py`` to it merely launches another GUI.
    Frozen builds must dispatch through the sibling console executable instead.
    """
    if not arguments:
        raise ValueError("A script path and arguments are required")
    if not is_frozen():
        return sys.executable, list(arguments)
    script = Path(arguments[0]).name.lower()
    forwarded = list(arguments[1:])
    if script == "md_workflow.py":
        command = "workflow"
    elif script == "install.py":
        command = "installer"
    else:
        raise ValueError(f"Unsupported frozen child-process script: {script}")
    cli = Path(sys.executable).resolve().with_name(
        "autogmx-cli.exe" if _is_windows() else "autogmx-cli"
    )
    if not cli.is_file():
        raise FileNotFoundError(f"AutoGMX console companion is missing: {cli}")
    return str(cli), [command, *forwarded]


def _is_windows() -> bool:
    """OS check via a helper so tests can exercise the Windows branch on Linux."""
    return os.name == "nt"


def console_process_command(arguments: list[str]) -> tuple[str, list[str]]:
    """Launch the same project console CLI from source/pythonw or a frozen GUI."""
    if not is_frozen():
        return sys.executable, ['-u', '-m', 'app.cli', 'console', *arguments]
    cli = Path(sys.executable).resolve().with_name(
        'autogmx-cli.exe' if _is_windows() else 'autogmx-cli')
    if not cli.is_file():
        raise FileNotFoundError(f'AutoGMX console companion is missing: {cli}')
    return str(cli), ['console', *arguments]


def program_dir() -> Path:
    """Directory of the installed program (EXE dir when frozen, else source root)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))


def _roaming_appdata() -> Path:
    return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))


def user_data_dir() -> Path:
    """Writable per-user data root (logs + cache live under here)."""
    override = os.environ.get("AUTOGMX_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if _is_windows():
        return _local_appdata() / APP_NAME
    base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
    return Path(base) / "autogmx"


def config_dir() -> Path:
    """Per-user configuration directory (preserved across upgrade/uninstall)."""
    override = os.environ.get("AUTOGMX_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    if _is_windows():
        return _roaming_appdata() / APP_NAME / "config"
    base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    return Path(base) / "autogmx"


def logs_dir() -> Path:
    return user_data_dir() / "logs"


def cache_dir() -> Path:
    return user_data_dir() / "cache"


def ensure_dirs() -> dict[str, Path]:
    """Create the standard directories and return them by name."""
    directories = {
        "data": user_data_dir(),
        "config": config_dir(),
        "logs": logs_dir(),
        "cache": cache_dir(),
    }
    for path in directories.values():
        path.mkdir(parents=True, exist_ok=True)
    return directories
