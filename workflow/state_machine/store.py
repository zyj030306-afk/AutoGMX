"""Atomic and process-safe workflow definition/runtime persistence."""

from __future__ import annotations

import json
import os
import time
import hashlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Collection, Iterator, Mapping

import yaml

from ..file_access import open_text_log
from .fingerprint import definition_fingerprint
from .schema import NodeStatus, WorkflowDefinition, can_transition


_ATOMIC_REPLACE_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)


class WorkflowStateError(RuntimeError):
    """Raised for corrupt state or an illegal transition."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _file_lock(path: Path, timeout: float = 10.0) -> Iterator[None]:
    """Use the platform's byte-range/advisory lock without extra packages."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    deadline = time.monotonic() + timeout
    locked = False
    try:
        while not locked:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except (OSError, BlockingIOError):
                if time.monotonic() >= deadline:
                    raise WorkflowStateError(f"Timed out waiting for workflow state lock: {path}")
                time.sleep(0.05)
        yield
    finally:
        if locked:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    for attempt in range(len(_ATOMIC_REPLACE_RETRY_DELAYS) + 1):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt >= len(_ATOMIC_REPLACE_RETRY_DELAYS):
                raise
            time.sleep(_ATOMIC_REPLACE_RETRY_DELAYS[attempt])


