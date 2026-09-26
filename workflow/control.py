"""Cooperative stop requests shared by the GUI, workflow and analysis runner."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from .runtime_state import (
    RuntimeStateWriteError,
    request_stop as _request_stop_v2,
    read_matching_stop_request,
    validate_stop_request_payload,
)
from .state_machine.store import _file_lock, WorkflowStateError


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
    run_id: str | None = None,
    project_id: str | None = None,
) -> Path:
    """Atomically request a cooperative stop without killing the child process."""
    path = stop_request_path(root, scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    if run_id is not None or project_id is not None:
        return _request_stop_v2(root, requested_mode="FORCE" if confirm_force else "SAFE", run_id=run_id, project_id=project_id, reason=reason)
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
        return {"status": "INVALID_REQUEST", "diagnostic": "malformed stop request"}
    if not isinstance(payload, dict):
        return {
            "status": "INVALID_REQUEST",
            "diagnostic": "stop request must be a JSON object",
        }
    if payload.get("schema_version") == 2:
        valid, diagnostic = validate_stop_request_payload(payload)
        if not valid:
            return {"status": "INVALID_REQUEST", "diagnostic": diagnostic}
    return payload


def update_stop_request_status(
    path: Path | None,
    status: str,
    *,
    details: dict[str, Any] | None = None,
) -> None:
    """Atomically record the runner's observed stop state without hiding errors."""
    if path is None:
        return
    target = Path(path)
    try:
        with _file_lock(target.parent / "runtime.lock"):
            payload = read_stop_request(target) or {"schema_version": 1, "status": "REQUESTED"}
            payload["status"] = str(status)
            payload["updated_utc"] = datetime.now(timezone.utc).isoformat()
            if details:
                payload["details"] = dict(details)
            temporary = target.with_suffix(target.suffix + ".tmp")
            temporary.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8",
            )
            os.replace(temporary, target)
    except (OSError, WorkflowStateError) as exc:
        raise RuntimeStateWriteError(str(exc)) from exc


def stop_requested(path: Path | None) -> bool:
    value = read_stop_request(path)
    return bool(
        value
        and value.get("status") != "INVALID_REQUEST"
        and isinstance(value, dict)
    )
