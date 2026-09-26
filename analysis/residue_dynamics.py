"""Streaming, chain-safe numerical analysis for selected protein residues.

MDAnalysis reads coordinates in Angstrom and trajectory time in picoseconds.
This module deliberately keeps those facts at its input boundary: every
exported distance is calculated canonically in nm, and every Angstrom value is
then derived as ``nm * 10``.  The reader is never asked to preload the whole
trajectory; a light time pass is followed by a streaming coordinate pass so
production trajectories do not need to fit in RAM.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import time
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

import numpy as np

from analysis.residue_selection import (
    MAX_SELECTED_RESIDUES,
    ResidueCatalog,
    ResidueCatalogEntry,
)
from analysis.residue_interactions import (
    CONTACT_CUTOFF_NM,
    HBOND_DA_CUTOFF_NM,
    HBOND_DHA_ANGLE_DEG,
    INTERACTION_ANALYSIS_REVISION,
    ResidueInteractionRequest,
)
from analysis.residue_interaction_plotting import (
    build_residue_interaction_signature,
    load_valid_residue_interaction_cache,
    run_selected_residue_interactions,
)
from workflow.errors import ValidationError, WorkflowCancelled
from workflow.checkpoint import output_fingerprints


ProgressCallback = Callable[[str, int, int], None]
CancelledCallback = Callable[[], bool]
FitGroupIndicesInput = (
    Mapping[str, Sequence[int]]
    | Sequence[tuple[str, Sequence[int]]]
    | None
)

_ALIGNMENT_ORDER = ("Backbone", "Receptor", "Solute")
_BACKBONE_ATOM_NAMES = frozenset({"N", "CA", "C"})
_ANGLE_NAMES = ("phi", "psi", "chi1", "chi2", "chi3", "chi4")

RESIDUE_DYNAMICS_METRICS = (
    "rmsd",
    "rmsf",
    "com_displacement",
    "dihedrals",
)

RESIDUE_DYNAMICS_REVISION = 1
_OUTPUT_SCHEMA_VERSION = 2
_COMPLETE_STATUS = "complete"
_PARTIAL_PLOT_STATUS = "numeric_complete_plots_partial"
_MANIFEST_NAME = "selection_manifest.json"
_REPORT_NAME = "SELECTED_RESIDUE_REPORT.md"
_PROMOTION_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)

_TIMESERIES_IDENTITY_COLUMNS = (
    "frame_index",
    "frame_number",
    "time_ps",
    "time_ns",
    "residue_key",
    "chain_label",
    "resname",
    "resid",
)
_TIMESERIES_METRIC_COLUMNS = {
    "rmsd": ("rmsd_nm", "rmsd_angstrom"),
    "com_displacement": (
        "com_displacement_nm",
        "com_displacement_angstrom",
    ),
    "dihedrals": tuple(
        column
        for name in _ANGLE_NAMES
        for column in (f"{name}_deg", f"{name}_unwrapped_deg")
    ),
}
_RMSF_IDENTITY_COLUMNS = (
    "residue_key",
    "chain_label",
    "resname",
    "resid",
    "atom_index",
    "atom_name",
    "row_type",
)
_RMSF_METRIC_COLUMNS = ("rmsf_nm", "rmsf_angstrom")


def _canonical_metrics(raw_metrics: object) -> tuple[str, ...]:
    """Return validated metrics in the stable public order.

    Missing metadata belongs to the pre-0.6.01 public result contract and
    therefore retains the historical all-metric output behaviour.
    """

    if raw_metrics is None:
        return RESIDUE_DYNAMICS_METRICS
    if isinstance(raw_metrics, str):
        supplied = (raw_metrics,)
    else:
        try:
            supplied = tuple(str(value) for value in raw_metrics)  # type: ignore[arg-type]
        except TypeError as exc:
            raise ValidationError("重点残基结果中的请求指标记录无效。") from exc
    unknown = tuple(
        dict.fromkeys(
            metric for metric in supplied if metric not in RESIDUE_DYNAMICS_METRICS
        )
    )
    if unknown:
        raise ValidationError(
            "重点残基结果含未知指标：" + "、".join(unknown) + "。"
        )
    return tuple(
        metric for metric in RESIDUE_DYNAMICS_METRICS if metric in supplied
    )


def _requested_metrics(result: ResidueDynamicsResult) -> tuple[str, ...]:
    metadata = result.metadata if isinstance(result.metadata, Mapping) else {}
    return _canonical_metrics(metadata.get("requested_metrics"))


def _timeseries_columns(metrics: Sequence[str]) -> tuple[str, ...]:
    requested = set(_canonical_metrics(metrics))
    return (
        *_TIMESERIES_IDENTITY_COLUMNS,
        *(
            column
            for metric in RESIDUE_DYNAMICS_METRICS
            if metric in requested
            for column in _TIMESERIES_METRIC_COLUMNS.get(metric, ())
        ),
    )


def _rmsf_columns(metrics: Sequence[str]) -> tuple[str, ...]:
    requested = set(_canonical_metrics(metrics))
    if "rmsf" not in requested:
        return ()
    return (*_RMSF_IDENTITY_COLUMNS, *_RMSF_METRIC_COLUMNS)


@dataclass(frozen=True)
class ReferenceFrameRequest:
    """Requested alignment reference.

    ``mode`` is ``"first"``, ``"frame"`` (a one-based frame number), or
    ``"time_ns"`` (mapped to the nearest stored trajectory time).
    """

    mode: str = "first"
    value: float | None = None


@dataclass(frozen=True)
class ResidueDynamicsRequest:
    """Frozen inputs for one selected-residue analysis run.

    ``fit_group_indices`` is an optional immutable mapping represented as
    ``((name, indices), ...)`` after construction.  A normal mapping is also
    accepted at the API boundary for GUI convenience.  Missing Backbone and
    Receptor groups are safely derived from the protein-only residue catalog;
    Solute is never guessed from the full System because that could include
    solvent and ions.
    """

    topology: Path
    trajectory: Path
    catalog: ResidueCatalog
    selected_keys: tuple[str, ...]
    reference: ReferenceFrameRequest
    output_dir: Path
    fit_group_indices: FitGroupIndicesInput = ()
    analyze_interactions: bool = False
    metrics: tuple[str, ...] = RESIDUE_DYNAMICS_METRICS
    start_ns: float = 0.0
    end_ns: float | None = None
    max_analysis_frames: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "topology", Path(self.topology))
        object.__setattr__(self, "trajectory", Path(self.trajectory))
        object.__setattr__(self, "output_dir", Path(self.output_dir))
        object.__setattr__(self, "selected_keys", tuple(self.selected_keys))
        object.__setattr__(
            self, "analyze_interactions", bool(self.analyze_interactions)
        )

        try:
            supplied_metrics = tuple(str(metric).strip() for metric in self.metrics)
        except TypeError as exc:
            raise ValidationError("重点残基指标必须是指标名称序列。") from exc
        unknown_metrics = tuple(
            dict.fromkeys(
                metric
                for metric in supplied_metrics
                if metric not in RESIDUE_DYNAMICS_METRICS
            )
        )
        if unknown_metrics:
            raise ValidationError(
                "未知的重点残基指标：" + "、".join(unknown_metrics) + "。"
            )
        canonical_metrics = tuple(
            metric
            for metric in RESIDUE_DYNAMICS_METRICS
            if metric in supplied_metrics
        )
        if not canonical_metrics and not self.analyze_interactions:
            raise ValidationError("至少选择一个重点残基指标或残基间相互作用分析。")
        object.__setattr__(self, "metrics", canonical_metrics)

        if isinstance(self.start_ns, (bool, np.bool_)):
            raise ValidationError("起始时间必须是非负的有限 ns 数值。")
        try:
            start_ns = float(self.start_ns)
        except (TypeError, ValueError) as exc:
            raise ValidationError("起始时间必须是非负的有限 ns 数值。") from exc
        if (
            not np.isfinite(start_ns)
            or start_ns < 0.0
            or not np.isfinite(start_ns * 1000.0)
        ):
            raise ValidationError("起始时间必须是非负的有限 ns 数值。")
        object.__setattr__(self, "start_ns", start_ns)

        if self.end_ns is None:
            end_ns = None
        else:
            if isinstance(self.end_ns, (bool, np.bool_)):
                raise ValidationError("结束时间必须是大于起始时间的有限 ns 数值。")
            try:
                end_ns = float(self.end_ns)
            except (TypeError, ValueError) as exc:
                raise ValidationError(
                    "结束时间必须是大于起始时间的有限 ns 数值。"
                ) from exc
            if (
                not np.isfinite(end_ns)
                or not np.isfinite(end_ns * 1000.0)
                or end_ns <= start_ns
            ):
                raise ValidationError("结束时间必须是大于起始时间的有限 ns 数值。")
        object.__setattr__(self, "end_ns", end_ns)

        if isinstance(self.max_analysis_frames, (bool, np.bool_)):
            raise ValidationError("最大分析帧数必须是大于或等于 0 的整数。")
        try:
            numeric_cap = float(self.max_analysis_frames)
        except (TypeError, ValueError) as exc:
            raise ValidationError("最大分析帧数必须是大于或等于 0 的整数。") from exc
        if (
            not np.isfinite(numeric_cap)
            or not numeric_cap.is_integer()
            or numeric_cap < 0.0
        ):
            raise ValidationError("最大分析帧数必须是大于或等于 0 的整数。")
        object.__setattr__(self, "max_analysis_frames", int(numeric_cap))

        source = self.fit_group_indices
        if source is None:
            frozen: tuple[tuple[object, tuple[object, ...]], ...] = ()
        else:
            try:
                items = source.items() if isinstance(source, Mapping) else source
                frozen = tuple((name, tuple(indices)) for name, indices in items)
            except (TypeError, ValueError) as exc:
                raise ValidationError(
                    "对齐组原子索引必须是名称到整数索引序列的映射。"
                ) from exc
        object.__setattr__(self, "fit_group_indices", frozen)


@dataclass(frozen=True)
class ResolvedReference:
    """A validated reference mapped to an actual stored trajectory frame."""

    frame_index: int
    frame_number: int
    time_ps: float
    requested_mode: str
    requested_value: float | None
    mapping_error_ps: float


@dataclass(frozen=True)
class ResidueDynamicsResult:
    """In-memory numerical result consumed by the output/plotting layer."""

    reference: ResolvedReference
    alignment_group: str
    timeseries_rows: tuple[dict[str, object], ...]
    rmsf_rows: tuple[dict[str, object], ...]
    warnings: tuple[str, ...]
    metadata: dict[str, object]


@dataclass
class _WelfordState:
    count: int
    mean: np.ndarray
    m2: np.ndarray

    @classmethod
    def empty(cls, atom_count: int) -> "_WelfordState":
        shape = (atom_count, 3)
        return cls(0, np.zeros(shape, dtype=float), np.zeros(shape, dtype=float))

    def update(self, coordinates_nm: np.ndarray) -> None:
        self.count += 1
        delta = coordinates_nm - self.mean
        self.mean += delta / self.count
        self.m2 += delta * (coordinates_nm - self.mean)


def resolve_reference_frame(
    times_ps: Sequence[float] | np.ndarray,
    request: ReferenceFrameRequest,
) -> ResolvedReference:
    """Resolve a reference request against real trajectory times.

    Time requests are in ns and are converted to ps before comparison.
    ``numpy.argmin`` returns the first minimum, implementing the approved
    earlier-frame rule for exact ties.
    """

    try:
        times = np.asarray(times_ps, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValidationError("轨迹时间必须是有限的 ps 数值序列。") from exc
    if times.ndim != 1 or times.size == 0:
        raise ValidationError("轨迹没有可用的存储帧时间。")
    if not np.isfinite(times).all():
        raise ValidationError("轨迹时间包含 NaN 或无穷值。")
    if np.any(np.diff(times) < 0.0):
        raise ValidationError("轨迹时间不是单调递增序列，无法安全映射参考帧。")

    mode = str(request.mode).strip()
    value = request.value
    if mode == "first":
        if value is not None:
            raise ValidationError("第一帧参考模式不接受额外数值。")
        frame_index = 0
        mapping_error_ps = 0.0
    elif mode == "frame":
        if isinstance(value, (bool, np.bool_)) or value is None:
            raise ValidationError("参考帧编号必须是从 1 开始的整数。")
        try:
            numeric_value = float(value)
        except (TypeError, ValueError) as exc:
            raise ValidationError("参考帧编号必须是从 1 开始的整数。") from exc
        if not np.isfinite(numeric_value) or not numeric_value.is_integer():
            raise ValidationError("参考帧编号必须是从 1 开始的整数。")
        frame_number = int(numeric_value)
        if frame_number < 1 or frame_number > times.size:
            raise ValidationError(
                f"参考帧编号 {frame_number} 超出范围 1–{times.size}。"
            )
        frame_index = frame_number - 1
        mapping_error_ps = 0.0
    elif mode == "time_ns":
        if isinstance(value, (bool, np.bool_)) or value is None:
            raise ValidationError("参考时间必须是非负的有限 ns 数值。")
        try:
            requested_ns = float(value)
        except (TypeError, ValueError) as exc:
            raise ValidationError("参考时间必须是非负的有限 ns 数值。") from exc
        if not np.isfinite(requested_ns) or requested_ns < 0.0:
            raise ValidationError("参考时间必须是非负的有限 ns 数值。")
        requested_ps = requested_ns * 1000.0
        if not np.isfinite(requested_ps):
            raise ValidationError("参考时间换算为 ps 后超出有限数值范围。")
        frame_index = int(np.argmin(np.abs(times - requested_ps)))
        mapping_error_ps = float(abs(times[frame_index] - requested_ps))
    else:
        raise ValidationError(
            f"未知参考构象模式：{mode or '<空>'}；仅支持 first、frame、time_ns。"
        )

    return ResolvedReference(
        frame_index=frame_index,
        frame_number=frame_index + 1,
        time_ps=float(times[frame_index]),
        requested_mode=mode,
        requested_value=None if value is None else float(value),
        mapping_error_ps=mapping_error_ps,
    )


def _selected_frame_indices(
    times_ps: Sequence[float] | np.ndarray,
    request: ResidueDynamicsRequest,
) -> tuple[int, ...]:
    """Return bounded trajectory indices, uniformly capped when requested."""

    try:
        times = np.asarray(times_ps, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValidationError("轨迹时间必须是有限的 ps 数值序列。") from exc
    if times.ndim != 1 or times.size == 0:
        raise ValidationError("轨迹没有可用的存储帧时间。")
    if not np.isfinite(times).all():
        raise ValidationError("轨迹时间包含 NaN 或无穷值。")
    if np.any(np.diff(times) < 0.0):
        raise ValidationError("轨迹时间不是单调递增序列，无法安全选择分析帧。")

    start_ps = request.start_ns * 1000.0
    end_ps = None if request.end_ns is None else request.end_ns * 1000.0
    mask = times >= start_ps
    if end_ps is not None:
        mask &= times <= end_ps
    bounded = np.flatnonzero(mask)
    if bounded.size == 0:
        end_label = "轨迹末尾" if request.end_ns is None else f"{request.end_ns:g} ns"
        raise ValidationError(
            f"所选时间范围 {request.start_ns:g} ns–{end_label} 内没有可分析帧。"
        )

    cap = request.max_analysis_frames
    target = bounded.size if cap == 0 else min(cap, bounded.size)
    if target == bounded.size:
        return tuple(int(index) for index in bounded)
    offsets = np.rint(np.linspace(0, bounded.size - 1, target)).astype(int)
    selected = tuple(dict.fromkeys(int(bounded[offset]) for offset in offsets))
    if len(selected) != target:
        raise ValidationError("均匀抽帧未能生成单调且唯一的分析帧。")
    return selected


def kabsch_transform(
    mobile: np.ndarray,
    reference: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Return a proper row-vector Kabsch rotation and translation."""

    try:
        mobile_array = np.asarray(mobile, dtype=float)
        reference_array = np.asarray(reference, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Kabsch 对齐坐标必须是有限数值。") from exc
    if (
        mobile_array.ndim != 2
        or mobile_array.shape[1:] != (3,)
        or reference_array.shape != mobile_array.shape
    ):
        raise ValidationError("Kabsch 对齐坐标必须是形状相同的 N×3 数组。")
    if mobile_array.shape[0] < 3:
        raise ValidationError("Kabsch 对齐至少需要 3 个原子。")
    if not np.isfinite(mobile_array).all() or not np.isfinite(reference_array).all():
        raise ValidationError("Kabsch 对齐坐标包含 NaN 或无穷值。")
    if _coordinate_rank(mobile_array) < 2:
        raise ValidationError("Kabsch 移动坐标退化为共线或重合原子。")
    if _coordinate_rank(reference_array) < 2:
        raise ValidationError("Kabsch 参考坐标退化为共线或重合原子。")

    mobile_center = mobile_array.mean(axis=0)
    reference_center = reference_array.mean(axis=0)
    covariance = (mobile_array - mobile_center).T @ (
        reference_array - reference_center
    )
    try:
        left, _singular, right_t = np.linalg.svd(covariance)
    except np.linalg.LinAlgError as exc:
        raise ValidationError("Kabsch 对齐的奇异值分解失败。") from exc
    correction = np.eye(3, dtype=float)
    determinant = float(np.linalg.det(left @ right_t))
    correction[-1, -1] = -1.0 if determinant < 0.0 else 1.0
    rotation = left @ correction @ right_t
    translation = reference_center - mobile_center @ rotation
    if not np.isfinite(rotation).all() or not np.isfinite(translation).all():
        raise ValidationError("Kabsch 对齐产生了非有限变换。")
    if float(np.linalg.det(rotation)) <= 0.0:
        raise ValidationError("Kabsch 对齐未能产生 proper rotation。")
    return rotation, translation


def _coordinate_rank(coordinates: np.ndarray) -> int:
    """Return the numerical rank after removing overall translation."""

    centered = np.asarray(coordinates, dtype=float) - np.asarray(
        coordinates, dtype=float
    ).mean(axis=0)
    try:
        singular = np.linalg.svd(centered, compute_uv=False)
    except np.linalg.LinAlgError as exc:
        raise ValidationError("无法判断对齐组坐标是否退化。") from exc
    if singular.size == 0 or not np.isfinite(singular).all():
        return 0
    tolerance = max(centered.shape) * np.finfo(float).eps * float(singular[0])
    return int(np.count_nonzero(singular > tolerance))


def calculate_dihedral_degrees(points: np.ndarray) -> float:
    """Calculate one signed dihedral in ``[-180, 180)`` degrees.

    Degenerate/nonfinite geometry is an unavailable angle, represented by
    NaN so the rest of a residue's metrics remain usable.
    """

    try:
        coordinates = np.asarray(points, dtype=float)
    except (TypeError, ValueError):
        return float("nan")
    if coordinates.shape != (4, 3) or not np.isfinite(coordinates).all():
        return float("nan")

    first = coordinates[1] - coordinates[0]
    central = coordinates[2] - coordinates[1]
    last = coordinates[3] - coordinates[2]
    central_norm = float(np.linalg.norm(central))
    if central_norm <= np.finfo(float).eps:
        return float("nan")
    normal_first = np.cross(first, central)
    normal_second = np.cross(central, last)
    first_norm = float(np.linalg.norm(normal_first))
    second_norm = float(np.linalg.norm(normal_second))
    if first_norm <= np.finfo(float).eps or second_norm <= np.finfo(float).eps:
        return float("nan")

    normal_first /= first_norm
    normal_second /= second_norm
    central_unit = central / central_norm
    x_value = float(np.dot(normal_first, normal_second))
    y_value = float(np.dot(np.cross(normal_first, central_unit), normal_second))
    angle = float(np.degrees(np.arctan2(y_value, x_value)))
    return (angle + 180.0) % 360.0 - 180.0


def unwrap_degrees(values: Sequence[float] | np.ndarray) -> np.ndarray:
    """Unwrap each consecutive finite segment without crossing NaN gaps."""

    try:
        raw = np.asarray(values, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValidationError("二面角序列必须是一维数值。") from exc
    if raw.ndim != 1:
        raise ValidationError("二面角序列必须是一维数值。")
    result = np.full(raw.shape, np.nan, dtype=float)
    finite = np.isfinite(raw)
    cursor = 0
    while cursor < raw.size:
        while cursor < raw.size and not finite[cursor]:
            cursor += 1
        start = cursor
        while cursor < raw.size and finite[cursor]:
            cursor += 1
        if start < cursor:
            result[start:cursor] = np.degrees(
                np.unwrap(np.radians(raw[start:cursor]))
            )
    return result


def _check_cancelled(cancelled: CancelledCallback | None) -> None:
    if cancelled is not None and cancelled():
        raise WorkflowCancelled("重点残基变化分析已安全停止。")


def _emit_progress(
    progress: ProgressCallback | None,
    message: str,
    completed: int,
    total: int,
) -> None:
    if progress is not None:
        progress(message, max(0, min(int(completed), int(total))), int(total))


def _open_universe(topology: Path, trajectory: Path) -> Any:
    try:
        import MDAnalysis as mda
    except Exception as exc:  # noqa: BLE001 - dependency boundary
        raise ValidationError(
            "重点残基分析需要可用的 MDAnalysis 环境。"
        ) from exc
    try:
        # Deliberately omit any trajectory-preload option: frames are streamed.
        return mda.Universe(str(topology), str(trajectory))
    except Exception as exc:  # noqa: BLE001 - readers expose varied errors
        raise ValidationError(f"无法读取 TPR/轨迹用于重点残基分析：{exc}") from exc


def _universe_atom_count(universe: Any) -> int:
    atoms = getattr(universe, "atoms", None)
    if atoms is None:
        raise ValidationError("MDAnalysis Universe 缺少 System 原子。")
    try:
        value = getattr(atoms, "n_atoms", None)
        if value is None:
            value = len(atoms)
        count = int(value)
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValidationError("无法确定轨迹 System 原子数。") from exc
    if count <= 0:
        raise ValidationError("轨迹 System 不含可分析原子。")
    return count


def _universe_atom_names(universe: Any, atom_count: int) -> tuple[str, ...]:
    try:
        names = tuple(str(value).strip() for value in universe.atoms.names)
    except Exception as exc:  # noqa: BLE001 - optional topology attributes vary
        raise ValidationError("TPR/轨迹缺少可验证的原子名称顺序。") from exc
    if len(names) != atom_count or any(not name for name in names):
        raise ValidationError("TPR/轨迹原子名称数量与 System 原子数不一致。")
    return names


def _validate_atom_index(value: object, atom_count: int, context: str) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValidationError(f"{context} 包含非整数原子索引。")
    integer = int(value)
    if integer < 0 or integer >= atom_count:
        raise ValidationError(
            f"{context} 的原子索引 {integer} 超出 0–{atom_count - 1}。"
        )
    return integer


def _catalog_atom_maps(
    catalog: ResidueCatalog,
    universe_names: tuple[str, ...],
    atom_count: int,
) -> tuple[dict[int, str], dict[int, str]]:
    names: dict[int, str] = {}
    owners: dict[int, str] = {}
    for entry in catalog.entries:
        if len(entry.atom_indices) != len(entry.atom_names):
            raise ValidationError(
                f"{entry.key} 的 atom index 与 atom name 数量不一致。"
            )
        for raw_index, raw_name in zip(entry.atom_indices, entry.atom_names):
            index = _validate_atom_index(raw_index, atom_count, entry.key)
            name = str(raw_name).strip()
            if not name:
                raise ValidationError(f"{entry.key} 含空原子名称。")
            if index in names:
                raise ValidationError(
                    f"蛋白残基目录中的原子索引 {index} 被多个残基重复占用。"
                )
            names[index] = name
            owners[index] = entry.key
            if universe_names[index] != name:
                raise ValidationError(
                    f"{entry.key} 的原子名称顺序不匹配：索引 {index} "
                    f"目录为 {name}，轨迹为 {universe_names[index]}。"
                )
    return names, owners


def _selected_entries(
    request: ResidueDynamicsRequest,
    atom_count: int,
) -> tuple[ResidueCatalogEntry, ...]:
    keys = tuple(str(key) for key in request.selected_keys)
    if not keys:
        raise ValidationError("请至少选择一个氨基酸再进行变化分析。")
    if len(keys) > MAX_SELECTED_RESIDUES:
        raise ValidationError(
            f"最多分析 {MAX_SELECTED_RESIDUES} 个残基；当前为 {len(keys)} 个。"
        )
    if len(set(keys)) != len(keys):
        raise ValidationError("重点残基选择中存在重复的稳定键。")

    by_key = {entry.key: entry for entry in request.catalog.entries}
    if len(by_key) != len(request.catalog.entries):
        raise ValidationError("蛋白残基目录中存在重复的稳定键。")
    missing = [key for key in keys if key not in by_key]
    if missing:
        raise ValidationError("重点残基不在当前 TPR 目录中：" + ", ".join(missing))

    result: list[ResidueCatalogEntry] = []
    for key in keys:
        entry = by_key[key]
        if len(entry.atom_masses) != len(entry.atom_indices):
            raise ValidationError(f"{entry.key} 的原子质量与原子索引数量不一致。")
        atom_indices = tuple(
            _validate_atom_index(index, atom_count, entry.key)
            for index in entry.atom_indices
        )
        if len(set(atom_indices)) != len(atom_indices):
            raise ValidationError(f"{entry.key} 含重复原子索引。")
        heavy_indices = tuple(
            _validate_atom_index(index, atom_count, entry.key)
            for index in entry.heavy_atom_indices
        )
        if not heavy_indices:
            raise ValidationError(f"{entry.key} 没有可用于 RMSD/RMSF 的重原子。")
        if len(set(heavy_indices)) != len(heavy_indices):
            raise ValidationError(f"{entry.key} 含重复重原子索引。")
        if not set(heavy_indices).issubset(atom_indices):
            raise ValidationError(f"{entry.key} 的重原子索引不属于该残基。")
        angle_names: set[str] = set()
        for definition in entry.dihedrals:
            if definition.name not in _ANGLE_NAMES:
                raise ValidationError(
                    f"{entry.key} 含不支持的二面角定义：{definition.name}。"
                )
            if definition.name in angle_names:
                raise ValidationError(
                    f"{entry.key} 含重复二面角定义：{definition.name}。"
                )
            angle_names.add(definition.name)
            if len(definition.atom_indices) != 4:
                raise ValidationError(
                    f"{entry.key} 的 {definition.name} 不是四原子定义。"
                )
            for index in definition.atom_indices:
                _validate_atom_index(index, atom_count, f"{entry.key} {definition.name}")
        result.append(entry)
    return tuple(result)


def _normalise_explicit_fit_groups(
    request: ResidueDynamicsRequest,
    atom_count: int,
    protein_indices: tuple[int, ...],
) -> dict[str, tuple[int, ...]]:
    result: dict[str, tuple[int, ...]] = {}
    canonical = {name.casefold(): name for name in _ALIGNMENT_ORDER}
    for raw_name, raw_indices in request.fit_group_indices:  # type: ignore[union-attr]
        name_text = str(raw_name).strip()
        name = canonical.get(name_text.casefold())
        if name is None:
            raise ValidationError(
                f"未知对齐组：{name_text or '<空>'}；仅支持 Backbone、Receptor、Solute。"
            )
        if name in result:
            raise ValidationError(f"对齐组 {name} 被重复提供。")
        indices = tuple(
            _validate_atom_index(index, atom_count, f"对齐组 {name}")
            for index in raw_indices
        )
        if len(set(indices)) != len(indices):
            raise ValidationError(f"对齐组 {name} 含重复原子索引。")
        result[name] = indices

    solute = result.get("Solute")
    if (
        solute is not None
        and len(set(protein_indices)) < atom_count
        and set(solute) == set(range(atom_count))
    ):
        raise ValidationError(
            "不能把含溶剂/离子的完整 System 直接当作 Solute 对齐组；"
            "请提供经过拓扑确认的 Solute 原子索引。"
        )
    return result


def _fit_group_candidates(
    request: ResidueDynamicsRequest,
    catalog_names: dict[int, str],
    atom_count: int,
) -> tuple[tuple[str, tuple[int, ...]], ...]:
    protein_indices = tuple(sorted(catalog_names))
    explicit = _normalise_explicit_fit_groups(
        request, atom_count, protein_indices
    )
    derived_backbone = tuple(
        index
        for index in protein_indices
        if catalog_names[index].upper() in _BACKBONE_ATOM_NAMES
    )
    groups: dict[str, tuple[int, ...]] = {
        "Backbone": derived_backbone,
        "Receptor": protein_indices,
    }
    groups.update(explicit)
    candidates = tuple(
        (name, groups.get(name, ()))
        for name in _ALIGNMENT_ORDER
        if len(groups.get(name, ())) >= 3
    )
    if not candidates:
        raise ValidationError(
            "Backbone、Receptor 和显式 Solute 均不足 3 个原子，无法进行刚体对齐。"
        )
    return candidates


def _trajectory_length(trajectory: Any) -> int:
    try:
        count = int(len(trajectory))
    except (TypeError, ValueError) as exc:
        raise ValidationError("无法确定轨迹存储帧数。") from exc
    if count <= 0:
        raise ValidationError("轨迹没有可分析的存储帧。")
    return count


def _rewind(trajectory: Any) -> None:
    rewind = getattr(trajectory, "rewind", None)
    if callable(rewind):
        rewind()


def _set_frame(trajectory: Any, frame_index: int) -> Any:
    try:
        return trajectory[frame_index]
    except Exception as exc:  # noqa: BLE001 - reader error boundary
        raise ValidationError(f"无法读取轨迹帧 {frame_index + 1}：{exc}") from exc


def _frame_time_ps(trajectory: Any, timestep: Any, frame_index: int) -> float:
    value = getattr(timestep, "time", None)
    if value is None:
        value = getattr(getattr(trajectory, "ts", None), "time", None)
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"轨迹帧 {frame_index + 1} 缺少有效的 ps 时间。") from exc
    if not np.isfinite(result):
        raise ValidationError(f"轨迹帧 {frame_index + 1} 的时间不是有限值。")
    return result


def _required_indices(
    selected: tuple[ResidueCatalogEntry, ...],
    fit_indices: tuple[int, ...],
    *,
    need_heavy: bool = True,
    need_angles: bool = True,
) -> tuple[int, ...]:
    required = set(fit_indices)
    for entry in selected:
        if need_heavy:
            required.update(entry.heavy_atom_indices)
        if need_angles:
            for definition in entry.dihedrals:
                required.update(definition.atom_indices)
    return tuple(sorted(required))


def _frame_positions(
    universe: Any,
    indices: tuple[int, ...],
    frame_number: int,
) -> dict[int, np.ndarray]:
    try:
        group = universe.atoms[np.asarray(indices, dtype=int)]
        values = np.asarray(group.positions, dtype=float)
    except Exception as exc:  # noqa: BLE001 - reader/AtomGroup boundary
        raise ValidationError(f"无法读取轨迹帧 {frame_number} 的必需坐标：{exc}") from exc
    if values.shape != (len(indices), 3):
        raise ValidationError(
            f"轨迹帧 {frame_number} 的坐标形状不匹配："
            f"期望 {len(indices)}×3，实际 {values.shape}。"
        )
    return {index: values[offset].copy() for offset, index in enumerate(indices)}


def _coordinates(
    positions: dict[int, np.ndarray],
    indices: Sequence[int],
    *,
    frame_number: int,
    context: str,
) -> np.ndarray:
    try:
        values = np.asarray([positions[int(index)] for index in indices], dtype=float)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValidationError(
            f"轨迹帧 {frame_number} 的 {context} 原子索引与坐标不匹配。"
        ) from exc
    if values.shape != (len(indices), 3):
        raise ValidationError(
            f"轨迹帧 {frame_number} 的 {context} 坐标数量不匹配。"
        )
    if not np.isfinite(values).all():
        raise ValidationError(
            f"{context} 在轨迹帧 {frame_number} 含 NaN 或无穷坐标。"
        )
    return values


def _heavy_masses(entry: ResidueCatalogEntry) -> np.ndarray | None:
    mass_by_index = {
        int(index): mass for index, mass in zip(entry.atom_indices, entry.atom_masses)
    }
    values: list[float] = []
    for index in entry.heavy_atom_indices:
        mass = mass_by_index.get(int(index))
        if mass is None:
            return None
        try:
            numeric = float(mass)
        except (TypeError, ValueError):
            return None
        if not np.isfinite(numeric) or numeric <= 0.0:
            return None
        values.append(numeric)
    return np.asarray(values, dtype=float)


def _center(coordinates: np.ndarray, masses: np.ndarray | None) -> np.ndarray:
    if masses is None:
        return coordinates.mean(axis=0)
    return np.average(coordinates, axis=0, weights=masses)


def _distance_pair_from_angstrom(value: float, context: str) -> tuple[float, float]:
    if not np.isfinite(value) or value < 0.0:
        raise ValidationError(f"{context} 产生了无效距离。")
    nm = float(value) / 10.0
    angstrom = nm * 10.0
    if not np.isfinite(nm) or angstrom != nm * 10.0:
        raise ValidationError(f"{context} 的 Å/nm 换算校验失败。")
    return nm, angstrom


def _row_identity(entry: ResidueCatalogEntry) -> dict[str, object]:
    return {
        "residue_key": entry.key,
        "chain_label": entry.chain_label,
        "resname": entry.resname,
        "resid": entry.resid,
    }


def analyze_selected_residues(
    request: ResidueDynamicsRequest,
    *,
    progress: ProgressCallback | None = None,
    cancelled: CancelledCallback | None = None,
) -> ResidueDynamicsResult:
    """Analyze every stored frame using a two-pass streaming MDAnalysis run."""

    _check_cancelled(cancelled)
    universe = _open_universe(request.topology, request.trajectory)
    atom_count = _universe_atom_count(universe)
    try:
        catalog_atom_count = int(request.catalog.topology_atom_count)
    except (TypeError, ValueError) as exc:
        raise ValidationError("TPR 残基目录缺少有效的 System 原子数。") from exc
    if catalog_atom_count != atom_count:
        raise ValidationError(
            "TPR 残基目录与轨迹 System 原子数不一致："
            f"目录 {request.catalog.topology_atom_count}，轨迹 {atom_count}。"
        )
    # Enforce the public selection limit before walking the whole catalog so
    # an oversized request receives the actionable 50-residue error directly.
    selected = _selected_entries(request, atom_count)
    universe_names = _universe_atom_names(universe, atom_count)
    catalog_names, _owners = _catalog_atom_maps(
        request.catalog, universe_names, atom_count
    )
    fit_candidates = _fit_group_candidates(
        request, catalog_names, atom_count
    )
    requested = set(request.metrics)
    need_heavy_timeseries = bool(
        requested & {"rmsd", "com_displacement"}
    )
    need_rmsf = "rmsf" in requested
    need_angles = "dihedrals" in requested
    need_selected_heavy = need_heavy_timeseries or need_rmsf
    need_timeseries = need_heavy_timeseries or need_angles
    candidate_fit_indices = tuple(
        sorted({index for _name, indices in fit_candidates for index in indices})
    )
    required_indices = _required_indices(
        selected,
        candidate_fit_indices,
        need_heavy=need_selected_heavy,
        need_angles=need_angles,
    )

    trajectory = universe.trajectory
    frame_count = _trajectory_length(trajectory)
    total_progress = frame_count * 2 + 2
    _emit_progress(progress, "正在读取全部存储帧时间…", 0, total_progress)

    # Pass one: read times only.  Explicit indexing plus rewind avoids relying
    # on reader-specific iterator state.
    times: list[float] = []
    _rewind(trajectory)
    for frame_index in range(frame_count):
        _check_cancelled(cancelled)
        timestep = _set_frame(trajectory, frame_index)
        times.append(_frame_time_ps(trajectory, timestep, frame_index))
        _emit_progress(
            progress,
            f"读取轨迹时间 {frame_index + 1}/{frame_count}",
            frame_index + 1,
            total_progress,
        )
    times_array = np.asarray(times, dtype=float)
    frame_indices = _selected_frame_indices(times_array, request)
    bounded_request = replace(request, max_analysis_frames=0)
    bounded_frame_indices = _selected_frame_indices(times_array, bounded_request)
    bounded_reference = resolve_reference_frame(
        times_array[np.asarray(bounded_frame_indices, dtype=int)],
        request.reference,
    )
    reference_frame_index = bounded_frame_indices[bounded_reference.frame_index]
    reference = replace(
        bounded_reference,
        frame_index=reference_frame_index,
        frame_number=reference_frame_index + 1,
    )

    # Capture immutable reference coordinates before streaming the metric pass.
    _check_cancelled(cancelled)
    _rewind(trajectory)
    _set_frame(trajectory, reference.frame_index)
    reference_positions = _frame_positions(
        universe, required_indices, reference.frame_number
    )
    warnings: list[str] = []
    if request.catalog.warning:
        warnings.append(str(request.catalog.warning))
    alignment_group = ""
    fit_indices: tuple[int, ...] = ()
    reference_fit: np.ndarray | None = None
    for candidate_name, candidate_indices in fit_candidates:
        candidate_coordinates = _coordinates(
            reference_positions,
            candidate_indices,
            frame_number=reference.frame_number,
            context=f"对齐组 {candidate_name}",
        )
        if _coordinate_rank(candidate_coordinates) < 2:
            warnings.append(
                f"参考帧中的 {candidate_name} 对齐组原子共线或重合，已尝试下一对齐组。"
            )
            continue
        alignment_group = candidate_name
        fit_indices = candidate_indices
        reference_fit = candidate_coordinates
        break
    if reference_fit is None:
        candidate_names = "、".join(name for name, _indices in fit_candidates)
        raise ValidationError(
            f"参考帧 {reference.frame_number} 的候选对齐组（{candidate_names}）"
            "均退化为共线或重合坐标，无法进行刚体对齐。"
        )
    if alignment_group != "Backbone":
        warnings.append(
            f"Backbone 不可用，已回退到 {alignment_group} 对齐组。"
        )

    reference_heavy: dict[str, np.ndarray] = {}
    reference_centers: dict[str, np.ndarray] = {}
    mass_vectors: dict[str, np.ndarray | None] = {}
    angle_definitions: dict[str, dict[str, tuple[int, int, int, int]]] = {}
    dihedral_availability: dict[str, dict[str, object]] = {}
    for entry in selected:
        _check_cancelled(cancelled)
        if need_heavy_timeseries:
            heavy = _coordinates(
                reference_positions,
                entry.heavy_atom_indices,
                frame_number=reference.frame_number,
                context=entry.key,
            )
            if "rmsd" in requested:
                reference_heavy[entry.key] = heavy
            if "com_displacement" in requested:
                masses = _heavy_masses(entry)
                mass_vectors[entry.key] = masses
                if masses is None:
                    warnings.append(
                        f"{entry.key}（{entry.chain_label}:{entry.resid}）"
                        "重原子质量不完整，质心位移已回退为几何中心。"
                    )
                reference_centers[entry.key] = _center(heavy, masses)
        if not need_angles:
            continue
        definitions: dict[str, tuple[int, int, int, int]] = {}
        for definition in entry.dihedrals:
            indices = tuple(int(value) for value in definition.atom_indices)
            # Validate nonfinite reference angle coordinates with residue/frame
            # context; degenerate finite geometry remains a normal NaN angle.
            _coordinates(
                reference_positions,
                indices,
                frame_number=reference.frame_number,
                context=f"{entry.key} {definition.name}",
            )
            definitions[definition.name] = indices  # type: ignore[assignment]
        angle_definitions[entry.key] = definitions
        defined_angles = tuple(
            name for name in _ANGLE_NAMES if name in definitions
        )
        missing_angles = tuple(
            name for name in _ANGLE_NAMES if name not in definitions
        )
        dihedral_availability[entry.key] = {
            "residue_key": entry.key,
            "defined_angles": list(defined_angles),
            "missing_angles": list(missing_angles),
            "all_nan_angles": [],
        }
        missing_backbone = [
            name for name in ("phi", "psi") if name not in definitions
        ]
        if missing_backbone:
            warnings.append(
                f"{entry.key} 未定义主链二面角 {'/'.join(missing_backbone)}；"
                "可能位于末端、断链处或缺少所需原子，相应列保留 NaN。"
            )
        if not any(name.startswith("chi") for name in definitions):
            warnings.append(
                f"{entry.key} 无适用或可完整定义的侧链 χ1–χ4；相应列保留 NaN。"
            )

    _emit_progress(
        progress,
        f"参考构象已映射到第 {reference.frame_number} 帧",
        frame_count + 1,
        total_progress,
    )

    welford = (
        {
            entry.key: _WelfordState.empty(len(entry.heavy_atom_indices))
            for entry in selected
        }
        if need_rmsf
        else {}
    )
    rows: list[dict[str, object]] = []

    # Pass two: coordinates are read one frame at a time and discarded after
    # the current rows/Welford state are updated.
    _rewind(trajectory)
    for analysis_offset, frame_index in enumerate(frame_indices, start=1):
        _check_cancelled(cancelled)
        _set_frame(trajectory, frame_index)
        frame_number = frame_index + 1
        positions = _frame_positions(universe, required_indices, frame_number)
        mobile_fit = _coordinates(
            positions,
            fit_indices,
            frame_number=frame_number,
            context=f"对齐组 {alignment_group}",
        )
        try:
            rotation, translation = kabsch_transform(mobile_fit, reference_fit)
        except ValidationError as exc:
            raise ValidationError(
                f"对齐组 {alignment_group} 在轨迹帧 {frame_number} 无法安全对齐：{exc}"
            ) from exc

        for entry in selected:
            _check_cancelled(cancelled)
            aligned_heavy: np.ndarray | None = None
            if need_selected_heavy:
                mobile_heavy = _coordinates(
                    positions,
                    entry.heavy_atom_indices,
                    frame_number=frame_number,
                    context=entry.key,
                )
                aligned_heavy = mobile_heavy @ rotation + translation
                if need_rmsf:
                    welford[entry.key].update(aligned_heavy / 10.0)

            if not need_timeseries:
                continue

            row: dict[str, object] = {
                "frame_index": frame_index,
                "frame_number": frame_number,
                "time_ps": float(times[frame_index]),
                "time_ns": float(times[frame_index]) / 1000.0,
                **_row_identity(entry),
            }
            if "rmsd" in requested:
                assert aligned_heavy is not None
                differences = aligned_heavy - reference_heavy[entry.key]
                rmsd_angstrom_raw = float(
                    np.sqrt(np.mean(np.sum(differences * differences, axis=1)))
                )
                rmsd_nm, rmsd_angstrom = _distance_pair_from_angstrom(
                    rmsd_angstrom_raw,
                    f"{entry.key} 第 {frame_number} 帧 RMSD",
                )
                row["rmsd_nm"] = rmsd_nm
                row["rmsd_angstrom"] = rmsd_angstrom
            if "com_displacement" in requested:
                assert aligned_heavy is not None
                center = _center(aligned_heavy, mass_vectors[entry.key])
                displacement_angstrom_raw = float(
                    np.linalg.norm(center - reference_centers[entry.key])
                )
                displacement_nm, displacement_angstrom = (
                    _distance_pair_from_angstrom(
                        displacement_angstrom_raw,
                        f"{entry.key} 第 {frame_number} 帧质心位移",
                    )
                )
                row["com_displacement_nm"] = displacement_nm
                row["com_displacement_angstrom"] = displacement_angstrom
            if need_angles:
                definitions = angle_definitions[entry.key]
                for angle_name in _ANGLE_NAMES:
                    raw_angle = float("nan")
                    indices = definitions.get(angle_name)
                    if indices is not None:
                        angle_coordinates = _coordinates(
                            positions,
                            indices,
                            frame_number=frame_number,
                            context=f"{entry.key} {angle_name}",
                        )
                        aligned_angle = angle_coordinates @ rotation + translation
                        raw_angle = calculate_dihedral_degrees(aligned_angle)
                    row[f"{angle_name}_deg"] = raw_angle
                    row[f"{angle_name}_unwrapped_deg"] = float("nan")
            rows.append(row)

        _emit_progress(
            progress,
            f"分析轨迹帧 {analysis_offset}/{len(frame_indices)}"
            f"（原始第 {frame_number} 帧）",
            frame_count + 1 + analysis_offset,
            total_progress,
        )

    # Unwrap each residue/angle independently and never bridge a NaN gap.
    if need_angles:
        for entry in selected:
            _check_cancelled(cancelled)
            row_indices = [
                index
                for index, row in enumerate(rows)
                if row["residue_key"] == entry.key
            ]
            for angle_name in _ANGLE_NAMES:
                raw_values = np.asarray(
                    [rows[index][f"{angle_name}_deg"] for index in row_indices],
                    dtype=float,
                )
                unwrapped = unwrap_degrees(raw_values)
                for row_index, value in zip(row_indices, unwrapped):
                    rows[row_index][f"{angle_name}_unwrapped_deg"] = float(value)
                if (
                    angle_name in angle_definitions[entry.key]
                    and not np.isfinite(raw_values).any()
                ):
                    availability = dihedral_availability[entry.key]
                    all_nan = availability["all_nan_angles"]
                    assert isinstance(all_nan, list)
                    all_nan.append(angle_name)
                    warnings.append(
                        f"{entry.key} 的 {angle_name} 虽有原子定义，"
                        "但所有帧几何均退化；相应列保留 NaN。"
                    )

    rmsf_rows: list[dict[str, object]] = []
    for entry in selected if need_rmsf else ():
        _check_cancelled(cancelled)
        state = welford[entry.key]
        if state.count != len(frame_indices) or state.count <= 0:
            raise ValidationError(f"{entry.key} 的 RMSF 帧计数不完整。")
        atom_rmsf_nm = np.sqrt(np.sum(state.m2 / state.count, axis=1))
        if not np.isfinite(atom_rmsf_nm).all():
            raise ValidationError(f"{entry.key} 的 RMSF 产生了非有限值。")
        local_names = {
            int(index): str(name).strip()
            for index, name in zip(entry.atom_indices, entry.atom_names)
        }
        for atom_index, atom_name, rmsf_nm_value in zip(
            entry.heavy_atom_indices,
            (local_names[int(index)] for index in entry.heavy_atom_indices),
            atom_rmsf_nm,
        ):
            rmsf_nm = float(rmsf_nm_value)
            rmsf_angstrom = rmsf_nm * 10.0
            rmsf_rows.append(
                {
                    **_row_identity(entry),
                    "atom_index": int(atom_index),
                    "atom_name": atom_name,
                    "row_type": "atom",
                    "rmsf_nm": rmsf_nm,
                    "rmsf_angstrom": rmsf_angstrom,
                }
            )
        residue_rmsf_nm = float(np.sqrt(np.mean(atom_rmsf_nm * atom_rmsf_nm)))
        rmsf_rows.append(
            {
                **_row_identity(entry),
                "atom_index": None,
                "atom_name": "__RESIDUE_RMS__",
                "row_type": "residue_summary",
                "rmsf_nm": residue_rmsf_nm,
                "rmsf_angstrom": residue_rmsf_nm * 10.0,
            }
        )

    _check_cancelled(cancelled)
    metadata: dict[str, object] = {
        "topology": str(request.topology),
        "trajectory": str(request.trajectory),
        "output_dir": str(request.output_dir),
        "topology_atom_count": atom_count,
        "frame_count": len(frame_indices),
        "trajectory_frame_count": frame_count,
        "requested_metrics": list(request.metrics),
        "selected_frame_indices": list(frame_indices),
        "start_ns": request.start_ns,
        "end_ns": request.end_ns,
        "max_analysis_frames": request.max_analysis_frames,
        "selected_keys": list(request.selected_keys),
        "selected_residues": [
            {
                "key": entry.key,
                "chain_label": entry.chain_label,
                "resname": entry.resname,
                "resid": entry.resid,
                "atom_indices": list(entry.atom_indices),
                "heavy_atom_indices": list(entry.heavy_atom_indices),
            }
            for entry in selected
        ],
        "reference_request": {
            "mode": request.reference.mode,
            "value": request.reference.value,
        },
        "resolved_reference": {
            "frame_index": reference.frame_index,
            "frame_number": reference.frame_number,
            "time_ps": reference.time_ps,
            "requested_mode": reference.requested_mode,
            "requested_value": reference.requested_value,
            "mapping_error_ps": reference.mapping_error_ps,
        },
        "alignment_group": alignment_group,
        "alignment_atom_count": len(fit_indices),
        "alignment_atom_indices": list(fit_indices),
        "fit_group": {
            "name": alignment_group,
            "atom_indices": list(fit_indices),
        },
        "dihedral_availability": (
            [dihedral_availability[entry.key] for entry in selected]
            if need_angles
            else []
        ),
        "coordinate_input_unit": "angstrom",
        "time_input_unit": "ps",
        "canonical_distance_unit": "nm",
        "angstrom_per_nm": 10.0,
        "every_stored_frame": frame_indices == tuple(range(frame_count)),
        "streaming_passes": 2,
    }
    _emit_progress(progress, "重点残基数值分析完成", total_progress, total_progress)
    _check_cancelled(cancelled)
    return ResidueDynamicsResult(
        reference=reference,
        alignment_group=alignment_group,
        timeseries_rows=tuple(rows),
        rmsf_rows=tuple(rmsf_rows),
        warnings=tuple(warnings),
        metadata=metadata,
    )


def _atomic_text(path: Path, text: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_path = tempfile.mkstemp(
        prefix=".tmp-", dir=str(path.parent)
    )
    os.close(descriptor)
    temporary = Path(raw_path)
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        _replace_with_permission_retry(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _atomic_json(path: Path, payload: Mapping[str, object]) -> Path:
    return _atomic_text(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        + "\n",
    )


def _stable_json_hash(payload: Mapping[str, object]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _canonical_fingerprint(record: Mapping[str, object]) -> dict[str, object]:
    if record.get("missing"):
        return {"path": str(record.get("path", "")), "missing": True}
    return {
        "path": str(record.get("path", "")),
        "size": int(record.get("size", 0)),
        "sha256": str(record.get("sha256", "")),
        "strategy": str(record.get("strategy", "")),
    }


def _input_fingerprints_from_metadata(
    metadata: Mapping[str, object],
) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for name in ("topology", "trajectory"):
        raw_path = str(metadata.get(name, "")).strip()
        path = Path(raw_path).expanduser() if raw_path else Path("__missing_input__")
        record = output_fingerprints([path])[0]
        result[name] = dict(record)
    return result


def _signature_payload(
    result: ResidueDynamicsResult,
    input_fingerprints: Mapping[str, Mapping[str, object]],
    *,
    include_selection: bool = True,
) -> dict[str, object]:
    metadata = result.metadata
    selected_keys = [str(value) for value in metadata.get("selected_keys", ())]
    fit_group = metadata.get("fit_group", {})
    resolved_reference = metadata.get("resolved_reference", {})
    reference_request = metadata.get("reference_request", {})
    requested_metrics = _canonical_metrics(metadata.get("requested_metrics"))
    selected_frame_indices = metadata.get("selected_frame_indices", ())
    if not isinstance(selected_frame_indices, Sequence):
        selected_frame_indices = ()
    payload: dict[str, object] = {
        "analysis_revision": RESIDUE_DYNAMICS_REVISION,
        "inputs": {
            name: _canonical_fingerprint(record)
            for name, record in sorted(input_fingerprints.items())
        },
        "reference_request": dict(reference_request)
        if isinstance(reference_request, Mapping)
        else {},
        "resolved_reference": dict(resolved_reference)
        if isinstance(resolved_reference, Mapping)
        else {},
        "fit_group": dict(fit_group) if isinstance(fit_group, Mapping) else {},
        "metrics": list(requested_metrics),
        "frame_window": {
            "start_ns": float(metadata.get("start_ns", 0.0)),
            "end_ns": (
                None
                if metadata.get("end_ns") is None
                else float(metadata.get("end_ns"))
            ),
            "max_analysis_frames": int(metadata.get("max_analysis_frames", 0)),
            "selected_frame_indices": [
                int(index) for index in selected_frame_indices
            ],
            "frame_count": int(metadata.get("frame_count", 0)),
            "trajectory_frame_count": int(
                metadata.get(
                    "trajectory_frame_count", metadata.get("frame_count", 0)
                )
            ),
        },
        "every_stored_frame": bool(metadata.get("every_stored_frame", False)),
    }
    if include_selection:
        payload["selected_keys"] = selected_keys
    return payload


def build_residue_dynamics_signature(
    result: ResidueDynamicsResult,
    *,
    input_fingerprints: Mapping[str, Mapping[str, object]] | None = None,
) -> tuple[str, dict[str, object]]:
    """Return the scientific cache signature and its canonical evidence.

    Display mode, colours, transparency, solvent visibility and VMD frame
    step are intentionally absent.  The resolved reference and fit group are
    included because both alter the numerical result.
    """

    fingerprints = (
        {name: dict(record) for name, record in input_fingerprints.items()}
        if input_fingerprints is not None
        else _input_fingerprints_from_metadata(result.metadata)
    )
    payload = _signature_payload(result, fingerprints)
    return _stable_json_hash(payload), payload


def _request_payload(
    request: ResidueDynamicsRequest,
    *,
    include_selection: bool,
) -> dict[str, object]:
    inputs = _input_fingerprints_from_metadata(
        {"topology": str(request.topology), "trajectory": str(request.trajectory)}
    )
    payload: dict[str, object] = {
        "analysis_revision": RESIDUE_DYNAMICS_REVISION,
        "inputs": {
            name: _canonical_fingerprint(record)
            for name, record in sorted(inputs.items())
        },
        "reference_request": {
            "mode": str(request.reference.mode),
            "value": request.reference.value,
        },
        "fit_group_indices": [
            [str(name), [int(index) for index in indices]]
            for name, indices in request.fit_group_indices  # type: ignore[union-attr]
        ],
        "metrics": list(request.metrics),
        "frame_window": {
            "start_ns": request.start_ns,
            "end_ns": request.end_ns,
            "max_analysis_frames": request.max_analysis_frames,
        },
        "every_stored_frame": (
            request.start_ns == 0.0
            and request.end_ns is None
            and request.max_analysis_frames == 0
        ),
    }
    if include_selection:
        payload["selected_keys"] = [str(key) for key in request.selected_keys]
    return payload


def _combined_request_payload(
    request: ResidueDynamicsRequest,
    per_residue_payload: Mapping[str, object],
) -> dict[str, object]:
    """Compose the run identity without changing per-residue cache identity."""

    payload = dict(per_residue_payload)
    payload["interactions"] = {
        "requested": bool(request.analyze_interactions),
        "analysis_revision": INTERACTION_ANALYSIS_REVISION,
        "contact_cutoff_nm": CONTACT_CUTOFF_NM,
        "hbond_distance_cutoff_nm": HBOND_DA_CUTOFF_NM,
        "hbond_angle_cutoff_deg": HBOND_DHA_ANGLE_DEG,
    }
    return payload


def _interaction_request(request: ResidueDynamicsRequest) -> ResidueInteractionRequest:
    """Freeze exactly the selected stable keys for the optional pairwise layer."""

    return ResidueInteractionRequest(
        topology=request.topology,
        trajectory=request.trajectory,
        catalog=request.catalog,
        selected_keys=tuple(str(key) for key in request.selected_keys),
        contact_cutoff_nm=CONTACT_CUTOFF_NM,
        hbond_distance_cutoff_nm=HBOND_DA_CUTOFF_NM,
        hbond_angle_cutoff_deg=HBOND_DHA_ANGLE_DEG,
    )


def _csv_scalar(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if math.isnan(number):
            return "nan"
        if math.isinf(number):
            raise ValidationError("输出 CSV 含无穷数值。")
        return format(number, ".17g")
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    return str(value)


def _normalised_timeseries_rows(
    result: ResidueDynamicsResult,
) -> tuple[dict[str, object], ...]:
    metrics = _requested_metrics(result)
    columns = _timeseries_columns(metrics)
    requested = set(metrics)
    rows: list[dict[str, object]] = []
    for source in result.timeseries_rows:
        row = {column: source.get(column, float("nan")) for column in columns}
        for metric, label in (
            ("rmsd", "RMSD"),
            ("com_displacement", "质心位移"),
        ):
            if metric not in requested:
                continue
            nm_column = f"{metric}_nm"
            angstrom_column = f"{metric}_angstrom"
            try:
                value_nm = float(row[nm_column])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValidationError(f"重点残基 {label} 含无效距离。") from exc
            if not math.isfinite(value_nm) or value_nm < 0.0:
                raise ValidationError(
                    f"重点残基 {label} 必须是有限的非负 nm 数值。"
                )
            row[nm_column] = value_nm
            row[angstrom_column] = value_nm * 10.0
            if float(row[angstrom_column]) != float(row[nm_column]) * 10.0:
                raise ValidationError(f"{label} 的 Å/nm 换算校验失败。")
        rows.append(row)
    return tuple(rows)


def _normalised_rmsf_rows(
    result: ResidueDynamicsResult,
) -> tuple[dict[str, object], ...]:
    columns = _rmsf_columns(_requested_metrics(result))
    if not columns:
        return ()
    rows: list[dict[str, object]] = []
    for source in result.rmsf_rows:
        row = {column: source.get(column, "") for column in columns}
        try:
            rmsf_nm = float(row["rmsf_nm"])
        except (TypeError, ValueError) as exc:
            raise ValidationError("重点残基 RMSF 含无效距离。") from exc
        if not math.isfinite(rmsf_nm) or rmsf_nm < 0.0:
            raise ValidationError("重点残基 RMSF 必须是有限的非负 nm 数值。")
        row["rmsf_nm"] = rmsf_nm
        row["rmsf_angstrom"] = rmsf_nm * 10.0
        if float(row["rmsf_angstrom"]) != float(row["rmsf_nm"]) * 10.0:
            raise ValidationError("RMSF 的 Å/nm 换算校验失败。")
        rows.append(row)
    return tuple(rows)


def _write_csv_atomic(
    path: Path,
    columns: Sequence[str],
    rows: Sequence[Mapping[str, object]],
) -> Path:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(columns), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: _csv_scalar(row.get(column)) for column in columns})
    return _atomic_text(path, buffer.getvalue())


def _circular_angle_summaries(
    rows: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    keys = tuple(dict.fromkeys(str(row.get("residue_key", "")) for row in rows))
    summaries: list[dict[str, object]] = []
    for key in keys:
        for angle_name in _ANGLE_NAMES:
            values: list[float] = []
            for row in rows:
                if str(row.get("residue_key", "")) != key:
                    continue
                try:
                    value = float(row.get(f"{angle_name}_deg", float("nan")))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(value):
                    values.append(value)
            if not values:
                continue
            radians = np.radians(np.asarray(values, dtype=float))
            mean_sine = float(np.mean(np.sin(radians)))
            mean_cosine = float(np.mean(np.cos(radians)))
            resultant_length = float(math.hypot(mean_sine, mean_cosine))
            mean_degrees: float | None
            if resultant_length <= 1e-12:
                mean_degrees = None
            else:
                mean_degrees = float(
                    np.degrees(np.arctan2(mean_sine, mean_cosine))
                )
                mean_degrees = (mean_degrees + 180.0) % 360.0 - 180.0
            summaries.append(
                {
                    "residue_key": key,
                    "angle": angle_name,
                    "finite_frame_count": len(values),
                    "circular_mean_deg": mean_degrees,
                    "mean_direction_defined": mean_degrees is not None,
                    "mean_resultant_length": resultant_length,
                    "method": "circular_sine_cosine_components",
                }
            )
    return summaries


def _relative_link(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _render_report(
    result: ResidueDynamicsResult,
    output_dir: Path,
    *,
    timeseries_csv: Path | None,
    rmsf_csv: Path | None,
    plot_paths: Sequence[Path],
    input_fingerprints: Mapping[str, Mapping[str, object]],
    warnings: Sequence[str],
    circular_summaries: Sequence[Mapping[str, object]],
    status: str,
    interactions: Mapping[str, object] | None = None,
) -> str:
    metadata = result.metadata
    requested_metrics = _requested_metrics(result)
    reference_request = metadata.get("reference_request", {})
    resolved = metadata.get("resolved_reference", {})
    end_ns_label = (
        "轨迹末尾" if metadata.get("end_ns") is None else metadata.get("end_ns")
    )
    lines = [
        "# 重点氨基酸变化分析报告",
        "",
        f"- 状态：`{status}`",
        f"- 分析修订：`{RESIDUE_DYNAMICS_REVISION}`",
        f"- 拓扑：`{metadata.get('topology', '')}`",
        f"- 轨迹：`{metadata.get('trajectory', '')}`",
        f"- 分析帧数：{metadata.get('frame_count', 0)} / 轨迹总帧数 {metadata.get('trajectory_frame_count', metadata.get('frame_count', 0))}",
        f"- 对齐组：{result.alignment_group}（{metadata.get('alignment_atom_count', 0)} 个原子）",
        f"- 请求局部动力学指标：{', '.join(requested_metrics) if requested_metrics else '未请求局部动力学指标'}",
        f"- 时间窗：{metadata.get('start_ns', 0.0)}–{end_ns_label} ns；最大分析帧数：{metadata.get('max_analysis_frames', 0)}",
        "",
        "## 输入指纹",
        "",
    ]
    for name in ("topology", "trajectory"):
        record = input_fingerprints.get(name, {})
        lines.append(
            f"- {name}: `{record.get('sha256', 'missing')}`；"
            f"大小 {record.get('size', 'unknown')} bytes"
        )
    lines.extend(["", "## 参考构象", ""])
    if requested_metrics:
        lines.extend(
            [
                f"- 请求：`{reference_request}`",
                f"- 实际帧：{resolved.get('frame_number', result.reference.frame_number)}",
                f"- 实际时间：{float(resolved.get('time_ps', result.reference.time_ps)) / 1000.0:g} ns",
                f"- 映射误差：{float(resolved.get('mapping_error_ps', result.reference.mapping_error_ps)):g} ps",
            ]
        )
    else:
        lines.append("- 未请求局部动力学指标，因此未解析参考构象或执行刚体对齐。")
    lines.extend(
        [
            "",
            "## 精确残基与原子映射",
            "",
            "| 稳定键 | 链 | 残基 | resid | 全部 atom index | 重原子 index |",
            "|---|---|---|---:|---|---|",
        ]
    )
    selected = metadata.get("selected_residues", ())
    if isinstance(selected, Sequence):
        for item in selected:
            if not isinstance(item, Mapping):
                continue
            lines.append(
                f"| {item.get('key', '')} | {item.get('chain_label', '')} | "
                f"{item.get('resname', '')} | {item.get('resid', '')} | "
                f"{item.get('atom_indices', [])} | {item.get('heavy_atom_indices', [])} |"
            )
    lines.extend(["", "## 方法定义", ""])
    if not requested_metrics:
        lines.append("- 未请求局部动力学指标；本次仅发布所选氨基酸之间的相互作用结果。")
    else:
        if "rmsd" in requested_metrics:
            lines.append("- 重原子 RMSD：对齐后，各重原子相对参考构象的均方根距离。")
        if "com_displacement" in requested_metrics:
            lines.append("- 质心位移：对齐后，重原子质量加权质心相对参考质心的欧氏距离；质量缺失时使用几何中心。")
        if "rmsf" in requested_metrics:
            lines.append("- RMSF：逐重原子相对其时间平均位置的波动；残基汇总为逐原子 RMSF 的均方根。")
        if {"rmsd", "rmsf", "com_displacement"} & set(requested_metrics):
            lines.append("- 距离规范单位为 nm；所有 Å 数值由同一 nm 数值严格乘以 10 得到。")
        if "dihedrals" in requested_metrics:
            lines.extend(
                [
                    "- 二面角原始值在 [-180°, 180°)；unwrap 只帮助连续观察，不能解释为无限旋转次数。",
                    "- 周期角汇总使用正弦/余弦分量的圆统计；禁止对原始周期角做普通线性平均。",
                    "",
                    "## 圆统计角度汇总",
                    "",
                    "| 残基 | 角 | 有限帧 | 圆均值 (°) | 平均合向量长度 |",
                    "|---|---|---:|---:|---:|",
                ]
            )
            if circular_summaries:
                for item in circular_summaries:
                    mean_value = item.get("circular_mean_deg")
                    mean_text = (
                        "未定义"
                        if mean_value is None
                        else f"{float(mean_value):.6g}"
                    )
                    lines.append(
                        f"| {item.get('residue_key', '')} | {item.get('angle', '')} | "
                        f"{item.get('finite_frame_count', 0)} | "
                        f"{mean_text} | "
                        f"{float(item.get('mean_resultant_length', 0.0)):.6g} |"
                    )
            else:
                lines.append("| — | 无可用二面角 | 0 | — | — |")
    lines.extend(
        [
            "",
            "## 输出索引",
            "",
            f"- 选择与方法清单：[{_MANIFEST_NAME}]({_MANIFEST_NAME})",
        ]
    )
    if timeseries_csv is not None:
        relative = _relative_link(timeseries_csv, output_dir)
        lines.append(f"- 时间序列 CSV：[{relative}]({relative})")
    if rmsf_csv is not None:
        relative = _relative_link(rmsf_csv, output_dir)
        lines.append(f"- RMSF CSV：[{relative}]({relative})")
    for path in sorted(plot_paths, key=lambda item: item.as_posix()):
        relative = _relative_link(path, output_dir)
        lines.append(f"- 图：[{relative}]({relative})")
    interaction_record = dict(interactions or {})
    lines.extend(["", "## 所选氨基酸之间的相互作用", ""])
    if not bool(interaction_record.get("requested", False)):
        lines.append("- 本次未勾选配对分析；没有计算或列出残基间距离、接触和氢键输出。")
    else:
        lines.extend(
            [
                f"- 状态：`{interaction_record.get('status', 'unknown')}`",
                f"- 配对数：{interaction_record.get('pair_count', 0)}",
                "- 范围：仅使用本次明确选择的稳定残基键，不自动加入其他蛋白残基、配体、水或离子。",
            ]
        )
        interaction_manifest = str(interaction_record.get("manifest", "")).strip()
        interaction_report = str(interaction_record.get("report", "")).strip()
        if interaction_manifest:
            lines.append(
                f"- 相互作用清单：[{interaction_manifest}]({interaction_manifest})"
            )
        if interaction_report:
            lines.append(f"- 相互作用报告：[{interaction_report}]({interaction_report})")
    lines.extend(["", "## 警告", ""])
    if warnings:
        lines.extend(f"- {warning}" for warning in warnings)
    else:
        lines.append("- 无。")
    lines.extend(
        [
            "",
            "## 解释边界",
            "",
            "> 局部残基运动是描述性结构证据，不能单独证明功能、稳定性或结合强度；"
            "需要重复模拟、误差估计和独立物理/实验指标共同支持。",
            "",
        ]
    )
    return "\n".join(lines)


def _initial_manifest(
    result: ResidueDynamicsResult,
    *,
    signature: str,
    signature_payload: Mapping[str, object],
    input_fingerprints: Mapping[str, Mapping[str, object]],
    circular_summaries: Sequence[Mapping[str, object]],
    status: str,
) -> dict[str, object]:
    metadata = result.metadata
    requested_metrics = _requested_metrics(result)
    return {
        "schema_version": _OUTPUT_SCHEMA_VERSION,
        "analysis_revision": RESIDUE_DYNAMICS_REVISION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "signature": signature,
        "signature_payload": dict(signature_payload),
        "requested_metrics": list(requested_metrics),
        "successful_metrics": list(requested_metrics),
        "inputs": {name: dict(record) for name, record in input_fingerprints.items()},
        "selected_keys": list(metadata.get("selected_keys", ())),
        "selected_residues": list(metadata.get("selected_residues", ())),
        "reference_request": dict(metadata.get("reference_request", {})),
        "resolved_reference": dict(metadata.get("resolved_reference", {})),
        "fit_group": dict(metadata.get("fit_group", {})),
        "frame_count": int(metadata.get("frame_count", 0)),
        "trajectory_frame_count": int(
            metadata.get("trajectory_frame_count", metadata.get("frame_count", 0))
        ),
        "selected_frame_indices": list(metadata.get("selected_frame_indices", ())),
        "start_ns": float(metadata.get("start_ns", 0.0)),
        "end_ns": metadata.get("end_ns"),
        "max_analysis_frames": int(metadata.get("max_analysis_frames", 0)),
        "methods": {
            "canonical_distance_unit": "nm",
            "angstrom_conversion": "angstrom = nm * 10",
            "alignment": result.alignment_group,
            "every_stored_frame": bool(metadata.get("every_stored_frame", False)),
            "angle_summary": "circular_sine_cosine_components",
            "raw_angle_range": "[-180, 180)",
        },
        "dihedral_availability": list(metadata.get("dihedral_availability", ())),
        "circular_angle_summaries": list(circular_summaries),
        "warnings": list(result.warnings),
        "result_metadata": dict(metadata),
        "outputs": [],
        "output_fingerprints": [],
        "plot_paths": [],
        "failed_plot_paths": [],
    }


def write_residue_dynamics_outputs(
    result: ResidueDynamicsResult,
    output_dir: Path,
) -> dict[str, object]:
    """Write canonical CSV, an auditable manifest and the Chinese report."""

    output_dir = Path(output_dir)
    metrics = _requested_metrics(result)
    requested = set(metrics)
    data_dir = output_dir / "data"
    timeseries_csv = (
        data_dir / "selected_residue_timeseries.csv"
        if requested & {"rmsd", "com_displacement", "dihedrals"}
        else None
    )
    rmsf_csv = (
        data_dir / "selected_residue_rmsf.csv"
        if "rmsf" in requested
        else None
    )
    report = output_dir / _REPORT_NAME
    manifest_path = output_dir / _MANIFEST_NAME
    timeseries_rows = _normalised_timeseries_rows(result)
    rmsf_rows = _normalised_rmsf_rows(result)
    if timeseries_csv is None:
        (data_dir / "selected_residue_timeseries.csv").unlink(missing_ok=True)
    if rmsf_csv is None:
        (data_dir / "selected_residue_rmsf.csv").unlink(missing_ok=True)
    if timeseries_csv is not None:
        _write_csv_atomic(
            timeseries_csv, _timeseries_columns(metrics), timeseries_rows
        )
    if rmsf_csv is not None:
        _write_csv_atomic(rmsf_csv, _rmsf_columns(metrics), rmsf_rows)
    inputs = _input_fingerprints_from_metadata(result.metadata)
    signature, signature_payload = build_residue_dynamics_signature(
        result, input_fingerprints=inputs
    )
    circular_summaries = (
        _circular_angle_summaries(timeseries_rows)
        if "dihedrals" in requested
        else []
    )
    status = "numeric_complete_pending_plots"
    _atomic_text(
        report,
        _render_report(
            result,
            output_dir,
            timeseries_csv=timeseries_csv,
            rmsf_csv=rmsf_csv,
            plot_paths=(),
            input_fingerprints=inputs,
            warnings=result.warnings,
            circular_summaries=circular_summaries,
            status=status,
        ),
    )
    manifest = _initial_manifest(
        result,
        signature=signature,
        signature_payload=signature_payload,
        input_fingerprints=inputs,
        circular_summaries=circular_summaries,
        status=status,
    )
    initial_paths = tuple(
        path for path in (timeseries_csv, rmsf_csv, report) if path is not None
    )
    manifest["outputs"] = [_relative_link(path, output_dir) for path in initial_paths]
    manifest["output_fingerprints"] = _output_records(output_dir, initial_paths)
    _atomic_json(manifest_path, manifest)
    return {
        "status": status,
        "signature": signature,
        "manifest": str(manifest_path),
        "report": str(report),
        "timeseries_csv": (
            str(timeseries_csv) if timeseries_csv is not None else None
        ),
        "rmsf_csv": str(rmsf_csv) if rmsf_csv is not None else None,
        "plot_paths": [],
        "warnings": list(result.warnings),
        "cache_reused": False,
        "incremental_reused_keys": [],
    }


def _output_records(root: Path, paths: Sequence[Path]) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for path, raw_record in zip(paths, output_fingerprints(paths)):
        record = dict(raw_record)
        record["path"] = _relative_link(path, root)
        records.append(record)
    return records


def _same_output_record(
    recorded: Mapping[str, object], current: Mapping[str, object]
) -> bool:
    return all(
        recorded.get(key) == current.get(key)
        for key in ("path", "size", "sha256", "strategy", "missing")
    )


def _load_manifest(path: Path) -> dict[str, object] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    return payload if isinstance(payload, dict) else None


def load_valid_residue_dynamics_cache(
    output_dir: Path,
    signature: str,
    *,
    _allow_combined_partial: bool = False,
) -> dict[str, object] | None:
    """Return a complete cache only after validating every output fingerprint.

    The private partial allowance lets the orchestrator recover a scientifically
    complete per-residue layer after only the optional interaction plots failed.
    Public callers retain the historical rule that a partial main run is not a
    complete cache hit.
    """

    output_dir = Path(output_dir).resolve()
    manifest_path = output_dir / _MANIFEST_NAME
    manifest = _load_manifest(manifest_path)
    if manifest is None:
        return None
    if (
        manifest.get("schema_version") != _OUTPUT_SCHEMA_VERSION
        or manifest.get("analysis_revision") != RESIDUE_DYNAMICS_REVISION
        or str(manifest.get("signature", "")) != str(signature)
    ):
        return None
    per_residue_status = manifest.get(
        "per_residue_status", manifest.get("status")
    )
    if per_residue_status != _COMPLETE_STATUS:
        return None
    if not _allow_combined_partial and manifest.get("status") != _COMPLETE_STATUS:
        return None
    raw_outputs = manifest.get("per_residue_outputs", manifest.get("outputs"))
    recorded = manifest.get(
        "per_residue_output_fingerprints", manifest.get("output_fingerprints")
    )
    if not isinstance(raw_outputs, list) or not isinstance(recorded, list):
        return None
    if not raw_outputs or len(raw_outputs) != len(recorded):
        return None
    paths: list[Path] = []
    for raw in raw_outputs:
        if not isinstance(raw, str) or not raw.strip():
            return None
        candidate = (output_dir / raw).resolve()
        try:
            candidate.relative_to(output_dir)
        except ValueError:
            return None
        paths.append(candidate)
    current = _output_records(output_dir, paths)
    if len(current) != len(recorded):
        return None
    if any(
        not isinstance(old, Mapping)
        or not _same_output_record(old, new)
        or new.get("missing")
        or int(new.get("size", 0)) <= 0
        for old, new in zip(recorded, current)
    ):
        return None
    by_name = {Path(str(value)).name: path for value, path in zip(raw_outputs, paths)}
    timeseries_path = by_name.get("selected_residue_timeseries.csv")
    rmsf_path = by_name.get("selected_residue_rmsf.csv")
    return {
        "status": _COMPLETE_STATUS,
        "signature": str(signature),
        "manifest": str(manifest_path),
        "report": str(by_name.get(_REPORT_NAME, output_dir / _REPORT_NAME)),
        "timeseries_csv": (
            str(timeseries_path) if timeseries_path is not None else None
        ),
        "rmsf_csv": str(rmsf_path) if rmsf_path is not None else None,
        "plot_paths": [
            str(path)
            for path in paths
            if "plots" in path.relative_to(output_dir).parts
        ],
        "warnings": list(
            manifest.get("per_residue_warnings", manifest.get("warnings", ()))
        ),
        "cache_reused": True,
        "incremental_reused_keys": [],
        "_manifest_payload": manifest,
    }


def _parse_csv_value(column: str, value: str) -> object:
    if column in {"residue_key", "chain_label", "resname", "atom_name", "row_type"}:
        return value
    if value == "":
        return None
    if column in {"frame_index", "frame_number", "resid", "atom_index"}:
        try:
            return int(value)
        except ValueError:
            return value
    try:
        return float(value)
    except ValueError:
        return value


def _read_csv_rows(path: Path) -> tuple[dict[str, object], ...]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return tuple(
            {
                str(column): _parse_csv_value(str(column), value or "")
                for column, value in row.items()
                if column is not None
            }
            for row in reader
        )


def _cached_result(cache: Mapping[str, object]) -> ResidueDynamicsResult:
    manifest = cache.get("_manifest_payload")
    if not isinstance(manifest, Mapping):
        raise ValidationError("重点残基缓存缺少可追溯清单。")
    metadata = manifest.get("result_metadata")
    resolved = manifest.get("resolved_reference")
    if not isinstance(metadata, Mapping) or not isinstance(resolved, Mapping):
        raise ValidationError("重点残基缓存缺少数值结果元数据。")
    try:
        reference = ResolvedReference(
            frame_index=int(resolved["frame_index"]),
            frame_number=int(resolved["frame_number"]),
            time_ps=float(resolved["time_ps"]),
            requested_mode=str(resolved["requested_mode"]),
            requested_value=(
                None
                if resolved.get("requested_value") is None
                else float(resolved["requested_value"])
            ),
            mapping_error_ps=float(resolved["mapping_error_ps"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValidationError("重点残基缓存参考构象记录无效。") from exc
    timeseries_value = cache.get("timeseries_csv")
    rmsf_value = cache.get("rmsf_csv")
    return ResidueDynamicsResult(
        reference=reference,
        alignment_group=str(manifest.get("fit_group", {}).get("name", ""))
        if isinstance(manifest.get("fit_group"), Mapping)
        else "",
        timeseries_rows=(
            _read_csv_rows(Path(str(timeseries_value)))
            if timeseries_value
            else ()
        ),
        rmsf_rows=(
            _read_csv_rows(Path(str(rmsf_value))) if rmsf_value else ()
        ),
        warnings=tuple(
            str(value)
            for value in manifest.get(
                "per_residue_warnings", manifest.get("warnings", ())
            )
        ),
        metadata=dict(metadata),
    )


def _ordered_rows(
    rows: Sequence[dict[str, object]], selected_keys: Sequence[str], *, rmsf: bool
) -> tuple[dict[str, object], ...]:
    order = {str(key): index for index, key in enumerate(selected_keys)}
    if rmsf:
        return tuple(
            sorted(
                rows,
                key=lambda row: (
                    order.get(str(row.get("residue_key")), len(order)),
                    1 if row.get("row_type") == "residue_summary" else 0,
                    int(row.get("atom_index") or -1),
                ),
            )
        )
    return tuple(
        sorted(
            rows,
            key=lambda row: (
                order.get(str(row.get("residue_key")), len(order)),
                int(row.get("frame_index") or 0),
            ),
        )
    )


def _merge_results(
    request: ResidueDynamicsRequest,
    previous: ResidueDynamicsResult | None,
    fresh: ResidueDynamicsResult | None,
) -> ResidueDynamicsResult:
    selected_keys = tuple(str(key) for key in request.selected_keys)
    allowed = set(selected_keys)
    sources = tuple(item for item in (previous, fresh) if item is not None)
    if not sources:
        raise ValidationError("重点残基增量分析没有可合并的数值结果。")
    reference = sources[-1].reference
    alignment = sources[-1].alignment_group
    for source in sources[:-1]:
        if source.reference != reference or source.alignment_group != alignment:
            raise ValidationError("增量缓存的参考构象或对齐组与当前计算不一致。")
    timeseries: dict[tuple[str, object], dict[str, object]] = {}
    rmsf: dict[tuple[str, object, object], dict[str, object]] = {}
    selected_metadata: dict[str, dict[str, object]] = {}
    availability: dict[str, dict[str, object]] = {}
    warnings: list[str] = []
    for source in sources:
        raw_source_keys = source.metadata.get("selected_keys", ())
        source_keys = {
            str(key) for key in raw_source_keys
        } if isinstance(raw_source_keys, Sequence) else set()
        removed_source_keys = source_keys - allowed
        for warning in source.warnings:
            if any(
                warning.startswith(f"{key} ")
                or warning.startswith(f"{key}（")
                for key in removed_source_keys
            ):
                continue
            if warning not in warnings:
                warnings.append(warning)
        for row in source.timeseries_rows:
            key = str(row.get("residue_key"))
            if key in allowed:
                timeseries[(key, row.get("frame_index"))] = dict(row)
        for row in source.rmsf_rows:
            key = str(row.get("residue_key"))
            if key in allowed:
                rmsf[(key, row.get("row_type"), row.get("atom_index"))] = dict(row)
        raw_selected = source.metadata.get("selected_residues", ())
        if isinstance(raw_selected, Sequence):
            for item in raw_selected:
                if isinstance(item, Mapping) and str(item.get("key")) in allowed:
                    selected_metadata[str(item.get("key"))] = dict(item)
        raw_availability = source.metadata.get("dihedral_availability", ())
        if isinstance(raw_availability, Sequence):
            for item in raw_availability:
                if isinstance(item, Mapping) and str(item.get("residue_key")) in allowed:
                    availability[str(item.get("residue_key"))] = dict(item)
    metadata = dict(sources[-1].metadata)
    metadata.update(
        {
            "topology": str(request.topology),
            "trajectory": str(request.trajectory),
            "output_dir": str(request.output_dir),
            "selected_keys": list(selected_keys),
            "selected_residues": [selected_metadata[key] for key in selected_keys if key in selected_metadata],
            "dihedral_availability": [availability[key] for key in selected_keys if key in availability],
            "requested_metrics": list(request.metrics),
            "start_ns": request.start_ns,
            "end_ns": request.end_ns,
            "max_analysis_frames": request.max_analysis_frames,
            "reference_request": {
                "mode": request.reference.mode,
                "value": request.reference.value,
            },
        }
    )
    return ResidueDynamicsResult(
        reference=reference,
        alignment_group=alignment,
        timeseries_rows=_ordered_rows(list(timeseries.values()), selected_keys, rmsf=False),
        rmsf_rows=_ordered_rows(list(rmsf.values()), selected_keys, rmsf=True),
        warnings=tuple(warnings),
        metadata=metadata,
    )


def _plot_files_for_selection(output_dir: Path, selected_keys: Sequence[str]) -> list[Path]:
    plots = output_dir / "plots"
    paths = list((plots / "combined").glob("*")) if (plots / "combined").is_dir() else []
    for key in selected_keys:
        safe = "_".join(filter(None, __import__("re").split(r"[^A-Za-z0-9._-]+", str(key)))).strip("._-") or "residue"
        directory = plots / "by_residue" / safe
        if directory.is_dir():
            paths.extend(directory.glob("*"))
    return sorted(
        {path.resolve() for path in paths if path.is_file()},
        key=lambda item: item.as_posix(),
    )


def _interaction_only_result(
    request: ResidueDynamicsRequest,
) -> ResidueDynamicsResult:
    """Build traceable selection metadata without opening trajectory coordinates."""

    by_key = {entry.key: entry for entry in request.catalog.entries}
    selected: list[ResidueCatalogEntry] = []
    for key in request.selected_keys:
        entry = by_key.get(str(key))
        if entry is None:
            raise ValidationError(f"重点残基目录中不存在稳定键：{key}")
        selected.append(entry)
    reference = ResolvedReference(
        frame_index=-1,
        frame_number=0,
        time_ps=0.0,
        requested_mode=request.reference.mode,
        requested_value=request.reference.value,
        mapping_error_ps=0.0,
    )
    metadata: dict[str, object] = {
        "topology": str(request.topology),
        "trajectory": str(request.trajectory),
        "output_dir": str(request.output_dir),
        "topology_atom_count": request.catalog.topology_atom_count,
        "frame_count": 0,
        "trajectory_frame_count": 0,
        "requested_metrics": [],
        "selected_frame_indices": [],
        "start_ns": request.start_ns,
        "end_ns": request.end_ns,
        "max_analysis_frames": request.max_analysis_frames,
        "selected_keys": [entry.key for entry in selected],
        "selected_residues": [
            {
                "key": entry.key,
                "chain_label": entry.chain_label,
                "resname": entry.resname,
                "resid": entry.resid,
                "atom_indices": list(entry.atom_indices),
                "heavy_atom_indices": list(entry.heavy_atom_indices),
            }
            for entry in selected
        ],
        "reference_request": {
            "mode": request.reference.mode,
            "value": request.reference.value,
        },
        "resolved_reference": {
            "frame_index": reference.frame_index,
            "frame_number": reference.frame_number,
            "time_ps": reference.time_ps,
            "requested_mode": reference.requested_mode,
            "requested_value": reference.requested_value,
            "mapping_error_ps": reference.mapping_error_ps,
            "not_used": True,
        },
        "alignment_group": "not_requested",
        "alignment_atom_count": 0,
        "alignment_atom_indices": [],
        "fit_group": {"name": "not_requested", "atom_indices": []},
        "dihedral_availability": [],
        "coordinate_input_unit": "not_scanned",
        "time_input_unit": "ps",
        "canonical_distance_unit": "nm",
        "angstrom_per_nm": 10.0,
        "every_stored_frame": False,
        "streaming_passes": 0,
    }
    return ResidueDynamicsResult(
        reference=reference,
        alignment_group="not_requested",
        timeseries_rows=(),
        rmsf_rows=(),
        warnings=(),
        metadata=metadata,
    )


def _interaction_output_paths(
    output_dir: Path, interaction_summary: Mapping[str, object]
) -> list[Path]:
    """Resolve only declared nested outputs, rejecting paths outside staging."""

    interaction_root = (output_dir / "interactions").resolve()
    candidates: list[Path] = []
    manifest_value = interaction_summary.get("manifest")
    if manifest_value:
        candidates.append(Path(str(manifest_value)))
    for value in interaction_summary.get("outputs", ()):
        path = Path(str(value))
        candidates.append(path if path.is_absolute() else interaction_root / path)
    resolved: list[Path] = []
    for candidate in candidates:
        path = candidate.resolve()
        try:
            path.relative_to(interaction_root)
        except ValueError as exc:
            raise ValidationError("相互作用输出路径越过本次分析目录。") from exc
        if path.is_file():
            resolved.append(path)
    return sorted(
        set(resolved), key=lambda item: _relative_link(item, output_dir)
    )


def _finalize_output_manifest(
    result: ResidueDynamicsResult,
    output_dir: Path,
    summary: dict[str, object],
    *,
    status: str,
    per_residue_status: str,
    plot_paths: Sequence[Path],
    warnings: Sequence[str],
    per_residue_request_payload: Mapping[str, object] | None,
    per_residue_base_payload: Mapping[str, object] | None,
    combined_request_payload: Mapping[str, object] | None,
    incremental_reused_keys: Sequence[str],
    interactions: Mapping[str, object],
    interaction_paths: Sequence[Path] = (),
    failed_plot_paths: Sequence[str] = (),
) -> dict[str, object]:
    manifest_path = Path(str(summary["manifest"]))
    manifest = _load_manifest(manifest_path)
    if manifest is None:
        raise ValidationError("重点残基输出清单在完成前损坏。")
    inputs = manifest.get("inputs", {})
    if not isinstance(inputs, Mapping):
        inputs = {}
    circular = manifest.get("circular_angle_summaries", ())
    if not isinstance(circular, Sequence):
        circular = ()
    timeseries_value = summary.get("timeseries_csv")
    rmsf_value = summary.get("rmsf_csv")
    timeseries_csv = (
        Path(str(timeseries_value)) if timeseries_value else None
    )
    rmsf_csv = Path(str(rmsf_value)) if rmsf_value else None
    report = Path(str(summary["report"]))
    _atomic_text(
        report,
        _render_report(
            result,
            output_dir,
            timeseries_csv=timeseries_csv,
            rmsf_csv=rmsf_csv,
            plot_paths=plot_paths,
            input_fingerprints={
                str(name): dict(record)
                for name, record in inputs.items()
                if isinstance(record, Mapping)
            },
            warnings=warnings,
            circular_summaries=[item for item in circular if isinstance(item, Mapping)],
            status=status,
            interactions=interactions,
        ),
    )
    per_residue_outputs = [
        path
        for path in (timeseries_csv, rmsf_csv, report, *plot_paths)
        if path is not None
    ]
    unique_per_residue_outputs = sorted(
        {path.resolve() for path in per_residue_outputs if path.is_file()},
        key=lambda item: _relative_link(item, output_dir),
    )
    unique_outputs = sorted(
        {
            *unique_per_residue_outputs,
            *(path.resolve() for path in interaction_paths if path.is_file()),
        },
        key=lambda item: _relative_link(item, output_dir),
    )
    relative_failed: list[str] = []
    for raw in failed_plot_paths:
        path = Path(str(raw))
        try:
            relative_failed.append(
                path.resolve().relative_to(output_dir.resolve()).as_posix()
            )
        except ValueError:
            relative_failed.append(str(path))
    relative_failed = list(dict.fromkeys(relative_failed))
    manifest.update(
        {
            "status": status,
            "warnings": list(warnings),
            "per_residue_status": per_residue_status,
            "per_residue_warnings": list(result.warnings),
            "outputs": [_relative_link(path, output_dir) for path in unique_outputs],
            "output_fingerprints": _output_records(output_dir, unique_outputs),
            "per_residue_outputs": [
                _relative_link(path, output_dir)
                for path in unique_per_residue_outputs
            ],
            "per_residue_output_fingerprints": _output_records(
                output_dir, unique_per_residue_outputs
            ),
            "incremental_reused_keys": list(incremental_reused_keys),
            "interactions": dict(interactions),
            "requested_metrics": list(_requested_metrics(result)),
            "successful_metrics": list(_requested_metrics(result)),
            "plot_paths": [
                _relative_link(path, output_dir)
                for path in plot_paths
                if path.is_file()
            ],
            "failed_plot_paths": relative_failed,
        }
    )
    if per_residue_request_payload is not None:
        manifest["per_residue_request_payload"] = dict(
            per_residue_request_payload
        )
        # Preserve 0.5.99 readers and tests while the canonical field is now
        # explicitly scoped to the per-residue calculation.
        manifest["request_payload"] = dict(per_residue_request_payload)
    if per_residue_base_payload is not None:
        manifest["per_residue_base_payload"] = dict(per_residue_base_payload)
        manifest["request_base_payload"] = dict(per_residue_base_payload)
    if combined_request_payload is not None:
        manifest["combined_request_payload"] = dict(combined_request_payload)
    _atomic_json(manifest_path, manifest)
    summary.update(
        {
            "status": status,
            "plot_paths": [str(path) for path in plot_paths],
            "warnings": list(warnings),
            "incremental_reused_keys": list(incremental_reused_keys),
            "interactions": dict(interactions),
            "failed_plot_paths": relative_failed,
        }
    )
    return summary


def _replace_with_permission_retry(source: Path, destination: Path) -> None:
    """Replace one path, tolerating bounded transient filesystem locks.

    Windows can briefly deny a directory rename while an antivirus scanner or
    indexer has just-created output open.  Retrying only ``PermissionError``
    keeps genuine path and I/O failures immediate while bounding the extra
    wait for a persistent lock.
    """

    for attempt in range(len(_PROMOTION_RETRY_DELAYS) + 1):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt >= len(_PROMOTION_RETRY_DELAYS):
                raise
            time.sleep(_PROMOTION_RETRY_DELAYS[attempt])


def _promote_directory(staging: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup = destination.parent / f".{destination.name}.backup-{uuid4().hex}"
    had_destination = destination.exists()
    try:
        if had_destination:
            _replace_with_permission_retry(destination, backup)
        _replace_with_permission_retry(staging, destination)
    except Exception:
        if destination.exists() and not had_destination:
            shutil.rmtree(destination, ignore_errors=True)
        if backup.exists() and not destination.exists():
            _replace_with_permission_retry(backup, destination)
        raise
    else:
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)


def _relocated_summary(summary: Mapping[str, object], old: Path, new: Path) -> dict[str, object]:
    result = dict(summary)
    for key in ("manifest", "report", "timeseries_csv", "rmsf_csv"):
        value = result.get(key)
        if value:
            path = Path(str(value))
            try:
                relative = path.resolve().relative_to(old.resolve())
            except ValueError:
                continue
            result[key] = str(new / relative)
    relocated_plots: list[str] = []
    for value in result.get("plot_paths", []):
        path = Path(str(value))
        try:
            relative = path.resolve().relative_to(old.resolve())
        except ValueError:
            relocated_plots.append(str(path))
        else:
            relocated_plots.append(str(new / relative))
    result["plot_paths"] = relocated_plots
    return result


def run_residue_dynamics(
    request: ResidueDynamicsRequest,
    *,
    progress: ProgressCallback | None = None,
    cancelled: CancelledCallback | None = None,
) -> dict[str, object]:
    """Run, incrementally reuse, plot and atomically publish residue dynamics."""

    _check_cancelled(cancelled)
    for label, path in (("TPR", request.topology), ("完整轨迹", request.trajectory)):
        if not Path(path).is_file() or Path(path).stat().st_size <= 0:
            raise ValidationError(f"{label} 文件不存在或为空：{path}")
    output_dir = Path(request.output_dir)
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    per_residue_request_payload = _request_payload(
        request, include_selection=True
    )
    per_residue_base_payload = _request_payload(
        request, include_selection=False
    )
    combined_request_payload = _combined_request_payload(
        request, per_residue_request_payload
    )
    existing_manifest = _load_manifest(output_dir / _MANIFEST_NAME)
    previous_cache: dict[str, object] | None = None
    if existing_manifest is not None:
        existing_signature = str(existing_manifest.get("signature", ""))
        validated = load_valid_residue_dynamics_cache(
            output_dir,
            existing_signature,
            _allow_combined_partial=True,
        )
        if validated is not None:
            recorded_request = existing_manifest.get(
                "per_residue_request_payload",
                existing_manifest.get("request_payload"),
            )
            recorded_base = existing_manifest.get(
                "per_residue_base_payload",
                existing_manifest.get("request_base_payload"),
            )
            combined_matches = (
                recorded_request == per_residue_request_payload
                and existing_manifest.get("combined_request_payload")
                == combined_request_payload
                and existing_manifest.get("status") == _COMPLETE_STATUS
            )
            interaction_record = existing_manifest.get("interactions")
            if not isinstance(interaction_record, Mapping):
                interaction_record = {}
            full_cache_valid = False
            cached_interactions: dict[str, object] = dict(interaction_record)
            if combined_matches and not request.analyze_interactions:
                full_cache_valid = interaction_record == {
                    "requested": False,
                    "status": "not_requested",
                }
            elif combined_matches and request.analyze_interactions:
                interaction_request = _interaction_request(request)
                interaction_signature, _ = build_residue_interaction_signature(
                    interaction_request
                )
                nested = load_valid_residue_interaction_cache(
                    output_dir / "interactions", interaction_signature
                )
                full_cache_valid = (
                    nested is not None
                    and interaction_record.get("requested") is True
                    and interaction_record.get("status") == _COMPLETE_STATUS
                    and interaction_record.get("signature")
                    == interaction_signature
                )
                if nested is not None:
                    cached_interactions["cache_reused"] = True
            if full_cache_valid:
                validated.pop("_manifest_payload", None)
                validated.update(
                    {
                        "status": str(existing_manifest.get("status")),
                        "warnings": list(existing_manifest.get("warnings", ())),
                        "interactions": cached_interactions,
                        "cache_reused": True,
                    }
                )
                return validated
            if recorded_base == per_residue_base_payload:
                previous_cache = validated

    _emit_progress(progress, "正在准备重点残基数值输出…", 0, 6)
    staging = Path(
        tempfile.mkdtemp(
            prefix=".sr-", dir=str(output_dir.parent)
        )
    )
    try:
        previous_result: ResidueDynamicsResult | None = None
        previous_keys: tuple[str, ...] = ()
        if previous_cache is not None and request.metrics:
            shutil.copytree(output_dir, staging, dirs_exist_ok=True)
            previous_result = _cached_result(previous_cache)
            previous_keys = tuple(
                str(key) for key in previous_result.metadata.get("selected_keys", ())
            )
        requested_keys = tuple(str(key) for key in request.selected_keys)
        if not request.analyze_interactions:
            shutil.rmtree(staging / "interactions", ignore_errors=True)
        reused_keys = tuple(key for key in requested_keys if key in set(previous_keys))
        missing_keys = tuple(key for key in requested_keys if key not in set(previous_keys))

        fresh_result: ResidueDynamicsResult | None = None
        if not request.metrics:
            # Interaction-only requests deliberately avoid opening MDAnalysis,
            # coordinate fitting, local metric CSVs and local metric plots.
            shutil.rmtree(staging / "data", ignore_errors=True)
            shutil.rmtree(staging / "plots", ignore_errors=True)
            reused_keys = ()
            result = _interaction_only_result(request)
        elif missing_keys or previous_result is None:
            analyze_keys = missing_keys if previous_result is not None else requested_keys
            analysis_request = replace(
                request,
                selected_keys=analyze_keys,
                output_dir=staging,
            )
            fresh_result = analyze_selected_residues(
                analysis_request, progress=progress, cancelled=cancelled
            )
        if request.metrics:
            _check_cancelled(cancelled)
            try:
                result = _merge_results(request, previous_result, fresh_result)
            except ValidationError:
                if previous_result is None or fresh_result is None:
                    raise
                # A deterministic alignment/reference mismatch makes partial reuse
                # scientifically unsafe.  Recompute the full request rather than
                # merging coordinates produced against different frames/groups.
                reused_keys = ()
                result = analyze_selected_residues(
                    replace(request, output_dir=staging),
                    progress=progress,
                    cancelled=cancelled,
                )
        _emit_progress(progress, "正在写入 nm/Å 数值表…", 3, 6)
        summary = write_residue_dynamics_outputs(result, staging)
        _check_cancelled(cancelled)

        plot_warnings: list[str] = list(result.warnings)
        failed_plot_paths: list[str] = []
        per_residue_status = _COMPLETE_STATUS
        if request.metrics:
            try:
                from analysis.residue_dynamics_plotting import plot_residue_dynamics

                keys_for_per_residue = missing_keys if previous_result is not None and missing_keys else requested_keys
                plot_residue_dynamics(
                    result,
                    staging / "plots",
                    residue_keys=keys_for_per_residue,
                    include_combined=True,
                    cancelled=cancelled,
                    warnings=plot_warnings,
                    failed_plot_paths=failed_plot_paths,
                )
                if failed_plot_paths:
                    per_residue_status = _PARTIAL_PLOT_STATUS
            except WorkflowCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - preserve verified CSV on plot errors
                per_residue_status = _PARTIAL_PLOT_STATUS
                plot_warnings.append(f"图表生成失败或不完整：{exc}")
        _check_cancelled(cancelled)
        plot_paths = (
            _plot_files_for_selection(staging, requested_keys)
            if request.metrics
            else []
        )

        interaction_paths: list[Path] = []
        interaction_record: dict[str, object]
        combined_status = per_residue_status
        all_warnings = list(plot_warnings)
        if request.analyze_interactions:
            interaction_request = _interaction_request(request)

            def interaction_progress(message: str, current: int, total: int) -> None:
                ratio = 0.0 if total <= 0 else max(0.0, min(1.0, current / total))
                _emit_progress(
                    progress,
                    f"所选残基相互作用：{message}",
                    70 + int(round(ratio * 20)),
                    100,
                )

            interaction_summary = run_selected_residue_interactions(
                interaction_request,
                staging / "interactions",
                progress=interaction_progress,
                cancelled=cancelled,
            )
            _check_cancelled(cancelled)
            interaction_status = str(interaction_summary.get("status", ""))
            interaction_record = {
                "requested": True,
                "status": interaction_status,
                "signature": str(interaction_summary.get("signature", "")),
                "manifest": "interactions/interaction_manifest.json",
                "report": "interactions/SELECTED_RESIDUE_INTERACTION_REPORT.md",
                "pair_count": int(interaction_summary.get("pair_count", 0)),
                "outputs": list(interaction_summary.get("outputs", ())),
            }
            interaction_paths = _interaction_output_paths(
                staging, interaction_summary
            )
            for warning in interaction_summary.get("warnings", ()):
                warning_text = str(warning)
                if warning_text not in all_warnings:
                    all_warnings.append(warning_text)
            if interaction_status != _COMPLETE_STATUS:
                combined_status = _PARTIAL_PLOT_STATUS
        else:
            interaction_record = {
                "requested": False,
                "status": "not_requested",
            }
        _finalize_output_manifest(
            result,
            staging,
            summary,
            status=combined_status,
            per_residue_status=per_residue_status,
            plot_paths=plot_paths,
            warnings=all_warnings,
            per_residue_request_payload=per_residue_request_payload,
            per_residue_base_payload=per_residue_base_payload,
            combined_request_payload=combined_request_payload,
            incremental_reused_keys=reused_keys,
            interactions=interaction_record,
            interaction_paths=interaction_paths,
            failed_plot_paths=failed_plot_paths,
        )
        if request.analyze_interactions:
            _emit_progress(progress, "正在原子提升重点残基分析结果…", 95, 100)
        else:
            _emit_progress(progress, "正在原子提升重点残基分析结果…", 5, 6)
        _check_cancelled(cancelled)
        _promote_directory(staging, output_dir)
        summary = _relocated_summary(summary, staging, output_dir)
        if request.analyze_interactions:
            relocated_interactions = dict(summary["interactions"])
            relocated_interactions["manifest"] = str(
                output_dir / "interactions" / "interaction_manifest.json"
            )
            relocated_interactions["report"] = str(
                output_dir
                / "interactions"
                / "SELECTED_RESIDUE_INTERACTION_REPORT.md"
            )
            summary["interactions"] = relocated_interactions
        summary["cache_reused"] = False
        if request.analyze_interactions:
            _emit_progress(progress, "重点残基分析输出完成", 100, 100)
        else:
            _emit_progress(progress, "重点残基分析输出完成", 6, 6)
        return summary
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


__all__ = [
    "RESIDUE_DYNAMICS_REVISION",
    "ReferenceFrameRequest",
    "ResolvedReference",
    "ResidueDynamicsRequest",
    "ResidueDynamicsResult",
    "analyze_selected_residues",
    "build_residue_dynamics_signature",
    "calculate_dihedral_degrees",
    "kabsch_transform",
    "load_valid_residue_dynamics_cache",
    "resolve_reference_frame",
    "run_residue_dynamics",
    "unwrap_degrees",
    "write_residue_dynamics_outputs",
]
