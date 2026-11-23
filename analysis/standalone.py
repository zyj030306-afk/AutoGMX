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
import tempfile
import time
from collections import deque
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import median
from typing import Any, Callable, Mapping, Sequence

from workflow.components import AMINO_ACIDS, BUFFERS, IONS, NUCLEIC_ACIDS, WATERS
from workflow.checkpoint import file_fingerprints, fingerprint, output_fingerprints
from workflow.file_identity import with_strong_file_identity_scope
from workflow.errors import WorkflowCancelled
from workflow.runner import CommandRunner
from workflow.system_builder import (
    parse_gro,
    read_index_atom_groups,
    write_analysis_index,
)

from .capabilities import probe_analysis_features, scientific_backend_fingerprint
from .runtime_metadata import normalize_runtime_metadata
from .metadata_references import (
    MetadataReferenceError, compact_repeated_metadata, resolve_metadata_references,
)
from .multimer import inspect_tpr_multimer
from .plan import (
    build_analysis_plan, build_planned_analysis_definition,
    build_realized_analysis_definition, planned_metric_definitions, write_analysis_plan,
)
from .periodic_assembly import SASA_ASSEMBLY_POLICIES
from .plotting import (
    derive_figure_insight,
    free_energy_landscape,
    plot_distribution,
    plot_pca_projection,
    plot_xvg,
    read_xvg,
    write_figure_insight,
)
from .scientific_report import generate_scientific_report
from .frame_sources import build_frame_sources
from .report_evidence import build_bound_report_evidence
from .reuse_context import write_reuse_summary
from .artifact_manifest import (
    ArtifactManifestWriter, PUBLICATION_CONTROL_PATHS, publish_manifest_revision,
    atomic_write_bytes, atomic_write_json, _replace_with_retry,
)
from .publication_transaction import (
    PublicationTransaction, verify_publication_candidate, _enter_standalone_report_rebuild,
    publication_gate_before, publication_gate_after,
)
from .legacy_result_adapter import adapt_current_analysis, outcome_was_produced, load_snapshot_or_legacy
from .provenance import (
    analysis_definition_digest,
    build_run_provenance,
    execution_digest,
    hash_file_sha256,
    planned_analysis_definition_digest,
    presentation_digest,
    realized_analysis_definition_digest,
)
from .scientific_validation import validate_scientific_evidence
from .scientific_identity import ANALYSIS_IMPLEMENTATION_GENERATION
from .trajectory_capability import (
    apply_capability_to_standard_outcomes,
    build_trajectory_capability_profile,
)
from .result_model import AnalysisResult, AnalysisStatus
from .input_binding import (
    AnalysisExecutionBoundary, BoundAnalysisRunner,
    admit_preprocessed_trajectories, admit_heavy_trajectory, admit_spatial_trajectories,
)
from .result_registry import FrozenAnalysisResultRegistry, write_frozen_registry
from .provenance import digest_json
from .standard import run_standard_analyses
from .trajectory import (
    MONOMER_PBC_PIPELINE,
    MULTIMER_PBC_PIPELINE,
    prepare_heavy_analysis_trajectory,
    validate_heavy_sampling_cap,
    multichain_geometry_anchor_evidence,
    preprocess_trajectory,
    prepare_v10_spatial_analysis_trajectories,
    read_actual_sampling_evidence,
    actual_sampling_from_role_evidence,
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
# v0.6.18 adds realized contact atom basis to the scientific cache identity;
# old manifests are intentionally ineligible for trusted numerical reuse.
ANALYSIS_CACHE_SCHEMA = 7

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
    dataset_id: str | None = None
    dataset_label: str | None = None
    binding_paths: dict[str, str] = field(default_factory=dict)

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
    cache_identity: bool = True,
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
    if start is not None and end is not None and start > end:
        raise StandaloneAnalysisError(
            f"分析起始时间 {start:g} ps 不能晚于结束时间 {end:g} ps。"
        )
    from workflow.file_identity import exact_sha256

    trajectory_path = Path(trajectory).expanduser().resolve()
    topology_path = Path(topology).expanduser().resolve()
    trajectory_identity = (
        {"path": str(trajectory_path), "sha256": exact_sha256(trajectory_path)}
        if trajectory_path.is_file() else {"path": str(trajectory_path), "missing": True}
    ) if cache_identity else {"path": str(trajectory_path), "inspection_only": True}
    topology_identity = (
        {"path": str(topology_path), "sha256": exact_sha256(topology_path)}
        if topology_path.is_file() else {"path": str(topology_path), "missing": True}
    ) if cache_identity else {"path": str(topology_path), "inspection_only": True}
    cache_key = fingerprint({
        "schema_version": 4,
        "trajectory": trajectory_identity,
        "topology": topology_identity,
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
                result.setdefault(
                    "source_interval_frame_count",
                    result.get("selected_interval_frames"),
                )
                result.setdefault(
                    "estimated_output_frames",
                    result.get("estimated_analyzed_frames"),
                )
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
        "source_interval_frame_count": None,
        "frame_stride": 1,
        "estimated_analyzed_frames": None,
        "estimated_output_frames": None,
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
        if total == 0:
            raise StandaloneAnalysisError("所选时间范围内没有轨迹帧。")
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
                    # XTC timestamps need not be uniformly spaced.  Indexed
                    # binary searches read O(log N) frame metadata, not all
                    # coordinates, and count the actual selected interval.
                    if not first_time < last_time:
                        raise ValueError("trajectory timestamps are not increasing")

                    # Native indexed readers expose __getitem__. A few legacy
                    # in-memory readers expose only an already-materialized
                    # ``times`` array; use that fallback without asking an XTC
                    # reader to expand all timestamps into another scan.
                    fallback_times = (
                        reader.times if not hasattr(reader, "__getitem__") else None
                    )

                    def frame_time(index: int) -> float:
                        value = float(
                            fallback_times[index] if fallback_times is not None
                            else reader[index].time
                        )
                        if not math.isfinite(value):
                            raise ValueError("trajectory timestamp is not finite")
                        return value

                    def boundary(value: float, *, upper: bool) -> int:
                        lo, hi = 0, total
                        tolerance = max(1e-6, abs(value) * 1e-9)
                        while lo < hi:
                            mid = (lo + hi) // 2
                            timestamp = frame_time(mid)
                            before = (
                                timestamp <= value + tolerance if upper
                                else timestamp < value - tolerance
                            )
                            if before:
                                lo = mid + 1
                            else:
                                hi = mid
                        return lo

                    first_index = 0 if start is None else boundary(start, upper=False)
                    after_last = total if end is None else boundary(end, upper=True)
                    selected = max(0, after_last - first_index)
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
            "source_interval_frame_count": selected,
            "frame_stride": stride,
            "estimated_analyzed_frames": math.ceil(selected / stride) if selected else 0,
            "estimated_output_frames": math.ceil(selected / stride) if selected else 0,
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
        _replace_with_retry(temporary, cache_path)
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


def normalize_rmsd_reference_mode(value: object) -> str:
    """Validate an RMSD reference policy flag; never silently fall back."""
    mode = str(value or "first_analyzed_frame").strip().lower()
    if mode not in {"tpr", "first_analyzed_frame"}:
        raise StandaloneAnalysisError(
            f"未知的 RMSD 参考模式：{value!r}；只允许 tpr 或 first_analyzed_frame。"
        )
    return mode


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
    heavy_analysis_sampling_mode: str = "auto",
    rmsd_reference_mode: str = "first_analyzed_frame",
    free_energy_temperature_K: float | None = None,
    contact_cutoff_nm: float = 0.45,
    contact_atom_basis: str = "heavy-atom",
    scientific_backend_fingerprint: Mapping[str, Any] | None = None,
    pca_mass_weighting: bool = False,
    cluster_cutoff_nm: float = 0.2,
    metric_definitions: Mapping[str, Any] | None = None,
    system_type: str = "protein-ligand",
    sasa_assembly_policy: str = "auto",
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
    fingerprinted_inputs = file_fingerprints(input_paths)
    input_roles = [
        (role, path)
        for role, path in (
            ("topology", inputs.topology),
            ("trajectory", inputs.trajectory),
            ("coordinates", inputs.coordinates),
            ("energy", inputs.energy),
            ("index", inputs.index),
        )
        if path is not None
    ]
    scientific_input_identity = [
        {
            "role": role,
            "format": path.suffix.casefold(),
            "size": record.get("size"),
            "sha256": record.get("sha256"),
        }
        for (role, path), record in zip(input_roles, fingerprinted_inputs, strict=True)
    ]
    input_locations = {
        role: str(path.expanduser().resolve()) for role, path in input_roles
    }
    executable_identity = output_fingerprints([executable])[0]
    normalized_contact_atom_basis = str(contact_atom_basis).strip()
    if normalized_contact_atom_basis not in {"heavy-atom", "all_atom_fallback"}:
        raise ValueError(
            "contact_atom_basis must be 'heavy-atom' or 'all_atom_fallback'"
        )
    scientific_payload: dict[str, Any] = {
        "analysis_implementation_generation": ANALYSIS_IMPLEMENTATION_GENERATION,
        "pca_split_half_overlap_method": (
            "covar-trr-canonical-subspace-svd-v1"
        ),
        "resolved_command_provenance_contract": "exact-argv-v1",
        "input_content_identity": scientific_input_identity,
        "selected_analyses": list(normalize_selection(selection)),
        "time_window_ns": {"start": float(start_ns), "end": None if end_ns is None else float(end_ns)},
        "heavy_analysis_sampling_mode": str(heavy_analysis_sampling_mode),
        "heavy_analysis_max_frames": max(0, int(max_analysis_frames)),
        "pbc_policy": (
            MULTIMER_PBC_PIPELINE if multimer_mode else MONOMER_PBC_PIPELINE
        ),
        "pbc_reference_identity": "effective-first-frame reference derived from reconstructed trajectory",
        "effective_trajectory_identity": "content hash recorded after preprocessing",
        "actual_sampling": "materialized trajectory timestamps recorded after preprocessing",
        "fit_group": "Backbone",
        "fit_policy": "rot+trans",
        "measurement_groups": "validated index groups",
        "primary_ligand_resname": resolve_primary_ligand_resname(inputs),
        "rmsd_reference_mode": str(rmsd_reference_mode),
        "multimer_policy": "aggregate" if multimer_mode else "monomer",
        "sasa_mode": "complex-context-plus-isolated-labelled",
        "hbond_backend_policy": "version-and-help-capability-dispatch",
        "hbond_geometry_definition": "backend defaults recorded per output; no silent legacy substitution",
        "contact_atom_basis": normalized_contact_atom_basis,
        "scientific_backend_fingerprint": dict(
            scientific_backend_fingerprint or {"resolved": False}
        ),
        "contact_cutoff_nm": float(contact_cutoff_nm),
        "pca_atom_selection": "Backbone",
        "pca_mass_weighting": bool(pca_mass_weighting),
        "pca_fitting_ownership": "AutoGMX preprocessing",
        "pca_pbc_ownership": "AutoGMX preprocessing plus explicit tool flag",
        "pca_sampling": "heavy-analysis policy",
        "cluster_method": "gromos",
        "cluster_cutoff_nm": float(cluster_cutoff_nm),
        "fel_coordinates": ["PC1", "PC2"],
        "fel_temperature_K": (
            None if free_energy_temperature_K is None else float(free_energy_temperature_K)
        ),
        "dccm_definition": "C-alpha Cartesian covariance correlation",
    }
    scientific_payload.update(dict(metric_definitions or {}))
    execution_payload = {
        "gromacs_executable": executable_identity,
        "analysis_cpu_threads": max(0, int(analysis_cpu_threads)),
        "backend": "CommandRunner",
    }
    presentation_payload = {
        "language": str(language),
        "animation_max_frames": int(animation_max_frames),
        "animation_fps": int(animation_fps),
        "report_style": "scientific-report-v6",
    }
    definition_digest = analysis_definition_digest(scientific_payload)
    exec_digest = execution_digest(execution_payload)
    display_digest = presentation_digest(presentation_payload)
    sasa_digest_definition = (
        (metric_definitions or {}).get("sasa_observable_definition_digests")
        if isinstance(metric_definitions, Mapping) else None
    )
    observable_cache_signatures: dict[str, Any] = {}
    observable_cache_common = {
        "schema_version": ANALYSIS_CACHE_SCHEMA,
        "implementation": scientific_payload["analysis_implementation_generation"],
        "inputs": scientific_input_identity,
        "time_window_ns": scientific_payload["time_window_ns"],
        "max_analysis_frames": max(0, int(max_analysis_frames)),
        "backend": scientific_payload["scientific_backend_fingerprint"],
        "gromacs_executable": executable_identity,
    }
    if isinstance(sasa_digest_definition, Mapping):
        complex_digest = sasa_digest_definition.get("complex_context")
        if complex_digest:
            observable_cache_signatures["complex_context_sasa"] = fingerprint({
                **observable_cache_common, "observable_definition_digest": complex_digest,
            })
        isolated_digests = sasa_digest_definition.get("isolated_ligands")
        if isinstance(isolated_digests, Mapping):
            observable_cache_signatures["isolated_ligand_sasa"] = {
                str(selection_name): fingerprint({
                    **observable_cache_common, "observable_definition_digest": definition,
                })
                for selection_name, definition in isolated_digests.items()
            }
    ligand_digests = (
        (metric_definitions or {}).get("ligand_positional_observable_definition_digests")
        if isinstance(metric_definitions, Mapping) else None
    )
    if isinstance(ligand_digests, Mapping):
        for name, definition in ligand_digests.items():
            observable_cache_signatures[str(name)] = fingerprint({
                **observable_cache_common, "observable_definition_digest": definition,
                "ligand_image_definition": (metric_definitions or {}).get("ligand_image_definition"),
                "rmsd_reference_mode": rmsd_reference_mode if name == "ligand_pose_rmsd" else None,
            })
    selected_set = set(normalize_selection(selection))
    receptor_common = {
        **observable_cache_common,
        "pbc_policy": scientific_payload["pbc_policy"],
        "fit_group": scientific_payload["fit_group"],
        "fit_policy": scientific_payload["fit_policy"],
    }
    if "rmsd" in selected_set:
        observable_cache_signatures["receptor_rmsd"] = fingerprint({
            **receptor_common, "observable_type": "receptor_rmsd",
            "rmsd_reference_mode": rmsd_reference_mode,
        })
    if "rmsf" in selected_set:
        observable_cache_signatures["receptor_rmsf"] = fingerprint({
            **receptor_common, "observable_type": "receptor_rmsf",
        })
    if "pca" in selected_set:
        observable_cache_signatures["pca"] = fingerprint({
            **receptor_common, "observable_type": "pca",
            "pca_mass_weighting": pca_mass_weighting,
            "heavy_analysis_sampling_mode": heavy_analysis_sampling_mode,
        })
    if inputs.energy is not None:
        observable_cache_signatures["thermodynamics"] = fingerprint({
            **observable_cache_common, "observable_type": "thermodynamics",
        })
    payload: dict[str, Any] = {
        "schema_version": ANALYSIS_CACHE_SCHEMA,
        "autogmx_version": __version__,
        "inputs": scientific_input_identity,
        "input_locations": input_locations,
        "gromacs_executable": executable_identity,
        "selected_analyses": list(normalize_selection(selection)),
        "start_ns": float(start_ns),
        "end_ns": None if end_ns is None else float(end_ns),
        "max_analysis_frames": max(0, int(max_analysis_frames)),
        "heavy_analysis_sampling_mode": str(heavy_analysis_sampling_mode),
        "analysis_cpu_threads": max(0, int(analysis_cpu_threads)),
        "generate_complex_only": bool(generate_complex_only),
        "animation_max_frames": int(animation_max_frames),
        "animation_fps": int(animation_fps),
        "language": str(language),
        "rmsd_reference_mode": str(rmsd_reference_mode),
        "contact_atom_basis": normalized_contact_atom_basis,
        "scientific_backend_fingerprint": scientific_payload[
            "scientific_backend_fingerprint"
        ],
        "primary_ligand_resname": resolve_primary_ligand_resname(inputs),
        "multimer_mode": multimer_mode,
        "aggregate_group": "Multimer_Aggregate" if multimer_mode else None,
        "aggregate_fingerprint": (
            str(aggregate_fingerprint) if multimer_mode else None
        ),
        "pbc_pipeline": scientific_payload["pbc_policy"],
        "analysis_definition": scientific_payload,
        "analysis_definition_digest": definition_digest,
        "execution": execution_payload,
        "execution_digest": exec_digest,
        "presentation": presentation_payload,
        "presentation_digest": display_digest,
        "observable_cache_signatures": observable_cache_signatures,
    }
    # Numerical reuse is gated by scientific definition/backend semantics.
    # CPU thread/resource changes stay in ExecutionDigest provenance without
    # forcing a numeric re-run.
    signature = fingerprint({
        "schema_version": ANALYSIS_CACHE_SCHEMA,
        "analysis_definition_digest": definition_digest,
        "scientific_backend_fingerprint": scientific_payload[
            "scientific_backend_fingerprint"
        ],
    })
    return signature, payload


def _load_complete_analysis_cache(
    output_dir: Path,
    signature: str,
    signature_payload: Mapping[str, Any],
    *,
    read_only: bool = False,
) -> dict[str, Any] | None:
    manifest_path = output_dir / ".analysis_cache" / "analysis_manifest.json"
    summary_path = output_dir / "analysis_summary.json"
    try:
        cache_generation = publication_gate_before(output_dir)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        stored_payload = manifest.get("signature_payload")
        if (
            manifest.get("schema_version") != ANALYSIS_CACHE_SCHEMA
            or manifest.get("signature") != signature
            or not isinstance(stored_payload, Mapping)
            or stored_payload.get("analysis_definition_digest")
            != signature_payload.get("analysis_definition_digest")
            or stored_payload.get("scientific_backend_fingerprint")
            != signature_payload.get("scientific_backend_fingerprint")
        ):
            return None
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        if not isinstance(summary, dict) or summary.get("cache_signature") != signature:
            return None
        previous_root = Path(str(summary.get("output_root") or output_dir)).expanduser()
        current_root = Path(output_dir).expanduser().resolve()
        relocated = previous_root.resolve() != current_root
        if read_only and relocated:
            return None

        def rebase_path(raw: Any) -> Path:
            recorded_path = Path(str(raw)).expanduser()
            try:
                relative = recorded_path.relative_to(previous_root)
            except ValueError:
                return recorded_path.resolve() if recorded_path.is_file() else recorded_path
            candidate = current_root / relative
            if relocated and candidate.is_file():
                return candidate.resolve()
            return recorded_path.resolve() if recorded_path.is_file() else candidate

        def rebase_value(value: Any) -> Any:
            if isinstance(value, str):
                recorded_path = Path(value).expanduser()
                if recorded_path.is_absolute():
                    rebased = rebase_path(recorded_path)
                    if rebased != recorded_path:
                        return str(rebased)
                return value
            if isinstance(value, Mapping):
                return {key: rebase_value(item) for key, item in value.items()}
            if isinstance(value, list):
                return [rebase_value(item) for item in value]
            if isinstance(value, tuple):
                return tuple(rebase_value(item) for item in value)
            return value

        recorded = list(manifest.get("output_fingerprints") or [])
        output_paths = [rebase_path(item["path"]) for item in recorded]
        if summary_path.resolve() not in {
            path.expanduser().resolve() for path in output_paths
        }:
            return None
        current_fingerprints = output_fingerprints(output_paths)
        rebased_fingerprints = [
            {**item, "path": str(path.resolve())}
            for item, path in zip(recorded, output_paths, strict=True)
        ]
        stable_fields = ("path", "size", "sha256", "strategy", "missing")
        if len(current_fingerprints) != len(rebased_fingerprints) or any(
            any(current.get(key) != old.get(key) for key in stable_fields)
            for current, old in zip(current_fingerprints, rebased_fingerprints, strict=True)
        ):
            return None
        backend_identity = signature_payload.get("scientific_backend_fingerprint")
        if (
            not isinstance(backend_identity, Mapping)
            or backend_identity.get("resolved") is not True
            or summary.get("scientific_backend_fingerprint") != backend_identity
            or stored_payload.get("scientific_backend_fingerprint") != backend_identity
        ):
            return None
        requested_roles = (
            signature_payload.get("analysis_definition") or {}
        ).get("metric_trajectory_role")
        if isinstance(requested_roles, Mapping) and requested_roles:
            role_evidence = summary.get("trajectory_roles")
            try:
                role_evidence = resolve_metadata_references(role_evidence, summary)
            except MetadataReferenceError:
                return None
            if not isinstance(role_evidence, Mapping):
                return None
            for role in ("geometry", "aligned", "SASAAnalysisTrajectory", "ReceptorRelativeLigandTrajectory"):
                record = role_evidence.get(role)
                if record is None and role in {"SASAAnalysisTrajectory", "ReceptorRelativeLigandTrajectory"}:
                    continue
                if not isinstance(record, Mapping):
                    return None
                recorded_hash = record.get("sha256")
                raw_path = record.get("path")
                if not isinstance(recorded_hash, str) or not raw_path:
                    return None
                current_path = rebase_path(raw_path)
                if not current_path.is_file() or hash_file_sha256(current_path) != recorded_hash:
                    return None
            if (
                "sasa" in requested_roles
                and "SASAAnalysisTrajectory" not in role_evidence
            ) or (
                isinstance((signature_payload.get("analysis_definition") or {}).get("ligand_image_definition"), Mapping)
                and "ReceptorRelativeLigandTrajectory" not in role_evidence
            ):
                return None
            if role_evidence["aligned"].get("parent_sha256") != role_evidence["geometry"].get("sha256"):
                return None
        # The realized contact atom basis is part of the v0.6.18 scientific
        # identity.  A cache without an explicit basis is not eligible for
        # trusted reuse, even when an older manifest happens to hash-match.
        if (
            "contact_atom_basis" in signature_payload
            and summary.get("contact_atom_basis")
            != signature_payload.get("contact_atom_basis")
        ):
            return None
        # A v0.6.14 cache is reusable as a trusted result only when its trust
        # publication is complete and independently verifiable.  Older
        # inventory-only caches remain readable for compatibility, but are
        # returned explicitly as LEGACY_UNVERIFIED and are never promoted.
        loaded = load_snapshot_or_legacy(output_dir)
        legacy_cache = loaded.status is AnalysisStatus.LEGACY_UNVERIFIED
        if loaded.status is not AnalysisStatus.SUCCESS or loaded.snapshot is None:
            if not legacy_cache:
                return None
            trust_paths = (
                output_dir / "manifest" / "artifact_manifest.json",
                output_dir / "manifest" / "run_manifest.json",
                output_dir / "results" / "analysis_results.json",
                output_dir / "analysis_results.json",
            )
            # A malformed or partially published current bundle must fail
            # closed; only a genuinely old cache with no trust payloads may
            # use this compatibility path.
            if any(path.is_file() for path in trust_paths):
                return None
        # An animation diagnostic is a recoverable partial result, not a
        # complete cache hit.  Allow a later run to retry after the processed
        # trajectory has been regenerated or the reader environment repaired.
        animation = summary.get("trajectory_animation")
        if isinstance(animation, dict) and animation.get("status") == "unavailable":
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
    if legacy_cache:
        summary["trust_status"] = AnalysisStatus.LEGACY_UNVERIFIED.value
        summary["legacy_unverified"] = True
    summary["cache_manifest"] = str(manifest_path.resolve())
    loaded_payload = manifest.get("signature_payload")
    summary["presentation_cache_reused"] = bool(
        isinstance(loaded_payload, Mapping)
        and loaded_payload.get("presentation_digest")
        != signature_payload.get("presentation_digest")
    )
    stored_execution = (
        loaded_payload.get("execution") if isinstance(loaded_payload, Mapping) else None
    )
    current_execution = signature_payload.get("execution")
    summary["execution_cache_reused"] = bool(
        isinstance(stored_execution, Mapping)
        and isinstance(current_execution, Mapping)
        and dict(stored_execution) != dict(current_execution)
    )
    summary["requested_analysis_cpu_threads"] = int(
        dict(current_execution or {}).get("analysis_cpu_threads", 0)
    )
    summary["summary_json"] = str(summary_path.resolve())
    if relocated:
        # New publications bind both marker and registered control hashes.
        # Historical relocation writes are schema-1 compatibility only.
        if publication_gate_before(output_dir) is not None:
            return None
        old_input_data = summary.get("inputs")
        old_input_data = dict(old_input_data) if isinstance(old_input_data, Mapping) else {}
        summary = rebase_value(summary)
        summary["output_root"] = str(current_root)
        current_input_locations = dict(signature_payload.get("input_locations") or {})
        summary["input_locations"] = current_input_locations
        current_inputs = dict(summary.get("inputs") or {})
        for role in ("topology", "trajectory", "coordinates", "energy", "index"):
            if role in current_input_locations:
                current_inputs[role] = current_input_locations[role]
        if isinstance(summary.get("inputs"), Mapping):
            summary["inputs"] = current_inputs
        old_input_paths = [
            str(old_input_data.get(role))
            for role in ("topology", "trajectory", "coordinates", "energy", "index")
            if old_input_data.get(role)
        ]
        new_input_paths = list(current_input_locations.values())
        if old_input_paths and new_input_paths:
            try:
                old_input_root = Path(os.path.commonpath(old_input_paths))
                new_input_root = Path(os.path.commonpath(new_input_paths))
            except ValueError:
                old_input_root = new_input_root = None
            if old_input_root is not None and new_input_root is not None:
                for field_name in ("support_files", "candidates"):
                    values = summary.get("inputs", {}).get(field_name)
                    if not isinstance(values, Mapping):
                        continue
                    rebased_groups = {}
                    for group_name, paths in values.items():
                        rebased_groups[group_name] = []
                        for raw_path in paths if isinstance(paths, list) else ():
                            old_path = Path(str(raw_path))
                            try:
                                relative = old_path.relative_to(old_input_root)
                                candidate = new_input_root / relative
                                rebased_groups[group_name].append(
                                    str(candidate.resolve()) if candidate.exists()
                                    else str(old_path)
                                )
                            except ValueError:
                                rebased_groups[group_name].append(str(old_path))
                    summary["inputs"][field_name] = rebased_groups
        summary["summary_json"] = str(summary_path.resolve())
        summary["cache_manifest"] = str(manifest_path.resolve())
        atomic_write_json(summary_path, summary)
        manifest["output_fingerprints"] = output_fingerprints([
            *_summary_output_paths(summary), summary_path.resolve(),
        ])
        manifest["summary"] = str(summary_path.resolve())
        atomic_write_json(manifest_path, manifest)
    # The trusted loader already verified manifest/content; retain its reader
    # generation across cache adaptation so an interleaved pending writer
    # cannot be returned as a complete cache hit.
    try:
        unchanged = publication_gate_before(output_dir) == cache_generation
    except (OSError, ValueError, TypeError):
        return None
    if not unchanged:
        return None
    return summary


def _summary_output_paths(summary: dict[str, Any]) -> list[Path]:
    """Return only declared output artifacts for cache fingerprinting.

    A summary contains both machine-readable paths and ordinary narrative,
    statistics, warnings, and provenance text.  Treating every string as a
    filesystem candidate is unsafe on Windows (long text can fail before
    ``Path.is_file`` is reached) and can accidentally fingerprint an unrelated
    file whose name happens to match a sentence.  The collector therefore has
    an explicit path-field contract and never recursively scans arbitrary
    mapping values.
    """
    paths: list[Path] = []
    output_root = Path(str(summary.get("output_root") or ".")).expanduser()

    # Keys whose values are intentionally paths or collections of paths.  Do
    # not add narrative keys such as ``reference``, ``reason`` or ``text``.
    path_fields = frozenset({
        "path", "paths", "file", "files", "output", "outputs", "produced",
        "plots", "csv_files", "summary_json", "sampling_record", "analysis_plan",
        "trajectory_animation", "animation", "trajectory", "artifact", "artifacts",
        "manifest", "markdown", "html", "pdf", "trace", "tables", "png", "svg",
        "tiff", "npz", "xvg", "csv", "sidecar", "script",
        "trust_manifest", "trust_snapshot_path", "free_energy_basins", "report",
        "artifact_manifest", "artifact_path", "artifact_paths", "output_path",
        "output_paths", "relative_path", "absolute_path",
    })
    direct_path_fields = frozenset({
        "sampling_record", "analysis_plan", "produced", "plots", "csv_files",
        "free_energy_basins", "trajectory_animation", "report", "summary_json",
        "trust_manifest", "trust_snapshot_path",
        "artifact_manifest", "artifact_path", "artifact_paths", "output_path",
        "output_paths",
    })

    def plausible_path_text(value: str) -> bool:
        # This is a guard before constructing a Path, not error suppression.
        # Valid output paths in the analysis bundle are short, single-line
        # strings; JSON/statistics/narrative text is not a path contract.
        return bool(
            value and len(value) <= 4096 and "\x00" not in value
            and "\r" not in value and "\n" not in value
        )

    def add_path(value: Any) -> None:
        if isinstance(value, Path):
            raw = str(value)
        elif isinstance(value, str) and plausible_path_text(value):
            raw = value
        else:
            return
        try:
            candidate = Path(raw).expanduser()
        except (OSError, ValueError, TypeError):
            return
        if not candidate.is_absolute():
            candidate = output_root / candidate
        # The existence check is performed only after a value passed the
        # explicit path-field and lexical guards above.
        if candidate.is_file():
            paths.append(candidate.resolve())

    def collect(value: Any, *, field_name: str | None = None) -> None:
        if field_name is not None and field_name in path_fields:
            if isinstance(value, Mapping):
                for child_name, child in value.items():
                    if str(child_name) in path_fields:
                        collect(child, field_name=str(child_name))
                return
            if isinstance(value, (list, tuple, set)):
                for child in value:
                    collect(child, field_name=field_name)
                return
            add_path(value)

    for key in direct_path_fields:
        if key in summary:
            collect(summary.get(key), field_name=key)
    root = Path(summary.get("output_root", "."))
    for relative in (
        "manifest/run_manifest.json", "manifest/artifact_manifest.json",
        "results/analysis_results.json", "analysis_results.json",
    ):
        candidate = root / relative
        if candidate.is_file():
            paths.append(candidate.resolve())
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
    _replace_with_retry(temporary, manifest_path)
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

    def report_scientific_validation(self, stage: str, current: int, total: int) -> None:
        """Report SASA validation as a substage without changing command counts."""
        denominator = max(self.estimated_total, self.completed)
        current = max(0, int(current))
        total = int(total)
        if "SHA-256" in stage:
            unit = 1024 ** 3 if total >= 1024 ** 3 else 1024 ** 2 if total >= 1024 ** 2 else 1
            progress_text = (
                f"{current / unit:.1f}/{total / unit:.1f} {'GiB' if unit == 1024 ** 3 else 'MiB'}"
                if unit > 1 else f"{current}/{total} 字节"
            )
        elif total <= 0:
            progress_text = f"已检查 {current} 帧"
        else:
            progress_text = f"{current}/{total} 帧"
        message = (
            f"SASA {self.completed}/{denominator} · {stage} "
            f"{progress_text}"
        )
        self.progress(
            message,
            self.completed_work if self._weighted else self.completed,
            self.total_work if self._weighted else denominator,
        )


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
    if Path(xvg).name == 'pc1_pc2.xvg' and len(columns) == 2:
        header = ['PC1', 'PC2']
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
    "Primary_Ligand",
    "Molecular_Complex",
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

    selected_resnames = {name.upper() for name in ligand_resnames}
    excluded_resnames = {
        *(str(name).upper() for name in (solvent_resnames or ())),
        *WATERS, *IONS,
    }
    if selected_resnames:
        atoms, _box = parse_gro(Path(coordinates))
        selected_atoms = [
            index_number for index_number, atom in enumerate(atoms, 1)
            if str(atom["resname"]).upper() in selected_resnames - excluded_resnames
        ]
        if selected_atoms:
            extra_atom_groups["SASA_Selected_Ligands"] = selected_atoms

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


def _default_standalone_runner(output_dir: Path) -> CommandRunner:
    """Create the safe programmatic runner with verified command reuse enabled."""

    return CommandRunner(Path(output_dir) / "logs", resume=True)


def _write_analysis_sampling(path: Path, sampling: dict[str, Any]) -> None:
    """Publish a sampling phase without truncating the previous record."""
    payload = json.dumps(sampling, indent=2, ensure_ascii=False).encode("utf-8")
    atomic_write_bytes(path, payload)


@with_strong_file_identity_scope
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
    heavy_analysis_sampling_mode: str = "auto",
    free_energy_temperature_K: float | None = None,
    contact_cutoff_nm: float = 0.45,
    pca_mass_weighting: bool = False,
    cluster_cutoff_nm: float = 0.2,
    analysis_cpu_threads: int = 0,
    generate_complex_only: bool = False,
    multimer_mode: bool = False,
    capture_effective_reference: bool = False,
    rmsd_reference_mode: str = "first_analyzed_frame",
    system_type: str = "protein-ligand",
    sasa_assembly_policy: str = "auto",
) -> dict[str, Any]:
    """Run the selected analyses on external files and export CSV/plots + a summary.

    Returns a JSON-serialisable dict with produced files, per-file CSVs, plot
    paths, the free-energy basins (if PCA + basins were selected), warnings and a
    machine-readable list of what ran.
    """
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体分析选项必须是布尔值。")
    if heavy_analysis_sampling_mode not in {"auto", "full", "capped"}:
        raise StandaloneAnalysisError(
            "重型分析采样模式必须是 auto、full 或 capped。"
        )
    inputs = deepcopy(inputs)
    inputs.primary_ligand_resname = resolve_primary_ligand_resname(inputs)
    ok, problems = inputs.runnable()
    if not ok:
        raise StandaloneAnalysisError("；".join(problems))

    output_dir = Path(output_dir)
    # Standalone's full-result cache may miss because one observable definition
    # changed.  Exact command checkpoints are the per-observable reuse boundary;
    # enable their verified reuse for the programmatic default runner too.
    boundary = AnalysisExecutionBoundary(output_dir, {
        role: getattr(inputs, role) for role in ("topology", "trajectory", "coordinates", "energy", "index")
    }, dataset_id=inputs.dataset_id, binding_paths=inputs.binding_paths)
    runner = runner or _default_standalone_runner(output_dir)
    runner = BoundAnalysisRunner(runner, boundary)

    def note(message: str) -> None:
        check = getattr(runner, "raise_if_cancelled", None)
        if callable(check):
            check()
        if progress is not None:
            progress(message)
        boundary.verify_sources()

    note(f"Dataset: {inputs.dataset_label or inputs.dataset_id or inputs.topology}")
    for role, label in (("topology", "topology"), ("trajectory", "trajectory"),
                        ("coordinates", "coordinates"), ("energy", "energy"), ("index", "index")):
        note(f"Source {label}: {getattr(inputs, role)}")
    note(f"Output directory: {boundary.root}")
    note("PROVENANCE_POLICY_PREFLIGHT: PASS")
    # Preflight above is stat/readability-only. Freeze content at the actual
    # source-consumption boundary, sharing existing sampling/checkpoint hashes.
    boundary.source_identity()

    chosen = normalize_selection(selection)
    if end_ns is not None and float(start_ns) > float(end_ns):
        raise StandaloneAnalysisError(
            f"分析起始时间 {float(start_ns):g} ns 不能晚于"
            f"结束时间 {float(end_ns):g} ns。"
        )
    start_ps = max(0.0, float(start_ns) * 1000.0)
    end_ps = None if end_ns is None else float(end_ns) * 1000.0
    # Stage A precedes topology conversion, capability probes and trajectory
    # preprocessing.  It reads indexed frame metadata, not all coordinates.
    sampling = choose_analysis_sampling(
        inputs.topology,  # type: ignore[arg-type]
        inputs.trajectory if inputs.trajectory is not None else inputs.coordinates,  # type: ignore[arg-type]
        0 if heavy_analysis_sampling_mode == "full" else max_analysis_frames,
        start_ps=start_ps, end_ps=end_ps,
        cache_path=output_dir / ".analysis_cache" / "sampling.json",
    )
    preflight_profile = build_trajectory_capability_profile(
        sampling.get("selected_interval_frames"), chosen,
        reference_mode=rmsd_reference_mode,
        selected_start_ps=start_ps, selected_end_ps=end_ps,
    )
    if preflight_profile.is_single_frame:
        note("轨迹能力预检：所选区间仅 1 帧；动态分析不适用，静态指标继续。")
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
    # Build the run-owned coordinate/index groups before checking the cache.
    # Contact atom basis is a realized scientific input: if heavy groups cannot
    # be constructed, the analysis uses an explicit all-atom fallback and must
    # not reuse a cache whose definition was heavy-atom based.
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
    boundary.register_generated(index, parents=[coordinates, *([inputs.index] if inputs.index else [])], role="analysis_index")
    contact_heavy_groups_available = bool(
        groups.get("Receptor_Heavy") is not None
        and all(
            groups.get(f"{name}_Heavy") is not None
            for name in ligand_groups
        )
    )
    contact_atom_basis = (
        "heavy-atom" if contact_heavy_groups_available else "all_atom_fallback"
    )
    capabilities_path = output_dir / "logs" / "gromacs_analysis_capabilities.json"
    capabilities = probe_analysis_features(
        gmx,
        runner,
        capabilities_path,
        cwd=output_dir / "logs",
    )
    backend_fingerprint = scientific_backend_fingerprint(capabilities)
    metric_definitions = planned_metric_definitions(
        chosen, index=index, ligand_groups=list(ligand_groups),
        capabilities=capabilities, contact_cutoff_nm=contact_cutoff_nm,
        contact_atom_basis=contact_atom_basis,
        receptor_group="Protein" if groups.get("Protein") is not None else "Nucleic",
        system_type=system_type, sasa_assembly_policy=sasa_assembly_policy,
    )
    cache_signature, cache_signature_payload = _analysis_cache_signature(
        inputs,
        chosen,
        start_ns=float(start_ns),
        end_ns=end_ns,
        gmx=gmx,
        max_analysis_frames=max_analysis_frames,
        heavy_analysis_sampling_mode=heavy_analysis_sampling_mode,
        analysis_cpu_threads=analysis_cpu_threads,
        generate_complex_only=generate_complex_only,
        animation_max_frames=animation_max_frames,
        animation_fps=animation_fps,
        language=language,
        multimer_mode=multimer_mode,
        aggregate_fingerprint=aggregate_fingerprint,
        rmsd_reference_mode=normalize_rmsd_reference_mode(rmsd_reference_mode),
        free_energy_temperature_K=free_energy_temperature_K,
        contact_cutoff_nm=contact_cutoff_nm,
        contact_atom_basis=contact_atom_basis,
        scientific_backend_fingerprint=backend_fingerprint,
        pca_mass_weighting=pca_mass_weighting,
        cluster_cutoff_nm=cluster_cutoff_nm,
        metric_definitions=metric_definitions,
        system_type=system_type, sasa_assembly_policy=sasa_assembly_policy,
    )
    cached_summary = _load_complete_analysis_cache(
        output_dir, cache_signature, cache_signature_payload,
    )
    if cached_summary is not None:
        boundary.verify_sources()
        if cached_summary.get("trust_status") == AnalysisStatus.LEGACY_UNVERIFIED.value:
            note("发现旧版分析缓存：仅返回 LEGACY_UNVERIFIED 清单，不创建可信 manifest。")
            note("完成。")
            return cached_summary
        note(
            "分析缓存命中：输入指纹、分析项目、时间范围、采样、PBC/拟合、"
            "GROMACS 与 AutoGMX 版本全部一致，直接复用完整结果。"
        )
        note("完成。")
        boundary.source_identity()
        return cached_summary
    # A pre-v0.6.14 cache is inventory-only.  Preserve its files and make the
    # trust state explicit; never promote it into a new trusted publication.
    legacy_summary_path = output_dir / "analysis_summary.json"
    # A marker-only failed publication must never become an inventory cache.
    legacy_generation = publication_gate_before(output_dir)
    if legacy_summary_path.is_file() and not any(
        (output_dir / item).is_file() for item in (
            "manifest/artifact_manifest.json", "manifest/run_manifest.json",
            "results/analysis_results.json", "analysis_results.json",
        )
    ):
        try:
            legacy_summary = json.loads(legacy_summary_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            legacy_summary = None
        if isinstance(legacy_summary, dict) and legacy_summary.get("cache_signature") == cache_signature:
            legacy_summary["cache_hit"] = True
            legacy_summary["trust_status"] = AnalysisStatus.LEGACY_UNVERIFIED.value
            legacy_summary["legacy_unverified"] = True
            legacy_summary["summary_json"] = str(legacy_summary_path)
            note("发现旧版分析缓存：仅返回 LEGACY_UNVERIFIED 清单，不创建可信 manifest。")
            boundary.verify_sources()
            publication_gate_after(output_dir, legacy_generation)
            return legacy_summary
    options = selection_to_options(chosen, start_ns=start_ns, end_ns=end_ns)
    options["rmsd_reference_mode"] = normalize_rmsd_reference_mode(rmsd_reference_mode)
    options["analysis_cpu_threads"] = max(0, int(analysis_cpu_threads))
    options["trajectory_preprocessed_time_range"] = True
    options["multimer_mode"] = multimer_mode
    options["aggregate_group"] = aggregate_group
    options["aggregate_fingerprint"] = aggregate_fingerprint
    options["analysis_definition_digest"] = cache_signature_payload.get(
        "analysis_definition_digest"
    )
    options["execution_digest"] = cache_signature_payload.get("execution_digest")
    options["presentation_digest"] = cache_signature_payload.get("presentation_digest")
    options["scientific_backend_fingerprint"] = backend_fingerprint
    options["contact_cutoff_nm"] = float(contact_cutoff_nm)
    options["pca_mass_weighting"] = bool(pca_mass_weighting)
    options["cluster_cutoff_nm"] = float(cluster_cutoff_nm)
    options["pbc_pipeline"] = (
        MULTIMER_PBC_PIPELINE
        if multimer_mode
        else MONOMER_PBC_PIPELINE
    )

    note("准备坐标与索引…")
    sampling["trajectory_capability_preflight"] = preflight_profile.as_dict()
    sampling["requested_sampling"] = {
        "requested_max_frames": max(0, int(max_analysis_frames)),
        "time_window_ps": {"start": start_ps, "end": end_ps},
        "heavy_analysis_sampling_mode": heavy_analysis_sampling_mode,
    }
    sampling["estimated_sampling"] = {
        key: sampling.get(key)
        for key in (
            "original_total_frames", "selected_interval_frames", "frame_stride",
            "estimated_analyzed_frames",
        )
    }
    sampling_warnings: list[str] = []
    sampling_path = output_dir / "analysis_sampling.json"
    _write_analysis_sampling(sampling_path, sampling)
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

    note("分析前已解析并缓存当前 GROMACS 科学 backend 指纹。")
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
        multimer_mode=multimer_mode,
        contact_cutoff_nm=contact_cutoff_nm,
        contact_atom_basis=contact_atom_basis,
        pca_mass_weighting=pca_mass_weighting,
        cluster_cutoff_nm=cluster_cutoff_nm,
    )
    plan.update({
        "execution_binding": boundary.as_dict(),
        "multimer_mode": multimer_mode,
        "aggregate_group": aggregate_group,
        "aggregate_fingerprint": aggregate_fingerprint,
        "pbc_pipeline": options["pbc_pipeline"],
    })
    plan["scientific_definition"].update(metric_definitions)
    # Keep progress in memory; the published plan is written inside the
    # pending transaction after realization is complete.
    plan_path = output_dir / "analysis_plan.json"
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
        capture_effective_reference=(
            bool(capture_effective_reference)
            or (
                "rmsd" in chosen
                and options["rmsd_reference_mode"] == "first_analyzed_frame"
                and preflight_profile.decisions["rmsd"].runnable
            )
        ),
        generate_complex_only=bool(generate_complex_only),
        multimer_mode=multimer_mode,
    )
    admit_preprocessed_trajectories(boundary, processed)

    try:
        actual = actual_sampling_from_role_evidence(
            Path(processed["fitted"]),
            (processed.get("trajectory_roles") or {}).get("aligned"),
            expected_stride=1,
        )
        sampling["actual_sampling"] = actual.as_dict()
        if actual.status != "OK":
            sampling_warnings.append(
                f"SAMPLING_PROVENANCE_MISMATCH: effective trajectory time axis is {actual.status}"
            )
    except (ImportError, OSError, ValueError, TypeError, StopIteration) as exc:
        sampling["actual_sampling"] = {
            "status": "UNAVAILABLE",
            "reason": str(exc),
        }
        sampling_warnings.append(
            "SAMPLING_PROVENANCE_MISMATCH: actual effective trajectory timestamps could not be read"
        )

    heavy_limit = max(0, int(max_analysis_frames))
    heavy_sampling = prepare_heavy_analysis_trajectory(
        gmx,
        inputs.topology,  # type: ignore[arg-type]
        processed["fitted"],
        index,
        output_dir / "processed" / "heavy",
        groups,
        runner,
        estimated_frames=sampling.get("source_interval_frame_count", sampling.get("selected_interval_frames")),
        max_frames=heavy_limit,
        sampling_mode=heavy_analysis_sampling_mode,
        source_interval_frames=sampling.get("source_interval_frame_count", sampling.get("selected_interval_frames")),
        planned_stride=int(sampling.get("frame_stride", 1)),
    )
    admit_heavy_trajectory(boundary, heavy_sampling, Path(processed["fitted"]))
    sampling["heavy_analyses"] = {
        key: (str(value) if isinstance(value, Path) else value)
        for key, value in heavy_sampling.items()
    }
    if Path(str(heavy_sampling["trajectory"])) != Path(str(processed["fitted"])):
        try:
            heavy_actual = read_actual_sampling_evidence(
                Path(str(heavy_sampling["trajectory"])),
                expected_stride=heavy_sampling.get("frame_stride", 1),
            )
            sampling["heavy_analyses"]["actual_sampling"] = heavy_actual.as_dict()
            if heavy_actual.status != "OK":
                sampling_warnings.append(
                    "SAMPLING_PROVENANCE_MISMATCH: heavy-analysis time axis is "
                    + heavy_actual.status
                )
        except (ImportError, OSError, ValueError, TypeError) as exc:
            sampling["heavy_analyses"]["actual_sampling"] = {
                "status": "UNAVAILABLE", "reason": str(exc),
            }
    else:
        sampling["heavy_analyses"]["actual_sampling"] = dict(
            sampling.get("actual_sampling") or {}
        )
    validate_heavy_sampling_cap(
        heavy_sampling, sampling["heavy_analyses"]["actual_sampling"],
    )
    plan["execution_binding"] = boundary.as_dict()
    plan["sampling"] = dict(sampling)
    plan["actual_sampling"] = dict(sampling.get("actual_sampling") or {})
    plan["heavy_analysis_sampling"] = dict(sampling.get("heavy_analyses") or {})
    plan["effective_trajectory"] = {
        key: str(value) for key, value in processed.items()
        if isinstance(value, (str, Path))
    }
    plan["trajectory_roles"] = dict(processed.get("trajectory_roles") or {})
    plan["scientific_definition"].update({
        "geometry_trajectory_hash": (processed.get("trajectory_roles") or {}).get("geometry", {}).get("sha256"),
        "aligned_trajectory_hash": (processed.get("trajectory_roles") or {}).get("aligned", {}).get("sha256"),
        "contact_cutoff_nm": float(contact_cutoff_nm),
        "pca_mass_weighting": bool(pca_mass_weighting),
        "rmsd_reference_mode": options.get("rmsd_reference_mode"),
        "actual_sampling_evidence": dict(sampling.get("actual_sampling") or {}),
        **metric_definitions,
    })
    plan_path = output_dir / "analysis_plan.json"
    _write_analysis_sampling(sampling_path, sampling)
    if heavy_sampling.get("shared"):
        note(
            "重型分析共享采样轨迹：PCA、聚类和 DCCM 预计使用 "
            f"{int(heavy_sampling['estimated_output_frames']):,} 个均匀帧；"
            "完整时间窗保持不变，末端与最后采样帧最多相差一个采样步长。"
        )
    options["analysis_reference_structure"] = str(processed["reference"])
    options["geometry_analysis_trajectory"] = str(processed["geometry"])
    options["geometry_reference_structure"] = str(processed["geometry_reference"])
    options["trajectory_role_evidence"] = dict(processed.get("trajectory_roles") or {})
    options["geometry_analysis_sampling"] = dict(sampling.get("actual_sampling") or {})
    options["effective_pbc_reference"] = str(processed.get("pbc_reference", ""))
    options["heavy_analysis_trajectory"] = str(heavy_sampling["trajectory"])
    options["heavy_analysis_sampling"] = dict(sampling["heavy_analyses"])

    try:
        spatial_analysis = prepare_v10_spatial_analysis_trajectories(
            gmx, Path(processed["geometry_reference"]), Path(processed["geometry"]),
            Path(processed["geometry_reference"]), index,
            output_dir / "processed" / "spatial", groups, runner,
            system_type=system_type, sasa_assembly_policy=sasa_assembly_policy,
            prepare_sasa="sasa" in chosen,
            prepare_ligand_pose=(
                bool(ligand_groups) and bool({"rmsd", "rmsf"} & set(chosen))
            ),
            multichain_geometry_evidence=multichain_geometry_anchor_evidence(
                processed, multimer_mode=multimer_mode,
            ),
        )
    except (ImportError, OSError, ValueError, TypeError, StopIteration) as exc:
        spatial_analysis = {
            "trajectory_roles": {}, "analysis_commands": {},
            "sasa_spatial_definition": {
                "status": "INVALID", "code": "SASA_ASSEMBLY_INPUT_INVALID",
                "reason": str(exc), "geometry_validation_status": "INVALID",
            } if "sasa" in chosen else None,
            "ligand_image_definition": {
                "status": "INVALID", "code": "LIGAND_RELATIVE_IMAGE_UNAVAILABLE",
                "reason": str(exc), "trajectory_role": "ReceptorRelativeLigandTrajectory",
                "image_anchor": "Receptor", "pocket_tether": False,
            } if bool({"rmsd", "rmsf"} & set(chosen)) else None,
        }
        sampling_warnings.append(f"V10_SPATIAL_PREPARATION_FAILED: {exc}")
    admit_spatial_trajectories(boundary, spatial_analysis, Path(processed["geometry"]))
    processed["spatial_analysis"] = spatial_analysis
    processed["trajectory_roles"].update(spatial_analysis.get("trajectory_roles") or {})
    options["trajectory_role_evidence"] = dict(processed["trajectory_roles"])
    options["sasa_analysis_trajectory"] = str(spatial_analysis.get("sasa_analysis_trajectory") or "")
    options["receptor_relative_ligand_trajectory"] = str(
        spatial_analysis.get("receptor_relative_ligand_trajectory") or ""
    )
    options["sasa_spatial_definition"] = dict(spatial_analysis.get("sasa_spatial_definition") or {})
    options["ligand_image_definition"] = dict(spatial_analysis.get("ligand_image_definition") or {})
    plan["trajectory_roles"] = dict(processed["trajectory_roles"])
    plan["effective_trajectory"].update({
        key: str(value) for key, value in spatial_analysis.items()
        if isinstance(value, (str, Path))
    })
    plan["scientific_definition"].update({
        key: spatial_analysis[key] for key in (
            "sasa_spatial_definition", "ligand_image_definition",
        ) if isinstance(spatial_analysis.get(key), Mapping)
    })
    plan_path = output_dir / "analysis_plan.json"

    # Stage B uses the actual materialized numerical trajectories.  Heavy
    # sampling can turn a multi-frame selected interval into one frame.
    role_counts: dict[str, int] = {}
    for role, record in (processed.get("trajectory_roles") or {}).items():
        if isinstance(record, Mapping) and isinstance(record.get("frame_count"), int):
            role_counts[str(role)] = int(record["frame_count"])
    heavy_actual_record = (sampling.get("heavy_analyses") or {}).get("actual_sampling") or {}
    if isinstance(heavy_actual_record.get("frame_count"), int):
        role_counts["heavy"] = int(heavy_actual_record["frame_count"])
    aligned_actual_record = sampling.get("actual_sampling") or {}
    realized_selected_count = aligned_actual_record.get("frame_count")
    if not isinstance(realized_selected_count, int):
        realized_selected_count = sampling.get("selected_interval_frames")
    try:
        capability_profile = build_trajectory_capability_profile(
            realized_selected_count, chosen,
            reference_mode=options["rmsd_reference_mode"],
            selected_start_ps=start_ps, selected_end_ps=end_ps,
            role_frame_counts=role_counts, stage="realized",
        )
    except ValueError as exc:
        raise StandaloneAnalysisError(str(exc)) from exc
    realized_selection = capability_profile.realized_selection(chosen)
    blocked_selection = {
        name: decision.as_dict()
        for name, decision in capability_profile.decisions.items()
        if not decision.runnable
    }
    for name in blocked_selection:
        options[name] = False
    options["trajectory_capability_profile"] = capability_profile.as_dict()
    sampling["trajectory_capability_realized"] = capability_profile.as_dict()
    plan["trajectory_capability"] = capability_profile.as_dict()
    plan["requested_analyses"] = list(chosen)
    plan["realized_analyses"] = list(realized_selection)
    plan["not_applicable_analyses"] = blocked_selection
    for task in plan.get("analysis_tasks", []):
        name = task.get("analysis") if isinstance(task, dict) else None
        if name in blocked_selection:
            task["capability_status"] = blocked_selection[name]["status"]
            task["capability_reason"] = blocked_selection[name]["reason"]
    plan_path = output_dir / "analysis_plan.json"
    _write_analysis_sampling(sampling_path, sampling)
    if blocked_selection:
        note("轨迹能力门控：" + "、".join(
            f"{name}({item['reason']})" for name, item in blocked_selection.items()
        ))

    note("运行所选分析…")
    standard = run_standard_analyses(
        gmx, inputs.topology, processed["fitted"], inputs.energy, index,  # type: ignore[arg-type]
        output_dir / "analysis", groups, options, runner,
    )
    boundary.verify_sources()
    apply_capability_to_standard_outcomes(standard, capability_profile)
    pbc_reference_path = Path(str(processed.get("pbc_reference", "")))
    try:
        pbc_reference_hash = hash_file_sha256(pbc_reference_path) if pbc_reference_path.is_file() else None
    except OSError:
        pbc_reference_hash = None
    standard["trajectory_validation"] = validate_scientific_evidence(
        "trajectory",
        {
            "pbc_pipeline": options.get("pbc_pipeline"),
            **(
                {
                    "effective_pbc_reference": str(pbc_reference_path),
                    "effective_pbc_reference_sha256": pbc_reference_hash,
                }
                if processed.get("pbc_reference") else {}
            ),
        },
    ).to_dict()
    standard["sampling_validation"] = validate_scientific_evidence(
        "sampling",
        {
            "actual_sampling": sampling.get("actual_sampling"),
            # PBC reconstruction intentionally retains every frame in the
            # selected interval.  The heavy-analysis cap is a later derived
            # trajectory and must not make the effective-trajectory validator
            # report a false mismatch.
            "recorded_frame_count": sampling.get("selected_interval_frames"),
        },
    ).to_dict()
    pca_trace = next(
        (
            dict(trace)
            for trace in (standard.get("provenance") or {}).values()
            if isinstance(trace, Mapping) and trace.get("analysis") == "pca"
        ),
        None,
    )
    standard["pca_validation"] = validate_scientific_evidence(
        "pca",
        pca_trace or {
            "parameters": {
                "mass_weighted": bool(options.get("pca_mass_weighting", False)),
                "mwa_flag": "-mwa" if options.get("pca_mass_weighting") else None,
                "pbc_flag": None,
                "tool_fit_flag": [],
            },
            "actual_command": {
                "mass_weighted": bool(options.get("pca_mass_weighting", False)),
                "fit_flag": [],
                "pbc_flag": None,
            },
        },
    ).to_dict()
    pca_confidence_assessment = dict(
        (standard.get("pca_diagnostics") or {}).get("PCAConfidenceAssessment")
        or {}
    )
    standard["fel_validation"] = validate_scientific_evidence(
        "fel",
        {
            "low_confidence": standard["pca_validation"].get("status")
            in {AnalysisStatus.SUSPECT.value, AnalysisStatus.INVALID.value},
            "PCA_LOW_CONFIDENCE": standard["pca_validation"].get("code")
            == "PCA_LOW_CONFIDENCE",
            "PCAConfidenceAssessment": pca_confidence_assessment,
        },
    ).to_dict()
    for validation in (
        standard["trajectory_validation"], standard["sampling_validation"],
        standard["pca_validation"], standard["fel_validation"],
    ):
        if validation.get("status") not in {AnalysisStatus.SUCCESS.value, AnalysisStatus.WARNING.value}:
            standard.setdefault("warnings", []).append(
                f"{validation.get('code')}: {validation.get('message')}"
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
    animation_warnings: list[str] = []
    if "trajectory_animation" in chosen and "trajectory_animation" in realized_selection:
        note("生成覆盖完整时间范围的整体轨迹动画…")
        from .animation import AnimationUnavailable, generate_trajectory_animation

        try:
            animation = generate_trajectory_animation(
                inputs.topology,  # type: ignore[arg-type]
                processed["fitted"],
                output_dir / "animation",
                max_frames=animation_max_frames,
                fps=animation_fps,
                progress=animation_progress,
                cancel_check=getattr(runner, "raise_if_cancelled", None),
            )
        except AnimationUnavailable as exc:
            diagnostic = {
                "schema_version": 1,
                **exc.as_dict(),
                "message": (
                    "动画已跳过；数值分析、图片和报告继续生成。"
                    "请检查文件可读性、路径与读取器兼容性，并用 gmx check 检查轨迹；"
                    "该错误本身不能证明轨迹损坏。"
                ),
            }
            animation_dir = output_dir / "animation"
            animation_dir.mkdir(parents=True, exist_ok=True)
            diagnostic_path = animation_dir / "trajectory_animation.json"
            diagnostic_path.write_text(
                json.dumps(diagnostic, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            animation = {
                **diagnostic,
                "diagnostic": str(diagnostic_path),
            }
            warning = (
                f"整体轨迹动画已跳过（{exc.stage}）：{exc.error}；"
                "其余数值分析和报告继续生成。"
            )
            animation_warnings.append(warning)
            note(warning)
    elif "trajectory_animation" in chosen:
        decision = capability_profile.decisions["trajectory_animation"]
        animation = {
            "status": "NOT_APPLICABLE", "reason": decision.reason,
            "frame_count": decision.frame_count,
        }
        standard.setdefault("analysis_outcomes", []).append({
            "id": "trajectory_animation:capability-gate",
            "analysis": "trajectory_animation", "target": "capability-gate",
            "status": "not-applicable", "outputs": [],
            "reason": decision.reason, "capability_status": decision.status,
            "frame_count": decision.frame_count,
        })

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

    # Derived FEL products are current outcomes in their own right.  They are
    # never inferred from stale files, and every output carries the PCA/FEL
    # confidence evidence used by the existing trust adapter.
    pca_ok = outcome_was_produced(
        standard.get("analysis_outcomes", ()), "pca", "pc1-pc2-projection",
    )
    pca_validation_status = str(
        standard.get("pca_validation", {}).get("status") or ""
    )
    pca_invalid = pca_validation_status == AnalysisStatus.INVALID.value
    pca_usable = pca_ok and not pca_invalid

    def record_derived(
        analysis: str, outputs: Sequence[str], reason: str | None = None,
    ) -> None:
        decision = capability_profile.decisions.get(analysis)
        status = (
            "not-applicable" if decision is not None and not decision.runnable else
            "upstream-missing" if not pca_usable else
            "failed" if reason else
            "produced"
        )
        outcome_id = f"{analysis}:pc1-pc2-projection"
        standard.setdefault("analysis_outcomes", []).append({
            "id": outcome_id,
            "analysis": analysis,
            "target": "pc1-pc2-projection",
            "status": status,
            "outputs": [str(item) for item in outputs],
            "reason": (
                decision.reason if status == "not-applicable" else
                "PCA projection was not produced or failed scientific validation"
                if not pca_usable else reason
            ),
            "capability_status": decision.status if decision else None,
            "frame_count": decision.frame_count if decision else None,
            "temporal_semantics": "SNAPSHOT" if decision and decision.frame_count == 1 else "TIME_SERIES",
        })
        for output in outputs:
            standard.setdefault("provenance", {})[str(output)] = {
                "analysis": analysis,
                "validation_kind": "fel",
                "outcome_id": outcome_id,
                "status": status,
                "output": str(output),
                "source": str(pc12),
                "time_window_ns": {"start": start_ns, "end": end_ns},
                "temperature_K": free_energy_temperature_K,
                "low_confidence": pca_validation_status in {
                    AnalysisStatus.SUSPECT.value,
                    AnalysisStatus.INVALID.value,
                },
                "PCA_LOW_CONFIDENCE": standard.get("pca_validation", {}).get(
                    "code"
                ) == "PCA_LOW_CONFIDENCE",
                "PCAConfidenceAssessment": pca_confidence_assessment,
            }

    # A surface can be requested independently of basin identification.  When
    # both products are selected they intentionally use separate output roots
    # so each result has one unambiguous artifact owner.
    if 'free_energy_landscape' in chosen:
        pc12 = output_dir / 'analysis' / 'pca' / 'pc1_pc2.xvg'
        if pca_usable and "free_energy_landscape" in realized_selection:
          try:
            outputs = free_energy_landscape(
                pc12, output_dir / 'analysis' / 'free_energy_landscape' / 'pc1_pc2_fes',
                free_energy_temperature_K,
            )
            images = [str(item) for item in outputs if Path(item).suffix in {'.png', '.svg', '.pdf', '.tiff'}]
            plots.extend(images)
            figure_records.append({
                'source': str(pc12), 'kind': 'free_energy_landscape',
                **figure_trace(pc12), 'files': images,
                'title': '基于 PC1–PC2 概率的相对自由能景观',
            })
            record_derived("free_energy_landscape", outputs)
          except (OSError, ValueError) as exc:
              plot_warnings.append(f'free-energy landscape: {exc}')
              record_derived("free_energy_landscape", (), str(exc))
        else:
            record_derived("free_energy_landscape", ())

    # Free-energy basin analysis reuses the PCA projection when both were selected.
    basins: dict[str, Any] = {}
    if "free_energy_basins" in chosen:
        note("分析自由能盆地…")
        pc12 = output_dir / "analysis" / "pca" / "pc1_pc2.xvg"
        if pca_usable and "free_energy_basins" in realized_selection:
            try:
                from .energy_landscape import analyze_energy_landscape
                basins = analyze_energy_landscape(
                    pc12, output_dir / "analysis" / "free_energy_landscape" / "pc1_pc2_basins",
                    temperature_K=free_energy_temperature_K,
                    coordinate_names=("PC1", "PC2"),
                    pca_confidence=pca_confidence_assessment,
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
                basin_outputs = [
                    str(item) for item in basins.get("outputs", [])
                ]
                if basins.get("summary_json"):
                    basin_outputs.append(str(basins["summary_json"]))
                record_derived("free_energy_basins", basin_outputs)
            except Exception as exc:
                plot_warnings.append(f"free-energy basins: {exc}")
                record_derived("free_energy_basins", (), str(exc))
        else:
            note("跳过自由能盆地：当前 PCA 投影未成功生成。")
            record_derived("free_energy_basins", ())

    # Derived analyses are explicitly linked to the current PCA outcome;
    # stale files from a previous execution therefore cannot become evidence.
    # ``record_derived`` above owns the current FEL outcomes; no filesystem
    # scan is used to infer them.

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

    standard["frame_sources"] = build_frame_sources(
        standard.get("analysis_outcomes", []),
        processed.get("trajectory_roles") or {},
        sampling.get("heavy_analyses") or {},
        projection_source=output_dir / "analysis" / "pca" / "pc1_pc2.xvg",
    )

    # Freeze the numerical trust snapshot before rendering any narrative.
    atoms, _box = parse_gro(coordinates)
    object_registry = {
        "receptor_group": (
            "Receptor" if groups.get("Receptor") is not None else "Protein"
        ),
        "ligand_resnames": list(inputs.ligand_resnames),
        "primary_ligand_resname": inputs.primary_ligand_resname,
        "multimer_mode": multimer_mode,
        "aggregate_group": aggregate_group,
    }
    boundary.source_identity()
    provenance = build_run_provenance(
        # The output directory is the generated-artifact containment root.
        # Input roles may independently carry explicit external-input scope.
        root=output_dir, project_id=output_dir.name,
        workflow_version=__version__, analysis_version=__version__,
        tpr=Path(inputs.topology),
        source_trajectory=Path(inputs.trajectory or coordinates),
        analysis_trajectory=Path(processed["fitted"]),
        input_structure=coordinates, system_atom_count=len(atoms),
        energy=inputs.energy, user_index=inputs.index,
        object_registry=object_registry, start_ps=start_ps, end_ps=end_ps,
        trajectory_frames=sampling.get("selected_interval_frames"),
    )
    report_evidence = build_bound_report_evidence(
        standard=standard,
        outcomes=standard.get("analysis_outcomes", []),
        trajectory_capability=capability_profile.as_dict(),
        frame_sources=standard.get("frame_sources", []),
        run_id=provenance.run_id,
        execution_id=provenance.execution_id,
        trajectory_roles=processed.get("trajectory_roles") or {},
        heavy_sampling=sampling.get("heavy_analyses") or {},
    )
    if "trajectory_animation" in chosen and "trajectory_animation" in realized_selection:
        from .animation import record_animation_outcome
        record_animation_outcome(standard, animation, provenance)
    draft = adapt_current_analysis(
        output_dir, chosen, standard=standard, figure_records=figure_records,
        basins=basins, provenance=provenance, report_evidence=report_evidence,
    )
    result_snapshot = draft.freeze()

    # The shared transaction captures the current publication bundle before
    # rendering any report. Report writers use atomic replacement, while the
    # transaction supplies all-or-nothing rollback across the bundle.
    summary_path = output_dir / "analysis_summary.json"
    result_mirror = output_dir / "results" / "analysis_results.json"
    # Establish the durable pending marker before the report callback or any
    # subsequent summary/cache/manifest control is changed.  The transaction
    # owns rollback and the public loader remains fail-closed until commit.
    publication_transaction = PublicationTransaction(output_dir, provenance)
    _enter_standalone_report_rebuild(publication_transaction)
    transaction_closed = False

    def rollback_publication_bundle() -> None:
        # The transaction is the sole owner of rollback.  A second ad-hoc
        # snapshot restore could overwrite a newer writer after ownership was
        # lost, so never mutate controls outside its identity checks.
        nonlocal transaction_closed
        if not transaction_closed:
            exc_info = sys.exc_info()
            if exc_info[0] is None:
                # Empty-selection preparation is an explicit non-publication
                # abort. Supply its reason without swallowing exit errors.
                abort = RuntimeError("Empty-selection preparation has no scientific publication")
                exc_info = (type(abort), abort, None)
            try:
                publication_transaction.__exit__(*exc_info)
            finally:
                transaction_closed = True

    try:
        note("生成逐图科学解读与 MD/HTML/PDF 报告…")
        try:
            report = generate_scientific_report(
                output_dir, inputs.as_dict(), chosen,
                {
                    **standard,
                    "warnings": (
                        standard.get("warnings", [])
                        + animation_warnings
                        + plot_warnings
                    ),
                    "sampling": sampling,
                    "trajectory_capability": capability_profile.as_dict(),
                    "requested_analyses": list(chosen),
                    "realized_analyses": list(realized_selection),
                    "multimer_mode": multimer_mode,
                    "aggregate_group": aggregate_group,
                    "aggregate_fingerprint": aggregate_fingerprint,
                    "pbc_pipeline": options["pbc_pipeline"],
                },
                figure_records, basins=basins, language=language,
                result_snapshot=result_snapshot,
            )
        except Exception:
            rollback_publication_bundle()
            raise

        # Historical callers use an empty selection as a topology/index
        # preparation probe (not as a scientific publication).  Keep that
        # no-op path compatible, but make its non-result explicit and never
        # publish a trusted snapshot without a report bundle.
        if not chosen and isinstance(report, Mapping) and not report:
            rollback_publication_bundle()
            note("未选择分析项；仅返回多聚体/索引准备信息，不创建可信分析发布。")
            # Preparation metadata remains useful, but it is not a published
            # control. Never return a nonexistent (or prior trusted) plan as
            # though it described this preparation attempt.
            from uuid import uuid4
            preparation_plan = output_dir / "evidence" / ("preparation-" + uuid4().hex) / "analysis_plan.json"
            write_analysis_plan(preparation_plan, {
                **plan, "status": "preparation_only",
                "trust_status": AnalysisStatus.LEGACY_UNVERIFIED.value,
                "object_registry": object_registry,
            })
            return {
                "inputs": inputs.as_dict(),
                "selected_analyses": [],
                "time_range_ns": {"start": start_ns, "end": end_ns},
                "sampling": sampling,
                "sampling_record": str(sampling_path),
                "analysis_plan": str(preparation_plan),
                "gromacs_capabilities": capabilities,
                "generate_complex_only_trajectory": bool(generate_complex_only),
                "multimer_mode": multimer_mode,
                "aggregate_group": aggregate_group,
                "aggregate_fingerprint": aggregate_fingerprint,
                "pbc_pipeline": options["pbc_pipeline"],
                "produced": [],
                "plots": {},
                "figure_records": [],
                "csv_files": [],
                "matrices": {},
                "analysis_outcomes": [],
                "provenance": {},
                "free_energy_basins": {},
                "trajectory_animation": {},
                "report": {},
                "warnings": list(inputs.warnings),
                "cache_hit": False,
                "cache_signature": cache_signature,
                "trust_status": AnalysisStatus.LEGACY_UNVERIFIED.value,
                "legacy_unverified": True,
                "output_root": str(output_dir),
            }

        def verify_report_identity(value: Any) -> None:
            """Reject a report bundle that is not rendered from this snapshot."""
            expected = {
                "run_id": result_snapshot.run_id,
                "execution_id": result_snapshot.execution_id,
                "result_set_digest": result_snapshot.result_set_digest,
            }

            def check_payload(payload: Mapping[str, Any], source: str) -> None:
                if any(name not in payload for name in expected) or any(
                    payload.get(name) != expected[name] for name in expected
                ):
                    raise ValueError(f"Report identity is incomplete or mismatched: {source}")

            if not isinstance(value, Mapping):
                raise ValueError("Scientific report did not return a report mapping")
            check_payload(value, "report return payload")
            report_dir = output_dir / "report"
            expected_pdf = report_dir / "MD_analysis_report.pdf"
            required_files = [relative for object_id, relative in PUBLICATION_CONTROL_PATHS.items()
                              if object_id.startswith("report:")]
            missing = [relative for relative in required_files if not (output_dir / relative).is_file()]
            if missing:
                raise ValueError("Trusted report bundle is incomplete: " + ", ".join(missing))
            if value.get("pdf") != str(expected_pdf):
                raise ValueError(
                    "Trusted report PDF is unavailable or unreadable: "
                    + "; ".join(value.get("warnings", []))
                )
            for name in ("MD_analysis_report_trace.json", "report_manifest.json"):
                path = report_dir / name
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
                    raise ValueError(f"Report identity file is invalid: {path}") from exc
                if not isinstance(payload, Mapping):
                    raise ValueError(f"Report identity file is not an object: {path}")
                check_payload(payload, str(path))

        try:
            verify_report_identity(report)
        except Exception:
            rollback_publication_bundle()
            raise

        try:
            reuse_summary_path, reuse_counters = write_reuse_summary(
                output_dir, runner, standard,
            )
        except Exception:
            rollback_publication_bundle()
            raise
        # Realized identity and the final plan are part of publication too.
        try:
            summary = {
                "execution_binding": boundary.as_dict(),
                "inputs": inputs.as_dict(),
                "selected_analyses": chosen,
                "requested_analyses": list(chosen),
                "realized_analyses": list(realized_selection),
                "not_applicable_analyses": blocked_selection,
                "trajectory_capability": capability_profile.as_dict(),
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
                "trajectory_roles": dict(processed.get("trajectory_roles") or {}),
                "spatial_analysis": dict(processed.get("spatial_analysis") or {}),
                "geometry_trajectory_hash": (processed.get("trajectory_roles") or {}).get("geometry", {}).get("sha256"),
                "aligned_trajectory_hash": (processed.get("trajectory_roles") or {}).get("aligned", {}).get("sha256"),
                "metric_definitions": metric_definitions,
                "planned_analysis_definition": build_planned_analysis_definition(
                    inputs={item["role"]: {"sha256": item["sha256"], "format": item["format"]}
                            for item in cache_signature_payload["inputs"]},
                    selected_analyses=chosen,
                    time_range_ns={"start": start_ns, "end": end_ns},
                    scientific_options=cache_signature_payload["analysis_definition"],
                ),
                "contact_atom_basis": contact_atom_basis,
                "scientific_backend_fingerprint": backend_fingerprint,
                "input_locations": dict(cache_signature_payload.get("input_locations") or {}),
                "analysis_cpu_threads": int(standard.get("analysis_cpu_threads", 1)),
                "requested_analysis_cpu_threads": max(0, int(analysis_cpu_threads)),
                "produced": standard.get("produced", []),
                "plots": plots,
                "figure_records": figure_records,
                "csv_files": csv_files,
                "matrices": standard.get("matrices", {}),
                "analysis_outcomes": standard.get("analysis_outcomes", []),
                "frame_sources": standard.get("frame_sources", []),
                "analysis_reuse_summary": str(reuse_summary_path),
                "analysis_reuse_counters": reuse_counters,
                "sasa_observable_statuses": standard.get("sasa_observable_statuses", {}),
                "provenance": standard_provenance,
                "free_energy_basins": basins,
                "trajectory_animation": animation,
                "report": report,
                "warnings": (
                    list(inputs.warnings)
                    + sampling_warnings
                    + standard.get("warnings", [])
                    + animation_warnings
                    + plot_warnings
                ),
                "cache_hit": False,
                "cache_signature": cache_signature,
                "analysis_definition_digest": cache_signature_payload.get(
                    "analysis_definition_digest"
                ),
                "execution_digest": cache_signature_payload.get("execution_digest"),
                "presentation_digest": cache_signature_payload.get("presentation_digest"),
            }
            realized_definition = build_realized_analysis_definition(
                planned=summary["planned_analysis_definition"],
                realized={
                    "trajectory_roles": dict(processed.get("trajectory_roles") or {}),
                    "spatial_analysis": dict(spatial_analysis),
                    "metric_definitions": metric_definitions,
                    "actual_commands": {
                        str(path): (trace.get("parameters") or {}).get("actual_command")
                        for path, trace in standard_provenance.items()
                        if isinstance(trace, Mapping) and isinstance(trace.get("parameters"), Mapping)
                    },
                    "standard_provenance": standard_provenance,
                    "sasa_observable_definition_digests": {
                        f"{(trace.get('parameters') or {}).get('observable_type')}::{trace.get('outcome_id')}":
                            (trace.get("parameters") or {}).get("observable_definition_digest")
                        for trace in standard_provenance.values()
                        if isinstance(trace, Mapping)
                        and trace.get("analysis") == "sasa"
                        and isinstance(trace.get("parameters"), Mapping)
                        and (trace.get("parameters") or {}).get("observable_definition_digest")
                    },
                },
            )
            summary["planned_analysis_definition_digest"] = planned_analysis_definition_digest(
                summary["planned_analysis_definition"]
            )
            summary["realized_analysis_definition"] = realized_definition
            summary["realized_analysis_definition_digest"] = realized_analysis_definition_digest(
                realized_definition
            )
            plan["planned_analysis_definition"] = summary["planned_analysis_definition"]
            plan["planned_analysis_definition_digest"] = summary["planned_analysis_definition_digest"]
            plan["realized_analysis_definition"] = realized_definition
            plan["realized_analysis_definition_digest"] = summary["realized_analysis_definition_digest"]
            write_analysis_plan(plan_path, plan)
            summary["output_root"] = str(output_dir)
            summary["trust_snapshot"] = {
                "run_id": result_snapshot.run_id,
                "execution_id": result_snapshot.execution_id,
                "result_set_digest": result_snapshot.result_set_digest,
            }
            summary["result_set_digest"] = result_snapshot.result_set_digest
            summary["trust_manifest"] = str(output_dir / "manifest" / "artifact_manifest.json")
            summary["trust_snapshot_path"] = str(output_dir / "results" / "analysis_results.json")
            summary["summary_json"] = str(summary_path)
            cache_manifest_path = (
                output_dir / ".analysis_cache" / "analysis_manifest.json"
            ).resolve()
            summary["cache_manifest"] = str(cache_manifest_path)
        except Exception:
            rollback_publication_bundle()
            raise
        try:
            summary = compact_repeated_metadata(normalize_runtime_metadata(summary, copy=False))
            atomic_write_json(summary_path, summary)
        except Exception:
            rollback_publication_bundle()
            raise
        # Narrative/control files are registered separately from numerical
        # results, preserving the canonical frozen digest.
        # Register only the generated report bundle.  Recursive traversal of the
        # report return dictionary can accidentally re-register numerical figures
        # (and would make publication-control records alter the numerical digest).
        try:
            for object_id, relative in PUBLICATION_CONTROL_PATHS.items():
                draft.artifacts.register_file(
                    output_dir / relative, analysis_id="publication_control", object_id=object_id,
                    status=AnalysisStatus.NOT_APPLICABLE, method="publication control",
                    method_version=__version__, analysis_definition_digest=cache_signature,
                    source_hashes={"analysis_trajectory": provenance.analysis_trajectory.sha256},
                )
        except Exception:
            rollback_publication_bundle()
            raise
        # Control artifacts are deliberately not appended to the numerical
        # registry: report, summary, mirror and trace all retain one canonical D1
        # snapshot digest. The verifier permits only the explicitly typed control
        # records above to remain unreferenced by numerical results.
        published_snapshot = result_snapshot

        try:
            boundary.source_identity()
            publish_manifest_revision(
                output_dir, provenance, tuple(draft.artifacts._records.values()),
                results=published_snapshot.results, publication_state="analysis_complete",
                allow_new_execution=True, transaction=publication_transaction,
            )
            write_frozen_registry(result_mirror, published_snapshot)
            boundary.source_identity()
        except Exception:
            rollback_publication_bundle()
            raise
        try:
            cache_manifest = _write_analysis_cache(
                output_dir, cache_signature, cache_signature_payload, summary,
            )
            if cache_manifest.resolve() != cache_manifest_path:
                raise RuntimeError("analysis cache manifest path changed unexpectedly")
            boundary.verify_sources()
            note("完成。")
            boundary.source_identity()
        except Exception:
            rollback_publication_bundle()
            raise
        try:
            verify_publication_candidate(output_dir, publication_transaction)
            boundary.source_identity()
            publication_transaction.commit()
        except Exception:
            rollback_publication_bundle()
            raise
        publication_transaction.__exit__(None, None, None)
        transaction_closed = True
        return summary
    finally:
        if not transaction_closed:
            publication_transaction.__exit__(*sys.exc_info())


def resolve_execution_inputs(paths: Sequence[Path], *, include_ligand_resnames: Sequence[str] = ()) -> AnalysisInputs:
    """Admit exactly one explicit dataset; never rank a broad inventory to run."""
    from .input_datasets import discover_analysis_datasets
    from .input_binding import AnalysisInputContractError

    for raw in paths:
        if not Path(raw).expanduser().exists():
            raise AnalysisInputContractError(f"SELECTED_SOURCE_INPUT_MISSING: {raw}")
    discovery = discover_analysis_datasets(paths)
    if len(discovery.datasets) != 1 or not discovery.datasets[0].selectable:
        topologies = {path for item in discovery.datasets for path in item.inputs.candidates.get("TPR", [])}
        trajectories = {path for item in discovery.datasets for path in item.inputs.candidates.get("轨迹", [])}
        code = ("AMBIGUOUS_TOPOLOGY" if len(topologies) > 1 else
                "AMBIGUOUS_TRAJECTORY" if len(trajectories) > 1 else "SELECTED_SOURCE_INPUT_MISSING")
        raise AnalysisInputContractError(f"{code}: select one unambiguous dataset or explicit TPR/trajectory files")
    inputs = deepcopy(discovery.datasets[0].inputs)
    inputs.ligand_resnames = list(dict.fromkeys([*inputs.ligand_resnames, *include_ligand_resnames]))
    return inputs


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
    heavy_analysis_sampling_mode: str = "auto",
    free_energy_temperature_K: float | None = None,
    contact_cutoff_nm: float = 0.45,
    pca_mass_weighting: bool = False,
    cluster_cutoff_nm: float = 0.2,
    analysis_cpu_threads: int = 0,
    generate_complex_only: bool = False,
    multimer_mode: bool = False,
    include_ligand_resnames: Sequence[str] | None = None,
    primary_ligand_resname: str | None = None,
    system_type: str = "protein-ligand",
    sasa_assembly_policy: str = "auto",
) -> dict[str, Any]:
    """Convenience: discover inputs from paths, then run the analysis."""
    inputs = resolve_execution_inputs(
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
        heavy_analysis_sampling_mode=heavy_analysis_sampling_mode,
        free_energy_temperature_K=free_energy_temperature_K,
        contact_cutoff_nm=contact_cutoff_nm,
        pca_mass_weighting=pca_mass_weighting,
        cluster_cutoff_nm=cluster_cutoff_nm,
        analysis_cpu_threads=analysis_cpu_threads,
        generate_complex_only=generate_complex_only,
        multimer_mode=multimer_mode,
        system_type=system_type,
        sasa_assembly_policy=sasa_assembly_policy,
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
        "--heavy-analysis-sampling-mode", choices=["auto", "full", "capped"],
        default="auto",
        help="重型分析采样策略：auto 使用请求上限，full 使用全部帧，capped 显式使用上限",
    )
    parser.add_argument(
        "--temperature-k", type=float, default=None,
        help="FEL 温度（K）；省略时只输出无量纲采样概率景观，不假定 310 K",
    )
    parser.add_argument(
        "--contact-cutoff-nm", type=float, default=0.45,
        help="重原子通用接触 cutoff（nm，默认 0.45；记录在 provenance 中）",
    )
    parser.add_argument(
        "--pca-mass-weighted", action="store_true",
        help="显式对 PCA/DCCM 启用 gmx covar -mwa；默认使用非质量加权笛卡尔协方差",
    )
    parser.add_argument(
        "--cluster-cutoff-nm", type=float, default=0.2,
        help="GROMOS Backbone clustering cutoff（nm，默认 0.2；仅为可配置 preset）",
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
        "--system-type",
        choices=["protein", "protein-ligand", "protein-protein", "DNA", "RNA",
                 "enzyme-substrate", "metalloenzyme", "membrane-protein", "other"],
        default="protein-ligand",
        help="用于 SASA spatial assembly policy 的体系类型；膜/其他类别默认 fail closed",
    )
    parser.add_argument(
        "--sasa-assembly-policy", choices=["auto", *sorted(SASA_ASSEMBLY_POLICIES)],
        default="auto",
        help="SASA component spatial assembly policy；membrane_or_extended_system 与 independent_solutes 当前不支持",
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

    try:
        inputs = resolve_execution_inputs(
            [Path(item) for item in parsed.inputs],
            include_ligand_resnames=[*parsed.ligand_resname,
                *([parsed.primary_ligand_resname] if parsed.primary_ligand_resname else [])],
        )
    except Exception as exc:
        print(f"无法开始分析：{exc}", file=sys.stderr)
        return 2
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
            heavy_analysis_sampling_mode=parsed.heavy_analysis_sampling_mode,
            free_energy_temperature_K=parsed.temperature_k,
            contact_cutoff_nm=parsed.contact_cutoff_nm,
            pca_mass_weighting=parsed.pca_mass_weighted,
            cluster_cutoff_nm=parsed.cluster_cutoff_nm,
            analysis_cpu_threads=parsed.analysis_cpu_threads,
            generate_complex_only=parsed.generate_complex_only,
            multimer_mode=parsed.multimer_mode,
            system_type=parsed.system_type,
            sasa_assembly_policy=parsed.sasa_assembly_policy,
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
