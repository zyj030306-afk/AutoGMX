"""Fail-closed recovery of an abandoned AutoGMX run generation.

This module intentionally never signals, kills, or attaches to a process.  It
only permits a new generation after every process recorded by the old one is
proved gone.  A live or incompletely identified process is an admission error,
not an invitation to take ownership of it.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .runtime_state import CONTROL, RuntimeStateStore, project_id_for_root
from .transactions import TransactionError, TransactionJournal


class RuntimeRecoveryBlocked(RuntimeError):
    """The prior generation cannot be safely classified as abandoned."""


@dataclass(frozen=True)
class ProcessAssessment:
    state: str
    diagnostic: str


def _psutil():
    try:
        import psutil
    except ImportError as exc:  # A missing verifier is not evidence of death.
        raise RuntimeRecoveryBlocked("psutil is required to verify runtime ownership") from exc
    return psutil


def _same_path(left: object, right: object) -> bool:
    try:
        return Path(str(left)).resolve() == Path(str(right)).resolve()
    except (OSError, TypeError, ValueError):
        return False


def _same_executable(left: object, right: object) -> bool:
    if not isinstance(left, str) or not left.strip() or not isinstance(right, str) or not right.strip():
        return False
    try:
        return Path(left).resolve() == Path(right).resolve()
    except (OSError, TypeError, ValueError):
        return os.path.normcase(left) == os.path.normcase(right)


def assess_process_record(record: Mapping[str, Any], *, project_root: Path,
                          run_id: str, project_id: str) -> ProcessAssessment:
    """Classify a registered child as DEAD, LIVE, or AMBIGUOUS.

    A PID creation-time mismatch is proof that the registered process has
    exited and its PID was recycled.  All other identity disagreement while a
    process still exists is ambiguous and blocks a duplicate launch.
    """
    if not isinstance(record, Mapping):
        return ProcessAssessment("AMBIGUOUS", "runtime process record is not an object")
    required = ("pid", "creation_time", "executable", "project_root", "run_id", "project_id")
    if any(record.get(key) is None or record.get(key) == "" for key in required):
        return ProcessAssessment("AMBIGUOUS", "runtime process identity is incomplete")
    try:
        pid = int(record["pid"])
        created = float(record["creation_time"])
    except (TypeError, ValueError):
        return ProcessAssessment("AMBIGUOUS", "runtime process PID or creation time is invalid")
    if record.get("run_id") != run_id or record.get("project_id") != project_id:
        return ProcessAssessment("AMBIGUOUS", "runtime process session identity does not match runtime generation")
    if not _same_path(record.get("project_root"), project_root):
        return ProcessAssessment("AMBIGUOUS", "runtime process project root does not match this project")
    if project_id_for_root(project_root) != project_id:
        return ProcessAssessment("AMBIGUOUS", "runtime project identity does not match project root")
    psutil = _psutil()
    try:
        process = psutil.Process(pid)
        if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
            return ProcessAssessment("DEAD", "registered process is no longer running")
        live_created = float(process.create_time())
    except psutil.NoSuchProcess:
        return ProcessAssessment("DEAD", "registered process no longer exists")
    except psutil.AccessDenied:
        return ProcessAssessment("AMBIGUOUS", "permission denied while verifying registered process")
    except (OSError, ValueError) as exc:
        return ProcessAssessment("AMBIGUOUS", f"cannot verify registered process: {exc}")
    if live_created != created:
        return ProcessAssessment("DEAD", "registered PID has been recycled")
    try:
        live_executable = process.exe()
        live_cwd = process.cwd()
    except psutil.AccessDenied:
        return ProcessAssessment("AMBIGUOUS", "permission denied while reading process identity")
    except (OSError, ValueError) as exc:
        return ProcessAssessment("AMBIGUOUS", f"cannot read process identity: {exc}")
    if not _same_executable(record.get("executable"), live_executable):
        return ProcessAssessment("AMBIGUOUS", "registered executable does not match live process")
    if not isinstance(live_cwd, str) or not _same_path(record.get("cwd"), live_cwd):
        return ProcessAssessment("AMBIGUOUS", "registered working directory does not match live process")
    try:
        Path(live_cwd).resolve().relative_to(project_root.resolve())
    except (OSError, ValueError):
        return ProcessAssessment("AMBIGUOUS", "live process working directory is outside project")
    return ProcessAssessment("LIVE", "registered process identity is live and belongs to this generation")


def _read_runtime(root: Path) -> dict[str, Any] | None:
    path = Path(root) / CONTROL / "runtime.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeRecoveryBlocked("runtime state is malformed; refusing recovery") from exc
    if not isinstance(payload, dict):
        raise RuntimeRecoveryBlocked("runtime state must be a JSON object")
    return payload


def reconcile_project_crash(root: Path) -> dict[str, Any]:
    """Reconcile a dead RUNNING generation while the project locks are held.

    The returned evidence is purely diagnostic.  It never deletes simulation
    output, checkpoints, topology metadata, or journal files.
    """
    root = Path(root).resolve()
    payload = _read_runtime(root)
    recovered: dict[str, Any] = {"runtime_recovered": False, "transactions_recovered": []}
    if payload is None:
        try:
            recovered["transactions_recovered"] = TransactionJournal.reconcile_incomplete(root)
        except TransactionError as exc:
            raise RuntimeRecoveryBlocked("transaction journal cannot be reconciled safely") from exc
        return recovered
    run_id = payload.get("run_id")
    project_id = payload.get("project_id")
    state = str(payload.get("workflow_state", payload.get("state", ""))).upper()
    if state == "RUNNING":
        if not isinstance(run_id, str) or not run_id or not isinstance(project_id, str) or not project_id:
            raise RuntimeRecoveryBlocked("running runtime state has no generation identity")
        if project_id != project_id_for_root(root):
            raise RuntimeRecoveryBlocked("running runtime state belongs to another project")
        records = payload.get("processes", [])
        if records is not None and not isinstance(records, list):
            raise RuntimeRecoveryBlocked("running runtime state has invalid process records")
        assessments = [
            assess_process_record(record, project_root=root, run_id=run_id, project_id=project_id)
            for record in records or []
        ]
        live = [item.diagnostic for item in assessments if item.state == "LIVE"]
        uncertain = [item.diagnostic for item in assessments if item.state == "AMBIGUOUS"]
        if live:
            raise RuntimeRecoveryBlocked("previous runtime still owns a live process: " + "; ".join(live))
        if uncertain:
            raise RuntimeRecoveryBlocked("previous runtime process ownership is ambiguous: " + "; ".join(uncertain))
        RuntimeStateStore(root, run_id, project_id).interrupt_for_parent_crash()
        recovered.update({
            "runtime_recovered": True,
            "previous_run_id": run_id,
            "previous_state": "RUNNING",
            "process_assessments": [item.__dict__ for item in assessments],
        })
        # Do this only after the durable runtime handover.  Stage state and
        # transactions then agree that the prior parent crashed.
        from .stage_status import settle_active_stages
        settle_active_stages(
            root, "interrupted", detail="Parent AutoGMX process crashed",
            termination_cause="PARENT_CRASH", strict=True,
        )
    try:
        recovered["transactions_recovered"] = TransactionJournal.reconcile_incomplete(root)
    except TransactionError as exc:
        raise RuntimeRecoveryBlocked("transaction journal cannot be reconciled safely") from exc
    return recovered


__all__ = [
    "ProcessAssessment", "RuntimeRecoveryBlocked", "assess_process_record",
    "reconcile_project_crash",
]
