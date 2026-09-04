"""Persistent, input-aware audit records for validation checks."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from .checkpoint import file_fingerprints, fingerprint


class CheckRecordStore:
    """Keep latest check records plus an append-only history.

    A passing record is reusable only while its scoped context, input contents,
    and recorded output contents are unchanged. Failed checks remain visible in
    the audit history but are never treated as reusable success.
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.directory = self.root / ".checks"
        self.log_dir = self.root / "logs"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.history = self.log_dir / "checks.jsonl"

    @staticmethod
    def _name(name: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name)).strip("._")
        if not safe:
            raise ValueError("Check name cannot be empty")
        return safe

    def marker(self, name: str) -> Path:
        return self.directory / f"{self._name(name)}.json"

    @staticmethod
    def _input_state(inputs: Iterable[Path]) -> list[dict[str, Any]]:
        return file_fingerprints(Path(path) for path in inputs)

    def signature(
        self, context: Mapping[str, Any], inputs: Iterable[Path] = (),
    ) -> tuple[str, list[dict[str, Any]]]:
        input_state = self._input_state(inputs)
        return fingerprint({"context": dict(context), "inputs": input_state}), input_state

    def current(
        self,
        name: str,
        context: Mapping[str, Any],
        *,
        inputs: Iterable[Path] = (),
        outputs: Iterable[Path] = (),
    ) -> dict[str, Any] | None:
        marker = self.marker(name)
        if not marker.is_file():
            return None
        try:
            record = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        signature, _input_state = self.signature(context, inputs)
        if record.get("status") != "PASS" or record.get("signature") != signature:
            return None
        expected_outputs = record.get("outputs", [])
        current_outputs = file_fingerprints(Path(path) for path in outputs)
        if expected_outputs != current_outputs:
            return None
        if any(item.get("missing") or int(item.get("size", 0)) <= 0 for item in current_outputs):
            return None
        return record

    def _write(self, name: str, record: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(record)
        marker = self.marker(name)
        temporary = marker.with_name(marker.name + ".tmp")
        payload = json.dumps(data, indent=2, ensure_ascii=False, default=str)
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(marker)
        with self.history.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(data, ensure_ascii=False, default=str) + "\n")
        return data

    def record(
        self,
        name: str,
        status: str,
        context: Mapping[str, Any],
        *,
        inputs: Iterable[Path] = (),
        outputs: Iterable[Path] = (),
        details: Mapping[str, Any] | None = None,
        error: BaseException | None = None,
    ) -> dict[str, Any]:
        normalized_status = str(status).upper()
        if normalized_status not in {"PASS", "FAIL", "WARNING"}:
            raise ValueError(f"Unsupported check status: {status}")
        signature, input_state = self.signature(context, inputs)
        output_state = file_fingerprints(Path(path) for path in outputs)
        record: dict[str, Any] = {
            "schema_version": 1,
            "check": self._name(name),
            "status": normalized_status,
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "signature": signature,
            "inputs": input_state,
            "outputs": output_state,
            "details": dict(details or {}),
        }
        if error is not None:
            record["error"] = {"type": type(error).__name__, "message": str(error)}
        return self._write(name, record)

    def pass_check(
        self,
        name: str,
        context: Mapping[str, Any],
        *,
        inputs: Iterable[Path] = (),
        outputs: Iterable[Path] = (),
        details: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.record(
            name, "PASS", context, inputs=inputs, outputs=outputs, details=details,
        )

    def fail_check(
        self,
        name: str,
        context: Mapping[str, Any],
        error: BaseException,
        *,
        inputs: Iterable[Path] = (),
        details: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.record(
            name, "FAIL", context, inputs=inputs, details=details, error=error,
        )

    def status(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for marker in sorted(self.directory.glob("*.json")):
            try:
                records.append(json.loads(marker.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                records.append({"check": marker.stem, "status": "INVALID"})
        return records


__all__ = ["CheckRecordStore"]
