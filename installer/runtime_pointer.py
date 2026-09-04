"""Remember where the private environment was installed, so it is reused.

The one-step launcher installs the runtime next to the extracted source
(``<source>\\runtime``). If the user re-extracts the source elsewhere (Windows
loves to append ``(4)``) or a first attempt failed, that co-located runtime is
gone and AutoGMX would reinstall the multi-hundred-MB environment again.

This records the last good runtime location in a stable per-user file
(``%LOCALAPPDATA%\\AutoGMX\\runtime-location.json``), so a later launch — from
any source folder — finds and reuses the already-installed environment instead
of reinstalling. Overridable with ``AUTOGMX_RUNTIME_POINTER`` (tests).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path


def pointer_path() -> Path:
    override = os.environ.get("AUTOGMX_RUNTIME_POINTER")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / "AutoGMX" / "runtime-location.json"
    base = os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")
    return Path(base) / "autogmx" / "runtime-location.json"


def is_runtime_installed(prefix: Path | str) -> bool:
    """True only when the runtime record and required-check report both pass."""
    install = Path(prefix) / "install"
    if not (install / "installation.json").is_file():
        return False
    report = install / "installation-report.json"
    if not report.is_file():
        return False
    try:
        payload = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return False
    return bool(payload.get("success"))


def save_pointer(runtime_prefix: Path | str, app_root: Path | str, version: str = "") -> Path:
    """Record a completed install so later launches can reuse it."""
    path = pointer_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "schema_version": 1,
        "runtime_prefix": str(Path(runtime_prefix).resolve()),
        "app_root": str(Path(app_root).resolve()),
        "version": str(version),
        "saved_utc": datetime.now(timezone.utc).isoformat(),
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_pointer() -> dict | None:
    path = pointer_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def resolve_runtime(co_located_prefix: Path | str) -> Path | None:
    """Return a usable installed runtime: the co-located one, else the pointer's.

    Prefers the runtime next to the current source; if that is not installed,
    falls back to the last recorded runtime (reuse). Returns None when neither is
    installed, i.e. a first install is genuinely needed.
    """
    co_located = Path(co_located_prefix)
    if is_runtime_installed(co_located):
        return co_located.resolve()
    data = load_pointer()
    if data:
        recorded = str(data.get("runtime_prefix") or "")
        if recorded and is_runtime_installed(recorded):
            return Path(recorded).resolve()
    return None
