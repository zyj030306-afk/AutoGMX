"""Durable, machine-readable installation progress for CLI and GUI clients."""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROGRESS_MARKER = "@@AUTOGMX_PROGRESS@@"


def parse_progress_line(line: str) -> dict[str, Any] | None:
    """Parse one installer progress line; ordinary log lines return ``None``."""
    text = line.strip()
    if not text.startswith(PROGRESS_MARKER):
        return None
    raw = text[len(PROGRESS_MARKER):].strip()
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def read_install_progress(prefix: Path | str) -> dict[str, Any] | None:
    """Read the last durable progress snapshot without changing the install."""
    path = Path(prefix) / "install" / "install-progress.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


class InstallProgress:
    """Write atomic status snapshots and emit parseable stdout events."""

    def __init__(self, prefix: Path | str, *, action: str = "install") -> None:
        self.prefix = Path(prefix).expanduser().resolve()
        self.path = self.prefix / "install" / "install-progress.json"
        self.action = action
        self.started_utc = datetime.now(timezone.utc).isoformat()
        self.started_monotonic = time.monotonic()
        self.percent = 0
        self.stage = "准备开始"
        self.checks: list[dict[str, Any]] = []

    def _payload(self, *, status: str, event: str, detail: str = "") -> dict[str, Any]:
        return {
            "schema_version": 1,
            "action": self.action,
            "status": status,
            "event": event,
            "percent": self.percent,
            "stage": self.stage,
            "detail": detail,
            "elapsed_seconds": round(max(0.0, time.monotonic() - self.started_monotonic), 1),
            "started_utc": self.started_utc,
            "updated_utc": datetime.now(timezone.utc).isoformat(),
            "checks": list(self.checks),
        }

    def _emit(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        staged = tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=self.path.name + ".",
                                             suffix=".tmp", mode="w", encoding="utf-8", delete=False)
        try:
            with staged:
                json.dump(payload, staged, indent=2, ensure_ascii=False)
            for attempt in range(5):
                try:
                    os.replace(staged.name, self.path)
                    break
                except PermissionError as exc:
                    # A Windows reader can briefly deny replacement. Reuse this
                    # writer's closed file and surface a persistent denial.
                    if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 4:
                        raise
                    time.sleep(0.025 * 2**attempt)
        finally:
            Path(staged.name).unlink(missing_ok=True)
        line = PROGRESS_MARKER + " " + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        try:
            print(line, flush=True)
        except UnicodeEncodeError:
            print(PROGRESS_MARKER + " " + json.dumps(payload, ensure_ascii=True, separators=(",", ":")), flush=True)

    def update(self, percent: int | float, stage: str, detail: str = "") -> None:
        self.percent = max(self.percent, min(99, int(round(percent))))
        self.stage = str(stage)
        self._emit(self._payload(status="RUNNING", event="progress", detail=detail))

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        item = {"name": str(name), "ok": bool(ok), "detail": str(detail)}
        self.checks.append(item)
        self._emit(self._payload(status="RUNNING", event="check", detail=str(detail)))

    def finish(self, ok: bool, detail: str = "") -> None:
        self.percent = 100 if ok else self.percent
        self.stage = "安装与检查完成" if ok else "安装或检查失败"
        self._emit(self._payload(status="PASS" if ok else "FAIL", event="done", detail=str(detail)))

    def cancel(self, detail: str) -> None:
        self.stage = "已安全停止"
        self._emit(self._payload(status="CANCELLED", event="done", detail=detail))
