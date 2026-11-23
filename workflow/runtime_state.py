"""Durable runtime and safe-stop state shared by workflow components."""
from __future__ import annotations
import json, os, time, uuid
import hashlib
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from .state_machine.store import _ATOMIC_REPLACE_RETRY_DELAYS, _file_lock, _write_text_atomic
from typing import Any

CONTROL = '.autogmx-control'


def validate_stop_request_payload(payload):
    """Validate the identity-bound schema without treating bad JSON as intent."""
    if not isinstance(payload, dict):
        return False, "stop request must be a JSON object"
    if payload.get("schema_version") != 2:
        return False, "schema_version must be 2"
    for key in ("request_id", "run_id", "project_id"):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            return False, f"{key} must be a non-empty string"
    if payload.get("requested_mode") not in {"SAFE", "FORCE"}:
        return False, "requested_mode must be SAFE or FORCE"
    if payload.get("status") not in {
        "REQUESTED", "STOP_REQUESTED", "SIGNAL_DISPATCHING",
        "SIGNAL_SENT", "CHECKPOINT_PENDING",
    }:
        return False, "status must identify an active stop request"
    if "reason" in payload and not isinstance(payload["reason"], str):
        return False, "reason must be a string"
    return True, ""
def project_id_for_root(root): return hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()
def _now(): return datetime.now(timezone.utc).isoformat()
def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2))
    except OSError as exc:
        raise RuntimeStateWriteError(str(exc)) from exc

class RuntimeStateWriteError(RuntimeError): pass

@dataclass
class ProcessRecord:
    run_id: str|None=None; project_id: str|None=None; stage: str|None=None; replica: int|None=None; pid: int|None=None
    creation_time: float|None=None; ppid: int|None=None; executable: str|None=None; command: list|None=None; cwd: str|None=None
    # ``cwd`` is often a stage/replica directory.  Keep the resolved project
    # root separately so ownership checks never mistake a stage path for the
    # project identity root.
    project_root: str|None=None
    process_group_id: int|None=None; checkpoint_paths: list|None=None; descendant_pids: list|None=None; descendant_identities: list|None=None; state: str='RUNNING'
    alive: bool|None=None; exit_code: int|None=None; identity: dict|None=None
    def to_dict(self):
        payload = asdict(self)
        if self.checkpoint_paths is not None:
            payload["checkpoint_paths"] = [str(path) for path in self.checkpoint_paths]
        return payload

@dataclass
class RuntimeSnapshot:
    run_id: str; project_id: str; state: str; updated_utc: str

def aggregate_stop_state(records):
    states=[(r.get('state') if isinstance(r,dict) else r.state) for r in records]
    if states and all(s == 'PROCESS_EXITED' for s in states):
        return 'PROCESS_EXITED'
    # Commands that already finished (including preflight tools) are not
    # participants in a stop of the currently running commands.
    states = [state for state in states if state != 'PROCESS_EXITED']
    if states and all(s == 'RUNNING' for s in states):
        return 'RUNNING'
    bad={'SAFE_STOP_TIMEOUT','SIGNAL_FAILED','STOPPED_FORCE','UNRESOLVED','FAILED'}
    if 'FAILED' in states: return 'FAILED'
    if 'SIGNAL_FAILED' in states: return 'SIGNAL_FAILED'
    if 'SAFE_STOP_TIMEOUT' in states: return 'SAFE_STOP_TIMEOUT'
    if 'STOPPED_FORCE' in states: return 'STOPPED_FORCE'
    if any(s in bad for s in states): return 'SIGNAL_FAILED'
    if states and all(s == 'STOPPED_SAFE' for s in states):
        return 'STOPPED_SAFE'
    if states and all(s == 'CHECKPOINT_VALID' for s in states):
        return 'CHECKPOINT_VALID'
    if 'SIGNAL_SENT' in states:
        return 'SIGNAL_SENT'
    return 'STOP_REQUESTED'

