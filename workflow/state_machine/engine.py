"""Dependency scheduler and exception-safe node execution."""

from __future__ import annotations

import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Mapping

from ..errors import WorkflowCancelled
from .artifacts import ArtifactManifest
from .fingerprint import desired_node_fingerprints, stale_nodes
from .schema import NodeDefinition, NodeStatus, WorkflowDefinition
from .store import WorkflowStateError, WorkflowStore


@dataclass(frozen=True)
class ExecutionResult:
    outputs: tuple[Path, ...] = ()
    detail: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NodeContext:
    project_root: Path
    definition: WorkflowDefinition
    node: NodeDefinition
    store: WorkflowStore

    def progress(self, completed: float, total: float, unit: str, detail: str = "") -> None:
        self.store.update_progress(self.node.id, completed, total, unit, detail=detail)


NodeExecutor = Callable[[NodeContext], ExecutionResult | Iterable[Path] | None]


class WorkflowBlocked(RuntimeError):
    """A recoverable hard gate that needs user action or an environment change."""

    def __init__(self, detail: str, remediation: str) -> None:
        super().__init__(str(detail))
        self.detail = str(detail)
        self.remediation = str(remediation)


class WorkflowEngine:
    def __init__(
        self,
        project_root: Path,
        definition: WorkflowDefinition,
        executors: Mapping[str, NodeExecutor] | None = None,
    ) -> None:
        self.root = Path(project_root)
        self.definition = definition
        self.store = WorkflowStore(self.root)
        self.artifacts = ArtifactManifest(self.root)
        self.executors = dict(executors or {})

    def initialize(self) -> dict[str, Any]:
        return self.store.initialize(self.definition)

    def reconcile(self, capabilities: Mapping[str, Any] | None = None) -> set[str]:
        state = self.store.read_state()
        desired = desired_node_fingerprints(self.definition, capabilities=capabilities)
        stale = stale_nodes(self.definition, state, desired)
        for node_id in self.definition.topological_order():
            record = self.store.read_state()["nodes"][node_id]
            status = NodeStatus(record["status"])
            if node_id in stale and status != NodeStatus.STALE:
                self.store.transition(
                    node_id, NodeStatus.STALE,
                    detail="Node inputs, parameters, capabilities or an upstream dependency changed",
                    input_fingerprint=desired[node_id], force=True,
                )
            elif status != NodeStatus.PASSED and record.get("input_fingerprint") != desired[node_id]:
                self.store.transition(
                    node_id, status, detail=str(record.get("detail") or ""),
                    input_fingerprint=desired[node_id], force=True,
                )
        return stale

    def refresh_ready(self, selected: Collection[str] | None = None) -> list[str]:
        state = self.store.read_state()
        ready: list[str] = []
        for node_id in self.definition.topological_order():
            if selected is not None and node_id not in selected:
                continue
            node = self.definition.node(node_id)
            record = state["nodes"][node_id]
            status = NodeStatus(record["status"])
            if status not in {
                NodeStatus.PENDING, NodeStatus.STALE,
                NodeStatus.FAILED, NodeStatus.INTERRUPTED, NodeStatus.BLOCKED,
            }:
                continue
            dependencies = [NodeStatus(state["nodes"][item]["status"]) for item in node.depends_on]
            if all(value in {NodeStatus.PASSED, NodeStatus.SKIPPED} for value in dependencies):
                self.store.transition(node_id, NodeStatus.READY, detail="All dependencies satisfied")
                ready.append(node_id)
                state = self.store.read_state()
        return ready

    @staticmethod
    def _normalize_result(value: ExecutionResult | Iterable[Path] | None) -> ExecutionResult:
        if value is None:
            return ExecutionResult()
        if isinstance(value, ExecutionResult):
            return value
        return ExecutionResult(outputs=tuple(Path(path) for path in value))

    def run_node(self, node_id: str, *, refresh_all: bool = True) -> ExecutionResult:
        self.refresh_ready(None if refresh_all else (node_id,))
        node = self.definition.node(node_id)
        state = self.store.read_state()
        status = NodeStatus(state["nodes"][node_id]["status"])
        if status == NodeStatus.PASSED and self.artifacts.verify(node_id):
            raw = self.artifacts.read()["nodes"][node_id]
            return ExecutionResult(
                outputs=tuple(Path(item["path"]) for item in raw["artifacts"]),
                detail="Reused verified artifacts",
                metadata=dict(raw.get("metadata") or {}),
            )
        if status != NodeStatus.READY:
            raise WorkflowStateError(f"Node {node_id} is not ready: {status.value}")
        executor = self.executors.get(node.kind)
        if executor is None:
            self.store.transition(
                node_id, NodeStatus.BLOCKED,
                detail=f"No executor is registered for node kind {node.kind}",
            )
            raise WorkflowStateError(f"No executor registered for {node.kind}")
        fingerprint = state["nodes"][node_id].get("input_fingerprint")
        self.store.transition(
            node_id, NodeStatus.RUNNING,
            detail="Node executor started", input_fingerprint=fingerprint,
        )
        context = NodeContext(self.root, self.definition, node, self.store)
        try:
            result = self._normalize_result(executor(context))
            self.artifacts.register(node_id, result.outputs, metadata=result.metadata)
            self.store.update_progress(node_id, 1, 1, "node", detail=result.detail or "Completed")
            self.store.transition(
                node_id, NodeStatus.PASSED,
                detail=result.detail or "Node completed and outputs verified",
                input_fingerprint=fingerprint,
            )
            return result
        except WorkflowCancelled as exc:
            self.store.transition(node_id, NodeStatus.PAUSING, detail=str(exc))
            self.store.transition(node_id, NodeStatus.PAUSED, detail=str(exc))
            raise
        except WorkflowBlocked as exc:
            self.store.transition(
                node_id, NodeStatus.BLOCKED,
                detail=exc.detail,
                error={
                    "type": "WorkflowBlocked",
                    "message": exc.detail,
                    "remediation": exc.remediation,
                },
            )
            raise
        except Exception as exc:
            self.store.transition(
                node_id, NodeStatus.FAILED,
                detail=f"{type(exc).__name__}: {exc}",
                error={
                    "type": type(exc).__name__,
                    "message": str(exc),
                    "traceback": "".join(traceback.format_exception(exc))[-12000:],
                },
            )
            raise

    def run(self, selected: Iterable[str] | None = None) -> dict[str, ExecutionResult]:
        selected_ids = set(selected) if selected is not None else set(self.definition.topological_order())
        unknown = selected_ids - set(self.definition.topological_order())
        if unknown:
            raise WorkflowStateError("Unknown selected workflow node(s): " + ", ".join(sorted(unknown)))
        results: dict[str, ExecutionResult] = {}
        for node_id in self.definition.topological_order():
            if node_id not in selected_ids:
                continue
            self.refresh_ready()
            status = NodeStatus(self.store.read_state()["nodes"][node_id]["status"])
            if status == NodeStatus.PASSED:
                if self.artifacts.verify(node_id):
                    continue
                self.store.transition(
                    node_id, NodeStatus.STALE,
                    detail="Registered artifacts no longer match the filesystem",
                )
                self.refresh_ready()
            results[node_id] = self.run_node(node_id)
        return results
