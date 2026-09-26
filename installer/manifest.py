"""Read the JSON-compatible YAML bootstrap download manifest."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .common import InstallerError


def default_manifest_path() -> Path:
    # In a PyInstaller one-file process ``__file__`` points into the temporary
    # _MEI extraction directory.  The verified payload itself is staged in the
    # persistent AUTOGMX_APP_ROOT directory by exe_bootstrap.py.
    root = Path(os.environ.get("AUTOGMX_APP_ROOT", Path(__file__).resolve().parents[1]))
    return root.expanduser().resolve() / "config" / "download_manifest.yaml"


def load_manifest(path: Path | None = None) -> dict[str, Any]:
    source = path or default_manifest_path()
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallerError(f"无法读取下载清单 {source}: {exc}") from exc
    if data.get("schema_version") != 1 or not isinstance(data.get("artifacts"), dict):
        raise InstallerError(f"下载清单格式不受支持：{source}")
    return data
