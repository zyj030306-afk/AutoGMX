"""Qt-independent orchestration for selected-residue trajectory analysis.

This module owns the safety boundary shared by the legacy residue worker and
the main standalone-analysis worker: a processed VMD trajectory is reused only
when its live-session signature and output fingerprints are exact matches.
Otherwise an active VMD session is never overwritten.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from analysis.residue_dynamics import (
    RESIDUE_DYNAMICS_METRICS,
    ReferenceFrameRequest,
    ResidueDynamicsRequest,
    ResolvedReference,
)
from analysis.residue_selection import ResidueCatalog
from workflow.control import stop_requested, stop_request_path
from workflow.errors import WorkflowCancelled
from workflow.runner import CommandRunner


WorkflowProgress = Callable[[str, float], None]
CancelledCallback = Callable[[], bool]
ReferenceCallback = Callable[[ResolvedReference], None]


def prepare_vmd_session(*args, **kwargs):
    """Late-bound forwarding hook retained for tests and cache integrations."""

    from analysis import vmd_integration

    return vmd_integration.prepare_vmd_session(*args, **kwargs)


def _session_signature(*args, **kwargs):
    from analysis import vmd_integration

    return vmd_integration._session_signature(*args, **kwargs)


def _valid_cached_session(*args, **kwargs):
    from analysis import vmd_integration

    return vmd_integration._valid_cached_session(*args, **kwargs)


def run_residue_dynamics(*args, **kwargs):
    """Late-bound numerical hook so existing monkeypatch callers still work."""

    from analysis import residue_dynamics

    return residue_dynamics.run_residue_dynamics(*args, **kwargs)


def _topology_content_fingerprint(path: Path) -> tuple[str, int, str]:
    """Hash topology content and reject a file changed during the read."""

    topology = Path(path).expanduser().resolve()
    before = topology.stat()
    digest = hashlib.sha256()
    with topology.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    after = topology.stat()
    if (before.st_size, before.st_mtime_ns) != (
        after.st_size,
        after.st_mtime_ns,
    ):
        raise OSError("TPR 在读取残基目录期间发生变化，请重新刷新。")
    return str(topology), int(after.st_size), digest.hexdigest()


def _process_is_alive(pid: object) -> bool:
    """Check only the process explicitly associated with the VMD session."""

    try:
        process_id = int(pid)
    except (TypeError, ValueError):
        return False
    if process_id <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = (
                ctypes.c_ulong,
                ctypes.c_int,
                ctypes.c_ulong,
            )
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = (
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ulong),
            )
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
            kernel32.CloseHandle.restype = ctypes.c_int
            handle = kernel32.OpenProcess(0x1000, False, process_id)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except (AttributeError, OSError, ValueError):
            return False
    try:
        os.kill(process_id, 0)
    except (OSError, PermissionError, ProcessLookupError):
        return False
    return True


@dataclass(frozen=True)
class SelectedResidueWorkflowRequest:
    """Frozen GUI-independent inputs for the selected-residue workflow."""

    topology: Path
    trajectory: Path
    coordinates: Path | None
    ligand_resnames: tuple[str, ...]
    catalog: ResidueCatalog
    selected_keys: tuple[str, ...]
    reference: ReferenceFrameRequest
    topology_fingerprint: object
    active_vmd_pid: int | None
    active_vmd_mode: str | None
    active_vmd_signature: str | None
    active_vmd_manifest: Path | None
    active_vmd_topology_fingerprint: object | None
    output_dir: Path
    gmx: str
    multimer_mode: bool
    detected_protein_chain_count: int | None
    multimer_detection_source: str
    metrics: tuple[str, ...] = RESIDUE_DYNAMICS_METRICS
    start_ns: float = 0.0
    end_ns: float | None = None
    max_analysis_frames: int = 0
    analyze_interactions: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "topology", Path(self.topology).expanduser().resolve()
        )
        object.__setattr__(
            self, "trajectory", Path(self.trajectory).expanduser().resolve()
        )
        object.__setattr__(
            self,
            "coordinates",
            (
                Path(self.coordinates).expanduser().resolve()
                if self.coordinates is not None
                else None
            ),
        )
        object.__setattr__(
            self, "output_dir", Path(self.output_dir).expanduser().resolve()
        )
        object.__setattr__(
            self,
            "active_vmd_manifest",
            (
                Path(self.active_vmd_manifest).expanduser().resolve()
                if self.active_vmd_manifest is not None
                else None
            ),
        )
        object.__setattr__(
            self,
            "ligand_resnames",
            tuple(str(item) for item in self.ligand_resnames),
        )
        object.__setattr__(
            self, "selected_keys", tuple(str(item) for item in self.selected_keys)
        )
        object.__setattr__(
            self, "metrics", tuple(str(item) for item in self.metrics)
        )
        if type(self.multimer_mode) is not bool:
            raise ValueError("多聚体分析选项必须是布尔值。")
        object.__setattr__(
            self, "analyze_interactions", bool(self.analyze_interactions)
        )
        object.__setattr__(self, "gmx", str(self.gmx))
        object.__setattr__(
            self, "multimer_detection_source", str(self.multimer_detection_source)
        )
        validated = ResidueDynamicsRequest(
            topology=self.topology,
            trajectory=self.trajectory,
            catalog=self.catalog,
            selected_keys=self.selected_keys,
            reference=self.reference,
            output_dir=self.output_dir / "selected_residues",
            metrics=self.metrics,
            start_ns=self.start_ns,
            end_ns=self.end_ns,
            max_analysis_frames=self.max_analysis_frames,
            analyze_interactions=self.analyze_interactions,
        )
        object.__setattr__(self, "metrics", validated.metrics)
        object.__setattr__(self, "start_ns", validated.start_ns)
        object.__setattr__(self, "end_ns", validated.end_ns)
        object.__setattr__(
            self, "max_analysis_frames", validated.max_analysis_frames
        )

    @property
    def viewer_multimer_mode(self) -> bool:
        """Read-only compatibility alias for pre-0.6.02 callers."""

        return self.multimer_mode


def _emit_progress(
    progress: WorkflowProgress | None, message: str, percent: float
) -> None:
    if progress is not None:
        progress(str(message), float(percent))


def _check_cancelled(cancelled: CancelledCallback | None) -> None:
    if cancelled is not None and cancelled():
        raise WorkflowCancelled("重点残基分析已安全停止。")


def _scan_reference(
    topology: Path,
    viewing_trajectory: Path,
    dynamics_request: ResidueDynamicsRequest,
    *,
    cancelled: CancelledCallback | None = None,
) -> ResolvedReference:
    """Resolve the requested frame against the bounded real trajectory times."""

    import MDAnalysis as mda
    import numpy as np

    from analysis.residue_dynamics import (
        _selected_frame_indices,
        resolve_reference_frame,
    )

    universe = mda.Universe(str(topology), str(viewing_trajectory))
    times_ps: list[float] = []
    for frame_index, timestep in enumerate(universe.trajectory):
        if frame_index % 100 == 0:
            _check_cancelled(cancelled)
        raw_time = getattr(timestep, "time", None)
        if raw_time is None:
            dt = getattr(universe.trajectory, "dt", 1.0)
            raw_time = frame_index * float(dt or 1.0)
        value = float(raw_time)
        if not math.isfinite(value):
            raise ValueError("轨迹包含无效时间，无法解析参考帧。")
        times_ps.append(value)
    times = np.asarray(times_ps, dtype=float)
    bounded_request = replace(dynamics_request, max_analysis_frames=0)
    bounded_indices = _selected_frame_indices(times, bounded_request)
    local = resolve_reference_frame(
        times[np.asarray(bounded_indices, dtype=int)], dynamics_request.reference
    )
    frame_index = int(bounded_indices[local.frame_index])
    return replace(
        local,
        frame_index=frame_index,
        frame_number=frame_index + 1,
    )


def _selected_metadata(request: SelectedResidueWorkflowRequest) -> list[dict[str, object]]:
    by_key = {entry.key: entry for entry in request.catalog.entries}
    selected: list[dict[str, object]] = []
    for key in request.selected_keys:
        entry = by_key.get(key)
        if entry is None:
            continue
        selected.append(
            {
                "key": entry.key,
                "chain_label": entry.chain_label,
                "resname": entry.resname,
                "resid": entry.resid,
            }
        )
    return selected


def run_selected_residue_workflow(
    request: SelectedResidueWorkflowRequest,
    *,
    progress: WorkflowProgress | None = None,
    cancelled: CancelledCallback | None = None,
    _process_alive: Callable[[object], bool] | None = None,
    _reference_scanner: Callable[..., ResolvedReference | None] | None = None,
    _reference_resolved: ReferenceCallback | None = None,
    _stop_file: Path | None = None,
) -> dict[str, object]:
    """Prepare/reuse a safe processed trajectory and run selected metrics."""

    process_alive = _process_alive or _process_is_alive
    reference_scanner = _reference_scanner or _scan_reference
    stop_file = (
        Path(_stop_file)
        if _stop_file is not None
        else stop_request_path(request.output_dir, "residue_dynamics")
    )

    def is_cancelled() -> bool:
        return stop_requested(stop_file) or bool(cancelled and cancelled())

    _check_cancelled(is_cancelled)
    topology_before = _topology_content_fingerprint(request.topology)
    if topology_before != request.topology_fingerprint:
        raise ValueError("TPR 内容与建立残基目录时不同；请刷新输入和残基选择。")

    replica_boundaries = request.trajectory.parent / "replica_boundaries.json"
    if replica_boundaries.is_file():
        try:
            boundary_payload = json.loads(
                replica_boundaries.read_text(encoding="utf-8")
            )
        except (OSError, ValueError, json.JSONDecodeError):
            boundary_payload = None
        if (
            isinstance(boundary_payload, dict)
            and boundary_payload.get("continuous_dynamics") is False
        ):
            raise ValueError(
                "当前轨迹是等权独立重复的合并轨迹，重复边界不是连续动力学；"
                "重点残基 RMSF、位移和二面角 unwrap 必须分别对单个重复运行。"
            )

    inputs = SimpleNamespace(
        topology=request.topology,
        trajectory=request.trajectory,
        coordinates=request.coordinates,
        ligand_resnames=list(request.ligand_resnames),
    )
    runner = CommandRunner(
        request.output_dir / "logs",
        stop_file=stop_file,
        resume=True,
        checkpoint_dir=request.output_dir / ".analysis_cache" / "vmd_commands",
    )

    def vmd_progress(message: str, completed: int, total: int) -> None:
        fraction = min(max(int(completed), 0), max(1, int(total))) / max(
            1, int(total)
        )
        _emit_progress(progress, message, 20.0 * fraction)

    _emit_progress(progress, "正在准备或复用完整 PBC 校正轨迹", 0.0)
    session = None
    if request.active_vmd_pid is not None and process_alive(
        request.active_vmd_pid
    ):
        if request.active_vmd_mode != "processed":
            raise ValueError(
                "当前仍有原始 VMD 会话在运行；请关闭该 VMD 后再准备重点残基数值轨迹。"
            )
        if request.active_vmd_topology_fingerprint != topology_before:
            raise ValueError(
                "当前 VMD 会话与重点残基 TPR 指纹不同；请关闭旧 VMD 后重试。"
            )
        expected_signature, expected_payload = _session_signature(
            inputs,
            gmx=request.gmx,
            mode="processed",
            viewer_multimer_mode=request.multimer_mode,
        )
        if request.active_vmd_signature != expected_signature:
            raise ValueError(
                "当前运行中的 processed VMD 与本次数值分析处理签名不同；"
                "为避免覆盖正在播放的 viewer_full.xtc，请关闭旧 VMD，"
                "再按当前输入和多聚体设置运行重点残基分析。"
            )
        if request.active_vmd_manifest is None:
            raise ValueError("当前 VMD 会话缺少可验证的 manifest。")
        session = _valid_cached_session(
            request.active_vmd_manifest,
            expected_signature,
            expected_payload,
        )
        if session is None:
            raise ValueError(
                "当前运行中的 VMD 缓存未通过全部输出指纹校验；"
                "为避免覆盖会话文件，请先关闭旧 VMD。"
            )
        if session.get("continuous_dynamics") is False:
            raise ValueError(
                "当前 VMD 使用独立重复合并轨迹，不能作为连续重点残基数值分析输入。"
            )
        _emit_progress(
            progress,
            "当前 VMD 处理签名完全一致；只读复用已验证的完整轨迹",
            20.0,
        )
    if session is None:
        session = prepare_vmd_session(
            inputs,
            request.output_dir,
            gmx=request.gmx,
            runner=runner,
            installation=None,
            progress=vmd_progress,
            mode="processed",
            viewer_frame_step=1,
            viewer_frame_step_source="manual",
            viewer_show_solvent_and_ions=False,
            viewer_multimer_mode=request.multimer_mode,
            viewer_residue_focus=None,
            detected_protein_chain_count=request.detected_protein_chain_count,
            multimer_detection_source=request.multimer_detection_source,
        )
    _check_cancelled(is_cancelled)
    if _topology_content_fingerprint(request.topology) != topology_before:
        raise ValueError("TPR 内容在重点残基轨迹准备期间发生变化。")
    viewing_trajectory = Path(str(session["trajectory"])).resolve()

    dynamics_request = ResidueDynamicsRequest(
        topology=request.topology,
        trajectory=viewing_trajectory,
        catalog=request.catalog,
        selected_keys=request.selected_keys,
        reference=request.reference,
        output_dir=request.output_dir / "selected_residues",
        metrics=request.metrics,
        start_ns=request.start_ns,
        end_ns=request.end_ns,
        max_analysis_frames=request.max_analysis_frames,
        analyze_interactions=request.analyze_interactions,
    )
    resolved: ResolvedReference | None = None
    if dynamics_request.metrics:
        _emit_progress(progress, "正在映射实际参考帧与时间", 21.0)
        resolved = reference_scanner(
            request.topology,
            viewing_trajectory,
            dynamics_request,
            cancelled=is_cancelled,
        )
        if resolved is not None and _reference_resolved is not None:
            _reference_resolved(resolved)

    def dynamics_progress(message: str, completed: int, total: int) -> None:
        fraction = min(max(int(completed), 0), max(1, int(total))) / max(
            1, int(total)
        )
        display_message = str(message)
        if request.analyze_interactions and display_message.startswith(
            "所选残基相互作用"
        ):
            detail = display_message.partition("：")[2].strip()
            display_message = (
                "正在分析所选氨基酸之间的距离、接触和氢键"
                + (f" · {detail}" if detail else "")
            )
        _emit_progress(progress, display_message, 22.0 + 78.0 * fraction)

    summary = run_residue_dynamics(
        dynamics_request,
        progress=dynamics_progress,
        cancelled=is_cancelled,
    )
    result = dict(summary)
    if resolved is not None:
        result["resolved_reference"] = resolved
    result["viewer_session"] = session
    result["csv_files"] = [
        str(value)
        for value in (result.get("timeseries_csv"), result.get("rmsf_csv"))
        if value
    ]
    result["selected_residues"] = _selected_metadata(request)
    result["multimer_mode"] = request.multimer_mode
    result["aggregate_group"] = (
        "Multimer_Aggregate" if request.multimer_mode else None
    )
    result["multimer_detection_source"] = request.multimer_detection_source
    result["detected_protein_chain_count"] = (
        request.detected_protein_chain_count
    )
    result["plot_paths"] = [
        str(value) for value in result.get("plot_paths", ()) if value
    ]
    result["warnings"] = [
        str(value) for value in result.get("warnings", ()) if value is not None
    ]
    _emit_progress(progress, "重点残基分析完成", 100.0)
    return result


__all__ = [
    "SelectedResidueWorkflowRequest",
    "run_selected_residue_workflow",
]
