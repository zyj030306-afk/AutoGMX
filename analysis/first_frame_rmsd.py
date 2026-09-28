"""Explicit first-effective-frame RMSD with topology masses and distinct fit/measure groups."""
from __future__ import annotations

import os
import tempfile
import hashlib
import json
import math
from dataclasses import asdict, dataclass
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Mapping
import numpy as np

from workflow.errors import ValidationError
from workflow.system_builder import read_index_atom_groups


@dataclass(frozen=True)
class RMSDZeroToleranceEvidence:
    """Versioned calibration evidence for one RMSD tolerance class."""

    type: str
    calibration_method: str
    calibration_fixture: str
    trajectory_format: str
    coordinate_precision: str
    tool: str
    tool_version: str | None
    threshold_nm: float
    independent_of_observed_baseline: bool
    model_parameters: dict[str, Any]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def internal_same_frame_zero_tolerance_nm(
    coordinate_scale_angstrom: float,
    fit_atom_count: int,
    measurement_atom_count: int,
) -> float:
    """Return a float64 forward-error bound without inspecting an RMSD value.

    The safety factor is a numerical model allowance validated on the synthetic
    same-frame matrix in ``tests/test_analysis_v8_rmsd.py``. It is not a
    physical tolerance and is not calibrated from the trajectory being tested.
    """

    scale = float(coordinate_scale_angstrom)
    fit_count = int(fit_atom_count)
    measure_count = int(measurement_atom_count)
    if not np.isfinite(scale) or scale <= 0 or fit_count < 1 or measure_count < 1:
        raise ValueError("RMSD error-bound inputs must be finite and positive")
    operation_count = fit_count + measure_count
    epsilon = float(np.finfo(np.float64).eps)
    safety_factor = 16.0
    coordinate_to_nm = 0.1
    return float(
        safety_factor * epsilon * scale * operation_count * coordinate_to_nm
    )


def internal_same_frame_zero_tolerance_evidence(
    *,
    coordinate_scale_angstrom: float,
    fit_atom_count: int,
    measurement_atom_count: int,
    trajectory_format: str,
    coordinate_precision: str,
    tool_version: str | None,
) -> RMSDZeroToleranceEvidence:
    """Construct reproducible evidence for the internal same-frame bound."""

    threshold = internal_same_frame_zero_tolerance_nm(
        coordinate_scale_angstrom,
        fit_atom_count,
        measurement_atom_count,
    )
    return RMSDZeroToleranceEvidence(
        type="InternalSameFrameZeroTolerance",
        calibration_method="float64_forward_error_bound_v1",
        calibration_fixture=(
            "tests/test_analysis_v8_rmsd.py:same-frame synthetic matrix"
        ),
        trajectory_format=str(trajectory_format).upper(),
        coordinate_precision=str(coordinate_precision),
        tool="AutoGMX NumPy mass-weighted Kabsch",
        tool_version=tool_version,
        threshold_nm=threshold,
        independent_of_observed_baseline=True,
        model_parameters={
            "float64_epsilon": float(np.finfo(np.float64).eps),
            "coordinate_scale_angstrom": float(coordinate_scale_angstrom),
            "fit_atom_count": int(fit_atom_count),
            "measurement_atom_count": int(measurement_atom_count),
            "operation_count": int(fit_atom_count) + int(measurement_atom_count),
            "safety_factor": 16,
            "coordinate_to_nm": 0.1,
        },
    )


def _sha256_file(path: Path) -> str:
    from workflow.file_identity import exact_sha256

    return exact_sha256(Path(path))


