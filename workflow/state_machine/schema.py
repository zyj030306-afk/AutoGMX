"""Versioned, dependency-free workflow definition schema."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence


IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$")


class WorkflowSchemaError(ValueError):
    """Raised when a graph definition is incomplete or cyclic."""


class NodeStatus(str, Enum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    PAUSING = "pausing"
    PAUSED = "paused"
    INTERRUPTED = "interrupted"
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"
    SKIPPED = "skipped"
    STALE = "stale"
    CANCELLED = "cancelled"


ALLOWED_TRANSITIONS: dict[NodeStatus, set[NodeStatus]] = {
    NodeStatus.PENDING: {
        NodeStatus.READY, NodeStatus.BLOCKED, NodeStatus.SKIPPED,
        NodeStatus.CANCELLED, NodeStatus.STALE,
    },
    NodeStatus.READY: {
        NodeStatus.RUNNING, NodeStatus.BLOCKED, NodeStatus.SKIPPED,
        NodeStatus.CANCELLED, NodeStatus.STALE,
    },
    NodeStatus.RUNNING: {
        NodeStatus.PAUSING, NodeStatus.PASSED, NodeStatus.FAILED,
        NodeStatus.BLOCKED, NodeStatus.INTERRUPTED, NodeStatus.CANCELLED,
    },
    NodeStatus.PAUSING: {
        NodeStatus.PAUSED, NodeStatus.INTERRUPTED,
        NodeStatus.FAILED, NodeStatus.CANCELLED,
    },
    NodeStatus.PAUSED: {
        NodeStatus.RUNNING, NodeStatus.CANCELLED, NodeStatus.STALE,
    },
    NodeStatus.INTERRUPTED: {
        NodeStatus.READY, NodeStatus.RUNNING,
        NodeStatus.CANCELLED, NodeStatus.STALE,
    },
    NodeStatus.PASSED: {NodeStatus.STALE},
    NodeStatus.FAILED: {
        NodeStatus.READY, NodeStatus.RUNNING,
        NodeStatus.CANCELLED, NodeStatus.STALE,
    },
    NodeStatus.BLOCKED: {
        NodeStatus.READY, NodeStatus.SKIPPED,
        NodeStatus.CANCELLED, NodeStatus.STALE,
    },
    NodeStatus.SKIPPED: {NodeStatus.READY, NodeStatus.STALE},
    NodeStatus.STALE: {NodeStatus.READY, NodeStatus.CANCELLED},
    NodeStatus.CANCELLED: {NodeStatus.READY, NodeStatus.STALE},
}


def can_transition(current: NodeStatus, target: NodeStatus) -> bool:
    return current == target or target in ALLOWED_TRANSITIONS[current]


def _identifier(value: object, label: str) -> str:
    text = str(value or "").strip()
    if not IDENTIFIER.fullmatch(text):
        raise WorkflowSchemaError(
            f"{label} must start with a letter and contain only letters, digits, '.', ':', '_' or '-': {text!r}"
        )
    return text


@dataclass(frozen=True)
class NodeDefinition:
    """One immutable node in a workflow definition."""

    id: str
    kind: str
    title: str
    depends_on: tuple[str, ...] = ()
    params: Mapping[str, Any] = field(default_factory=dict)
    optional: bool = False
    hard_gate: bool = False
    resources: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _identifier(self.id, "node id"))
        object.__setattr__(self, "kind", _identifier(self.kind, "node kind"))
        title = str(self.title or "").strip()
        if not title:
            raise WorkflowSchemaError(f"Node {self.id!r} needs a non-empty title")
        object.__setattr__(self, "title", title)
        dependencies = tuple(_identifier(value, "dependency id") for value in self.depends_on)
        if len(set(dependencies)) != len(dependencies):
            raise WorkflowSchemaError(f"Node {self.id!r} contains duplicate dependencies")
        if self.id in dependencies:
            raise WorkflowSchemaError(f"Node {self.id!r} cannot depend on itself")
        object.__setattr__(self, "depends_on", dependencies)
        object.__setattr__(self, "params", dict(self.params))
        object.__setattr__(self, "resources", dict(self.resources))
        object.__setattr__(self, "metadata", dict(self.metadata))

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "NodeDefinition":
        return cls(
            id=str(raw.get("id") or ""),
            kind=str(raw.get("kind") or ""),
            title=str(raw.get("title") or raw.get("id") or ""),
            depends_on=tuple(raw.get("depends_on") or ()),
            params=dict(raw.get("params") or {}),
            optional=bool(raw.get("optional", False)),
            hard_gate=bool(raw.get("hard_gate", False)),
            resources=dict(raw.get("resources") or {}),
            metadata=dict(raw.get("metadata") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "depends_on": list(self.depends_on),
            "params": dict(self.params),
            "optional": self.optional,
            "hard_gate": self.hard_gate,
            "resources": dict(self.resources),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class WorkflowDefinition:
    """A validated acyclic workflow graph."""

    id: str
    template_id: str
    template_version: int
    nodes: tuple[NodeDefinition, ...]
    schema_version: int = 1
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _identifier(self.id, "workflow id"))
        object.__setattr__(self, "template_id", _identifier(self.template_id, "template id"))
        if int(self.schema_version) != 1:
            raise WorkflowSchemaError(f"Unsupported workflow schema version: {self.schema_version}")
        if int(self.template_version) < 1:
            raise WorkflowSchemaError("template_version must be at least 1")
        nodes = tuple(self.nodes)
        identifiers = [node.id for node in nodes]
        if not nodes:
            raise WorkflowSchemaError("Workflow must contain at least one node")
        if len(set(identifiers)) != len(identifiers):
            raise WorkflowSchemaError("Workflow contains duplicate node ids")
        known = set(identifiers)
        for node in nodes:
            missing = sorted(set(node.depends_on) - known)
            if missing:
                raise WorkflowSchemaError(
                    f"Node {node.id!r} depends on unknown node(s): {', '.join(missing)}"
                )
        object.__setattr__(self, "nodes", nodes)
        object.__setattr__(self, "metadata", dict(self.metadata))
        self.topological_order()

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "WorkflowDefinition":
        node_rows = raw.get("nodes")
        if not isinstance(node_rows, Sequence) or isinstance(node_rows, (str, bytes)):
            raise WorkflowSchemaError("workflow nodes must be a list")
        return cls(
            id=str(raw.get("id") or ""),
            template_id=str(raw.get("template_id") or "custom"),
            template_version=int(raw.get("template_version", 1)),
            nodes=tuple(NodeDefinition.from_dict(row) for row in node_rows),
            schema_version=int(raw.get("schema_version", 1)),
            metadata=dict(raw.get("metadata") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "id": self.id,
            "template_id": self.template_id,
            "template_version": self.template_version,
            "metadata": dict(self.metadata),
            "nodes": [node.to_dict() for node in self.nodes],
        }

    def node(self, node_id: str) -> NodeDefinition:
        for node in self.nodes:
            if node.id == node_id:
                return node
        raise KeyError(node_id)

    def topological_order(self) -> tuple[str, ...]:
        indegree = {node.id: len(node.depends_on) for node in self.nodes}
        children: dict[str, list[str]] = {node.id: [] for node in self.nodes}
        source_order = {node.id: index for index, node in enumerate(self.nodes)}
        for node in self.nodes:
            for dependency in node.depends_on:
                children[dependency].append(node.id)
        ready = sorted(
            (node_id for node_id, count in indegree.items() if count == 0),
            key=source_order.__getitem__,
        )
        result: list[str] = []
        while ready:
            current = ready.pop(0)
            result.append(current)
            for child in children[current]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child)
                    ready.sort(key=source_order.__getitem__)
        if len(result) != len(self.nodes):
            cyclic = sorted(node_id for node_id, count in indegree.items() if count > 0)
            raise WorkflowSchemaError(
                "Workflow dependency graph contains a cycle involving: " + ", ".join(cyclic)
            )
        return tuple(result)

    def descendants(self, node_ids: Sequence[str]) -> set[str]:
        children: dict[str, set[str]] = {node.id: set() for node in self.nodes}
        for node in self.nodes:
            for dependency in node.depends_on:
                children[dependency].add(node.id)
        result = set(node_ids)
        queue = list(node_ids)
        while queue:
            current = queue.pop(0)
            for child in children.get(current, set()):
                if child not in result:
                    result.add(child)
                    queue.append(child)
        return result