class RuntimeStateStore:
    def __init__(self, root, run_id, project_id): self.root=Path(root); self.run_id=run_id; self.project_id=project_id
    @property
    def path(self): return self.root/CONTROL/'runtime.json'

    def _active_generation_matches(self):
        """Return whether project admission currently owns this generation.

        ``runtime.json`` is durable across runs, while ``active.json`` is the
        admission record written while ``project_run_lock`` is held.  A
        different run may therefore replace a *terminal* runtime only when it
        has first acquired that project admission record.  Reading this small
        record under the same runtime lock keeps the handover decision
        consistent with the subsequent atomic runtime write.
        """
        active_path = self.root / CONTROL / "active.json"
        try:
            active = json.loads(active_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return False
        if not isinstance(active, dict):
            return False
        try:
            active_root = Path(active.get("root", "")).resolve()
        except (TypeError, ValueError, OSError):
            return False
        return (
            active.get("run_id") == self.run_id
            and active.get("project_id") == self.project_id
            and active_root == self.root.resolve()
        )

    @staticmethod
    def _terminal_generation_state(state):
        # These are workflow-level terminal outcomes.  Intermediate process
        # states such as PROCESS_EXITED/CHECKPOINT_VALID are deliberately not
        # treated as a completed generation handover.
        return state in {
            "STOPPED_SAFE", "STOPPED_FORCE", "FAILED", "COMPLETED",
            "SUCCEEDED", "CANCELLED", "INTERRUPTED",
        }

    def transition(self,state,**extra):
        incoming = dict(extra)
        incoming_records = incoming.pop("processes", None)
        payload={
            'run_id':self.run_id,
            'project_id':self.project_id,
            'state':state,
            'workflow_state':state,
            'updated_utc':_now(),
            **incoming,
        }
        with _file_lock(self.root/CONTROL/'runtime.lock'):
            previous = {}
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    previous = raw
            except (OSError, ValueError, json.JSONDecodeError):
                previous = {}
            previous_run = previous.get("run_id")
            previous_project = previous.get("project_id")
            generation_changed = (
                previous_run
                and self.run_id
                and previous_run != self.run_id
            )
            project_changed = (
                previous_project
                and self.project_id
                and previous_project != self.project_id
            )
            if project_changed:
                return {
                    **previous,
                    "stale_generation": True,
                    "stale_generation_diagnostic": (
                        "runtime state belongs to a different project generation"
                    ),
                }
            if generation_changed:
                # An old writer can never clear or overwrite a newer active
                # generation.  Conversely, a legitimate new run is admitted
                # only after project_run_lock has published its active.json
                # record and the previous runtime is terminal.
                previous_state = previous.get("workflow_state", previous.get("state"))
                records = previous.get("processes")
                all_exited = (
                    previous_state in {"PROCESS_EXITED", "CHECKPOINT_VALID"}
                    and isinstance(records, list) and bool(records)
                    and all(isinstance(record, dict) and record.get("alive") is False
                            and record.get("state") in {"PROCESS_EXITED", "CHECKPOINT_VALID"}
                            for record in records)
                )
                if not (self._active_generation_matches()
                        and (self._terminal_generation_state(previous_state) or all_exited)):
                    return {
                        **previous,
                        "stale_generation": True,
                        "stale_generation_diagnostic": (
                            "runtime state belongs to a newer active run generation"
                        ),
                    }
            same_generation = (
                previous.get("run_id") == self.run_id
                and previous.get("project_id") == self.project_id
            )
            previous_records = (
                previous.get("processes", []) if same_generation else []
            )
            merged_records = self._merge_process_records(
                previous_records, incoming_records,
            )
            if merged_records:
                payload["processes"] = merged_records
                payload["workflow_state"] = aggregate_stop_state(merged_records)
            elif incoming_records is not None:
                payload["processes"] = []
            _atomic(self.path,payload)
        return payload

    def interrupt_for_parent_crash(self, *, detail: str = "Parent AutoGMX process ended unexpectedly") -> dict:
        """Close this generation without allowing a new run to overwrite it.

        This is deliberately a separate, identity-bound operation instead of
        ``transition('INTERRUPTED')``: merging still-running child records
        would otherwise make ``aggregate_stop_state`` turn the parent-crash
        outcome back into RUNNING.  The caller must hold the project admission
        lock; this method additionally refuses to touch another generation.
        """
        with _file_lock(self.root / CONTROL / "runtime.lock"):
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                raise RuntimeStateWriteError("runtime state is missing")
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeStateWriteError("runtime state is malformed") from exc
            if not isinstance(payload, dict):
                raise RuntimeStateWriteError("runtime state must be a JSON object")
            if (
                payload.get("run_id") != self.run_id
                or payload.get("project_id") != self.project_id
            ):
                raise RuntimeStateWriteError("runtime generation identity mismatch")
            current = str(payload.get("workflow_state", payload.get("state", ""))).upper()
            if current != "RUNNING":
                return payload
            now = _now()
            records = payload.get("processes", [])
            if records is not None and not isinstance(records, list):
                raise RuntimeStateWriteError("runtime process records must be a list")
            interrupted_records = []
            for raw in records or []:
                if not isinstance(raw, dict):
                    raise RuntimeStateWriteError("runtime process record must be an object")
                record = dict(raw)
                if record.get("state") in {"RUNNING", "SIGNAL_SENT", "SIGNAL_DISPATCHING"}:
                    record["state"] = "PROCESS_EXITED"
                    record["alive"] = False
                    record["termination_cause"] = "PARENT_CRASH"
                interrupted_records.append(record)
            payload.update({
                "state": "INTERRUPTED",
                "workflow_state": "INTERRUPTED",
                "termination_cause": "PARENT_CRASH",
                "recovery_detail": str(detail),
                "recovered_at_utc": now,
                "updated_utc": now,
            })
            if records is not None:
                payload["processes"] = interrupted_records
            _atomic(self.path, payload)
            return payload

    def _merge_process_records(self, previous, incoming):
        """Merge replica records atomically without importing another run."""
        records = {}
        for raw in previous if isinstance(previous, list) else ():
            if not isinstance(raw, dict):
                continue
            if (
                raw.get("run_id") != self.run_id
                or raw.get("project_id") != self.project_id
            ):
                continue
            records[self._process_record_key(raw)] = dict(raw)
        for raw in incoming if isinstance(incoming, list) else ():
            if not isinstance(raw, dict):
                continue
            if (
                raw.get("run_id") not in {None, self.run_id}
                or raw.get("project_id") not in {None, self.project_id}
            ):
                continue
            record = dict(raw)
            record["run_id"] = self.run_id
            record["project_id"] = self.project_id
            records[self._process_record_key(record)] = record
        return list(records.values())

    @staticmethod
    def _process_record_key(record):
        return (
            record.get("run_id"),
            record.get("project_id"),
            record.get("stage"),
            record.get("replica"),
            record.get("pid"),
        )

def read_runtime_state(root):
    p=Path(root)/CONTROL/'runtime.json'
    try: return json.loads(p.read_text(encoding='utf-8')) if p.is_file() else None
    except (OSError,ValueError): return {'status':'INVALID_REQUEST','diagnostic':'malformed runtime state'}

def append_safe_stop_event(root, event):
    path = Path(root) / 'logs' / 'safe_stop.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, ensure_ascii=False) + '\n'
    delays = _ATOMIC_REPLACE_RETRY_DELAYS if os.name == 'nt' else ()
    try:
        with _file_lock(Path(root) / CONTROL / 'runtime.lock'):
            for attempt in range(len(delays) + 1):
                try:
                    handle = path.open('a', encoding='utf-8')
                    break
                except PermissionError:
                    if attempt == len(delays):
                        raise
                    time.sleep(delays[attempt])
            with handle:
                handle.write(line)
    except OSError as exc:
        raise RuntimeStateWriteError(str(exc)) from exc

def request_stop(root, *, requested_mode='SAFE', run_id=None, project_id=None, reason='用户从图形界面请求安全停止'):
    p=Path(root)/CONTROL/'workflow.stop.json'
    active=Path(root)/CONTROL/'active.json'
    if active.is_file():
        try:
            a=json.loads(active.read_text()); run_id=run_id or a.get('run_id'); project_id=project_id or a.get('project_id')
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            # A malformed/stale active record cannot provide an identity; the
            # caller falls back to the deterministic project id below.
            pass
    project_id=project_id or project_id_for_root(root)
    payload={'schema_version':2,'request_id':str(uuid.uuid4()),'run_id':run_id,'project_id':project_id,'requested_mode':requested_mode,'status':'REQUESTED','requested_utc':_now(),'reason':reason}
    with _file_lock(Path(root)/CONTROL/'runtime.lock'): _atomic(p,payload)
    return p

def read_matching_stop_request(root, *, run_id=None, project_id=None):
    p=Path(root)/CONTROL/'workflow.stop.json'
    try: d=json.loads(p.read_text(encoding='utf-8'))
    except (OSError,ValueError,json.JSONDecodeError): return {'status':'INVALID_REQUEST','diagnostic':'malformed stop request'}
    if not isinstance(d, dict):
        return {'status': 'INVALID_REQUEST', 'diagnostic': 'stop request must be a JSON object'}
    if d.get("schema_version") == 2:
        valid, diagnostic = validate_stop_request_payload(d)
        if not valid:
            return {"status": "INVALID_REQUEST", "diagnostic": diagnostic}
    if (run_id is not None and d.get('run_id') != run_id) or (
        project_id is not None and d.get('project_id') != project_id
    ):
        return None
    if (run_id is not None or project_id is not None) and d.get('schema_version') != 2:
        return None
    return d
