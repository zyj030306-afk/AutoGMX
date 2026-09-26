"""Atomic, human-readable MD stage-state tracking."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Collection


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


def _write_stage_status_atomic(path: Path, payload: dict[str, Any]) -> None:
    """Persist legacy stage status without exposing a partially-written JSON file."""
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    os.replace(temporary, path)


def mark_stages_stale(
    project_root: Path,
    stages: Collection[str],
    replicas: Collection[int],
    *,
    detail: str,
) -> Path | None:
    """Mark only selected legacy stage/replica records stale.

    Corrupt state is deliberately surfaced to the caller so restart recovery
    cannot proceed on an untrusted state snapshot.  Missing records are never
    manufactured by invalidation.
    """
    path = Path(project_root) / "stage_status.json"
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version", 1) != 1:
        raise ValueError("Unsupported or invalid stage_status.json schema")
    records = payload.get("stages")
    if not isinstance(records, dict):
        raise ValueError("stage_status.json stages must be an object")

    selected = {(str(stage), int(replica)) for stage in stages for replica in replicas}
    now = datetime.now(timezone.utc).isoformat()
    changed = False
    for key, raw in records.items():
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid stage status record: {key}")
        try:
            identity = (str(raw["stage"]), int(raw["replica"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid stage status identity: {key}") from exc
        if raw.get("status") not in VALID_STAGE_STATES:
            raise ValueError(f"Invalid stage status value: {key}")
        if identity not in selected:
            continue
        record = {**raw, "status": "stale", "detail": str(detail)}
        # Stale file lists are evidence for the superseded attempt and must not
        # be mistaken for outputs of the new run.
        for field in ("files", "finished_at_utc", "started_at_utc", "progress"):
            record.pop(field, None)
        if record == raw:
            continue
        record["updated_at_utc"] = now
        records[key] = record
        changed = True

    if changed:
        payload["updated_at_utc"] = now
        _write_stage_status_atomic(path, payload)
    return path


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
    _write_stage_status_atomic(path, payload)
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
    termination_cause: str | None = None,
    strict: bool = False,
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
        if strict:
            raise ValueError("stage_status.json cannot be read during crash recovery")
        return None
    stages = payload.get("stages")
    if not isinstance(stages, dict):
        if strict:
            raise ValueError("stage_status.json stages must be an object during crash recovery")
        return None
    now = datetime.now(timezone.utc).isoformat()
    changed = False
    for raw in stages.values():
        if not isinstance(raw, dict) or raw.get("status") not in {"running", "pausing"}:
            continue
        raw["status"] = requested
        raw["detail"] = detail
        raw["updated_at_utc"] = now
        if termination_cause is not None:
            raw["termination_cause"] = str(termination_cause)
        if requested in {"failed", "cancelled"}:
            raw["finished_at_utc"] = now
        changed = True
    if not changed:
        return path
    payload["updated_at_utc"] = now
    _write_stage_status_atomic(path, payload)
    workflow_state = Path(project_root) / "workflow_state.json"
    if workflow_state.is_file():
        try:
            from .state_machine.store import WorkflowStore

            WorkflowStore(Path(project_root)).settle_active(requested, detail)
        except Exception:
            if strict:
                raise
    return path
