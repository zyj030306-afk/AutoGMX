"""Conservative, Qt-free discovery of GROMACS analysis datasets.

Folder contents are paired only inside their resolved parent directory.  Files
that the user selected explicitly are instead treated as one manual group, so
an intentional cross-directory selection remains possible without weakening
folder-scan isolation.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Sequence

from .standalone import (
    COORDINATE_SUFFIXES,
    DEFAULT_PROJECT_SCAN_DIRECTORY_LIMIT,
    ENERGY_SUFFIXES,
    INDEX_SUFFIXES,
    TOPOLOGY_SUFFIXES,
    TRAJECTORY_SUFFIXES,
    AnalysisInputs,
    detect_ligand_resnames,
    scan_candidate_files,
)


class DatasetStatus(str, Enum):
    READY = "ready"
    INCOMPLETE = "incomplete"
    AMBIGUOUS = "ambiguous"


@dataclass(frozen=True)
class AnalysisDataset:
    dataset_id: str
    label: str
    source_root: Path
    directory: Path
    relative_directory: str
    prefix: str
    inputs: AnalysisInputs
    status: DatasetStatus
    reasons: tuple[str, ...]
    output_slug: str

    @property
    def selectable(self) -> bool:
        return self.status is DatasetStatus.READY


@dataclass(frozen=True)
class AnalysisDatasetDiscovery:
    datasets: tuple[AnalysisDataset, ...]
    selected_roots: tuple[str, ...]
    scan_summary: dict[str, Any]

    @property
    def ready_count(self) -> int:
        return sum(item.selectable for item in self.datasets)

    @property
    def blocked_count(self) -> int:
        return len(self.datasets) - self.ready_count


@dataclass(frozen=True)
class _RequiredGroup:
    prefix: str
    topologies: tuple[Path, ...]
    trajectories: tuple[Path, ...]
    status: DatasetStatus
    reasons: tuple[str, ...]


_ANALYSIS_SUFFIXES = (
    TOPOLOGY_SUFFIXES
    | TRAJECTORY_SUFFIXES
    | COORDINATE_SUFFIXES
    | ENERGY_SUFFIXES
    | INDEX_SUFFIXES
)
_TRAJECTORY_ORDER = {".xtc": 0, ".trr": 1, ".tng": 2}


def _path_key(path: Path) -> str:
    return os.path.normcase(str(path.resolve())).replace("\\", "/").casefold()


def _candidate_key(path: Path) -> tuple[str, int, str]:
    return (
        path.stem.casefold(),
        _TRAJECTORY_ORDER.get(path.suffix.lower(), 0),
        _path_key(path),
    )


def _scan_warnings(summary: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    if summary.get("truncated"):
        warnings.append(
            f"所选项目目录达到 {summary['max_directories']} 个目录的扫描上限；"
            "没有继续扩大范围，也没有扫描父目录或其他磁盘。"
        )
    if summary.get("permission_errors"):
        warnings.append(
            f"所选项目内有 {summary['permission_errors']} 个目录/文件无法读取；"
            "未尝试到项目外查找替代文件。"
        )
    if summary.get("skipped_symlinks"):
        warnings.append(
            f"已跳过 {summary['skipped_symlinks']} 个文件或目录链接；"
            "未跟随链接扫描其目标。"
        )
    return warnings


def _source_root_for(directory: Path, roots: Sequence[Path]) -> Path:
    containing = [
        root for root in roots
        if directory == root or root in directory.parents
    ]
    if not containing:
        return directory
    return max(containing, key=lambda item: len(item.parts))


def _relative_directory(directory: Path, source_root: Path) -> str:
    try:
        relative = directory.relative_to(source_root)
    except ValueError:
        return directory.as_posix()
    value = relative.as_posix()
    return value if value and value != "." else "."


def _manual_source_root(files: Sequence[Path]) -> Path:
    parents = [str(path.parent.resolve()) for path in files]
    if not parents:
        return Path.cwd().resolve()
    try:
        return Path(os.path.commonpath(parents)).resolve()
    except ValueError:  # Explicit files may intentionally span Windows drives.
        return files[0].parent.resolve()


def _required_groups(files: Sequence[Path], *, manual: bool) -> list[_RequiredGroup]:
    topologies = sorted(
        (path for path in files if path.suffix.lower() in TOPOLOGY_SUFFIXES),
        key=_candidate_key,
    )
    trajectories = sorted(
        (path for path in files if path.suffix.lower() in TRAJECTORY_SUFFIXES),
        key=_candidate_key,
    )
    if not topologies and not trajectories:
        return []

    if manual:
        if len(topologies) == 1 and len(trajectories) == 1:
            topology, trajectory = topologies[0], trajectories[0]
            prefix = (
                topology.stem
                if topology.stem.casefold() == trajectory.stem.casefold()
                else "manual"
            )
            return [_RequiredGroup(
                prefix=prefix,
                topologies=(topology,),
                trajectories=(trajectory,),
                status=DatasetStatus.READY,
                reasons=(),
            )]
        return [_blocked_required_group(topologies, trajectories, prefix="manual")]

    # A sole required pair is unambiguous even when the file stems differ.
    if len(topologies) == 1 and len(trajectories) == 1:
        topology, trajectory = topologies[0], trajectories[0]
        prefix = (
            topology.stem
            if topology.stem.casefold() == trajectory.stem.casefold()
            else f"{topology.stem}-{trajectory.stem}"
        )
        return [_RequiredGroup(
            prefix=prefix,
            topologies=(topology,),
            trajectories=(trajectory,),
            status=DatasetStatus.READY,
            reasons=(),
        )]

    by_stem_topology: dict[str, list[Path]] = {}
    by_stem_trajectory: dict[str, list[Path]] = {}
    for path in topologies:
        by_stem_topology.setdefault(path.stem.casefold(), []).append(path)
    for path in trajectories:
        by_stem_trajectory.setdefault(path.stem.casefold(), []).append(path)

    groups: list[_RequiredGroup] = []
    leftover_topologies: list[Path] = []
    leftover_trajectories: list[Path] = []
    stems = sorted(set(by_stem_topology) | set(by_stem_trajectory))
    for stem in stems:
        stem_topologies = by_stem_topology.get(stem, [])
        stem_trajectories = by_stem_trajectory.get(stem, [])
        if len(stem_topologies) == 1 and len(stem_trajectories) == 1:
            groups.append(_RequiredGroup(
                prefix=stem_topologies[0].stem,
                topologies=(stem_topologies[0],),
                trajectories=(stem_trajectories[0],),
                status=DatasetStatus.READY,
                reasons=(),
            ))
        else:
            leftover_topologies.extend(stem_topologies)
            leftover_trajectories.extend(stem_trajectories)

    if leftover_topologies or leftover_trajectories:
        leftover_stems = {
            path.stem.casefold()
            for path in (*leftover_topologies, *leftover_trajectories)
        }
        prefix = (
            next(iter(leftover_stems))
            if len(leftover_stems) == 1
            else "unmatched"
        )
        groups.append(_blocked_required_group(
            leftover_topologies,
            leftover_trajectories,
            prefix=prefix,
        ))
    return groups


def _blocked_required_group(
    topologies: Sequence[Path],
    trajectories: Sequence[Path],
    *,
    prefix: str,
) -> _RequiredGroup:
    reasons: list[str] = []
    ambiguous = len(topologies) > 1 or len(trajectories) > 1
    if not topologies:
        reasons.append("缺少 .tpr 拓扑文件")
    elif len(topologies) > 1:
        reasons.append(f"存在 {len(topologies)} 个无法唯一配对的 .tpr 文件")
    if not trajectories:
        reasons.append("缺少 .xtc/.trr/.tng 轨迹文件")
    elif len(trajectories) > 1:
        reasons.append(
            f"存在 {len(trajectories)} 个无法唯一配对的 .xtc/.trr/.tng 轨迹文件"
        )
    if (
        len(topologies) == 1
        and len(trajectories) == 1
        and topologies[0].stem.casefold() != trajectories[0].stem.casefold()
    ):
        reasons.append("文件名前缀不匹配，无法唯一配对")
    return _RequiredGroup(
        prefix=prefix,
        topologies=tuple(sorted(topologies, key=_candidate_key)),
        trajectories=tuple(sorted(trajectories, key=_candidate_key)),
        status=DatasetStatus.AMBIGUOUS if ambiguous else DatasetStatus.INCOMPLETE,
        reasons=tuple(reasons),
    )


def _optional_for_group(
    files: Sequence[Path],
    suffixes: set[str],
    group: _RequiredGroup,
    *,
    sole_group: bool,
) -> tuple[Path | None, list[str]]:
    candidates = sorted(
        (path for path in files if path.suffix.lower() in suffixes),
        key=_candidate_key,
    )
    exact = [
        path for path in candidates
        if path.stem.casefold() == group.prefix.casefold()
    ]
    if len(exact) == 1:
        return exact[0], []
    kind = "/".join(sorted(suffixes))
    if len(exact) > 1:
        return None, [f"存在多个与 {group.prefix} 匹配的 {kind} 文件，未自动选择。"]
    if sole_group and len(candidates) == 1:
        return candidates[0], []
    return None, []


def _make_inputs(
    group: _RequiredGroup,
    files: Sequence[Path],
    *,
    source_root: Path,
    scan_summary: dict[str, Any],
    sole_group: bool,
) -> AnalysisInputs:
    topology = group.topologies[0] if len(group.topologies) == 1 else None
    trajectory = group.trajectories[0] if len(group.trajectories) == 1 else None
    coordinates: Path | None = None
    energy: Path | None = None
    index: Path | None = None
    optional_warnings: list[str] = []
    if group.status is DatasetStatus.READY:
        coordinates, warnings = _optional_for_group(
            files, COORDINATE_SUFFIXES, group, sole_group=sole_group,
        )
        optional_warnings.extend(warnings)
        energy, warnings = _optional_for_group(
            files, ENERGY_SUFFIXES, group, sole_group=sole_group,
        )
        optional_warnings.extend(warnings)
        index, warnings = _optional_for_group(
            files, INDEX_SUFFIXES, group, sole_group=sole_group,
        )
        optional_warnings.extend(warnings)

    candidates: dict[str, list[Path]] = {}
    if group.topologies:
        candidates["TPR"] = list(group.topologies)
    if group.trajectories:
        candidates["轨迹"] = list(group.trajectories)
    if coordinates is not None:
        candidates["坐标"] = [coordinates]
    if energy is not None:
        candidates["EDR"] = [energy]
    if index is not None:
        candidates["NDX"] = [index]

    warnings = _scan_warnings(scan_summary) + optional_warnings
    if group.status is DatasetStatus.READY and energy is None:
        warnings.append("未找到无歧义的能量文件（.edr）；将跳过能量提取。")
    inputs = AnalysisInputs(
        topology=topology,
        trajectory=trajectory,
        coordinates=coordinates,
        energy=energy,
        index=index,
        candidates=candidates,
        selected_roots=[str(source_root)],
        scan_summary=dict(scan_summary),
        project_status=(
            "存在唯一 TPR 与轨迹，可分析"
            if group.status is DatasetStatus.READY
            else "输入不完整或无法唯一配对"
        ),
        warnings=warnings,
    )
    if coordinates is not None:
        inputs.ligand_resnames = detect_ligand_resnames(coordinates)
        inputs.primary_ligand_resname = (
            inputs.ligand_resnames[0] if inputs.ligand_resnames else None
        )
    return inputs


def _dataset_id(
    *,
    source_root: Path,
    relative_directory: str,
    prefix: str,
    inputs: AnalysisInputs,
) -> str:
    payload = {
        "source_root": _path_key(source_root),
        "relative_directory": relative_directory.replace("\\", "/").casefold(),
        "prefix": prefix.casefold(),
        "topologies": [_path_key(path) for path in inputs.candidates.get("TPR", [])],
        "trajectories": [
            _path_key(path) for path in inputs.candidates.get("轨迹", [])
        ],
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


_MAX_OUTPUT_SLUG_LENGTH = 96
_WINDOWS_RESERVED_BASENAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


def _sanitize_slug(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    if not slug or slug in {".", ".."}:
        slug = "dataset"
    if slug.split(".", 1)[0].upper() in _WINDOWS_RESERVED_BASENAMES:
        slug = "_" + slug
    slug = slug[:_MAX_OUTPUT_SLUG_LENGTH].rstrip("._-")
    if not slug:
        return "dataset"
    return slug


def _append_slug_suffix(base: str, suffix: str) -> str:
    available = max(1, _MAX_OUTPUT_SLUG_LENGTH - len(suffix))
    stem = base[:available].rstrip("._-") or "dataset"[:available]
    return stem + suffix


def unique_output_slugs(
    datasets: Sequence[AnalysisDataset],
) -> dict[str, str]:
    """Return Windows-safe, case-insensitively unique output slugs."""
    bases = {
        item.dataset_id: _sanitize_slug(item.output_slug or item.prefix)
        for item in datasets
    }
    counts: dict[str, int] = {}
    for base in bases.values():
        counts[base.casefold()] = counts.get(base.casefold(), 0) + 1

    result: dict[str, str] = {}
    used: set[str] = set()
    for item in datasets:
        base = bases[item.dataset_id]
        candidate = (
            _append_slug_suffix(base, f"-{item.dataset_id[:8]}")
            if counts[base.casefold()] > 1
            else base
        )
        serial = 2
        while candidate.casefold() in used:
            candidate = _append_slug_suffix(
                base, f"-{item.dataset_id[:8]}-{serial}",
            )
            serial += 1
        result[item.dataset_id] = candidate
        used.add(candidate.casefold())
    return result


def _make_dataset(
    group: _RequiredGroup,
    files: Sequence[Path],
    *,
    source_root: Path,
    directory: Path,
    relative_directory: str,
    label: str,
    scan_summary: dict[str, Any],
    sole_group: bool,
) -> AnalysisDataset:
    inputs = _make_inputs(
        group,
        files,
        source_root=source_root,
        scan_summary=scan_summary,
        sole_group=sole_group,
    )
    dataset_id = _dataset_id(
        source_root=source_root,
        relative_directory=relative_directory,
        prefix=group.prefix,
        inputs=inputs,
    )
    inputs.dataset_id = dataset_id
    inputs.dataset_label = label
    inputs.binding_paths = {role: str(getattr(inputs, role))
                           for role in ("topology", "trajectory", "coordinates", "energy", "index")
                           if getattr(inputs, role) is not None}
    return AnalysisDataset(
        dataset_id=dataset_id,
        label=label,
        source_root=source_root,
        directory=directory,
        relative_directory=relative_directory,
        prefix=group.prefix,
        inputs=inputs,
        status=group.status,
        reasons=group.reasons,
        output_slug=_sanitize_slug(group.prefix),
    )


def discover_analysis_datasets(
    paths: Sequence[Path],
    *,
    max_depth: int = 4,
    max_directories: int = DEFAULT_PROJECT_SCAN_DIRECTORY_LIMIT,
) -> AnalysisDatasetDiscovery:
    """Discover safe datasets only beneath paths explicitly selected by a user."""
    resolved_selections = tuple(dict.fromkeys(
        str(Path(raw).expanduser().resolve()) for raw in paths
    ))
    files, scan_summary = scan_candidate_files(
        paths,
        max_depth=max_depth,
        max_directories=max_directories,
    )
    direct_files = {
        Path(raw).expanduser().resolve()
        for raw in paths
        if Path(raw).expanduser().is_file()
    }
    directory_roots = [
        Path(raw).expanduser().resolve()
        for raw in paths
        if Path(raw).expanduser().is_dir()
    ]
    relevant_files = [
        path for path in files if path.suffix.lower() in _ANALYSIS_SUFFIXES
    ]
    manual_files = sorted(
        (path for path in relevant_files if path in direct_files),
        key=_candidate_key,
    )
    folder_files = [path for path in relevant_files if path not in direct_files]

    datasets: list[AnalysisDataset] = []
    if manual_files:
        groups = _required_groups(manual_files, manual=True)
        if groups:
            source_root = _manual_source_root(manual_files)
            directory = source_root
            group = groups[0]
            datasets.append(_make_dataset(
                group,
                manual_files,
                source_root=source_root,
                directory=directory,
                relative_directory="manual",
                label="手动选择",
                scan_summary=scan_summary,
                sole_group=True,
            ))

    by_directory: dict[Path, list[Path]] = {}
    for path in folder_files:
        by_directory.setdefault(path.parent.resolve(), []).append(path)
    ordered_directories = sorted(by_directory, key=_path_key)
    for directory in ordered_directories:
        directory_files = sorted(by_directory[directory], key=_candidate_key)
        groups = _required_groups(directory_files, manual=False)
        if not groups:
            continue
        source_root = _source_root_for(directory, directory_roots)
        relative_directory = _relative_directory(directory, source_root)
        sole_group = len(groups) == 1
        for group in groups:
            label = (
                group.prefix
                if relative_directory == "."
                else f"{relative_directory} / {group.prefix}"
            )
            datasets.append(_make_dataset(
                group,
                directory_files,
                source_root=source_root,
                directory=directory,
                relative_directory=relative_directory,
                label=label,
                scan_summary=scan_summary,
                sole_group=sole_group,
            ))

    datasets.sort(key=lambda item: (
        item.relative_directory.casefold(),
        item.prefix.casefold(),
        _path_key(item.directory),
        item.dataset_id,
    ))
    slug_map = unique_output_slugs(datasets)
    datasets = [
        replace(item, output_slug=slug_map[item.dataset_id])
        for item in datasets
    ]
    return AnalysisDatasetDiscovery(
        datasets=tuple(datasets),
        selected_roots=resolved_selections,
        scan_summary=dict(scan_summary),
    )
