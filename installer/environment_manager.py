"""Private Micromamba bootstrap and reproducible environment management."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .common import (
    AnalysisEnvironmentCancelled, LOG, InstallerError, ensure_private_directory,
    replace_with_windows_retry, run_command,
)
from .downloader import Downloader, sha256_file, verify_sha256
from .gromacs_acceleration import gromacs_conda_match_spec
from .manifest import load_manifest
from .models import CommandResult


WINDOWS_MAX_PATH = 260
CONDA_FORGE_URL = "https://conda.anaconda.org/conda-forge"
ONLINE_SOLVER_ARGS = (
    "--override-channels", "-c", CONDA_FORGE_URL, "--retry-clean-cache",
)
ENVIRONMENT_STATES = {
    "absent",
    "reusable",
    "repairable-conda",
    "incomplete-or-foreign",
    "corrupt-locked",
}
_CAPABILITY_PROBE = (
    "import sys, tkinter, yaml, numpy, scipy, pandas, matplotlib, seaborn, plotly, "
    "PIL, jinja2, markdown, MDAnalysis, imageio, imageio_ffmpeg, PySide6; "
    "from PySide6.QtWidgets import QApplication; "
    "tkinter.Tcl(); raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
)


@contextmanager
def _operation_heartbeat(label: str, *, interval: float = 20.0):
    """Keep long Micromamba steps visibly alive without touching its process."""
    stopped = threading.Event()
    started = time.monotonic()

    def emit() -> None:
        while not stopped.wait(interval):
            elapsed = max(0, int(time.monotonic() - started))
            LOG.info("%s仍在运行；已耗时 %d 秒，请勿关闭或重复启动安装器", label, elapsed)

    worker = threading.Thread(target=emit, name="autogmx-install-heartbeat", daemon=True)
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        worker.join(timeout=min(1.0, interval))


class _EnvironmentProbeError(InstallerError):
    """An owned Conda prefix still fails its capability probe after repair."""
# Deepest package members that the environment ships. Combined with the install
# prefix (env) or the package-cache root (which also carries the channel-URL
# path), these are what cross Win32 MAX_PATH on a deep install location.
_DEEP_ENV_SUFFIX = (
    r"\envs\autogmx\Lib\site-packages\MDAnalysis\analysis\encore"
    r"\dimensionality_reduction\__pycache__\dimensionality_reduction.cpython-312.pyc"
)
_DEEP_CACHE_SUFFIX = (
    r"\https\conda.anaconda.org\conda-forge\win-64"
    r"\qt6-main-6.8.3-h68b6638_5\Library\include\qt6\QtQuickControls2FluentWinUI3StyleImpl"
    r"\6.8.3\QtQuickControls2FluentWinUI3StyleImpl\private\qquickfluentwinui3focusstroke_p.h"
)


def _extended_length_path(path: Path) -> str:
    r"""Prefix a Windows path with \\?\ so long-path file operations succeed."""
    text = os.fspath(path)
    if os.name != "nt":
        return text
    text = os.path.abspath(text)
    if text.startswith("\\\\?\\"):
        return text
    if text.startswith("\\\\"):  # UNC share
        return "\\\\?\\UNC\\" + text[2:]
    return "\\\\?\\" + text


def _on_rm_error(func, path, exc_info) -> None:
    """Clear the read-only bit and retry, but never hide a failed retry.

    ``shutil.rmtree`` considers an ``onerror`` callback successful when it
    returns.  The old callback swallowed the second error, so rmtree returned
    while a half-deleted Conda prefix still existed.  Micromamba then correctly
    refused that prefix as a "Non-conda folder".  Propagating the retry error is
    essential: callers must not continue until the path is actually gone.
    """
    original = exc_info[1] if isinstance(exc_info, tuple) and len(exc_info) > 1 else None
    try:
        os.chmod(path, 0o700)
        func(path)
    except OSError as retry_error:
        if original is not None:
            raise retry_error from original
        raise


def robust_rmtree(path: Path, *, attempts: int = 4, delay: float = 0.4) -> None:
    """Delete a tree tolerating read-only files, long paths, and transient locks.

    Standard ``shutil.rmtree`` raises ``WinError 145`` (directory not empty) when
    conda leaves read-only files, an antivirus holds a handle mid-extraction, or
    the path exceeds MAX_PATH. This retries with the read-only bit cleared and the
    extended-length prefix applied.
    """
    import time

    target = _extended_length_path(path)
    last_error: OSError | None = None
    for attempt in range(attempts):
        try:
            if not os.path.lexists(target):
                return
        except OSError:
            pass
        try:
            shutil.rmtree(target, onerror=_on_rm_error)
        except OSError as exc:
            last_error = exc
        try:
            if not os.path.lexists(target):
                return
            last_error = OSError(f"目录清理返回后仍然存在：{path}")
        except OSError as exc:
            last_error = exc
        if attempt < attempts - 1:
            time.sleep(delay)
    if last_error is not None:
        raise last_error
    raise OSError(f"无法确认目录已清理：{path}")


def windows_path_budget(prefix: Path, package_cache: Path, *, windows: bool | None = None):
    """Return (ok, projected_length, message): would the private env cross MAX_PATH?"""
    windows = (os.name == "nt") if windows is None else windows
    if not windows:
        return True, 0, None
    env_len = len(str(prefix).rstrip("\\/")) + len(_DEEP_ENV_SUFFIX)
    cache_len = len(str(package_cache).rstrip("\\/")) + len(_DEEP_CACHE_SUFFIX)
    projected = max(env_len, cache_len)
    if projected <= WINDOWS_MAX_PATH:
        return True, projected, None
    over = projected - WINDOWS_MAX_PATH
    message = (
        f"安装路径过长，超出 Windows 260 字符上限约 {over} 个字符。\n"
        f"部分科学包（如 MDAnalysis）的内部文件会使完整路径达到约 {projected} 字符，"
        "导致解压和清理失败（WinError 145 / 目录不是空的）。\n"
        f"当前运行目录：{prefix}\n"
        "解决办法：把 AutoGMX 解压到更短的目录后重试，例如 F:\\AutoGMX 或 D:\\AutoGMX；"
        "或设置环境变量 AUTOGMX_RUNTIME_PREFIX 指向一个很短的目录（如 F:\\agmx）。"
    )
    return False, projected, message


def micromamba_platform_tag() -> str:
    machine = platform.machine().lower()
    system = platform.system().lower()
    arch = "arm64" if machine in {"arm64", "aarch64"} else "64"
    if system == "windows":
        if arch != "64":
            raise InstallerError("目前不支持 Windows ARM64 Micromamba 引导；请改用 WSL2 ARM64。")
        return "win-64"
    if system == "darwin":
        return f"osx-{arch}"
    if system == "linux":
        return "linux-aarch64" if arch == "arm64" else "linux-64"
    raise InstallerError(f"不支持的 Micromamba 平台：{system}/{machine}")


def windows_package_cache_path(prefix: Path, *, home: Path | None = None) -> Path:
    """Return a short per-runtime, per-user cache path for long Qt packages."""
    resolved = prefix.expanduser().resolve()
    token = hashlib.sha256(str(resolved).casefold().encode("utf-8")).hexdigest()[:10]
    owner_home = (home or Path.home()).expanduser().resolve()
    return owner_home / ".agx" / "p" / token


def bundled_micromamba_asset(project_root: Path, asset_name: str, expected_sha256: str | None) -> Path | None:
    """Return a checksum-verified installer asset bundled with the project."""
    path = project_root.resolve() / "vendor" / "micromamba" / Path(asset_name).name
    if not path.is_file():
        return None
    if not isinstance(expected_sha256, str) or len(expected_sha256.removeprefix("sha256:")) != 64:
        raise InstallerError(f"内置 Micromamba {asset_name} 缺少有效 SHA256")
    verify_sha256(path, expected_sha256)
    return path


class EnvironmentManager:
    def __init__(
        self, prefix: Path, project_root: Path, *, proxy: str | None = None,
        offline: Path | None = None, env_prefix: Path | None = None,
    ) -> None:
        self.prefix = ensure_private_directory(prefix)
        self.project_root = project_root.resolve()
        self.proxy = proxy
        self.offline = offline.resolve() if offline else None
        self.cache = ensure_private_directory(self.prefix / "cache")
        self.mamba_root = ensure_private_directory(self.prefix / "mamba-root")
        self.env_prefix = (env_prefix.expanduser().resolve() if env_prefix else self.prefix / "envs" / "autogmx")
        self._env_allowed_parent = self.env_prefix.parent
        # Windows Qt packages contain paths long enough to exceed MAX_PATH even
        # under a normal AppData runtime. Use a short per-user path keyed to the
        # selected runtime. Never place mutable cache data beside the source.
        if os.name == "nt":
            self.package_cache = self._short_windows_cache().expanduser().resolve()
        else:
            self.package_cache = (self.mamba_root / "pkgs").resolve()
        self._assert_package_cache_private()
        self.downloader = Downloader(self.cache, proxy=proxy)
        self._clean_rebuild_required = False
        self.last_action = "inspect"
        self.quarantined_paths: list[str] = []
        self.initial_environment_state: dict[str, object] = {}
        self.last_environment_state: dict[str, object] = {
            "classification": "absent",
            "environment_prefix": str(self.env_prefix),
            "owned": False,
            "record_matches": False,
            "python_present": False,
            "conda_history_present": False,
            "probe_ok": False,
            "detail": "尚未检查环境。",
            "quarantine_path": None,
        }

    def _short_windows_cache(self) -> Path:
        """Return a short user-owned cache keyed to the selected runtime."""
        user_cache = windows_package_cache_path(self.prefix)
        if self.prefix.anchor.casefold() != user_cache.anchor.casefold() or not str(user_cache).isascii():
            return self.prefix / "p"
        return user_cache

    def _assert_package_cache_private(self) -> None:
        """Fail closed unless cache cleanup is confined to this runtime prefix."""
        cache = self.package_cache.resolve()
        prefix = self.prefix.resolve()
        legacy_source_cache = (self.project_root / "pkgs").resolve()
        expected_short_cache = windows_package_cache_path(prefix).resolve()
        runtime_owned = cache != prefix and prefix in cache.parents
        short_cache_owned = cache == expected_short_cache
        if not (runtime_owned or short_cache_owned) or cache == legacy_source_cache:
            raise InstallerError(
                "拒绝使用可能覆盖源码或超出所选安装位置的 Conda 缓存目录："
                f"{cache}。缓存必须位于 {prefix} 内，或等于该 runtime 对应的用户短缓存 "
                f"{expected_short_cache}。"
            )

    def _command_env(self) -> dict[str, str]:
        environment = {
            "MAMBA_ROOT_PREFIX": str(self.mamba_root),
            "CONDA_PKGS_DIRS": str(self.package_cache),
            "AUTOGMX_APP_ROOT": str(self.project_root),
            "AUTOGMX_RUNTIME_PREFIX": str(self.prefix),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONNOUSERSITE": "1",
        }
        if os.name == "nt":
            temp = ensure_private_directory(self.prefix / "tmp")
            environment.update(TEMP=str(temp), TMP=str(temp))
            if not self.offline:
                environment.update(MAMBA_OFFLINE="false", CONDA_SUBDIR="win-64")
        if self.proxy:
            environment.update({"HTTP_PROXY": self.proxy, "HTTPS_PROXY": self.proxy, "http_proxy": self.proxy, "https_proxy": self.proxy})
        return environment

    @property
    def micromamba_path(self) -> Path:
        return self.prefix / "bin" / ("micromamba.exe" if os.name == "nt" else "micromamba")

    def _offline_asset(self, asset_name: str, expected_sha256: str) -> Path:
        if not self.offline:
            raise InstallerError("未配置离线包目录")
        if not isinstance(expected_sha256, str) or len(expected_sha256.removeprefix("sha256:")) != 64:
            raise InstallerError(f"下载清单没有为离线资产固定有效 SHA256：{asset_name}")
        candidates = [self.offline / "cache" / asset_name, self.offline / asset_name]
        for path in candidates:
            if not path.is_file():
                continue
            # The checksum beside an offline asset is not a trust anchor: an
            # altered bundle could replace both files. Verify against the
            # pinned digest shipped in AutoGMX's download manifest instead.
            verify_sha256(path, expected_sha256)
            return path
        raise InstallerError(f"离线包中不存在资产：{asset_name}")

    def bootstrap_micromamba(self) -> Path:
        target = self.micromamba_path
        manifest = load_manifest()
        spec = manifest["artifacts"]["micromamba"]
        asset_name = spec["assets"].get(micromamba_platform_tag())
        if not asset_name:
            raise InstallerError(f"下载清单没有当前平台资产：{micromamba_platform_tag()}")
        expected = spec.get("sha256", {}).get(asset_name)
        if not isinstance(expected, str) or len(expected) != 64:
            raise InstallerError(f"Micromamba 缺少有效 SHA-256：{asset_name}")
        if target.is_file() and sha256_file(target) == expected and self._micromamba_usable(target):
            return target
        bundled = bundled_micromamba_asset(self.project_root, asset_name, expected)
        if bundled:
            LOG.info("使用安装包内置且已通过 SHA256 校验的 Micromamba：%s", bundled)
            source = bundled
        elif self.offline:
            source = self._offline_asset(asset_name, expected)
        else:
            url = f"https://github.com/mamba-org/micromamba-releases/releases/download/{spec['version']}/{asset_name}"
            source = self.downloader.download(url, asset_name, expected)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f"micromamba-new-{uuid.uuid4().hex[:12]}{target.suffix}")
        try:
            shutil.copy2(source, staged)
            if os.name != "nt":
                staged.chmod(staged.stat().st_mode | 0o755)
            result = run_command([staged, "--no-rc", "--version"], env=self._command_env(), timeout=20, check=True)
            if not result.stdout.strip() and not result.stderr.strip():
                raise InstallerError("Micromamba 引导后没有返回版本信息")
            replace_with_windows_retry(staged, target)
        finally:
            staged.unlink(missing_ok=True)
        return target

    def _micromamba_usable(self, executable: Path) -> bool:
        result = run_command([executable, "--no-rc", "--version"], env=self._command_env(), timeout=20)
        match = re.search(r"(\d+)\.(\d+)", result.stdout + result.stderr)
        return bool(result.ok and match and int(match.group(1)) >= 2)

    @staticmethod
    def _is_package_cache_error(error: BaseException) -> bool:
        detail = str(error).lower()
        signatures = (
            "package cache error",
            "invalid package cache",
            "cannot find a valid extracted directory cache",
            "corrupt package cache",
        )
        if any(signature in detail for signature in signatures):
            return True
        mentions_cache_path = any(
            marker in detail
            for marker in ("\\pkgs\\", "/pkgs/", "conda-pkgs")
        )
        return (
            "remove_all: the directory is not empty" in detail
            and mentions_cache_path
        ) or (
            "error when extracting package" in detail
            and mentions_cache_path
        )

    @staticmethod
    def _is_non_conda_prefix_error(error: BaseException) -> bool:
        detail = str(error).lower()
        return (
            "non-conda folder exists at prefix" in detail
            or "non-conda folder exists" in detail
        )

    @staticmethod
    def _is_lock_or_access_error(error: BaseException) -> bool:
        detail = str(error).lower()
        signatures = (
            "permission denied",
            "access is denied",
            "being used by another process",
            "process cannot access",
            "sharing violation",
            "winerror 5",
            "winerror 32",
            "winerror 145",
            "directory not empty",
        )
        return any(signature in detail for signature in signatures)

    @staticmethod
    def _remove_private_tree(path: Path, allowed_parent: Path) -> None:
        resolved = path.resolve()
        parent = allowed_parent.resolve()
        if resolved == parent or parent not in resolved.parents:
            raise InstallerError(f"拒绝清理私有目录范围以外的路径：{resolved}")
        if resolved.exists():
            try:
                robust_rmtree(resolved)
            except OSError as exc:
                raise InstallerError(
                    f"无法完整清理 AutoGMX 私有目录 {resolved}：{exc}。"
                    "请关闭正在使用该环境的 AutoGMX/Python 进程后重试。"
                ) from exc
        if resolved.exists():
            raise InstallerError(
                f"清理操作结束后目录仍然存在：{resolved}。"
                "为避免 Micromamba 在残留目录中继续安装，已停止本次操作。"
            )

    @property
    def environment_state(self) -> dict[str, object]:
        """Structured latest classification for the installer/UI."""
        payload = dict(self.last_environment_state)
        payload["last_action"] = self.last_action
        payload["quarantined_paths"] = list(self.quarantined_paths)
        initial = dict(self.initial_environment_state)
        payload["initial_classification"] = initial.get("classification")
        payload["initial_detail"] = initial.get("detail")
        return payload

    def _set_environment_state(
        self,
        classification: str,
        *,
        action: str | None = None,
        detail: str = "",
        owned: bool = False,
        record_matches: bool = False,
        python_present: bool = False,
        conda_history_present: bool = False,
        probe_ok: bool = False,
        quarantine_path: Path | str | None = None,
    ) -> dict[str, object]:
        if classification not in ENVIRONMENT_STATES:
            raise ValueError(f"未知环境状态：{classification}")
        if action is not None:
            self.last_action = action
        self.last_environment_state = {
            "classification": classification,
            "environment_prefix": str(self.env_prefix),
            "owned": bool(owned),
            "record_matches": bool(record_matches),
            "python_present": bool(python_present),
            "conda_history_present": bool(conda_history_present),
            "probe_ok": bool(probe_ok),
            "detail": str(detail),
            "quarantine_path": str(quarantine_path) if quarantine_path else None,
        }
        return self.environment_state

    def _read_environment_record(self) -> dict:
        if not self.environment_record_path.is_file():
            return {}
        try:
            payload = json.loads(self.environment_record_path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            return {}

    def _record_owns_environment(self, payload: dict | None = None) -> bool:
        """Whether AutoGMX has an exact durable claim on this prefix."""
        payload = payload if payload is not None else self._read_environment_record()
        recorded = str(payload.get("environment_prefix") or "")
        if not recorded or payload.get("status") not in {"IN_PROGRESS", "PASS", "FAIL"}:
            return False
        legacy_fingerprint = str(payload.get("fingerprint") or "")
        legacy_owned = bool(
            payload.get("schema_version") in {None, 1}
            and re.fullmatch(r"[0-9a-fA-F]{64}", legacy_fingerprint)
        )
        if (
            payload.get("ownership") != "autogmx"
            and not legacy_owned
            and not self._environment_path_is_strictly_private()
        ):
            return False
        try:
            return Path(recorded).expanduser().resolve() == self.env_prefix.resolve()
        except (OSError, RuntimeError):
            return False

    def _environment_path_is_strictly_private(self) -> bool:
        """Only the reserved ``<runtime>/envs/*`` tree is implicitly disposable."""
        try:
            reserved = (self.prefix / "envs").resolve()
            selected = self.env_prefix.resolve()
        except (OSError, RuntimeError):
            return False
        return selected != reserved and reserved in selected.parents

    def _probe_environment_capabilities(self) -> CommandResult:
        result = self.run_environment_python(["-c", _CAPABILITY_PROBE], timeout=90)
        if not result.ok:
            detail = (result.stderr or result.stdout or "未返回错误详情").strip()[-1200:]
            LOG.warning(
                "私有 Python 环境能力检查失败（退出码 %s）：%s",
                result.returncode,
                detail,
            )
        return result

    def run_environment_python(
        self, args: list[str], *, timeout: int, cancel_file: Path | None = None,
    ) -> CommandResult:
        """Run the recorded interpreter directly, without a Conda shell or bootstrap."""
        AnalysisEnvironmentCancelled.check(cancel_file)
        python = self.env_prefix / ("python.exe" if os.name == "nt" else "bin/python")
        command = [str(python), "-I", "-B", *args]
        if not python.is_file():
            return CommandResult(
                command, 127, "", f"找不到私有环境 Python：{python}",
            )
        return run_command(command, env=self._environment_python_env(python), timeout=timeout)

    def _environment_python_env(self, python: Path) -> dict[str, str]:
        directories = [python.parent]
        if os.name == "nt":
            directories.extend(self.env_prefix / name for name in (
                "Scripts", "Library/bin", "Library/usr/bin", "Library/mingw-w64/bin",
            ))
        environment = self._command_env()
        environment["PATH"] = os.pathsep.join(
            [str(path) for path in directories if path.is_dir()] + [os.environ.get("PATH", "")]
        )
        return environment

    def inspect_environment(self, fingerprint: str) -> dict[str, object]:
        """Classify the selected prefix without mutating it."""
        payload = self._read_environment_record()
        owned = self._environment_path_is_strictly_private() or self._record_owns_environment(payload)
        if not self.env_prefix.exists():
            return self._set_environment_state(
                "absent", action="inspect",
                detail="目标私有环境尚不存在，将执行全新创建。",
                owned=owned,
            )

        python = self.env_prefix / ("python.exe" if os.name == "nt" else "bin/python")
        history = self.env_prefix / "conda-meta" / "history"
        python_present = python.is_file()
        history_present = history.is_file()
        try:
            recorded_prefix_matches = bool(
                str(payload.get("environment_prefix") or "")
                and Path(str(payload["environment_prefix"])).expanduser().resolve()
                == self.env_prefix.resolve()
            )
        except (OSError, RuntimeError, KeyError, TypeError, ValueError):
            recorded_prefix_matches = False
        record_matches = bool(
            payload.get("status") == "PASS"
            and payload.get("fingerprint") == fingerprint
            and recorded_prefix_matches
        )

        if not (python_present and history_present):
            kind = "AutoGMX 上次安装留下的不完整目录" if owned else "未证实归 AutoGMX 所有的目录"
            return self._set_environment_state(
                "incomplete-or-foreign", action="inspect",
                detail=(
                    f"检测到{kind}：Python={python_present}，"
                    f"conda-meta/history={history_present}。"
                ),
                owned=owned,
                record_matches=record_matches,
                python_present=python_present,
                conda_history_present=history_present,
            )

        if not owned:
            return self._set_environment_state(
                "incomplete-or-foreign", action="inspect",
                detail=(
                    "目标目录看起来是 Conda 环境，但没有 AutoGMX 所有权记录；"
                    "为保护用户环境，不会复用、修改或删除它。"
                ),
                owned=False,
                record_matches=record_matches,
                python_present=True,
                conda_history_present=True,
            )

        probe = self._probe_environment_capabilities()
        probe_detail = (probe.stderr or probe.stdout or "").strip()[-1200:]
        if probe.ok and record_matches:
            return self._set_environment_state(
                "reusable", action="reuse",
                detail="环境定义、所有权记录和实际 Python/GUI/科学依赖探针均通过。",
                owned=True,
                record_matches=True,
                python_present=True,
                conda_history_present=True,
                probe_ok=True,
            )
        reason = (
            "环境能力探针未通过"
            if not probe.ok else
            "环境可运行，但依赖指纹或 PASS 记录与当前版本不一致"
        )
        if probe_detail:
            reason += f"：{probe_detail}"
        return self._set_environment_state(
            "repairable-conda", action="inspect",
            detail=reason,
            owned=True,
            record_matches=record_matches,
            python_present=True,
            conda_history_present=True,
            probe_ok=probe.ok,
        )

    def _quarantine_environment(self, *, reason: str) -> Path:
        """Atomically free an owned prefix; never touch an unowned directory."""
        payload = self._read_environment_record()
        owned = self._environment_path_is_strictly_private() or self._record_owns_environment(payload)
        if not owned:
            self._set_environment_state(
                "incomplete-or-foreign", action="refuse-foreign",
                detail=(
                    f"{reason}；目录没有可验证的 AutoGMX 所有权记录，"
                    "已拒绝隔离或删除。请选择空目录。"
                ),
            )
            raise InstallerError(str(self.last_environment_state["detail"]))
        if not self.env_prefix.exists():
            raise InstallerError(f"准备隔离环境时目标已经消失：{self.env_prefix}")

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        quarantine: Path | None = None
        for index in range(100):
            suffix = f".autogmx-quarantine-{stamp}" + (f"-{index}" if index else "")
            candidate = self.env_prefix.with_name(self.env_prefix.name + suffix)
            if not candidate.exists():
                quarantine = candidate
                break
        if quarantine is None:
            raise InstallerError(f"无法为损坏环境选择唯一隔离目录：{self.env_prefix}")
        try:
            replace_with_windows_retry(self.env_prefix, quarantine)
        except OSError as exc:
            self._set_environment_state(
                "corrupt-locked", action="stop-corrupt-locked",
                detail=(
                    f"无法隔离损坏环境 {self.env_prefix}：{exc}。"
                    "该目录可能仍被 AutoGMX、Python、杀毒软件或索引程序占用；"
                    "已停止安装，未继续写入残留前缀。"
                ),
                owned=True,
            )
            raise InstallerError(str(self.last_environment_state["detail"])) from exc
        if self.env_prefix.exists() or not quarantine.exists():
            self._set_environment_state(
                "corrupt-locked", action="stop-corrupt-locked",
                detail=(
                    f"隔离操作后无法确认原前缀已释放：{self.env_prefix}。"
                    "已停止安装，避免继续写入不确定目录。"
                ),
                owned=True,
                quarantine_path=quarantine,
            )
            raise InstallerError(str(self.last_environment_state["detail"]))
        self.quarantined_paths.append(str(quarantine))
        self._set_environment_state(
            "absent", action="quarantine",
            detail=f"{reason}；旧目录已安全隔离，原前缀已释放。",
            owned=True,
            quarantine_path=quarantine,
        )
        return quarantine

    def _repair_package_cache(self) -> None:
        LOG.warning("检测到损坏的 Micromamba 私有包缓存；正在清理缓存：%s", self.package_cache)
        try:
            self._assert_package_cache_private()
            self._remove_private_tree(self.package_cache, self.package_cache.parent)
            ensure_private_directory(self.package_cache)
        except (InstallerError, OSError) as exc:
            raise InstallerError(
                f"无法自动清理损坏缓存 {self.package_cache}：{exc}。"
                "请关闭占用该目录的程序后重新安装。"
            ) from exc

    def _repair_package_cache_only(self) -> None:
        """Clear a corrupt private package cache without deleting a working env."""
        LOG.warning("环境依赖安装检测到损坏缓存；仅清理该 runtime 专属的用户短缓存后重试：%s", self.package_cache)
        try:
            self._assert_package_cache_private()
            self._remove_private_tree(self.package_cache, self.package_cache.parent)
            ensure_private_directory(self.package_cache)
        except (InstallerError, OSError) as exc:
            raise InstallerError(
                f"无法清理损坏的私有包缓存 {self.package_cache}：{exc}。"
                "请关闭占用该目录的程序后重试分析环境修复。"
            ) from exc

    @property
    def environment_record_path(self) -> Path:
        return self.prefix / "install" / "python-environment.json"

    @property
    def environment_operation_lock_path(self) -> Path:
        return self.prefix / "install" / "environment-operation.lock"

    @contextmanager
    def _environment_mutation_lock(self, operation: str):
        """Prevent two installers from mutating one Conda prefix concurrently."""
        path = self.environment_operation_lock_path
        path.parent.mkdir(parents=True, exist_ok=True)
        # Never use append mode here: on Windows an append-mode write ignores
        # seek(0), which concatenated one owner JSON after another and made a
        # released lock look permanently occupied/corrupt.
        handle = path.open("r+b" if path.exists() else "w+b")
        locked = False
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except (OSError, BlockingIOError) as exc:
                try:
                    handle.seek(0)
                    owner = handle.read(1024).decode("utf-8", errors="replace").strip("\0\r\n ")
                except OSError:
                    owner = ""
                detail = f"；当前记录：{owner}" if owner else ""
                raise InstallerError(
                    "另一个 AutoGMX 安装或环境修复正在运行。请等待它结束，"
                    f"不要同时重复启动安装器。锁文件：{path}{detail}"
                ) from exc

            payload = json.dumps(
                {
                    "pid": os.getpid(),
                    "operation": operation,
                    "started_utc": datetime.now(timezone.utc).isoformat(),
                    "environment_prefix": str(self.env_prefix),
                },
                ensure_ascii=False,
            ).encode("utf-8")
            handle.seek(0)
            handle.write(payload)
            handle.truncate()
            handle.flush()
            handle.seek(0)
            yield
        finally:
            if locked:
                try:
                    handle.seek(0)
                    handle.write(b"\0")
                    handle.truncate(1)
                    handle.flush()
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    LOG.warning("无法正常释放环境操作锁：%s", path)
            handle.close()

    def _environment_fingerprint(self, env_file: Path, *, include_gromacs: bool) -> str:
        digest = hashlib.sha256()
        digest.update(f"include_gromacs={include_gromacs}\n".encode("ascii"))
        for path in (env_file, self.project_root / "pyproject.toml"):
            digest.update(path.name.encode("utf-8"))
            digest.update(b"\0")
            if path.is_file():
                digest.update(path.read_bytes())
            else:
                # Bootstrap/unit-test source trees may intentionally omit the
                # optional package metadata.  Its absence is still part of the
                # fingerprint and therefore cannot be confused with a later
                # tree that adds pyproject.toml.
                digest.update(b"<missing>")
            digest.update(b"\0")
        return digest.hexdigest()

    def _write_environment_record(
        self,
        status: str,
        *,
        fingerprint: str,
        env_file: Path,
        include_gromacs: bool,
        detail: str,
    ) -> None:
        path = self.environment_record_path
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 2,
            "status": status,
            "checked_utc": datetime.now(timezone.utc).isoformat(),
            "fingerprint": fingerprint,
            "environment_file": str(env_file),
            "environment_prefix": str(self.env_prefix),
            "include_gromacs": include_gromacs,
            "detail": detail,
            "ownership": (
                "autogmx" if bool(self.last_environment_state.get("owned")) else "unowned"
            ),
            "environment_state": self.environment_state,
            "last_action": self.last_action,
        }
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)

    def _resolved_gromacs_environment(
        self, acceleration: str, gromacs_version: str = "auto",
    ) -> Path:
        """Materialize an auditable CPU/CUDA-specific environment definition."""
        source = self.project_root / "environment.yml"
        if not source.is_file():
            raise InstallerError(f"环境定义不存在：{source}")
        match_spec = gromacs_conda_match_spec(acceleration, gromacs_version)
        text = source.read_text(encoding="utf-8")
        pattern = r"(?m)^(\s*-\s*)gromacs>=2020,<2027\s*$"
        resolved, count = re.subn(pattern, rf'\1"{match_spec}"', text, count=1)
        if count != 1:
            raise InstallerError(
                f"无法在 {source} 中定位唯一的 GROMACS 依赖；拒绝安装未明确 CPU/CUDA 构建的环境。"
            )
        safe_version = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(gromacs_version or "auto"))
        path = self.prefix / "install" / f"environment-gromacs-{safe_version}-{acceleration}.yml"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_text(encoding="utf-8") != resolved:
            path.write_text(resolved, encoding="utf-8")
        return path

    def _online_solver_args(self) -> tuple[str, ...]:
        return ("--no-rc", *ONLINE_SOLVER_ARGS) if os.name == "nt" else ONLINE_SOLVER_ARGS

    def _run_environment_solver(self, command: list[str], *, timeout: int = 3600) -> None:
        try:
            run_command(command, env=self._command_env(), timeout=timeout, check=True)
        except InstallerError as exc:
            detail = str(exc).lower()
            if any(word in detail for word in ("no space left on device", "disk full", "winerror 112")):
                raise InstallerError(
                    f"安装卷空间不足。环境目录：{self.env_prefix}；包缓存：{self.package_cache}。"
                    "请选择有足够剩余空间的短安装路径后重试。\n" + str(exc)
                ) from exc
            if "failed to fetch shard index" in detail or (
                "does not exist (perhaps a typo or a missing channel)" in detail
                and "pip" in detail and "python" in detail
            ):
                raise InstallerError(
                    f"无法取得完整的 conda-forge 软件包索引。安装器已尝试重新获取索引，"
                    f"请检查网络或在安装界面填写代理。软件源：{CONDA_FORGE_URL}；"
                    f"包缓存：{self.package_cache}。\n" + str(exc)
                ) from exc
            raise

    def _create_environment_command(self, micromamba: Path, env_file: Path) -> list[str]:
        if self.offline:
            return [
                str(micromamba), "create", "-y", "--offline",
                "-r", str(self.mamba_root), "-p", str(self.env_prefix),
                "-f", str(env_file),
            ]
        return [
            str(micromamba), "create", "-y",
            "-r", str(self.mamba_root), "-p", str(self.env_prefix),
            "-f", str(env_file),
            *self._online_solver_args(),
        ]

    def _repair_environment_command(self, micromamba: Path, env_file: Path) -> list[str]:
        command = [
            str(micromamba), "install", "-y",
            "-r", str(self.mamba_root), "-p", str(self.env_prefix),
            "-f", str(env_file),
        ]
        if self.offline:
            command.insert(3, "--offline")
        else:
            command += self._online_solver_args()
        return command

    def _install_project_and_verify(self, *, action: str) -> None:
        """Reinstall AutoGMX and probe imports in one environment-Python process."""
        python = self.env_prefix / ("python.exe" if os.name == "nt" else "bin/python")
        install_args = [
            "-m", "pip", "install", "--no-deps", "--no-build-isolation",
            "-e", str(self.project_root),
        ]
        code = (
            "import subprocess,sys; "
            f"subprocess.check_call([sys.executable]+{json.dumps(install_args)}); "
            + _CAPABILITY_PROBE
        )
        try:
            result = run_command(
                [python, "-I", "-c", code, *install_args[3:]],
                env=self._environment_python_env(python),
                timeout=600,
                check=True,
            )
            if not result.ok:
                raise InstallerError(
                    (result.stderr or result.stdout or "环境复测命令失败").strip()[-1600:]
                )
        except InstallerError as exc:
            self._set_environment_state(
                "repairable-conda", action=action,
                detail=f"重装 AutoGMX 并复测环境能力失败：{str(exc)[-1600:]}",
                owned=True,
                python_present=python.is_file(),
                conda_history_present=(self.env_prefix / "conda-meta" / "history").is_file(),
            )
            raise _EnvironmentProbeError(str(self.last_environment_state["detail"])) from exc
        self._set_environment_state(
            "reusable", action=action,
            detail="AutoGMX 已在私有环境中重装，Python/GUI/科学依赖复测通过。",
            owned=True,
            record_matches=True,
            python_present=True,
            conda_history_present=True,
            probe_ok=True,
        )

    def _repair_conda_environment(self, micromamba: Path, env_file: Path) -> None:
        """Repair a structurally valid owned Conda env before considering rebuild."""
        self._set_environment_state(
            "repairable-conda", action="repair-in-place",
            detail="使用当前环境定义原位补齐/修复 AutoGMX 私有 Conda 环境。",
            owned=True,
            python_present=True,
            conda_history_present=True,
        )
        command = self._repair_environment_command(micromamba, env_file)
        try:
            with _operation_heartbeat("Micromamba 正在修复 Python/分析环境"):
                self._run_environment_solver(command)
        except InstallerError as exc:
            if not self._is_package_cache_error(exc):
                raise
            self._repair_package_cache_only()
            with _operation_heartbeat("Micromamba 清理缓存后正在重试环境修复"):
                self._run_environment_solver(command)
        self._install_project_and_verify(action="repair-in-place")
        self.export_lock(micromamba)

    def _run_fresh_create(
        self,
        micromamba: Path,
        env_file: Path,
        *,
        fingerprint: str,
        include_gromacs: bool,
    ) -> None:
        """Create once, with one classified recovery for a newly occupied prefix."""
        self._set_environment_state(
            "absent", action="fresh-create",
            detail="正在全新创建 AutoGMX 私有 Conda 环境。",
            owned=True,
        )
        self._write_environment_record(
            "IN_PROGRESS", fingerprint=fingerprint, env_file=env_file,
            include_gromacs=include_gromacs,
            detail="正在创建私有 Python/科学计算环境。",
        )
        command = self._create_environment_command(micromamba, env_file)
        try:
            with _operation_heartbeat("Micromamba 正在创建 Python/分析环境"):
                self._run_environment_solver(command)
        except InstallerError as first_error:
            recover_non_conda = self._is_non_conda_prefix_error(first_error)
            recover_cache = self._is_package_cache_error(first_error) and not self.offline
            if not (recover_non_conda or recover_cache):
                raise
            state = self.inspect_environment(fingerprint)
            reason = (
                "Micromamba 报告目标是 Non-conda folder"
                if recover_non_conda else
                "Micromamba 报告私有包缓存损坏并留下了部分环境"
            )
            if self.env_prefix.exists():
                if not bool(state.get("owned")):
                    raise InstallerError(
                        f"Micromamba 创建失败后无法安全接管目标目录：{first_error}"
                    ) from first_error
                self._quarantine_environment(reason=reason)
            elif recover_non_conda:
                raise InstallerError(
                    f"Micromamba 报告 Non-conda prefix，但目标目录不存在：{self.env_prefix}"
                ) from first_error
            if recover_cache:
                self._repair_package_cache()
            self.last_action = (
                "recover-non-conda-once" if recover_non_conda
                else "recover-package-cache-once"
            )
            self._write_environment_record(
                "IN_PROGRESS", fingerprint=fingerprint, env_file=env_file,
                include_gromacs=include_gromacs,
                detail=f"{reason}；完成分类与隔离后仅重试一次。",
            )
            with _operation_heartbeat("Micromamba 完成安全恢复后正在重试创建环境"):
                self._run_environment_solver(command)
        self._install_project_and_verify(action=self.last_action)
        self.export_lock(micromamba)

    def reset_environment_for_variant_retry(self) -> None:
        """Isolate only the selected AutoGMX private env before CPU fallback."""
        if self.env_prefix.exists():
            self._quarantine_environment(reason="CUDA 变体失败，准备回退 CPU 变体")
        self._clean_rebuild_required = False

    def create_environment(
        self, *, include_gromacs: bool = True, gromacs_acceleration: str = "cpu",
        gromacs_version: str = "auto",
    ) -> Path:
        with self._environment_mutation_lock("创建或修复 AutoGMX Python 环境"):
            return self._create_environment_unlocked(
                include_gromacs=include_gromacs,
                gromacs_acceleration=gromacs_acceleration,
                gromacs_version=gromacs_version,
            )

    def _create_environment_unlocked(
        self, *, include_gromacs: bool = True, gromacs_acceleration: str = "cpu",
        gromacs_version: str = "auto",
    ) -> Path:
        if include_gromacs:
            env_file = self._resolved_gromacs_environment(
                gromacs_acceleration, gromacs_version,
            )
        elif os.name == "nt":
            # AmberTools/Antechamber has no supported conda-forge win-64
            # build. Automatic ACPYPE jobs use the separately verified WSL env.
            env_file = self.project_root / "environment-python-win.yml"
        else:
            env_file = self.project_root / "environment-python.yml"
        if not env_file.is_file():
            raise InstallerError(f"环境定义不存在：{env_file}")
        fingerprint = self._environment_fingerprint(env_file, include_gromacs=include_gromacs)
        state = self.inspect_environment(fingerprint)
        # Preserve the first read-only classification for the progress UI and
        # installation record.  Subsequent repair/create probes correctly end
        # in ``reusable``, but that final state must not be mislabeled as the
        # state seen before installation started.
        if not self.initial_environment_state:
            self.initial_environment_state = dict(state)
        if state["classification"] == "reusable":
            LOG.info("复用已记录且环境定义未变化的私有 Python 环境：%s", self.env_prefix)
            return self.env_prefix

        if os.name == "nt" and not str(self.package_cache).isascii():
            raise InstallerError(
                f"Micromamba 无法可靠读取含非 ASCII 字符的包缓存路径：{self.package_cache}。"
                "请在安装界面将 AutoGMX 位置设为短英文路径，例如 D:\\AutoGMX。"
            )
        ok, _projected, message = windows_path_budget(self.prefix, self.package_cache)
        if not ok:
            raise InstallerError(message)
        ensure_private_directory(self.package_cache)
        if os.name == "nt":
            free_gib = shutil.disk_usage(self.package_cache).free / 1024 ** 3
            LOG.info("Micromamba 包缓存：%s；可用空间 %.1f GiB", self.package_cache, free_gib)
            if free_gib < 5:
                LOG.warning("首次安装可能需要数 GiB 空间。可在安装界面选择另一块盘的短路径。")
        if (
            state["classification"] == "incomplete-or-foreign"
            and not bool(state.get("owned"))
        ):
            self.last_action = "refuse-foreign"
            message = (
                f"{state.get('detail')} 目标：{self.env_prefix}。"
                "请选择空的 AutoGMX 安装目录；现有用户 Python/Conda 环境未被修改。"
            )
            self._write_environment_record(
                "FAIL", fingerprint=fingerprint, env_file=env_file,
                include_gromacs=include_gromacs, detail=message,
            )
            raise InstallerError(message)
        micromamba = self.bootstrap_micromamba()
        if self.offline:
            offline_root = self.offline / "mamba-root"
            if not offline_root.is_dir():
                raise InstallerError(f"离线包缺少 Conda 缓存：{offline_root}")
            shutil.copytree(offline_root, self.mamba_root, dirs_exist_ok=True)

        try:
            classification = str(state["classification"])
            if classification == "repairable-conda":
                self._write_environment_record(
                    "IN_PROGRESS", fingerprint=fingerprint, env_file=env_file,
                    include_gromacs=include_gromacs,
                    detail="检测到合法 Conda 环境缺失能力；优先执行原位修复。",
                )
                try:
                    self._repair_conda_environment(micromamba, env_file)
                except InstallerError as repair_error:
                    can_rebuild = (
                        isinstance(repair_error, _EnvironmentProbeError)
                        or self._is_non_conda_prefix_error(repair_error)
                    )
                    if not can_rebuild:
                        if self._is_lock_or_access_error(repair_error):
                            self._set_environment_state(
                                "corrupt-locked", action="stop-corrupt-locked",
                                detail=(
                                    f"原位修复失败且疑似文件占用/权限错误：{repair_error}。"
                                    "为保留已有环境并避免破坏用户软件，已停止本次安装。"
                                ),
                                owned=True,
                                python_present=True,
                                conda_history_present=True,
                            )
                        raise
                    LOG.warning(
                        "AutoGMX 私有 Conda 环境原位修复后仍不可用；"
                        "将隔离该环境并全新创建一次：%s", repair_error,
                    )
                    self.inspect_environment(fingerprint)
                    self._quarantine_environment(
                        reason="合法 Conda 环境原位修复后仍未通过能力检查",
                    )
                    self._run_fresh_create(
                        micromamba, env_file, fingerprint=fingerprint,
                        include_gromacs=include_gromacs,
                    )
            elif classification == "incomplete-or-foreign":
                if not bool(state.get("owned")):
                    self.last_action = "refuse-foreign"
                    raise InstallerError(
                        f"{state.get('detail')} 目标：{self.env_prefix}。"
                        "请选择空的 AutoGMX 安装目录；现有用户 Python/Conda 环境未被修改。"
                    )
                self._quarantine_environment(reason="检测到 AutoGMX 上次遗留的不完整环境")
                self._run_fresh_create(
                    micromamba, env_file, fingerprint=fingerprint,
                    include_gromacs=include_gromacs,
                )
            elif classification == "absent":
                self._run_fresh_create(
                    micromamba, env_file, fingerprint=fingerprint,
                    include_gromacs=include_gromacs,
                )
            elif classification == "corrupt-locked":
                raise InstallerError(str(state.get("detail") or "私有环境损坏且被占用。"))
            else:
                raise InstallerError(f"无法处理私有环境状态：{classification}")

            self._write_environment_record(
                "PASS", fingerprint=fingerprint, env_file=env_file,
                include_gromacs=include_gromacs,
                detail=(
                    "私有 Python 环境已通过能力检查并完成可复现锁定；"
                    f"动作：{self.last_action}。"
                ),
            )
            return self.env_prefix
        except (InstallerError, OSError) as exc:
            if isinstance(exc, OSError) or self._is_lock_or_access_error(exc):
                if self.env_prefix.exists() and bool(
                    self._environment_path_is_strictly_private()
                    or self._record_owns_environment()
                ):
                    self._set_environment_state(
                        "corrupt-locked", action="stop-corrupt-locked",
                        detail=(
                            f"环境处理因文件占用或权限问题停止：{exc}。"
                            "请关闭 AutoGMX/Python 进程后重试；未触碰外部 GROMACS 或用户 Python。"
                        ),
                        owned=True,
                        python_present=(
                            self.env_prefix / ("python.exe" if os.name == "nt" else "bin/python")
                        ).is_file(),
                        conda_history_present=(
                            self.env_prefix / "conda-meta" / "history"
                        ).is_file(),
                    )
            try:
                self._write_environment_record(
                    "FAIL", fingerprint=fingerprint, env_file=env_file,
                    include_gromacs=include_gromacs, detail=str(exc)[-2000:],
                )
            except OSError:
                LOG.debug("无法写入私有环境失败记录", exc_info=True)
            raise

    def run_in_environment(
        self,
        args: list[str],
        *,
        timeout: int = 120,
        check: bool = False,
        bootstrap: bool = True,
        micromamba: str | Path | None = None,
        cancel_file: Path | None = None,
    ):
        executable = Path(micromamba).expanduser() if micromamba else self.micromamba_path
        if bootstrap and micromamba is None:
            executable = self.bootstrap_micromamba()
        elif not executable.is_file():
            command = [str(executable), "run", "-p", str(self.env_prefix), *args]
            return CommandResult(command, 127, "", f"已有环境检查失败：找不到 Micromamba：{executable}")
        AnalysisEnvironmentCancelled.check(cancel_file)
        return run_command([executable, "run", "-p", self.env_prefix, *args], env=self._command_env(), timeout=timeout, check=check)

    def install_conda_packages(
        self,
        packages: list[str],
        *,
        micromamba: str | Path | None = None,
        timeout: int = 3600,
        cancel_file: Path | None = None,
    ) -> None:
        AnalysisEnvironmentCancelled.check(cancel_file)
        with self._environment_mutation_lock("安装或修复分析依赖"):
            AnalysisEnvironmentCancelled.check(cancel_file)
            self._install_conda_packages_unlocked(
                packages,
                micromamba=micromamba,
                timeout=timeout,
                cancel_file=cancel_file,
            )

    def _install_conda_packages_unlocked(
        self,
        packages: list[str],
        *,
        micromamba: str | Path | None = None,
        timeout: int = 3600,
        cancel_file: Path | None = None,
    ) -> None:
        """Install/repair packages inside only AutoGMX's recorded private env."""
        requested = [str(item).strip() for item in packages if str(item).strip()]
        if not requested:
            return
        python = self.env_prefix / ("python.exe" if os.name == "nt" else "bin/python")
        history = self.env_prefix / "conda-meta" / "history"
        if not python.is_file() or not history.is_file():
            raise InstallerError(
                f"分析环境修复前未找到完整 AutoGMX 私有环境：{self.env_prefix}。"
                "请先执行完整安装。"
            )
        executable = (
            Path(micromamba).expanduser().resolve()
            if micromamba else self.bootstrap_micromamba()
        )
        if not executable.is_file():
            raise InstallerError(f"找不到用于修复分析环境的 Micromamba：{executable}")
        self._assert_package_cache_private()
        ensure_private_directory(self.package_cache)
        command = [
            str(executable), "install", "-y", "-r", str(self.mamba_root),
            "-p", str(self.env_prefix), "--freeze-installed",
            *self._online_solver_args(), *requested,
        ]
        try:
            with _operation_heartbeat("Micromamba 正在安装缺失的分析依赖"):
                AnalysisEnvironmentCancelled.check(cancel_file)
                run_command(command, env=self._command_env(), timeout=timeout, check=True)
        except InstallerError as exc:
            if not self._is_package_cache_error(exc) or AnalysisEnvironmentCancelled.requested(cancel_file):
                raise
            self._repair_package_cache_only()
            with _operation_heartbeat("Micromamba 清理缓存后正在重试分析依赖安装"):
                if AnalysisEnvironmentCancelled.requested(cancel_file):
                    raise
                run_command(command, env=self._command_env(), timeout=timeout, check=True)
        # The explicit lock describes the transaction that just committed.
        self.export_lock(executable)

    def export_lock(self, micromamba: Path | None = None) -> Path:
        executable = micromamba or self.bootstrap_micromamba()
        result = run_command([executable, "list", "-p", self.env_prefix, "--explicit"], env=self._command_env(), timeout=120, check=True)
        path = self.prefix / "install" / "environment-lock.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(result.stdout, encoding="utf-8")
        return path
