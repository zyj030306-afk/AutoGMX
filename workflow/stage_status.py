"""Atomic, human-readable MD stage-state tracking."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


CANONICAL_STAGE_STATES = {
    "pending", "ready", "running", "pausing", "paused", "interrupted",
    "passed", "failed", "blocked", "skipped", "stale", "cancelled",
}
STATE_ALIASES = {
    "not-started": "pending",
    "completed": "passed",
    "waiting-user": "blocked",
}
VALID_STAGE_STATES = CANONICAL_STAGE_STATES | set(STATE_ALIASES)


def update_stage_status(
    project_root: Path,
    stage: str,
    replica: int,
    status: str,
    *,
    detail: str = "",
    files: list[str] | None = None,
) -> Path:
    requested = str(status).lower()
    if requested not in VALID_STAGE_STATES:
        raise ValueError(f"Unsupported stage status: {status}")
    normalized = STATE_ALIASES.get(requested, requested)
    path = Path(project_root) / "stage_status.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, json.JSONDecodeError):
        payload = {}
    payload.setdefault("schema_version", 1)
    payload.setdefault("stages", {})
    key = f"{stage}:replica_{int(replica):03d}"
    now = datetime.now(timezone.utc).isoformat()
    previous = dict(payload["stages"].get(key) or {})
    record: dict[str, Any] = {
        **previous,
        "stage": stage,
        "replica": int(replica),
        "status": normalized,
        "detail": detail,
        "updated_at_utc": now,
    }
    if normalized == "running":
        record["started_at_utc"] = previous.get("started_at_utc") or now
    if normalized in {"passed", "failed", "skipped", "cancelled"}:
        record["finished_at_utc"] = now
    if files is not None:
        record["files"] = list(files)
    payload["stages"][key] = record
    payload["updated_at_utc"] = now
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)
    workflow_state = Path(project_root) / "workflow_state.json"
    if workflow_state.is_file():
        try:
            from .state_machine.store import WorkflowStore

            store = WorkflowStore(Path(project_root))
            state = store.read_state()
            candidates = (
                key,
                f"{stage}:r{int(replica):03d}",
                stage,
            )
            node_id = next((item for item in candidates if item in state.get("nodes", {})), None)
            if node_id is not None:
                store.transition(
                    node_id, normalized, detail=detail, force=True,
                )
        except Exception:
            # Legacy stage status must remain usable even while a new state file
            # is being migrated or repaired. The state engine records its own
            # diagnostic when it next opens the project.
            pass
    return path


def settle_active_stages(
    project_root: Path,
    status: str,
    *,
    detail: str,
) -> Path | None:
    """Move every active legacy stage to a durable non-running state."""
    requested = str(status).lower()
    if requested not in {"paused", "interrupted", "failed", "cancelled"}:
        raise ValueError(f"Unsupported terminal active-stage status: {status}")
    path = Path(project_root) / "stage_status.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    stages = payload.get("stages")
    if not isinstance(stages, dict):
        return None
    now = datetime.now(timezone.utc).isoformat()
    changed = False
    for raw in stages.values():
        if not isinstance(raw, dict) or raw.get("status") not in {"running", "pausing"}:
            continue
        raw["status"] = requested
        raw["detail"] = detail
        raw["updated_at_utc"] = now
        if requested in {"failed", "cancelled"}:
            raw["finished_at_utc"] = now
        changed = True
    if not changed:
        return path
    payload["updated_at_utc"] = now
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    os.replace(temporary, path)
    workflow_state = Path(project_root) / "workflow_state.json"
    if workflow_state.is_file():
        try:
            from .state_machine.store import WorkflowStore

            WorkflowStore(Path(project_root)).settle_active(requested, detail)
        except Exception:
            pass
    return path
