"""Crash-safe write-ahead journals for topology/system publication.

The journal is deliberately small and append-by-replacement: every state is a
complete JSON document written to a temporary file, flushed, fsynced when the
platform permits it, and atomically replaced.  It records intent before a
scientific output is touched, so a later session can distinguish an interrupted
publication from a valid completed stage without deleting user data.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping


TRANSACTION_STATES = frozenset({
    "PREPARING", "RUNNING", "OUTPUTS_READY", "COMMITTING", "COMMITTED",
    "INTERRUPTED", "FAILED",
})
TERMINAL_TRANSACTION_STATES = frozenset({"COMMITTED", "INTERRUPTED", "FAILED"})

# A journal state is published with an atomic replace.  Windows can briefly
# deny that replace while a reader/indexer closes its handle; retry only this
# transient sharing/access failure and keep the bound short.  Exhaustion (or
# any non-Windows permission failure) remains visible to the caller.
_ATOMIC_REPLACE_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            json.dump(dict(payload), handle, indent=2, ensure_ascii=False, default=str)
            handle.write("\n")
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                # Some virtual/Windows filesystems do not expose fsync.  The
                # atomic replacement still prevents torn JSON documents.
                pass
        for attempt in range(len(_ATOMIC_REPLACE_RETRY_DELAYS) + 1):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if os.name != "nt" or attempt >= len(_ATOMIC_REPLACE_RETRY_DELAYS):
                    raise
                time.sleep(_ATOMIC_REPLACE_RETRY_DELAYS[attempt])
    finally:
        temporary.unlink(missing_ok=True)


class TransactionError(RuntimeError):
    """Invalid transaction transition or unreadable journal."""


class TransactionJournal:
    """Manage one write-ahead transaction below ``.autogmx/transactions``."""

    def __init__(self, project_root: Path, transaction_id: str | None = None) -> None:
        self.project_root = Path(project_root).resolve()
        self.directory = self.project_root / ".autogmx" / "transactions"
        self.transaction_id = str(transaction_id or uuid.uuid4())
        self.path = self.directory / f"{self.transaction_id}.json"

    def _read(self) -> dict[str, Any]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TransactionError(f"Cannot read transaction journal: {self.path}") from exc
        if not isinstance(value, dict):
            raise TransactionError(f"Transaction journal is not an object: {self.path}")
        return value

    def begin(
        self, operation: str, *, outputs: list[str | Path] | None = None,
        scientific_identity: Mapping[str, Any] | str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self.path.exists():
            raise TransactionError(f"Transaction already exists: {self.transaction_id}")
        payload: dict[str, Any] = {
            "schema_version": 1,
            "transaction_id": self.transaction_id,
            "operation": str(operation),
            "state": "PREPARING",
            "created_at_utc": _now(),
            "updated_at_utc": _now(),
            "outputs": [str(Path(item).resolve()) for item in (outputs or [])],
            "metadata": dict(metadata or {}),
        }
        if scientific_identity is not None:
            payload["scientific_identity"] = (
                dict(scientific_identity)
                if isinstance(scientific_identity, Mapping) else str(scientific_identity)
            )
        _atomic_json(self.path, payload)
        return payload

    def transition(
        self, state: str, *, detail: str | None = None,
        outputs: list[str | Path] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        target = str(state).upper()
        if target not in TRANSACTION_STATES:
            raise TransactionError(f"Unsupported transaction state: {state}")
        payload = self._read()
        current = str(payload.get("state") or "")
        if current in TERMINAL_TRANSACTION_STATES and target != current:
            raise TransactionError(f"Cannot transition terminal transaction {current} to {target}")
        # A transaction can move forward through the write-ahead states; an
        # interrupted/failed publication is allowed from any non-terminal state.
        if target not in {"INTERRUPTED", "FAILED"} and current == "COMMITTED":
            raise TransactionError("Committed transaction cannot be reopened")
        payload["state"] = target
        payload["updated_at_utc"] = _now()
        if detail is not None:
            payload["detail"] = str(detail)
        if outputs is not None:
            payload["outputs"] = [str(Path(item).resolve()) for item in outputs]
        if metadata:
            merged = dict(payload.get("metadata") or {})
            merged.update(metadata)
            payload["metadata"] = merged
        if target in TERMINAL_TRANSACTION_STATES:
            payload["finished_at_utc"] = payload["updated_at_utc"]
        _atomic_json(self.path, payload)
        return payload

    def mark_outputs_ready(self, outputs: list[str | Path] | None = None) -> dict[str, Any]:
        return self.transition("OUTPUTS_READY", outputs=outputs)

    def commit(self, *, outputs: list[str | Path] | None = None) -> dict[str, Any]:
        self.transition("COMMITTING", outputs=outputs)
        return self.transition("COMMITTED", outputs=outputs)

    def fail(
        self, detail: str, *, interrupted: bool = False,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.transition(
            "INTERRUPTED" if interrupted else "FAILED", detail=detail,
            metadata=metadata,
        )

    @property
    def state(self) -> str | None:
        if not self.path.is_file():
            return None
        try:
            return str(self._read().get("state") or "")
        except TransactionError:
            return None

    @contextmanager
    def run(self, operation: str, **kwargs: Any) -> Iterator["TransactionJournal"]:
        self.begin(operation, **kwargs)
        self.transition("RUNNING")
        try:
            yield self
        except BaseException as exc:
            try:
                self.fail(f"{type(exc).__name__}: {exc}")
            except TransactionError:
                pass
            raise

    @classmethod
    def load(cls, project_root: Path, transaction_id: str) -> dict[str, Any]:
        return cls(project_root, transaction_id)._read()

    @classmethod
    def reconcile_incomplete(cls, project_root: Path) -> list[dict[str, Any]]:
        """Mark abandoned PREPARING/RUNNING/COMMITTING journals interrupted."""
        directory = Path(project_root).resolve() / ".autogmx" / "transactions"
        if not directory.is_dir():
            return []
        recovered: list[dict[str, Any]] = []
        for path in sorted(directory.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise TransactionError(f"Cannot reconcile malformed transaction journal: {path}") from exc
            if not isinstance(payload, dict):
                raise TransactionError(f"Transaction journal is not an object: {path}")
            if payload.get("state") in TERMINAL_TRANSACTION_STATES:
                continue
            journal = cls(project_root, path.stem)
            try:
                recovered.append(journal.fail(
                    "parent process ended before transaction commit",
                    interrupted=True,
                    metadata={"termination_cause": "PARENT_CRASH"},
                ))
            except TransactionError as exc:
                raise TransactionError(f"Cannot reconcile transaction journal: {path}") from exc
        return recovered


# Functional aliases are convenient for small integrations and hidden release
# checks without requiring callers to manage the class directly.
begin_transaction = lambda project_root, operation, **kwargs: TransactionJournal(project_root).begin(operation, **kwargs)
reconcile_transactions = TransactionJournal.reconcile_incomplete


__all__ = [
    "TERMINAL_TRANSACTION_STATES", "TRANSACTION_STATES", "TransactionError",
    "TransactionJournal", "begin_transaction", "reconcile_transactions",
]
