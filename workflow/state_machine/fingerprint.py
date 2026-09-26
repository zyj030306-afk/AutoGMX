"""Stable workflow and node fingerprints with downstream invalidation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from ..checkpoint import output_fingerprints
from .schema import NodeDefinition, WorkflowDefinition


def stable_hash(value: Any) -> str:
    payload = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def definition_fingerprint(definition: WorkflowDefinition) -> str:
    return stable_hash(definition.to_dict())


def file_state(paths: list[Path]) -> list[dict[str, Any]]:
    return output_fingerprints(paths)


def _capability_view(node: NodeDefinition, capabilities: Mapping[str, Any]) -> Mapping[str, Any]:
    scope = node.metadata.get("capability_scope")
    if not scope:
        return capabilities
    if isinstance(scope, str):
        scope = [scope]
    if not isinstance(scope, (list, tuple)):
        return capabilities
    return {str(key): capabilities.get(str(key)) for key in scope}


def desired_node_fingerprints(
    definition: WorkflowDefinition,
    *,
    capabilities: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Fingerprint node parameters plus the desired fingerprints of dependencies."""
    capabilities = dict(capabilities or {})
    result: dict[str, str] = {}
    for node_id in definition.topological_order():
        node = definition.node(node_id)
        result[node_id] = stable_hash({
            "kind": node.kind,
            "params": dict(node.params),
            "resources": dict(node.resources),
            "dependencies": {dependency: result[dependency] for dependency in node.depends_on},
            "capabilities": _capability_view(node, capabilities),
        })
    return result


def stale_nodes(
    definition: WorkflowDefinition,
    state: Mapping[str, Any],
    desired: Mapping[str, str],
) -> set[str]:
    """Return changed passed nodes and all of their descendants."""
    records = state.get("nodes", {})
    changed: set[str] = set()
    if not isinstance(records, Mapping):
        return set(definition.topological_order())
    for node in definition.nodes:
        raw = records.get(node.id, {})
        if not isinstance(raw, Mapping):
            changed.add(node.id)
            continue
        if raw.get("status") == "passed" and raw.get("input_fingerprint") != desired.get(node.id):
            changed.add(node.id)
    return definition.descendants(sorted(changed)) if changed else set()
