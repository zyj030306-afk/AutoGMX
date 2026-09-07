"""Cooperative stop requests shared by the GUI, workflow and analysis runner."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


CONTROL_DIRECTORY = ".autogmx-control"


def stop_request_path(root: Path, scope: str = "workflow") -> Path:
    safe_scope = "".join(
        character for character in str(scope).strip().lower()
        if character.isalnum() or character in {"-", "_"}
    ) or "workflow"
    return Path(root) / CONTROL_DIRECTORY / f"{safe_scope}.stop.json"


def request_stop(
    root: Path,
    *,
    scope: str = "workflow",
    reason: str = "用户从图形界面请求安全停止",
    confirm_force: bool = False,
) -> Path:
    """Atomically request a cooperative stop without killing the child process."""
    path = stop_request_path(root, scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "scope": scope,
        "requested_utc": datetime.now(timezone.utc).isoformat(),
        "reason": reason,
        "status": "REQUESTED",
    }
    if confirm_force:
        payload["confirm_force"] = True
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temporary, path)
    return path


def clear_stop_request(root: Path, scope: str = "workflow") -> None:
    """Remove only a stale request for the selected project/scope."""
    path = stop_request_path(root, scope)
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def read_stop_request(path: Path | None) -> dict[str, Any] | None:
    if path is None or not Path(path).is_file():
        return None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {"status": "REQUESTED", "reason": "检测到停止请求文件"}
    return payload if isinstance(payload, dict) else {"status": "REQUESTED"}


def stop_requested(path: Path | None) -> bool:
    return read_stop_request(path) is not None
