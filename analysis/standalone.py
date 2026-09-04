"""Standalone trajectory analysis on external GROMACS files (no simulation).

The GUI "分析模块" tab and the ``autogmx analyze`` CLI share this backend: point
it at any TPR + trajectory (+ optional EDR / index) and it builds a deterministic
index, preprocesses the trajectory, runs the selected analyses, and exports CSV
and plots. It reuses the audited ``write_analysis_index``,
``preprocess_trajectory`` and ``run_standard_analyses`` so the standalone module
and the full pipeline share one analysis code path.

Nothing here launches a simulation; it only reads existing files. File/topology
mismatches are reported up front (before any GROMACS call) so a run does not fail
halfway through.
"""

from __future__ import annotations

import csv as _csv
import json
import math
import os
import re
import shutil
import stat as stat_module
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import median
from typing import Any, Callable, Mapping, Sequence

from workflow.components import AMINO_ACIDS, BUFFERS, IONS, NUCLEIC_ACIDS, WATERS
from workflow.checkpoint import fingerprint, output_fingerprints
from workflow.errors import WorkflowCancelled
from workflow.runner import CommandRunner
from workflow.system_builder import (
    parse_gro,
    read_index_atom_groups,
    write_analysis_index,
)

from .capabilities import probe_analysis_features
from .multimer import inspect_tpr_multimer
from .plan import build_analysis_plan, write_analysis_plan
from .plotting import (
    derive_figure_insight,
    plot_distribution,
    plot_pca_projection,
    plot_xvg,
    read_xvg,
    write_figure_insight,
)
from .scientific_report import generate_scientific_report
from .standard import run_standard_analyses
from .trajectory import (
    MULTIMER_PBC_PIPELINE,
    prepare_heavy_analysis_trajectory,
    preprocess_trajectory,
)
from version import __version__

TRAJECTORY_SUFFIXES = {".xtc", ".trr", ".tng"}
TOPOLOGY_SUFFIXES = {".tpr"}
COORDINATE_SUFFIXES = {".gro", ".pdb"}
ENERGY_SUFFIXES = {".edr"}
INDEX_SUFFIXES = {".ndx"}
PROJECT_SCAN_SUFFIXES = (
    TRAJECTORY_SUFFIXES | TOPOLOGY_SUFFIXES | COORDINATE_SUFFIXES
    | ENERGY_SUFFIXES | INDEX_SUFFIXES
    | {".top", ".itp", ".log", ".mdp", ".cpt", ".xvg", ".dat", ".csv"}
)
DEFAULT_PROJECT_SCAN_DEPTH = 4
DEFAULT_PROJECT_SCAN_DIRECTORY_LIMIT = 10_000
ANALYSIS_CACHE_SCHEMA = 3

# Common force-field / PDB aliases not covered by the canonical component
# constants.  These are solution components, not ligand candidates.  Keep this
# list conservative: users can still explicitly opt one in with
# ``--ligand-resname`` when it is intentionally the analysis target.
SOLUTION_COMPONENT_ALIASES = {
    # Monatomic and molecular ions.
    "SOD", "CLA", "POT", "CAL", "CES", "LIT", "IOD", "AMM",
    "NH4", "NH4+",
    # Frequently encountered buffers, cryoprotectants and crystallization
    # additives.
    "DMSO", "EPE", "PGE", "PG4", "1PE", "IPA", "FMT", "CIT",
}

# The analysis flags understood by run_standard_analyses / the landscape step.
ALL_ANALYSES = [
    "rmsd", "rmsf", "gyration", "hbond", "sasa", "distance", "contacts",
    "secondary_structure", "pca", "clustering", "dccm", "residue_contact_matrix",
    "free_energy_landscape", "free_energy_basins", "trajectory_animation",
]

# Named presets shown in the GUI / usable from the CLI (--select).
PRESETS: dict[str, list[str]] = {
    "all": list(ALL_ANALYSES),
    "quick": ["rmsd", "rmsf", "gyration"],
    "common": ["rmsd", "rmsf", "gyration", "hbond", "sasa", "distance", "contacts"],
    "standard_paper": [
        "rmsd", "rmsf", "gyration", "hbond", "sasa", "distance", "contacts",
        "secondary_structure", "pca", "clustering", "free_energy_landscape",
        "free_energy_basins",
    ],
    "enzyme": [
        "rmsd", "rmsf", "gyration", "hbond", "sasa", "distance", "contacts",
        "pca", "clustering", "dccm", "free_energy_landscape", "free_energy_basins",
    ],
    "protein_stability": ["rmsd", "rmsf", "gyration", "secondary_structure", "pca"],
    "protein_ligand": ["rmsd", "rmsf", "hbond", "distance", "contacts"],
    "energy": [],  # thermodynamics are always extracted when an EDR is present
}


class StandaloneAnalysisError(ValueError):
    """Raised when the supplied files cannot form a runnable analysis."""


@dataclass
class AnalysisInputs:
    """Classified external inputs plus any pre-run warnings."""

    topology: Path | None = None       # .tpr
    trajectory: Path | None = None     # .xtc / .trr
    coordinates: Path | None = None    # .gro / .pdb (for index building)
    energy: Path | None = None         # .edr
    index: Path | None = None          # .ndx
    ligand_resnames: list[str] = field(default_factory=list)
    primary_ligand_resname: str | None = None
    support_files: dict[str, list[Path]] = field(default_factory=dict)
    candidates: dict[str, list[Path]] = field(default_factory=dict)
    selected_roots: list[str] = field(default_factory=list)
    scan_summary: dict[str, Any] = field(default_factory=dict)
    project_status: str = "尚未检查"
    warnings: list[str] = field(default_factory=list)

    def runnable(self) -> tuple[bool, list[str]]:
        """Whether analysis can start; second item lists the blocking reasons."""
        problems: list[str] = []
        if self.topology is None:
            problems.append("缺少拓扑文件（.tpr）")
        if self.trajectory is None and self.coordinates is None:
            problems.append("缺少轨迹文件（.xtc/.trr）或坐标文件（.gro）")
        return (not problems), problems

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("topology", "trajectory", "coordinates", "energy", "index"):
            data[key] = str(data[key]) if data[key] is not None else None
        data["support_files"] = {
            key: [str(path) for path in values]
            for key, values in self.support_files.items()
        }
        data["candidates"] = {
            key: [str(path) for path in values]
            for key, values in self.candidates.items()
        }
        return data


