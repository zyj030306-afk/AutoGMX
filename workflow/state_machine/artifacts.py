"""Verified workflow artifact manifest."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..checkpoint import output_fingerprints


class ArtifactError(RuntimeError):
    """Raised when an expected artifact is missing or was modified."""


class ArtifactManifest:
    def __init__(self, project_root: Path) -> None:
        self.root = Path(project_root)
        self.path = self.root / "artifacts.json"

    def read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"schema_version": 1, "nodes": {}}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ArtifactError(f"Cannot read artifact manifest: {exc}") from exc
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            raise ArtifactError("Invalid artifact manifest schema")
        raw.setdefault("nodes", {})
        return raw

    def register(
        self,
        node_id: str,
        paths: Iterable[Path],
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        path_list = [Path(path) for path in paths]
        records = output_fingerprints(path_list)
        bad = [item.get("path") for item in records if item.get("missing") or int(item.get("size", 0)) <= 0]
        if bad:
            raise ArtifactError("Cannot register missing/empty artifact(s): " + ", ".join(map(str, bad)))
        manifest = self.read()
        manifest["nodes"][node_id] = {
            "registered_at_utc": datetime.now(timezone.utc).isoformat(),
            "artifacts": records,
            "metadata": dict(metadata or {}),
        }
        self._write(manifest)
        return records

    def verify(self, node_id: str) -> bool:
        manifest = self.read()
        raw = manifest.get("nodes", {}).get(node_id)
        if not isinstance(raw, Mapping):
            return False
        recorded = raw.get("artifacts")
        if not isinstance(recorded, list):
            return False
        paths = [Path(str(item.get("path"))) for item in recorded if isinstance(item, Mapping)]
        return output_fingerprints(paths) == recorded

    def _write(self, payload: Mapping[str, Any]) -> None:
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(dict(payload), indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        os.replace(temporary, self.path)
