"""Persist environment registrations + selection to a user-level file.

Default location ``%APPDATA%\\AutoGMX\\environments.yaml`` (Windows) or
``$XDG_CONFIG_HOME/autogmx/environments.yaml`` (Linux/macOS). Override with
``AUTOGMX_ENVIRONMENTS_FILE`` (used by tests). JSON is a valid YAML subset, so
the store loads even if PyYAML is unavailable.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Any

SCHEMA_VERSION = 1
ROLES = ("gromacs", "ligand", "analysis")
_ATOMIC_REPLACE_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)


def _replace_with_permission_retry(source: Path, destination: Path) -> None:
    """Replace one file after bounded retries for transient Windows locks."""

    for attempt in range(len(_ATOMIC_REPLACE_RETRY_DELAYS) + 1):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt >= len(_ATOMIC_REPLACE_RETRY_DELAYS):
                raise
            time.sleep(_ATOMIC_REPLACE_RETRY_DELAYS[attempt])


def environments_path() -> Path:
    override = os.environ.get("AUTOGMX_ENVIRONMENTS_FILE")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")
        return Path(base) / "AutoGMX" / "environments.yaml"
    base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    return Path(base) / "autogmx" / "environments.yaml"


def _empty_store() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "selected": {f"{role}_environment_id": ("auto" if role == "analysis" else None) for role in ROLES},
        "environments": {},
    }


def _loads(text: str) -> dict[str, Any]:
    try:
        import yaml
        data = yaml.safe_load(text)
    except Exception:  # noqa: BLE001 - yaml missing or malformed
        try:
            data = json.loads(text)
        except (ValueError, json.JSONDecodeError):
            data = None
    return data if isinstance(data, dict) else _empty_store()


def _dumps(store: dict[str, Any]) -> str:
    try:
        import yaml
        return yaml.safe_dump(store, allow_unicode=True, sort_keys=False)
    except Exception:  # noqa: BLE001
        return json.dumps(store, indent=2, ensure_ascii=False)


def load_store(path: Path | None = None) -> dict[str, Any]:
    target = path or environments_path()
    if not target.is_file():
        return _empty_store()
    store = _loads(target.read_text(encoding="utf-8"))
    store.setdefault("schema_version", SCHEMA_VERSION)
    store.setdefault("environments", {})
    selected = store.setdefault("selected", {})
    for role in ROLES:
        selected.setdefault(f"{role}_environment_id", "auto" if role == "analysis" else None)
    return store


def save_store(store: dict[str, Any], path: Path | None = None) -> Path:
    target = path or environments_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(_dumps(store), encoding="utf-8")
    _replace_with_permission_retry(tmp, target)
    return target
