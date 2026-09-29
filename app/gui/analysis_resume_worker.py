"""Background I/O boundary for persistent standalone-analysis requests."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Literal, Mapping

from PySide6.QtCore import QObject, Signal, Slot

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
    decode_big_thesis_request,
    decode_selected_residue_request,
)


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
    """Unreachable legacy decoder retained only in historical source."""
    return None
    from analysis.residue_dynamics import ReferenceFrameRequest
    from analysis.residue_selection import (
        DihedralDefinition, ResidueCatalog, ResidueCatalogEntry,
    )
    from analysis.residue_workflow import SelectedResidueWorkflowRequest
    if not isinstance(value, Mapping):
        raise ValueError("frozen residue request is invalid")
    raw_catalog = value.get("catalog") or {}
    entries = []
    for raw in raw_catalog.get("entries", ()):
        entries.append(ResidueCatalogEntry(
            key=str(raw["key"]), chain_label=str(raw["chain_label"]),
            segid=str(raw["segid"]), chain_id=str(raw["chain_id"]),
            resid=int(raw["resid"]), insertion_code=str(raw["insertion_code"]),
            resname=str(raw["resname"]), residue_index=int(raw["residue_index"]),
            atom_indices=tuple(int(x) for x in raw["atom_indices"]),
            heavy_atom_indices=tuple(int(x) for x in raw["heavy_atom_indices"]),
            atom_names=tuple(str(x) for x in raw["atom_names"]),
            atom_masses=tuple(x if x is None else float(x) for x in raw["atom_masses"]),
            dihedrals=tuple(DihedralDefinition(
                name=str(item["name"]),
                atom_indices=tuple(int(x) for x in item["atom_indices"]),
            ) for item in raw.get("dihedrals", ())),
        ))
    catalog = ResidueCatalog(
        entries=tuple(entries),
        topology_atom_count=int(raw_catalog.get("topology_atom_count", 0)),
        chain_source=str(raw_catalog.get("chain_source", "unknown")),
        warning=raw_catalog.get("warning"),
    )
    reference = value.get("reference") or {}
    return SelectedResidueWorkflowRequest(
        topology=Path(value["topology"]), trajectory=Path(value["trajectory"]),
        coordinates=Path(value["coordinates"]) if value.get("coordinates") else None,
        ligand_resnames=tuple(value.get("ligand_resnames", ())), catalog=catalog,
        selected_keys=tuple(value.get("selected_keys", ())),
        reference=ReferenceFrameRequest(str(reference.get("mode", "first")), reference.get("value")),
        topology_fingerprint=_fingerprint_tuple(value.get("topology_fingerprint")),
        active_vmd_pid=value.get("active_vmd_pid"), active_vmd_mode=value.get("active_vmd_mode"),
        active_vmd_signature=value.get("active_vmd_signature"),
        active_vmd_manifest=Path(value["active_vmd_manifest"]) if value.get("active_vmd_manifest") else None,
        active_vmd_topology_fingerprint=_fingerprint_tuple(
            value.get("active_vmd_topology_fingerprint")
        ),
        output_dir=Path(value["output_dir"]), gmx=str(value.get("gmx", "gmx")),
        multimer_mode=bool(value.get("multimer_mode", False)),
        detected_protein_chain_count=value.get("detected_protein_chain_count"),
        multimer_detection_source=str(value.get("multimer_detection_source", "unavailable")),
        metrics=tuple(value.get("metrics", ())), start_ns=float(value.get("start_ns", 0.0)),
        end_ns=value.get("end_ns"), max_analysis_frames=int(value.get("max_analysis_frames", 0)),
        analyze_interactions=bool(value.get("analyze_interactions", False)),
    )


def _decode_big_request(value):
    if value is None:
        return None
    return decode_big_thesis_request(value)
    from analysis.big_thesis_plotting import BigThesisPlotRequest
    if not isinstance(value, Mapping):
        raise ValueError("frozen Big Thesis request is invalid")
    return BigThesisPlotRequest(
        output_dir=Path(value["output_dir"]),
        standard_root=Path(value["standard_root"]) if value.get("standard_root") else None,
        selected_residue_root=Path(value["selected_residue_root"]) if value.get("selected_residue_root") else None,
        plot_standard_rmsd=bool(value.get("plot_standard_rmsd", False)),
        plot_standard_rmsf=bool(value.get("plot_standard_rmsf", False)),
        plot_selected_rmsd=bool(value.get("plot_selected_rmsd", False)),
        plot_selected_rmsf=bool(value.get("plot_selected_rmsf", False)),
        unit_mode=str(value.get("unit_mode", "angstrom")),
        max_render_points=int(value.get("max_render_points", 100_000)),
    )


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

    def __init__(
        self,
        operation: Literal["freeze", "inspect"],
        request_snapshot: Mapping[str, object] | None,
        output_dir: Path,
        lease: AnalysisOutputLease | None = None,
        proposed_relocations: Mapping[str, Path] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        super().__init__()
        if operation not in {"freeze", "inspect"}:
            raise ValueError("analysis resume I/O operation must be freeze or inspect")
        self.operation = operation
        self.request_snapshot = dict(request_snapshot or {})
        # Keep lexical ancestors for inspect_resume's symlink/reparse checks.
        self.output_dir = Path(output_dir).expanduser().absolute()
        self.lease = lease
        self.proposed_relocations = proposed_relocations
        self.cancel_event = cancel_event or threading.Event()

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
            role_paths[str(role)] = [Path(str(value)) for value in values]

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
            if self.operation == "inspect":
                result = inspect_resume(
                    self.output_dir,
                    proposed_relocations=self.proposed_relocations,
                    progress=self.report_progress,
                    cancel_event=self.cancel_event,
                )
            else:
                result = self._freeze()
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
