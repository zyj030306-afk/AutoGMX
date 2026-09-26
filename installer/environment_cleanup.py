"""Safely remove only an AutoGMX-owned private runtime environment."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .common import InstallerError, validate_private_directory
from .environment_manager import EnvironmentManager


_STALE_INSTALL_RECORDS = (
    "analysis-environment.json",
    "environment-lock.txt",
    "install-progress.json",
    "installation-report.html",
    "installation-report.json",
    "installation-report.md",
    "installation.json",
    "installer-state.json",
    "python-environment.json",
    "windows-gmx-proxy.json",
)

_DEFERRED_CLEANUP_CODE = r'''import os, shutil, sys, time
path = sys.argv[1]
if os.name == "nt" and not path.startswith("\\\\?\\"):
    path = "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
def retry(func, item, _exc):
    os.chmod(item, 0o700)
    func(item)
for _ in range(120):
    if not os.path.lexists(path):
        raise SystemExit(0)
    try:
        shutil.rmtree(path, onerror=retry)
    except OSError:
        pass
    if not os.path.lexists(path):
        raise SystemExit(0)
    time.sleep(1)
raise SystemExit(1)
'''


def _is_inside(path: Path, directory: Path) -> bool:
    resolved = path.resolve()
    parent = directory.resolve()
    return resolved == parent or parent in resolved.parents


def _installation_payload(prefix: Path) -> dict[str, object]:
    record = prefix / "install" / "installation.json"
    if not record.is_file():
        return {}
    try:
        payload = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _recorded_gromacs_is_private(command: str | None, targets: list[Path]) -> bool:
    """Return whether a recorded executable lives inside the removal scope."""
    if not command:
        return False
    try:
        candidate = Path(command).expanduser()
        if not candidate.is_absolute():
            return False
        return any(_is_inside(candidate, target) for target in targets)
    except (OSError, RuntimeError, ValueError):
        return False


def _recorded_gromacs_command(payload: dict[str, object]) -> str | None:
    """Return the real GROMACS command, not a disposable Windows proxy."""
    proxy = payload.get("windows_gmx_proxy")
    if isinstance(proxy, dict):
        linux_gromacs = str(proxy.get("linux_gromacs") or "").strip()
        if linux_gromacs:
            return linux_gromacs
    value = str(payload.get("gromacs_command") or "").strip()
    return value or None


def _pending_cleanup_path(target: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    for index in range(100):
        suffix = f".autogmx-delete-pending-{stamp}-{os.getpid()}"
        if index:
            suffix += f"-{index}"
        candidate = target.with_name(target.name + suffix)
        if not candidate.exists():
            return candidate
    raise InstallerError(f"无法为待清理目录生成唯一名称：{target}")


def _residual_preview(path: Path) -> list[str]:
    try:
        return [item.name for item in list(path.iterdir())[:12]]
    except OSError:
        return []


def _launch_deferred_cleanup(path: Path) -> int | None:
    """Retry an exact detached directory after this installer process exits."""
    options: dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        flags = 0
        for name in ("CREATE_NO_WINDOW", "DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP"):
            flags |= int(getattr(subprocess, name, 0))
        options["creationflags"] = flags
    try:
        process = subprocess.Popen(
            [sys.executable, "-c", _DEFERRED_CLEANUP_CODE, str(path)],
            **options,
        )
    except OSError:
        return None
    return int(process.pid)


def remove_old_private_environment(
    prefix: Path,
    project_root: Path,
    *,
    remove_package_cache: bool = True,
) -> dict[str, object]:
    """Remove AutoGMX's Python/Micromamba state while preserving scientific data.

    The operation deliberately does not remove GROMACS, WSL distributions,
    system/user Python, source trees, project folders, or the diagnostic logs.
    Unknown children of the runtime prefix are also preserved.
    """
    runtime = validate_private_directory(prefix, "旧 AutoGMX 运行环境目录")
    manager = EnvironmentManager(runtime, project_root)
    installation_payload = _installation_payload(runtime)
    gromacs_command = _recorded_gromacs_command(installation_payload)
    env_parent = manager.env_prefix.parent
    quarantines = list(env_parent.glob(manager.env_prefix.name + ".autogmx-quarantine-*"))
    targets = [
        manager.env_prefix,
        *quarantines,
        manager.mamba_root,
        runtime / "pkgs",  # v0.5.38 legacy long cache
        runtime / "bin",
        runtime / "cache",
        runtime / "self-test",
    ]
    if remove_package_cache:
        targets.append(manager.package_cache)
    pending_targets: list[Path] = []
    for target in targets:
        pending_targets.extend(sorted(
            target.parent.glob(target.name + ".autogmx-delete-pending-*"),
        ))
    installed_system = str(installation_payload.get("installed_system") or "").lower()
    private_gromacs = (
        installed_system != "linux"
        and _recorded_gromacs_is_private(gromacs_command, targets)
    )

    current_python = Path(sys.executable).resolve()
    removed: list[str] = []
    skipped: list[str] = []
    deferred_cleanup: list[dict[str, object]] = []
    with manager._environment_mutation_lock("卸载旧 AutoGMX 私有环境"):
        for target in [*targets, *pending_targets]:
            resolved = target.resolve()
            if _is_inside(current_python, resolved):
                raise InstallerError(
                    "当前安装器正在使用待删除的 Python 环境，无法安全卸载自身："
                    f"{current_python}。请关闭 AutoGMX，再从新源码包双击 AutoGMX.bat，"
                    "在可视安装器中执行“卸载旧环境”。"
                )

        pending_set = {item.resolve() for item in pending_targets}
        for target in dict.fromkeys(
            item.resolve() for item in [*pending_targets, *targets]
        ):
            if not target.exists():
                skipped.append(str(target))
                continue
            if target in pending_set:
                detached = target
            else:
                detached = _pending_cleanup_path(target)
                try:
                    os.replace(target, detached)
                except OSError as exc:
                    preview = _residual_preview(target)
                    raise InstallerError(
                        "无法隔离正在卸载的 AutoGMX 私有目录；它仍被进程占用或权限阻止："
                        f"{target}。残留项：{preview or ['无法读取']}。"
                        "请关闭 AutoGMX、Python 和 Micromamba 后重试。"
                    ) from exc
                removed.append(str(target))
            try:
                manager._remove_private_tree(detached, detached.parent)
            except InstallerError as exc:
                deferred_cleanup.append({
                    "path": str(detached),
                    "original_path": str(target),
                    "detail": str(exc),
                    "remaining_entries": _residual_preview(detached),
                    "cleanup_pid": _launch_deferred_cleanup(detached),
                })

        install_dir = runtime / "install"
        preserved_gromacs_record = install_dir / "gromacs-installation.json"
        if gromacs_command and not private_gromacs:
            preserved_payload = {
                key: installation_payload.get(key)
                for key in (
                    "schema_version", "mode", "installed_system", "wsl_distribution",
                    "environment_prefix", "gromacs_command", "gromacs_install_prefix",
                    "gromacs_ownership", "windows_gmx_proxy",
                )
            }
            preserved_payload["preserved_by_old_environment_removal_utc"] = (
                datetime.now(timezone.utc).isoformat()
            )
            temporary = preserved_gromacs_record.with_suffix(".json.tmp")
            temporary.write_text(
                json.dumps(preserved_payload, indent=2, ensure_ascii=False), encoding="utf-8",
            )
            os.replace(temporary, preserved_gromacs_record)
        elif preserved_gromacs_record.is_file():
            preserved_gromacs_record.unlink()
        for name in _STALE_INSTALL_RECORDS:
            path = install_dir / name
            if path.is_file():
                path.unlink()
                removed.append(str(path))

    report = {
        "schema_version": 1,
        "status": "PASS" if not deferred_cleanup else "PASS_WITH_DEFERRED_CLEANUP",
        "cleanup_complete": not deferred_cleanup,
        "removed_utc": datetime.now(timezone.utc).isoformat(),
        "runtime_prefix": str(runtime),
        "package_cache_removed": remove_package_cache,
        "removed": removed,
        "already_absent": skipped,
        "deferred_cleanup": deferred_cleanup,
        "recorded_gromacs": {
            "command": gromacs_command,
            "inside_removed_private_environment": private_gromacs,
            "status": "removed_with_private_environment" if private_gromacs else "preserved_or_not_recorded",
        },
        "preserved": {
            "gromacs_command": gromacs_command,
            "external_gromacs": True,
            "wsl_distributions": True,
            "system_and_user_python": True,
            "source_tree": str(project_root.resolve()),
            "simulation_projects": True,
            "diagnostic_logs": str(runtime / "logs"),
            "unknown_runtime_children": True,
            "gromacs_ownership_record": str(runtime / "install" / "gromacs-installation.json"),
        },
    }
    report_dir = runtime / "logs"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "old-environment-removal.json"
    temporary = report_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, report_path)
    report["report_path"] = str(report_path)
    return report
