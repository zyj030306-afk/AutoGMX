"""Durable evidence trail for safe, cross-version project continuation."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


class RecoveryReport:
    """Append bounded, atomic resume decisions to the project report folder."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.path = self.project_root / "reports" / "resume_recovery.json"

    def record(
        self,
        step: str,
        action: str,
        reason: str,
        *,
        files: Iterable[Path] = (),
    ) -> Path:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("schema_version") != 1:
                payload = {}
        except (OSError, json.JSONDecodeError):
            payload = {}
        events = payload.get("events")
        if not isinstance(events, list):
            events = []
        events.append({
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "step": str(step),
            "action": str(action),
            "reason": str(reason),
            "files": [str(Path(item).expanduser().resolve()) for item in files],
        })
        payload = {
            "schema_version": 1,
            "project_root": str(self.project_root),
            "updated_at_utc": events[-1]["timestamp_utc"],
            "events": events[-1000:],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            with temporary.open("w", encoding="utf-8", newline="") as handle:
                handle.write(json.dumps(payload, indent=2, ensure_ascii=False))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
        return self.path
