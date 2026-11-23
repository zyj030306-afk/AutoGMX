"""Shared safe process and filesystem helpers."""

from __future__ import annotations

import logging
import locale
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Mapping

from .models import CommandResult

LOG = logging.getLogger("autogmx.installer")
SECRET_RE = re.compile(r"(?i)(token|password|passwd|proxy|key)=([^&\s]+)")
URL_USERINFO_RE = re.compile(r"(?i)(https?://)([^/@:\s]+):([^/@\s]+)@")
SECRET_ARGUMENTS = {"--proxy", "--token", "--password", "--passwd", "--key"}


class InstallerError(RuntimeError):
    """Expected, user-facing installer failure."""


def replace_with_windows_retry(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
    """Replace a file or directory, retrying brief Windows access denials."""
    for attempt in range(5):
        try:
            os.replace(source, target)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 4:
                raise
            time.sleep(0.025 * 2**attempt)


class AnalysisEnvironmentCancelled(InstallerError):
    exit_code = 130

    @staticmethod
    def requested(cancel_file: Path | None) -> bool:
        if cancel_file is None:
            return False
        try:
            cancel_file.stat()
        except FileNotFoundError:
            return False
        return True

    @classmethod
    def check(cls, cancel_file: Path | None) -> None:
        if cls.requested(cancel_file):
            raise cls("分析环境准备已在安全边界停止。")


def validate_private_directory(path: str | os.PathLike[str], label: str = "安装目录") -> Path:
    """Reject roots/home ancestors that must never become disposable runtimes."""
    resolved = Path(path).expanduser().resolve()
    home = Path.home().resolve()
    if resolved == Path(resolved.anchor) or resolved == home or resolved in home.parents:
        raise InstallerError(f"拒绝把{label}设为磁盘根目录、用户主目录或其上级目录：{resolved}")
    if os.name == "nt" and any(character in str(resolved) for character in ("%", "\r", "\n")):
        raise InstallerError(f"{label}不能包含 % 或换行符，以免 Windows 批处理错误解析：{resolved}")
    return resolved


def redact(text: str) -> str:
    """Remove common URL/query secrets from logs."""
    without_userinfo = URL_USERINFO_RE.sub(r"\1<redacted>@", text)
    return SECRET_RE.sub(r"\1=<redacted>", without_userinfo)


def redact_command(arguments: Iterable[str]) -> str:
    """Render arguments while hiding values belonging to credential flags."""
    rendered: list[str] = []
    hide_next = False
    for argument in arguments:
        if hide_next:
            rendered.append("<redacted>")
            hide_next = False
            continue
        rendered.append(redact(argument))
        hide_next = argument.lower() in SECRET_ARGUMENTS
    return " ".join(rendered)


def decode_process_output(value: bytes | str | None) -> str:
    """Decode UTF-8, localized Windows output and UTF-16LE WSL output safely."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if value.startswith((b"\xff\xfe", b"\xfe\xff")):
        return value.decode("utf-16", errors="replace")
    sample = value[:512]
    if sample and sample.count(b"\x00") >= max(2, len(sample) // 8):
        odd_nulls = sample[1::2].count(0)
        even_nulls = sample[0::2].count(0)
        encoding = "utf-16-le" if odd_nulls >= even_nulls else "utf-16-be"
        return value.decode(encoding, errors="replace")
    encodings = ["utf-8", locale.getpreferredencoding(False)]
    if os.name == "nt":
        encodings.append("mbcs")
    for encoding in dict.fromkeys(item for item in encodings if item):
        try:
            return value.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return value.decode("utf-8", errors="replace")


@contextmanager
def sanitized_external_program_runtime():
    """Temporarily undo PyInstaller's Windows DLL search override.

    A frozen setup executable points ``SetDllDirectoryW`` at its temporary
    extraction directory.  That directory is correct for the setup process,
    but incompatible DLLs can then be inherited by Micromamba, Conda Python,
    Qt, and GROMACS.  Restore the frozen directory after the child exits so
    the installer can continue importing its own bundled extensions safely.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        yield
        return

    frozen_root = getattr(sys, "_MEIPASS", None)
    changed = False
    try:
        import ctypes

        changed = bool(ctypes.windll.kernel32.SetDllDirectoryW(None))
    except (AttributeError, OSError):
        LOG.warning("无法重置冻结安装器的 Windows DLL 搜索目录；外部程序可能受影响")
    try:
        yield
    finally:
        if changed and frozen_root:
            try:
                import ctypes

                ctypes.windll.kernel32.SetDllDirectoryW(str(frozen_root))
            except (AttributeError, OSError):
                LOG.warning("无法恢复冻结安装器的 Windows DLL 搜索目录")


def run_command(
    command: Iterable[str | os.PathLike[str]],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: int = 120,
    check: bool = False,
    interactive: bool = False,
) -> CommandResult:
    """Run a command without a shell and retain auditable output."""
    argv = [str(item) for item in command]
    if not argv:
        raise ValueError("command must contain an executable")
    display_command = redact_command(argv)
    LOG.info("运行：%s", display_command)
    started = time.monotonic()
    resolved_cwd = str(cwd.resolve()) if cwd else str(Path.cwd())
    try:
        process_env = os.environ.copy()
        if env:
            process_env.update({str(key): str(value) for key, value in env.items()})
        process_options: dict[str, int] = {}
        if (
            os.name == "nt" and not interactive
            and hasattr(subprocess, "CREATE_NO_WINDOW")
        ):
            process_options["creationflags"] = subprocess.CREATE_NO_WINDOW
        with sanitized_external_program_runtime():
            completed = subprocess.run(
                argv,
                cwd=str(cwd) if cwd else None,
                env=process_env,
                text=False,
                capture_output=not interactive,
                timeout=timeout,
                shell=False,
                **process_options,
            )
    except subprocess.TimeoutExpired as exc:
        duration = time.monotonic() - started
        if check:
            raise InstallerError(f"命令超时（{timeout} 秒）：{display_command}") from exc
        return CommandResult(
            argv, 124, "", str(exc), argv[0], resolved_cwd, duration, True, str(exc),
        )
    except OSError as exc:
        duration = time.monotonic() - started
        if check:
            raise InstallerError(f"无法执行 {display_command}: {exc}") from exc
        return CommandResult(
            argv, 127, "", str(exc), argv[0], resolved_cwd, duration, False, str(exc),
        )
    duration = time.monotonic() - started
    result = CommandResult(
        argv, completed.returncode, decode_process_output(completed.stdout),
        decode_process_output(completed.stderr),
        argv[0], resolved_cwd, duration, False, None,
    )
    LOG.info("完成：退出码=%s，耗时=%.3f 秒", result.returncode, duration)
    if result.stdout:
        LOG.debug("stdout：%s", redact(result.stdout[-4000:]))
    if result.stderr:
        LOG.debug("stderr：%s", redact(result.stderr[-4000:]))
    if check and not result.ok:
        detail = redact((result.stderr or result.stdout).strip())[-2000:]
        raise InstallerError(f"命令失败（退出码 {result.returncode}）：{display_command}\n{detail}")
    return result


def ensure_private_directory(path: Path) -> Path:
    """Create a user-owned directory without altering its parent or global state."""
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()
