"""Background I/O boundary for persistent standalone-analysis requests."""

from __future__ import annotations

import json
import threading
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping

from PySide6.QtCore import QObject, Signal, Slot
from workflow.file_identity import StrongFileIdentityRegistry, file_validation_scope, strong_file_identity_scope

from analysis.resume import (
    AnalysisOutputLease,
    InputIdentity,
    ResumeCancelled,
    canonical_request_digest,
    freeze_input_records,
    initial_resume_state,
    inspect_resume,
    write_frozen_request,
    write_resume_state,
    transition_resume_state,
    decode_big_thesis_request,
    decode_selected_residue_request,
    hash_input,
)


@dataclass(frozen=True)
class DecodedFrozenExecution:
    execution_request: dict
    decoded: dict
    frozen_input_records: tuple[dict, ...]


@dataclass(frozen=True)
class PreparedSingleAnalysis:
    request: dict
    execution: DecodedFrozenExecution


class SingleFrameDecision:
    """One-shot answer shared with the GUI; waiting never holds a lock."""

    def __init__(self):
        self.ready = threading.Event()
        self._lock = threading.Lock()
        self.accepted = False

    def answer(self, accepted):
        with self._lock:
            if not self.ready.is_set():
                self.accepted = bool(accepted)
                self.ready.set()


def decode_verified_execution_request(request, approved) -> DecodedFrozenExecution:
    """Decode a detached execution view using already-verified relocations.

    The caller owns verification authority and any thread-local validation
    hooks. This transformation neither writes state nor constructs Qt objects.
    """
    execution_request = json.loads(json.dumps(request))
    raw_inputs = execution_request["request"]["inputs_snapshot"]
    replacements = []
    for raw_key, raw_path in (approved or {}).items():
        try:
            role, original = json.loads(raw_key)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("invalid verified input relocation key") from exc
        replacement = str(Path(raw_path))
        replacements.append((role, original, replacement))
        for field_name in ("topology", "trajectory", "coordinates", "energy", "index"):
            if raw_inputs.get(field_name) == original:
                raw_inputs[field_name] = replacement
                if field_name in (raw_inputs.get("binding_paths") or {}):
                    raw_inputs["binding_paths"][field_name] = replacement
        if role.startswith("support:"):
            support_role = role.split(":", 1)[1]
            raw_inputs["support_files"][support_role] = [
                replacement if str(item) == original else item
                for item in raw_inputs["support_files"].get(support_role, [])
            ]
    # Only the transient verified pathname changes; size and SHA-256 remain
    # frozen and the strict decoder still rebuilds the catalog from that file.
    residue_payload = execution_request["request"].get("residue_request")
    if isinstance(residue_payload, Mapping):
        fingerprint = residue_payload.get("topology_fingerprint")
        topology_value = raw_inputs.get("topology")
        if isinstance(fingerprint, list) and len(fingerprint) == 3 and topology_value:
            fingerprint[0] = str(Path(topology_value).expanduser().resolve())
    decoded = decode_frozen_request(execution_request)
    records = deepcopy(execution_request.get("inputs") or [])
    for record in records:
        for role, original, replacement in replacements:
            if record["role"] == role and record["original_path"] == original:
                record["original_path"] = record["resolved_path"] = replacement
    return DecodedFrozenExecution(execution_request, decoded, tuple(records))


def decode_frozen_request(request: Mapping[str, object]):
    """Rebuild worker domain objects from the JSON request on disk."""
    from analysis.standalone import AnalysisInputs

    values = request.get("request")
    if not isinstance(values, Mapping):
        raise ValueError("frozen request has no effective request data")
    raw_inputs = values.get("inputs_snapshot")
    if not isinstance(raw_inputs, Mapping):
        raise ValueError("frozen request has no input snapshot")
    input_kwargs = {
        key: (Path(value) if value is not None else None)
        for key, value in raw_inputs.items()
        if key in {"topology", "trajectory", "coordinates", "energy", "index"}
    }
    input_kwargs["ligand_resnames"] = list(raw_inputs.get("ligand_resnames", ()))
    input_kwargs["primary_ligand_resname"] = raw_inputs.get("primary_ligand_resname")
    input_kwargs["support_files"] = {
        str(key): [Path(item) for item in items]
        for key, items in (raw_inputs.get("support_files") or {}).items()
    }
    input_kwargs["candidates"] = {
        str(key): [Path(item) for item in items]
        for key, items in (raw_inputs.get("candidates") or {}).items()
    }
    input_kwargs["selected_roots"] = list(raw_inputs.get("selected_roots", ()))
    input_kwargs["scan_summary"] = dict(raw_inputs.get("scan_summary") or {})
    input_kwargs["project_status"] = str(raw_inputs.get("project_status", "尚未检查"))
    input_kwargs["warnings"] = list(raw_inputs.get("warnings", ()))
    input_kwargs["dataset_id"] = raw_inputs.get("dataset_id")
    input_kwargs["dataset_label"] = raw_inputs.get("dataset_label")
    input_kwargs["binding_paths"] = dict(raw_inputs.get("binding_paths") or {})
    inputs = AnalysisInputs(**input_kwargs)

    residue = _decode_residue_request(values.get("residue_request"), inputs)
    big = _decode_big_request(values.get("big_thesis_request"))
    return {
        "inputs": inputs,
        "selection": list(values.get("selection", ())),
        "start_ns": float(values.get("start_ns", 0.0)),
        "end_ns": values.get("end_ns"),
        "gmx": str(values.get("gmx", "gmx")),
        "language": str(values.get("report_language", "zh")),
        "animation_max_frames": int(values.get("animation_max_frames", 180)),
        "animation_fps": int(values.get("animation_fps", 20)),
        "max_analysis_frames": int(values.get("max_analysis_frames", 0)),
        "analysis_cpu_threads": int(values.get("analysis_cpu_threads", 1)),
        "generate_complex_only": bool(values.get("generate_complex_only", False)),
        "rmsd_reference_mode": str(values.get("rmsd_reference_mode", "first_analyzed_frame")),
        "multimer_mode": bool(values.get("multimer_mode", False)),
        "aggregate_fingerprint": values.get("aggregate_fingerprint"),
        "residue_request": residue,
        "big_thesis_request": big,
        "big_thesis_only": bool(values.get("big_thesis_only", False)),
    }