def gromacs_equivalence_evidence_from_calibration(
    calibration_path: Path,
    *,
    candidate_tpr: Path,
    candidate_trajectory: Path,
    gromacs_version: str,
) -> RMSDZeroToleranceEvidence:
    """Load a separately validated real-tool calibration for a candidate run."""

    try:
        data = json.loads(Path(calibration_path).read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Invalid GROMACS RMSD calibration file: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ValidationError("GROMACS RMSD calibration must be a JSON object")
    fixture = data.get("calibration_fixture")
    if not isinstance(fixture, Mapping):
        raise ValidationError("GROMACS RMSD calibration fixture identity is missing")
    fixture_id = str(fixture.get("id") or "").strip()
    tpr_hash = str(fixture.get("tpr_sha256") or "").lower()
    trajectory_hash = str(fixture.get("trajectory_sha256") or "").lower()
    if (
        not fixture_id
        or len(tpr_hash) != 64
        or len(trajectory_hash) != 64
        or tpr_hash == _sha256_file(candidate_tpr)
        or trajectory_hash == _sha256_file(candidate_trajectory)
    ):
        raise ValidationError(
            "GROMACS RMSD tolerance calibration is not bound to an independent fixture"
        )
    try:
        threshold = float(data.get("threshold_nm"))
        observed_max = float(fixture.get("max_abs_difference_nm"))
        frame_count = int(fixture.get("frame_count"))
        max_time_error = float(fixture.get("max_timestamp_difference_ps"))
    except (TypeError, ValueError) as exc:
        raise ValidationError("GROMACS RMSD calibration measurements are invalid") from exc
    version = str(data.get("tool_version") or "").strip()
    candidate_format = Path(candidate_trajectory).suffix.lstrip(".").upper()
    if (
        data.get("type") != "GromacsEquivalenceTolerance"
        or data.get("calibration_method") != "independent_real_tool_fixture_v1"
        or data.get("tool") != "gmx rms"
        or data.get("independent_of_observed_baseline") is not True
        or data.get("calibration_pass") is not True
        or version != str(gromacs_version).strip()
        or str(data.get("trajectory_format") or "").upper() != candidate_format
        or not str(data.get("coordinate_precision") or "").strip()
        or not math.isfinite(threshold) or threshold <= 0
        or not math.isfinite(observed_max) or observed_max < 0
        or threshold < observed_max
        or frame_count < 1
        or not math.isfinite(max_time_error) or max_time_error < 0
    ):
        raise ValidationError(
            "GROMACS RMSD calibration fields are incomplete or incompatible"
        )
    return RMSDZeroToleranceEvidence(
        type="GromacsEquivalenceTolerance",
        calibration_method="independent_real_tool_fixture_v1",
        calibration_fixture=fixture_id,
        trajectory_format=candidate_format,
        coordinate_precision=str(data["coordinate_precision"]),
        tool="gmx rms",
        tool_version=version,
        threshold_nm=threshold,
        independent_of_observed_baseline=True,
        model_parameters={
            "calibration_tpr_sha256": tpr_hash,
            "calibration_trajectory_sha256": trajectory_hash,
            "calibration_max_abs_difference_nm": observed_max,
            "calibration_frame_count": frame_count,
            "calibration_max_timestamp_difference_ps": max_time_error,
            "calibration_pass": True,
        },
    )


def compare_rmsd_series(
    autogmx_series: Any,
    gromacs_series: Any,
    *,
    internal_zero_tolerance_nm: float,
    gromacs_equivalence_tolerance_nm: float,
    timestamp_tolerance_ps: float = 1e-6,
) -> dict[str, Any]:
    """Compare complete RMSD `(time_ps, value_nm)` series and retain evidence."""

    auto = np.asarray(autogmx_series, dtype=float)
    gmx = np.asarray(gromacs_series, dtype=float)
    if auto.ndim != 2 or gmx.ndim != 2 or auto.shape[1] < 2 or gmx.shape[1] < 2:
        raise ValueError("RMSD series must be two-column time/value arrays")
    if not math.isfinite(gromacs_equivalence_tolerance_nm) or gromacs_equivalence_tolerance_nm < 0:
        raise ValueError("GROMACS equivalence tolerance must be finite and non-negative")
    frame_count_equal = auto.shape[0] == gmx.shape[0]
    timestamps_equal = bool(
        frame_count_equal
        and np.all(np.isfinite(auto[:, 0]))
        and np.all(np.isfinite(gmx[:, 0]))
        and np.allclose(
            auto[:, 0], gmx[:, 0], rtol=0.0,
            atol=float(timestamp_tolerance_ps),
        )
    )
    if frame_count_equal and np.all(np.isfinite(auto[:, 1])) and np.all(np.isfinite(gmx[:, 1])):
        differences = np.abs(auto[:, 1] - gmx[:, 1])
        maximum_difference = float(np.max(differences)) if differences.size else 0.0
        mean_difference = float(np.mean(differences)) if differences.size else 0.0
    else:
        maximum_difference = None
        mean_difference = None
    series_within_tolerance = (
        maximum_difference is not None
        and maximum_difference <= float(gromacs_equivalence_tolerance_nm)
    )
    return {
        "AUTO_GMX_FIRST_RMSD": (
            float(auto[0, 1]) if auto.shape[0] else None
        ),
        "GMX_FIRST_RMSD": float(gmx[0, 1]) if gmx.shape[0] else None,
        "INTERNAL_ZERO_TOLERANCE": float(internal_zero_tolerance_nm),
        "GMX_EQUIVALENCE_TOLERANCE": float(gromacs_equivalence_tolerance_nm),
        "FRAME_COUNT_EQUAL": frame_count_equal,
        "TIMESTAMPS_EQUAL": timestamps_equal,
        "MAX_SERIES_DIFFERENCE": maximum_difference,
        "MEAN_SERIES_DIFFERENCE": mean_difference,
        "FULL_SERIES_EQUIVALENCE": bool(
            frame_count_equal and timestamps_equal and series_within_tolerance
        ),
    }
def mass_weighted_rmsd(mobile, reference, masses, fit_indices, measure_indices):
    """Weighted rigid fit on fit_indices, then measure without another fit.

    Inputs share one coordinate unit; the result uses that same unit.
    """
    mobile, reference, masses = (np.asarray(v, dtype=float) for v in (mobile, reference, masses))
    if mobile.shape != reference.shape or mobile.ndim != 2 or mobile.shape[1] != 3 or masses.shape != (len(mobile),):
        raise ValidationError("RMSD_REFERENCE_IDENTITY_MISMATCH: coordinate/mass shape mismatch")
    if not all(np.isfinite(v).all() for v in (mobile, reference, masses)) or (masses < 0).any():
        raise ValidationError("RMSD input contains invalid coordinates or masses")
    def indices(values):
        result = np.asarray(values)
        if result.ndim != 1 or result.size == 0 or result.dtype.kind not in "iu":
            raise ValidationError("RMSD selection must contain integer atom indices")
        if (result < 0).any() or (result >= len(mobile)).any() or len(set(result)) != len(result):
            raise ValidationError("RMSD atom selection is out of range or repeated")
        if masses[result].sum() <= 0:
            raise ValidationError("RMSD selection has no positive total mass")
        return result
    fit, measure = indices(fit_indices), indices(measure_indices)
    w = masses[fit] / masses[fit].sum()
    mobile_center = np.sum(mobile[fit] * w[:, None], axis=0)
    reference_center = np.sum(reference[fit] * w[:, None], axis=0)
    a, b = mobile[fit] - mobile_center, reference[fit] - reference_center
    if np.linalg.matrix_rank(a * np.sqrt(w[:, None])) < 2 or np.linalg.matrix_rank(b * np.sqrt(w[:, None])) < 2:
        raise ValidationError("RMSD fitting group has insufficient geometric rank")
    left, _, right = np.linalg.svd((a * w[:, None]).T @ b)
    correction = np.eye(3)
    correction[2, 2] = 1 if np.linalg.det(left @ right) >= 0 else -1
    rotation = left @ correction @ right
    displacement = (mobile[measure] - mobile_center) @ rotation + reference_center - reference[measure]
    return float(np.sqrt(np.average(np.sum(displacement ** 2, axis=1), weights=masses[measure])))


def write_first_frame_rmsd(tpr, trajectory, index, output, fit_group, measure_group, *, runner=None):
    """Use one reader for reference index zero and every measured frame; never time-filter here."""
    import MDAnalysis as mda

    if Path(tpr).suffix.lower() != ".tpr":
        raise ValidationError("First-frame mass RMSD requires a TPR mass source")
    groups = read_index_atom_groups(Path(index))
    try:
        fit = [i - 1 for i in groups[fit_group]]
        measure = [i - 1 for i in groups[measure_group]]
    except KeyError as exc:
        raise ValidationError("RMSD fit/measure group is missing") from exc
    universe = mda.Universe(str(tpr), str(trajectory))
    output = Path(output)
    temporary = None
    try:
        masses = np.asarray(universe.atoms.masses, dtype=float)
        if len(universe.trajectory) == 0:
            raise ValidationError("RMSD_REFERENCE_GENERATION_FAILED: empty effective trajectory")
        first = universe.trajectory[0]
        reference = first.positions.copy()
        first_time = float(first.time)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write('@ xaxis label "Time (ps)"\n@ yaxis label "RMSD (nm)"\n')
            baseline = None
            for frame in universe.trajectory:
                if runner is not None:
                    runner.raise_if_cancelled()
                value = mass_weighted_rmsd(frame.positions, reference, masses, fit, measure) / 10.0
                if not np.isfinite(float(frame.time)):
                    raise ValidationError("Invalid effective trajectory time")
                if baseline is None:
                    baseline = value
                handle.write(f"{float(frame.time):.12g} {value:.12g}\n")
        os.replace(temporary, output)
        coordinate_scale = float(np.max(np.abs(np.asarray(reference, dtype=float))))
        tolerance_evidence = internal_same_frame_zero_tolerance_evidence(
            coordinate_scale_angstrom=coordinate_scale,
            fit_atom_count=len(fit),
            measurement_atom_count=len(measure),
            trajectory_format=Path(trajectory).suffix.lstrip("."),
            coordinate_precision=str(np.asarray(reference).dtype),
            tool_version=np.__version__,
        )
        return dict(reference_mode="first_analyzed_frame", reference_scope="dataset_local",
                    actual_first_frame_time_ps=first_time, weighting="mass",
                    mass_source=str(tpr), calculation_engine="numpy-weighted-kabsch/MDAnalysis",
                    fit_group=fit_group, measurement_group=measure_group,
                    fit_atom_count=len(fit), measurement_atom_count=len(measure),
                    atom_count=len(universe.atoms), first_frame_index=0,
                    effective_trajectory=str(Path(trajectory)),
                    first_frame_rmsd_nm=baseline,
                    internal_same_frame_zero_tolerance_nm=tolerance_evidence.threshold_nm,
                    gromacs_equivalence_tolerance_nm=None,
                    rmsd_zero_tolerance_evidence=tolerance_evidence.to_dict(),
                    gromacs_equivalence_verified=False)
    finally:
        universe.trajectory.close()


def write_first_frame_rmsd_batch(
    tpr: Path,
    trajectory: Path,
    index: Path,
    requests: list[tuple[Path, str, str]],
    *,
    runner=None,
    telemetry: dict[str, int] | None = None,
) -> dict[Path, dict[str, Any]]:
    """Write compatible first-frame RMSD series in one trajectory traversal.

    Only requests passed for the same effective trajectory and TPR share this
    reader.  A transform is reused only when its fit membership is identical;
    C-alpha self-fit and Backbone fit therefore stay separate.
    """
    import MDAnalysis as mda

    if Path(tpr).suffix.lower() != ".tpr":
        raise ValidationError("First-frame mass RMSD requires a TPR mass source")
    if not requests:
        return {}
    groups = read_index_atom_groups(Path(index))
    universe = mda.Universe(str(tpr), str(trajectory))
    temporary_paths: list[Path] = []
    try:
        masses = np.asarray(universe.atoms.masses, dtype=float)
        trajectory_reader = universe.trajectory
        if len(trajectory_reader) == 0:
            raise ValidationError("RMSD_REFERENCE_GENERATION_FAILED: empty effective trajectory")
        first = trajectory_reader[0]
        reference = first.positions.copy()
        first_time = float(first.time)
        if masses.shape != (len(reference),) or not np.isfinite(masses).all() or (masses < 0).any():
            raise ValidationError("RMSD input contains invalid coordinates or masses")
        prepared: list[tuple[Path, str, str, np.ndarray, np.ndarray]] = []
        for output, fit_group, measure_group in requests:
            try:
                fit = np.asarray([item - 1 for item in groups[fit_group]], dtype=np.int64)
                measure = np.asarray([item - 1 for item in groups[measure_group]], dtype=np.int64)
            except KeyError as exc:
                raise ValidationError("RMSD fit/measure group is missing") from exc
            for selection in (fit, measure):
                if (
                    selection.size == 0 or (selection < 0).any()
                    or (selection >= len(reference)).any()
                    or len(set(selection.tolist())) != selection.size
                    or masses[selection].sum() <= 0
                ):
                    raise ValidationError("RMSD selection is out of range, repeated, or has no positive mass")
            prepared.append((Path(output), fit_group, measure_group, fit, measure))
        baselines: dict[Path, float] = {}
        handles: dict[Path, Any] = {}
        with ExitStack() as stack:
            for output, _fit_group, _measure_group, _fit, _measure in prepared:
                output.parent.mkdir(parents=True, exist_ok=True)
                handle = stack.enter_context(tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=output.parent, delete=False,
                ))
                temporary = Path(handle.name)
                temporary_paths.append(temporary)
                handles[output] = handle
                handle.write('@ xaxis label "Time (ps)"\n@ yaxis label "RMSD (nm)"\n')
            for frame in trajectory_reader:
                if runner is not None:
                    runner.raise_if_cancelled()
                mobile = np.asarray(frame.positions, dtype=float)
                if (
                    mobile.shape != reference.shape
                    or not np.isfinite(mobile).all()
                    or not np.isfinite(float(frame.time))
                ):
                    raise ValidationError("Invalid effective trajectory coordinates or time")
                transforms: dict[tuple[int, ...], tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
                for output, _fit_group, _measure_group, fit, measure in prepared:
                    fit_key = tuple(int(item) for item in fit)
                    transform = transforms.get(fit_key)
                    if transform is None:
                        weights = masses[fit] / masses[fit].sum()
                        mobile_center = np.sum(mobile[fit] * weights[:, None], axis=0)
                        reference_center = np.sum(reference[fit] * weights[:, None], axis=0)
                        a, b = mobile[fit] - mobile_center, reference[fit] - reference_center
                        if (
                            np.linalg.matrix_rank(a * np.sqrt(weights[:, None])) < 2
                            or np.linalg.matrix_rank(b * np.sqrt(weights[:, None])) < 2
                        ):
                            raise ValidationError("RMSD fitting group has insufficient geometric rank")
                        left, _, right = np.linalg.svd((a * weights[:, None]).T @ b)
                        correction = np.eye(3)
                        correction[2, 2] = 1 if np.linalg.det(left @ right) >= 0 else -1
                        rotation = left @ correction @ right
                        transform = (mobile_center, reference_center, rotation)
                        transforms[fit_key] = transform
                    mobile_center, reference_center, rotation = transform
                    displacement = (
                        (mobile[measure] - mobile_center) @ rotation
                        + reference_center - reference[measure]
                    )
                    value = float(np.sqrt(np.average(
                        np.sum(displacement ** 2, axis=1), weights=masses[measure],
                    ))) / 10.0
                    baselines.setdefault(output, value)
                    handles[output].write(f"{float(frame.time):.12g} {value:.12g}\n")
                if telemetry is not None:
                    telemetry["rmsd_shared_fit_transform_count"] = (
                        telemetry.get("rmsd_shared_fit_transform_count", 0)
                        + len(prepared) - len(transforms)
                    )
        result: dict[Path, dict[str, Any]] = {}
        coordinate_scale = float(np.max(np.abs(np.asarray(reference, dtype=float))))
        for (output, fit_group, measure_group, fit, measure), temporary in zip(
            prepared, temporary_paths, strict=True,
        ):
            os.replace(temporary, output)
            tolerance = internal_same_frame_zero_tolerance_evidence(
                coordinate_scale_angstrom=coordinate_scale,
                fit_atom_count=len(fit), measurement_atom_count=len(measure),
                trajectory_format=Path(trajectory).suffix.lstrip("."),
                coordinate_precision=str(np.asarray(reference).dtype),
                tool_version=np.__version__,
            )
            result[output] = dict(
                reference_mode="first_analyzed_frame", reference_scope="dataset_local",
                actual_first_frame_time_ps=first_time, weighting="mass",
                mass_source=str(tpr), calculation_engine="numpy-weighted-kabsch/MDAnalysis",
                fit_group=fit_group, measurement_group=measure_group,
                fit_atom_count=len(fit), measurement_atom_count=len(measure),
                atom_count=len(universe.atoms), first_frame_index=0,
                effective_trajectory=str(Path(trajectory)),
                first_frame_rmsd_nm=baselines[output],
                internal_same_frame_zero_tolerance_nm=tolerance.threshold_nm,
                gromacs_equivalence_tolerance_nm=None,
                rmsd_zero_tolerance_evidence=tolerance.to_dict(),
                gromacs_equivalence_verified=False,
            )
        if telemetry is not None:
            telemetry["rmsd_requested_series"] = telemetry.get("rmsd_requested_series", 0) + len(prepared)
            telemetry["rmsd_trajectory_passes"] = telemetry.get("rmsd_trajectory_passes", 0) + 1
        return result
    finally:
        universe.trajectory.close()
        for temporary in temporary_paths:
            temporary.unlink(missing_ok=True)