def choose_analysis_sampling(
    topology: Path,
    trajectory: Path,
    max_frames: int,
    *,
    start_ps: float | None = None,
    end_ps: float | None = None,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """Choose a uniform stride from frames inside the requested time interval.

    ``max_frames <= 0`` explicitly means full-frame analysis.  If frame
    inspection is unavailable, the safe fallback is also full-frame analysis,
    while the user's ``-b/-e`` limits remain active in preprocessing.
    """
    target = max(0, int(max_frames))
    start = None if start_ps is None else float(start_ps)
    end = None if end_ps is None else float(end_ps)
    if start is not None and start < 0:
        raise StandaloneAnalysisError("分析起始时间不能小于 0 ps。")
    if end is not None and end < 0:
        raise StandaloneAnalysisError("分析结束时间不能小于 0 ps。")
    if start is not None and end is not None and start >= end:
        raise StandaloneAnalysisError(
            f"分析起始时间 {start:g} ps 必须早于结束时间 {end:g} ps。"
        )
    cache_key = fingerprint({
        "schema_version": 2,
        "trajectory": output_fingerprints([trajectory])[0],
        "requested_max_frames": target,
        "start_ps": start,
        "end_ps": end,
    })
    if cache_path is not None:
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("cache_key") == cache_key and isinstance(
                cached.get("sampling"), dict
            ):
                result = dict(cached["sampling"])
                result["cache_hit"] = True
                return result
        except (OSError, ValueError, TypeError):
            pass
    result: dict[str, Any] = {
        "mode": "full",
        "requested_max_frames": target,
        "original_total_frames": None,
        # v0.5.31 compatibility alias.
        "original_frames": None,
        "selected_interval_frames": None,
        "frame_stride": 1,
        "estimated_analyzed_frames": None,
        "start_ps": start,
        "end_ps": end,
        "trajectory_start_ps": None,
        "trajectory_end_ps": None,
        "warning": None,
        "inspection_method": None,
        "cache_hit": False,
    }
    reader = None
    try:
        import MDAnalysis as mda

        # Opening the trajectory reader directly avoids parsing a 100k+ atom
        # TPR merely to obtain frame count and timestamps.  On the v0.5.17
        # field trajectory this removes the minute-long topology pre-read.
        reader_factory = getattr(
            getattr(getattr(mda, "coordinates", None), "core", None),
            "reader",
            None,
        )
        if callable(reader_factory):
            reader = reader_factory(str(trajectory))
            result["inspection_method"] = "MDAnalysis trajectory-only reader"
        else:
            universe = mda.Universe(str(topology), str(trajectory))
            reader = universe.trajectory
            result["inspection_method"] = "MDAnalysis Universe fallback"
        total = int(len(reader))
        selected = total
        # Frame count alone is enough when the user selected the complete time
        # range; do not touch trajectory frames merely to populate diagnostics.
        if total and (start is not None or end is not None):
            try:
                first_time = float(reader[0].time)
                last_time = float(reader[-1].time)
            except Exception:
                times = reader.times
                first_time = float(times[0])
                last_time = float(times[-1])
            if math.isfinite(first_time) and math.isfinite(last_time):
                result["trajectory_start_ps"] = min(first_time, last_time)
                result["trajectory_end_ps"] = max(first_time, last_time)
            if start is not None or end is not None:
                outside: list[str] = []
                if start is not None and start < result["trajectory_start_ps"]:
                    outside.append(
                        f"起始 {start:g} ps 早于首帧 "
                        f"{result['trajectory_start_ps']:g} ps"
                    )
                if end is not None and end > result["trajectory_end_ps"]:
                    outside.append(
                        f"结束 {end:g} ps 晚于末帧 "
                        f"{result['trajectory_end_ps']:g} ps"
                    )
                if outside:
                    result["warning"] = (
                        "所选时间范围部分超出轨迹，GROMACS 将使用实际重叠区间："
                        + "；".join(outside)
                    )
                if total <= 1:
                    selected = int(
                        (start is None or first_time >= start)
                        and (end is None or first_time <= end)
                    )
                else:
                    dt = float(getattr(reader, "dt", 0.0) or 0.0)
                    if not math.isfinite(dt) or dt <= 0:
                        dt = abs(last_time - first_time) / (total - 1)
                    if not math.isfinite(dt) or dt <= 0:
                        raise ValueError("trajectory has no usable positive time step")
                    lower = max(first_time, start if start is not None else first_time)
                    upper = min(last_time, end if end is not None else last_time)
                    first_index = max(
                        0, math.ceil((lower - first_time) / dt - 1e-9)
                    )
                    last_index = min(
                        total - 1,
                        math.floor((upper - first_time) / dt + 1e-9),
                    )
                    selected = max(0, last_index - first_index + 1)
            if selected == 0:
                observed = (
                    f"{result['trajectory_start_ps']:g}–"
                    f"{result['trajectory_end_ps']:g} ps"
                    if result["trajectory_start_ps"] is not None
                    and result["trajectory_end_ps"] is not None
                    else "未知"
                )
                raise StandaloneAnalysisError(
                    "所选分析时间范围内没有轨迹帧；"
                    f"轨迹可用时间范围为 {observed}。"
                )
        stride = (
            1
            if target == 0
            else max(1, math.ceil(selected / max(1, target)))
        )
        result.update({
            "mode": "capped" if stride > 1 else "full",
            "original_total_frames": total,
            "original_frames": total,
            "selected_interval_frames": selected,
            "frame_stride": stride,
            "estimated_analyzed_frames": math.ceil(selected / stride) if selected else 0,
        })
    except StandaloneAnalysisError:
        raise
    except Exception as exc:  # full-frame fallback preserves correctness
        result["warning"] = (
            "无法预读所选时间范围内的轨迹帧数，已回退为全帧分析；"
            "起止时间仍会传给 GROMACS：" + str(exc)
        )
    finally:
        if reader is not None:
            try:
                reader.close()
            except Exception:
                pass
    if cache_path is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(
                {"cache_key": cache_key, "sampling": result},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        os.replace(temporary, cache_path)
    return result


def _is_link_or_reparse_point(path: Path) -> bool:
    """Return whether a scan candidate redirects to another filesystem path."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        attributes = int(getattr(path.lstat(), "st_file_attributes", 0) or 0)
        reparse_flag = int(
            getattr(stat_module, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        )
        return bool(attributes & reparse_flag)
    except OSError:
        return False


def _is_within_scan_root(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _iter_candidate_files(
    paths: Sequence[Path],
    *,
    max_depth: int = DEFAULT_PROJECT_SCAN_DEPTH,
    max_directories: int = DEFAULT_PROJECT_SCAN_DIRECTORY_LIMIT,
) -> tuple[list[Path], dict[str, Any]]:
    """Scan only explicitly selected roots, with depth/link/work limits."""
    files: list[Path] = []
    selected_roots: list[str] = []
    scanned_directories = 0
    skipped_symlinks = 0
    permission_errors = 0
    truncated = False
    depth_limit = max(0, min(20, int(max_depth)))
    directory_limit = max(1, int(max_directories))
    for raw in paths:
        selected_path = Path(raw).expanduser()
        try:
            if _is_link_or_reparse_point(selected_path):
                skipped_symlinks += 1
                continue
        except OSError:
            permission_errors += 1
            continue
        path = selected_path.resolve()
        if path.is_dir():
            selected_roots.append(str(path))
            queue = deque([(path, 0)])
            visited: set[str] = set()
            while queue:
                if scanned_directories >= directory_limit:
                    truncated = True
                    break
                directory, depth = queue.popleft()
                key = os.path.normcase(str(directory))
                if key in visited:
                    continue
                visited.add(key)
                scanned_directories += 1
                try:
                    with os.scandir(directory) as entries:
                        ordered = sorted(entries, key=lambda item: item.name.casefold())
                except (OSError, PermissionError):
                    permission_errors += 1
                    continue
                for entry in ordered:
                    try:
                        candidate = Path(entry.path)
                        if entry.is_symlink() or _is_link_or_reparse_point(candidate):
                            skipped_symlinks += 1
                            continue
                        resolved_candidate = candidate.resolve()
                        if not _is_within_scan_root(resolved_candidate, path):
                            skipped_symlinks += 1
                            continue
                        if entry.is_file(follow_symlinks=False):
                            if candidate.suffix.lower() in PROJECT_SCAN_SUFFIXES:
                                files.append(resolved_candidate)
                        elif entry.is_dir(follow_symlinks=False) and depth < depth_limit:
                            queue.append((resolved_candidate, depth + 1))
                    except OSError:
                        permission_errors += 1
            if truncated:
                break
        elif path.is_file():
            files.append(path)
    files = list(dict.fromkeys(files))
    return files, {
        "mode": "manual-selected-paths-only",
        "selected_roots": selected_roots,
        "max_depth": depth_limit,
        "max_directories": directory_limit,
        "scanned_directories": scanned_directories,
        "matched_files": len(files),
        "skipped_symlinks": skipped_symlinks,
        "permission_errors": permission_errors,
        "truncated": truncated,
        "parent_scan": False,
        "background_scan": False,
    }


def scan_candidate_files(
    paths: Sequence[Path],
    *,
    max_depth: int = DEFAULT_PROJECT_SCAN_DEPTH,
    max_directories: int = DEFAULT_PROJECT_SCAN_DIRECTORY_LIMIT,
) -> tuple[list[Path], dict[str, Any]]:
    """Return only candidates inside explicitly selected roots.

    This public compatibility boundary deliberately delegates to the existing
    bounded scanner so legacy single-input discovery and multi-dataset
    discovery cannot drift into different scan scopes.
    """
    return _iter_candidate_files(
        paths,
        max_depth=max_depth,
        max_directories=max_directories,
    )


def detect_ligand_resnames(
    coordinates: Path,
    *,
    include_resnames: Sequence[str] | None = None,
    exclude_resnames: Sequence[str] | None = None,
) -> list[str]:
    """Return candidate ligand/cofactor residue names.

    Common buffers and crystallization additives are excluded by default.
    ``include_resnames`` is an explicit user override.  Cofactors are not part
    of the exclusion set because they can be genuine analysis targets.
    """
    included = {
        str(name).strip().upper()
        for name in include_resnames or []
        if str(name).strip()
    }
    known = (
        AMINO_ACIDS | NUCLEIC_ACIDS | WATERS | IONS | BUFFERS
        | SOLUTION_COMPONENT_ALIASES
    )
    known |= {
        str(name).strip().upper()
        for name in exclude_resnames or []
        if str(name).strip()
    }
    known -= included
    seen: list[str] = []
    try:
        atoms, _box = parse_gro(coordinates)
    except (OSError, ValueError, IndexError):
        return []
    for atom in atoms:
        name = str(atom.get("resname", "")).strip().upper()
        if name and name not in known and name not in seen:
            seen.append(name)
    return seen


def resolve_primary_ligand_resname(inputs: AnalysisInputs | Any) -> str | None:
    """Resolve one primary ligand from the selected ligand residue names."""

    ligands = tuple(dict.fromkeys(
        str(item).strip().upper()
        for item in getattr(inputs, "ligand_resnames", ())
        if str(item).strip()
    ))
    raw = getattr(inputs, "primary_ligand_resname", None)
    primary = str(raw).strip().upper() if raw is not None else ""
    if not primary:
        return ligands[0] if ligands else None
    if primary not in ligands:
        available = ", ".join(ligands) or "无"
        raise StandaloneAnalysisError(
            f"主配体 {primary} 不属于当前已选配体；可选值：{available}。"
        )
    return primary


def discover_inputs(
    paths: Sequence[Path],
    *,
    include_ligand_resnames: Sequence[str] | None = None,
    max_depth: int = DEFAULT_PROJECT_SCAN_DEPTH,
    max_directories: int = DEFAULT_PROJECT_SCAN_DIRECTORY_LIMIT,
) -> AnalysisInputs:
    """Classify a set of files (or a project directory) into analysis inputs.

    Picks the first file of each kind, prefers a ``.xtc`` over ``.trr`` and warns
    about ambiguity or missing/duplicate kinds so problems surface before any run.
    """
    result = AnalysisInputs()
    trajectories: list[Path] = []
    topologies: list[Path] = []
    coordinates: list[Path] = []
    energies: list[Path] = []
    indices: list[Path] = []
    support: dict[str, list[Path]] = {
        "top": [], "itp": [], "log": [], "mdp": [], "cpt": [],
        "xvg": [], "dat": [], "csv": [],
    }
    files, scan_summary = scan_candidate_files(
        paths, max_depth=max_depth, max_directories=max_directories,
    )
    direct_files = {
        Path(path).expanduser().resolve()
        for path in paths if Path(path).expanduser().is_file()
    }
    result.selected_roots = list(scan_summary["selected_roots"])
    result.scan_summary = scan_summary
    for path in files:
        suffix = path.suffix.lower()
        if suffix in TOPOLOGY_SUFFIXES:
            topologies.append(path)
        elif suffix in TRAJECTORY_SUFFIXES:
            trajectories.append(path)
        elif suffix in COORDINATE_SUFFIXES:
            coordinates.append(path)
        elif suffix in ENERGY_SUFFIXES:
            energies.append(path)
        elif suffix in INDEX_SUFFIXES:
            indices.append(path)
        elif suffix.lstrip(".") in support:
            support[suffix.lstrip(".")].append(path)

    def preference(path: Path, preferred_suffix: str = "") -> tuple[int, int, str]:
        normalized = path.as_posix().lower()
        name = path.name.lower()
        score = 0
        if path in direct_files:
            score -= 1000
        if "/09_md/" in normalized or "\\09_md\\" in str(path).lower():
            score -= 50
        if name.startswith("md.") or name.startswith("md_"):
            score -= 20
        if "benchmark" in normalized:
            score += 80
        if "equil" in normalized or "/07_nvt/" in normalized or "/08_npt/" in normalized:
            score += 30
        if preferred_suffix and path.suffix.lower() == preferred_suffix:
            score -= 5
        return score, len(path.parts), normalized

    if topologies:
        topologies.sort(key=preference)
        result.topology = topologies[0]
        result.candidates["TPR"] = list(topologies)
        if len(topologies) > 1:
            result.warnings.append(
                f"发现多个 .tpr，使用 {topologies[0].name}；其余忽略：{[p.name for p in topologies[1:]]}"
            )
    # Prefer .xtc (compressed) over .trr when both are present.
    # Compressed XTC is the normal analysis trajectory and remains preferred
    # over a much larger TRR when both describe the same run.
    trajectories.sort(key=lambda p: (
        p not in direct_files,
        p.suffix.lower() != ".xtc",
        preference(p),
    ))
    if trajectories:
        result.trajectory = trajectories[0]
        result.candidates["轨迹"] = list(trajectories)
        if len(trajectories) > 1:
            result.warnings.append(
                f"发现多个轨迹，使用 {trajectories[0].name}；其余忽略：{[p.name for p in trajectories[1:]]}"
            )
    if coordinates:
        coordinates.sort(key=preference)
        result.coordinates = coordinates[0]
        result.candidates["坐标"] = list(coordinates)
    if energies:
        energies.sort(key=preference)
        result.energy = energies[0]
        result.candidates["EDR"] = list(energies)
    if indices:
        indices.sort(key=preference)
        result.index = indices[0]
        result.candidates["NDX"] = list(indices)
    result.support_files = {
        key: sorted(values, key=preference) for key, values in support.items() if values
    }

    if result.coordinates is not None:
        result.ligand_resnames = detect_ligand_resnames(
            result.coordinates,
            include_resnames=include_ligand_resnames,
        )
        result.primary_ligand_resname = (
            result.ligand_resnames[0] if result.ligand_resnames else None
        )
    if result.topology is None:
        result.warnings.append("未找到拓扑文件（.tpr）；GROMACS 分析需要它。")
    if result.trajectory is None and result.coordinates is None:
        result.warnings.append("未找到轨迹（.xtc/.trr）或坐标（.gro）。")
    if result.energy is None:
        result.warnings.append("未找到能量文件（.edr）；将跳过温度/压力/密度/能量提取。")
    if scan_summary.get("truncated"):
        result.warnings.append(
            f"所选项目目录达到 {scan_summary['max_directories']} 个目录的扫描上限；"
            "没有继续扩大范围，也没有扫描父目录或其他磁盘。"
        )
    if scan_summary.get("permission_errors"):
        result.warnings.append(
            f"所选项目内有 {scan_summary['permission_errors']} 个目录/文件无法读取；"
            "未尝试到项目外查找替代文件。"
        )

    log_files = result.support_files.get("log", [])
    log_tail = ""
    for log_path in log_files[:5]:
        try:
            with log_path.open("rb") as handle:
                size = log_path.stat().st_size
                if size > 256 * 1024:
                    handle.seek(size - 256 * 1024)
                log_tail += "\n" + handle.read().decode("utf-8", "replace")
        except OSError:
            continue
    if re.search(r"fatal error|segmentation fault|terminated abnormally", log_tail, re.I):
        result.project_status = "检测到异常终止记录；已有有效轨迹时仍可分析"
    elif re.search(r"finished mdrun|writing final coordinates|finished simulation", log_tail, re.I):
        result.project_status = "生产模拟日志显示正常完成，可分析"
    elif result.topology is not None and result.trajectory is not None:
        result.project_status = "存在 TPR 与轨迹，可分析；未确认生产模拟正常结束"
    elif result.topology is not None or result.trajectory is not None:
        result.project_status = "项目部分完成或输入不完整"
    else:
        result.project_status = "未识别到可分析的生产输入"
    return result


def normalize_selection(selection: Sequence[str]) -> list[str]:
    """Expand preset names and keep only recognised analysis flags, de-duplicated."""
    chosen: list[str] = []
    for item in selection:
        key = str(item).strip().lower()
        if key in PRESETS:
            chosen.extend(PRESETS[key])
        elif key in ALL_ANALYSES:
            chosen.append(key)
    ordered = [name for name in ALL_ANALYSES if name in set(chosen)]
    return ordered


def selection_to_options(selection: Sequence[str], *, start_ns: float = 0.0,
                         end_ns: float | None = None) -> dict[str, Any]:
    """Turn a selection into the options mapping run_standard_analyses expects."""
    chosen = set(normalize_selection(selection))
    options: dict[str, Any] = {name: (name in chosen) for name in ALL_ANALYSES}
    options["start_time_ns"] = float(start_ns)
    options["end_time_ns"] = None if end_ns is None else float(end_ns)
    return options


def estimate_analysis_command_count(
    inputs: AnalysisInputs,
    selection: Sequence[str],
    *,
    generate_complex_only: bool = False,
    batch_distance: bool = True,
    batch_contacts: bool = True,
    include_capability_probe: bool = True,
    multimer_mode: bool = False,
) -> int:
    """Estimate GROMACS subprocess count for progress/ETA presentation.

    Optional compatibility fallbacks can add commands at runtime, so this is a
    deliberately conservative estimate rather than a scientific result.
    Post-processing and report generation are represented by separate GUI
    phases and are not included here.
    """
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体分析选项必须是布尔值。")
    chosen = set(normalize_selection(selection))
    # Per-residue ligand groups replace the duplicate aggregate Ligand group.
    ligand_groups = len(inputs.ligand_resnames)
    chain_rmsd_groups = 0
    chain_rmsf_groups = 0
    ligand_component_groups = 0
    if multimer_mode and inputs.topology is not None:
        contract = inspect_tpr_multimer(inputs.topology, inputs.ligand_resnames)
        if contract.source != "unavailable":
            chain_rmsd_groups = len(contract.protein_backbone_groups)
            chain_rmsf_groups = len(contract.protein_groups)
            ligand_component_groups = len(contract.ligand_groups)
    # center, nojump, fit, PBC-neutral reference, possible shared heavy sample,
    # and the optional complex-only export.
    count = 5 + int(multimer_mode) + int(bool(generate_complex_only))
    if include_capability_probe:
        count += 16  # --version plus version-specific analysis help probes
    if inputs.coordinates is None or inputs.coordinates.suffix.lower() != ".gro":
        count += 1  # export the first frame for index construction
    if "rmsd" in chosen:
        count += 3 + ligand_groups
        if multimer_mode:
            count += 1 + chain_rmsd_groups + ligand_component_groups
    if "rmsf" in chosen:
        count += 2 + ligand_groups
        if multimer_mode:
            count += chain_rmsf_groups + ligand_component_groups
    if "gyration" in chosen:
        count += 2
    if "hbond" in chosen:
        count += ligand_groups
    if "distance" in chosen:
        count += 1 if batch_distance and ligand_groups > 1 else ligand_groups
    if "contacts" in chosen:
        count += 1 if batch_contacts and ligand_groups > 1 else ligand_groups
    if "sasa" in chosen:
        count += 2 + ligand_groups
    if "secondary_structure" in chosen:
        count += 1
    if inputs.energy is not None:
        count += 8
    if "pca" in chosen:
        count += 2
    if "clustering" in chosen:
        count += 1
    if "dccm" in chosen:
        count += 1
    if "residue_contact_matrix" in chosen:
        count += 1
    return max(1, count)


def estimate_analysis_operation_plan(
    inputs: AnalysisInputs,
    selection: Sequence[str],
    *,
    generate_complex_only: bool = False,
    batch_distance: bool = True,
    batch_contacts: bool = True,
    include_capability_probe: bool = True,
    multimer_mode: bool = False,
) -> list[str]:
    """Return a runtime-weighted command plan for progress and ETA estimation.

    GROMACS commands have very different costs: a ``help`` probe usually takes
    less than a second while receptor/complex SASA or ``mdmat`` can take minutes.
    Keeping the operation labels separate from the numeric command estimate lets
    the GUI show a useful ETA without changing the scientific workflow.
    """
    chosen = set(normalize_selection(selection))
    ligand_groups = len(inputs.ligand_resnames)
    chain_rmsd_groups = 0
    chain_rmsf_groups = 0
    ligand_component_groups = 0
    if multimer_mode and inputs.topology is not None:
        contract = inspect_tpr_multimer(inputs.topology, inputs.ligand_resnames)
        if contract.source != "unavailable":
            chain_rmsd_groups = len(contract.protein_backbone_groups)
            chain_rmsf_groups = len(contract.protein_groups)
            ligand_component_groups = len(contract.ligand_groups)
    operations: list[str] = []
    if inputs.coordinates is None or inputs.coordinates.suffix.lower() != ".gro":
        operations.append("trjconv:coordinate")
    if include_capability_probe:
        operations.extend(["--version", *(["help"] * 15)])
    operations.extend([
        "trjconv:pbc", "trjconv:pbc", "trjconv:pbc",
        "trjconv:reference", "trjconv:heavy",
    ])
    if multimer_mode:
        operations.append("trjconv:pbc")
    if generate_complex_only:
        operations.append("trjconv:complex")
    if "rmsd" in chosen:
        operations.extend(["rms"] * (3 + ligand_groups))
        if multimer_mode:
            operations.extend([
                "rms",
                *(["rms"] * chain_rmsd_groups),
                *(["rms"] * ligand_component_groups),
            ])
    if "rmsf" in chosen:
        operations.extend(["rmsf"] * (2 + ligand_groups))
        if multimer_mode:
            operations.extend(
                ["rmsf"] * (chain_rmsf_groups + ligand_component_groups)
            )
    if "gyration" in chosen:
        operations.extend(["gyrate"] * 2)
    if "hbond" in chosen:
        operations.extend(["hbond"] * ligand_groups)
    if "distance" in chosen:
        operations.extend(
            ["distance"] * (1 if batch_distance and ligand_groups > 1 else ligand_groups)
        )
    if "contacts" in chosen:
        operations.extend(
            ["mindist"] * (1 if batch_contacts and ligand_groups > 1 else ligand_groups)
        )
    if "sasa" in chosen:
        operations.extend(["sasa:large", "sasa:large"])
        operations.extend(["sasa:ligand"] * ligand_groups)
    if "secondary_structure" in chosen:
        operations.append("dssp")
    if inputs.energy is not None:
        operations.extend(["energy"] * 8)
    if "pca" in chosen:
        operations.extend(["covar", "anaeig"])
    if "clustering" in chosen:
        operations.append("cluster")
    if "dccm" in chosen:
        operations.append("covar")
    if "residue_contact_matrix" in chosen:
        operations.append("mdmat")
    return operations or ["analysis"]


def analysis_operation_weight(command: Sequence[str] | str) -> float:
    """Return a relative runtime weight for a GROMACS operation.

    The weights are deliberately coarse and are calibrated by real command
    durations during each run.  They model the large cost differences observed
    in user logs without pretending that command count equals elapsed time.
    """
    if isinstance(command, str):
        label = command.strip().lower()
        argv = [label]
        operation = label.split(":", 1)[0]
    else:
        argv = [str(item) for item in command]
        operation = (argv[1] if len(argv) > 1 else Path(argv[0]).name).lower()
        label = operation
    joined = " ".join(argv).lower()
    if operation in {"--version", "version", "help", "-h", "--help"}:
        return 0.02
    if operation == "trjconv":
        if ":reference" in label or " -dump " in f" {joined} ":
            return 0.10
        if ":heavy" in label or " -skip " in f" {joined} ":
            return 1.20
        if ":complex" in label or "complex_only" in joined:
            return 2.0
        return 4.0
    if operation == "sasa":
        if ":ligand" in label or 'group "ligand_' in joined:
            return 1.0
        return 10.0
    weights = {
        "rms": 1.0,
        "rmsf": 1.0,
        "gyrate": 1.0,
        "hbond": 0.5,
        "distance": 1.0,
        "mindist": 1.0,
        "dssp": 2.0,
        "do_dssp": 2.0,
        "energy": 0.15,
        "covar": 4.0,
        "anaeig": 2.0,
        "cluster": 6.0,
        "mdmat": 12.0,
        "postprocess": 8.0,
        "animation": 16.0,
    }
    return weights.get(operation, 1.0)


def _analysis_cache_signature(
    inputs: AnalysisInputs,
    selection: Sequence[str],
    *,
    start_ns: float,
    end_ns: float | None,
    gmx: str,
    max_analysis_frames: int,
    analysis_cpu_threads: int,
    generate_complex_only: bool,
    animation_max_frames: int,
    animation_fps: int,
    language: str,
    multimer_mode: bool,
    aggregate_fingerprint: str | None,
) -> tuple[str, dict[str, Any]]:
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体分析选项必须是布尔值。")
    input_paths = [
        path for path in (
            inputs.topology, inputs.trajectory, inputs.coordinates,
            inputs.energy, inputs.index,
        ) if path is not None
    ]
    executable = Path(gmx).expanduser()
    if not executable.is_file():
        located = shutil.which(gmx)
        executable = Path(located) if located else executable
    payload: dict[str, Any] = {
        "schema_version": ANALYSIS_CACHE_SCHEMA,
        "autogmx_version": __version__,
        "inputs": output_fingerprints(input_paths),
        "gromacs_executable": output_fingerprints([executable])[0],
        "selected_analyses": list(normalize_selection(selection)),
        "start_ns": float(start_ns),
        "end_ns": None if end_ns is None else float(end_ns),
        "max_analysis_frames": max(0, int(max_analysis_frames)),
        "analysis_cpu_threads": max(0, int(analysis_cpu_threads)),
        "generate_complex_only": bool(generate_complex_only),
        "animation_max_frames": int(animation_max_frames),
        "animation_fps": int(animation_fps),
        "language": str(language),
        "primary_ligand_resname": resolve_primary_ligand_resname(inputs),
        "multimer_mode": multimer_mode,
        "aggregate_group": "Multimer_Aggregate" if multimer_mode else None,
        "aggregate_fingerprint": (
            str(aggregate_fingerprint) if multimer_mode else None
        ),
        "pbc_pipeline": (
            MULTIMER_PBC_PIPELINE
            if multimer_mode
            else "whole-center -> nojump -> Backbone rot+trans fit"
        ),
    }
    return fingerprint(payload), payload


def _load_complete_analysis_cache(
    output_dir: Path,
    signature: str,
    signature_payload: Mapping[str, Any],
) -> dict[str, Any] | None:
    manifest_path = output_dir / ".analysis_cache" / "analysis_manifest.json"
    summary_path = output_dir / "analysis_summary.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            manifest.get("schema_version") != ANALYSIS_CACHE_SCHEMA
            or manifest.get("signature") != signature
            or manifest.get("signature_payload") != dict(signature_payload)
        ):
            return None
        recorded = list(manifest.get("output_fingerprints") or [])
        output_paths = [Path(str(item["path"])) for item in recorded]
        if summary_path.resolve() not in {
            path.expanduser().resolve() for path in output_paths
        }:
            return None
        if output_fingerprints(output_paths) != recorded:
            return None
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        if not isinstance(summary, dict):
            return None
        if summary.get("cache_signature") != signature:
            return None
        for key in (
            "multimer_mode", "aggregate_group", "aggregate_fingerprint",
            "pbc_pipeline",
        ):
            if summary.get(key) != signature_payload.get(key):
                return None
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    summary["cache_hit"] = True
    summary["cache_manifest"] = str(manifest_path)
    summary["summary_json"] = str(summary_path)
    return summary


def _summary_output_paths(summary: dict[str, Any]) -> list[Path]:
    paths: list[Path] = []

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            for child in value.values():
                collect(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                collect(child)
        elif isinstance(value, str):
            candidate = Path(value)
            if candidate.is_file():
                paths.append(candidate.resolve())

    for key in (
        "sampling_record", "analysis_plan", "produced", "plots", "csv_files",
        "free_energy_basins", "trajectory_animation", "report",
    ):
        collect(summary.get(key))
    return list(dict.fromkeys(paths))


def _write_analysis_cache(
    output_dir: Path,
    signature: str,
    signature_payload: dict[str, Any],
    summary: dict[str, Any],
) -> Path:
    cache_dir = output_dir / ".analysis_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = cache_dir / "analysis_manifest.json"
    payload = {
        "schema_version": ANALYSIS_CACHE_SCHEMA,
        "signature": signature,
        "signature_payload": signature_payload,
        "output_fingerprints": output_fingerprints([
            *_summary_output_paths(summary),
            (output_dir / "analysis_summary.json").resolve(),
        ]),
        "summary": str((output_dir / "analysis_summary.json").resolve()),
        "policy": (
            "Exact signature match reuses the complete result. Partial cache hits reuse "
            "validated command/preprocessing outputs and regenerate missing downstream files."
        ),
    }
    temporary = manifest_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, manifest_path)
    return manifest_path


class AnalysisProgressRunner:
    """Add command-level progress and measured, weighted ETA events."""

    def __init__(
        self,
        runner: Any,
        estimated_total: int,
        progress: Callable[[str, int, int], None],
        *,
        operation_plan: Sequence[str] | None = None,
        timing: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.runner = runner
        self.estimated_total = max(1, int(estimated_total))
        self.completed = 0
        self.progress = progress
        self.timing = timing
        self.operation_plan = list(operation_plan or [])
        self._weighted = operation_plan is not None
        self.completed_work = 0.0
        self.postprocess_work = analysis_operation_weight("postprocess")
        planned_work = sum(analysis_operation_weight(item) for item in self.operation_plan)
        self.total_work = max(1.0, planned_work + self.postprocess_work)
        self._unit_seconds: deque[float] = deque(maxlen=30)

    def _eta_payload(
        self,
        *,
        event: str,
        operation: str,
        weight: float = 0.0,
        duration_seconds: float | None = None,
    ) -> dict[str, Any]:
        unit_seconds = median(self._unit_seconds) if self._unit_seconds else None
        remaining_work = max(0.0, self.total_work - self.completed_work)
        sample_count = len(self._unit_seconds)
        confidence = "high" if sample_count >= 6 else ("medium" if sample_count >= 3 else "low")
        return {
            "event": event,
            "operation": operation,
            "weight": float(weight),
            "duration_seconds": duration_seconds,
            "completed_work": self.completed_work,
            "total_work": self.total_work,
            "remaining_work": remaining_work,
            "unit_seconds": unit_seconds,
            "remaining_seconds": (
                None if unit_seconds is None else remaining_work * unit_seconds
            ),
            "sample_count": sample_count,
            "confidence": confidence,
            "recorded_monotonic": time.monotonic(),
        }

    def _emit_timing(self, **kwargs: Any) -> None:
        if self.timing is not None:
            self.timing(self._eta_payload(**kwargs))

    def begin_postprocessing(self, phase: str = "postprocess") -> None:
        """Discard unrun command estimates and start the measured tail phase."""
        reserve = analysis_operation_weight(phase)
        self.total_work = self.completed_work + reserve
        self._emit_timing(event="phase", operation=phase, weight=reserve)

    def run(self, command: Sequence[str], **kwargs: Any) -> Any:
        argv = [str(item) for item in command]
        operation = argv[1] if len(argv) > 1 else Path(argv[0]).name
        weight = analysis_operation_weight(argv)
        started = time.monotonic()
        self._emit_timing(event="started", operation=operation, weight=weight)
        progress_done = self.completed_work if self._weighted else self.completed
        progress_total = self.total_work if self._weighted else self.estimated_total
        self.progress(
            f"正在执行 GROMACS {operation}",
            progress_done,
            progress_total,
        )
        try:
            return self.runner.run(command, **kwargs)
        finally:
            duration = max(0.0, time.monotonic() - started)
            self.completed += 1
            if self._weighted:
                self.completed_work += weight
                if self.completed_work > self.total_work - self.postprocess_work:
                    self.total_work = self.completed_work + self.postprocess_work
                if weight >= 0.5 and duration >= 0.25:
                    self._unit_seconds.append(duration / weight)
            displayed_total = max(self.estimated_total, self.completed)
            self.progress(
                f"GROMACS {operation} 已结束（{self.completed}/{displayed_total}）",
                self.completed_work if self._weighted else self.completed,
                self.total_work if self._weighted else displayed_total,
            )
            self._emit_timing(
                event="finished",
                operation=operation,
                weight=weight,
                duration_seconds=duration,
            )

    def raise_if_cancelled(self) -> None:
        check = getattr(self.runner, "raise_if_cancelled", None)
        if callable(check):
            check()


def export_xvg_to_csv(xvg: Path, csv_path: Path) -> Path | None:
    """Convert a GROMACS XVG table into a CSV with a header row."""
    try:
        data = read_xvg(Path(xvg))
    except (OSError, ValueError):
        return None
    columns = data["columns"]
    if not columns:
        return None
    header = [data.get("xlabel") or "x"]
    for index in range(1, len(columns)):
        header.append(data["legends"].get(index - 1, f"series{index}"))
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = _csv.writer(handle)
        writer.writerow(header)
        for row in zip(*columns):
            writer.writerow(row)
    return csv_path


def resolve_coordinates(inputs: AnalysisInputs, output_dir: Path, gmx: str,
                        runner: CommandRunner) -> Path:
    """Return a GRO for index building: use a supplied .gro, else dump frame 0."""
    if inputs.coordinates is not None and inputs.coordinates.suffix.lower() == ".gro":
        return inputs.coordinates
    if inputs.topology is None or inputs.trajectory is None:
        raise StandaloneAnalysisError("需要 .gro，或同时提供 .tpr 与轨迹以导出首帧坐标。")
    output_dir.mkdir(parents=True, exist_ok=True)
    frame = output_dir / "frame0.gro"
    runner.run(
        [gmx, "trjconv", "-s", str(inputs.topology), "-f", str(inputs.trajectory),
         "-o", str(frame), "-dump", "0"],
        cwd=output_dir, stdin="0\n",  # group 0 = System
        required_inputs=[inputs.topology, inputs.trajectory], expected_outputs=[frame],
    )
    return frame


_CANONICAL_INDEX_GROUPS = frozenset({
    "System",
    "Solute",
    "Solvent_and_ions",
    "Receptor",
    "Protein",
    "Backbone",
    "C-alpha",
    "Nucleic",
    "Ligand",
    "Complex",
    "All_Ligands",
    "Selected_Complex",
    "Multimer_Aggregate",
})


def _is_canonical_index_group(name: str, ligand_groups: set[str]) -> bool:
    return (
        name in _CANONICAL_INDEX_GROUPS
        or name in ligand_groups
        or re.fullmatch(r"Protein_Chain_\d+(?:_Backbone)?", name) is not None
        or re.fullmatch(r"Ligand_Component_\d+", name) is not None
    )


def write_augmented_analysis_index(
    inputs: AnalysisInputs | Any,
    coordinates: Path,
    output_index: Path,
    *,
    solvent_resnames: Sequence[str] | None = None,
    allow_empty_solvent: bool = False,
    multimer_required: bool = False,
) -> dict[str, int | None]:
    """Write a run-owned index augmented with TPR-derived multimer groups.

    A supplied NDX is only read.  Its custom groups are preserved, while all
    canonical analysis groups are regenerated from the current coordinates and
    TPR.  If the supplied file already names ``Multimer_Aggregate``, its exact
    membership must agree with the topology-derived union before the run-owned
    copy is written.
    """

    if type(multimer_required) is not bool:
        raise ValueError("multimer_required must be a boolean")
    ligand_resnames = tuple(str(item) for item in getattr(inputs, "ligand_resnames", ()))
    primary_ligand_resname = resolve_primary_ligand_resname(inputs)
    ligand_residue_groups = {
        f"Ligand_{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}": [name]
        for name in ligand_resnames
    }
    user_groups: dict[str, list[int]] = {}
    supplied_index = getattr(inputs, "index", None)
    if supplied_index is not None:
        supplied_path = Path(supplied_index).expanduser().resolve()
        if supplied_path.is_file():
            user_groups = read_index_atom_groups(supplied_path)

    extra_atom_groups = {
        name: indices
        for name, indices in user_groups.items()
        if not _is_canonical_index_group(name, set(ligand_residue_groups))
    }
    topology_path = getattr(inputs, "topology", None)
    topology_contract = None
    if topology_path is not None:
        topology_contract = inspect_tpr_multimer(
            Path(topology_path), ligand_resnames,
        )

    topology_error: ValueError | None = None
    topology_warning = (
        topology_contract.warning if topology_contract is not None else None
    )
    if topology_contract is not None and topology_contract.source != "unavailable":
        try:
            topology_contract.validate_for_multimer()
        except ValueError as exc:
            topology_error = exc
            topology_contract = None
    elif topology_contract is not None:
        topology_contract = None

    if multimer_required and topology_contract is None:
        reason = str(
            topology_error or topology_warning or "TPR multimer topology is unavailable"
        )
        raise ValueError(
            "Multimer_Aggregate is required but cannot be built safely: " + reason
        )

    supplied_aggregate = user_groups.get("Multimer_Aggregate")
    if supplied_aggregate is not None:
        if topology_contract is None:
            raise ValueError(
                "用户 NDX 包含 Multimer_Aggregate，但无法从 TPR 验证其成员。"
            )
        expected_membership = tuple(sorted(set(topology_contract.aggregate_indices)))
        supplied_membership = tuple(sorted(set(int(item) for item in supplied_aggregate)))
        if supplied_membership != expected_membership:
            raise ValueError(
                "用户 NDX 的 Multimer_Aggregate 与 TPR 推导成员不一致。"
            )

    if topology_contract is not None:
        atom_count = len(parse_gro(Path(coordinates))[0])
        out_of_range = [
            index for index in topology_contract.aggregate_indices
            if index > atom_count
        ]
        if out_of_range:
            raise ValueError(
                "TPR 推导的 Multimer_Aggregate 超出当前坐标原子范围；"
                "请确认 TPR 与坐标属于同一体系。"
            )
        for group in (
            *topology_contract.protein_groups,
            *topology_contract.protein_backbone_groups,
            *topology_contract.ligand_groups,
        ):
            extra_atom_groups[group.name] = list(group.atom_indices)
        extra_atom_groups["Multimer_Aggregate"] = list(
            topology_contract.aggregate_indices
        )

    if primary_ligand_resname is not None:
        atoms, _box = parse_gro(Path(coordinates))
        if not any(
            str(atom.get("resname", "")).strip().upper()
            == primary_ligand_resname
            for atom in atoms
        ):
            raise StandaloneAnalysisError(
                f"主配体 {primary_ligand_resname} 在当前坐标中没有原子。"
            )

    return write_analysis_index(
        Path(coordinates),
        Path(output_index),
        extra_residue_groups=ligand_residue_groups,
        extra_atom_groups=extra_atom_groups,
        extra_solvent_residue_names=list(solvent_resnames or ()),
        complex_ligand_residue_names=(
            [primary_ligand_resname]
            if primary_ligand_resname is not None else []
        ),
        allow_empty_solvent=allow_empty_solvent,
    )


def run_standalone_analysis(
    inputs: AnalysisInputs,
    output_dir: Path,
    selection: Sequence[str],
    *,
    start_ns: float = 0.0,
    end_ns: float | None = None,
    gmx: str = "gmx",
    runner: CommandRunner | None = None,
    solvent_resnames: Sequence[str] | None = None,
    language: str = "zh",
    progress: Callable[[str], None] | None = None,
    animation_max_frames: int = 180,
    animation_fps: int = 20,
    animation_progress: Callable[[str, int, int], None] | None = None,
    max_analysis_frames: int = 5000,
    analysis_cpu_threads: int = 0,
    generate_complex_only: bool = False,
    multimer_mode: bool = False,
) -> dict[str, Any]:
    """Run the selected analyses on external files and export CSV/plots + a summary.

    Returns a JSON-serialisable dict with produced files, per-file CSVs, plot
    paths, the free-energy basins (if PCA + basins were selected), warnings and a
    machine-readable list of what ran.
    """
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体分析选项必须是布尔值。")
    inputs.primary_ligand_resname = resolve_primary_ligand_resname(inputs)
    ok, problems = inputs.runnable()
    if not ok:
        raise StandaloneAnalysisError("；".join(problems))

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    runner = runner or CommandRunner(output_dir / "logs")

    def note(message: str) -> None:
        check = getattr(runner, "raise_if_cancelled", None)
        if callable(check):
            check()
        if progress is not None:
            progress(message)

    chosen = normalize_selection(selection)
    if end_ns is not None and float(start_ns) >= float(end_ns):
        raise StandaloneAnalysisError(
            f"分析起始时间 {float(start_ns):g} ns 必须早于"
            f"结束时间 {float(end_ns):g} ns。"
        )
    start_ps = max(0.0, float(start_ns) * 1000.0)
    end_ps = None if end_ns is None else float(end_ns) * 1000.0
    aggregate_group = "Multimer_Aggregate" if multimer_mode else None
    aggregate_fingerprint: str | None = None
    if multimer_mode:
        contract = inspect_tpr_multimer(
            Path(inputs.topology), inputs.ligand_resnames,  # type: ignore[arg-type]
        )
        try:
            contract.validate_for_multimer()
        except ValueError as exc:
            raise StandaloneAnalysisError(
                "多聚体分析无法构建 Multimer_Aggregate：" + str(exc)
            ) from exc
        aggregate_fingerprint = contract.aggregate_fingerprint
    cache_signature, cache_signature_payload = _analysis_cache_signature(
        inputs,
        chosen,
        start_ns=float(start_ns),
        end_ns=end_ns,
        gmx=gmx,
        max_analysis_frames=max_analysis_frames,
        analysis_cpu_threads=analysis_cpu_threads,
        generate_complex_only=generate_complex_only,
        animation_max_frames=animation_max_frames,
        animation_fps=animation_fps,
        language=language,
        multimer_mode=multimer_mode,
        aggregate_fingerprint=aggregate_fingerprint,
    )
    cached_summary = _load_complete_analysis_cache(
        output_dir, cache_signature, cache_signature_payload,
    )
    if cached_summary is not None:
        note(
            "分析缓存命中：输入指纹、分析项目、时间范围、采样、PBC/拟合、"
            "GROMACS 与 AutoGMX 版本全部一致，直接复用完整结果。"
        )
        note("完成。")
        return cached_summary
    options = selection_to_options(chosen, start_ns=start_ns, end_ns=end_ns)
    options["analysis_cpu_threads"] = max(0, int(analysis_cpu_threads))
    options["trajectory_preprocessed_time_range"] = True
    options["multimer_mode"] = multimer_mode
    options["aggregate_group"] = aggregate_group
    options["aggregate_fingerprint"] = aggregate_fingerprint
    options["pbc_pipeline"] = (
        MULTIMER_PBC_PIPELINE
        if multimer_mode
        else "whole-center -> nojump -> Backbone rot+trans fit"
    )

    note("准备坐标与索引…")
    coordinates = resolve_coordinates(inputs, output_dir / "preprocessed", gmx, runner)
    index = output_dir / "index.ndx"
    ligand_groups = {
        f"Ligand_{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}": [name]
        for name in inputs.ligand_resnames
    }
    groups = write_augmented_analysis_index(
        inputs,
        coordinates,
        index,
        solvent_resnames=solvent_resnames,
        multimer_required=multimer_mode,
    )

    sampling = choose_analysis_sampling(
        inputs.topology,  # type: ignore[arg-type]
        inputs.trajectory if inputs.trajectory is not None else coordinates,
        max_analysis_frames,
        start_ps=start_ps,
        end_ps=end_ps,
        cache_path=output_dir / ".analysis_cache" / "sampling.json",
    )
    sampling_path = output_dir / "analysis_sampling.json"
    sampling_path.write_text(
        json.dumps(sampling, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    if sampling.get("warning"):
        note(str(sampling["warning"]))
    elif int(sampling.get("frame_stride", 1)) > 1:
        note(
            "长轨迹自动加速："
            f"所选区间 {sampling['selected_interval_frames']:,} 帧中每 "
            f"{sampling['frame_stride']} 帧取 1 帧，预计分析 "
            f"{sampling['estimated_analyzed_frames']:,} 帧；时间范围保持完整。"
        )
    else:
        note("分析采样：使用全部轨迹帧。")

    note("检测当前 GROMACS 的分析命令能力…")
    capabilities_path = output_dir / "logs" / "gromacs_analysis_capabilities.json"
    capabilities = probe_analysis_features(
        gmx,
        runner,
        capabilities_path,
        cwd=output_dir / "logs",
    )
    options["gromacs_analysis_features"] = dict(
        capabilities.get("features") or {}
    )
    options["prefer_batch_distance"] = True
    options["prefer_batch_mindist"] = True
    options["gromacs_capabilities_record"] = str(capabilities_path)
    estimated_commands = estimate_analysis_command_count(
        inputs,
        chosen,
        generate_complex_only=generate_complex_only,
        batch_distance=bool(
            options["gromacs_analysis_features"].get("distance_selection_file")
            and options["gromacs_analysis_features"].get("distance_all_output")
        ),
        batch_contacts=bool(
            options["gromacs_analysis_features"].get("mindist_multiple_groups")
            and options["gromacs_analysis_features"].get("mindist_distance_output")
            and options["gromacs_analysis_features"].get("mindist_contact_output")
        ),
        multimer_mode=multimer_mode,
    )
    plan = build_analysis_plan(
        inputs=inputs.as_dict(),
        selected_analyses=chosen,
        ligand_groups=list(ligand_groups),
        time_range_ns={"start": float(start_ns), "end": end_ns},
        sampling=sampling,
        capabilities=capabilities,
        estimated_command_count=estimated_commands,
        generate_complex_only=bool(generate_complex_only),
    )
    plan.update({
        "multimer_mode": multimer_mode,
        "aggregate_group": aggregate_group,
        "aggregate_fingerprint": aggregate_fingerprint,
        "pbc_pipeline": options["pbc_pipeline"],
    })
    plan_path = write_analysis_plan(output_dir / "analysis_plan.json", plan)
    planned_modes = {
        task["analysis"]: task["execution_mode"]
        for task in plan.get("analysis_tasks", [])
        if task.get("analysis") in {"distance", "contacts"}
    }
    if planned_modes:
        note(
            "距离/接触执行计划："
            + "；".join(f"{name}={mode}" for name, mode in planned_modes.items())
        )

    note("轨迹预处理（PBC 校正、居中、拟合）…")
    trajectory = inputs.trajectory if inputs.trajectory is not None else coordinates
    processed = preprocess_trajectory(
        gmx, inputs.topology, trajectory, index, output_dir / "processed", groups, runner,  # type: ignore[arg-type]
        frame_stride=int(sampling.get("frame_stride", 1)),
        start_ps=start_ps,
        end_ps=end_ps,
        generate_complex_only=bool(generate_complex_only),
        multimer_mode=multimer_mode,
    )

    heavy_limit = 0 if int(max_analysis_frames) <= 0 else min(
        1000, int(max_analysis_frames)
    )
    heavy_sampling = prepare_heavy_analysis_trajectory(
        gmx,
        inputs.topology,  # type: ignore[arg-type]
        processed["fitted"],
        index,
        output_dir / "processed" / "heavy",
        groups,
        runner,
        estimated_frames=sampling.get("estimated_analyzed_frames"),
        max_frames=heavy_limit,
    )
    sampling["heavy_analyses"] = {
        key: (str(value) if isinstance(value, Path) else value)
        for key, value in heavy_sampling.items()
    }
    sampling_path.write_text(
        json.dumps(sampling, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    if heavy_sampling.get("shared"):
        note(
            "重型分析共享加速轨迹：PCA、聚类、DCCM 与残基距离矩阵共同使用 "
            f"{int(heavy_sampling['estimated_output_frames']):,} 个均匀帧；"
            "完整时间窗保持不变，末端与最后采样帧最多相差一个采样步长。"
        )
    options["analysis_reference_structure"] = str(processed["reference"])
    options["heavy_analysis_trajectory"] = str(heavy_sampling["trajectory"])
    options["heavy_analysis_sampling"] = dict(sampling["heavy_analyses"])

    note("运行所选分析…")
    standard = run_standard_analyses(
        gmx, inputs.topology, processed["fitted"], inputs.energy, index,  # type: ignore[arg-type]
        output_dir / "analysis", groups, options, runner,
    )
    standard_provenance = dict(standard.get("provenance") or {})
    outcomes_by_output: dict[str, dict[str, Any]] = {}
    for outcome in standard.get("analysis_outcomes", []):
        if not isinstance(outcome, dict):
            continue
        for output in outcome.get("outputs", []):
            outcomes_by_output[str(Path(str(output)))] = outcome

    def figure_trace(source: Path) -> dict[str, Any]:
        """Attach the exact producing task and molecular selections to a figure."""
        key = str(Path(source))
        trace: dict[str, Any] = {}
        if key in standard_provenance:
            trace["provenance"] = standard_provenance[key]
        if key in outcomes_by_output:
            trace["analysis_outcome"] = outcomes_by_output[key]
        return trace

    note(
        "距离/接触实际模式："
        f"distance={standard.get('distance_execution_mode')}；"
        f"contacts={standard.get('contact_execution_mode')}；"
        f"警告 {len(standard.get('warnings', []))} 条。"
    )

    animation: dict[str, Any] = {}
    if "trajectory_animation" in chosen:
        note("生成覆盖完整时间范围的整体轨迹动画…")
        from .animation import generate_trajectory_animation

        animation = generate_trajectory_animation(
            inputs.topology,  # type: ignore[arg-type]
            processed["fitted"],
            output_dir / "animation",
            max_frames=animation_max_frames,
            fps=animation_fps,
            progress=animation_progress,
            cancel_check=getattr(runner, "raise_if_cancelled", None),
        )

    # Plots + CSV exports for every produced XVG (never overwrite the raw XVG).
    note("绘图与导出 CSV…")
    plots: list[str] = []
    figure_records: list[dict[str, Any]] = []
    csv_files: list[str] = []
    plot_warnings: list[str] = []
    if animation.get("preview"):
        animation_figures = list(
            animation.get("preview_files") or [animation["preview"]]
        )
        plots.extend(str(item) for item in animation_figures)
        figure_records.append({
            "source": str(processed["fitted"]),
            "kind": "trajectory_animation",
            "title": "覆盖完整轨迹时间范围的构象动画预览",
            "files": [str(item) for item in animation_figures],
            "animation": str(animation.get("mp4") or ""),
            "figure_contract": animation.get("figure_contract", {}),
            "provenance": {
                "analysis": "trajectory_animation",
                "object_a": {
                    "name": "fitted analysis trajectory",
                    "role": "visualized-system",
                    "group": "System",
                },
                "object_b": None,
                "selection": {
                    "measure": "all atoms retained in fitted trajectory",
                },
                "fit": {
                    "group": "Backbone",
                    "reference": (
                        "reference coordinates embedded in the input TPR"
                    ),
                },
                "reference": "Backbone-fitted preprocessed trajectory",
                "time_window_ns": {"start": start_ns, "end": end_ns},
                "metric": "coordinate trajectory preview",
                "unit": "nm",
            },
        })
    for raw in standard.get("produced", []):
        note(f"绘制 {Path(raw).name}…")
        path = Path(raw)
        if path.suffix.lower() != ".xvg":
            continue
        relative = path.relative_to(output_dir / "analysis").with_suffix("")
        try:
            base = output_dir / "figures" / relative
            insight = derive_figure_insight(path)
            if path.name == "pc1_pc2.xvg":
                main_outputs = plot_pca_projection(path, base)
            else:
                main_outputs = plot_xvg(path, base)
            insight_files = write_figure_insight(
                path, base, insight=insight,
            )
            plots.extend(str(item) for item in main_outputs)
            figure_records.append({
                "source": str(path), "kind": "timeseries", "files": [str(item) for item in main_outputs],
                "key_result": insight["key_result"],
                "analysis_files": insight_files,
                **figure_trace(path),
            })
            is_native_hbond_distribution = (
                path.parent.name == "hbond"
                and (
                    path.stem.endswith("_distance_distribution")
                    or path.stem.endswith("_angle_distribution")
                )
            )
            if path.parent.name in {
                "rmsd", "gyration", "sasa", "hbond", "distance", "contacts", "thermodynamics",
            } and not is_native_hbond_distribution:
                distribution_outputs = plot_distribution(
                    path, base.with_name(base.name + "_distribution")
                )
                if distribution_outputs:
                    distribution_insight_files = write_figure_insight(
                        path,
                        base.with_name(base.name + "_distribution"),
                        insight=insight,
                    )
                    plots.extend(str(item) for item in distribution_outputs)
                    figure_records.append({
                        "source": str(path), "kind": "distribution",
                        "files": [str(item) for item in distribution_outputs],
                        "key_result": insight["key_result"],
                        "analysis_files": distribution_insight_files,
                        **figure_trace(path),
                    })
        except Exception as exc:  # plotting must not discard valid numbers
            plot_warnings.append(f"{path.name}: {exc}")
        csv_out = export_xvg_to_csv(path, output_dir / "data" / relative.with_suffix(".csv"))
        if csv_out is not None:
            csv_files.append(str(csv_out))

    # Free-energy basin analysis reuses the PCA projection when both were selected.
    basins: dict[str, Any] = {}
    if "free_energy_basins" in chosen:
        note("分析自由能盆地…")
        pc12 = output_dir / "analysis" / "pca" / "pc1_pc2.xvg"
        if pc12.is_file():
            try:
                from .energy_landscape import analyze_energy_landscape
                basins = analyze_energy_landscape(
                    pc12, output_dir / "analysis" / "free_energy_landscape" / "pc1_pc2_basins",
                    temperature_K=310.0, coordinate_names=("PC1", "PC2"),
                )
                for item in basins.get("outputs", []):
                    if str(item).lower().endswith((".png", ".svg", ".pdf", ".tiff")):
                        plots.append(str(item))
                basin_images = [
                    str(item) for item in basins.get("outputs", [])
                    if str(item).lower().endswith((".png", ".svg", ".pdf", ".tiff"))
                ]
                if basin_images:
                    figure_records.append({
                        "source": str(pc12), "kind": "free_energy_landscape",
                        **figure_trace(pc12),
                        "title": "基于 PC1–PC2 概率的相对自由能景观", "files": basin_images,
                    })
            except Exception as exc:
                plot_warnings.append(f"free-energy basins: {exc}")

    # Render the matrices that GROMACS writes as numeric covariance/XPM files.
    matrices = standard.get("matrices", {})
    dccm_source = matrices.get("dccm_covariance") if isinstance(matrices, dict) else None
    if dccm_source and Path(dccm_source).is_file():
        note("绘制 DCCM 矩阵…")
        try:
            from .matrices import (
                dccm_from_covariance, plot_matrix, read_gmx_ascii_covariance,
            )
            matrix_outputs = plot_matrix(
                dccm_from_covariance(read_gmx_ascii_covariance(Path(dccm_source))),
                output_dir / "figures" / "dccm" / "calpha_dccm",
                title="C-alpha dynamic cross-correlation (DCCM)", cmap="bwr",
                cbar_label="Cross-correlation", vmin=-1.0, vmax=1.0,
            )
            plots.extend(str(item) for item in matrix_outputs)
            figure_records.append({
                "source": str(dccm_source), "kind": "dccm",
                "files": [str(item) for item in matrix_outputs],
                **figure_trace(Path(dccm_source)),
            })
        except Exception as exc:
            plot_warnings.append(f"DCCM matrix: {exc}")
    distance_source = matrices.get("residue_distance_xpm") if isinstance(matrices, dict) else None
    if distance_source and Path(distance_source).is_file():
        note("绘制残基接触矩阵…")
        try:
            from .matrices import parse_xpm_matrix, plot_matrix
            matrix_outputs = plot_matrix(
                parse_xpm_matrix(Path(distance_source)),
                output_dir / "figures" / "contacts" / "residue_distance_matrix",
                title="Residue mean smallest distance", cmap="viridis_r",
                cbar_label="Distance (nm)",
            )
            plots.extend(str(item) for item in matrix_outputs)
            figure_records.append({
                "source": str(distance_source), "kind": "residue_matrix",
                "files": [str(item) for item in matrix_outputs],
                **figure_trace(Path(distance_source)),
            })
        except Exception as exc:
            plot_warnings.append(f"residue distance matrix: {exc}")

    note("生成逐图科学解读与 MD/HTML/PDF 报告…")
    report = generate_scientific_report(
        output_dir, inputs.as_dict(), chosen,
        {
            **standard,
            "warnings": standard.get("warnings", []) + plot_warnings,
            "sampling": sampling,
            "multimer_mode": multimer_mode,
            "aggregate_group": aggregate_group,
            "aggregate_fingerprint": aggregate_fingerprint,
            "pbc_pipeline": options["pbc_pipeline"],
        },
        figure_records, basins=basins, language=language,
    )

    summary = {
        "inputs": inputs.as_dict(),
        "selected_analyses": chosen,
        "time_range_ns": {"start": start_ns, "end": end_ns},
        "sampling": sampling,
        "sampling_record": str(sampling_path),
        "analysis_plan": str(plan_path),
        "gromacs_capabilities": capabilities,
        "generate_complex_only_trajectory": bool(generate_complex_only),
        "multimer_mode": multimer_mode,
        "aggregate_group": aggregate_group,
        "aggregate_fingerprint": aggregate_fingerprint,
        "pbc_pipeline": options["pbc_pipeline"],
        "analysis_cpu_threads": int(standard.get("analysis_cpu_threads", 1)),
        "requested_analysis_cpu_threads": max(0, int(analysis_cpu_threads)),
        "produced": standard.get("produced", []),
        "plots": plots,
        "figure_records": figure_records,
        "csv_files": csv_files,
        "matrices": standard.get("matrices", {}),
        "analysis_outcomes": standard.get("analysis_outcomes", []),
        "provenance": standard_provenance,
        "free_energy_basins": basins,
        "trajectory_animation": animation,
        "report": report,
        "warnings": list(inputs.warnings) + standard.get("warnings", []) + plot_warnings,
        "cache_hit": False,
        "cache_signature": cache_signature,
    }
    summary_path = output_dir / "analysis_summary.json"
    summary["summary_json"] = str(summary_path)
    cache_manifest_path = (
        output_dir / ".analysis_cache" / "analysis_manifest.json"
    ).resolve()
    summary["cache_manifest"] = str(cache_manifest_path)
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    cache_manifest = _write_analysis_cache(
        output_dir, cache_signature, cache_signature_payload, summary,
    )
    if cache_manifest.resolve() != cache_manifest_path:
        raise RuntimeError("analysis cache manifest path changed unexpectedly")
    note("完成。")
    return summary


def run_from_paths(
    paths: Sequence[Path],
    output_dir: Path,
    selection: Sequence[str],
    *,
    start_ns: float = 0.0,
    end_ns: float | None = None,
    gmx: str = "gmx",
    runner: CommandRunner | None = None,
    language: str = "zh",
    progress: Callable[[str], None] | None = None,
    animation_max_frames: int = 180,
    animation_fps: int = 20,
    max_analysis_frames: int = 5000,
    analysis_cpu_threads: int = 0,
    generate_complex_only: bool = False,
    multimer_mode: bool = False,
    include_ligand_resnames: Sequence[str] | None = None,
    primary_ligand_resname: str | None = None,
) -> dict[str, Any]:
    """Convenience: discover inputs from paths, then run the analysis."""
    inputs = discover_inputs(
        paths,
        include_ligand_resnames=[
            *(include_ligand_resnames or ()),
            *([primary_ligand_resname] if primary_ligand_resname else []),
        ],
    )
    if primary_ligand_resname is not None:
        inputs.primary_ligand_resname = primary_ligand_resname
    return run_standalone_analysis(
        inputs, output_dir, selection, start_ns=start_ns, end_ns=end_ns,
        gmx=gmx, runner=runner, language=language, progress=progress,
        animation_max_frames=animation_max_frames,
        animation_fps=animation_fps,
        max_analysis_frames=max_analysis_frames,
        analysis_cpu_threads=analysis_cpu_threads,
        generate_complex_only=generate_complex_only,
        multimer_mode=multimer_mode,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI: ``autogmx analyze <files...> -o <dir> --select ...`` (shares the GUI backend)."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="autogmx analyze",
        description="独立轨迹分析：对外部 TPR/轨迹/EDR 直接运行分析，无需先跑模拟。",
    )
    parser.add_argument("inputs", nargs="+", help="TPR、轨迹(.xtc/.trr)、EDR、索引文件，或一个项目目录")
    parser.add_argument("-o", "--output", required=True, help="分析输出目录")
    parser.add_argument(
        "--select", nargs="+", default=["standard_paper"],
        help=f"分析项或预设。预设：{', '.join(PRESETS)}；分析项：{', '.join(ALL_ANALYSES)}",
    )
    parser.add_argument(
        "--mode", choices=list(PRESETS), default=None,
        help="报告/分析预设；提供时覆盖 --select，例如 --mode enzyme",
    )
    parser.add_argument("--start-ns", type=float, default=0.0, help="分析起始时间（ns）")
    parser.add_argument("--end-ns", type=float, default=None, help="分析结束时间（ns），默认到轨迹末尾")
    parser.add_argument("--gmx", default="gmx", help="GROMACS 可执行文件（默认 gmx）")
    parser.add_argument(
        "--animation-max-frames", type=int, default=180,
        help="整体轨迹动画最多均匀采样的帧数（默认 180）",
    )
    parser.add_argument(
        "--animation-fps", type=int, default=20,
        help="整体轨迹动画帧率（默认 20 FPS）",
    )
    parser.add_argument(
        "--max-analysis-frames", type=int, default=5000,
        help="最多均匀分析多少帧（默认 5000；0 表示全部帧）",
    )
    parser.add_argument(
        "--analysis-cpu-threads", type=int, default=0,
        help="分析工具可用的 CPU 线程数（0=自动使用逻辑核心数）",
    )
    parser.add_argument(
        "--generate-complex-only", action="store_true",
        help="额外导出仅含复合物的 fitted XTC；默认不生成以避免一次完整轨迹写出",
    )
    parser.add_argument(
        "--multimer-mode", action="store_true",
        help="对全部蛋白链和所选配体执行严格多聚体聚合 PBC 流程",
    )
    parser.add_argument(
        "--ligand-resname", action="append", default=[],
        help="显式把一个残基名作为分析目标；可重复，用于覆盖缓冲液默认排除规则",
    )
    parser.add_argument(
        "--primary-ligand-resname", default=None,
        help="用于传统 Ligand/Complex 分析的主配体残基名；默认取首个检测到的配体",
    )
    parser.add_argument(
        "--language", choices=["zh"], default="zh",
        help="报告语言；当前为中文科学分析并同时提供英文图注",
    )
    parsed = parser.parse_args(argv if argv is not None else sys.argv[1:])

    inputs = discover_inputs(
        [Path(item) for item in parsed.inputs],
        include_ligand_resnames=[
            *parsed.ligand_resname,
            *(
                [parsed.primary_ligand_resname]
                if parsed.primary_ligand_resname else []
            ),
        ],
    )
    if parsed.primary_ligand_resname is not None:
        inputs.primary_ligand_resname = parsed.primary_ligand_resname
    print("检测到的输入：\n" + json.dumps(inputs.as_dict(), ensure_ascii=False, indent=2))
    ready, problems = inputs.runnable()
    if not ready:
        print("无法开始分析：" + "；".join(problems), file=sys.stderr)
        return 2
    try:
        from workflow.control import clear_stop_request, stop_request_path

        clear_stop_request(Path(parsed.output), "analysis")
        selection = [parsed.mode] if parsed.mode else parsed.select
        runner = CommandRunner(
            Path(parsed.output) / "logs",
            stop_file=stop_request_path(Path(parsed.output), "analysis"),
            resume=True,
            checkpoint_dir=Path(parsed.output) / ".analysis_cache" / "commands",
        )
        summary = run_standalone_analysis(
            inputs, Path(parsed.output), selection,
            start_ns=parsed.start_ns, end_ns=parsed.end_ns, gmx=parsed.gmx,
            language=parsed.language,
            progress=lambda message: print(f"[analyze] {message}", file=sys.stderr),
            runner=runner,
            animation_max_frames=parsed.animation_max_frames,
            animation_fps=parsed.animation_fps,
            max_analysis_frames=parsed.max_analysis_frames,
            analysis_cpu_threads=parsed.analysis_cpu_threads,
            generate_complex_only=parsed.generate_complex_only,
            multimer_mode=parsed.multimer_mode,
        )
    except WorkflowCancelled as exc:
        print(f"分析已安全停止：{exc}", file=sys.stderr)
        return 130
    except Exception as exc:  # surface a clean CLI error, full trace in logs
        print(f"分析失败：{exc}", file=sys.stderr)
        return 1
    print(f"完成：{summary['summary_json']}")
    print(f"图表 {len(summary['plots'])} 个、CSV {len(summary['csv_files'])} 个、警告 {len(summary['warnings'])} 条。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