def _decode_residue_request(value, inputs):
    if value is None:
        return None
    return decode_selected_residue_request(
        value, verified_topology=inputs.topology, verified_trajectory=inputs.trajectory,
        verified_coordinates=inputs.coordinates,
    )


def _decode_big_request(value):
    if value is None:
        return None
    return decode_big_thesis_request(value)


def _identity_json(identity: InputIdentity) -> dict[str, object]:
    return {
        "role": identity.role,
        "original_path": identity.original_path,
        "resolved_path": identity.resolved_path,
        "size_bytes": identity.size_bytes,
        "sha256": identity.sha256,
    }


def _fingerprint_tuple(value):
    if value is None:
        return None
    if isinstance(value, list):
        if len(value) != 3:
            raise ValueError("topology fingerprint must contain path, size, and SHA-256")
        return (str(value[0]), int(value[1]), str(value[2]))
    if isinstance(value, tuple):
        return value
    raise ValueError("topology fingerprint must be a tuple or JSON array")


class AnalysisResumeIOWorker(QObject):
    """Freeze or inspect one output directory without running commands."""

    progress = Signal(str, float)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)
    finished = Signal()
    capability_question = Signal(object)

    def __init__(
        self,
        operation: Literal["freeze", "inspect"],
        request_snapshot: Mapping[str, object] | None,
        output_dir: Path,
        lease: AnalysisOutputLease | None = None,
        proposed_relocations: Mapping[str, Path] | None = None,
        cancel_event: threading.Event | None = None,
        identity_registry: StrongFileIdentityRegistry | None = None,
        execution_gate: threading.Event | None = None,
        prepare_single: bool = False,
        single_frame_decision: SingleFrameDecision | None = None,
    ) -> None:
        super().__init__()
        if operation not in {"freeze", "inspect"}:
            raise ValueError("analysis resume I/O operation must be freeze or inspect")
        self.operation = operation
        self.request_snapshot = deepcopy(dict(request_snapshot or {}))
        # Keep lexical ancestors for inspect_resume's symlink/reparse checks.
        self.output_dir = Path(output_dir).expanduser().absolute()
        self.lease = lease
        self.proposed_relocations = proposed_relocations
        self.cancel_event = cancel_event or threading.Event()
        self.identity_registry = identity_registry if identity_registry is not None else StrongFileIdentityRegistry()
        self.execution_gate = execution_gate
        self.prepare_single = prepare_single
        self.single_frame_decision = single_frame_decision

    def _check_cancel(self):
        if self.cancel_event.is_set():
            raise ResumeCancelled("分析准备已取消")

    def _single_preflight(self):
        from analysis.standalone import choose_analysis_sampling
        from analysis.trajectory_capability import build_trajectory_capability_profile

        self._check_cancel()
        values = self.request_snapshot["request"]
        inputs = values["inputs_snapshot"]
        residue = values.get("residue_request")
        if residue is not None:
            identity = hash_input("topology", Path(inputs["topology"]))
            if tuple(residue["topology_fingerprint"]) != (
                identity.resolved_path, identity.size_bytes, identity.sha256,
            ):
                raise ValueError("当前 TPR 内容与残基目录不一致；请刷新输入并重新选择残基。")
        selection = values["selection"]
        if selection and inputs.get("trajectory") is not None:
            start_ps = float(values["start_ns"]) * 1000
            end_ns = values.get("end_ns")
            end_ps = None if end_ns is None else float(end_ns) * 1000
            sampling = choose_analysis_sampling(
                Path(inputs["topology"]), Path(inputs["trajectory"]), 0,
                start_ps=start_ps, end_ps=end_ps, cache_identity=False,
            )
            self._check_cancel()
            profile = build_trajectory_capability_profile(
                sampling.get("selected_interval_frames"), selection,
                reference_mode=values["rmsd_reference_mode"],
                selected_start_ps=start_ps, selected_end_ps=end_ps,
            )
            if profile.is_single_frame:
                decision = self.single_frame_decision
                if decision is None:
                    raise ValueError("single-frame preparation requires a GUI decision")
                self.capability_question.emit(profile)
                while not decision.ready.wait(.05):
                    self._check_cancel()
                self._check_cancel()
                if not decision.accepted:
                    raise ResumeCancelled("已取消单帧静态分析")
        self._check_cancel()

    def report_progress(self, message: str, percent: float) -> None:
        self.progress.emit(str(message), float(percent))

    def _freeze(self) -> dict[str, object]:
        raw_paths = self.request_snapshot.get("input_paths", {})
        if not isinstance(raw_paths, Mapping):
            raise TypeError("request snapshot input_paths must be a mapping")
        role_paths: dict[str, list[Path]] = {}
        for role, values in raw_paths.items():
            if isinstance(values, (str, Path)):
                values = [values]
            if not isinstance(values, (list, tuple)):
                raise TypeError("request snapshot input paths must be arrays")
            # Explicit source aliases are resolved only at new-request
            # admission. Persisted resume evidence keeps its no-link policy.
            admitted = []
            for value in values:
                path = Path(str(value)).expanduser()
                try:
                    resolved = path.resolve(strict=True)
                except FileNotFoundError as exc:
                    raise RuntimeError(f"SELECTED_SOURCE_INPUT_MISSING: {role}: {path}") from exc
                admitted.append(resolved)
                snapshot = (self.request_snapshot.get("request") or {}).get("inputs_snapshot")
                if isinstance(snapshot, dict):
                    if snapshot.get(str(role)) == str(value):
                        snapshot[str(role)] = str(resolved)
                        if str(role) in (snapshot.get("binding_paths") or {}):
                            expected = Path(snapshot["binding_paths"][str(role)]).resolve()
                            if expected != resolved:
                                raise RuntimeError(f"DATASET_BINDING_MISMATCH: {role}")
                            snapshot["binding_paths"][str(role)] = str(resolved)
                    if str(role).startswith("support:"):
                        support_role = str(role).split(":", 1)[1]
                        snapshot["support_files"][support_role] = [
                            str(resolved) if item == str(value) else item
                            for item in snapshot.get("support_files", {}).get(support_role, [])]
            role_paths[str(role)] = admitted

        def input_progress(path: Path, done: int, total: int) -> None:
            percent = 0.0 if total <= 0 else 100.0 * done / total
            self.report_progress(f"冻结输入：{path.name}", percent)

        frozen = freeze_input_records(
            role_paths,
            cancel_event=self.cancel_event,
            progress=input_progress,
        )
        request = {
            key: value
            for key, value in self.request_snapshot.items()
            if key != "input_paths"
        }
        request["inputs"] = [_identity_json(item) for item in frozen]
        request["request_digest"] = canonical_request_digest(request)
        if self.lease is None:
            raise ValueError("freeze requires an active output lease")
        self.lease.bind_request_digest(request["request_digest"])
        write_frozen_request(self.output_dir, request)
        write_resume_state(
            self.output_dir,
            initial_resume_state(request),
            lease=self.lease,
        )
        self.report_progress("分析请求已冻结", 100.0)
        return request

    @Slot()
    def run(self) -> None:
        try:
            if self.operation == "freeze" and self.execution_gate is not None:
                while not self.execution_gate.wait(0.05):
                    if self.cancel_event.is_set():
                        raise ResumeCancelled("输入冻结在启动放行前已取消")
                if self.cancel_event.is_set():
                    raise ResumeCancelled("输入冻结在启动放行前已取消")
            with strong_file_identity_scope(self.identity_registry), file_validation_scope(self._check_cancel):
                if self.operation == "inspect":
                    result = inspect_resume(
                        self.output_dir,
                        proposed_relocations=self.proposed_relocations,
                        progress=self.report_progress,
                        cancel_event=self.cancel_event,
                    )
                else:
                    if self.prepare_single:
                        self._single_preflight()
                    result = self._freeze()
                    if self.prepare_single:
                        try:
                            self._check_cancel()
                            execution = decode_verified_execution_request(result, {})
                            self._check_cancel()
                        except Exception:
                            # The published request remains useful evidence even
                            # when domain preparation fails before GUI handoff.
                            transition_resume_state(
                                self.output_dir, "preparing_environment",
                                request_digest=result["request_digest"], lease=self.lease,
                            )
                            transition_resume_state(
                                self.output_dir, "cancelled" if self.cancel_event.is_set() else "failed",
                                request_digest=result["request_digest"], lease=self.lease,
                            )
                            raise
                        result = PreparedSingleAnalysis(result, execution)
            self.succeeded.emit(result)
        except ResumeCancelled as exc:
            if self.operation == "inspect":
                self.cancelled.emit(str(exc))
            else:
                self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()
