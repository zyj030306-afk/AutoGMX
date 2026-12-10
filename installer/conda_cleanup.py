"""Discover Conda environments and remove one explicitly selected safe target."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import shutil
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .common import InstallerError, run_command, validate_private_directory
from .environment_cleanup import remove_old_private_environment
from .environment_manager import windows_package_cache_path


_SAFE_ENVIRONMENT_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_SAFE_CONDA_BASE_NAMES = {"anaconda3", "mambaforge", "miniconda3", "miniforge3"}
_WSL_SCAN = r'''import json, os, sys
root = os.path.abspath(sys.argv[1])
rows = []
if os.path.isdir(os.path.join(root, "conda-meta")):
    rows.append({"name": "base", "path": root, "is_base": True})
envs = os.path.join(root, "envs")
if os.path.isdir(envs):
    for name in sorted(os.listdir(envs)):
        path = os.path.join(envs, name)
        if os.path.isdir(os.path.join(path, "conda-meta")):
            rows.append({"name": name, "path": path, "is_base": False})
print(json.dumps(rows, ensure_ascii=False))
'''
_WSL_EXISTS = r'''import json, os, sys
print(json.dumps({"exists": os.path.exists(os.path.abspath(sys.argv[1]))}))
'''
_WSL_REMOVE_BASE = r'''import json, os, shutil, sys
target = os.path.abspath(sys.argv[1])
expected = sys.argv[2]
if target != expected or not target.startswith("/"):
    raise SystemExit("target mismatch")
if os.path.basename(target).lower() not in {"anaconda3", "mambaforge", "miniconda3", "miniforge3"}:
    raise SystemExit("unexpected Conda base name")
if os.path.islink(target):
    raise SystemExit("refusing symbolic-link Conda base")
if not os.path.isdir(os.path.join(target, "conda-meta")):
    raise SystemExit("missing conda-meta")
if not os.path.isfile(os.path.join(target, "bin", "conda")):
    raise SystemExit("missing conda executable")
shutil.rmtree(target)
print(json.dumps({"removed": target}))
'''


@dataclass(frozen=True)
class CondaEnvironmentCandidate:
    environment_id: str
    display_name: str
    backend: str
    kind: str
    path: str
    ownership: str
    removable: bool
    reason: str
    action: str
    distribution: str | None = None
    conda_root: str | None = None
    conda_environment: str | None = None
    manager_executable: str | None = None
    base_environment: bool = False

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _candidate_id(backend: str, distribution: str | None, path: str) -> str:
    identity = f"{backend}|{distribution or ''}|{path}"
    return "conda-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]


def _wsl_executable() -> str | None:
    found = shutil.which("wsl") or shutil.which("wsl.exe")
    if found:
        return found
    system_root = os.environ.get("SystemRoot")
    candidate = Path(system_root, "System32", "wsl.exe") if system_root else None
    return str(candidate) if candidate and candidate.is_file() else None


def _private_runtime_residuals(runtime: Path) -> list[Path]:
    """Return only known AutoGMX-private environment paths, without creating them."""
    env_prefix = runtime / "envs" / "autogmx"
    bases = [
        env_prefix,
        runtime / "mamba-root",
        runtime / "pkgs",
        runtime / "bin",
        runtime / "cache",
        runtime / "self-test",
    ]
    if os.name == "nt":
        cache = windows_package_cache_path(runtime)
        bases.append(cache)
        if runtime.anchor.casefold() != cache.anchor.casefold() or not str(cache).isascii():
            bases.append(runtime / "p")

    rows: list[Path] = []
    for path in bases:
        if path.exists():
            rows.append(path.resolve())
        rows.extend(
            item.resolve()
            for item in sorted(path.parent.glob(path.name + ".autogmx-delete-pending-*"))
        )
    # Corrupt private prefixes are also AutoGMX-owned and are already part of
    # remove_old_private_environment's guarded removal scope.
    rows.extend(
        item.resolve()
        for item in sorted(env_prefix.parent.glob(env_prefix.name + ".autogmx-quarantine-*"))
    )
    return list(dict.fromkeys(rows))


def _record(prefix: Path) -> dict[str, Any]:
    path = prefix / "install" / "wsl-ligand-environment.json"
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _absolute_conda_root(payload: dict[str, Any]) -> str | None:
    root = str(payload.get("conda_root") or "").strip().rstrip("/")
    home = str(payload.get("resolved_home") or "").strip().rstrip("/")
    if root == "~" and home.startswith("/"):
        return home
    if root.startswith("~/") and home.startswith("/"):
        return posixpath.join(home, root[2:])
    return root if root.startswith("/") else None


def _parse_json_list(text: str) -> list[dict[str, Any]]:
    for line in reversed(str(text).replace("\x00", "").splitlines()):
        try:
            payload = json.loads(line.strip())
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
    return []


def _windows_registered_conda_bases() -> list[Path]:
    """Read common Conda product install locations from Windows uninstall data."""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []
    products = ("anaconda", "mambaforge", "miniconda", "miniforge")
    uninstall_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    roots: list[Path] = []
    views = {
        0,
        int(getattr(winreg, "KEY_WOW64_32KEY", 0)),
        int(getattr(winreg, "KEY_WOW64_64KEY", 0)),
    }
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in views:
            try:
                parent = winreg.OpenKey(
                    hive, uninstall_key, 0, winreg.KEY_READ | view,
                )
            except OSError:
                continue
            with parent:
                index = 0
                while True:
                    try:
                        child_name = winreg.EnumKey(parent, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        child = winreg.OpenKey(parent, child_name)
                    except OSError:
                        continue
                    with child:
                        try:
                            display = str(winreg.QueryValueEx(child, "DisplayName")[0])
                        except OSError:
                            display = ""
                        if not any(token in display.lower() for token in products):
                            continue
                        try:
                            location = str(
                                winreg.QueryValueEx(child, "InstallLocation")[0]
                            ).strip().strip('"')
                        except OSError:
                            location = ""
                        if not location:
                            try:
                                uninstall = str(
                                    winreg.QueryValueEx(child, "UninstallString")[0]
                                ).strip()
                            except OSError:
                                uninstall = ""
                            match = re.match(r'^\s*"([^"]+\.exe)"|^\s*(\S+\.exe)', uninstall, re.I)
                            executable = next(
                                (group for group in (match.groups() if match else ()) if group),
                                "",
                            )
                            location = str(Path(executable).parent) if executable else ""
                        if location:
                            roots.append(Path(location).expanduser())
    return roots


def _local_conda_executables(explicit: str | None = None) -> list[str]:
    """Find multiple common Conda installations without a recursive disk scan."""
    raw: list[Path] = []
    if explicit:
        raw.append(Path(explicit).expanduser())
    else:
        for name in ("conda.exe", "conda"):
            found = shutil.which(name)
            if found:
                raw.append(Path(found))
        roots = [Path.home()]
        local = os.environ.get("LOCALAPPDATA")
        program_data = os.environ.get("ProgramData")
        if local:
            roots.append(Path(local))
        if program_data:
            roots.append(Path(program_data))
        for root in roots:
            for product in ("miniconda3", "anaconda3", "miniforge3", "mambaforge"):
                base = root / product
                raw.extend((
                    base / "Scripts" / "conda.exe",
                    base / "condabin" / "conda.bat",
                    base / "bin" / "conda",
                ))
        for base in _windows_registered_conda_bases():
            raw.extend((
                base / "Scripts" / "conda.exe",
                base / "condabin" / "conda.bat",
                base / "bin" / "conda",
            ))
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not item.is_file():
            continue
        resolved = str(item.resolve())
        key = os.path.normcase(resolved)
        if key not in seen:
            seen.add(key)
            result.append(resolved)
    return result


def discover_conda_environments(
    prefix: Path,
    project_root: Path,
    *,
    runner: Callable[..., Any] = run_command,
    wsl_executable: str | None = None,
    conda_executable: str | None = None,
) -> list[CondaEnvironmentCandidate]:
    """List local and recorded WSL Conda environments without modifying them."""
    runtime = validate_private_directory(prefix, "AutoGMX 运行环境目录")
    rows: list[CondaEnvironmentCandidate] = []
    seen: set[tuple[str, str]] = set()

    # This is a read-only scan.  Constructing EnvironmentManager here used to
    # recreate runtime/mamba-root and cache immediately after an uninstall.
    private = (runtime / "envs" / "autogmx").resolve()
    private_residuals = _private_runtime_residuals(runtime)
    if private_residuals:
        environment_present = private.exists()
        pending_count = sum(
            ".autogmx-delete-pending-" in item.name for item in private_residuals
        )
        preview = "、".join(str(item) for item in private_residuals[:3])
        if len(private_residuals) > 3:
            preview += f" 等 {len(private_residuals)} 项"
        rows.append(CondaEnvironmentCandidate(
            _candidate_id("local", None, str(private)),
            (
                "AutoGMX 私有 Python/科学环境"
                if environment_present else
                "AutoGMX 私有环境/待清理残留"
            ),
            "Windows/本机",
            "autogmx-private" if environment_present else "autogmx-private-residuals",
            str(private) if environment_present else str(runtime),
            "autogmx",
            True,
            (
                "安装位置位于当前 AutoGMX runtime 的专用环境目录。"
                if environment_present and pending_count == 0 else
                f"检测到 {len(private_residuals)} 个 AutoGMX 私有目录或待清理残留"
                f"（其中待后台重试 {pending_count} 个）：{preview}。"
                "可再次执行卸载；不会删除外部 Conda、GROMACS、项目或轨迹。"
            ),
            "remove-private-runtime",
        ))
        seen.add(("local", os.path.normcase(str(private))))

    for conda in _local_conda_executables(conda_executable):
        result = runner([conda, "env", "list", "--json"], timeout=60, check=False)
        if not getattr(result, "ok", False):
            continue
        try:
            payload = json.loads(result.stdout)
        except (TypeError, ValueError, json.JSONDecodeError):
            payload = {}
        root_prefix = str(payload.get("root_prefix") or "").strip() if isinstance(payload, dict) else ""
        if not root_prefix:
            info = runner([conda, "info", "--json"], timeout=60, check=False)
            if getattr(info, "ok", False):
                try:
                    info_payload = json.loads(info.stdout)
                    root_prefix = (
                        str(info_payload.get("root_prefix") or "").strip()
                        if isinstance(info_payload, dict) else ""
                    )
                except (TypeError, ValueError, json.JSONDecodeError):
                    root_prefix = ""
        root_path = Path(root_prefix).expanduser().resolve() if root_prefix else None
        for raw in payload.get("envs", []) if isinstance(payload, dict) else []:
            path = Path(str(raw)).expanduser().resolve()
            key = ("local", os.path.normcase(str(path)))
            if key in seen:
                continue
            seen.add(key)
            is_base = root_path is not None and path == root_path
            uninstaller = next((
                item for item in (
                    path / "Uninstall-Miniconda3.exe",
                    path / "Uninstall-Anaconda3.exe",
                    path / "Uninstall.exe",
                ) if item.is_file()
            ), None)
            removable = not is_base or uninstaller is not None
            rows.append(CondaEnvironmentCandidate(
                _candidate_id("local", None, str(path)),
                f"外部 Conda：{'base' if is_base else path.name}",
                "Windows/本机",
                "external-conda-base" if is_base else "external-conda-environment",
                str(path),
                "external",
                removable,
                (
                    "这是外部 Conda 基座；选择后会再次确认，并调用它自己的卸载器。"
                    if is_base and uninstaller else
                    "没有找到该 Conda 基座的官方卸载器，AutoGMX 不会直接递归删除。"
                    if is_base else
                    "这是外部 Conda 子环境；选择后会再次确认并调用其 Conda 管理器。"
                ),
                "remove-local-base" if is_base else "remove-local-environment",
                manager_executable=str(uninstaller or conda),
                base_environment=is_base,
            ))

    record = _record(runtime)
    distribution = str(record.get("distribution") or "").strip()
    conda_root = _absolute_conda_root(record)
    wsl = wsl_executable or _wsl_executable()
    if distribution and conda_root:
        scanned: list[dict[str, Any]] = []
        if wsl:
            result = runner(
                [wsl, "-d", distribution, "--exec", "python3", "-c", _WSL_SCAN, conda_root],
                timeout=60,
                check=False,
            )
            if getattr(result, "ok", False):
                scanned = _parse_json_list(result.stdout)
        if not scanned:
            scanned = [{"name": "base", "path": conda_root, "is_base": True}]
            environment_name = str(record.get("conda_environment") or "").strip()
            if environment_name:
                scanned.append({
                    "name": environment_name,
                    "path": posixpath.join(conda_root, "envs", environment_name),
                    "is_base": False,
                })
        recorded_environment = str(record.get("conda_environment") or "autogmx-ligand")
        root_owned = bool(record.get("conda_root_created_by_autogmx", False))
        for item in scanned:
            name = str(item.get("name") or "").strip()
            path = str(item.get("path") or "").strip()
            is_base = bool(item.get("is_base"))
            if not path.startswith("/") or not name:
                continue
            dedicated = not is_base and name == recorded_environment == "autogmx-ligand"
            supported_base = (
                not is_base
                or posixpath.basename(conda_root).lower() in _SAFE_CONDA_BASE_NAMES
            )
            removable = bool(wsl) and supported_base
            if dedicated:
                reason = (
                    "该专用环境与 AutoGMX 配体环境记录一致；只删除此子环境，不删除 Miniforge 基座。"
                    if wsl else "未找到 wsl.exe，当前无法执行卸载。"
                )
                ownership = "autogmx"
                action = "remove-wsl-environment"
                label = f"AutoGMX 配体环境：{name}"
            elif is_base and root_owned:
                reason = (
                    "记录证明该 Miniforge 基座由 AutoGMX 创建；卸载会删除基座内全部环境。"
                    if wsl else "未找到 wsl.exe，当前无法执行卸载。"
                )
                ownership = "autogmx"
                action = "remove-wsl-base"
                label = "AutoGMX 创建的 WSL Miniforge 基座"
            else:
                reason = (
                    "这是外部 Conda 基座；选择后会再次确认删除基座内全部环境。"
                    if is_base and wsl else
                    "这是外部 Conda 子环境；选择后会再次确认，并只删除这一项。"
                    if wsl else "未找到 wsl.exe，当前无法执行卸载。"
                )
                ownership = "external"
                action = "remove-wsl-base" if is_base else "remove-wsl-environment"
                label = f"WSL Conda：{name}"
            if is_base and wsl and not supported_base:
                reason = (
                    "该 WSL Conda 根目录不是受支持的标准 Anaconda/Miniconda/"
                    "Miniforge/Mambaforge 目录名；为避免递归误删，AutoGMX 只显示而不删除。"
                )
                action = "protected"
            rows.append(CondaEnvironmentCandidate(
                _candidate_id("wsl", distribution, path),
                label,
                f"WSL2/{distribution}",
                "wsl-conda-base" if is_base else "wsl-conda-environment",
                path,
                ownership,
                removable,
                reason,
                action,
                distribution=distribution,
                conda_root=conda_root,
                conda_environment=None if is_base else name,
                manager_executable=posixpath.join(conda_root, "bin", "conda"),
                base_environment=is_base,
            ))
    return rows


def write_conda_environment_candidates(
    prefix: Path,
    project_root: Path,
    **kwargs: Any,
) -> tuple[list[CondaEnvironmentCandidate], Path]:
    rows = discover_conda_environments(prefix, project_root, **kwargs)
    output = Path(prefix).expanduser().resolve() / "logs" / "conda-environment-candidates.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({
        "schema_version": 1,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "environments": [item.to_dict() for item in rows],
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, output)
    return rows, output


def _write_removal_report(prefix: Path, payload: dict[str, Any]) -> dict[str, Any]:
    output = prefix / "logs" / "selected-environment-removal.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {**payload, "report_path": str(output)}
    temporary = output.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, output)
    return payload


def _invalidate_removed_wsl_ligand_record(
    prefix: Path,
    selected: CondaEnvironmentCandidate,
) -> bool:
    record_path = prefix / "install" / "wsl-ligand-environment.json"
    if not record_path.is_file() or not selected.backend.startswith("WSL"):
        return False
    try:
        payload = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    recorded_root = _absolute_conda_root(payload)
    recorded_environment = str(payload.get("conda_environment") or "autogmx-ligand")
    removed_recorded_environment = (
        selected.conda_environment == recorded_environment
        and selected.conda_root == recorded_root
    )
    removed_recorded_root = selected.base_environment and selected.path == recorded_root
    if not (removed_recorded_environment or removed_recorded_root):
        return False
    payload.update({
        "status": "REMOVED",
        "detail": (
            "用户通过环境选择器卸载了整个 WSL Conda 基座。"
            if removed_recorded_root else
            "用户通过环境选择器卸载了 AutoGMX WSL 配体子环境。"
        ),
        "checked_utc": datetime.now(timezone.utc).isoformat(),
        "tools": {},
        "reused": False,
        "failure_stage": None,
    })
    temporary = record_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, record_path)
    history = record_path.with_name("wsl-ligand-environment-history.jsonl")
    with history.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return True


def remove_selected_conda_environment(
    prefix: Path,
    project_root: Path,
    environment_id: str,
    *,
    runner: Callable[..., Any] = run_command,
    wsl_executable: str | None = None,
    candidates: list[CondaEnvironmentCandidate] | None = None,
    allow_external: bool = False,
    allow_base: bool = False,
) -> dict[str, Any]:
    """Remove exactly one currently discovered, explicitly selected target."""
    runtime = validate_private_directory(prefix, "AutoGMX 运行环境目录")
    rows = (
        candidates
        if candidates is not None
        else discover_conda_environments(
            runtime, project_root, runner=runner, wsl_executable=wsl_executable,
        )
    )
    selected = next((item for item in rows if item.environment_id == environment_id), None)
    if selected is None:
        raise InstallerError("所选 Conda 环境已经不存在或不在当前扫描结果中，请重新扫描。")
    if not selected.removable or selected.action == "protected":
        raise InstallerError(f"所选环境受保护，AutoGMX 不会删除：{selected.reason}")
    if selected.ownership == "external" and not allow_external:
        raise InstallerError(
            "所选环境不是 AutoGMX 创建的；确认其内容可以删除后显式增加 --allow-external。"
        )
    if selected.base_environment and not allow_base:
        raise InstallerError(
            "所选项是整个 Conda/Miniconda/Miniforge 基座；确认删除其中全部环境后"
            "显式增加 --allow-base。"
        )

    if selected.action in {"remove-local-environment", "remove-local-base"}:
        target = os.path.normcase(os.path.abspath(selected.path))
        running_python = os.path.normcase(os.path.abspath(sys.executable))
        try:
            python_is_inside_target = os.path.commonpath(
                [target, running_python],
            ) == target
        except ValueError:
            python_is_inside_target = False
        if python_is_inside_target:
            raise InstallerError(
                "所选 Conda 环境正在运行当前 AutoGMX/Python 进程，不能在使用中卸载。"
                "请关闭使用该环境的程序，并从 AutoGMX 私有启动器或其他 Python 环境重新打开后再试。"
            )

    removal_status = "PASS"
    if selected.action == "remove-private-runtime":
        detail = remove_old_private_environment(runtime, project_root)
        removal_status = str(detail.get("status") or "PASS")
    elif selected.action == "remove-local-environment":
        manager = str(selected.manager_executable or "").strip()
        if not manager or not Path(manager).is_file():
            raise InstallerError("找不到管理该外部 Conda 环境的 conda 可执行文件。")
        result = runner(
            [manager, "env", "remove", "--yes", "--prefix", selected.path],
            timeout=1800,
            check=True,
        )
        if Path(selected.path).exists():
            raise InstallerError(f"卸载命令结束后环境目录仍存在：{selected.path}")
        detail = {"command": list(result.command), "target": selected.path}
    elif selected.action == "remove-local-base":
        uninstaller = str(selected.manager_executable or "").strip()
        if not uninstaller or not Path(uninstaller).is_file():
            raise InstallerError("没有找到该 Conda 基座的官方卸载器，拒绝直接删除目录。")
        result = runner([uninstaller], timeout=1800, check=True, interactive=True)
        if Path(selected.path).exists():
            raise InstallerError(
                f"卸载器结束后 Conda 基座仍存在：{selected.path}；可能需要完成其图形确认或重启。"
            )
        detail = {"command": list(result.command), "target": selected.path}
    else:
        wsl = wsl_executable or _wsl_executable()
        if not wsl or not selected.distribution or not selected.conda_root:
            raise InstallerError("所选 WSL 环境缺少可执行后端或完整安装记录。")
        if selected.action == "remove-wsl-environment":
            name = str(selected.conda_environment or "")
            if not _SAFE_ENVIRONMENT_NAME.fullmatch(name):
                raise InstallerError(f"WSL Conda 环境名称不安全：{name!r}")
            expected = posixpath.join(selected.conda_root, "envs", name)
            if selected.path != expected:
                raise InstallerError("所选 WSL 环境路径与记录不一致，拒绝删除。")
            conda = str(
                selected.manager_executable
                or posixpath.join(selected.conda_root, "bin", "conda")
            )
            result = runner(
                [wsl, "-d", selected.distribution, "--exec", conda,
                 "env", "remove", "--yes", "--prefix", selected.path],
                timeout=1800,
                check=True,
            )
            detail = {"command": list(result.command), "target": selected.path}
        elif selected.action == "remove-wsl-base":
            result = runner(
                [wsl, "-d", selected.distribution, "--exec", "python3", "-c",
                 _WSL_REMOVE_BASE, selected.path, selected.conda_root],
                timeout=1800,
                check=True,
            )
            detail = {"command": list(result.command), "target": selected.path}
        else:
            raise InstallerError(f"不支持的环境卸载动作：{selected.action}")
        verification = runner(
            [wsl, "-d", selected.distribution, "--exec", "python3", "-c",
             _WSL_EXISTS, selected.path],
            timeout=60,
            check=True,
        )
        if '"exists": true' in verification.stdout.lower():
            raise InstallerError(f"卸载命令结束后环境目录仍存在：{selected.path}")

    invalidated_ligand_record = _invalidate_removed_wsl_ligand_record(
        runtime, selected,
    )
    return _write_removal_report(runtime, {
        "schema_version": 1,
        "status": removal_status,
        "removed_utc": datetime.now(timezone.utc).isoformat(),
        "selected_environment": selected.to_dict(),
        "detail": detail,
        "deferred_cleanup": (
            list(detail.get("deferred_cleanup") or [])
            if isinstance(detail, dict) else []
        ),
        "wsl_ligand_record_invalidated": invalidated_ligand_record,
        "preserved": {
            "other_conda_environments": True,
            "gromacs": True,
            "wsl_distribution": True,
            "simulation_projects": True,
        },
    })
