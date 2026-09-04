"""Numerical interactions between explicitly selected protein residues.

The module is deliberately independent from VMD and from the output/plotting
layer.  MDAnalysis coordinates enter in Angstrom, are measured with the full
trajectory unit cell, and are converted once to canonical nanometres.  Public
Angstrom values are always derived from the corresponding nanometre value.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
import math
from pathlib import Path
import re
from typing import Callable, Iterable, Sequence

import numpy as np

from analysis.residue_selection import (
    MAX_SELECTED_RESIDUES,
    RESNAME_ALIASES,
    ResidueCatalog,
    ResidueCatalogEntry,
)
from workflow.errors import ValidationError, WorkflowCancelled


ProgressCallback = Callable[[str, int, int], None]
CancelledCallback = Callable[[], bool]

INTERACTION_ANALYSIS_REVISION = 1
CONTACT_CUTOFF_NM = 0.45
HBOND_DA_CUTOFF_NM = 0.35
HBOND_DHA_ANGLE_DEG = 150.0
MAX_INDIVIDUAL_PAIR_PLOTS = 20

SIDECHAIN_DONORS = {
    "ARG": ("NE", "NH1", "NH2"),
    "ASN": ("ND2",),
    "CYS": ("SG",),
    "GLN": ("NE2",),
    "HIS": ("ND1", "NE2"),
    "LYS": ("NZ",),
    "SER": ("OG",),
    "THR": ("OG1",),
    "TRP": ("NE1",),
    "TYR": ("OH",),
}
SIDECHAIN_ACCEPTORS = {
    "ASN": ("OD1",),
    "ASP": ("OD1", "OD2"),
    "CYS": ("SG",),
    "GLN": ("OE1",),
    "GLU": ("OE1", "OE2"),
    "HIS": ("ND1", "NE2"),
    "MET": ("SD",),
    "SER": ("OG",),
    "THR": ("OG1",),
    "TYR": ("OH",),
}

_HYDROGEN_NAME = re.compile(r"^(?:H|[0-9]+H)", re.IGNORECASE)


@dataclass(frozen=True)
class ResidueInteractionRequest:
    """Frozen inputs for one selected-residue interaction calculation."""

    topology: Path
    trajectory: Path
    catalog: ResidueCatalog
    selected_keys: tuple[str, ...]
    contact_cutoff_nm: float = CONTACT_CUTOFF_NM
    hbond_distance_cutoff_nm: float = HBOND_DA_CUTOFF_NM
    hbond_angle_cutoff_deg: float = HBOND_DHA_ANGLE_DEG

    def __post_init__(self) -> None:
        object.__setattr__(self, "topology", Path(self.topology))
        object.__setattr__(self, "trajectory", Path(self.trajectory))
        object.__setattr__(self, "selected_keys", tuple(self.selected_keys))
        object.__setattr__(self, "contact_cutoff_nm", float(self.contact_cutoff_nm))
        object.__setattr__(
            self, "hbond_distance_cutoff_nm", float(self.hbond_distance_cutoff_nm)
        )
        object.__setattr__(
            self, "hbond_angle_cutoff_deg", float(self.hbond_angle_cutoff_deg)
        )


@dataclass(frozen=True)
class ResiduePair:
    """One stable unordered pair in catalog residue-index order."""

    key: str
    first: ResidueCatalogEntry
    second: ResidueCatalogEntry


@dataclass(frozen=True)
class ResidueInteractionResult:
    """Validated in-memory result consumed by the later output layer."""

    timeseries_rows: tuple[dict[str, object], ...]
    summary_rows: tuple[dict[str, object], ...]
    hydrogen_bond_rows: tuple[dict[str, object], ...]
    warnings: tuple[str, ...]
    metadata: dict[str, object]


@dataclass(frozen=True)
class _ResidueChemistry:
    donors: tuple[tuple[int, tuple[int, ...]], ...]
    acceptors: tuple[int, ...]


def _finite_positive(value: object) -> bool:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(numeric) and numeric > 0.0


def _validate_cutoff(value: float, label: str) -> float:
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0:
        raise ValidationError(f"{label}必须是有限的非负数。")
    return numeric


def contact_from_minimum_distance(
    minimum_nm: float, cutoff_nm: float = CONTACT_CUTOFF_NM
) -> bool:
    """Return whether a finite minimum distance meets an inclusive cutoff."""

    minimum = _validate_cutoff(minimum_nm, "最小重原子距离")
    cutoff = _validate_cutoff(cutoff_nm, "接触阈值")
    return minimum <= cutoff


def hydrogen_bond_geometry_matches(
    distance_nm: float,
    angle_deg: float,
    *,
    distance_cutoff_nm: float = HBOND_DA_CUTOFF_NM,
    angle_cutoff_deg: float = HBOND_DHA_ANGLE_DEG,
) -> bool:
    """Apply inclusive donor-acceptor distance and D-H-A angle thresholds."""

    distance = _validate_cutoff(distance_nm, "供体-受体距离")
    cutoff = _validate_cutoff(distance_cutoff_nm, "氢键距离阈值")
    angle = float(angle_deg)
    angle_cutoff = float(angle_cutoff_deg)
    if not math.isfinite(angle) or not 0.0 <= angle <= 180.0:
        raise ValidationError("供体-氢-受体角度必须在 0 到 180 度之间。")
    if not math.isfinite(angle_cutoff) or not 0.0 <= angle_cutoff <= 180.0:
        raise ValidationError("氢键角度阈值必须在 0 到 180 度之间。")
    return distance <= cutoff and angle >= angle_cutoff


def build_selected_pairs(
    catalog: ResidueCatalog, selected_keys: Sequence[str]
) -> tuple[ResiduePair, ...]:
    """Build unordered pairs from exactly the unique stable selected keys."""

    keys = tuple(selected_keys)
    if len(keys) != len(set(keys)):
        raise ValidationError("重点残基选择包含重复的稳定键。")
    if len(keys) < 2:
        raise ValidationError("残基间相互作用分析至少需要选择两个氨基酸。")
    if len(keys) > MAX_SELECTED_RESIDUES:
        raise ValidationError(
            f"残基间相互作用分析最多选择 {MAX_SELECTED_RESIDUES} 个氨基酸。"
        )

    by_key: dict[str, ResidueCatalogEntry] = {}
    for entry in catalog.entries:
        if entry.key in by_key:
            raise ValidationError(f"残基目录包含重复稳定键：{entry.key}")
        by_key[entry.key] = entry
    missing = [key for key in keys if key not in by_key]
    if missing:
        raise ValidationError(f"残基目录中不存在所选稳定键：{', '.join(missing)}")

    selected = set(keys)
    entries = sorted(
        (by_key[key] for key in selected),
        key=lambda item: (item.residue_index, item.key),
    )
    for entry in entries:
        if not entry.heavy_atom_indices:
            raise ValidationError(f"所选残基 {entry.key} 没有可用于分析的重原子。")
        atom_indices = set(entry.atom_indices)
        if len(atom_indices) != len(entry.atom_indices):
            raise ValidationError(f"所选残基 {entry.key} 的原子索引重复。")
        if not set(entry.heavy_atom_indices) <= atom_indices:
            raise ValidationError(f"所选残基 {entry.key} 的重原子索引不属于该残基。")

    return tuple(
        ResiduePair(
            key=f"{first.key}__{second.key}",
            first=first,
            second=second,
        )
        for first, second in combinations(entries, 2)
    )


def _display_label(entry: ResidueCatalogEntry) -> str:
    insertion = entry.insertion_code.strip()
    return f"{entry.chain_label}:{entry.resname}{entry.resid}{insertion}"


def _load_universe(topology: Path, trajectory: Path):
    try:
        import MDAnalysis as mda
    except (ImportError, OSError) as exc:
        raise ValidationError("残基间相互作用分析需要可用的 MDAnalysis 环境。") from exc
    try:
        return mda.Universe(str(topology), str(trajectory))
    except Exception as exc:  # noqa: BLE001 - parser exceptions vary by format
        raise ValidationError(f"无法读取相互作用分析拓扑或轨迹：{exc}") from exc


def _atom_property(atoms, name: str, count: int) -> tuple[object | None, ...]:
    try:
        values = tuple(getattr(atoms, name))
    except Exception:  # noqa: BLE001 - MDAnalysis raises NoDataError for absent fields
        return tuple(None for _ in range(count))
    if len(values) != count:
        return tuple(None for _ in range(count))
    return values


def _validate_topology(universe, catalog: ResidueCatalog) -> tuple[str, ...]:
    try:
        atom_count = len(universe.atoms)
    except Exception as exc:  # noqa: BLE001
        raise ValidationError("MDAnalysis Universe 缺少 System 原子。") from exc
    if atom_count != catalog.topology_atom_count:
        raise ValidationError(
            "轨迹拓扑原子数与残基目录不一致："
            f"{atom_count} != {catalog.topology_atom_count}。"
        )
    raw_names = _atom_property(universe.atoms, "names", atom_count)
    if any(value is None for value in raw_names):
        raise ValidationError("轨迹拓扑缺少用于核对残基目录的原子名称。")
    names = tuple(str(value).strip() for value in raw_names)
    for entry in catalog.entries:
        if len(entry.atom_indices) != len(entry.atom_names):
            raise ValidationError(f"残基目录 {entry.key} 的原子索引与名称数量不一致。")
        for atom_index, expected_name in zip(entry.atom_indices, entry.atom_names):
            if atom_index < 0 or atom_index >= atom_count:
                raise ValidationError(
                    f"残基目录 {entry.key} 的原子索引 {atom_index} 超出 System 范围。"
                )
            if names[atom_index].upper() != str(expected_name).strip().upper():
                raise ValidationError(
                    f"残基目录与拓扑原子名称不一致：{entry.key} 原子 {atom_index}，"
                    f"目录={expected_name}，拓扑={names[atom_index]}。"
                )
    return names


def _hydrogen_flags(universe, names: Sequence[str]) -> tuple[bool, ...]:
    count = len(names)
    elements = _atom_property(universe.atoms, "elements", count)
    masses = _atom_property(universe.atoms, "masses", count)
    flags: list[bool] = []
    for name, element, mass in zip(names, elements, masses):
        element_text = "" if element is None else str(element).strip().upper()
        if element_text:
            flags.append(element_text == "H")
            continue
        flags.append(bool(_finite_positive(mass) and float(mass) <= 2.0 and _HYDROGEN_NAME.match(name)))
    return tuple(flags)


def _bond_adjacency(universe, atom_count: int) -> tuple[tuple[tuple[int, ...], ...], bool]:
    try:
        raw = np.asarray(universe.bonds.indices, dtype=int)
    except Exception:  # noqa: BLE001 - absent topology bonds raise NoDataError
        return tuple(() for _ in range(atom_count)), False
    if raw.size == 0:
        return tuple(() for _ in range(atom_count)), True
    try:
        pairs = raw.reshape((-1, 2))
    except ValueError as exc:
        raise ValidationError("拓扑键列表不是有效的原子索引对。") from exc
    adjacency: list[list[int]] = [[] for _ in range(atom_count)]
    for first, second in pairs:
        if first < 0 or second < 0 or first >= atom_count or second >= atom_count:
            raise ValidationError("拓扑键列表包含超出 System 范围的原子索引。")
        adjacency[int(first)].append(int(second))
        adjacency[int(second)].append(int(first))
    return tuple(tuple(sorted(set(items))) for items in adjacency), True


def _entry_atom_names(entry: ResidueCatalogEntry) -> dict[str, tuple[int, ...]]:
    result: dict[str, list[int]] = {}
    for atom_index, atom_name in zip(entry.atom_indices, entry.atom_names):
        result.setdefault(str(atom_name).strip().upper(), []).append(atom_index)
    return {name: tuple(indices) for name, indices in result.items()}


def _type_selected_chemistry(
    entries: Iterable[ResidueCatalogEntry],
    adjacency: Sequence[Sequence[int]],
    hydrogens: Sequence[bool],
) -> dict[str, _ResidueChemistry]:
    typed: dict[str, _ResidueChemistry] = {}
    for entry in entries:
        canonical = RESNAME_ALIASES.get(entry.resname.strip().upper(), entry.resname.strip().upper())
        names = _entry_atom_names(entry)
        donor_names = ("N", *SIDECHAIN_DONORS.get(canonical, ()))
        donor_map: list[tuple[int, tuple[int, ...]]] = []
        for donor_name in donor_names:
            for donor_index in names.get(donor_name, ()):
                bonded_hydrogens = tuple(
                    neighbor for neighbor in adjacency[donor_index] if hydrogens[neighbor]
                )
                if bonded_hydrogens:
                    donor_map.append((donor_index, bonded_hydrogens))

        acceptor_names = ("O", "OXT", *SIDECHAIN_ACCEPTORS.get(canonical, ()))
        acceptors = {
            atom_index
            for acceptor_name in acceptor_names
            for atom_index in names.get(acceptor_name, ())
        }
        if canonical == "HIS":
            acceptors.difference_update(donor for donor, _ in donor_map)
        typed[entry.key] = _ResidueChemistry(
            donors=tuple(sorted(donor_map)),
            acceptors=tuple(sorted(acceptors)),
        )
    return typed


def _validate_dimensions(raw_dimensions: object, frame_number: int) -> np.ndarray:
    try:
        dimensions = np.asarray(raw_dimensions, dtype=float).reshape((-1,))
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"frame {frame_number} 缺少有效的周期性边界盒。") from exc
    if dimensions.size < 6:
        raise ValidationError(f"frame {frame_number} 缺少有效的周期性边界盒。")
    dimensions = dimensions[:6]
    if (
        not np.isfinite(dimensions).all()
        or np.any(dimensions[:3] <= 0.0)
        or np.any(dimensions[3:] <= 0.0)
        or np.any(dimensions[3:] >= 180.0)
    ):
        raise ValidationError(f"frame {frame_number} 的周期性边界盒无效。")
    return dimensions


def _entry_mass_vector(entry: ResidueCatalogEntry) -> np.ndarray | None:
    if len(entry.atom_indices) != len(entry.atom_masses):
        return None
    masses = np.asarray(entry.atom_masses, dtype=float)
    if masses.size and np.isfinite(masses).all() and np.all(masses > 0.0):
        return masses
    return None


def _center_angstrom(
    positions: np.ndarray,
    entry: ResidueCatalogEntry,
    masses: np.ndarray | None,
) -> np.ndarray:
    selected = positions[np.asarray(entry.atom_indices, dtype=int)]
    if masses is None:
        return np.mean(selected, axis=0)
    return np.average(selected, axis=0, weights=masses)


def _minimum_image_distance_angstrom(
    first: np.ndarray,
    second: np.ndarray,
    dimensions: np.ndarray,
    distance_array,
) -> float:
    matrix = np.asarray(distance_array(first, second, box=dimensions), dtype=float)
    if matrix.shape != (len(first), len(second)) or matrix.size == 0:
        raise ValidationError("MDAnalysis 未返回有效的重原子距离矩阵。")
    return float(np.min(matrix))


def _minimum_image_vector(
    vector: np.ndarray, dimensions: np.ndarray, minimize_vectors
) -> np.ndarray:
    minimized = np.asarray(
        minimize_vectors(np.asarray(vector, dtype=float).reshape((1, 3)), dimensions),
        dtype=float,
    )
    if minimized.shape != (1, 3):
        raise ValidationError("MDAnalysis 未返回有效的最小镜像向量。")
    return minimized[0]


def _angle_degrees(first: np.ndarray, second: np.ndarray) -> float:
    first_norm = float(np.linalg.norm(first))
    second_norm = float(np.linalg.norm(second))
    if first_norm <= 0.0 or second_norm <= 0.0:
        raise ValidationError("氢键几何包含长度为零的原子向量。")
    cosine = float(np.dot(first, second) / (first_norm * second_norm))
    return math.degrees(math.acos(float(np.clip(cosine, -1.0, 1.0))))


def _pair_hydrogen_bonds(
    pair: ResiduePair,
    chemistry: dict[str, _ResidueChemistry],
    positions: np.ndarray,
    dimensions: np.ndarray,
    minimize_vectors,
    *,
    distance_cutoff_nm: float,
    angle_cutoff_deg: float,
) -> list[tuple[int, int, int, float, float, str, str]]:
    matches: list[tuple[int, int, int, float, float, str, str]] = []
    for donor_entry, acceptor_entry in (
        (pair.first, pair.second),
        (pair.second, pair.first),
    ):
        donor_chemistry = chemistry[donor_entry.key]
        acceptor_chemistry = chemistry[acceptor_entry.key]
        for donor_index, hydrogen_indices in donor_chemistry.donors:
            for hydrogen_index in hydrogen_indices:
                donor_to_hydrogen = _minimum_image_vector(
                    positions[donor_index] - positions[hydrogen_index],
                    dimensions,
                    minimize_vectors,
                )
                for acceptor_index in acceptor_chemistry.acceptors:
                    hydrogen_to_acceptor = _minimum_image_vector(
                        positions[acceptor_index] - positions[hydrogen_index],
                        dimensions,
                        minimize_vectors,
                    )
                    donor_to_acceptor = _minimum_image_vector(
                        positions[acceptor_index] - positions[donor_index],
                        dimensions,
                        minimize_vectors,
                    )
                    distance_nm = float(np.linalg.norm(donor_to_acceptor)) / 10.0
                    angle_deg = _angle_degrees(
                        donor_to_hydrogen, hydrogen_to_acceptor
                    )
                    if hydrogen_bond_geometry_matches(
                        distance_nm,
                        angle_deg,
                        distance_cutoff_nm=distance_cutoff_nm,
                        angle_cutoff_deg=angle_cutoff_deg,
                    ):
                        matches.append(
                            (
                                donor_index,
                                hydrogen_index,
                                acceptor_index,
                                distance_nm,
                                angle_deg,
                                donor_entry.key,
                                acceptor_entry.key,
                            )
                        )
    return matches


def _summarize_pair(
    pair: ResiduePair,
    rows: Sequence[dict[str, object]],
    *,
    contact_cutoff_nm: float,
    hbond_distance_cutoff_nm: float,
    hbond_angle_cutoff_deg: float,
) -> dict[str, object]:
    values = np.asarray([float(row["minimum_distance_nm"]) for row in rows], dtype=float)
    finite = values[np.isfinite(values)]
    contact_occupancy = float(np.mean([bool(row["contact"]) for row in rows]))
    status = str(rows[0]["hydrogen_bond_status"])
    if status == "available":
        hbond_occupancy = float(
            np.mean([int(row["hydrogen_bond_count"]) > 0 for row in rows])
        )
    else:
        hbond_occupancy = float("nan")
    mean_nm = float(np.mean(finite))
    std_nm = float(np.std(finite))
    minimum_nm = float(np.min(finite))
    maximum_nm = float(np.max(finite))
    return {
        "pair_key": pair.key,
        "first_key": pair.first.key,
        "first_label": _display_label(pair.first),
        "second_key": pair.second.key,
        "second_label": _display_label(pair.second),
        "frame_count": len(rows),
        "finite_count": len(finite),
        "mean_minimum_distance_nm": mean_nm,
        "mean_minimum_distance_angstrom": mean_nm * 10.0,
        "std_minimum_distance_nm": std_nm,
        "std_minimum_distance_angstrom": std_nm * 10.0,
        "minimum_distance_nm": minimum_nm,
        "minimum_distance_angstrom": minimum_nm * 10.0,
        "maximum_distance_nm": maximum_nm,
        "maximum_distance_angstrom": maximum_nm * 10.0,
        "contact_occupancy": contact_occupancy,
        "hydrogen_bond_status": status,
        "hydrogen_bond_occupancy": hbond_occupancy,
        "contact_cutoff_nm": contact_cutoff_nm,
        "hbond_distance_cutoff_nm": hbond_distance_cutoff_nm,
        "hbond_angle_cutoff_deg": hbond_angle_cutoff_deg,
    }


def _validate_result_rows(
    result: ResidueInteractionResult,
    pairs: Sequence[ResiduePair],
    frame_count: int,
) -> None:
    allowed_keys = {entry.key for pair in pairs for entry in (pair.first, pair.second)}
    pair_by_key = {pair.key: pair for pair in pairs}
    expected_pairs = set(pair_by_key)
    seen: set[tuple[int, str]] = set()
    for row in result.timeseries_rows:
        pair_key = str(row.get("pair_key", ""))
        first_key = str(row.get("first_key", ""))
        second_key = str(row.get("second_key", ""))
        if pair_key not in expected_pairs or first_key not in allowed_keys or second_key not in allowed_keys:
            raise ValidationError("相互作用结果包含未选择的残基或未知配对。")
        pair = pair_by_key[pair_key]
        if (first_key, second_key) != (pair.first.key, pair.second.key):
            raise ValidationError(f"{pair_key} 的残基键与稳定配对定义不一致。")
        identity = (int(row["frame_index"]), pair_key)
        if identity[0] < 0 or identity[0] >= frame_count:
            raise ValidationError(f"{pair_key} 包含超出轨迹范围的帧索引。")
        if identity in seen:
            raise ValidationError(f"相互作用结果包含重复帧/配对行：{identity}。")
        seen.add(identity)
        for stem in ("com_distance", "minimum_distance"):
            nm = float(row[f"{stem}_nm"])
            angstrom = float(row[f"{stem}_angstrom"])
            if not math.isfinite(nm) or nm < 0.0:
                raise ValidationError(f"{pair_key} 的 {stem} 包含无效距离。")
            if not math.isfinite(angstrom) or not math.isclose(
                angstrom, nm * 10.0, rel_tol=1e-12, abs_tol=1e-12
            ):
                raise ValidationError(f"{pair_key} 的 nm/Angstrom 单位关系无效。")
        status = str(row.get("hydrogen_bond_status", ""))
        count = row.get("hydrogen_bond_count")
        if status == "available":
            if (
                isinstance(count, bool)
                or not isinstance(count, (int, np.integer))
                or int(count) < 0
            ):
                raise ValidationError(f"{pair_key} 的氢键数量无效。")
        elif status == "unavailable":
            if count is not None:
                raise ValidationError(f"{pair_key} 的 unavailable 氢键数量必须为空。")
        else:
            raise ValidationError(f"{pair_key} 的氢键状态无效。")
    if len(seen) != frame_count * len(pairs):
        raise ValidationError("相互作用结果没有覆盖每个存储帧和每个所选配对。")

    if len(result.summary_rows) != len(pairs):
        raise ValidationError("相互作用汇总行数与所选配对数不一致。")
    seen_summaries: set[str] = set()
    for row in result.summary_rows:
        pair_key = str(row.get("pair_key", ""))
        if pair_key not in expected_pairs or pair_key in seen_summaries:
            raise ValidationError("相互作用汇总包含未知或重复配对。")
        seen_summaries.add(pair_key)
        for stem in (
            "mean_minimum_distance",
            "std_minimum_distance",
            "minimum_distance",
            "maximum_distance",
        ):
            nm = float(row[f"{stem}_nm"])
            angstrom = float(row[f"{stem}_angstrom"])
            if not math.isfinite(nm) or nm < 0.0 or not math.isclose(
                angstrom, nm * 10.0, rel_tol=1e-12, abs_tol=1e-12
            ):
                raise ValidationError(f"{pair_key} 的汇总距离或单位关系无效。")
        contact_occupancy = float(row["contact_occupancy"])
        if not math.isfinite(contact_occupancy) or not 0.0 <= contact_occupancy <= 1.0:
            raise ValidationError(f"{pair_key} 的接触占有率无效。")
        status = str(row["hydrogen_bond_status"])
        hbond_occupancy = float(row["hydrogen_bond_occupancy"])
        if status == "available":
            if not math.isfinite(hbond_occupancy) or not 0.0 <= hbond_occupancy <= 1.0:
                raise ValidationError(f"{pair_key} 的氢键占有率无效。")
        elif status != "unavailable" or not math.isnan(hbond_occupancy):
            raise ValidationError(f"{pair_key} 的 unavailable 氢键占有率必须为 NaN。")

    for row in result.hydrogen_bond_rows:
        pair_key = str(row.get("pair_key", ""))
        if pair_key not in expected_pairs:
            raise ValidationError("氢键明细包含未知配对。")
        pair_keys = {pair_by_key[pair_key].first.key, pair_by_key[pair_key].second.key}
        if {
            str(row.get("donor_residue_key", "")),
            str(row.get("acceptor_residue_key", "")),
        } != pair_keys:
            raise ValidationError(f"{pair_key} 的氢键明细包含未选择的残基。")
        distance_nm = float(row["distance_nm"])
        distance_angstrom = float(row["distance_angstrom"])
        angle_deg = float(row["angle_deg"])
        if (
            not math.isfinite(distance_nm)
            or distance_nm < 0.0
            or not math.isclose(
                distance_angstrom,
                distance_nm * 10.0,
                rel_tol=1e-12,
                abs_tol=1e-12,
            )
            or not math.isfinite(angle_deg)
            or not 0.0 <= angle_deg <= 180.0
        ):
            raise ValidationError(f"{pair_key} 的氢键明细几何或单位关系无效。")


def analyze_selected_residue_interactions(
    request: ResidueInteractionRequest,
    *,
    progress: ProgressCallback | None = None,
    cancelled: CancelledCallback | None = None,
) -> ResidueInteractionResult:
    """Stream every stored frame and analyze only explicitly selected pairs."""

    contact_cutoff = _validate_cutoff(request.contact_cutoff_nm, "接触阈值")
    hbond_distance_cutoff = _validate_cutoff(
        request.hbond_distance_cutoff_nm, "氢键距离阈值"
    )
    hbond_angle_cutoff = float(request.hbond_angle_cutoff_deg)
    if not math.isfinite(hbond_angle_cutoff) or not 0.0 <= hbond_angle_cutoff <= 180.0:
        raise ValidationError("氢键角度阈值必须在 0 到 180 度之间。")
    pairs = build_selected_pairs(request.catalog, request.selected_keys)
    entries = tuple(
        sorted(
            {entry.key: entry for pair in pairs for entry in (pair.first, pair.second)}.values(),
            key=lambda item: (item.residue_index, item.key),
        )
    )

    universe = _load_universe(request.topology, request.trajectory)
    names = _validate_topology(universe, request.catalog)
    atom_count = request.catalog.topology_atom_count
    hydrogens = _hydrogen_flags(universe, names)
    adjacency, bonds_available = _bond_adjacency(universe, atom_count)
    chemistry = _type_selected_chemistry(entries, adjacency, hydrogens)
    selected_atom_sets = tuple(frozenset(entry.atom_indices) for entry in entries)
    bonded_explicit_hydrogen = bonds_available and any(
        hydrogens[atom_index]
        and any(neighbor in atom_indices for neighbor in adjacency[atom_index])
        for atom_indices in selected_atom_sets
        for atom_index in atom_indices
    )
    hbond_status = "available" if bonded_explicit_hydrogen else "unavailable"

    warnings: list[str] = []
    if hbond_status == "unavailable":
        warnings.append(
            "拓扑缺少可验证的显式键合氢原子；氢键状态记为 unavailable，"
            "不会写成零占有率。"
        )
    masses: dict[str, np.ndarray | None] = {}
    for entry in entries:
        masses[entry.key] = _entry_mass_vector(entry)
        if masses[entry.key] is None:
            warnings.append(
                f"所选残基 {entry.key} 缺少完整的有限正质量；质心使用重原子几何中心。"
            )

    try:
        from MDAnalysis.lib.distances import distance_array, minimize_vectors
    except (ImportError, OSError) as exc:
        raise ValidationError("MDAnalysis 缺少周期性边界距离函数。") from exc

    try:
        frame_count = len(universe.trajectory)
    except Exception as exc:  # noqa: BLE001
        raise ValidationError("无法确定轨迹的存储帧数。") from exc
    if frame_count <= 0:
        raise ValidationError("轨迹不包含可分析的存储帧。")

    rows: list[dict[str, object]] = []
    rows_by_pair: dict[str, list[dict[str, object]]] = {
        pair.key: [] for pair in pairs
    }
    hbond_rows: list[dict[str, object]] = []
    observed_frames = 0
    for stored_index, timestep in enumerate(universe.trajectory):
        if cancelled is not None and cancelled():
            raise WorkflowCancelled("已取消所选残基间相互作用分析。")
        frame_number = stored_index + 1
        dimensions = _validate_dimensions(
            getattr(timestep, "dimensions", None), frame_number
        )
        positions = np.asarray(universe.atoms.positions, dtype=float)
        if positions.shape != (atom_count, 3):
            raise ValidationError(f"frame {frame_number} 的坐标数组形状无效。")
        time_ps = float(getattr(timestep, "time", stored_index))
        if not math.isfinite(time_ps):
            raise ValidationError(f"frame {frame_number} 的时间值无效。")

        centers: dict[str, np.ndarray] = {}
        for entry in entries:
            selected_positions = positions[np.asarray(entry.atom_indices, dtype=int)]
            if not np.isfinite(selected_positions).all():
                pair_key = next(
                    pair.key
                    for pair in pairs
                    if entry.key in (pair.first.key, pair.second.key)
                )
                raise ValidationError(
                    f"frame {frame_number} / {pair_key} 包含非有限坐标。"
                )
            centers[entry.key] = _center_angstrom(
                positions, entry, masses[entry.key]
            )

        for pair in pairs:
            first_indices = np.asarray(pair.first.heavy_atom_indices, dtype=int)
            second_indices = np.asarray(pair.second.heavy_atom_indices, dtype=int)
            first_positions = positions[first_indices]
            second_positions = positions[second_indices]
            if not np.isfinite(first_positions).all() or not np.isfinite(second_positions).all():
                raise ValidationError(
                    f"frame {frame_number} / {pair.key} 包含非有限重原子坐标。"
                )
            minimum_nm = _minimum_image_distance_angstrom(
                first_positions,
                second_positions,
                dimensions,
                distance_array,
            ) / 10.0
            center_vector = _minimum_image_vector(
                centers[pair.second.key] - centers[pair.first.key],
                dimensions,
                minimize_vectors,
            )
            com_nm = float(np.linalg.norm(center_vector)) / 10.0
            if not math.isfinite(minimum_nm) or minimum_nm < 0.0 or not math.isfinite(com_nm) or com_nm < 0.0:
                raise ValidationError(
                    f"frame {frame_number} / {pair.key} 产生了无效距离。"
                )

            matches: list[tuple[int, int, int, float, float, str, str]] = []
            if hbond_status == "available":
                matches = _pair_hydrogen_bonds(
                    pair,
                    chemistry,
                    positions,
                    dimensions,
                    minimize_vectors,
                    distance_cutoff_nm=hbond_distance_cutoff,
                    angle_cutoff_deg=hbond_angle_cutoff,
                )
            row = {
                "pair_key": pair.key,
                "first_key": pair.first.key,
                "first_label": _display_label(pair.first),
                "second_key": pair.second.key,
                "second_label": _display_label(pair.second),
                "frame_index": stored_index,
                "frame_number": frame_number,
                "time_ps": time_ps,
                "time_ns": time_ps / 1000.0,
                "com_distance_nm": com_nm,
                "com_distance_angstrom": com_nm * 10.0,
                "minimum_distance_nm": minimum_nm,
                "minimum_distance_angstrom": minimum_nm * 10.0,
                "contact": contact_from_minimum_distance(minimum_nm, contact_cutoff),
                "hydrogen_bond_status": hbond_status,
                "hydrogen_bond_count": len(matches) if hbond_status == "available" else None,
            }
            rows.append(row)
            rows_by_pair[pair.key].append(row)
            for (
                donor_index,
                hydrogen_index,
                acceptor_index,
                distance_nm,
                angle_deg,
                donor_key,
                acceptor_key,
            ) in matches:
                hbond_rows.append(
                    {
                        "pair_key": pair.key,
                        "frame_index": stored_index,
                        "frame_number": frame_number,
                        "time_ps": time_ps,
                        "time_ns": time_ps / 1000.0,
                        "donor_residue_key": donor_key,
                        "donor_atom_index": donor_index,
                        "donor_atom_name": names[donor_index],
                        "hydrogen_atom_index": hydrogen_index,
                        "hydrogen_atom_name": names[hydrogen_index],
                        "acceptor_residue_key": acceptor_key,
                        "acceptor_atom_index": acceptor_index,
                        "acceptor_atom_name": names[acceptor_index],
                        "distance_nm": distance_nm,
                        "distance_angstrom": distance_nm * 10.0,
                        "angle_deg": angle_deg,
                    }
                )
        observed_frames += 1
        if progress is not None:
            progress("正在分析所选氨基酸之间的距离、接触和氢键", observed_frames, frame_count)

    if observed_frames != frame_count:
        raise ValidationError(
            f"轨迹帧数在读取期间发生变化：预期 {frame_count}，实际 {observed_frames}。"
        )

    summaries = tuple(
        _summarize_pair(
            pair,
            rows_by_pair[pair.key],
            contact_cutoff_nm=contact_cutoff,
            hbond_distance_cutoff_nm=hbond_distance_cutoff,
            hbond_angle_cutoff_deg=hbond_angle_cutoff,
        )
        for pair in pairs
    )
    metadata: dict[str, object] = {
        "analysis_revision": INTERACTION_ANALYSIS_REVISION,
        "topology": str(request.topology.resolve()),
        "trajectory": str(request.trajectory.resolve()),
        "selected_keys": tuple(entry.key for entry in entries),
        "selected_residues": tuple(
            {
                "key": entry.key,
                "residue_index": int(entry.residue_index),
                "atom_indices": tuple(int(value) for value in entry.atom_indices),
                "heavy_atom_indices": tuple(
                    int(value) for value in entry.heavy_atom_indices
                ),
            }
            for entry in entries
        ),
        "pair_count": len(pairs),
        "frame_count": frame_count,
        "every_stored_frame": True,
        "contact_cutoff_nm": contact_cutoff,
        "hbond_distance_cutoff_nm": hbond_distance_cutoff,
        "hbond_angle_cutoff_deg": hbond_angle_cutoff,
        "hydrogen_bond_status": hbond_status,
    }
    result = ResidueInteractionResult(
        timeseries_rows=tuple(rows),
        summary_rows=summaries,
        hydrogen_bond_rows=tuple(hbond_rows),
        warnings=tuple(warnings),
        metadata=metadata,
    )
    _validate_result_rows(result, pairs, frame_count)
    return result


__all__ = [
    "CONTACT_CUTOFF_NM",
    "HBOND_DA_CUTOFF_NM",
    "HBOND_DHA_ANGLE_DEG",
    "INTERACTION_ANALYSIS_REVISION",
    "MAX_INDIVIDUAL_PAIR_PLOTS",
    "ResidueInteractionRequest",
    "ResidueInteractionResult",
    "ResiduePair",
    "SIDECHAIN_ACCEPTORS",
    "SIDECHAIN_DONORS",
    "analyze_selected_residue_interactions",
    "build_selected_pairs",
    "contact_from_minimum_distance",
    "hydrogen_bond_geometry_matches",
]
