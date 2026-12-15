"""Reviewed ordinary-mode and publication-profile workflow templates."""

from __future__ import annotations

import copy
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

import yaml


TEMPLATE_FILES = {
    "quick_check": "workflow_template_quick.yaml",
    "standard_md": "workflow_template_standard.yaml",
    "plas5k": "workflow_template_plas5k.yaml",
    "esmacs_style": "workflow_template_esmacs.yaml",
}


class WorkflowTemplateError(ValueError):
    """Raised when a reviewed template is missing or malformed."""


def _config_directory() -> Path:
    return Path(__file__).resolve().parents[1] / "config"


def available_workflow_templates() -> list[dict[str, Any]]:
    result = []
    for template_id in TEMPLATE_FILES:
        profile = load_workflow_template(template_id)
        result.append({
            "id": template_id,
            "version": int(profile["version"]),
            "title": str(profile["title"]),
            "description": str(profile.get("description") or ""),
        })
    return result


@lru_cache(maxsize=len(TEMPLATE_FILES))
def _parse_template(source: str) -> dict[str, Any]:
    # Key by contents so edits are visible even with coarse filesystem timestamps.
    return yaml.safe_load(source)


def load_workflow_template(template_id: str) -> dict[str, Any]:
    key = str(template_id or "").strip().lower()
    if key not in TEMPLATE_FILES:
        raise WorkflowTemplateError(
            f"Unknown workflow template {template_id!r}; choose one of {', '.join(TEMPLATE_FILES)}"
        )
    path = _config_directory() / TEMPLATE_FILES[key]
    try:
        raw = _parse_template(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise WorkflowTemplateError(f"Cannot read workflow template {path}: {exc}") from exc
    if not isinstance(raw, dict) or int(raw.get("schema_version", 0)) != 1:
        raise WorkflowTemplateError(f"Unsupported workflow template schema: {path}")
    if raw.get("id") != key or int(raw.get("version", 0)) < 1:
        raise WorkflowTemplateError(f"Workflow template id/version mismatch: {path}")
    for required in ("title", "defaults", "protocol", "evidence"):
        if required not in raw:
            raise WorkflowTemplateError(f"Workflow template {key} is missing {required}")
    return copy.deepcopy(raw)


def _merge(target: dict[str, Any], source: Mapping[str, Any]) -> None:
    for key, value in source.items():
        if isinstance(value, Mapping) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)


def apply_workflow_template(
    config: Mapping[str, Any], template_id: str, *, mode: str = "template",
) -> dict[str, Any]:
    """Return a project configuration with the selected profile materialized."""
    profile = load_workflow_template(template_id)
    result = copy.deepcopy(dict(config))
    _merge(result, profile["defaults"])
    result["workflow"] = {
        "schema_version": 1,
        "mode": str(mode),
        "template_id": str(profile["id"]),
        "template_version": int(profile["version"]),
        "template_title": str(profile["title"]),
        "protocol": copy.deepcopy(profile["protocol"]),
        "evidence": copy.deepcopy(profile["evidence"]),
        "expert_overrides": {},
    }
    return result
