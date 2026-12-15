"""Standard GROMACS trajectory analyses."""

from __future__ import annotations

import logging
import os
import re
import math
import json
import hashlib
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from analysis.plotting import read_xvg
from analysis.provenance import digest_json, hash_file_sha256
from analysis.commands import ResolvedAnalysisCommand, resolve_analysis_command
from analysis.capabilities import hbond_geometry_command_flags
from analysis.metric_pbc import ContactDefinition, resolve_metric_pbc_policy
from analysis.selection_identity import build_selection_identity
from analysis.result_model import AnalysisStatus
from analysis.scientific_validation import (
    SASAPrevalidatedGeometry,
    make_sasa_prevalidated_geometry,
    reuse_prevalidated_sasa_geometry,
    validate_scientific_evidence,
)
from analysis.sasa_validation_runtime import SASAValidationRuntimeContext
from analysis.sasa_surface import audit_sasa_surface, validate_sasa_output_subset
from analysis.trajectory_roles import AnalysisTrajectoryRouter
from analysis.trajectory_capability import decision_for_role
from analysis.scientific_identity import (
    GEOMETRY_UNFITTED_METRICS,
    SASA_COMPONENT_IMAGE_REFERENCE,
    SASA_IMAGE_POLICY_ID,
    SASA_MAPPING_DESCRIPTION,
    canonical_hbond_backend_family,
)
from analysis.pca_convergence import (
    build_anaeig_overlap_command,
    build_covariance_half_command,
    covariance_options_digest,
    gmx_eigenvector_subspace_overlap,
    parse_gmx_anaeig_overlap,
    split_half_time_windows,
)
from analysis.thermodynamics import (
    TimeSeriesDescriptiveStatistics,
    canonical_energy_term_name,
    parse_gmx_energy_statistics,
)
from workflow.runner import CommandRunner
from workflow.file_identity import with_strong_file_identity_scope
from workflow.components import COFACTORS
from workflow.system_builder import read_index_atom_groups as read_sasa_index_atom_groups


def _numbered_group_names(
    groups: Mapping[str, int],
    prefix: str,
    *,
    suffix: str = "",
) -> list[tuple[int, str]]:
    """Return available component groups in numeric rather than lexical order."""

    pattern = re.compile(
        rf"{re.escape(prefix)}(?P<number>[1-9][0-9]*){re.escape(suffix)}"
    )
    matched: list[tuple[int, str]] = []
    for raw_name, group_number in groups.items():
        if group_number is None:
            continue
        name = str(raw_name)
        match = pattern.fullmatch(name)
        if match is not None:
            matched.append((int(match.group("number")), name))
    return sorted(matched, key=lambda item: (item[0], item[1].casefold()))


def legacy_ligand_group_names(
    groups: Mapping[str, int | None],
) -> list[str]:
    """Return traditional per-resname ligand groups, never component groups."""

    component = re.compile(r"Ligand_Component_[1-9][0-9]*")
    # Heavy-atom companion groups are derived selections, not additional
    # ligands; counting them here would duplicate every analysis.
    derived = re.compile(r".*_Heavy")
    return [
        str(name) for name, number in groups.items()
        if number is not None
        and str(name).startswith("Ligand_")
        and component.fullmatch(str(name)) is None
        and derived.fullmatch(str(name)) is None
    ]


def _command_trajectory_sha256(
    trajectory_path: Path, role_record: Mapping[str, Any] | None,
) -> str | None:
    """Bind provenance to the command's actual ``-f`` artifact.

    The aligned role may describe the full fitted trajectory while a heavy
    command reads ``heavy_uniform.xtc``.  Reusing the role digest in that case
    would misidentify the executed frame set.
    """
    recorded_path = role_record.get("path") if isinstance(role_record, Mapping) else None
    recorded_sha = role_record.get("sha256") if isinstance(role_record, Mapping) else None
    if (recorded_path and recorded_sha
            and Path(str(recorded_path)).resolve() == Path(trajectory_path).resolve()):
        return str(recorded_sha)
    return hash_file_sha256(trajectory_path) if Path(trajectory_path).is_file() else None


def _run_optional(
    runner: CommandRunner,
    command: ResolvedAnalysisCommand,
    *,
    cwd: Path,
    inputs: list[Path],
    outputs: list[Path],
    stdin: str | None = None,
    env: Mapping[str, str] | None = None,
    diagnostics: dict[str, str] | None = None,
) -> tuple[bool, str | None]:
    if not isinstance(command, ResolvedAnalysisCommand):
        raise TypeError("_run_optional requires a pre-resolved command")
    resolved = command
    # Some Windows builds of mdmat sporadically crash at group selection.
    # Retry once only before any output exists, with identical scientific inputs.
    access_violation = (0xC0000005, -1073741819)
    for attempt in range(2):
        result = runner.run(
            resolved.argv, cwd=cwd, stdin=stdin, required_inputs=inputs,
            expected_outputs=outputs, allow_failure=True, env=env,
        )
        if result.returncode not in access_violation:
            break
        if attempt or resolved.subcommand != "mdmat" or not outputs or any(p.exists() for p in outputs):
            break
        runner.raise_if_cancelled()
        logging.getLogger(__name__).warning("mdmat exited with 0xC0000005 before writing output, retrying once")
    if diagnostics is not None:
        diagnostics["stdout"] = str(getattr(result, "stdout", "") or "")
        diagnostics["stderr"] = str(getattr(result, "stderr", "") or "")
        diagnostics["diagnostics_available"] = (
            "true" if getattr(result, "diagnostics_available", True) else "false"
        )
        diagnostics["resolved_command"] = json.dumps(
            resolved.to_dict(), ensure_ascii=False, sort_keys=True,
        )
    if result.returncode in access_violation:
        return False, f"{resolved.subcommand} exited with Windows access violation 0xC0000005"
    if result.returncode != 0:
        return False, (result.stdout + "\n" + result.stderr)[-1000:].strip()
    absent = [str(path) for path in outputs if not path.is_file() or path.stat().st_size == 0]
    if absent:
        return False, "Missing optional output: " + ", ".join(absent)
    return True, None


def _selection_group(name: str) -> str:
    """Return a safely quoted GROMACS group name for selection expressions."""
    return '"' + str(name).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _hbond_not_applicable(error: str | None) -> bool:
    """Recognize donor/acceptor absence across GROMACS diagnostic variants."""
    if not error:
        return False
    text = " ".join(str(error).replace("\r", "").split())
    no_donor = re.search(
        r"\b(?:has\s+)?no\s+(?:detectable\s+)?(?:hydrogen[- ]bond\s+)?donors?\b",
        text,
        flags=re.IGNORECASE,
    )
    no_acceptor = re.search(
        r"\b(?:has\s+)?no\s+(?:detectable\s+)?(?:hydrogen[- ]bond\s+)?acceptors?\b",
        text,
        flags=re.IGNORECASE,
    )
    return bool(no_donor and no_acceptor)


def _merge_sasa_validation_records(*records: Mapping[str, Any] | None) -> dict[str, Any]:
    """Keep the least trustworthy SASA evidence instead of the last writer."""

    severity = {
        "VALID": 1, "SUCCESS": 1, "PASS": 1,
        "SUSPECT": 2, "WARNING": 2, "LEGACY_UNVERIFIED": 2,
        "INVALID": 3, "FAILED": 3, "BLOCKED": 3,
    }
    selected: dict[str, Any] | None = None
    worst = 0
    for record in records:
        status = str(record.get("status") or "").upper() if isinstance(record, Mapping) else ""
        rank = severity.get(status, 3)
        candidate = dict(record) if isinstance(record, Mapping) and status in severity else {
            "status": "INVALID",
            "code": "SASA_VALIDATION_STATUS_MISSING",
            "message": "SASA scientific validation status is absent or unrecognized",
        }
        if rank > worst:
            selected, worst = candidate, rank
        elif (
            rank == worst and selected is not None
            and not str(selected.get("code") or "").strip()
            and str(candidate.get("code") or "").strip()
        ):
            selected["code"] = candidate["code"]
    if selected is None:
        selected, worst = {
            "status": "INVALID",
            "code": "SASA_VALIDATION_STATUS_MISSING",
            "message": "SASA scientific validation evidence is absent",
        }, 3
    selected["status"] = {1: "SUCCESS", 2: "SUSPECT", 3: "INVALID"}[worst]
    if not str(selected.get("code") or "").strip():
        selected["code"] = {
            1: "VALIDATION_PASS", 2: "SASA_VALIDATION_SUSPECT",
            3: "SASA_VALIDATION_STATUS_MISSING",
        }[worst]
    if not str(selected.get("message") or "").strip():
        selected["message"] = "SASA scientific validation status was aggregated"
    selected["allows_scientific_interpretation"] = worst == 1
    # Severity chooses the primary failure, never the set of recorded checks.
    for record in records:
        if isinstance(record, Mapping):
            for field in ("membership_validation", "geometry_validation", "component_whole_validation"):
                if isinstance(record.get(field), Mapping):
                    selected.setdefault(field, dict(record[field]))
    return selected


def _aggregate_sasa_trust(items: Sequence[Mapping[str, Any]]) -> str:
    """Aggregate SASA trust with an explicit fail-closed precedence."""

    if not items:
        return "INVALID"
    if any(item.get("status") != "produced" for item in items):
        return "INVALID"
    severity = {
        "INVALID": 3, "FAILED": 3, "BLOCKED": 3,
        "SUSPECT": 2, "WARNING": 2, "LEGACY_UNVERIFIED": 2,
        "VALID": 1, "SUCCESS": 1, "PASS": 1,
    }
    worst = 0
    for item in items:
        records = [item.get("scientific_validation")]
        provenance_record = item.get("provenance")
        if not isinstance(provenance_record, Mapping):
            return "INVALID"
        records.append(provenance_record.get("scientific_validation"))
        if any(not isinstance(record, Mapping) for record in records):
            return "INVALID"
        for record in records:
            status = str(record.get("status") or "").upper()
            if status not in severity:
                return "INVALID"
            worst = max(worst, severity[status])
    if worst >= 3:
        return "INVALID"
    if worst == 2:
        return "SUSPECT"
    return "VALID"


def _index_group_sizes(path: Path, *names: str) -> tuple[int | None, ...]:
    """Return atom counts for index groups, or None when unavailable.

    A selection is only fully identified by its name *and* its size, so the
    RMSD provenance records both (spec §34).
    """
    try:
        from workflow.system_builder import read_index_atom_groups

        groups = read_index_atom_groups(Path(path))
    except Exception:  # noqa: BLE001 - provenance must never break the analysis
        return tuple(None for _ in names)
    return tuple(
        len(groups[name]) if isinstance(groups.get(name), list) else None
        for name in names
    )


def _hbond_element_status(tpr: Path, index: Path) -> dict[str, str]:
    """Preflight only explicit TPR elements; never infer chemistry from names."""
    from workflow.system_builder import read_index_atom_groups
    try:
        from MDAnalysis.topology.TPRParser import TPRParser
        topology = TPRParser(str(tpr)).parse()
        elements = getattr(getattr(topology, 'elements', None), 'values', None)
        groups = read_index_atom_groups(index)
        result = {}
        for group, members in groups.items():
            if not group.startswith('Ligand'):
                continue
            if not members or min(members) < 1 or max(members) > topology.n_atoms:
                result[group] = 'unknown-elements'
                continue
            values = {
                str(elements[i - 1]).strip().upper() if elements[i - 1] is not None else ''
                for i in members
            } if elements is not None else {''}
            result[group] = (
                'unknown-elements' if '' in values
                else 'no-candidates' if values <= {'C', 'H'}
                else 'candidates'
            )
        return result
    except (ImportError, OSError, ValueError, EOFError, AttributeError, IndexError):
        # A topology-parser mismatch must not suppress a GROMACS calculation.
        return {}


def _concise_error(error: str | None) -> str:
    """Reduce a GROMACS diagnostic to one report-safe sentence.

    Complete stdout/stderr remains in ``commands.log``.  Analysis summaries
    should not duplicate a multi-page GROMACS banner or a failed fallback
    transcript, as happened in the v0.5.17 real-world report.
    """
    if not error:
        return "command failed without a diagnostic"
    text = str(error).replace("\r", "")
    if _hbond_not_applicable(text):
        return "selected group has no detectable hydrogen-bond donor or acceptor atoms"
    fatal = re.search(
        r"Fatal error:\s*(.+?)(?:\n\s*\n|\n-[-]+\n|$)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fatal:
        return " ".join(fatal.group(1).split())[:500]
    missing = re.search(r"Missing optional output:.+", text, flags=re.IGNORECASE)
    if missing:
        return " ".join(missing.group(0).split())[:500]
    useful = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
        and not set(line.strip()) <= {"-"}
        and "For more information" not in line
        and "website at " not in line
    ]
    return " ".join((useful[-1:] or [text.strip()]))[:500]


def _insufficient_diagnostic(reason: str, **details: Any) -> dict[str, Any]:
    """Return an explicit unavailable diagnostic rather than an ambiguous null."""

    return {
        "status": "INSUFFICIENT_DATA",
        "reason": reason,
        **details,
    }


def _projection_columns(path: Path) -> tuple[np.ndarray, np.ndarray | None]:
    """Read an anaeig projection as coordinates plus an optional time axis.

    ``gmx anaeig -2d`` commonly writes two columns (PC1, PC2), while some
    wrappers/fixtures retain time as the first of three columns.  A two-column
    projection must not have its PC1 coordinate relabelled as time.
    """

    data = read_xvg(Path(path))
    columns = [np.asarray(column, dtype=float) for column in data.get("columns", ())]
    if len(columns) >= 3:
        times, coordinates = columns[0], np.column_stack(columns[1:3])
    elif len(columns) == 2:
        times, coordinates = None, np.column_stack(columns[:2])
    else:
        raise ValueError("PCA projection requires PC1 and PC2 columns")
    if coordinates.ndim != 2 or coordinates.shape[1] < 2:
        raise ValueError("PCA projection does not contain two coordinate series")
    finite_rows = np.all(np.isfinite(coordinates[:, :2]), axis=1)
    if times is not None:
        finite_rows &= np.isfinite(times)
    coordinates = coordinates[finite_rows, :2]
    times = None if times is None else times[finite_rows]
    return coordinates, times


def _cosine_content(
    values: np.ndarray,
    component: int,
    times: np.ndarray | None = None,
) -> float | None:
    """Return Hess cosine content for one ordered principal-coordinate series."""

    series = np.asarray(values, dtype=float)
    if series.ndim != 1 or series.size < 3 or not np.all(np.isfinite(series)):
        return None
    use_uniform_frame_axis = times is None
    if use_uniform_frame_axis:
        reduced_time = np.linspace(0.0, 1.0, series.size)
    else:
        times = np.asarray(times, dtype=float)
        if (
            times.shape != series.shape
            or not np.all(np.isfinite(times))
            or not np.all(np.diff(times) > 0)
        ):
            return None
        duration = float(times[-1] - times[0])
        if duration <= 0:
            return None
        reduced_time = (times - float(times[0])) / duration
    integrate = getattr(np, "trapezoid", None) or getattr(np, "trapz")
    series_mean = (
        float(np.mean(series))
        if use_uniform_frame_axis else
        float(integrate(series, x=reduced_time))
    )
    series = series - series_mean
    denominator = float(integrate(series * series, x=reduced_time))
    if denominator <= np.finfo(float).eps:
        return None
    reference = np.cos(float(component) * math.pi * reduced_time)
    projection = float(integrate(series * reference, x=reduced_time))
    # Round-off can move a mathematically bounded value a few ulps outside
    # [0, 1].  Clipping is numerical stabilization, not a confidence rewrite.
    return float(np.clip(2.0 * projection * projection / denominator, 0.0, 1.0))


def _dominant_covariance_direction(coordinates: np.ndarray) -> np.ndarray | None:
    """Return a stable leading direction for a two-dimensional projection."""

    points = np.asarray(coordinates, dtype=float)
    if points.ndim != 2 or points.shape[0] < 4 or points.shape[1] < 2:
        return None
    covariance = np.cov(points[:, :2], rowvar=False, ddof=1)
    if covariance.shape != (2, 2) or not np.all(np.isfinite(covariance)):
        return None
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    scale = max(float(abs(eigenvalues[-1])), np.finfo(float).eps)
    if float(eigenvalues[-1] - eigenvalues[-2]) / scale <= 1e-8:
        # A degenerate covariance has no identifiable leading direction; an
        # arbitrary LAPACK direction would falsely imply convergence.
        return None
    return np.asarray(eigenvectors[:, -1], dtype=float)


def _direction_overlap(first: np.ndarray, second: np.ndarray) -> float:
    """Squared canonical overlap, invariant to eigenvector sign."""

    return float(np.clip(float(np.dot(first, second)) ** 2, 0.0, 1.0))


def _matrix_subspace_overlap(first: Any, second: Any) -> float | None:
    """Return the RMS canonical overlap of two explicit eigenvector bases."""

    try:
        a = np.asarray(first, dtype=float)
        b = np.asarray(second, dtype=float)
    except (TypeError, ValueError):
        return None
    if a.ndim == 1:
        a = a[:, None]
    if b.ndim == 1:
        b = b[:, None]
    if a.ndim != 2 or b.ndim != 2 or a.shape[0] != b.shape[0]:
        return None
    if not a.size or not b.size or not np.all(np.isfinite(a)) or not np.all(np.isfinite(b)):
        return None
    qa, _ = np.linalg.qr(a)
    qb, _ = np.linalg.qr(b)
    dimensions = min(qa.shape[1], qb.shape[1])
    if dimensions < 1:
        return None
    canonical = np.linalg.svd(qa.T @ qb, compute_uv=False)[:dimensions]
    return float(np.mean(np.square(np.clip(canonical, 0.0, 1.0))))