class WorkflowStore:
    """Persist one project's immutable definition and mutable runtime state."""

    def __init__(self, project_root: Path) -> None:
        self.root = Path(project_root)
        self.config_dir = self.root / "config"
        self.logs_dir = self.root / "logs"
        self.definition_path = self.config_dir / "workflow_definition.yaml"
        self.state_path = self.root / "workflow_state.json"
        self.events_path = self.logs_dir / "workflow_events.jsonl"
        self.lock_path = self.root / ".workflow_state.lock"

    def write_definition(self, definition: WorkflowDefinition) -> Path:
        payload = yaml.safe_dump(
            definition.to_dict(), sort_keys=False, allow_unicode=True,
        )
        with _file_lock(self.lock_path):
            _write_text_atomic(self.definition_path, payload)
        return self.definition_path

    def read_definition(self) -> WorkflowDefinition:
        try:
            raw = yaml.safe_load(self.definition_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise WorkflowStateError(f"Cannot read workflow definition: {exc}") from exc
        if not isinstance(raw, Mapping):
            raise WorkflowStateError("Workflow definition root must be a mapping")
        return WorkflowDefinition.from_dict(raw)

    def initialize(self, definition: WorkflowDefinition) -> dict[str, Any]:
        """Create state, preserving compatible records during definition edits."""
        self.write_definition(definition)
        with _file_lock(self.lock_path):
            current = self._read_state_unlocked(required=False)
            old_nodes = current.get("nodes", {}) if isinstance(current, Mapping) else {}
            now = utc_now()
            records: dict[str, dict[str, Any]] = {}
            for node in definition.nodes:
                previous = old_nodes.get(node.id, {}) if isinstance(old_nodes, Mapping) else {}
                record = dict(previous) if isinstance(previous, Mapping) else {}
                record.setdefault("status", NodeStatus.PENDING.value)
                record.setdefault("attempts", 0)
                record.setdefault("progress", {"completed": 0.0, "total": 1.0, "unit": "node"})
                record["kind"] = node.kind
                record["title"] = node.title
                record["updated_at_utc"] = record.get("updated_at_utc") or now
                records[node.id] = record
            retired = {
                key: value for key, value in (old_nodes.items() if isinstance(old_nodes, Mapping) else [])
                if key not in records
            }
            state = {
                "schema_version": 1,
                "workflow_id": definition.id,
                "definition_fingerprint": definition_fingerprint(definition),
                "created_at_utc": current.get("created_at_utc", now) if isinstance(current, Mapping) else now,
                "updated_at_utc": now,
                "nodes": records,
                "retired_nodes": retired,
            }
            if isinstance(current, Mapping) and isinstance(current.get("execution"), Mapping):
                state["execution"] = dict(current["execution"])
            self._write_state_unlocked(state)
            return state

    def bind_execution(
        self, *, execution_id: str, scheduler_project_id: str,
        execution_plan_digest: str, expected_stages: Collection[str],
    ) -> dict[str, Any]:
        """Bind scheduler ownership to the existing workflow state document."""

        identity = {
            "execution_instance_id": str(execution_id),
            "scheduler_project_id": str(scheduler_project_id),
            "execution_plan_digest": str(execution_plan_digest),
            "expected_stages": [str(item) for item in expected_stages],
        }
        if not all((identity["execution_instance_id"], identity["scheduler_project_id"], identity["execution_plan_digest"])):
            raise WorkflowStateError("Execution binding identity is incomplete")
        with _file_lock(self.lock_path):
            state = self._read_state_unlocked(required=True)
            current = state.get("execution")
            if isinstance(current, Mapping):
                for key, value in identity.items():
                    if current.get(key) != value:
                        raise WorkflowStateError(f"Workflow execution binding mismatch: {key}")
            state["execution"] = {**identity, "state": "running", "bound_at_utc": utc_now()}
            state["updated_at_utc"] = utc_now()
            self._write_state_unlocked(state)
            return dict(state["execution"])

    def complete_execution(self, *, execution_id: str, outputs: Collection[Path]) -> dict[str, Any]:
        """Publish identity-bound, hash-verified durable completion evidence."""

        from ..checkpoint import output_fingerprints

        paths = [Path(path) for path in outputs]
        records = output_fingerprints(paths)
        if not records or any(item.get("missing") or int(item.get("size", 0)) <= 0 for item in records):
            raise WorkflowStateError("Workflow completion outputs are missing or empty")
        with _file_lock(self.lock_path):
            state = self._read_state_unlocked(required=True)
            execution = state.get("execution")
            if not isinstance(execution, Mapping) or execution.get("execution_instance_id") != str(execution_id):
                raise WorkflowStateError("Workflow completion execution identity mismatch")
            nodes = state.get("nodes", {})
            if not isinstance(nodes, Mapping) or not nodes:
                raise WorkflowStateError("Workflow completion has no durable node state")
            required_rows = [
                row for row in nodes.values()
                if isinstance(row, Mapping) and str(row.get("kind") or "") != "report"
            ]
            statuses = [str(row.get("status") or "") for row in required_rows]
            if not statuses or any(value not in {"passed", "skipped"} for value in statuses):
                raise WorkflowStateError("Workflow completion contains nonterminal nodes")
            state["execution"] = {
                **dict(execution),
                "state": "completed",
                "completed_at_utc": utc_now(),
                "output_fingerprints": records,
                "state_sha256": hashlib.sha256(
                    json.dumps(nodes, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
                ).hexdigest(),
            }
            state["updated_at_utc"] = utc_now()
            self._write_state_unlocked(state)
            return dict(state["execution"])

    def read_state(self) -> dict[str, Any]:
        with _file_lock(self.lock_path):
            return self._read_state_unlocked(required=True)

    def _read_state_unlocked(self, *, required: bool) -> dict[str, Any]:
        if not self.state_path.is_file():
            if required:
                raise WorkflowStateError(f"Workflow state is missing: {self.state_path}")
            return {}
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WorkflowStateError(f"Cannot read workflow state: {exc}") from exc
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            raise WorkflowStateError("Unsupported or invalid workflow state schema")
        if not isinstance(raw.get("nodes"), dict):
            raise WorkflowStateError("Workflow state has no node mapping")
        return raw

    def _write_state_unlocked(self, state: Mapping[str, Any]) -> None:
        _write_text_atomic(
            self.state_path,
            json.dumps(dict(state), indent=2, ensure_ascii=False, default=str),
        )

    def _event_unlocked(self, payload: Mapping[str, Any]) -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        with open_text_log(self.events_path) as handle:
            handle.write(json.dumps(dict(payload), ensure_ascii=False, default=str) + "\n")

    def transition(
        self,
        node_id: str,
        target: NodeStatus | str,
        *,
        detail: str = "",
        input_fingerprint: str | None = None,
        error: Mapping[str, Any] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        target_status = target if isinstance(target, NodeStatus) else NodeStatus(str(target))
        with _file_lock(self.lock_path):
            state = self._read_state_unlocked(required=True)
            if node_id not in state["nodes"]:
                raise WorkflowStateError(f"Unknown workflow node: {node_id}")
            record = dict(state["nodes"][node_id])
            current = NodeStatus(str(record.get("status", NodeStatus.PENDING.value)))
            if not force and not can_transition(current, target_status):
                raise WorkflowStateError(
                    f"Illegal workflow transition for {node_id}: {current.value} -> {target_status.value}"
                )
            now = utc_now()
            record["status"] = target_status.value
            record["detail"] = str(detail)
            record["updated_at_utc"] = now
            if target_status == NodeStatus.RUNNING and current != NodeStatus.RUNNING:
                record["started_at_utc"] = now
                record["attempts"] = int(record.get("attempts", 0)) + 1
                record.pop("finished_at_utc", None)
                record.pop("error", None)
            if target_status in {
                NodeStatus.PASSED, NodeStatus.FAILED,
                NodeStatus.SKIPPED, NodeStatus.CANCELLED,
            }:
                record["finished_at_utc"] = now
            if input_fingerprint is not None:
                record["input_fingerprint"] = input_fingerprint
            if error is not None:
                record["error"] = dict(error)
            state["nodes"][node_id] = record
            state["updated_at_utc"] = now
            event = {
                "time_utc": now, "node": node_id,
                "from": current.value, "to": target_status.value,
                "detail": str(detail),
            }
            self.logs_dir.mkdir(parents=True, exist_ok=True)
            with open_text_log(self.events_path) as handle:
                self._write_state_unlocked(state)
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
            return record

    def update_progress(
        self, node_id: str, completed: float, total: float, unit: str, *, detail: str = "",
    ) -> dict[str, Any]:
        if total <= 0 or completed < 0:
            raise ValueError("Progress requires total > 0 and completed >= 0")
        with _file_lock(self.lock_path):
            state = self._read_state_unlocked(required=True)
            if node_id not in state["nodes"]:
                raise WorkflowStateError(f"Unknown workflow node: {node_id}")
            record = dict(state["nodes"][node_id])
            record["progress"] = {
                "completed": min(float(completed), float(total)),
                "total": float(total),
                "unit": str(unit),
            }
            if detail:
                record["detail"] = detail
            record["updated_at_utc"] = utc_now()
            state["nodes"][node_id] = record
            state["updated_at_utc"] = record["updated_at_utc"]
            self._write_state_unlocked(state)
            return record

    def mark_stale(self, node_ids: Collection[str], *, detail: str) -> list[str]:
        """Invalidate exactly the supplied nodes under the state lock.

        Existing attempt counters and other audit fields remain intact, while
        progress, input and output evidence are removed so a superseded node
        cannot be reused as a passed result.  Unknown nodes are ignored to make
        recovery idempotent; malformed state is raised by the normal reader.
        """
        requested = list(dict.fromkeys(str(node_id) for node_id in node_ids))
        if not requested:
            return []
        changed: list[str] = []
        previous: dict[str, dict[str, Any]] = {}
        with _file_lock(self.lock_path):
            state = self._read_state_unlocked(required=True)
            # Validate both snapshots before writing either one.  The enclosing
            # restart transaction handles rollback if persistence itself fails.
            artifact_path = self.root / "artifacts.json"
            artifact_payload: dict[str, Any] | None = None
            if artifact_path.exists():
                from .artifacts import ArtifactManifest

                artifact_payload = ArtifactManifest(self.root).read()
                if not isinstance(artifact_payload.get("nodes"), dict):
                    raise WorkflowStateError("Artifact manifest has no node mapping")
            artifact_changed = False
            now = utc_now()
            for node_id in requested:
                if node_id not in state["nodes"]:
                    continue
                raw = state["nodes"][node_id]
                if not isinstance(raw, Mapping):
                    raise WorkflowStateError(f"Invalid workflow node record: {node_id}")
                try:
                    NodeStatus(raw.get("status"))
                except (TypeError, ValueError) as exc:
                    raise WorkflowStateError(f"Invalid workflow node status: {node_id}") from exc
                if artifact_payload is not None and node_id in artifact_payload["nodes"]:
                    del artifact_payload["nodes"][node_id]
                    artifact_changed = True
                record = dict(raw)
                record.update({
                    "status": NodeStatus.STALE.value,
                    "detail": str(detail),
                    "progress": {"completed": 0.0, "total": 1.0, "unit": "node"},
                })
                for key in (
                    "files", "legacy_files", "outputs", "artifacts", "output_fingerprints",
                    "artifact_manifest", "input_fingerprint", "finished_at_utc",
                    "started_at_utc", "error",
                ):
                    record.pop(key, None)
                if record == raw:
                    continue
                previous[node_id] = dict(raw)
                record["updated_at_utc"] = now
                state["nodes"][node_id] = record
                changed.append(node_id)

            if changed:
                state["updated_at_utc"] = now
                self._write_state_unlocked(state)
                for node_id in changed:
                    self._event_unlocked({
                        "time_utc": now,
                        "node": node_id,
                        "from": previous[node_id]["status"],
                        "to": NodeStatus.STALE.value,
                        "detail": str(detail),
                        "previous": previous[node_id],
                    })
            if artifact_changed:
                _write_text_atomic(
                    artifact_path,
                    json.dumps(artifact_payload, indent=2, ensure_ascii=False, default=str),
                )
        return changed

    def settle_active(self, status: NodeStatus | str, detail: str) -> list[str]:
        target = status if isinstance(status, NodeStatus) else NodeStatus(str(status))
        if target not in {NodeStatus.PAUSED, NodeStatus.INTERRUPTED, NodeStatus.FAILED, NodeStatus.CANCELLED}:
            raise ValueError(f"Invalid active settlement state: {target.value}")
        changed: list[str] = []
        with _file_lock(self.lock_path):
            state = self._read_state_unlocked(required=True)
            now = utc_now()
            for node_id, raw in state["nodes"].items():
                if raw.get("status") not in {NodeStatus.RUNNING.value, NodeStatus.PAUSING.value}:
                    continue
                raw["status"] = target.value
                raw["detail"] = detail
                raw["updated_at_utc"] = now
                if target in {NodeStatus.FAILED, NodeStatus.CANCELLED}:
                    raw["finished_at_utc"] = now
                changed.append(node_id)
            if changed:
                state["updated_at_utc"] = now
                self._write_state_unlocked(state)
                for node_id in changed:
                    self._event_unlocked({
                        "time_utc": now, "node": node_id,
                        "from": "active", "to": target.value, "detail": detail,
                    })
        return changed

    def migrate_legacy_stage_status(self, path: Path | None = None) -> list[str]:
        """Map existing stage_status.json records onto matching node ids."""
        legacy_path = Path(path) if path is not None else self.root / "stage_status.json"
        if not legacy_path.is_file() or not self.state_path.is_file():
            return []
        aliases = {
            "not-started": "pending", "completed": "passed", "waiting-user": "blocked",
        }
        try:
            legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        rows = legacy.get("stages", {})
        if not isinstance(rows, Mapping):
            return []
        migrated: list[str] = []
        with _file_lock(self.lock_path):
            state = self._read_state_unlocked(required=True)
            for key, raw in rows.items():
                if not isinstance(raw, Mapping):
                    continue
                candidates = [str(key), str(raw.get("stage") or "")]
                node_id = next((item for item in candidates if item in state["nodes"]), None)
                if node_id is None:
                    continue
                record = state["nodes"][node_id]
                value = aliases.get(str(raw.get("status")), str(raw.get("status")))
                if value not in {item.value for item in NodeStatus}:
                    continue
                record.update({
                    "status": value,
                    "detail": str(raw.get("detail") or "Migrated from stage_status.json"),
                    "updated_at_utc": str(raw.get("updated_at_utc") or utc_now()),
                })
                if raw.get("files") is not None:
                    record["legacy_files"] = list(raw.get("files") or [])
                migrated.append(node_id)
            if migrated:
                state["updated_at_utc"] = utc_now()
                self._write_state_unlocked(state)
        return migrated
