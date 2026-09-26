"""Plan and remove only a GROMACS installation owned by AutoGMX."""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from .common import InstallerError, run_command, validate_private_directory
from .environment_manager import robust_rmtree


_OWNED_MODES = {"micromamba", "source"}
_PROTECTED_MODES = {"existing", "system", "docker", "wsl"}


def _load_record(prefix: Path) -> tuple[Path, dict[str, Any]]:
    install_dir = Path(prefix).expanduser().resolve() / "install"
    primary = install_dir / "installation.json"
    preserved = install_dir / "gromacs-installation.json"
    path = primary if primary.is_file() else preserved
    if not path.is_file():
        raise InstallerError(
            "没有找到 AutoGMX 安装记录或卸载旧环境时保留的 GROMACS 归属记录，"
            f"无法证明删除权限：{primary}"
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise InstallerError(f"AutoGMX 安装记录损坏，拒绝卸载 GROMACS：{path}") from exc
    if not isinstance(payload, dict):
        raise InstallerError(f"AutoGMX 安装记录格式无效，拒绝卸载 GROMACS：{path}")
    return path, payload


def _posix_inside(child: str, parent: str) -> bool:
    child_path = PurePosixPath(child)
    parent_path = PurePosixPath(parent)
    return child_path == parent_path or parent_path in child_path.parents


def _safe_posix_removal_scope(value: str) -> str:
    path = PurePosixPath(str(value))
    if not path.is_absolute():
        raise InstallerError(f"记录的 Linux GROMACS 目录不是绝对路径：{value}")
    parts = path.parts
    dangerous = {"/", "/home", "/mnt", "/usr", "/opt", "/var", "/etc"}
    normalized = str(path)
    if normalized in dangerous or len(parts) < 3:
        raise InstallerError(f"拒绝把系统级 Linux 目录作为 GROMACS 卸载范围：{path}")
    if len(parts) >= 3 and parts[:2] == ("/", "home") and len(parts) == 3:
        raise InstallerError(f"拒绝删除 Linux 用户主目录：{path}")
    if len(parts) >= 3 and parts[:2] == ("/", "mnt") and len(parts) < 4:
        raise InstallerError(f"拒绝删除 WSL 挂载盘根目录：{path}")
    return normalized


def _recorded_linux_gmx(payload: dict[str, Any]) -> str:
    proxy = payload.get("windows_gmx_proxy")
    if isinstance(proxy, dict) and str(proxy.get("linux_gromacs") or "").strip():
        return str(proxy["linux_gromacs"]).strip()
    return str(payload.get("gromacs_command") or "").strip()


def plan_gromacs_removal(
    prefix: Path,
    *,
    host_os: str | None = None,
) -> dict[str, Any]:
    """Return a read-only, fail-closed GROMACS removal plan."""
    runtime = validate_private_directory(prefix, "AutoGMX 运行环境目录")
    record_path, payload = _load_record(runtime)
    mode = str(payload.get("mode") or "").strip().lower()
    installed_system = str(payload.get("installed_system") or host_os or platform.system())
    ownership = payload.get("gromacs_ownership")
    ownership = ownership if isinstance(ownership, dict) else {}
    explicitly_owned = bool(ownership.get("owned_by_autogmx"))
    command = (
        _recorded_linux_gmx(payload)
        if installed_system.lower() == "linux" else
        str(payload.get("gromacs_command") or "").strip()
    )
    target = str(
        ownership.get("removal_scope")
        or payload.get("gromacs_install_prefix")
        or (payload.get("environment_prefix") if mode == "micromamba" else "")
        or ""
    ).strip()
    base = {
        "schema_version": 1,
        "record_path": str(record_path),
        "runtime_prefix": str(runtime),
        "mode": mode,
        "installed_system": installed_system,
        "gromacs_command": command or None,
        "target": target or None,
        "distribution": str(payload.get("wsl_distribution") or "").strip() or None,
        "removable": False,
        "status": "PROTECTED_EXTERNAL",
        "ownership_basis": None,
        "backend": None,
        "warning": None,
    }
    if mode in _PROTECTED_MODES or (mode not in _OWNED_MODES and not explicitly_owned):
        base["reason"] = (
            "该 GROMACS 是复用的外部/系统/容器安装，AutoGMX 不拥有其目录，已保护不删除。"
        )
        return base
    if not explicitly_owned and mode not in _OWNED_MODES:
        base["reason"] = "安装记录没有证明该 GROMACS 由 AutoGMX 创建，已保护不删除。"
        return base
    if not target or not command:
        base["status"] = "INVALID_RECORD"
        base["reason"] = "安装记录缺少 GROMACS 命令或安装目录，无法确定安全删除范围。"
        return base

    host = str(host_os or platform.system()).lower()
    if installed_system.lower() == "linux" and host == "windows":
        safe_target = _safe_posix_removal_scope(target)
        if not _posix_inside(command, safe_target):
            base["status"] = "INVALID_RECORD"
            base["reason"] = "记录的 Linux gmx 不在待删除目录内，拒绝卸载。"
            return base
        if not base["distribution"]:
            base["status"] = "INVALID_RECORD"
            base["reason"] = "缺少 WSL 发行版记录，无法卸载 Linux GROMACS。"
            return base
        base["backend"] = "wsl"
        base["target"] = safe_target
    else:
        try:
            safe_target_path = validate_private_directory(target, "GROMACS 卸载目录")
            command_path = Path(command).expanduser().resolve()
        except (InstallerError, OSError, RuntimeError, ValueError) as exc:
            base["status"] = "INVALID_RECORD"
            base["reason"] = str(exc)
            return base
        if safe_target_path == runtime or (
            command_path != safe_target_path and safe_target_path not in command_path.parents
        ):
            base["status"] = "INVALID_RECORD"
            base["reason"] = "记录的 gmx 不在待删除目录内，或删除范围等于整个 runtime。"
            return base
        base["backend"] = "local"
        base["target"] = str(safe_target_path)

    base["removable"] = True
    base["status"] = "READY"
    base["ownership_basis"] = (
        "recorded-autogmx-ownership" if explicitly_owned else "legacy-install-record"
    )
    base["reason"] = "安装记录确认该 GROMACS 由 AutoGMX 的隔离安装流程创建。"
    base["warning"] = (
        "将删除完整 GROMACS 安装目录；如果该目录也是 Micromamba 科学环境，"
        "其中的 AutoGMX Python 包会一并删除，下一次启动将要求修复/重装。"
    )
    return base


def _wsl_delete_source() -> str:
    """Return a no-shell Python remover with its own in-guest safety checks."""
    return """import json, pathlib, shutil, sys
p = pathlib.Path(sys.argv[1])
parts = p.parts
danger = {'/', '/home', '/mnt', '/usr', '/opt', '/var', '/etc'}
if not p.is_absolute() or str(p) in danger or len(parts) < 3:
    raise SystemExit(41)
if len(parts) >= 3 and parts[:2] == ('/', 'home') and len(parts) == 3:
    raise SystemExit(42)
if len(parts) >= 3 and parts[:2] == ('/', 'mnt') and len(parts) < 4:
    raise SystemExit(43)
if p.is_symlink():
    raise SystemExit(44)
status = 'ALREADY_ABSENT'
if p.exists():
    q = p.with_name(p.name + '.autogmx-removing')
    if q.exists():
        raise SystemExit(45)
    p.rename(q)
    shutil.rmtree(q)
    status = 'PASS'
print(json.dumps({'status': status, 'removed': str(p)}))
"""


def _remove_recorded_proxy_files(runtime: Path, payload: dict[str, Any]) -> list[str]:
    proxy = payload.get("windows_gmx_proxy")
    proxy = proxy if isinstance(proxy, dict) else {}
    candidates = [proxy.get("command"), proxy.get("powershell_proxy"), proxy.get("record")]
    removed: list[str] = []
    for value in candidates:
        if not value:
            continue
        try:
            path = Path(str(value)).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if runtime != path and runtime in path.parents and path.is_file():
            path.unlink()
            removed.append(str(path))
    record = runtime / "install" / "windows-gmx-proxy.json"
    if record.is_file() and str(record) not in removed:
        record.unlink()
        removed.append(str(record))
    return removed


def remove_owned_gromacs(
    prefix: Path,
    project_root: Path,
    *,
    host_os: str | None = None,
    runner: Callable[..., Any] = run_command,
    wsl_executable: str | None = None,
) -> dict[str, Any]:
    """Execute a previously validated AutoGMX-owned GROMACS removal."""
    runtime = validate_private_directory(prefix, "AutoGMX 运行环境目录")
    plan = plan_gromacs_removal(runtime, host_os=host_os)
    if not plan["removable"]:
        raise InstallerError(str(plan.get("reason") or "外部 GROMACS 受保护，拒绝删除。"))
    record_path, payload = _load_record(runtime)
    target = str(plan["target"])
    status = "PASS"
    if plan["backend"] == "wsl":
        wsl = wsl_executable or shutil.which("wsl") or shutil.which("wsl.exe")
        if not wsl:
            raise InstallerError("找不到 wsl.exe，无法卸载 AutoGMX 安装在 WSL 中的 GROMACS。")
        command = [
            str(wsl), "-d", str(plan["distribution"]), "--exec",
            "python3", "-c", _wsl_delete_source(), target,
        ]
        result = runner(command, timeout=3600)
        if not getattr(result, "ok", False):
            detail = (getattr(result, "stderr", "") or getattr(result, "stdout", ""))[-1600:]
            raise InstallerError(f"WSL GROMACS 卸载失败（退出码 {result.returncode}）：{detail}")
        try:
            result_payload = json.loads((result.stdout or "").splitlines()[-1])
            status = str(result_payload.get("status") or "PASS")
        except (IndexError, TypeError, ValueError, json.JSONDecodeError):
            status = "PASS"
    else:
        target_path = Path(target).resolve()
        current_python = Path(sys.executable).resolve()
        if current_python == target_path or target_path in current_python.parents:
            raise InstallerError(
                "当前卸载器正在使用 GROMACS 安装目录内的 Python，无法安全自删。"
                "请关闭 AutoGMX，并从新源码目录双击 Start-AutoGMX-Installer.bat 后重试。"
            )
        if target_path.exists():
            quarantine = target_path.with_name(target_path.name + ".autogmx-removing")
            if quarantine.exists():
                raise InstallerError(f"发现上次未完成的 GROMACS 卸载隔离目录：{quarantine}")
            os.replace(target_path, quarantine)
            try:
                robust_rmtree(quarantine)
            except OSError as exc:
                raise InstallerError(
                    f"GROMACS 目录已隔离但未能完整删除：{quarantine}。"
                    "请关闭正在运行的 gmx/mdrun 后重试。"
                ) from exc
        else:
            status = "ALREADY_ABSENT"

    proxy_removed = _remove_recorded_proxy_files(runtime, payload)
    removed_at = datetime.now(timezone.utc).isoformat()
    original = {
        "command": payload.get("gromacs_command"),
        "install_prefix": payload.get("gromacs_install_prefix"),
        "environment_prefix": payload.get("environment_prefix"),
        "mode": payload.get("mode"),
    }
    removal = {
        "schema_version": 1,
        "status": "PASS" if status in {"PASS", "ALREADY_ABSENT"} else status,
        "result": status,
        "removed_utc": removed_at,
        "target": target,
        "backend": plan["backend"],
        "ownership_basis": plan["ownership_basis"],
        "original": original,
        "removed_proxy_files": proxy_removed,
        "preserved": {
            "projects": True,
            "external_gromacs": True,
            "source_tree": str(Path(project_root).resolve()),
            "runtime_logs": str(runtime / "logs"),
        },
    }
    payload["gromacs_command"] = None
    payload["gromacs_install_prefix"] = None
    if str(payload.get("environment_prefix") or "") == target:
        payload["environment_prefix"] = None
    payload["gromacs_removal"] = removal
    ownership = payload.get("gromacs_ownership")
    if isinstance(ownership, dict):
        ownership["removed_utc"] = removed_at
        ownership["active"] = False
    temporary = record_path.with_suffix(record_path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, record_path)

    report_dir = runtime / "logs"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "gromacs-removal.json"
    report_tmp = report_path.with_suffix(".json.tmp")
    report_tmp.write_text(json.dumps(removal, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(report_tmp, report_path)
    removal["report_path"] = str(report_path)
    return removal