def _effective_sample_size(values: np.ndarray) -> float | None:
    """Estimate ESS using the initial-positive autocorrelation sequence."""

    series = np.asarray(values, dtype=float)
    if series.ndim != 1 or series.size < 4 or not np.all(np.isfinite(series)):
        return None
    series = series - float(np.mean(series))
    variance = float(np.dot(series, series))
    if variance <= np.finfo(float).eps:
        return None
    correlation_sum = 0.0
    # Beyond n/2 the estimate is noise-dominated and cannot improve an
    # initial-positive-sequence estimate.
    for lag in range(1, series.size // 2 + 1):
        correlation = float(np.dot(series[:-lag], series[lag:]) / variance)
        if not math.isfinite(correlation) or correlation <= 0.0:
            break
        correlation_sum += correlation
    return float(np.clip(series.size / (1.0 + 2.0 * correlation_sum), 1.0, series.size))


def _load_replica_basis(value: Any) -> np.ndarray | None:
    """Load vectors only from a metadata-bearing compatible-basis record."""

    if not isinstance(value, Mapping):
        return None
    required = (
        "fit_reference_hash", "fit_group", "measure_group", "atom_mapping_hash",
        "mass_weighting", "number_of_modes", "pbc_policy", "covariance_options_digest",
    )
    if any(value.get(key) in (None, "") for key in required):
        return None
    vectors_value = value.get("vectors")
    if isinstance(vectors_value, (str, os.PathLike, Path)):
        path = Path(vectors_value)
        if path.suffix.casefold() == ".npy":
            try:
                return np.asarray(np.load(path, allow_pickle=False), dtype=float)
            except (OSError, TypeError, ValueError):
                return None
        try:
            return np.asarray(np.loadtxt(path), dtype=float)
        except (OSError, TypeError, ValueError):
            return None
    try:
        return np.asarray(vectors_value, dtype=float)
    except (TypeError, ValueError):
        return None


def _compatible_gmx_subspace_evidence(value: Any) -> dict[str, Any] | None:
    """Accept overlap only when two same-definition covariance runs exist."""

    if not isinstance(value, Mapping):
        return None
    required = (
        "fit_reference_hash", "fit_reference_path", "fit_group", "measure_group",
        "atom_mapping_hash", "atom_mapping_indices", "index_sha256", "index_path",
        "effective_trajectory_sha256", "effective_trajectory_path",
        "first_eigenvector_sha256", "second_eigenvector_sha256",
        "eigenvector_output", "eigenvector2_output",
        "mass_weighting", "number_of_modes", "pbc_policy",
        "covariance_fit_flags", "covariance_pbc_flag",
        "covariance_options_digest", "first_covariance_command",
        "second_covariance_command", "overlap_command",
    )
    if (
        value.get("type") != "EigenvectorSubspaceOverlapEvidence"
        or value.get("source") != "gmx covar TRR eigenvectors + NumPy SVD"
        or value.get("same_fitting_structure") is not True
        or any(value.get(key) in (None, "") for key in required)
    ):
        return None
    try:
        overlap = float(value.get("value"))
        first_count = int(value.get("first_half_frames"))
        second_count = int(value.get("second_half_frames"))
        mode_count = int(value.get("number_of_modes"))
        mode_indices = [int(item) for item in value.get("mode_indices", ())]
        native_overlap = float(value.get("native_gromacs_overlap_value"))
        native_difference = float(value.get("native_gromacs_rounding_difference"))
        first_command = [str(item) for item in value["first_covariance_command"]]
        second_command = [str(item) for item in value["second_covariance_command"]]
        overlap_command = [str(item) for item in value["overlap_command"]]
    except (TypeError, ValueError):
        return None
    def scientific_covariance_args(command: list[str]) -> list[str]:
        ignored = {"-o", "-v", "-b", "-e"}
        result: list[str] = []
        index = 0
        while index < len(command):
            if command[index] in ignored:
                index += 2
            else:
                result.append(command[index])
                index += 1
        return result

    covariance_inputs_match = (
        scientific_covariance_args(first_command)
        == scientific_covariance_args(second_command)
    )
    common_s_values: list[str | None] = []
    common_n_values: list[str | None] = []
    common_f_values: list[str | None] = []
    for flag, destination in (
        ("-s", common_s_values), ("-n", common_n_values), ("-f", common_f_values),
    ):
        for command in (first_command, second_command):
            position = command.index(flag) if flag in command else -1
            destination.append(
                command[position + 1]
                if position >= 0 and position + 1 < len(command) else None
            )
    fit_flags = [str(item) for item in value.get("covariance_fit_flags", ())]
    covariance_pbc_flag = value.get("covariance_pbc_flag")
    index_path = Path(str(value.get("index_path") or ""))
    fit_reference_path = Path(str(value.get("fit_reference_path") or ""))
    effective_trajectory_path = Path(
        str(value.get("effective_trajectory_path") or "")
    )
    first_eigenvector_path = Path(str(value.get("eigenvector_output") or ""))
    second_eigenvector_path = Path(str(value.get("eigenvector2_output") or ""))
    atom_mapping_indices = value.get("atom_mapping_indices")
    atom_mapping_valid = False
    if index_path.is_file() and isinstance(atom_mapping_indices, list):
        try:
            from workflow.system_builder import read_index_atom_groups

            atom_mapping_valid = (
                read_index_atom_groups(index_path).get(str(value.get("measure_group")))
                == atom_mapping_indices
                and digest_json({
                    "index_group": str(value.get("measure_group")),
                    "atom_indices_1_based": atom_mapping_indices,
                }) == value.get("atom_mapping_hash")
                and hash_file_sha256(index_path) == value.get("index_sha256")
            )
        except (OSError, KeyError, TypeError, ValueError):
            atom_mapping_valid = False
    fit_reference_valid = bool(
        fit_reference_path.is_file()
        and hash_file_sha256(fit_reference_path) == value.get("fit_reference_hash")
    )
    effective_trajectory_valid = bool(
        effective_trajectory_path.is_file()
        and hash_file_sha256(effective_trajectory_path)
        == value.get("effective_trajectory_sha256")
    )
    eigenvector_files_valid = bool(
        first_eigenvector_path.is_file()
        and hash_file_sha256(first_eigenvector_path)
        == value.get("first_eigenvector_sha256")
        and second_eigenvector_path.is_file()
        and hash_file_sha256(second_eigenvector_path)
        == value.get("second_eigenvector_sha256")
    )
    fit_flags_valid = all(
        all(flag in command for flag in fit_flags)
        and ("-mwa" in command) == bool(value.get("mass_weighting"))
        and (not covariance_pbc_flag or str(covariance_pbc_flag) in command)
        for command in (first_command, second_command)
    )
    expected_options_digest = covariance_options_digest(
        fit_reference_hash=str(value.get("fit_reference_hash")),
        fit_group=str(value.get("fit_group")),
        measure_group=str(value.get("measure_group")),
        atom_mapping_hash=str(value.get("atom_mapping_hash")),
        mass_weighting=bool(value.get("mass_weighting")),
        pbc_policy=str(value.get("pbc_policy")),
        fit_flags=fit_flags,
        pbc_flag=(str(covariance_pbc_flag) if covariance_pbc_flag else None),
    )
    same_structure_path = value.get("fit_reference_path") and all(
        command[index + 1] == str(value.get("fit_reference_path"))
        for command in (first_command, second_command, overlap_command)
        for index, flag in enumerate(command[:-1])
        if flag == "-s"
    )
    eigenvector_inputs_match = bool(
        "-v" in overlap_command
        and "-v2" in overlap_command
        and overlap_command[overlap_command.index("-v") + 1]
        == str(first_eigenvector_path)
        and overlap_command[overlap_command.index("-v2") + 1]
        == str(second_eigenvector_path)
    )
    if (
        not math.isfinite(overlap) or not 0.0 <= overlap <= 1.0
        or not math.isfinite(native_overlap) or not 0.0 <= native_overlap <= 1.0
        or not math.isfinite(native_difference) or native_difference > 0.00051
        or value.get("native_gromacs_crosscheck")
        != "PASS_WITHIN_XVG_0.001_RESOLUTION"
        or mode_count < 1
        or mode_indices != list(range(1, mode_count + 1))
        or first_count < 2 or second_count < 2
        or len(first_command) < 2 or len(second_command) < 2
        or first_command[1] != "covar" or second_command[1] != "covar"
        or len(overlap_command) < 2 or overlap_command[1] != "anaeig"
        or "-over" not in overlap_command
        or "-v" not in overlap_command or "-v2" not in overlap_command
        or "-first" not in overlap_command
        or overlap_command[overlap_command.index("-first") + 1] != "1"
        or "-last" not in overlap_command
        or overlap_command[overlap_command.index("-last") + 1] != str(mode_count)
        or any(
            "-last" not in command
            or command[command.index("-last") + 1] != str(mode_count)
            for command in (first_command, second_command)
        )
        or value.get("first_covariance_options_digest")
        != value.get("second_covariance_options_digest")
        or value.get("covariance_options_digest")
        != value.get("first_covariance_options_digest")
        or value.get("covariance_options_digest") != expected_options_digest
        or not covariance_inputs_match
        or not fit_reference_valid
        or not effective_trajectory_valid
        or not eigenvector_files_valid
        or not eigenvector_inputs_match
        or not atom_mapping_valid
        or not fit_flags_valid
        or len(set(common_s_values)) != 1
        or len(set(common_n_values)) != 1
        or len(set(common_f_values)) != 1
        or common_s_values[0] != str(fit_reference_path)
        or common_n_values[0] != str(index_path)
        or common_f_values[0] != str(effective_trajectory_path)
        or not same_structure_path
    ):
        return None
    return {
        **dict(value),
        "value": overlap,
        "first_half_frames": first_count,
        "second_half_frames": second_count,
        "first_covariance_command": first_command,
        "second_covariance_command": second_command,
        "overlap_command": overlap_command,
    }


def _pca_eigenvalue_diagnostics(
    path: Path,
    projection_path: Path | None = None,
    *,
    projection: Path | None = None,
    replica_projection_paths: Sequence[Path] = (),
    replica_projections: Sequence[Path] = (),
    replica_eigenvectors: Sequence[Any] = (),
    split_half_eigenvector_subspace_overlap: Mapping[str, Any] | None = None,
    shared_pca_basis_id: str | None = None,
    projection_timestamps_ps: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Build spectrum, convergence and sampling diagnostics for PCA.

    Eigenvalues alone cannot establish convergence.  Projection-dependent
    diagnostics therefore carry an explicit ``INSUFFICIENT_DATA`` status when
    no usable PC1/PC2 series exists. The projection-direction statistic is a
    separate heuristic; a true split overlap requires two covariance analyses
    and `gmx anaeig -over`. Replica comparisons require shared or compatible
    basis metadata.
    """

    try:
        data = read_xvg(Path(path))
        values = [float(value) for value in (data.get("columns") or [[], []])[-1]]
        finite = [value for value in values if math.isfinite(value) and value >= 0]
    except (OSError, TypeError, ValueError, IndexError):
        finite = []
    total = float(sum(finite))
    explained = [value / total for value in finite] if total > 0 else []
    cumulative: list[float] = []
    running = 0.0
    for value in explained:
        running += value
        cumulative.append(running)

    selected_projection = projection_path or projection
    coordinates: np.ndarray | None = None
    times: np.ndarray | None = None
    projection_error: str | None = None
    if selected_projection is not None:
        try:
            coordinates, times = _projection_columns(Path(selected_projection))
        except (OSError, TypeError, ValueError, IndexError) as exc:
            projection_error = str(exc)
    cosine_times = times
    cosine_time_status = "PROJECTION_TIME_COLUMN" if times is not None else "UNIFORM_FRAME_ORDER"
    if cosine_times is None and projection_timestamps_ps is not None:
        candidate_times = np.asarray(projection_timestamps_ps, dtype=float)
        if (
            coordinates is not None
            and candidate_times.shape == (coordinates.shape[0],)
            and np.all(np.isfinite(candidate_times))
            and np.all(np.diff(candidate_times) > 0)
        ):
            cosine_times = candidate_times
            times = candidate_times
            cosine_time_status = "ACTUAL_TRAJECTORY_TIMESTAMPS"
        else:
            cosine_times = np.full(
                (coordinates.shape[0] if coordinates is not None else 0,),
                np.nan,
            )
            times = candidate_times
            cosine_time_status = "PROJECTION_TIMESTAMP_MISMATCH"

    if coordinates is None or coordinates.shape[0] < 3:
        unavailable_reason = (
            "PC1/PC2 projection was not provided"
            if selected_projection is None else
            f"PC1/PC2 projection is unusable: {projection_error or 'fewer than 3 finite frames'}"
        )
        cosine = _insufficient_diagnostic(
            unavailable_reason, pc1_status="INSUFFICIENT_DATA",
            pc2_status="INSUFFICIENT_DATA",
        )
        projection_orientation = _insufficient_diagnostic(
            unavailable_reason, heuristic=True,
            not_eigenvector_subspace_overlap=True,
        )
        sampling = _insufficient_diagnostic(unavailable_reason, frame_count=0)
    else:
        frame_count = int(coordinates.shape[0])
        pc1_cosine = _cosine_content(coordinates[:, 0], 1, cosine_times)
        pc2_cosine = _cosine_content(coordinates[:, 1], 2, cosine_times)
        cosine = {
            "status": (
                "CALCULATED"
                if pc1_cosine is not None and pc2_cosine is not None
                else "INSUFFICIENT_DATA"
            ),
            "pc1": pc1_cosine,
            "pc2": pc2_cosine,
            "pc1_status": "CALCULATED" if pc1_cosine is not None else "INSUFFICIENT_DATA",
            "pc2_status": "CALCULATED" if pc2_cosine is not None else "INSUFFICIENT_DATA",
            "method": "Hess ordered-series cosine content; PC i uses cos(i*pi*t/T)",
            "interpretation": (
                "High cosine content is a diffusion-like/poor-sampling warning; "
                "low cosine content does not prove convergence"
            ),
            "time_basis": (
                "actual projection timestamps"
                if cosine_time_status in {
                    "PROJECTION_TIME_COLUMN", "ACTUAL_TRAJECTORY_TIMESTAMPS",
                }
                else "uniform frame order because the projection has no recorded time column"
            ),
            "time_basis_status": cosine_time_status,
        }
        midpoint = frame_count // 2
        first_direction = _dominant_covariance_direction(coordinates[:midpoint])
        second_direction = _dominant_covariance_direction(coordinates[midpoint:])
        if frame_count < 20:
            projection_orientation = _insufficient_diagnostic(
                "at least 20 finite projection frames are required",
                frame_count=frame_count,
                heuristic=True,
                not_eigenvector_subspace_overlap=True,
            )
        elif first_direction is None or second_direction is None:
            projection_orientation = _insufficient_diagnostic(
                "one half has a degenerate or unusable projection covariance",
                frame_count=frame_count,
                heuristic=True,
                not_eigenvector_subspace_overlap=True,
            )
        else:
            projection_orientation = {
                "status": "CALCULATED",
                "value": _direction_overlap(first_direction, second_direction),
                "type": "AUTOGMX_HEURISTIC",
                "heuristic": True,
                "not_eigenvector_subspace_overlap": True,
                "method": "squared orientation similarity of dominant PC1-PC2 projection directions",
                "first_half_frames": midpoint,
                "second_half_frames": frame_count - midpoint,
            }

        pc1_ess = _effective_sample_size(coordinates[:, 0])
        pc2_ess = _effective_sample_size(coordinates[:, 1])
        ess_values = [value for value in (pc1_ess, pc2_ess) if value is not None]
        bins = max(4, min(20, int(round(math.sqrt(frame_count / 5.0)))))
        occupied_bins = 0
        total_bins = bins * bins
        try:
            histogram, _, _ = np.histogram2d(
                coordinates[:, 0], coordinates[:, 1], bins=bins,
            )
            occupied_bins = int(np.count_nonzero(histogram))
        except (TypeError, ValueError):
            total_bins = 0
        sampling = {
            "status": "CALCULATED",
            "frame_count": frame_count,
            "ordered_projection": True,
            "time_axis_status": (
                "NOT_RECORDED"
                if times is None else
                "STRICTLY_INCREASING"
                if times.size < 2 or bool(np.all(np.diff(times) > 0)) else
                "NON_MONOTONIC_OR_DUPLICATE"
            ),
            "time_span": (
                None if times is None or times.size < 2
                else float(times[-1] - times[0])
            ),
            "pc1_effective_sample_size": (
                None if pc1_ess is None else float(pc1_ess)
            ),
            "pc2_effective_sample_size": (
                None if pc2_ess is None else float(pc2_ess)
            ),
            "minimum_effective_sample_size": min(ess_values) if ess_values else None,
            "occupancy_grid_bins_per_axis": bins if total_bins else None,
            "occupied_bin_fraction": (
                float(occupied_bins / total_bins) if total_bins else None
            ),
            "unsampled_bin_fraction": (
                float(1.0 - occupied_bins / total_bins) if total_bins else None
            ),
            "occupancy_note": "descriptive PC1-PC2 bounding-box occupancy; not kinetic state evidence",
        }

    true_split = _compatible_gmx_subspace_evidence(
        split_half_eigenvector_subspace_overlap
    )
    split_half = (
        {
            "status": "CALCULATED",
            "value": float(true_split["value"]),
            "method": "gmx anaeig -over subspace overlap on first/second-half covariance eigenvectors",
            "type": "GROMACS_EIGENVECTOR_SUBSPACE_OVERLAP",
            "evidence": true_split,
        }
        if true_split is not None else
        _insufficient_diagnostic(
            "two compatible half-trajectory covariance eigenvector sets and gmx anaeig -over evidence are required"
        )
    )
    pairwise_replica: list[dict[str, Any]] = []

    explicit_bases: list[tuple[str, np.ndarray, dict[str, Any]]] = []
    for index, raw_basis in enumerate(replica_eigenvectors):
        basis = _load_replica_basis(raw_basis)
        if basis is not None and isinstance(raw_basis, Mapping):
            explicit_bases.append((f"replica_{index + 1}", basis, dict(raw_basis)))
    compatible_metadata = bool(explicit_bases) and all(
        all(
            explicit_bases[0][2].get(key) == item[2].get(key)
            for key in (
                "fit_reference_hash", "fit_group", "measure_group",
                "atom_mapping_hash", "mass_weighting", "number_of_modes",
                "pbc_policy", "covariance_options_digest",
            )
        )
        for item in explicit_bases[1:]
    )
    if compatible_metadata:
        for first_index in range(len(explicit_bases)):
            for second_index in range(first_index + 1, len(explicit_bases)):
                first_name, first_basis, _ = explicit_bases[first_index]
                second_name, second_basis, _ = explicit_bases[second_index]
                overlap = _matrix_subspace_overlap(first_basis, second_basis)
                if overlap is not None:
                    pairwise_replica.append({
                        "first": first_name,
                        "second": second_name,
                        "overlap": overlap,
                        "basis": "compatible covariance eigenvector subspace",
                    })
    replica_values = [float(item["overlap"]) for item in pairwise_replica]
    replica_overlap = (
        {
            "status": "CALCULATED",
            "value": float(np.mean(replica_values)),
            "minimum": min(replica_values),
            "pairwise": pairwise_replica,
            "pair_count": len(replica_values),
        }
        if replica_values else
        _insufficient_diagnostic(
            "replica bases lack a shared PCA basis or compatible fit/reference/atom-mapping evidence",
            pairwise=[],
            replica_count=len(explicit_bases),
            shared_pca_basis_id=shared_pca_basis_id,
        )
    )

    shared_projection_similarity = _insufficient_diagnostic(
        "shared PCA basis ID and at least two replica projections are required",
        shared_pca_basis_id=shared_pca_basis_id,
        heuristic=True,
    )
    replica_paths = tuple(replica_projection_paths or replica_projections or ())
    if shared_pca_basis_id and len(replica_paths) >= 2:
        directions: list[tuple[str, np.ndarray]] = []
        for raw_path in replica_paths:
            try:
                replica_coordinates, _ = _projection_columns(Path(raw_path))
                direction = _dominant_covariance_direction(replica_coordinates)
            except (OSError, TypeError, ValueError, IndexError):
                direction = None
            if direction is not None:
                directions.append((str(raw_path), direction))
        orientation_values = [
            _direction_overlap(directions[first][1], directions[second][1])
            for first in range(len(directions))
            for second in range(first + 1, len(directions))
        ]
        if orientation_values:
            shared_projection_similarity = {
                "status": "CALCULATED",
                "value": float(np.mean(orientation_values)),
                "pairwise_values": orientation_values,
                "shared_pca_basis_id": shared_pca_basis_id,
                "heuristic": True,
                "type": "AUTOGMX_HEURISTIC",
            }

    pc12 = float(sum(explained[:2])) if len(explained) >= 2 else None
    reasons: list[str] = []
    moderate_reasons: list[str] = []
    replica_comparison_kind = "eigenvector_subspace_overlap"
    if coordinates is None or coordinates.shape[0] < 20 or pc12 is None:
        confidence = "INSUFFICIENT_DATA"
        reasons.append("eigenvalue spectrum and at least 20 PC1/PC2 frames are required")
    else:
        frame_count = int(coordinates.shape[0])
        max_cosine = max(
            value for value in (cosine.get("pc1"), cosine.get("pc2"))
            if value is not None
        ) if any(value is not None for value in (cosine.get("pc1"), cosine.get("pc2"))) else None
        split_value = split_half.get("value")
        replica_value = replica_overlap.get("value")
        replica_comparison_kind = "eigenvector_subspace_overlap"
        if replica_value in (None, "INSUFFICIENT_DATA"):
            replica_value = shared_projection_similarity.get("value")
            replica_comparison_kind = "shared_basis_projection_orientation_similarity"
        if not isinstance(split_value, (int, float)) or not math.isfinite(float(split_value)):
            split_value = None
        if not isinstance(replica_value, (int, float)) or not math.isfinite(float(replica_value)):
            replica_value = None
        minimum_ess = sampling.get("minimum_effective_sample_size")
        unsampled = sampling.get("unsampled_bin_fraction")
        if pc12 < 0.20:
            reasons.append("PC1+PC2 explain less than 20% of covariance variance")
        elif pc12 < 0.40:
            moderate_reasons.append("PC1+PC2 explain less than 40% of covariance variance")
        if max_cosine is None:
            reasons.append("PC1/PC2 cosine content could not be calculated")
        elif max_cosine >= 0.50:
            reasons.append("high cosine content (>=0.50) indicates diffusion-like sampling")
        elif max_cosine >= 0.20:
            moderate_reasons.append("cosine content is elevated (>=0.20)")
        if split_value is None:
            reasons.append("true split-half covariance eigenvector overlap is unavailable")
        elif float(split_value) < 0.50:
            reasons.append("true split-half covariance eigenvector overlap is below the AutoGMX heuristic threshold")
        elif float(split_value) < 0.75:
            moderate_reasons.append("true split-half covariance eigenvector overlap is below the AutoGMX moderate threshold")
        if replica_value is not None:
            if float(replica_value) < 0.50:
                reasons.append(
                    f"replica {replica_comparison_kind.replace('_', ' ')} is below the AutoGMX heuristic threshold"
                )
            elif float(replica_value) < 0.75:
                moderate_reasons.append(
                    f"replica {replica_comparison_kind.replace('_', ' ')} is below the AutoGMX moderate threshold"
                )
        if minimum_ess is None or float(minimum_ess) < 10.0:
            reasons.append("effective sample size is below 10 or unavailable")
        elif float(minimum_ess) < 50.0:
            moderate_reasons.append("minimum effective sample size is below 50")
        if frame_count < 50:
            reasons.append("fewer than 50 projection frames were sampled")
        elif frame_count < 100:
            moderate_reasons.append("fewer than 100 projection frames were sampled")
        if unsampled is not None and float(unsampled) >= 0.80:
            reasons.append("at least 80% of the descriptive PC1-PC2 grid is unsampled")
        elif unsampled is not None and float(unsampled) >= 0.60:
            moderate_reasons.append("at least 60% of the descriptive PC1-PC2 grid is unsampled")
        confidence = "LOW" if reasons else "MODERATE" if moderate_reasons else "HIGH"
        if not reasons:
            reasons.extend(moderate_reasons)

    raw_metrics = {
        "pc1_variance_fraction": explained[0] if explained else None,
        "pc2_variance_fraction": explained[1] if len(explained) > 1 else None,
        "pc1_plus_pc2_variance_fraction": pc12,
        "pc1_cosine_content": cosine.get("pc1"),
        "pc2_cosine_content": cosine.get("pc2"),
        "split_half_eigenvector_subspace_overlap": split_half.get("value"),
        "split_half_eigenvector_subspace_overlap_status": split_half.get("status"),
        "split_half_projection_orientation_similarity": projection_orientation.get("value"),
        "replica_eigenvector_subspace_overlap": replica_overlap.get("value"),
        "replica_eigenvector_subspace_overlap_status": replica_overlap.get("status"),
        "replica_shared_basis_projection_similarity": shared_projection_similarity.get("value"),
        "replica_comparison_kind": replica_comparison_kind,
        "minimum_effective_sample_size": sampling.get("minimum_effective_sample_size"),
        "frame_count": sampling.get("frame_count"),
        "unsampled_fraction": sampling.get("unsampled_bin_fraction"),
    }
    assessment = {
        "type": "AUTOGMX_HEURISTIC",
        "schema_type": "PCAConfidenceAssessment",
        "policy_version": "v0.6.19-pca-confidence-v1",
        "level": confidence,
        "reasons": reasons,
        "supports_deterministic_interpretation": confidence in {"HIGH", "MODERATE"},
        "raw_metrics": raw_metrics,
        "heuristic_thresholds": {
            "pc1_pc2_variance_low_below": 0.20,
            "cosine_content_low_at_or_above": 0.50,
            "split_half_eigenvector_overlap_low_below": 0.50,
            "replica_eigenvector_overlap_low_below": 0.50,
            "minimum_frames": 20,
            "minimum_effective_samples": 10.0,
            "thresholds_are_universal": False,
        },
    }
    return {
        "eigenvalue_count": len(finite),
        "eigenvalues": finite,
        "explained_variance_ratio": explained,
        "cumulative_explained_variance": cumulative,
        "pc1_plus_pc2_variance": (
            pc12 if pc12 is not None else
            _insufficient_diagnostic("at least two finite non-negative eigenvalues are required")
        ),
        "cosine_content": cosine,
        "cosine_content_status": cosine.get("status"),
        "pc1_cosine_content": (
            cosine.get("pc1")
            if cosine.get("pc1") is not None else "INSUFFICIENT_DATA"
        ),
        "pc2_cosine_content": (
            cosine.get("pc2")
            if cosine.get("pc2") is not None else "INSUFFICIENT_DATA"
        ),
        # Retain simple top-level numeric values for existing report/JSON
        # consumers.  Rich method/status evidence lives beside them; an
        # unavailable value is explicit rather than a bare null placeholder.
        "pc1_variance_fraction": explained[0] if explained else None,
        "pc2_variance_fraction": explained[1] if len(explained) > 1 else None,
        "split_half_eigenvector_subspace_overlap": (
            split_half.get("value", "INSUFFICIENT_DATA")
        ),
        "split_half_eigenvector_subspace_overlap_status": split_half.get("status"),
        "split_half_eigenvector_subspace_overlap_details": split_half,
        "split_half_projection_orientation_similarity": (
            projection_orientation.get("value", "INSUFFICIENT_DATA")
        ),
        "split_half_projection_orientation_similarity_details": projection_orientation,
        "replica_eigenvector_subspace_overlap": (
            replica_overlap.get("value", "INSUFFICIENT_DATA")
        ),
        "replica_eigenvector_subspace_overlap_status": replica_overlap.get("status"),
        "replica_eigenvector_subspace_overlap_details": replica_overlap,
        "replica_shared_basis_projection_similarity": shared_projection_similarity,
        "replica_comparison_kind": replica_comparison_kind,
        "PCAConfidenceAssessment": assessment,
        "confidence_policy_type": "AUTOGMX_HEURISTIC",
        "raw_confidence_metrics": raw_metrics,
        "sampling_diagnostics": sampling,
        "confidence_assessment": confidence,
        "confidence_reasons": list(reasons),
    }


def write_distance_selection_file(
    path: Path,
    receptor: str,
    ligand_groups: Sequence[str],
    *,
    runner: Any = None,
    parents: Sequence[Path] = (),
) -> Path:
    """Write one named COM-distance selection per ligand."""
    validate_output = getattr(runner, "validate_native_output", None)
    register_input = getattr(runner, "register_native_input", None)
    if callable(validate_output):
        path = validate_output(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    receptor_group = _selection_group(receptor)
    lines = []
    for ligand in ligand_groups:
        selection_name = _selection_group(f"{receptor}-{ligand}")
        ligand_group = _selection_group(ligand)
        lines.append(
            f"{selection_name} com of group {receptor_group} "
            f"plus com of group {ligand_group};"
        )
    text = "\n".join(lines) + "\n"
    path.write_text(text, encoding="utf-8")
    if callable(register_input):
        register_input(path, parents=parents, role="distance_selection",
                       expected_sha256=hashlib.sha256(text.replace("\n", os.linesep).encode("utf-8")).hexdigest())
    return path


def split_batch_xvg(
    source: Path,
    ligand_groups: Sequence[str],
    targets: Sequence[Path],
) -> list[Path]:
    """Split a multi-series XVG using legends, never positional guessing."""
    if len(ligand_groups) != len(targets):
        raise ValueError("Ligand and target counts differ")
    data = read_xvg(source)
    columns = data["columns"]
    legends: Mapping[int, str] = data["legends"]
    if not legends:
        raise ValueError(f"Batch output has no series legends: {source}")
    used: set[int] = set()
    selected: list[tuple[str, int, Path]] = []
    for ligand, target in zip(ligand_groups, targets):
        token = ligand.casefold()
        matches = [
            index for index, legend in legends.items()
            if token in str(legend).casefold() and index + 1 < len(columns)
        ]
        if len(matches) != 1 or matches[0] in used:
            raise ValueError(
                f"Cannot uniquely map {ligand!r} to batch legends "
                f"{dict(legends)!r}"
            )
        used.add(matches[0])
        selected.append((ligand, matches[0], target))

    written: list[Path] = []
    for ligand, series_index, target in selected:
        target.parent.mkdir(parents=True, exist_ok=True)
        x_values = columns[0]
        y_values = columns[series_index + 1]
        rows = [
            f'@ title "{str(data["title"]).replace(chr(34), chr(39))}"',
            f'@ xaxis  label "{str(data["xlabel"]).replace(chr(34), chr(39))}"',
            f'@ yaxis  label "{str(data["ylabel"]).replace(chr(34), chr(39))}"',
            f'@ s0 legend "{ligand.replace(chr(34), chr(39))}"',
        ]
        rows.extend(f"{x:.12g} {y:.12g}" for x, y in zip(x_values, y_values))
        target.write_text("\n".join(rows) + "\n", encoding="utf-8")
        written.append(target)
    return written


@with_strong_file_identity_scope
def run_standard_analyses(
    gmx: str,
    tpr: Path,
    fitted_xtc: Path,
    edr: Path,
    index: Path,
    root: Path,
    groups: Mapping[str, int],
    options: Mapping[str, Any],
    runner: CommandRunner,
) -> dict[str, Any]:
    """Run enabled GROMACS analyses; optional-tool failures are recorded, never fabricated."""
    root.mkdir(parents=True, exist_ok=True)
    validation_runtime = SASAValidationRuntimeContext(
        cancel_check=getattr(runner, "raise_if_cancelled", None),
        progress_callback=getattr(runner, "report_scientific_validation", None),
    )
    geometry_raw = options.get("geometry_analysis_trajectory")
    sasa_raw = options.get("sasa_analysis_trajectory")
    receptor_relative_raw = options.get("receptor_relative_ligand_trajectory")
    trajectory_router = AnalysisTrajectoryRouter(
        geometry=Path(str(geometry_raw)) if geometry_raw else None,
        aligned=Path(fitted_xtc),
        sasa=Path(str(sasa_raw)) if sasa_raw and Path(str(sasa_raw)).is_file() else None,
        receptor_relative_ligand=(
            Path(str(receptor_relative_raw))
            if receptor_relative_raw and Path(str(receptor_relative_raw)).is_file() else None
        ),
    )
    geometry_requested = any(
        bool(options.get(name, True))
        for name in (
            "distance", "contacts", "hbond",
            "secondary_structure", "residue_contact_matrix",
        )
    )
    geometry_xtc = (
        trajectory_router.trajectory_for("distance") if geometry_requested else None
    )
    multimer_mode = options.get("multimer_mode", False)
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体分析选项必须是布尔值。")
    if multimer_mode and groups.get("Multimer_Aggregate") is None:
        raise ValueError(
            "多聚体 RMSD/RMSF 需要 Multimer_Aggregate 索引组；"
            "不会回退到单体分析。"
        )
    protein_chain_groups = _numbered_group_names(groups, "Protein_Chain_")
    protein_chain_backbones = _numbered_group_names(
        groups, "Protein_Chain_", suffix="_Backbone"
    )
    ligand_component_groups = _numbered_group_names(
        groups, "Ligand_Component_"
    )
    start_ps = float(options.get("start_time_ns", 0) or 0) * 1000.0
    receptor = "Protein" if groups.get("Protein") is not None else "Nucleic"
    individual_ligands = legacy_ligand_group_names(groups)
    # The aggregate "Ligand" group duplicates every per-residue group.  When
    # individual groups exist, analyze only those groups so each trajectory is
    # scanned once per actual ligand rather than once more for the aggregate.
    ligand_groups = (
        individual_ligands
        if individual_ligands
        else (["Ligand"] if groups.get("Ligand") is not None else [])
    )
    # Generic atom-pair contacts use a representation-invariant heavy-atom
    # basis whenever the derived groups exist.  If any required heavy group is
    # absent, keep the command runnable but make the all-atom fallback explicit
    # in every provenance record and trust gate; it must never be labelled as a
    # heavy-atom observable.
    required_heavy_groups = (
        (["Receptor_Heavy"] if ligand_groups else [])
        + [f"{group}_Heavy" for group in ligand_groups]
    )
    heavy_groups_available = bool(required_heavy_groups) and all(
        groups.get(name) is not None for name in required_heavy_groups
    )
    contact_atom_basis = "heavy-atom" if heavy_groups_available else "all_atom_fallback"
    contact_metric_basis = "heavy-atom" if heavy_groups_available else "all-atom fallback"
    contact_receptor_role = "receptor-heavy" if heavy_groups_available else "receptor-all-atom-fallback"
    contact_ligand_role = "ligand-heavy" if heavy_groups_available else "ligand-all-atom-fallback"
    contact_receptor = "Receptor_Heavy" if heavy_groups_available else receptor
    contact_ligand_groups = [
        f"{group}_Heavy" if heavy_groups_available else group
        for group in ligand_groups
    ]
    try:
        contact_cutoff_nm = float(options.get("contact_cutoff_nm", 0.45) or 0.45)
    except (TypeError, ValueError) as exc:
        raise ValueError("contact_cutoff_nm must be a finite positive number") from exc
    if not math.isfinite(contact_cutoff_nm) or not (contact_cutoff_nm > 0):
        raise ValueError("contact_cutoff_nm must be a finite positive number")
    available_threads = max(1, int(os.cpu_count() or 1))
    requested_threads = int(options.get("analysis_cpu_threads", 0) or 0)
    analysis_threads = (
        available_threads
        if requested_threads <= 0
        else max(1, min(available_threads, requested_threads))
    )
    analysis_env = {
        "OMP_NUM_THREADS": str(analysis_threads),
        "GMX_OPENMP_MAX_THREADS": str(analysis_threads),
    }

    def ligand_label(group: str) -> str:
        if group == "Ligand":
            return "ligand"
        return "ligand_" + re.sub(r"[^A-Za-z0-9_.-]+", "_", group.removeprefix("Ligand_")).strip("_").lower()

    energy_time_args = ["-b", f"{start_ps:g}"]
    if options.get("end_time_ns") is not None:
        energy_time_args.extend(["-e", f"{float(options['end_time_ns']) * 1000:g}"])
    trajectory_time_args = (
        [] if options.get("trajectory_preprocessed_time_range")
        else list(energy_time_args)
    )
    produced: list[Path] = []
    features = dict(options.get("gromacs_analysis_features") or {})
    pbc_disable_flags = {
        str(command): str(flag)
        for command, flag in dict(features.get("pbc_disable_flags") or {}).items()
        if flag
    }
    analysis_reference_raw = options.get("analysis_reference_structure")
    analysis_reference = (
        Path(str(analysis_reference_raw))
        if analysis_reference_raw and Path(str(analysis_reference_raw)).is_file()
        else tpr
    )
    geometry_reference_raw = options.get("geometry_reference_structure")
    if (
        geometry_xtc is not None
        and options.get("residue_contact_matrix", True)
        and (not geometry_reference_raw or not Path(str(geometry_reference_raw)).is_file())
    ):
        raise ValueError("Residue contact matrix requires geometry_reference_structure")
    geometry_reference = (
        Path(str(geometry_reference_raw))
        if geometry_reference_raw and Path(str(geometry_reference_raw)).is_file()
        else tpr
    )
    heavy_trajectory_raw = options.get("heavy_analysis_trajectory")
    heavy_trajectory = (
        Path(str(heavy_trajectory_raw))
        if heavy_trajectory_raw and Path(str(heavy_trajectory_raw)).is_file()
        else fitted_xtc
    )
    capabilities_record_raw = options.get("gromacs_capabilities_record")
    capabilities_record = (
        Path(str(capabilities_record_raw))
        if capabilities_record_raw and Path(str(capabilities_record_raw)).is_file()
        else None
    )
    pbc_reference_raw = options.get("pbc_reference") or options.get("effective_pbc_reference")
    pbc_reference = (
        Path(str(pbc_reference_raw))
        if pbc_reference_raw and Path(str(pbc_reference_raw)).is_file()
        else None
    )
    pbc_reference_sha256 = None
    if pbc_reference is not None:
        try:
            pbc_reference_sha256 = hash_file_sha256(pbc_reference)
        except OSError:
            pbc_reference_sha256 = None
    try:
        fitted_sha256 = hash_file_sha256(fitted_xtc) if fitted_xtc.is_file() else None
    except OSError:
        fitted_sha256 = None
    distance_mode = "not-requested"
    contact_mode = "not-requested"
    fallback_reasons: list[str] = []
    analysis_outcomes: list[dict[str, Any]] = []
    provenance: dict[str, dict[str, Any]] = {}
    selection_identity_cache: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    resolved_commands_by_output: dict[str, list[dict[str, Any]]] = {}
    pending_resolved_commands: list[dict[str, Any]] = []
    # The fallback warning is observable only when contact analysis is part of
    # this run.  Merely omitting an optional contact analysis must not add a
    # spurious scientific warning to unrelated H-bond/energy results; when
    # contacts are requested, the explicit atom basis remains in every contact
    # provenance record and trust decision below.
    if options.get("contacts", True) and ligand_groups and not heavy_groups_available:
        warnings.append(
            "CONTACT_HEAVY_GROUP_UNAVAILABLE: contact analysis uses an explicit all-atom fallback"
        )
        fallback_reasons.append("CONTACT_HEAVY_GROUP_UNAVAILABLE")
    coordinate_pbc_failure: str | None = None
    time_window_ns = {
        "start": float(options.get("start_time_ns", 0) or 0),
        "end": (
            None
            if options.get("end_time_ns") is None
            else float(options["end_time_ns"])
        ),
    }

    def resolve_optional_command(
        command: Sequence[str],
        *,
        inputs: Sequence[Path],
        trajectory_role_override: str | None = None,
    ) -> ResolvedAnalysisCommand:
        """Resolve execution flags before the command crosses the runner boundary."""

        raw_argv = [str(item) for item in command]
        subcommand = raw_argv[1] if len(raw_argv) > 1 else ""
        geometry_metric = {
            "distance": "distance",
            "mindist": "contacts",
            "hbond": "hbond",
            "hbond-legacy": "hbond",
            "sasa": "sasa",
            "dssp": "secondary_structure",
            "do_dssp": "secondary_structure",
            "mdmat": "residue_contact_matrix",
        }.get(subcommand)
        metric_policy = None
        if geometry_metric is not None:
            metric_policy = resolve_metric_pbc_policy(
                geometry_metric, subcommand, features,
                trajectory_role=trajectory_role_override,
            )
            expected_trajectory = (
                trajectory_router.geometry
                if trajectory_role_override == "geometry"
                else trajectory_router.trajectory_for(geometry_metric)
            )
            if expected_trajectory is None:
                raise ValueError(f"missing {trajectory_role_override or geometry_metric} trajectory")
            if "-f" not in raw_argv or Path(raw_argv[raw_argv.index("-f") + 1]) != expected_trajectory:
                raise ValueError(
                    f"{geometry_metric} requires GeometryAnalysisTrajectory "
                    f"at {expected_trajectory}"
                )
            for flag in metric_policy.actual_flags:
                if flag not in raw_argv:
                    raw_argv.append(flag)
        coordinate_input = any(
            Path(item) in {
                fitted_xtc, heavy_trajectory, geometry_xtc,
                trajectory_router.sasa, trajectory_router.receptor_relative_ligand,
            }
            for item in inputs
        )
        return resolve_analysis_command(
            raw_argv,
            pbc_disable_flag=(
                None if metric_policy is not None
                else pbc_disable_flags.get(subcommand)
            ),
            coordinate_input=coordinate_input,
            backend=str(features.get(f"{subcommand}_backend") or subcommand or "gromacs-cli"),
            metric_pbc_policy=metric_policy.to_dict() if metric_policy else None,
        )

    def molecular_object(
        group: str | None,
        role: str,
        *,
        name: str | None = None,
    ) -> dict[str, Any] | None:
        if group is None:
            return None
        if str(group) not in selection_identity_cache:
            selection_identity_cache[str(group)] = build_selection_identity(index, str(group))
        return {
            "name": str(name or group),
            "role": role,
            "group": str(group),
            "group_index": groups.get(str(group)),
            "selection_identity": selection_identity_cache[str(group)],
        }

    def make_provenance(
        analysis: str,
        *,
        object_a: dict[str, Any] | None,
        object_b: dict[str, Any] | None = None,
        measure_selection: str | Sequence[str] | None = None,
        fit_group: str | None = None,
        reference: str | None = None,
        metric: str,
        unit: str,
        parameters: Mapping[str, Any] | None = None,
        trajectory_role_override: str | None = None,
        trajectory_definition: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        selection: dict[str, Any] = {
            "object_a": None if object_a is None else object_a.get("group"),
            "object_b": None if object_b is None else object_b.get("group"),
            "measure": measure_selection,
            "fit": fit_group,
        }
        role = None
        try:
            role = trajectory_role_override or trajectory_router.role_for(analysis)
        except ValueError:
            pass
        role_evidence = options.get("trajectory_role_evidence") or {}
        role_record = (
            role_evidence.get(role)
            if role and isinstance(role_evidence, Mapping) else None
        )
        metric_parameters = dict(parameters or {})
        # Geometry observables consume the canonical PBC-reconstructed
        # trajectory directly.  A number of historical call sites still pass
        # the aligned trajectory's ``Backbone`` fit description; normalize it
        # here at the provenance boundary so the actual command, cache identity
        # and scientific report cannot disagree.
        geometry_unfitted = role == "geometry" and analysis in GEOMETRY_UNFITTED_METRICS
        no_fit_trajectory = role in {"geometry", "SASAAnalysisTrajectory"}
        effective_fit_group = None if no_fit_trajectory else fit_group
        effective_fit_reference = None if no_fit_trajectory else reference
        if no_fit_trajectory:
            selection["fit"] = None
        # A static isolated-ligand observable may retain a human-readable
        # trajectory description at the provenance root; it is still kept out
        # of fit.reference below.  Geometry pair metrics use no root reference
        # so legacy text cannot be mistaken for fit evidence.
        top_level_reference = (
            None if geometry_unfitted or role == "SASAAnalysisTrajectory"
            else reference
        )
        if role == "geometry":
            trajectory_definition_record = {
                "role": "geometry",
                "human_name": "GeometryAnalysisTrajectory",
                "fitting_applied": False,
                "scientific_description": (
                    "canonical PBC-reconstructed geometry trajectory before "
                    "global rot+trans fitting"
                ),
            }
            metric_parameters.setdefault("trajectory_definition", trajectory_definition_record)
            metric_parameters.setdefault("fit_applied", False)
        elif role == "SASAAnalysisTrajectory":
            trajectory_definition_record = {
                "role": "SASAAnalysisTrajectory",
                "human_name": "SASAAnalysisTrajectory",
                "fitting_applied": False,
                "scientific_description": SASA_MAPPING_DESCRIPTION,
                "image_policy_id": SASA_IMAGE_POLICY_ID,
                "component_image_reference": dict(SASA_COMPONENT_IMAGE_REFERENCE),
            }
            metric_parameters.setdefault("trajectory_definition", trajectory_definition_record)
            metric_parameters.setdefault("image_policy_id", SASA_IMAGE_POLICY_ID)
            metric_parameters.setdefault("mapping_description", SASA_MAPPING_DESCRIPTION)
            metric_parameters.setdefault(
                "component_image_reference", dict(SASA_COMPONENT_IMAGE_REFERENCE)
            )
            metric_parameters.setdefault("fit_applied", False)
        elif role == "aligned":
            metric_parameters.setdefault("trajectory_definition", {
                "role": "aligned",
                "human_name": "AlignedAnalysisTrajectory",
                "fitting_applied": True,
                "fit_group": fit_group,
                "fit_reference": reference,
                "scientific_description": "globally rot+trans fitted analysis trajectory",
            })
            metric_parameters.setdefault("fit_applied", True)
        elif isinstance(trajectory_definition, Mapping):
            metric_parameters.setdefault("trajectory_definition", dict(trajectory_definition))
        if analysis == "distance":
            metric_text = " ".join(
                str(metric).casefold().replace("_", " ").replace("-", " ").split()
            )
            metric_parameters.setdefault(
                "measurement_type",
                "center_of_mass_separation"
                if "center of mass" in metric_text or re.search(r"\bcom\b", metric_text)
                else "center_of_geometry_separation"
                if "center of geometry" in metric_text or re.search(r"\bcog\b", metric_text)
                else "minimum_atom_pair_distance"
                if "minimum" in metric_text
                else "atom_pair_distance",
            )
            metric_parameters.setdefault(
                "center_definition",
                "center_of_mass" if metric_parameters["measurement_type"] == "center_of_mass_separation"
                else "center_of_geometry"
                if metric_parameters["measurement_type"] == "center_of_geometry_separation"
                else "atom_pair"
                if metric_parameters["measurement_type"] == "minimum_atom_pair_distance"
                else "atom",
            )
            metric_parameters.setdefault(
                "mass_weighting_semantics",
                "mass-weighted COM" if metric_parameters["center_definition"] == "center_of_mass"
                else "not_applicable",
            )
            metric_parameters.setdefault("selection_semantics", "explicit object_a/object_b selections")
        elif analysis == "hbond":
            metric_parameters.setdefault("selection_semantics", "explicit receptor/ligand selections")
            metric_parameters.setdefault("backend_semantic_family", "unresolved-until-command-evidence")
        if role:
            metric_parameters.setdefault("trajectory_role", role)
            if isinstance(trajectory_definition, Mapping):
                metric_parameters["ligand_image_definition"] = dict(trajectory_definition)
                metric_parameters["observable_type"] = (
                    "ligand_pose_rmsd" if analysis == "rmsd" else "ligand_positional_rmsf"
                )
                metric_parameters["observable_definition_digest"] = digest_json({
                    "observable_type": metric_parameters["observable_type"],
                    "image_policy": {
                        key: trajectory_definition.get(key)
                        for key in (
                            "policy", "assumption", "mapping_policy", "image_anchor",
                            "component_image_reference", "anchor_validation_code",
                            "anchor_validation_policy",
                            "pocket_tether", "temporal_unwrap_assessment",
                        )
                    },
                })
            metric_parameters.setdefault(
                "trajectory_sha256",
                role_record.get("sha256") if isinstance(role_record, Mapping) else None,
            )
            if isinstance(role_record, Mapping):
                metric_parameters.setdefault("trajectory_parent_role", role_record.get("parent_role"))
                metric_parameters.setdefault("trajectory_parent_sha256", role_record.get("parent_sha256"))
        return {
            "analysis": analysis,
            "object_a": object_a,
            "object_b": object_b,
            "selection": selection,
            "fit": {
                "applied": bool(
                    metric_parameters.get("fit_applied")
                    if "fit_applied" in metric_parameters
                    else not no_fit_trajectory
                ),
                "group": effective_fit_group,
                "reference": effective_fit_reference,
            },
            "reference": top_level_reference,
            "time_window_ns": dict(time_window_ns),
            "metric": metric,
            "unit": unit,
            "parameters": metric_parameters,
            "trajectory_policy": {
                "pbc_pipeline": options.get("pbc_pipeline"),
                "reference_roles": dict(options.get("trajectory_reference_roles") or {}),
                "effective_pbc_reference": str(pbc_reference) if pbc_reference else None,
                "effective_pbc_reference_sha256": pbc_reference_sha256,
                "effective_trajectory": str(fitted_xtc),
                "effective_trajectory_sha256": fitted_sha256,
                "metric_trajectory_role": role,
                "metric_trajectory_sha256": (
                    role_record.get("sha256") if isinstance(role_record, Mapping) else None
                ),
                "metric_trajectory_path": (
                    role_record.get("path") if isinstance(role_record, Mapping) else None
                ),
            },
        }

    def record_outcome(
        analysis: str,
        target: str,
        status: str,
        *,
        output_paths: Sequence[Path] = (),
        details: Mapping[Path, Mapping[str, Any]] | None = None,
        common_provenance: Mapping[str, Any] | None = None,
        reason: str | None = None,
        prevalidated_sasa_geometry: SASAPrevalidatedGeometry | None = None,
    ) -> dict[str, Any]:
        if status not in {
            "produced", "not-applicable", "failed", "upstream-missing", "invalid",
        }:
            raise ValueError(f"Unsupported analysis outcome status: {status}")
        paths = [str(Path(path)) for path in output_paths]
        output_command_attempts = [
            attempt
            for path in paths
            for attempt in resolved_commands_by_output.get(path, ())
        ]
        command_attempts = [*pending_resolved_commands, *output_command_attempts]
        pending_resolved_commands.clear()
        unique_attempts: list[dict[str, Any]] = []
        seen_attempts: set[str] = set()
        for attempt in command_attempts:
            signature = json.dumps(attempt, sort_keys=True, ensure_ascii=False)
            if signature not in seen_attempts:
                seen_attempts.add(signature)
                unique_attempts.append(attempt)
        command_attempts = unique_attempts
        primary_command = (
            output_command_attempts[-1]
            if output_command_attempts else
            command_attempts[-1] if command_attempts else None
        )

        def with_command_evidence(value: Mapping[str, Any] | None) -> dict[str, Any]:
            trace = dict(value or {})
            if command_attempts:
                parameters = dict(trace.get("parameters") or {})
                parameters["command_attempts"] = list(command_attempts)
                parameters["actual_command"] = dict(primary_command)
                policy = primary_command.get("metric_pbc_policy") if primary_command else None
                role = str(parameters.get("trajectory_role") or
                           (trace.get("trajectory_policy") or {}).get("metric_trajectory_role") or "")
                if isinstance(policy, Mapping):
                    metric_policy = dict(policy)
                    role = str(metric_policy.get("trajectory_role") or "")
                    parameters["metric_pbc_policy"] = metric_policy
                    parameters["trajectory_role"] = role
                    parameters["minimum_image_pbc"] = (
                        metric_policy.get("minimum_image_policy") == "enabled"
                    )
                    if role == "geometry":
                        # A geometry observable consumes the canonical
                        # PBC-reconstructed trajectory directly.  Its
                        # trajectory description is not a fit reference.
                        if analysis in GEOMETRY_UNFITTED_METRICS:
                            trace["reference"] = None
                        trace["fit"] = {
                            "applied": False, "group": None, "reference": None,
                        }
                        selection = dict(trace.get("selection") or {})
                        selection["fit"] = None
                        trace["selection"] = selection
                        parameters["fit_applied"] = False
                        parameters.setdefault("trajectory_definition", {
                            "role": "geometry",
                            "human_name": "GeometryAnalysisTrajectory",
                            "fitting_applied": False,
                            "scientific_description": (
                                "canonical PBC-reconstructed geometry trajectory before "
                                "global rot+trans fitting"
                            ),
                        })
                    elif role == "SASAAnalysisTrajectory":
                        trace["reference"] = None
                        trace["fit"] = {
                            "applied": False, "group": None, "reference": None,
                        }
                        parameters["fit_applied"] = False
                        parameters.setdefault("image_policy_id", SASA_IMAGE_POLICY_ID)
                        parameters.setdefault("mapping_description", SASA_MAPPING_DESCRIPTION)
                        parameters.setdefault(
                            "component_image_reference",
                            dict(SASA_COMPONENT_IMAGE_REFERENCE),
                        )
                        parameters.setdefault("trajectory_definition", {
                            "role": "SASAAnalysisTrajectory",
                            "human_name": "SASAAnalysisTrajectory",
                            "fitting_applied": False,
                            "scientific_description": SASA_MAPPING_DESCRIPTION,
                            "image_policy_id": SASA_IMAGE_POLICY_ID,
                            "component_image_reference": dict(SASA_COMPONENT_IMAGE_REFERENCE),
                        })
                    if analysis == "distance":
                        parameters.setdefault(
                            "backend_semantic_family",
                            f"gromacs-{str(primary_command.get('backend') or 'distance')}-com",
                        )
                        parameters.setdefault(
                            "selection_semantics",
                            "explicit object_a/object_b selections",
                        )
                    elif analysis == "hbond":
                        backend_name = str(primary_command.get("backend") or "")
                        backend_family = canonical_hbond_backend_family(backend_name)
                        if backend_family is not None:
                            parameters["backend_semantic_family"] = backend_family
                            parameters["selection_semantics"] = (
                                "modern-selection-pairs"
                                if backend_family == "modern-selection"
                                else "legacy-index-groups"
                            )
                    if analysis == "sasa":
                        parameters.setdefault("image_policy_id", SASA_IMAGE_POLICY_ID)
                        parameters.setdefault("mapping_description", SASA_MAPPING_DESCRIPTION)
                        parameters.setdefault(
                            "component_image_reference",
                            dict(SASA_COMPONENT_IMAGE_REFERENCE),
                        )
                    trajectory_policy = dict(trace.get("trajectory_policy") or {})
                    trajectory_policy["metric_trajectory_role"] = role
                    if parameters.get("trajectory_path"):
                        trajectory_policy["metric_trajectory_path"] = parameters["trajectory_path"]
                        trajectory_policy["metric_trajectory_sha256"] = parameters.get("trajectory_sha256")
                    trajectory_policy["metric_measurement_pbc_policy"] = metric_policy.get(
                        "measurement_pbc_policy"
                    )
                    trace["trajectory_policy"] = trajectory_policy
                    if analysis == "contacts":
                        ligand_value = parameters.get("ligand_group") or parameters.get("ligand_groups") or ()
                        if isinstance(ligand_value, (list, tuple)):
                            ligand_selection: str | tuple[str, ...] = tuple(str(item) for item in ligand_value)
                        else:
                            ligand_selection = str(ligand_value)
                        parameters["contact_definition"] = ContactDefinition(
                            receptor_selection=str(parameters.get("receptor_group") or ""),
                            ligand_selection=ligand_selection,
                            atom_basis=str(parameters.get("atom_basis") or ""),
                            distance_metric="minimum_atom_pair",
                            cutoff_nm=float(parameters.get("cutoff_nm") or 0.0),
                            trajectory_role=role,
                            minimum_image_pbc=parameters["minimum_image_pbc"],
                            gromacs_backend=str(primary_command.get("backend") or "mindist"),
                            gromacs_version=str(features.get("gromacs_version") or "") or None,
                            actual_command=dict(primary_command),
                            sampling_policy=dict(options.get("geometry_analysis_sampling") or {}),
                            trajectory_sha256=parameters.get("trajectory_sha256"),
                        ).to_dict()
                argv = [str(item) for item in primary_command.get("argv", ())]
                if "-f" in argv and argv.index("-f") + 1 < len(argv):
                    trajectory_path = Path(argv[argv.index("-f") + 1])
                    role_evidence = options.get("trajectory_role_evidence") or {}
                    role_record = (
                        role_evidence.get(role) if isinstance(role_evidence, Mapping) else None
                    )
                    parameters["trajectory_path"] = str(trajectory_path)
                    parameters["trajectory_sha256"] = _command_trajectory_sha256(
                        trajectory_path, role_record,
                    )
                    trajectory_policy = dict(trace.get("trajectory_policy") or {})
                    trajectory_policy["metric_trajectory_path"] = str(trajectory_path)
                    trajectory_policy["metric_trajectory_sha256"] = parameters["trajectory_sha256"]
                    trace["trajectory_policy"] = trajectory_policy
                trace["parameters"] = parameters
            return trace

        def sasa_geometry_result(value: Mapping[str, Any]):
            if analysis == "sasa":
                reused = reuse_prevalidated_sasa_geometry(
                    value, prevalidated_sasa_geometry,
                    runtime_context=validation_runtime,
                )
                if reused is not None:
                    return reused
            return validate_scientific_evidence(
                "sasa_geometry", value, runtime_context=validation_runtime,
            )

        outcome: dict[str, Any] = {
            "id": f"{analysis}:{target}",
            "analysis": analysis,
            "target": target,
            "status": status,
            "outputs": paths,
        }
        if common_provenance:
            observable_parameters = common_provenance.get("parameters") or {}
            if isinstance(observable_parameters, Mapping) and observable_parameters.get("observable_type"):
                outcome["observable_type"] = str(observable_parameters["observable_type"])
                outcome["trajectory_role"] = str(observable_parameters.get("trajectory_role") or "")
                outcome["observable_definition_digest"] = observable_parameters.get("observable_definition_digest")
        if reason:
            outcome["reason"] = _concise_error(reason)
        if common_provenance:
            resolved_common_provenance = with_command_evidence(common_provenance)
            outcome["provenance"] = resolved_common_provenance
            validation_record = common_provenance.get("scientific_validation")
            if isinstance(validation_record, Mapping):
                outcome["scientific_validation"] = dict(validation_record)
            sasa_validation_records: list[Mapping[str, Any]] = []
            if analysis == "sasa" and isinstance(validation_record, Mapping):
                sasa_validation_records.append(validation_record)
            role_validation = validate_scientific_evidence(
                "trajectory_role_provenance", resolved_common_provenance,
            )
            if role_validation.status is not AnalysisStatus.SUCCESS:
                if analysis == "sasa":
                    sasa_validation_records.append(role_validation.to_dict())
                else:
                    outcome["scientific_validation"] = role_validation.to_dict()
            common_parameters = common_provenance.get("parameters") or {}
            if (
                isinstance(common_parameters, Mapping)
                and common_parameters.get("isolated") is not True
                and isinstance(common_parameters.get("sasa_spatial_definition"), Mapping)
            ):
                spatial_check = sasa_geometry_result(resolved_common_provenance)
                if analysis == "sasa":
                    sasa_validation_records.append(spatial_check.to_dict())
                else:
                    outcome["scientific_validation"] = spatial_check.to_dict()
            elif analysis == "sasa" and status == "produced":
                # Isolated-ligand SASA is validated by the component-whole
                # contract before the command runs; expose an explicit
                # success state so trust aggregation never treats a missing
                # validation record as an implicit pass.
                outcome.setdefault("scientific_validation", {
                    "status": "SUCCESS",
                    "code": "SASA_ISOLATED_OBSERVABLE_VALID",
                    "message": "Isolated SASA component-whole evidence is valid",
                })
                sasa_validation_records.append(outcome["scientific_validation"])
            if analysis == "sasa":
                if status != "produced":
                    sasa_validation_records.append({
                        "status": "INVALID", "code": "SASA_OUTPUT_NOT_PRODUCED",
                        "message": reason or "SASA output was not produced",
                    })
                outcome["scientific_validation"] = _merge_sasa_validation_records(
                    *sasa_validation_records
                )
            if isinstance(
                (common_provenance.get("parameters") or {}).get("ligand_image_definition"),
                Mapping,
            ):
                outcome["validation_kind"] = "ligand_periodic_image"
                outcome["scientific_validation"] = validate_scientific_evidence(
                    "ligand_periodic_image", resolved_common_provenance,
                ).to_dict()
            if analysis == "contacts":
                parameters = dict(common_provenance.get("parameters") or {})
                if parameters.get("atom_basis") == "all_atom_fallback":
                    outcome["scientific_validation"] = {
                        "status": "SUSPECT",
                        "code": "CONTACT_HEAVY_GROUP_UNAVAILABLE",
                        "message": "Contact analysis used an explicit all-atom fallback",
                    }
            if isinstance(outcome.get("scientific_validation"), Mapping):
                resolved_common_provenance["scientific_validation"] = dict(
                    outcome["scientific_validation"]
                )
                outcome["provenance"] = resolved_common_provenance
        analysis_outcomes.append(outcome)
        for raw_path in output_paths:
            path = Path(raw_path)
            item = (
                dict(details[path])
                if details is not None and path in details
                else dict(common_provenance or {})
            )
            item = with_command_evidence(item)
            role_validation = validate_scientific_evidence(
                "trajectory_role_provenance", item,
            )
            if role_validation.status is not AnalysisStatus.SUCCESS:
                if analysis == "sasa":
                    item["scientific_validation"] = _merge_sasa_validation_records(
                        item.get("scientific_validation"), role_validation.to_dict(),
                    )
                else:
                    item["scientific_validation"] = role_validation.to_dict()
            if isinstance(
                (item.get("parameters") or {}).get("ligand_image_definition"),
                Mapping,
            ):
                item["validation_kind"] = "ligand_periodic_image"
                item["scientific_validation"] = validate_scientific_evidence(
                    "ligand_periodic_image", item,
                ).to_dict()
            item_parameters = item.get("parameters") or {}
            if isinstance(item_parameters, Mapping) and isinstance(
                item_parameters.get("sasa_spatial_definition"), Mapping,
            ) and item_parameters.get("isolated") is not True:
                spatial_check = sasa_geometry_result(item).to_dict()
                item["scientific_validation"] = _merge_sasa_validation_records(
                    item.get("scientific_validation"), spatial_check,
                ) if analysis == "sasa" else spatial_check
            elif analysis == "sasa" and status == "produced":
                item.setdefault("scientific_validation", {
                    "status": "SUCCESS",
                    "code": "SASA_ISOLATED_OBSERVABLE_VALID",
                    "message": "Isolated SASA component-whole evidence is valid",
                })
            if analysis == "sasa" and status != "produced":
                item["scientific_validation"] = _merge_sasa_validation_records(
                    item.get("scientific_validation"), {
                        "status": "INVALID", "code": "SASA_OUTPUT_NOT_PRODUCED",
                        "message": reason or "SASA output was not produced",
                    },
                )
            item.update({
                "outcome_id": outcome["id"],
                "status": status,
                "output": str(path),
            })
            if analysis == "contacts":
                parameters = dict(item.get("parameters") or {})
                if parameters.get("atom_basis") == "all_atom_fallback":
                    item["scientific_validation"] = {
                        "status": "SUSPECT",
                        "code": "CONTACT_HEAVY_GROUP_UNAVAILABLE",
                        "message": "Contact analysis used an explicit all-atom fallback",
                    }
            provenance[str(path)] = item
        return outcome

    def role_capability(analysis: str, role: str):
        profile = options.get("trajectory_capability_profile")
        return (
            decision_for_role(profile, analysis, role)
            if isinstance(profile, Mapping) else None
        )

    def record_role_not_applicable(analysis: str, target: str, role: str) -> bool:
        decision = role_capability(analysis, role)
        if decision is None or decision.runnable:
            return False
        outcome = record_outcome(
            analysis, target, "not-applicable", reason=decision.reason,
        )
        outcome.update({
            "capability_status": decision.status,
            "capability_reason": decision.reason,
            "frame_count": decision.frame_count,
            "temporal_semantics": "SNAPSHOT" if decision.frame_count == 1 else "UNKNOWN",
            "trajectory_role": role,
        })
        return True

    def run_optional(
        command: ResolvedAnalysisCommand,
        *,
        cwd: Path,
        inputs: list[Path],
        outputs: list[Path],
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
        diagnostics: dict[str, str] | None = None,
    ) -> tuple[bool, str | None]:
        """Run an analysis command with version-probed PBC protection.

        The input trajectory has already passed through whole, effective-reference
        nojump, center, and fitting.  Re-running GROMACS molecule reconstruction on that file
        caused the repeated ``mshift.cpp`` failures seen in the v0.5.17 field
        log.  Disable only the supported reconstruction option for the exact
        installed subcommand.  If a build still reports the same topology PBC
        failure, stop launching further coordinate analyses instead of
        repeating the expensive failure for every metric.
        """
        nonlocal coordinate_pbc_failure
        coordinate_input = any(
            Path(item) in {
                fitted_xtc, heavy_trajectory, geometry_xtc,
                trajectory_router.sasa, trajectory_router.receptor_relative_ligand,
            }
            for item in inputs
        )
        if coordinate_input and coordinate_pbc_failure:
            return False, (
                "upstream coordinate analyses were stopped after a repeated "
                f"GROMACS PBC reconstruction failure: {coordinate_pbc_failure}"
            )
        if not isinstance(command, ResolvedAnalysisCommand):
            raise TypeError("run_optional requires a pre-resolved ResolvedAnalysisCommand")
        resolved = command
        argv = list(resolved.argv)
        resolved_evidence = resolved.to_dict()
        pending_resolved_commands.append(resolved_evidence)
        for path in outputs:
            resolved_commands_by_output.setdefault(str(Path(path)), []).append(
                resolved_evidence
            )
        ok, error = _run_optional(
            runner, resolved, cwd=cwd, inputs=inputs, outputs=outputs,
            stdin=stdin, env=env, diagnostics=diagnostics,
        )
        if (
            coordinate_input
            and not ok
            and error
            and "inconsistent shifts over periodic boundaries" in error.casefold()
        ):
            coordinate_pbc_failure = _concise_error(error)
            warnings.append(
                "coordinate-analysis circuit breaker activated: "
                + coordinate_pbc_failure
            )
        return ok, error

    def run(
        name: str,
        command: list[str],
        output: Path,
        stdin: str | None = None,
        *,
        analysis: str,
        target: str,
        output_provenance: Mapping[str, Any],
    ) -> bool:
        output.parent.mkdir(parents=True, exist_ok=True)
        command_inputs = [index]
        for flag in ("-s", "-f"):
            if flag in command:
                command_inputs.append(Path(command[command.index(flag) + 1]))
        ok, error = run_optional(
            resolve_optional_command(
                command + trajectory_time_args, inputs=command_inputs,
            ),
            cwd=output.parent,
            inputs=command_inputs, outputs=[output],
            stdin=stdin, env=analysis_env,
        )
        if ok:
            produced.append(output)
            record_outcome(
                analysis, target, "produced",
                output_paths=[output],
                common_provenance=output_provenance,
            )
        else:
            concise = _concise_error(error)
            warnings.append(f"{name}: {concise}")
            record_outcome(
                analysis, target, "failed",
                common_provenance=output_provenance,
                reason=concise,
            )
        return ok

    if options.get("rmsd", True):
        # Low-level fallback only. Both user-facing entry points
        # (analysis.pipeline and analysis.standalone) always inject this key
        # from the validated configuration, whose default is
        # "first_analyzed_frame". A direct run_standard_analyses caller that
        # omits the key keeps the historical TPR behaviour rather than
        # silently switching reference policy.
        reference_mode = options.get("rmsd_reference_mode", "tpr")
        if reference_mode not in {"tpr", "first_analyzed_frame"}:
            raise ValueError("Unknown RMSD reference mode")
        if reference_mode == "first_analyzed_frame" and not options.get("trajectory_preprocessed_time_range"):
            raise ValueError("First-frame RMSD requires a materialized effective trajectory")
        tpr_reference_record: dict[str, Any] | None = None
        if reference_mode == "tpr":
            from .rmsd_identity import tpr_reference_identity
            # Two different TPRs can embed different reference coordinates, so
            # the content hash — never the file path — is the comparison key.
            tpr_reference_record = tpr_reference_identity(
                Path(str(tpr)), fit_group=None, measurement_group=None,
            )
        specs = [("receptor_backbone", "Backbone", "Backbone"), ("complex", "Backbone", "Complex")]
        if groups.get("C-alpha") is not None:
            # Historical behaviour: this metric fits and measures the same
            # group. It is retained under an explicit name so it is never
            # confused with the backbone-aligned variant below (spec §33).
            specs.append(("protein_calpha_self_aligned", "C-alpha", "C-alpha"))
            specs.append(("protein_calpha_backbone_aligned", "Backbone", "C-alpha"))
        for ligand_group in ligand_groups:
            # Protein-aligned ligand pose RMSD is defined on heavy atoms; the
            # all-atom group stays available for hydrogen-bond detection. Fall
            # back to the full group only when no heavy group was generated.
            heavy_group = f"{ligand_group}_Heavy"
            measure = heavy_group if groups.get(heavy_group) is not None else ligand_group
            specs.append((f"{ligand_label(ligand_group)}_after_protein_fit", "Backbone", measure))
        if multimer_mode:
            specs.append(
                ("multimer/multimer", "Backbone", "Multimer_Aggregate")
            )
            specs.extend(
                (f"by_chain/chain_{position}", group, group)
                for position, group in protein_chain_backbones
            )
            specs.extend(
                (
                    f"by_ligand/ligand_{position}", "Backbone",
                    f"{group}_Heavy" if groups.get(f"{group}_Heavy") is not None else group,
                )
                for position, group in ligand_component_groups
            )
        first_frame_evidence: dict[Path, dict[str, Any]] = {}
        rmsd_reuse_counters: dict[str, int] = {}
        if reference_mode == "first_analyzed_frame":
            from .first_frame_rmsd import write_first_frame_rmsd_batch

            compatible_requests: dict[Path, list[tuple[Path, str, str]]] = {}
            for label, fit, measure in specs:
                ligand_pose = str(measure).startswith("Ligand") and fit == "Backbone"
                if ligand_pose:
                    decision = role_capability("rmsd", "ReceptorRelativeLigandTrajectory")
                    if decision is not None and not decision.runnable:
                        continue
                    candidate = trajectory_router.receptor_relative_ligand
                    if (
                        candidate is None
                        or dict(options.get("ligand_image_definition") or {}).get("status") != "VALID"
                    ):
                        continue
                else:
                    candidate = Path(fitted_xtc)
                compatible_requests.setdefault(Path(candidate), []).append(
                    (root / "rmsd" / f"{label}.xvg", fit, measure)
                )
            for trajectory_path, requests in compatible_requests.items():
                first_frame_evidence.update(write_first_frame_rmsd_batch(
                    Path(tpr), trajectory_path, Path(index), requests,
                    runner=runner, telemetry=rmsd_reuse_counters,
                ))
        for label, fit, measure in specs:
            out = root / "rmsd" / f"{label}.xvg"
            fit_count, measure_count = _index_group_sizes(index, fit, measure)
            role = (
                "multimer"
                if measure == "Multimer_Aggregate"
                else "protein-chain"
                if measure.startswith("Protein_Chain_")
                else "ligand"
                if measure.startswith("Ligand")
                else ("complex" if measure == "Complex" else "receptor")
            )
            ligand_pose = str(measure).startswith("Ligand") and fit == "Backbone"
            if ligand_pose and record_role_not_applicable(
                "rmsd", label, "ReceptorRelativeLigandTrajectory"
            ):
                continue
            image_definition = dict(options.get("ligand_image_definition") or {}) if ligand_pose else None
            metric_trajectory = (
                trajectory_router.receptor_relative_ligand
                if ligand_pose else Path(fitted_xtc)
            )
            if ligand_pose and (
                metric_trajectory is None
                or image_definition.get("status") != "VALID"
            ):
                upstream_image_code = image_definition.get("code")
                image_definition = {
                    **(image_definition or {}),
                    "status": "INVALID",
                    "code": "LIGAND_POSE_RMSD_PBC_INVALID",
                    "upstream_image_code": upstream_image_code,
                    "reason": "ReceptorRelativeLigandTrajectory is absent",
                    "trajectory_role": "ReceptorRelativeLigandTrajectory",
                    "pocket_tether": False,
                }
                failed_provenance = make_provenance(
                    "ligand_pose_rmsd", object_a=molecular_object(measure, role),
                    measure_selection=measure, fit_group=fit,
                    reference="protein-aligned ligand pose against the configured reference",
                    metric="protein-aligned ligand positional pose RMSD", unit="nm",
                    parameters={"ligand_image_definition": image_definition},
                    trajectory_role_override="ReceptorRelativeLigandTrajectory",
                    trajectory_definition=image_definition,
                )
                failed_provenance["scientific_validation"] = {
                    "status": "INVALID", "code": "LIGAND_POSE_RMSD_PBC_INVALID",
                    "message": str(image_definition["reason"]),
                }
                record_outcome(
                    "rmsd", label, "invalid",
                    common_provenance=failed_provenance,
                    reason="LIGAND_POSE_RMSD_PBC_INVALID",
                )
                continue
            trajectory_role = "ReceptorRelativeLigandTrajectory" if ligand_pose else None
            if reference_mode == "first_analyzed_frame":
                evidence = first_frame_evidence[out]
                produced.append(out)
                record_outcome(
                    "rmsd", label, "produced", output_paths=[out],
                    common_provenance=make_provenance(
                        "rmsd", object_a=molecular_object(measure, role),
                        object_b=molecular_object(measure, "reference-structure",
                                                  name=f"{measure} in effective trajectory frame[0]"),
                        measure_selection=measure, fit_group=fit,
                        reference="effective trajectory frame[0]; dataset-local",
                        metric=("protein-aligned ligand positional pose RMSD"
                                if ligand_pose else "mass-weighted RMSD after separate fit-group alignment"),
                        unit="nm",
                        parameters={**evidence, **({"ligand_image_definition": image_definition} if ligand_pose else {})},
                        trajectory_role_override=trajectory_role,
                        trajectory_definition=image_definition))
                continue
            run(
                label,
                [gmx, "rms", "-s", str(tpr), "-f", str(metric_trajectory),
                 "-n", str(index), "-o", str(out)],
                out,
                f"{groups[fit]}\n{groups[measure]}\n",
                analysis="rmsd",
                target=label,
                output_provenance=make_provenance(
                    "rmsd",
                    object_a=molecular_object(measure, role),
                    object_b=molecular_object(
                        measure, "reference-structure",
                        name=f"{measure} in TPR reference structure",
                    ),
                    measure_selection=measure,
                    fit_group=fit,
                    reference="reference coordinates embedded in the input TPR",
                    metric=("protein-aligned ligand positional pose RMSD"
                            if ligand_pose else "least-squares-fitted root-mean-square displacement"),
                    unit="nm",
                    parameters={
                        "reference_mode": "tpr",
                        "reference_scope": "shared_topology",
                        "weighting": "gromacs-default",
                        **(tpr_reference_record or {}),
                        "fit_selection_name": fit,
                        "measurement_selection_name": measure,
                        "fit_selection_atom_count": fit_count,
                        "measurement_selection_atom_count": measure_count,
                        **({"ligand_image_definition": image_definition} if ligand_pose else {}),
                    },
                    trajectory_role_override=trajectory_role,
                    trajectory_definition=image_definition,
                ),
            )
    if options.get("rmsf", True):
        rmsf_specs = [("receptor_residue", receptor, True, "receptor")]
        if groups.get("C-alpha") is not None:
            rmsf_specs.append(("calpha", "C-alpha", False, "receptor"))
        if multimer_mode:
            rmsf_specs.extend(
                (
                    f"by_chain/chain_{position}",
                    group,
                    True,
                    "protein-chain",
                )
                for position, group in protein_chain_groups
            )
            rmsf_specs.extend(
                (
                    f"by_ligand/ligand_{position}",
                    group,
                    False,
                    "ligand",
                )
                for position, group in ligand_component_groups
            )
        for label, group, residue, object_role in rmsf_specs:
            out = root / "rmsf" / f"{label}.xvg"
            positional_ligand = object_role == "ligand"
            if positional_ligand and record_role_not_applicable(
                "rmsf", label, "ReceptorRelativeLigandTrajectory"
            ):
                continue
            rmsf_trajectory = (
                trajectory_router.receptor_relative_ligand
                if positional_ligand else Path(fitted_xtc)
            )
            if positional_ligand and (
                rmsf_trajectory is None
                or dict(options.get("ligand_image_definition") or {}).get("status") != "VALID"
            ):
                upstream_definition = dict(options.get("ligand_image_definition") or {})
                image_definition = {
                    **upstream_definition,
                    "status": "INVALID", "code": "LIGAND_POSITIONAL_RMSF_PBC_INVALID",
                    "upstream_image_code": upstream_definition.get("code"),
                    "reason": "ReceptorRelativeLigandTrajectory is absent",
                    "trajectory_role": "ReceptorRelativeLigandTrajectory",
                    "image_anchor": receptor,
                    "pocket_tether": False,
                }
                failed_provenance = make_provenance(
                    "rmsf", object_a=molecular_object(group, object_role),
                    measure_selection=group, fit_group="Backbone",
                    reference="receptor-relative ligand positional trajectory",
                    metric="protein-aligned ligand positional RMSF (internal + pose + translation)",
                    unit="nm", parameters={"ligand_image_definition": image_definition},
                    trajectory_role_override="ReceptorRelativeLigandTrajectory",
                    trajectory_definition=image_definition,
                )
                failed_provenance["scientific_validation"] = {
                    "status": "INVALID", "code": "LIGAND_POSITIONAL_RMSF_PBC_INVALID",
                    "message": str(image_definition["reason"]),
                }
                record_outcome(
                    "rmsf", label, "invalid",
                    common_provenance=failed_provenance,
                    reason="LIGAND_POSITIONAL_RMSF_PBC_INVALID",
                )
                continue
            command = [
                gmx, "rmsf", "-s", str(analysis_reference),
                "-f", str(rmsf_trajectory), "-n", str(index), "-o", str(out),
                "-nofit",
            ]
            if residue:
                command.append("-res")
            run(
                label, command, out, f"{groups[group]}\n",
                analysis="rmsf",
                target=label,
                output_provenance=make_provenance(
                    "rmsf",
                    object_a=molecular_object(group, object_role),
                    measure_selection=group,
                    fit_group="Backbone",
                    reference=(
                        "ReceptorRelativeLigandTrajectory after receptor Backbone fitting"
                        if positional_ligand else "Backbone-fitted preprocessed trajectory"
                    ),
                    metric=(
                        "protein-aligned ligand positional RMSF (internal + pose + translation)"
                        if positional_ligand else
                        "per-residue root-mean-square fluctuation"
                        if residue else "per-atom root-mean-square fluctuation"
                    ),
                    unit="nm",
                    parameters=(
                        {"ligand_image_definition": dict(options.get("ligand_image_definition") or {})}
                        if positional_ligand else None
                    ),
                    trajectory_role_override=(
                        "ReceptorRelativeLigandTrajectory" if positional_ligand else None
                    ),
                    trajectory_definition=(
                        dict(options.get("ligand_image_definition") or {})
                        if positional_ligand else None
                    ),
                ),
            )
        for ligand_group in ligand_groups:
            label = ligand_label(ligand_group)
            out = root / "rmsf" / f"{label}_positional_atoms.xvg"
            if record_role_not_applicable(
                "rmsf", f"{label}_positional_atoms", "ReceptorRelativeLigandTrajectory"
            ):
                continue
            image_definition = dict(options.get("ligand_image_definition") or {})
            relative_trajectory = trajectory_router.receptor_relative_ligand
            if relative_trajectory is None or image_definition.get("status") != "VALID":
                upstream_image_code = image_definition.get("code")
                image_definition.update({
                    "status": "INVALID",
                    "code": "LIGAND_POSITIONAL_RMSF_PBC_INVALID",
                    "upstream_image_code": upstream_image_code,
                    "reason": (
                        "ReceptorRelativeLigandTrajectory is absent"
                        if relative_trajectory is None else
                        str(image_definition.get("reason") or image_definition.get("code") or "ligand periodic-image validation failed")
                    ),
                    "trajectory_role": "ReceptorRelativeLigandTrajectory",
                    "pocket_tether": False,
                })
                failed_provenance = make_provenance(
                    "rmsf", object_a=molecular_object(ligand_group, "ligand"),
                    measure_selection=ligand_group, fit_group="Backbone",
                    reference="receptor-aligned ligand positional trajectory",
                    metric="protein-aligned ligand positional RMSF (internal + pose + translation)",
                    unit="nm", parameters={"ligand_image_definition": image_definition},
                    trajectory_role_override="ReceptorRelativeLigandTrajectory",
                    trajectory_definition=image_definition,
                )
                failed_provenance["scientific_validation"] = {
                    "status": "INVALID", "code": "LIGAND_POSITIONAL_RMSF_PBC_INVALID",
                    "message": str(image_definition["reason"]),
                }
                record_outcome(
                    "rmsf", f"{label}_positional_atoms", "invalid",
                    common_provenance=failed_provenance,
                    reason="LIGAND_POSITIONAL_RMSF_PBC_INVALID",
                )
                continue
            run(
                f"{ligand_group} RMSF",
                [gmx, "rmsf", "-s", str(analysis_reference),
                 "-f", str(relative_trajectory), "-n", str(index), "-o", str(out),
                 "-nofit"],
                out,
                f"{groups[ligand_group]}\n",
                analysis="rmsf",
                target=f"{label}_positional_atoms",
                output_provenance=make_provenance(
                    "rmsf",
                    object_a=molecular_object(ligand_group, "ligand"),
                    measure_selection=ligand_group,
                    fit_group="Backbone",
                    reference="ReceptorRelativeLigandTrajectory after receptor Backbone fitting",
                    metric="protein-aligned ligand positional RMSF (internal + pose + translation)",
                    unit="nm",
                    parameters={"ligand_image_definition": image_definition},
                    trajectory_role_override="ReceptorRelativeLigandTrajectory",
                    trajectory_definition=image_definition,
                ),
            )
    if options.get("gyration", True):
        gyrate_command = str(features.get("gyrate_command") or "gyrate")
        gyrate_backend = str(features.get("gyrate_backend") or "unprobed")
        if gyrate_command not in {"gyrate", "gyrate-legacy"}:
            gyrate_command = "gyrate"
        gyrate_pbc_flag = str(
            dict(features.get("pbc_disable_flags") or {}).get("gyrate") or ""
        ) or None
        for label, group in (("receptor", receptor), ("complex", "Complex")):
            out = root / "gyration" / f"{label}.xvg"
            if gyrate_backend == "unavailable":
                reason = "GROMACS gyrate backend is unavailable according to version/help capability probe"
                warnings.append(f"{label} gyration: {reason}")
                record_outcome(
                    "gyration", label, "failed",
                    common_provenance=make_provenance(
                        "gyration",
                        object_a=molecular_object(
                            group, "complex" if group == "Complex" else "receptor",
                        ),
                        measure_selection=group,
                        reference="center of mass of the selected group in each frame",
                        metric="mass-weighted radius of gyration",
                        unit="nm",
                        parameters={
                            "implementation": gyrate_command,
                            "backend": gyrate_backend,
                            "gromacs_version": features.get("gromacs_version"),
                            "selection_policy": "unavailable",
                            "pbc_flag": gyrate_pbc_flag,
                        },
                    ),
                    reason=reason,
                )
                continue
            if gyrate_backend == "modern":
                # GROMACS 2024+ selection-framework path.  It deliberately
                # does not feed an index group through stdin.
                gyrate_args = [
                    gmx, "gyrate", "-s", str(tpr), "-f", str(fitted_xtc),
                    "-n", str(index), "-sel", f'group "{group}"', "-o", str(out),
                ]
                if gyrate_pbc_flag:
                    gyrate_args.append(gyrate_pbc_flag)
                gyrate_stdin = None
                selection_policy = "modern-selection-framework"
            else:
                # Legacy gmx gyrate/gyrate-legacy uses an index group prompt.
                gyrate_args = [
                    gmx, gyrate_command, "-s", str(tpr), "-f", str(fitted_xtc),
                    "-n", str(index), "-o", str(out),
                ]
                if gyrate_pbc_flag:
                    gyrate_args.append(gyrate_pbc_flag)
                gyrate_stdin = f"{groups[group]}\n"
                selection_policy = "legacy-index-stdin"
            run(
                label,
                gyrate_args,
                out,
                gyrate_stdin,
                analysis="gyration",
                target=label,
                output_provenance=make_provenance(
                    "gyration",
                    object_a=molecular_object(
                        group, "complex" if group == "Complex" else "receptor",
                    ),
                    measure_selection=group,
                    reference="center of mass of the selected group in each frame",
                    metric="mass-weighted radius of gyration",
                    unit="nm",
                    parameters={
                        "implementation": gyrate_command,
                        "backend": gyrate_backend,
                        "gromacs_version": features.get("gromacs_version"),
                        "selection_policy": selection_policy,
                        "selection": f'group "{group}"' if gyrate_backend == "modern" else group,
                        "pbc_flag": gyrate_pbc_flag,
                        "actual_command": {
                            "argv": [str(item) for item in gyrate_args],
                            "backend": gyrate_backend,
                            "selection_policy": selection_policy,
                            "pbc_flag": gyrate_pbc_flag,
                        },
                    },
                ),
            )
    if options.get("hbond", True) and ligand_groups:
        element_status = _hbond_element_status(tpr, index)
        # A capabilities probe is authoritative in production.  Direct unit
        # callers without a probe retain the historical modern-first behavior,
        # but a probed 2020.x build is never sent modern selection flags.
        hbond_backend = str(features.get("hbond_backend") or "modern-selection")
        hbond_backend_family = canonical_hbond_backend_family(hbond_backend)
        hbond_probe_available = "hbond_backend" in features
        hbond_legacy_available = bool(
            features.get("hbond_legacy_available")
            or not hbond_probe_available
        )
        hbond_dir = root / "hbond"
        hbond_dir.mkdir(parents=True, exist_ok=True)
        for ligand_group in ligand_groups:
            element_check = element_status.get(ligand_group, 'unknown-elements')
            known_no_candidates = element_check == 'no-candidates'
            label = ligand_label(ligand_group)
            out = hbond_dir / f"receptor_{label}_count.xvg"
            dist = hbond_dir / f"receptor_{label}_distance_distribution.xvg"
            angle = hbond_dir / f"receptor_{label}_angle_distribution.xvg"
            hbond_common = make_provenance(
                "hbond",
                object_a=molecular_object(receptor, "receptor"),
                object_b=molecular_object(ligand_group, "ligand"),
                measure_selection=[receptor, ligand_group],
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric="inter-group hydrogen bonds",
                unit="mixed; see per-output metric",
                parameters={
                    "element_preflight": element_check,
                    "element_preflight_scope": "explicit TPR elements; candidates do not establish donors/acceptors",
                    "backend": hbond_backend,
                    "backend_semantic_family": hbond_backend_family or "unresolved",
                },
            )
            hbond_details = {
                out: {
                    **hbond_common,
                    "metric": "hydrogen-bond count per frame",
                    "unit": "count",
                },
                dist: {
                    **hbond_common,
                    "metric": "hydrogen-bond donor-acceptor distance distribution",
                    "unit": "nm",
                },
                angle: {
                    **hbond_common,
                    "metric": "hydrogen-bond angle distribution",
                    "unit": "degrees",
                },
            }
            if known_no_candidates:
                record_outcome(
                    'hbond', f'receptor-{ligand_group}', 'not-applicable',
                    common_provenance=hbond_common,
                    reason='TPR confirms this group contains only carbon and hydrogen; no N/O candidates',
                )
                continue
            legacy_hbond_geometry = dict(
                features.get("hbond_legacy_geometry") or {}
            )
            hbond_geometry = dict(features.get("hbond_geometry") or {})
            if hbond_backend == "legacy-subcommand" and legacy_hbond_geometry:
                effective_legacy_geometry = {
                    **legacy_hbond_geometry,
                    "merge_duplicate_donor_acceptor_pairs": False,
                    "merge_policy": "explicit AutoGMX no-merge policy",
                }
            else:
                effective_legacy_geometry = legacy_hbond_geometry
            effective_hbond_geometry = (
                effective_legacy_geometry
                if hbond_backend == "legacy-subcommand"
                else hbond_geometry
            )
            hbond_parameters = {
                **hbond_common["parameters"],
                "backend": hbond_backend,
                "backend_semantic_family": hbond_backend_family or "unresolved",
                "gromacs_version": features.get("gromacs_version"),
                "effective_geometry": effective_hbond_geometry,
                "geometry_flags_explicit": bool(
                    hbond_geometry_command_flags(effective_hbond_geometry)
                ),
                "geometry_flags": hbond_geometry_command_flags(
                    effective_hbond_geometry
                ),
                "help_geometry_defaults": (
                    legacy_hbond_geometry
                    if hbond_backend == "legacy-subcommand"
                    else hbond_geometry
                ),
                "distance_definition": effective_hbond_geometry.get(
                    "distance_definition", "donor-acceptor"
                ),
                "distance_cutoff_nm": effective_hbond_geometry.get(
                    "distance_cutoff_nm"
                ),
                "neighbor_search_cutoff_nm": effective_hbond_geometry.get(
                    "neighbor_search_cutoff_nm"
                ),
                "angle_cutoff_degrees": effective_hbond_geometry.get(
                    "angle_cutoff_degrees"
                ),
                "angle_definition": effective_hbond_geometry.get(
                    "angle_definition"
                ) or effective_hbond_geometry.get("angle_convention"),
                "angle_convention": effective_hbond_geometry.get(
                    "angle_convention"
                ),
                "donor_elements": effective_hbond_geometry.get("donor_elements"),
                "acceptor_elements": effective_hbond_geometry.get("acceptor_elements"),
                "donor_rule": effective_hbond_geometry.get("donor_rule"),
                "nitrogen_acceptors": effective_hbond_geometry.get("nitrogen_acceptors"),
                "merge_duplicate_donor_acceptor_pairs": effective_hbond_geometry.get(
                    "merge_duplicate_donor_acceptor_pairs"
                ),
                "merge_policy": effective_hbond_geometry.get("merge_policy") or (
                    "merge duplicate donor-acceptor pairs"
                    if effective_hbond_geometry.get(
                        "merge_duplicate_donor_acceptor_pairs"
                    ) else "keep duplicate donor-acceptor pairs separate"
                ),
                "selection_semantics": (
                    "modern-selection-pairs"
                    if hbond_backend_family == "modern-selection" else
                    "legacy-index-groups"
                    if hbond_backend_family == "legacy-hbond" else "unresolved"
                ),
                "pbc_policy": "geometry trajectory plus backend-specific periodic measurement",
                "pbc_flag": None,
            }
            if hbond_backend == "unavailable":
                reason = "GROMACS hbond backend is unavailable according to version/help capability probe"
                warnings.append(f"receptor-{ligand_group} hydrogen bonds failed: {reason}")
                record_outcome(
                    "hbond", f"receptor-{ligand_group}", "failed",
                    common_provenance={**hbond_common, "parameters": hbond_parameters},
                    reason=reason,
                )
                continue
            hbond_details = {
                path: {**detail, "parameters": dict(hbond_parameters)}
                for path, detail in hbond_details.items()
            }
            if hbond_backend == "legacy-subcommand":
                initial_command = [
                    gmx, "hbond-legacy", "-s", str(tpr), "-f", str(geometry_xtc),
                    "-n", str(index), "-num", str(out), "-dist", str(dist),
                    "-ang", str(angle),
                ]
                geometry_flags = hbond_geometry_command_flags(
                    effective_hbond_geometry
                )
                initial_command.extend(geometry_flags)
                if not any(flag in {"-merge", "-nomerge"} for flag in geometry_flags):
                    if features.get("hbond_legacy_nomerge") is not False:
                        initial_command.append("-nomerge")
                if features.get("hbond_legacy_nthreads") is not False:
                    initial_command.extend(["-nthreads", str(analysis_threads)])
                initial_stdin = f"{groups[receptor]}\n{groups[ligand_group]}\n"
            elif hbond_backend == "legacy-gmx-hbond":
                initial_command = [
                    gmx, "hbond", "-s", str(tpr), "-f", str(geometry_xtc),
                    "-n", str(index), "-num", str(out), "-dist", str(dist),
                    "-ang", str(angle),
                ]
                initial_command.extend(
                    hbond_geometry_command_flags(effective_hbond_geometry)
                )
                initial_stdin = f"{groups[receptor]}\n{groups[ligand_group]}\n"
            else:
                initial_command = [
                    gmx, "hbond", "-s", str(tpr), "-f", str(geometry_xtc), "-n", str(index),
                    "-r", f'group "{receptor}"', "-t", f'group "{ligand_group}"',
                    "-num", str(out), "-dist", str(dist), "-ang", str(angle),
                ]
                initial_command.extend(
                    hbond_geometry_command_flags(effective_hbond_geometry)
                )
                initial_stdin = None
            ok, error = run_optional(
                resolve_optional_command(
                    initial_command + trajectory_time_args,
                    inputs=[tpr, geometry_xtc, index],
                ),
                cwd=hbond_dir, inputs=[tpr, geometry_xtc, index], outputs=[out, dist, angle],
                stdin=initial_stdin, env=analysis_env,
            )
            if ok:
                produced.extend([out, dist, angle])
                record_outcome(
                    "hbond", f"receptor-{ligand_group}", "produced",
                    output_paths=[out, dist, angle],
                    details=hbond_details,
                    common_provenance={
                        **hbond_common, "parameters": dict(hbond_parameters),
                    },
                )
            else:
                # Only a modern-selection failure may be retried with a
                # separately probed hbond-legacy command.  A 2020.x legacy
                # gmx hbond failure is not silently reinterpreted as another
                # subcommand.
                if hbond_backend not in {"modern-selection", "unprobed"} or not hbond_legacy_available:
                    concise = _concise_error(error)
                    warnings.append(
                        f"receptor-{ligand_group} hydrogen bonds failed ({hbond_backend}): {concise}"
                    )
                    record_outcome(
                        "hbond", f"receptor-{ligand_group}", "failed",
                        common_provenance={**hbond_common, "parameters": hbond_parameters},
                        reason=concise,
                    )
                    continue
                if _hbond_not_applicable(error):
                    warnings.append(
                        f'receptor-{ligand_group}: selection hbond did not recognize donors/acceptors; '
                        'checking hbond-legacy; inspect TPR element metadata before a chemical conclusion'
                    )
                legacy_error = None
                for subcommand in ("hbond-legacy",):
                    legacy_command = [
                        gmx, subcommand, "-s", str(tpr), "-f", str(geometry_xtc),
                        "-n", str(index), "-num", str(out), "-dist", str(dist),
                        "-ang", str(angle),
                    ]
                    fallback_geometry_flags = hbond_geometry_command_flags(
                        {
                            **legacy_hbond_geometry,
                            "merge_duplicate_donor_acceptor_pairs": False,
                            "merge_policy": "explicit AutoGMX no-merge fallback policy",
                        }
                    )
                    legacy_command.extend(fallback_geometry_flags)
                    if not any(
                        flag in {"-merge", "-nomerge"}
                        for flag in fallback_geometry_flags
                    ) and features.get("hbond_legacy_nomerge") is not False:
                        legacy_command.append("-nomerge")
                    if features.get("hbond_legacy_nthreads") is not False:
                        legacy_command.extend(["-nthreads", str(analysis_threads)])
                    ok_legacy, legacy_error = run_optional(
                        resolve_optional_command(
                            legacy_command + trajectory_time_args,
                            inputs=[tpr, geometry_xtc, index],
                        ),
                        cwd=hbond_dir, inputs=[tpr, geometry_xtc, index], outputs=[out, dist, angle],
                        stdin=f"{groups[receptor]}\n{groups[ligand_group]}\n",
                        env=analysis_env,
                    )
                    if ok_legacy:
                        produced.extend([out, dist, angle])
                        legacy_parameters = {
                            **hbond_parameters,
                            "implementation": "hbond-legacy",
                            "backend": "legacy-subcommand",
                            "backend_semantic_family": "legacy-hbond",
                            "gromacs_version": features.get("gromacs_version"),
                            "initial_backend": hbond_backend,
                            "initial_failure_reason": _concise_error(error),
                            "fallback_backend": "hbond-legacy",
                            "semantic_fallback": True,
                            "fallback_result": "produced",
                            "geometry_flags_explicit": bool(
                                fallback_geometry_flags
                            ),
                            "geometry_flags": list(fallback_geometry_flags),
                            "effective_geometry": {
                                **legacy_hbond_geometry,
                                "merge_duplicate_donor_acceptor_pairs": False,
                                "merge_policy": "explicit AutoGMX no-merge fallback policy",
                            },
                            "help_geometry_defaults": legacy_hbond_geometry,
                            "distance_definition": legacy_hbond_geometry.get(
                                "distance_definition", "hydrogen-acceptor"
                            ),
                            "distance_cutoff_nm": legacy_hbond_geometry.get(
                                "distance_cutoff_nm"
                            ),
                            "angle_definition": legacy_hbond_geometry.get(
                                "angle_definition"
                            ) or legacy_hbond_geometry.get("angle_convention"),
                            "angle_cutoff_degrees": legacy_hbond_geometry.get(
                                "angle_cutoff_degrees"
                            ),
                            "angle_convention": legacy_hbond_geometry.get(
                                "angle_convention"
                            ),
                            "donor_elements": legacy_hbond_geometry.get(
                                "donor_elements"
                            ),
                            "acceptor_elements": legacy_hbond_geometry.get(
                                "acceptor_elements"
                            ),
                            "donor_rule": legacy_hbond_geometry.get("donor_rule"),
                            "nitrogen_acceptors": legacy_hbond_geometry.get(
                                "nitrogen_acceptors"
                            ),
                            "merge_duplicate_donor_acceptor_pairs": (
                                False
                            ),
                            "merge_policy": "explicit AutoGMX no-merge fallback policy",
                            "selection_semantics": "legacy-index-groups",
                            "pbc_flag": None,
                            "pbc_semantics": "legacy-backend-intrinsic-unverified",
                            "threads": analysis_threads,
                        }
                        legacy_details = {
                            path: {
                                **detail,
                                "parameters": dict(legacy_parameters),
                            }
                            for path, detail in hbond_details.items()
                        }
                        record_outcome(
                            "hbond", f"receptor-{ligand_group}", "produced",
                            output_paths=[out, dist, angle],
                            details=legacy_details,
                            common_provenance={
                                **hbond_common,
                                "parameters": legacy_parameters,
                            },
                        )
                        break
                else:
                    concise_new = _concise_error(error)
                    concise_legacy = _concise_error(legacy_error)
                    warnings.append(
                        f"receptor-{ligand_group} hydrogen bonds failed: "
                        f"selection={concise_new}; legacy={concise_legacy}"
                    )
                    record_outcome(
                        "hbond",
                        f"receptor-{ligand_group}",
                        "failed",
                        common_provenance={**hbond_common, "parameters": {
                            **hbond_parameters,
                            "initial_backend": hbond_backend,
                            "initial_failure_reason": concise_new,
                            "fallback_backend": "hbond-legacy",
                            "fallback_failure_reason": concise_legacy,
                            "semantic_fallback": True,
                            "fallback_result": "failed",
                        }},
                        reason=(
                            f"selection implementation: {concise_new}; "
                            f"legacy implementation: {concise_legacy}"
                        ),
                    )
    elif options.get("hbond", True):
        record_outcome(
            "hbond",
            "receptor-ligand",
            "not-applicable",
            common_provenance=make_provenance(
                "hbond",
                object_a=molecular_object(receptor, "receptor"),
                measure_selection=receptor,
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric="inter-group hydrogen bonds",
                unit="count",
            ),
            reason="no ligand analysis group was detected",
        )
    if (options.get("distance", True) or options.get("contacts", True)) and ligand_groups:
        batch_distance = bool(
            len(ligand_groups) > 1
            and options.get("prefer_batch_distance", True)
            and features.get("distance_selection_file")
            and features.get("distance_all_output")
        )
        batch_contacts = bool(
            len(ligand_groups) > 1
            and options.get("prefer_batch_mindist", True)
            and features.get("mindist_multiple_groups")
            and features.get("mindist_distance_output")
            and features.get("mindist_contact_output")
        )
        distance_fallback = bool(
            options.get("distance", True)
            and len(ligand_groups) > 1
            and options.get("prefer_batch_distance", True)
            and not batch_distance
        )
        contacts_fallback = bool(
            options.get("contacts", True)
            and len(ligand_groups) > 1
            and options.get("prefer_batch_mindist", True)
            and not batch_contacts
        )
        if distance_fallback:
            fallback_reasons.append(
                "distance batch unavailable: current GROMACS help probe did not "
                "confirm both -sf and -oall"
            )
        if contacts_fallback:
            fallback_reasons.append(
                "mindist batch unavailable: current GROMACS help probe did not "
                "confirm -ng, -od and -on"
            )

        distance_done = False
        if options.get("distance", True) and batch_distance:
            distance_dir = root / "distance"
            selection_file = write_distance_selection_file(
                distance_dir / "receptor_ligand_distance.sel",
                receptor,
                ligand_groups,
                runner=runner,
                parents=[tpr, index],
            )
            batch_output = distance_dir / "receptor_ligands_com_distance.xvg"
            targets = [
                distance_dir / f"receptor_{ligand_label(group)}_com.xvg"
                for group in ligand_groups
            ]
            distance_batch_provenance = make_provenance(
                "distance",
                object_a=molecular_object(receptor, "receptor"),
                object_b={
                    "name": ", ".join(ligand_groups),
                    "role": "ligand-set",
                    "group": list(ligand_groups),
                    "group_index": [groups[group] for group in ligand_groups],
                },
                measure_selection=[
                    f"COM({receptor}) to COM({group})"
                    for group in ligand_groups
                ],
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric="center-of-mass separation",
                unit="nm",
                parameters={"execution_mode": "batch"},
            )
            ok, error = run_optional(
                resolve_optional_command([
                    gmx, "distance", "-s", str(tpr), "-f", str(geometry_xtc),
                    "-n", str(index), "-sf", str(selection_file),
                    # Each selection is exactly one COM pair; -oav preserves
                    # the value and includes named legends, unlike -oall.
                    "-oav" if features.get("distance_average_output") else "-oall", str(batch_output),
                ] + trajectory_time_args, inputs=[
                    tpr, geometry_xtc, index, selection_file,
                    *([capabilities_record] if capabilities_record else []),
                ]),
                cwd=distance_dir,
                inputs=[
                    tpr, geometry_xtc, index, selection_file,
                    *([capabilities_record] if capabilities_record else []),
                ],
                outputs=[batch_output],
                env=analysis_env,
            )
            if ok:
                try:
                    split_outputs = split_batch_xvg(
                        batch_output, ligand_groups, targets,
                    )
                except (OSError, ValueError) as exc:
                    error = str(exc)
                else:
                    produced.extend([batch_output, *split_outputs])
                    details: dict[Path, Mapping[str, Any]] = {
                        batch_output: distance_batch_provenance,
                    }
                    for group, target in zip(ligand_groups, split_outputs):
                        details[target] = make_provenance(
                            "distance",
                            object_a=molecular_object(receptor, "receptor"),
                            object_b=molecular_object(group, "ligand"),
                            measure_selection=f"COM({receptor}) to COM({group})",
                            fit_group="Backbone",
                            reference="Backbone-fitted preprocessed trajectory",
                            metric="center-of-mass separation",
                            unit="nm",
                            parameters={
                                "execution_mode": "batch",
                                "batch_source": str(batch_output),
                            },
                        )
                    record_outcome(
                        "distance", "receptor-all-ligands", "produced",
                        output_paths=[batch_output, *split_outputs],
                        details=details,
                        common_provenance=distance_batch_provenance,
                    )
                    distance_mode = "batch"
                    distance_done = True
            if not distance_done:
                reason = (
                    "distance batch fallback: "
                    f"{_concise_error(error or 'unknown batch failure')}"
                )
                warnings.append(reason)
                fallback_reasons.append(reason)
                distance_fallback = True

        if options.get("distance", True) and not distance_done:
            distance_mode = (
                "per_ligand_fallback" if distance_fallback else "per_ligand"
            )
            for ligand_group in ligand_groups:
                label = ligand_label(ligand_group)
                out = root / "distance" / f"receptor_{label}_com.xvg"
                run(
                    f"receptor-{ligand_group} COM distance",
                    [
                        gmx, "distance", "-s", str(tpr), "-f", str(geometry_xtc),
                        "-n", str(index), "-select",
                        f"com of group {_selection_group(receptor)} plus "
                        f"com of group {_selection_group(ligand_group)}",
                        "-oall", str(out),
                    ],
                    out,
                    analysis="distance",
                    target=f"receptor-{ligand_group}",
                    output_provenance=make_provenance(
                        "distance",
                        object_a=molecular_object(receptor, "receptor"),
                        object_b=molecular_object(ligand_group, "ligand"),
                        measure_selection=(
                            f"COM({receptor}) to COM({ligand_group})"
                        ),
                        fit_group="Backbone",
                        reference="Backbone-fitted preprocessed trajectory",
                        metric="center-of-mass separation",
                        unit="nm",
                        parameters={"execution_mode": distance_mode},
                    ),
                )

        contacts_done = False
        if options.get("contacts", True) and batch_contacts:
            contacts_dir = root / "contacts"
            contacts_dir.mkdir(parents=True, exist_ok=True)
            minimum_batch = contacts_dir / "receptor_ligands_minimum_distance.xvg"
            count_batch = contacts_dir / "receptor_ligands_contact_count.xvg"
            minimum_targets = [
                contacts_dir / f"receptor_{ligand_label(group)}_minimum_distance.xvg"
                for group in ligand_groups
            ]
            count_targets = [
                contacts_dir / f"receptor_{ligand_label(group)}_contact_count.xvg"
                for group in ligand_groups
            ]
            contacts_batch_provenance = make_provenance(
                "contacts",
                object_a=molecular_object(contact_receptor, contact_receptor_role),
                object_b={
                    "name": ", ".join(ligand_groups),
                    "role": "ligand-set",
                    "group": list(contact_ligand_groups),
                    "group_index": [groups[group] for group in contact_ligand_groups],
                },
                measure_selection=[
                    f"{contact_receptor} versus {group}" for group in contact_ligand_groups
                ],
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric=f"minimum {contact_metric_basis} distance and {contact_metric_basis} contacts within cutoff",
                unit="mixed; see per-output metric",
                parameters={
                    "cutoff_nm": contact_cutoff_nm,
                    "atom_basis": contact_atom_basis,
                    "heavy_groups_available": heavy_groups_available,
                    "receptor_group": contact_receptor,
                    "ligand_groups": list(contact_ligand_groups),
                    "execution_mode": "batch",
                },
            )
            ok, error = run_optional(
                resolve_optional_command([
                    gmx, "mindist", "-s", str(tpr), "-f", str(geometry_xtc),
                    "-n", str(index), "-ng", str(len(ligand_groups)),
                    "-od", str(minimum_batch), "-on", str(count_batch),
                    "-d", f"{contact_cutoff_nm:g}",
                ] + trajectory_time_args, inputs=[
                    tpr, geometry_xtc, index,
                    *([capabilities_record] if capabilities_record else []),
                ]),
                cwd=contacts_dir,
                inputs=[
                    tpr, geometry_xtc, index,
                    *([capabilities_record] if capabilities_record else []),
                ],
                outputs=[minimum_batch, count_batch],
                stdin=(
                    f"{groups[contact_receptor]}\n"
                    + "".join(f"{groups[group]}\n" for group in contact_ligand_groups)
                ),
                env=analysis_env,
            )
            if ok:
                try:
                    minimum_outputs = split_batch_xvg(
                        minimum_batch, ligand_groups, minimum_targets,
                    )
                    count_outputs = split_batch_xvg(
                        count_batch, ligand_groups, count_targets,
                    )
                except (OSError, ValueError) as exc:
                    error = str(exc)
                else:
                    produced.extend([
                        minimum_batch, count_batch,
                        *minimum_outputs, *count_outputs,
                    ])
                    details = {
                        minimum_batch: {
                            **contacts_batch_provenance,
                            "metric": "minimum atom-pair distance",
                            "unit": "nm",
                        },
                        count_batch: {
                            **contacts_batch_provenance,
                            "metric": f"{contact_metric_basis} contact count within {contact_cutoff_nm:g} nm",
                            "unit": "count",
                        },
                    }
                    for group, contact_group, minimum_target, count_target in zip(
                        ligand_groups, contact_ligand_groups, minimum_outputs, count_outputs,
                    ):
                        per_group = make_provenance(
                            "contacts",
                            object_a=molecular_object(contact_receptor, contact_receptor_role),
                            object_b=molecular_object(contact_group, contact_ligand_role, name=group),
                            measure_selection=f"{contact_receptor} versus {contact_group}",
                            fit_group="Backbone",
                            reference="Backbone-fitted preprocessed trajectory",
                            metric=f"minimum {contact_metric_basis} distance and {contact_metric_basis} contact count",
                            unit="mixed; see per-output metric",
                            parameters={
                                "cutoff_nm": contact_cutoff_nm,
                                "atom_basis": contact_atom_basis,
                                "heavy_groups_available": heavy_groups_available,
                                "receptor_group": contact_receptor,
                                "ligand_group": contact_group,
                                "execution_mode": "batch",
                            },
                        )
                        details[minimum_target] = {
                            **per_group,
                            "metric": "minimum atom-pair distance",
                            "unit": "nm",
                        }
                        details[count_target] = {
                            **per_group,
                            "metric": f"{contact_metric_basis} contact count within {contact_cutoff_nm:g} nm",
                            "unit": "count",
                        }
                    record_outcome(
                        "contacts", "receptor-all-ligands", "produced",
                        output_paths=[
                            minimum_batch, count_batch,
                            *minimum_outputs, *count_outputs,
                        ],
                        details=details,
                        common_provenance=contacts_batch_provenance,
                    )
                    contact_mode = "batch"
                    contacts_done = True
            if not contacts_done:
                reason = (
                    "mindist batch fallback: "
                    f"{_concise_error(error or 'unknown batch failure')}"
                )
                warnings.append(reason)
                fallback_reasons.append(reason)
                contacts_fallback = True

        if options.get("contacts", True) and not contacts_done:
            contact_mode = (
                "per_ligand_fallback" if contacts_fallback else "per_ligand"
            )
            for ligand_group, contact_group in zip(ligand_groups, contact_ligand_groups):
                label = ligand_label(ligand_group)
                contacts_dir = root / "contacts"
                minimum = contacts_dir / f"receptor_{label}_minimum_distance.xvg"
                count = contacts_dir / f"receptor_{label}_contact_count.xvg"
                contacts_dir.mkdir(parents=True, exist_ok=True)
                ok, error = run_optional(
                    resolve_optional_command([
                        gmx, "mindist", "-s", str(tpr), "-f", str(geometry_xtc),
                        "-n", str(index), "-od", str(minimum), "-on", str(count),
                        "-d", f"{contact_cutoff_nm:g}",
                    ] + trajectory_time_args, inputs=[tpr, geometry_xtc, index]),
                    cwd=contacts_dir,
                    inputs=[tpr, geometry_xtc, index],
                    outputs=[minimum, count],
                    stdin=f"{groups[contact_receptor]}\n{groups[contact_group]}\n",
                    env=analysis_env,
                )
                if ok:
                    produced.extend([minimum, count])
                    contact_common = make_provenance(
                        "contacts",
                        object_a=molecular_object(contact_receptor, contact_receptor_role),
                        object_b=molecular_object(contact_group, contact_ligand_role, name=ligand_group),
                        measure_selection=f"{contact_receptor} versus {contact_group}",
                        fit_group="Backbone",
                        reference="Backbone-fitted preprocessed trajectory",
                        metric=f"minimum {contact_metric_basis} distance and {contact_metric_basis} contacts within cutoff",
                        unit="mixed; see per-output metric",
                        parameters={
                            "cutoff_nm": contact_cutoff_nm,
                            "atom_basis": contact_atom_basis,
                            "heavy_groups_available": heavy_groups_available,
                            "receptor_group": contact_receptor,
                            "ligand_group": contact_group,
                            "execution_mode": contact_mode,
                        },
                    )
                    record_outcome(
                        "contacts", f"receptor-{ligand_group}", "produced",
                        output_paths=[minimum, count],
                        details={
                            minimum: {
                                **contact_common,
                                "metric": "minimum atom-pair distance",
                                "unit": "nm",
                            },
                            count: {
                                **contact_common,
                            "metric": f"{contact_metric_basis} contact count within {contact_cutoff_nm:g} nm",
                                "unit": "count",
                            },
                        },
                        common_provenance=contact_common,
                    )
                else:
                    concise = _concise_error(error)
                    warnings.append(
                        f"receptor-{ligand_group} minimum distance/contact count: "
                        f"{concise}"
                    )
                    record_outcome(
                        "contacts", f"receptor-{ligand_group}", "failed",
                        common_provenance=make_provenance(
                            "contacts",
                            object_a=molecular_object(contact_receptor, contact_receptor_role),
                            object_b=molecular_object(contact_group, contact_ligand_role, name=ligand_group),
                            measure_selection=f"{contact_receptor} versus {contact_group}",
                            fit_group="Backbone",
                            reference="Backbone-fitted preprocessed trajectory",
                            metric=(
                                f"minimum {contact_metric_basis} distance and {contact_metric_basis} "
                                "contacts within cutoff"
                            ),
                            unit="mixed",
                            parameters={
                                "cutoff_nm": contact_cutoff_nm,
                                "atom_basis": contact_atom_basis,
                                "heavy_groups_available": heavy_groups_available,
                                "receptor_group": contact_receptor,
                                "ligand_group": contact_group,
                                "execution_mode": contact_mode,
                            },
                        ),
                        reason=concise,
                    )
    elif options.get("distance", True) or options.get("contacts", True):
        for analysis_name, metric, unit in (
            ("distance", "center-of-mass separation", "nm"),
            ("contacts", "minimum atom-pair distance and contact count", "mixed"),
        ):
            if not options.get(analysis_name, True):
                continue
            record_outcome(
                analysis_name,
                "receptor-ligand",
                "not-applicable",
                common_provenance=make_provenance(
                    analysis_name,
                    object_a=molecular_object(receptor, "receptor"),
                    measure_selection=receptor,
                    fit_group="Backbone",
                    reference="Backbone-fitted preprocessed trajectory",
                    metric=metric,
                    unit=unit,
                ),
                reason="no ligand analysis group was detected",
            )
    if options.get("sasa", True):
        # ``gmx sasa`` distinguishes the atoms defining the solvent-exposed
        # surface from the output selection.  A ligand-only surface is an
        # isolated-ligand observable and must never be labelled as exposure in
        # the complex.  Run one explicit output selection at a time so the
        # generated XVG has an unambiguous target and provenance.
        sasa_dir = root / "sasa"
        sasa_dir.mkdir(parents=True, exist_ok=True)
        surface_group = "SASA_Surface"
        sasa_ligands = (
            [name for _position, name in ligand_component_groups]
            if ligand_component_groups else list(ligand_groups)
        )
        cofactor_groups = sorted(
            name for name in groups if name.upper() in COFACTORS
            and groups.get(name) is not None
        )
        p450_mode = bool(options.get("p450_mode"))
        surface_definition = audit_sasa_surface(
            Path(index), required_ligand_groups=sasa_ligands,
            required_cofactor_groups=cofactor_groups, p450_mode=p450_mode,
        )
        sasa_spatial_definition = dict(options.get("sasa_spatial_definition") or {})
        try:
            sasa_xtc = trajectory_router.trajectory_for("sasa")
        except ValueError:
            sasa_xtc = None
        isolated_xtc = trajectory_router.geometry
        try:
            sasa_index_groups = read_sasa_index_atom_groups(Path(index))
        except (OSError, ValueError):
            sasa_index_groups = {}

        from .scientific_validation import validate_component_whole_batch

        component_whole_counters: dict[str, int] = {}
        isolated_groups = list(sasa_ligands)
        isolated_evidence = [{"parameters": {
            "selection": ligand_group,
            "index_path": str(index), "topology_path": str(tpr),
            "trajectory_path": str(isolated_xtc or ""),
            "atom_indices": list(sasa_index_groups.get(ligand_group) or ()),
            "trajectory_role": "geometry",
        }} for ligand_group in isolated_groups]
        component_whole_results = dict(zip(
            isolated_groups,
            validate_component_whole_batch(
                isolated_evidence, telemetry=component_whole_counters,
                runtime_context=validation_runtime,
            ),
            strict=True,
        ))

        def run_sasa_output(
            *, label: str, target: str, output_group: str, surface: str,
            context: str, object_role: str, isolated: bool = False,
        ) -> None:
            out = sasa_dir / f"{label}.xvg"
            diagnostics: dict[str, str] = {}
            requested_probe = options.get("sasa_probe_radius_nm")
            requested_ndots = options.get("sasa_ndots")
            observable_type = "isolated_ligand_sasa" if isolated else "complex_context_sasa"
            trajectory_role = "geometry" if isolated else "SASAAnalysisTrajectory"
            observable_xtc = isolated_xtc if isolated else sasa_xtc
            sasa_command = [
                gmx, "sasa", "-s", str(tpr), "-f", str(observable_xtc or ""),
                "-n", str(index), "-surface", f'group "{surface}"',
                "-output", f'group "{output_group}"', "-o", str(out),
            ]
            if requested_probe is not None:
                sasa_command.extend(["-probe", f"{float(requested_probe):g}"])
            if requested_ndots is not None:
                sasa_command.extend(["-ndots", str(int(requested_ndots))])
            sasa_execution_command = [*sasa_command, *trajectory_time_args]
            membership = (
                validate_sasa_output_subset(surface_definition, output_group, Path(index))
                if not isolated else {
                    "status": "VALID" if sasa_index_groups.get(output_group) else "INVALID",
                    "code": "SASA_OUTPUT_SUBSET_VALID" if sasa_index_groups.get(output_group) else "SASA_OUTPUT_NOT_SUBSET_OF_SURFACE",
                    "output_atom_indices": list(sasa_index_groups.get(output_group) or ()),
                    "output_atom_count": len(sasa_index_groups.get(output_group) or ()),
                }
            )
            sasa_checks = {"membership_validation": dict(membership)}
            component_whole = None
            if isolated:
                component_whole_result = component_whole_results[output_group]
                component_whole = component_whole_result.to_dict()
                sasa_checks["component_whole_validation"] = component_whole
                if component_whole_result.status is not AnalysisStatus.SUCCESS:
                    membership = {
                        "status": "INVALID", "code": component_whole_result.code,
                        "reason": component_whole_result.message,
                        "output_atom_indices": list(membership.get("output_atom_indices") or ()),
                        "output_atom_count": membership.get("output_atom_count"),
                    }
            elif sasa_spatial_definition.get("status") != "VALID":
                membership = {
                    "status": "INVALID",
                    "code": (
                        "SASA_SURFACE_PBC_SPLIT"
                        if sasa_spatial_definition.get("status") == "INVALID"
                        else "SASA_ASSEMBLY_POLICY_UNSUPPORTED"
                    ),
                    "reason": str(sasa_spatial_definition.get("reason") or sasa_spatial_definition.get("code") or "SASA spatial assembly is unavailable"),
                    "output_atom_indices": list(membership.get("output_atom_indices") or ()),
                }
            elif sasa_xtc is None:
                membership = {
                    "status": "INVALID", "code": "SASA_SURFACE_SPATIAL_VALIDATION_MISSING",
                    "reason": "SASAAnalysisTrajectory is absent",
                    "output_atom_indices": list(membership.get("output_atom_indices") or ()),
                }
            provenance = make_provenance(
                "sasa",
                object_a=molecular_object(output_group, object_role, name=target),
                measure_selection=output_group,
                fit_group=None,
                reference=(
                    "GeometryAnalysisTrajectory; independently validated whole isolated ligand; no rotational fitting"
                    if isolated else
                    "SASAAnalysisTrajectory; receptor-anchored AutoGMX per-frame nearest-image assembly; no fitting"
                ),
                metric=(
                    "isolated ligand solvent-accessible surface area"
                    if isolated else "solvent-accessible surface area in complex context"
                ),
                unit="nm^2",
                parameters={
                    "surface_selection": surface,
                    "output_selection": output_group,
                    "surface_definition": (
                        dict(surface_definition) if not isolated else {
                            "status": "VALID", "surface_group": output_group,
                            "surface_atoms": list(membership.get("output_atom_indices") or ()),
                            "surface_atom_count": membership.get("output_atom_count"),
                            "surface_components": {
                                output_group: membership.get("output_atom_count"),
                            },
                        }
                    ),
                    **({"component_whole_definition": component_whole} if isolated else {
                        "sasa_spatial_definition": sasa_spatial_definition,
                    }),
                    "surface_atom_count": (
                        surface_definition.get("surface_atom_count") if not isolated
                        else membership.get("output_atom_count")
                    ),
                    "surface_components": (
                        surface_definition.get("surface_components") if not isolated
                        else {output_group: membership.get("output_atom_count")}
                    ),
                    "output_atom_indices": list(membership.get("output_atom_indices") or ()),
                    "output_atom_count": membership.get("output_atom_count"),
                    "p450_mode": p450_mode,
                    "gromacs_version": features.get("gromacs_version"),
                    "context": context,
                    "isolated": bool(isolated),
                    "observable_type": observable_type,
                    "image_policy_id": (
                        None if isolated else sasa_spatial_definition.get(
                            "image_policy_id", SASA_IMAGE_POLICY_ID,
                        )
                    ),
                    "mapping_description": (
                        None if isolated else sasa_spatial_definition.get(
                            "mapping_description", SASA_MAPPING_DESCRIPTION,
                        )
                    ),
                    "component_image_reference": (
                        None if isolated else sasa_spatial_definition.get(
                            "component_image_reference", dict(SASA_COMPONENT_IMAGE_REFERENCE),
                        )
                    ),
                    "assembly_policy": (
                        None if isolated else sasa_spatial_definition.get("assembly_policy")
                    ),
                    "compactness_validation_policy": (
                        None if isolated else sasa_spatial_definition.get(
                            "compactness_validation_policy",
                        )
                    ),
                    "temporal_status": (
                        None if isolated else sasa_spatial_definition.get(
                            "temporal_status", "NOT_APPLICABLE",
                        )
                    ),
                    "trajectory_path": str(observable_xtc or ""),
                    "probe_radius_nm": requested_probe,
                    "ndots": requested_ndots,
                    "effective_probe_radius_nm": (
                        float(requested_probe) if requested_probe is not None else "gromacs_default"
                    ),
                    "effective_ndots": (
                        int(requested_ndots) if requested_ndots is not None else "gromacs_default"
                    ),
                    "actual_command": {
                        "argv": [str(item) for item in sasa_execution_command],
                        "probe_flag": requested_probe is not None,
                        "ndots_flag": requested_ndots is not None,
                    },
                    "pbc_policy": "geometry trajectory plus metric-specific periodic measurement",
                },
                trajectory_role_override=trajectory_role,
            )
            provenance["parameters"]["observable_definition_digest"] = digest_json({
                "observable_type": observable_type,
                "trajectory_role": trajectory_role,
                "surface_selection": surface,
                "output_selection": output_group,
                "output_atom_indices": list(membership.get("output_atom_indices") or ()),
                "probe_radius_nm": requested_probe,
                "ndots": requested_ndots,
                **({
                    "surface_membership_sha256": surface_definition.get("surface_membership_sha256"),
                    "image_policy_id": sasa_spatial_definition.get(
                        "image_policy_id", SASA_IMAGE_POLICY_ID,
                    ),
                    "mapping_description": sasa_spatial_definition.get(
                        "mapping_description", SASA_MAPPING_DESCRIPTION,
                    ),
                    "component_image_reference": sasa_spatial_definition.get(
                        "component_image_reference", dict(SASA_COMPONENT_IMAGE_REFERENCE),
                    ),
                    "sasa_image_policy": sasa_spatial_definition.get(
                        "image_policy_id", SASA_IMAGE_POLICY_ID,
                    ),
                    "sasa_assembly_policy": sasa_spatial_definition.get("assembly_policy"),
                    "sasa_spatial_status": sasa_spatial_definition.get("status"),
                    "compactness_validation_policy": sasa_spatial_definition.get("compactness_validation_policy"),
                } if not isolated else {
                    "whole_validation_code": (component_whole or {}).get("code"),
                    "whole_definition_version": (component_whole or {}).get("details", {}).get("definition_version"),
                }),
            })
            prevalidated_sasa_geometry = None
            if isolated and component_whole is not None:
                provenance["scientific_validation"] = {**component_whole, **sasa_checks}
            if not isolated:
                geometry_validation = validate_scientific_evidence(
                    "sasa_geometry", provenance,
                    runtime_context=validation_runtime,
                )
                sasa_checks["geometry_validation"] = geometry_validation.to_dict()
                provenance["scientific_validation"] = {**geometry_validation.to_dict(), **sasa_checks}
                prevalidated_sasa_geometry = make_sasa_prevalidated_geometry(
                    provenance, geometry_validation,
                    runtime_context=validation_runtime,
                )
                if geometry_validation.status is not AnalysisStatus.SUCCESS:
                    membership = {
                        "status": "INVALID", "code": geometry_validation.code,
                        "reason": geometry_validation.message,
                        "output_atom_indices": list(membership.get("output_atom_indices") or ()),
                    }
            if membership.get("status") != "VALID":
                reason = str(membership.get("code") or "SASA_SURFACE_UNAVAILABLE")
                membership_validation = {
                    "status": "INVALID", "code": reason,
                    "message": str(membership.get("reason") or reason),
                    **sasa_checks,
                }
                provenance["scientific_validation"] = _merge_sasa_validation_records(
                    provenance.get("scientific_validation") or membership_validation,
                    membership_validation,
                )
                record_outcome(
                    "sasa", target, "invalid", common_provenance=provenance,
                    reason=reason,
                    prevalidated_sasa_geometry=prevalidated_sasa_geometry,
                )
                return
            ok, error = run_optional(
                resolve_optional_command(
                    sasa_execution_command, inputs=[tpr, observable_xtc, index],
                    trajectory_role_override=trajectory_role,
                ),
                cwd=sasa_dir, inputs=[tpr, observable_xtc, index], outputs=[out],
                env=analysis_env, diagnostics=diagnostics,
            )
            warning_text = " ".join(
                value for value in (diagnostics.get("stdout", ""), diagnostics.get("stderr", ""))
                if value
            )
            vdW_warning = bool(re.search(
                r"van\s+der\s+waals|could\s+not\s+find.*radius|radius.*(?:guess|missing|unknown)|guessed.*radius",
                warning_text, flags=re.IGNORECASE,
            ))
            diagnostics_unavailable = diagnostics.get("diagnostics_available") == "false"
            if ok:
                produced.append(out)
                if vdW_warning:
                    warnings.append(
                        f"{label}: SASA_RESULT_SUSPECT; GROMACS reported missing or guessed Van der Waals radii"
                    )
                elif diagnostics_unavailable:
                    warnings.append(
                        f"{label}: SASA_COMMAND_DIAGNOSTICS_UNAVAILABLE; reused command lacks its original diagnostics"
                    )
                validation = {
                    "status": "SUSPECT" if vdW_warning or diagnostics_unavailable else "PASS",
                    "code": (
                        "SASA_RESULT_SUSPECT" if vdW_warning else
                        "SASA_COMMAND_DIAGNOSTICS_UNAVAILABLE" if diagnostics_unavailable else None
                    ),
                    "message": (
                        "GROMACS stderr contains a Van der Waals radius warning"
                        if vdW_warning else
                        "Original GROMACS command diagnostics are unavailable after legacy checkpoint reuse"
                        if diagnostics_unavailable else
                        "surface/output selections and SASA artifact are valid"
                    ),
                }
                provenance["scientific_validation"] = {**validation, **sasa_checks}
                record_outcome(
                    "sasa", target, "produced", output_paths=[out],
                    common_provenance=provenance,
                    prevalidated_sasa_geometry=prevalidated_sasa_geometry,
                )
            else:
                concise = _concise_error(error)
                warnings.append(f"{label}: {concise}")
                provenance["scientific_validation"] = {
                    "status": "INVALID", "code": "SASA_COMMAND_FAILED", "message": concise,
                }
                record_outcome(
                    "sasa", target, "failed", common_provenance=provenance,
                    reason=concise,
                    prevalidated_sasa_geometry=prevalidated_sasa_geometry,
                )

        run_sasa_output(
            label="complex", target="molecular_complex", output_group="Molecular_Complex",
            surface=surface_group, context="complex", object_role="complex",
        )
        run_sasa_output(
            label="receptor_in_complex", target="receptor_in_complex",
            output_group=receptor, surface=surface_group,
            context="complex", object_role="receptor",
        )
        for ligand_group in sasa_ligands:
            label = ligand_label(ligand_group)
            run_sasa_output(
                label=f"{label}_in_complex", target=f"{label}_in_complex",
                output_group=ligand_group, surface=surface_group,
                context="complex", object_role="ligand",
            )
            run_sasa_output(
                label=f"{label}_isolated", target=f"{label}_isolated",
                output_group=ligand_group, surface=ligand_group,
                context="isolated_ligand", object_role="ligand", isolated=True,
            )

    if options.get("secondary_structure", True):
        secondary = root / "secondary_structure"
        secondary.mkdir(parents=True, exist_ok=True)
        assignment, count = secondary / "secondary_structure.dat", secondary / "secondary_structure_count.xvg"
        dssp_available = bool(features.get("dssp_command", True))
        legacy_dssp_available = bool(features.get("do_dssp_command", False))
        if dssp_available:
            ok, error = run_optional(
                resolve_optional_command(
                    [gmx, "dssp", "-s", str(tpr), "-f", str(geometry_xtc), "-n", str(index),
                     "-sel", f'group "{receptor}"', "-hmode", "dssp", "-o", str(assignment), "-num", str(count)] + trajectory_time_args,
                    inputs=[tpr, geometry_xtc, index],
                ),
                cwd=secondary, inputs=[tpr, geometry_xtc, index], outputs=[assignment, count],
                env=analysis_env,
            )
        else:
            ok, error = False, "gmx dssp is unavailable in the detected GROMACS build"
        if ok:
            produced.extend([assignment, count])
            secondary_common = make_provenance(
                "secondary_structure",
                object_a=molecular_object(receptor, "receptor"),
                measure_selection=receptor,
                fit_group="Backbone",
                reference="Backbone-fitted preprocessed trajectory",
                metric="DSSP secondary-structure assignment",
                unit="categorical assignment / residue count",
                parameters={"implementation": "gmx dssp"},
            )
            record_outcome(
                "secondary_structure", receptor, "produced",
                output_paths=[assignment, count],
                details={
                    assignment: {
                        **secondary_common,
                        "metric": "per-frame per-residue DSSP assignment",
                        "unit": "categorical assignment",
                    },
                    count: {
                        **secondary_common,
                        "metric": "secondary-structure residue count by class",
                        "unit": "count",
                    },
                },
                common_provenance=secondary_common,
            )
        else:
            legacy_matrix = secondary / "secondary_structure.xpm"
            if legacy_dssp_available:
                ok_legacy, legacy_error = run_optional(
                    resolve_optional_command(
                        [gmx, "do_dssp", "-s", str(tpr), "-f", str(geometry_xtc), "-n", str(index),
                         "-o", str(legacy_matrix), "-sc", str(count)] + trajectory_time_args,
                        inputs=[tpr, geometry_xtc, index],
                    ),
                    cwd=secondary, inputs=[tpr, geometry_xtc, index], outputs=[legacy_matrix, count],
                    stdin=f"{groups[receptor]}\n",
                    env=analysis_env,
                )
            else:
                ok_legacy, legacy_error = (
                    False,
                    "gmx do_dssp is unavailable in the detected GROMACS build",
                )
            if ok_legacy:
                produced.extend([legacy_matrix, count])
                secondary_common = make_provenance(
                    "secondary_structure",
                    object_a=molecular_object(receptor, "receptor"),
                    measure_selection=receptor,
                    fit_group="Backbone",
                    reference="Backbone-fitted preprocessed trajectory",
                    metric="DSSP secondary-structure assignment",
                    unit="categorical assignment / residue count",
                    parameters={"implementation": "gmx do_dssp"},
                )
                record_outcome(
                    "secondary_structure", receptor, "produced",
                    output_paths=[legacy_matrix, count],
                    details={
                        legacy_matrix: {
                            **secondary_common,
                            "metric": "per-frame per-residue DSSP assignment",
                            "unit": "categorical assignment",
                        },
                        count: {
                            **secondary_common,
                            "metric": "secondary-structure residue count by class",
                            "unit": "count",
                        },
                    },
                    common_provenance=secondary_common,
                )
            else:
                concise = (
                    f"gmx dssp: {_concise_error(error)}; "
                    f"gmx do_dssp: {_concise_error(legacy_error)}"
                )
                warnings.append(f"secondary structure: {concise}")
                record_outcome(
                    "secondary_structure", receptor, "failed",
                    common_provenance=make_provenance(
                        "secondary_structure",
                        object_a=molecular_object(receptor, "receptor"),
                        measure_selection=receptor,
                        fit_group="Backbone",
                        reference="Backbone-fitted preprocessed trajectory",
                        metric="DSSP secondary-structure assignment",
                        unit="categorical assignment / residue count",
                    ),
                    reason=concise,
                )

    # Thermodynamic observables are read from EDR, not inferred from coordinates.
    # Standalone analyses may run without an EDR (e.g. TPR + XTC only); skip
    # cleanly in that case instead of failing on a missing input file.
    if edr is not None and Path(edr).is_file():
        thermodynamics = root / "thermodynamics"
        thermodynamics.mkdir(parents=True, exist_ok=True)
        energy_terms = (
            ("temperature", "Temperature", "K"),
            ("pressure", "Pressure", "bar"),
            ("density", "Density", "kg/m^3"),
            ("potential_energy", "Potential", "kJ/mol"),
            ("total_energy", "Total-Energy", "kJ/mol"),
            ("kinetic_energy", "Kinetic-En.", "kJ/mol"),
            ("volume", "Volume", "nm^3"),
            ("conserved_energy", "Conserved-En.", "kJ/mol"),
        )
        for label, term, unit in energy_terms:
            energy_out = thermodynamics / f"{label}.xvg"
            energy_command = [gmx, "energy", "-f", str(edr), "-o", str(energy_out)]
            energy_execution_command = [*energy_command, *energy_time_args]
            energy_diagnostics: dict[str, str] = {}
            thermodynamic_parameters = {
                "energy_term": term,
                "canonical_energy_term": canonical_energy_term_name(term),
                "expected_unit": unit,
                "statistics_method": "gmx energy selection from EDR",
                "actual_command": {
                    "argv": [str(item) for item in energy_execution_command],
                    "subcommand": "energy",
                },
                "time_series_statistics": TimeSeriesDescriptiveStatistics().to_dict(),
            }
            ok, error = run_optional(
                resolve_optional_command(energy_execution_command, inputs=[edr]),
                cwd=thermodynamics, inputs=[edr], outputs=[energy_out], stdin=f"{term}\n0\n",
                env=analysis_env, diagnostics=energy_diagnostics,
            )
            if ok:
                produced.append(energy_out)
                primary_statistics = parse_gmx_energy_statistics(
                    "\n".join((
                        energy_diagnostics.get("stdout", ""),
                        energy_diagnostics.get("stderr", ""),
                    )),
                    term=term,
                    unit=unit,
                )
                statistics_source = (
                    "gmx_energy_edr" if primary_statistics is not None
                    else "python_xvg_approximation"
                )
                thermodynamic_parameters.update({
                    "statistics_source": statistics_source,
                    "primary_statistics": primary_statistics or {},
                    "statistics_evidence_status": (
                        "parsed_gmx_energy_table"
                        if primary_statistics is not None else
                        "gmx_energy_table_not_found; XVG descriptive fallback only"
                    ),
                })
                thermodynamic_provenance = make_provenance(
                    "thermodynamics",
                    object_a={
                        "name": "complete simulated system",
                        "role": "system",
                        "group": "System",
                        "group_index": groups.get("System"),
                    },
                    measure_selection=f"EDR energy term {term}",
                    reference="observable recorded in the input EDR",
                    metric=label.replace("_", " "),
                    unit=(
                        str(primary_statistics.get("unit"))
                        if primary_statistics and primary_statistics.get("unit")
                        else unit
                    ),
                    parameters=thermodynamic_parameters,
                )
                thermodynamic_provenance.update({
                    "statistics_source": statistics_source,
                    "primary_statistics": primary_statistics or {},
                    "time_series_statistics": TimeSeriesDescriptiveStatistics().to_dict(),
                })
                record_outcome(
                    "thermodynamics", label, "produced",
                    output_paths=[energy_out],
                    common_provenance=thermodynamic_provenance,
                )
            else:
                concise = _concise_error(error)
                warnings.append(f"{label} extraction ({term}): {concise}")
                thermodynamic_provenance = make_provenance(
                    "thermodynamics",
                    object_a={
                        "name": "complete simulated system",
                        "role": "system",
                        "group": "System",
                        "group_index": groups.get("System"),
                    },
                    measure_selection=f"EDR energy term {term}",
                    reference="observable recorded in the input EDR",
                    metric=label.replace("_", " "),
                    unit=unit,
                    parameters={
                        **thermodynamic_parameters,
                        "statistics_source": "not_recorded",
                        "primary_statistics": {},
                    },
                )
                thermodynamic_provenance.update({
                    "statistics_source": "not_recorded",
                    "primary_statistics": {},
                    "time_series_statistics": TimeSeriesDescriptiveStatistics().to_dict(),
                })
                record_outcome(
                    "thermodynamics", label, "failed",
                    common_provenance=thermodynamic_provenance,
                    reason=concise,
                )
    else:
        warnings.append("thermodynamic energy extraction skipped: no EDR file provided")
        record_outcome(
            "thermodynamics", "energy-observables", "upstream-missing",
            common_provenance=make_provenance(
                "thermodynamics",
                object_a={
                    "name": "complete simulated system",
                    "role": "system",
                    "group": "System",
                    "group_index": groups.get("System"),
                },
                measure_selection="EDR energy terms",
                reference="input EDR",
                metric="temperature, pressure, density, energy, and volume observables",
                unit="mixed",
            ),
            reason="no EDR file was provided",
        )

    # Shared PCA/DCCM execution policy.  Both analyses must use the same
    # fitting, mass-weighting and PBC ownership rather than quietly creating
    # two different covariance definitions.
    pca_fit_flag: list[str] = []
    pca_mwa_flag: list[str] = []
    pca_mass_weighted = bool(options.get("pca_mass_weighting", False))
    pca_diagnostics: dict[str, Any] = {}
    if options.get("pca", True) or options.get("dccm", True):
        pca_fit_flag_raw = features.get("pca_fit_flag") or []
        pca_fit_flag = [str(item) for item in pca_fit_flag_raw] if isinstance(
            pca_fit_flag_raw, (list, tuple)
        ) else []
        if pca_fit_flag not in ([], ["-nofit"], ["-fit", "none"]):
            pca_fit_flag = []
        pca_mwa_flag = ["-mwa"] if pca_mass_weighted else []
        pca_pbc_flag = str(
            dict(features.get("pbc_disable_flags") or {}).get("covar") or ""
        ) or None
        pca_fit_owner = (
            "AutoGMX preprocessing"
            if pca_fit_flag
            else "gmx covar default fitting (capability did not expose an explicit no-fit flag)"
        )
        pca_pbc_owner = (
            "AutoGMX preprocessing plus explicit tool flag"
            if pca_pbc_flag
            else "AutoGMX preprocessing (capability did not expose a tool PBC-disable flag)"
        )
        pca_common_parameters = {
            "mass_weighted": pca_mass_weighted,
            "mwa_flag": "-mwa" if pca_mass_weighted else None,
            "covariance_fit_owner": pca_fit_owner,
            "covariance_fit_policy": (
                "AutoGMX preprocessing owns global alignment; gmx covar -nofit"
                if pca_fit_flag else
                "gmx covar default fitting"
            ),
            "tool_fit_flag": list(pca_fit_flag),
            "fit_semantics_explicit": bool(pca_fit_flag),
            "covariance_pbc_owner": pca_pbc_owner,
            "covariance_pbc_flag": pca_pbc_flag,
            "actual_command_policy": "recorded below in command_parameters",
            "sampling": dict(options.get("heavy_analysis_sampling") or {}),
        }
    if options.get("pca", True):
        # Scientific ownership: least-squares fit of each analysed frame onto the effective reference is performed by AutoGMX preprocessing, not twice.
        pca = root / "pca"
        pca.mkdir(parents=True, exist_ok=True)
        eigenval, eigenvec, pc12 = pca / "eigenval.xvg", pca / "eigenvec.trr", pca / "pc1_pc2.xvg"
        covar_command = [
            gmx, "covar", "-s", str(tpr), "-f", str(heavy_trajectory), "-n", str(index),
            "-o", str(eigenval), "-v", str(eigenvec), *pca_fit_flag, *pca_mwa_flag,
        ]
        if pca_pbc_flag and pca_pbc_flag not in covar_command:
            covar_command.append(pca_pbc_flag)
        covar_execution_command = [*covar_command, *trajectory_time_args]
        pca_common_parameters["actual_command"] = {
            "subcommand": "covar",
            "argv": [str(item) for item in covar_execution_command],
            "mass_weighted": bool("-mwa" in covar_execution_command),
            "fit_flag": list(pca_fit_flag),
            "pbc_flag": pca_pbc_flag,
            "fit_owner": pca_fit_owner,
            "pbc_owner": pca_common_parameters["covariance_pbc_owner"],
        }
        ok, error = run_optional(
            resolve_optional_command(
                covar_execution_command, inputs=[tpr, heavy_trajectory, index],
            ),
            cwd=pca, inputs=[tpr, heavy_trajectory, index], outputs=[eigenval, eigenvec],
            stdin=f"{groups['Backbone']}\n{groups['Backbone']}\n",
            env=analysis_env,
        )
        if ok:
            produced.extend([eigenval, eigenvec])
            pca_diagnostics = _pca_eigenvalue_diagnostics(eigenval)
            pca_common_parameters["diagnostics"] = pca_diagnostics
            pca_basis = make_provenance(
                "pca",
                object_a=molecular_object("Backbone", "receptor-backbone"),
                measure_selection="Backbone Cartesian coordinates",
                fit_group="Backbone",
                reference=(
                    "AutoGMX preprocessing owns the least-squares fit of each analysed frame "
                    "onto the effective reference; gmx covar receives the PBC-clean "
                    "heavy-analysis trajectory"
                    if pca_fit_flag else
                    "gmx covar default fitting owns covariance alignment; trajectory is PBC-clean"
                ),
                metric=(
                    "mass-weighted Cartesian covariance eigenbasis"
                    if pca_mass_weighted else "non-mass-weighted Cartesian covariance eigenbasis"
                ),
                unit="mixed; eigenvalues nm^2 and eigenvectors normalized",
                parameters={
                    **pca_common_parameters,
                    "command_parameters": covar_execution_command[2:],
                },
            )
            pca_basis["validation_kind"] = "pca"
            record_outcome(
                "pca", "covariance-basis", "produced",
                output_paths=[eigenval, eigenvec],
                details={
                    eigenval: {
                        **pca_basis,
                        "metric": "covariance eigenvalue spectrum",
                        "unit": "nm^2",
                    },
                    eigenvec: {
                        **pca_basis,
                        "metric": "covariance eigenvectors and average structure",
                        "unit": "normalized eigenvector coordinates",
                    },
                },
                common_provenance=pca_basis,
            )
            # anaeig projection fitting is a separate semantic from covar
            # covariance fitting.  Never pass a synthetic ``-nofit`` here.
            anaeig_fit_flag: list[str] = []
            anaeig_pbc_flag = str(
                dict(features.get("pbc_disable_flags") or {}).get("anaeig") or ""
            ) or None
            timed_projection = pca / "pc1_pc2_time.xvg"
            frame_projection = pca / "projection_frames.csv"
            anaeig_command = [
                gmx, "anaeig", "-s", str(analysis_reference), "-f", str(heavy_trajectory),
                "-n", str(index), "-v", str(eigenvec), "-first", "1", "-last", "2",
                "-2d", str(pc12), "-proj", str(timed_projection), *anaeig_fit_flag,
            ]
            if anaeig_pbc_flag and anaeig_pbc_flag not in anaeig_command:
                anaeig_command.append(anaeig_pbc_flag)
            anaeig_execution_command = [*anaeig_command, *trajectory_time_args]
            ok2, error2 = run_optional(
                resolve_optional_command(
                    anaeig_execution_command,
                    inputs=[analysis_reference, heavy_trajectory, index, eigenvec],
                ),
                cwd=pca, inputs=[analysis_reference, heavy_trajectory, index, eigenvec], outputs=[pc12, timed_projection],
                # GROMACS releases differ in whether anaeig requests one group
                # or both a fit and projection group.  Supplying the audited
                # Backbone index twice is safe when only one prompt is read and
                # prevents the "Cannot read from input" EOF seen in v0.5.17.
                stdin=(
                    f"{groups['Backbone']}\n"
                    f"{groups['Backbone']}\n"
                ),
                env=analysis_env,
            )
            projection_provenance = make_provenance(
                "pca",
                object_a=molecular_object("Backbone", "receptor-backbone"),
                object_b={
                    "name": "principal components 1 and 2",
                    "role": "covariance-basis",
                    "group": "PC1/PC2",
                    "group_index": None,
                },
                measure_selection="Backbone Cartesian coordinates",
                fit_group="Backbone",
                reference="gmx covar eigenvectors computed from the same trajectory window",
                metric="trajectory projection onto principal components 1 and 2",
                unit="nm",
                parameters={
                    "first_component": 1, "last_component": 2,
                    **pca_common_parameters,
                    "projection_fit_policy": "anaeig_default_projection_semantics",
                    "projection_fit_owner": "gmx anaeig",
                    "projection_fit_flag": list(anaeig_fit_flag),
                    "projection_pbc_flag": anaeig_pbc_flag,
                    "actual_command": {
                        "subcommand": "anaeig",
                        "argv": [str(item) for item in anaeig_execution_command],
                        "mass_weighted": bool("-mwa" in covar_execution_command),
                        "fit_flag": list(anaeig_fit_flag),
                        "pbc_flag": anaeig_pbc_flag,
                        "fit_owner": "gmx anaeig",
                        "pbc_owner": (
                            "AutoGMX preprocessing plus explicit tool flag"
                            if anaeig_pbc_flag else
                            "AutoGMX preprocessing (no anaeig PBC-disable flag detected)"
                        ),
                    },
                },
            )
            projection_provenance["validation_kind"] = "pca"
            if ok2:
                produced.append(pc12)
                from .fel_frames import write_timed_pca_projection

                projection_outputs = [pc12]
                try:
                    write_timed_pca_projection(pc12, timed_projection, frame_projection)
                except (OSError, ValueError) as exc:
                    warnings.append(f"PCA frame projection unavailable: {_concise_error(exc)}")
                else:
                    produced.append(frame_projection)
                    projection_outputs.append(frame_projection)
                split_overlap_evidence: dict[str, Any] | None = None
                sampling_record = options.get("heavy_analysis_sampling") or {}
                actual_sampling = (
                    sampling_record.get("actual_sampling")
                    if isinstance(sampling_record, Mapping) else None
                )
                timestamps = (
                    actual_sampling.get("actual_timestamps_ps")
                    if isinstance(actual_sampling, Mapping) else None
                )
                if not timestamps:
                    try:
                        from .trajectory import read_actual_sampling_evidence

                        actual_sampling = read_actual_sampling_evidence(
                            Path(heavy_trajectory),
                            expected_stride=int(
                                sampling_record.get("frame_stride", 1)
                            ) if isinstance(sampling_record, Mapping) else 1,
                        ).as_dict(include_timestamps=True)
                        timestamps = actual_sampling.get("actual_timestamps_ps")
                    except (ImportError, OSError, ValueError, TypeError):
                        timestamps = None
                time_windows = split_half_time_windows(timestamps or ())
                if (
                    time_windows.get("status") == "CALCULATED"
                    and int(time_windows.get("total_frame_count", 0)) >= 20
                ):
                    overlap_modes = max(
                        1, int(options.get("pca_overlap_modes", 10) or 10)
                    )
                    first_half = time_windows["first_half"]
                    second_half = time_windows["second_half"]
                    first_eigenval = pca / "split_first_eigenval.xvg"
                    first_eigenvec = pca / "split_first_eigenvec.trr"
                    second_eigenval = pca / "split_second_eigenval.xvg"
                    second_eigenvec = pca / "split_second_eigenvec.trr"
                    (pca / "split_first").mkdir(parents=True, exist_ok=True)
                    (pca / "split_second").mkdir(parents=True, exist_ok=True)
                    first_half_command = build_covariance_half_command(
                        gmx, tpr, heavy_trajectory, index,
                        first_eigenval, first_eigenvec,
                        start_ps=float(first_half["start_ps"]),
                        end_ps=float(first_half["end_ps"]),
                        last_mode=overlap_modes,
                        fit_flags=pca_fit_flag,
                        mass_weighting_flag=pca_mwa_flag,
                        pbc_flag=pca_pbc_flag,
                    )
                    second_half_command = build_covariance_half_command(
                        gmx, tpr, heavy_trajectory, index,
                        second_eigenval, second_eigenvec,
                        start_ps=float(second_half["start_ps"]),
                        end_ps=float(second_half["end_ps"]),
                        last_mode=overlap_modes,
                        fit_flags=pca_fit_flag,
                        mass_weighting_flag=pca_mwa_flag,
                        pbc_flag=pca_pbc_flag,
                    )
                    fit_reference_hash = hash_file_sha256(Path(tpr))
                    try:
                        from workflow.system_builder import read_index_atom_groups

                        backbone_atoms = read_index_atom_groups(Path(index))["Backbone"]
                    except (OSError, KeyError, TypeError, ValueError):
                        backbone_atoms = []
                    atom_mapping_hash = digest_json({
                        "index_group": "Backbone",
                        "atom_indices_1_based": list(backbone_atoms),
                    }) if backbone_atoms else ""
                    half_options_digest = covariance_options_digest(
                        fit_reference_hash=fit_reference_hash,
                        fit_group="Backbone",
                        measure_group="Backbone",
                        atom_mapping_hash=atom_mapping_hash,
                        mass_weighting=pca_mass_weighted,
                        pbc_policy=str(options.get("pbc_pipeline") or ""),
                        fit_flags=pca_fit_flag,
                        pbc_flag=pca_pbc_flag,
                    )
                    first_half_resolved = resolve_optional_command(
                        first_half_command, inputs=[tpr, heavy_trajectory, index],
                    )
                    second_half_resolved = resolve_optional_command(
                        second_half_command, inputs=[tpr, heavy_trajectory, index],
                    )
                    first_ok, first_error = run_optional(
                        first_half_resolved,
                        cwd=pca / "split_first",
                        inputs=[tpr, heavy_trajectory, index],
                        outputs=[first_eigenval, first_eigenvec],
                        stdin=f"{groups['Backbone']}\n{groups['Backbone']}\n",
                        env=analysis_env,
                    )
                    second_ok, second_error = run_optional(
                        second_half_resolved,
                        cwd=pca / "split_second",
                        inputs=[tpr, heavy_trajectory, index],
                        outputs=[second_eigenval, second_eigenvec],
                        stdin=f"{groups['Backbone']}\n{groups['Backbone']}\n",
                        env=analysis_env,
                    )
                    if first_ok and second_ok and atom_mapping_hash:
                        overlap_output = pca / "split_half_overlap.xvg"
                        overlap_command = build_anaeig_overlap_command(
                            gmx, tpr, index, first_eigenvec, second_eigenvec,
                            overlap_output,
                            first_mode=1,
                            last_mode=overlap_modes,
                        )
                        overlap_resolved = resolve_optional_command(
                            overlap_command,
                            inputs=[tpr, index, first_eigenvec, second_eigenvec],
                        )
                        overlap_ok, overlap_error = run_optional(
                            overlap_resolved,
                            cwd=pca,
                            inputs=[tpr, index, first_eigenvec, second_eigenvec],
                            outputs=[overlap_output],
                            stdin=f"{groups['Backbone']}\n",
                            env=analysis_env,
                        )
                        if overlap_ok:
                            native_overlap_result = parse_gmx_anaeig_overlap(
                                overlap_output,
                                expected_modes=overlap_modes,
                            )
                            overlap_result = gmx_eigenvector_subspace_overlap(
                                first_eigenvec,
                                second_eigenvec,
                                expected_modes=overlap_modes,
                            )
                            if (
                                overlap_result.get("status") == "CALCULATED"
                                and native_overlap_result.get("status") == "CALCULATED"
                            ):
                                native_difference = abs(
                                    float(overlap_result["value"])
                                    - float(native_overlap_result["value"])
                                )
                                if native_difference <= 0.00051:
                                    overlap_result = {
                                        **overlap_result,
                                        "native_gromacs_overlap_value": native_overlap_result["value"],
                                        "native_gromacs_rounding_difference": native_difference,
                                        "native_gromacs_crosscheck": "PASS_WITHIN_XVG_0.001_RESOLUTION",
                                    }
                                else:
                                    overlap_result = {
                                        "status": "OVERLAP_CROSSCHECK_FAILED",
                                        "reason": (
                                            "TRR SVD result differs from gmx anaeig -over "
                                            "beyond its documented three-decimal print resolution"
                                        ),
                                        "trr_svd_value": overlap_result.get("value"),
                                        "native_gromacs_value": native_overlap_result.get("value"),
                                        "difference": native_difference,
                                    }
                            elif overlap_result.get("status") == "CALCULATED":
                                overlap_result = {
                                    "status": "INSUFFICIENT_DATA",
                                    "reason": (
                                        "gmx anaeig -over native numeric cross-check was unavailable"
                                    ),
                                    "native_crosscheck": native_overlap_result,
                                }
                            if overlap_result.get("status") == "CALCULATED":
                                split_overlap_evidence = {
                                    "type": "EigenvectorSubspaceOverlapEvidence",
                                    "source": "gmx covar TRR eigenvectors + NumPy SVD",
                                    "value": overlap_result["value"],
                                    "overlap_formula": overlap_result["formula"],
                                    "overlap_method": overlap_result["method"],
                                    "mode_indices": overlap_result["mode_indices"],
                                    "canonical_correlations": overlap_result[
                                        "canonical_correlations"
                                    ],
                                    "native_gromacs_overlap_value": overlap_result[
                                        "native_gromacs_overlap_value"
                                    ],
                                    "native_gromacs_rounding_difference": overlap_result[
                                        "native_gromacs_rounding_difference"
                                    ],
                                    "native_gromacs_crosscheck": overlap_result[
                                        "native_gromacs_crosscheck"
                                    ],
                                    "native_crosscheck_resolution": (
                                        "gmx anaeig -over XVG emits overlap values to three decimal places"
                                    ),
                                    "xpm_color_quantization": False,
                                    "same_fitting_structure": True,
                                    "fit_reference_hash": fit_reference_hash,
                                    "fit_reference_path": str(tpr),
                                    "fit_group": "Backbone",
                                    "measure_group": "Backbone",
                                    "atom_mapping_hash": atom_mapping_hash,
                                    "atom_mapping_indices": list(backbone_atoms),
                                    "index_sha256": hash_file_sha256(Path(index)),
                                    "index_path": str(index),
                                    "effective_trajectory_sha256": hash_file_sha256(
                                        Path(heavy_trajectory)
                                    ),
                                    "first_eigenvector_sha256": hash_file_sha256(
                                        first_eigenvec
                                    ),
                                    "second_eigenvector_sha256": hash_file_sha256(
                                        second_eigenvec
                                    ),
                                    "effective_trajectory_path": str(heavy_trajectory),
                                    "mass_weighting": pca_mass_weighted,
                                    "number_of_modes": overlap_modes,
                                    "pbc_policy": str(options.get("pbc_pipeline") or ""),
                                    "covariance_options_digest": half_options_digest,
                                    "covariance_fit_flags": list(pca_fit_flag),
                                    "covariance_pbc_flag": pca_pbc_flag,
                                    "first_covariance_options_digest": half_options_digest,
                                    "second_covariance_options_digest": half_options_digest,
                                    "first_covariance_command": list(first_half_resolved.argv),
                                    "second_covariance_command": list(second_half_resolved.argv),
                                    "overlap_command": list(overlap_resolved.argv),
                                    "first_half_frames": int(first_half["frame_count"]),
                                    "second_half_frames": int(second_half["frame_count"]),
                                    "split_windows_ps": time_windows,
                                    "eigenvalue_output": str(first_eigenval),
                                    "eigenvalue2_output": str(second_eigenval),
                                    "eigenvector_output": str(first_eigenvec),
                                    "eigenvector2_output": str(second_eigenvec),
                                    "overlap_output": str(overlap_output),
                                    "actual_command": {
                                        **overlap_resolved.to_dict(),
                                    },
                                }
                        else:
                            warnings.append(
                                "PCA split-half eigenvector overlap unavailable: "
                                + _concise_error(overlap_error)
                            )
                    else:
                        warnings.append(
                            "PCA split-half covariance unavailable: "
                            f"first={_concise_error(first_error) if not first_ok else 'PASS'}; "
                            f"second={_concise_error(second_error) if not second_ok else 'PASS'}"
                        )
                else:
                    warnings.append(
                        "PCA split-half eigenvector overlap unavailable: valid actual "
                        "heavy-analysis timestamps with at least 20 frames are required"
                    )
                # The eigenvalue spectrum alone cannot establish convergence.
                # Enrich the same diagnostics object already referenced by
                # covariance provenance, so every PCA artifact receives the
                # realized projection/sampling assessment rather than a stale
                # pre-projection placeholder.
                heavy_sampling_record = options.get("heavy_analysis_sampling") or {}
                heavy_actual_sampling = (
                    heavy_sampling_record.get("actual_sampling")
                    if isinstance(heavy_sampling_record, Mapping) else None
                )
                heavy_projection_times = (
                    heavy_actual_sampling.get("actual_timestamps_ps")
                    if isinstance(heavy_actual_sampling, Mapping) else None
                )
                enriched_diagnostics = _pca_eigenvalue_diagnostics(
                    eigenval,
                    projection_path=pc12,
                    replica_projection_paths=tuple(
                        Path(item)
                        for item in (
                            options.get("replica_pca_projection_paths") or ()
                        )
                    ),
                    replica_eigenvectors=tuple(
                        options.get("replica_pca_eigenvectors") or ()
                    ),
                    split_half_eigenvector_subspace_overlap=split_overlap_evidence,
                    shared_pca_basis_id=options.get("shared_pca_basis_id"),
                    projection_timestamps_ps=heavy_projection_times,
                )
                pca_diagnostics.clear()
                pca_diagnostics.update(enriched_diagnostics)
                record_outcome(
                    "pca", "pc1-pc2-projection", "produced",
                    output_paths=projection_outputs,
                    common_provenance=projection_provenance,
                )
            else:
                concise = _concise_error(error2)
                warnings.append(f"PCA projection: {concise}")
                record_outcome(
                    "pca", "pc1-pc2-projection", "failed",
                    common_provenance=projection_provenance,
                    reason=concise,
                )
        else:
            concise = _concise_error(error)
            warnings.append(f"PCA covariance: {concise}")
            pca_basis = make_provenance(
                "pca",
                object_a=molecular_object("Backbone", "receptor-backbone"),
                measure_selection="Backbone Cartesian coordinates",
                fit_group="Backbone",
                reference=(
                    "AutoGMX preprocessing owns the least-squares fit of each analysed frame "
                    "onto the effective reference; gmx covar receives the PBC-clean "
                    "heavy-analysis trajectory"
                    if pca_fit_flag else
                    "gmx covar default fitting owns covariance alignment; trajectory is PBC-clean"
                ),
                metric=(
                    "mass-weighted Cartesian covariance eigenbasis"
                    if pca_mass_weighted else "non-mass-weighted Cartesian covariance eigenbasis"
                ),
                unit="mixed",
                parameters={
                    **pca_common_parameters,
                    "command_parameters": covar_command[2:],
                },
            )
            pca_basis["validation_kind"] = "pca"
            record_outcome(
                "pca", "covariance-basis", "failed",
                common_provenance=pca_basis,
                reason=concise,
            )
            record_outcome(
                "pca", "pc1-pc2-projection", "upstream-missing",
                common_provenance=make_provenance(
                    "pca",
                    object_a=molecular_object("Backbone", "receptor-backbone"),
                    object_b={
                        "name": "principal components 1 and 2",
                        "role": "covariance-basis",
                        "group": "PC1/PC2",
                        "group_index": None,
                    },
                    measure_selection="Backbone Cartesian coordinates",
                    fit_group="Backbone",
                    reference="gmx covar eigenvectors",
                    metric="trajectory projection onto principal components 1 and 2",
                    unit="nm",
                ),
                reason="PCA covariance eigenvectors were not produced",
            )
    if options.get("clustering", True):
        cluster = root / "clustering"
        cluster.mkdir(parents=True, exist_ok=True)
        out = cluster / "cluster_sizes.xvg"
        cluster_cutoff_nm = float(options.get("cluster_cutoff_nm", 0.2) or 0.2)
        if not math.isfinite(cluster_cutoff_nm) or cluster_cutoff_nm <= 0:
            raise ValueError("cluster_cutoff_nm must be finite and positive")
        cluster_pbc_flag = str(pbc_disable_flags.get("cluster") or "") or None
        cluster_command = [
            gmx, "cluster", "-s", str(tpr), "-f", str(heavy_trajectory), "-n", str(index),
            "-method", "gromos", "-cutoff", f"{cluster_cutoff_nm:g}", "-sz", str(out),
            "-cl", str(cluster / "representatives.pdb"), "-g", str(cluster / "cluster.log"),
        ]
        if cluster_pbc_flag and cluster_pbc_flag not in cluster_command:
            cluster_command.append(cluster_pbc_flag)
        cluster_execution_command = [*cluster_command, *trajectory_time_args]
        ok, error = run_optional(
            resolve_optional_command(
                cluster_execution_command, inputs=[tpr, heavy_trajectory, index],
            ),
            cwd=cluster, inputs=[tpr, heavy_trajectory, index], outputs=[out],
            stdin=f"{groups['Backbone']}\n{groups['Backbone']}\n",
            env=analysis_env,
        )
        clustering_provenance = make_provenance(
            "clustering",
            object_a=molecular_object("Backbone", "receptor-backbone"),
            measure_selection="Backbone",
            fit_group="Backbone",
            reference="Backbone-fitted preprocessed trajectory",
            metric="GROMOS RMSD clustering and cluster population",
            unit="frames",
            parameters={
                "method": "gromos",
                "rmsd_cutoff_nm": cluster_cutoff_nm,
                "cutoff_is_configurable_preset": True,
                "global_trajectory_alignment": (
                    "AutoGMX preprocessing: whole/nojump/center/rot+trans fit"
                    if not multimer_mode else
                    "AutoGMX preprocessing: whole/cluster/center/rot+trans fit"
                ),
                "pairwise_rmsd_fitting": "GROMOS internal pairwise RMSD metric semantics",
                "pbc_behavior": (
                    f"effective PBC-clean trajectory plus {cluster_pbc_flag}"
                    if cluster_pbc_flag else
                    "effective PBC-clean trajectory; no cluster-specific PBC toggle"
                ),
                "actual_frame_count": (
                    ((options.get("heavy_analysis_sampling") or {}).get("actual_sampling") or {}).get("frame_count")
                ),
                "actual_command": {
                    "subcommand": "cluster",
                    "argv": [str(item) for item in cluster_execution_command],
                    "method": "gromos",
                    "cutoff_nm": cluster_cutoff_nm,
                    "pairwise_rmsd_fitting": "GROMOS internal default",
                    "pbc_flag": cluster_pbc_flag,
                },
                "interpretation_policy": (
                    "cluster count/populations are algorithm- and cutoff-dependent "
                    "geometric groups, not automatically metastable states"
                ),
            },
        )
        if ok:
            produced.append(out)
            record_outcome(
                "clustering", "backbone-gromos", "produced",
                output_paths=[out],
                common_provenance=clustering_provenance,
            )
        else:
            concise = _concise_error(error)
            warnings.append(f"clustering: {concise}")
            record_outcome(
                "clustering", "backbone-gromos", "failed",
                common_provenance=clustering_provenance,
                reason=concise,
            )

    # Cα dynamic cross-correlation matrix (DCCM): the ASCII covariance is turned
    # into a normalized N x N correlation map by the post-processing step.
    matrices: dict[str, Any] = {}
    if options.get("dccm", True) and groups.get("C-alpha") is not None:
        dccm_dir = root / "dccm"
        dccm_dir.mkdir(parents=True, exist_ok=True)
        covar_ascii = dccm_dir / "calpha_covariance.dat"
        dccm_command = [
            gmx, "covar", "-s", str(tpr), "-f", str(heavy_trajectory), "-n", str(index),
            "-ascii", str(covar_ascii), "-o", str(dccm_dir / "eigenval.xvg"),
            "-v", str(dccm_dir / "eigenvec.trr"), *pca_fit_flag, *pca_mwa_flag,
        ]
        if pca_pbc_flag and pca_pbc_flag not in dccm_command:
            dccm_command.append(pca_pbc_flag)
        dccm_execution_command = [*dccm_command, *trajectory_time_args]
        ok, error = run_optional(
            resolve_optional_command(
                dccm_execution_command, inputs=[tpr, heavy_trajectory, index],
            ),
            cwd=dccm_dir, inputs=[tpr, heavy_trajectory, index], outputs=[covar_ascii],
            stdin=f"{groups['C-alpha']}\n{groups['C-alpha']}\n",
            env=analysis_env,
        )
        dccm_provenance = make_provenance(
            "dccm",
            object_a=molecular_object("C-alpha", "receptor-c-alpha"),
            object_b=molecular_object("C-alpha", "receptor-c-alpha"),
            measure_selection="all C-alpha atom pairs",
            fit_group="C-alpha",
            reference="AutoGMX-preprocessed C-alpha trajectory; covariance fitting ownership is recorded below",
            metric=(
                "mass-weighted Cartesian covariance used to derive dynamic cross-correlation"
                if pca_mass_weighted else
                "non-mass-weighted Cartesian covariance used to derive dynamic cross-correlation"
            ),
            unit="nm^2",
            parameters={
                **pca_common_parameters,
                "selection": "C-alpha",
                "actual_command": {
                    "subcommand": "covar",
                    "argv": [str(item) for item in dccm_execution_command],
                    "mass_weighted": bool("-mwa" in pca_mwa_flag),
                    "fit_flag": list(pca_fit_flag),
                    "pbc_flag": pca_pbc_flag,
                    "fit_owner": pca_fit_owner,
                    "pbc_owner": pca_common_parameters["covariance_pbc_owner"],
                },
            },
        )
        dccm_provenance["validation_kind"] = "pca"
        if ok:
            produced.append(covar_ascii)
            matrices["dccm_covariance"] = str(covar_ascii)
            record_outcome(
                "dccm", "calpha-pair-matrix", "produced",
                output_paths=[covar_ascii],
                common_provenance=dccm_provenance,
            )
        else:
            concise = _concise_error(error)
            warnings.append(f"DCCM covariance (gmx covar): {concise}")
            record_outcome(
                "dccm", "calpha-pair-matrix", "failed",
                common_provenance=dccm_provenance,
                reason=concise,
            )
    elif options.get("dccm", True):
        record_outcome(
            "dccm", "calpha-pair-matrix", "not-applicable",
            common_provenance=make_provenance(
                "dccm",
                object_a=molecular_object(receptor, "receptor"),
                measure_selection="C-alpha",
                fit_group="C-alpha",
                reference="mean C-alpha coordinates in the selected trajectory window",
                metric="dynamic cross-correlation matrix",
                unit="dimensionless correlation",
            ),
            reason="the analysis index contains no C-alpha group",
        )

    # Residue mean smallest-distance / contact matrix (RDCM) via gmx mdmat.
    if options.get("residue_contact_matrix", True):
        contacts_dir = root / "contacts"
        contacts_dir.mkdir(parents=True, exist_ok=True)
        mdmat_xpm = contacts_dir / "residue_mean_smallest_distance.xpm"
        ok, error = run_optional(
            resolve_optional_command(
                [gmx, "mdmat", "-s", str(geometry_reference), "-f", str(geometry_xtc), "-n", str(index),
                 "-mean", str(mdmat_xpm), "-t", "1.5"] + trajectory_time_args,
                inputs=[geometry_reference, geometry_xtc, index],
            ),
            cwd=contacts_dir, inputs=[geometry_reference, geometry_xtc, index], outputs=[mdmat_xpm],
            stdin=f"{groups[receptor]}\n",
            env=analysis_env,
        )
        residue_matrix_provenance = make_provenance(
            "residue_contact_matrix",
            object_a=molecular_object(receptor, "receptor-residues"),
            object_b=molecular_object(receptor, "receptor-residues"),
            measure_selection=f"all residue pairs within {receptor}",
            fit_group="Backbone",
            reference="Backbone-fitted preprocessed trajectory",
            metric="time-averaged smallest atom-pair distance for each residue pair",
            unit="nm",
            parameters={"matrix_threshold_nm": 1.5},
        )
        if ok:
            produced.append(mdmat_xpm)
            matrices["residue_distance_xpm"] = str(mdmat_xpm)
            record_outcome(
                "residue_contact_matrix", f"{receptor}-residue-pairs",
                "produced",
                output_paths=[mdmat_xpm],
                common_provenance=residue_matrix_provenance,
            )
        else:
            concise = _concise_error(error)
            warnings.append(f"residue distance matrix (gmx mdmat): {concise}")
            record_outcome(
                "residue_contact_matrix", f"{receptor}-residue-pairs",
                "failed",
                common_provenance=residue_matrix_provenance,
                reason=concise,
            )

    sasa_statuses: dict[str, Any] = {}
    complex_sasa = [item for item in analysis_outcomes if item.get("observable_type") == "complex_context_sasa"]
    isolated_sasa = [item for item in analysis_outcomes if item.get("observable_type") == "isolated_ligand_sasa"]
    if complex_sasa:
        sasa_statuses["ComplexContextSASAStatus"] = _aggregate_sasa_trust(complex_sasa)
    if isolated_sasa:
        sasa_statuses["IsolatedLigandSASAStatus"] = _aggregate_sasa_trust(isolated_sasa)
        sasa_statuses["isolated_ligands"] = {
            str(item.get("target")): _aggregate_sasa_trust([item])
            for item in isolated_sasa
        }
    return {
        "produced": [str(path) for path in produced],
        "warnings": warnings,
        "matrices": matrices,
        "analysis_cpu_threads": analysis_threads,
        "distance_execution_mode": distance_mode,
        "contact_execution_mode": contact_mode,
        "batch_fallback_reasons": fallback_reasons,
        "gromacs_analysis_features": features,
        "analysis_outcomes": analysis_outcomes,
        "provenance": provenance,
        "sasa_observable_statuses": sasa_statuses,
        "pca_diagnostics": pca_diagnostics,
        "rmsd_reuse_counters": rmsd_reuse_counters if options.get("rmsd", True) else {},
        "component_whole_counters": component_whole_counters if options.get("sasa", True) else {},
    }
