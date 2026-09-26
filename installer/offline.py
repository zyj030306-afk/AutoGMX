"""Create a portable, checksum-indexed offline installation bundle."""

from __future__ import annotations

import json
import os
import platform
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .common import InstallerError, run_command
from .downloader import Downloader, sha256_file
from .environment_manager import micromamba_platform_tag
from .manifest import load_manifest


IGNORED_NAMES = {
    ".git",
    ".probe",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    "build",
    "dist",
    "runtime",
    "pkgs",
    "mamba-root",
    "staging-env",
    "md_project",
    "demo_project",
    "integration_project",
}


def _ignore(_directory: str, names: list[str]) -> set[str]:
    return {
        name
        for name in names
        if name in IGNORED_NAMES
        or name.endswith((".pyc", ".pyo", ".egg-info", ".tmp", ".bak"))
        or (name.startswith("#") and name.endswith("#"))
    }


def _write_checksum(path: Path) -> Path:
    checksum = sha256_file(path)
    output = path.with_name(path.name + ".sha256")
    output.write_text(f"{checksum}  {path.name}\n", encoding="ascii")
    return output


def prepare_offline_bundle(project_root: Path, output: Path, *, proxy: str | None = None) -> Path:
    if platform.system().lower() == "windows":
        raise InstallerError("GROMACS Conda 环境不面向 Windows 原生平台；请在 WSL2 中生成 Linux 离线包。")
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise InstallerError(f"离线包目录必须为空：{output}")
    cache = output / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    downloader = Downloader(cache, proxy=proxy, retries=4, timeout=60)
    manifest = load_manifest()
    source_spec = manifest["artifacts"]["gromacs_source"]
    source = downloader.download(source_spec["url"], source_spec["filename"], source_spec["sha256"])
    _write_checksum(source)
    mamba_spec = manifest["artifacts"]["micromamba"]
    asset_name = mamba_spec["assets"].get(micromamba_platform_tag())
    if not asset_name:
        raise InstallerError(f"没有当前平台的 Micromamba 资产：{micromamba_platform_tag()}")
    asset_url = f"https://github.com/mamba-org/micromamba-releases/releases/download/{mamba_spec['version']}/{asset_name}"
    micromamba = downloader.download(asset_url, asset_name, mamba_spec.get("sha256", {}).get(asset_name))
    _write_checksum(micromamba)
    if os.name != "nt":
        micromamba.chmod(micromamba.stat().st_mode | 0o755)

    source_copy = output / "source"
    shutil.copytree(project_root, source_copy, ignore=_ignore)
    mamba_root = output / "mamba-root"
    staging_env = output / "staging-env"
    env_file = source_copy / "environment.yml"
    run_command(
        [micromamba, "create", "-y", "--download-only", "-r", mamba_root, "-p", staging_env, "-f", env_file],
        env={"HTTP_PROXY": proxy, "HTTPS_PROXY": proxy} if proxy else None,
        timeout=3600,
        check=True,
    )
    files = []
    for path in sorted(output.rglob("*")):
        if path.is_file() and path.name != "offline-manifest.json":
            files.append({"path": path.relative_to(output).as_posix(), "sha256": sha256_file(path), "size": path.stat().st_size})
    index = {
        "schema_version": 1, "created_utc": datetime.now(timezone.utc).isoformat(),
        "platform": micromamba_platform_tag(), "files": files,
    }
    (output / "offline-manifest.json").write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
    return output


def verify_offline_bundle(bundle: Path) -> list[str]:
    index_path = bundle / "offline-manifest.json"
    if not index_path.is_file():
        raise InstallerError(f"不是有效离线包：{index_path} 不存在")
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise InstallerError(f"离线包清单无法读取：{index_path}：{exc}") from exc
    if index.get("schema_version") != 1 or not isinstance(index.get("files"), list):
        raise InstallerError(f"离线包清单格式不受支持：{index_path}")
    root = bundle.resolve()
    failures: list[str] = []
    for item in index.get("files", []):
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            failures.append("清单包含无效文件记录")
            continue
        relative = Path(item["path"])
        path = (root / relative).resolve()
        if relative.is_absolute() or (path != root and root not in path.parents):
            failures.append(f"越界路径：{item['path']}")
            continue
        if not path.is_file():
            failures.append(f"缺失：{item['path']}")
        elif not isinstance(item.get("sha256"), str) or sha256_file(path) != item["sha256"]:
            failures.append(f"摘要不匹配：{item['path']}")
        elif isinstance(item.get("size"), int) and path.stat().st_size != item["size"]:
            failures.append(f"大小不匹配：{item['path']}")
    return failures
