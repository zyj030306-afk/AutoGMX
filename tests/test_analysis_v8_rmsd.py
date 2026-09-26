from __future__ import annotations

import math
import hashlib
import json

import numpy as np
import pytest

from analysis.first_frame_rmsd import (
    compare_rmsd_series,
    gromacs_equivalence_evidence_from_calibration,
    internal_same_frame_zero_tolerance_evidence,
    internal_same_frame_zero_tolerance_nm,
    mass_weighted_rmsd,
)
from workflow.errors import ValidationError
from analysis.scientific_validation import validate_scientific_evidence


def _evidence(baseline_nm: float = 0.0) -> dict[str, object]:
    del baseline_nm  # The calibration API must have no observed-baseline input.
    return internal_same_frame_zero_tolerance_evidence(
        coordinate_scale_angstrom=100.0,
        fit_atom_count=120,
        measurement_atom_count=300,
        trajectory_format="XTC",
        coordinate_precision="float32",
        tool_version="NumPy synthetic fixture",
    ).to_dict()


def _validate(baseline_nm: float, evidence: dict[str, object]):
    return validate_scientific_evidence(
        "rmsd",
        {
            "reference_mode": "first_analyzed_frame",
            "first_frame_rmsd_nm": baseline_nm,
            "internal_same_frame_zero_tolerance_nm": evidence["threshold_nm"],
            "rmsd_zero_tolerance_evidence": evidence,
        },
    )


@pytest.mark.parametrize("baseline_nm", [0.10, 0.05])
def test_large_baseline_fails_even_if_old_code_would_scale_tolerance_from_it(
    baseline_nm: float,
) -> None:
    result = _validate(baseline_nm, _evidence(baseline_nm))

    assert result.code == "RMSD_REFERENCE_BASELINE_INVALID"
    assert result.status.value in {"SUSPECT", "INVALID"}
    assert not result.allows_scientific_interpretation


def test_internal_tolerance_is_a_bound_independent_of_the_observed_baseline() -> None:
    first = _evidence(0.0)
    second = _evidence(0.10)

    assert first["threshold_nm"] == second["threshold_nm"]
    assert first["independent_of_observed_baseline"] is True
    assert first["type"] == "InternalSameFrameZeroTolerance"


def test_same_frame_value_within_independently_calculated_bound_passes() -> None:
    evidence = _evidence()
    result = _validate(float(evidence["threshold_nm"]) * 0.5, evidence)

    assert result.status.value == "SUCCESS"
    assert result.code == "VALIDATION_PASS"


def test_untrusted_or_self_derived_tolerance_cannot_pass() -> None:
    evidence = _evidence()
    evidence["independent_of_observed_baseline"] = False
    result = _validate(0.0, evidence)

    assert result.code == "RMSD_ZERO_TOLERANCE_UNCALIBRATED"
    assert not result.allows_scientific_interpretation


def test_arbitrary_threshold_is_checked_against_the_recorded_error_model() -> None:
    evidence = _evidence()
    evidence["threshold_nm"] = 10.0
    result = _validate(0.0, evidence)

    assert result.code == "RMSD_ZERO_TOLERANCE_UNCALIBRATED"
    assert not result.allows_scientific_interpretation


def test_internal_bound_is_finite_nonnegative_and_coordinate_scaled() -> None:
    small = internal_same_frame_zero_tolerance_evidence(
        coordinate_scale_angstrom=10.0,
        fit_atom_count=20,
        measurement_atom_count=20,
        trajectory_format="TRR",
        coordinate_precision="float64",
        tool_version="NumPy synthetic fixture",
    )
    large = internal_same_frame_zero_tolerance_evidence(
        coordinate_scale_angstrom=100.0,
        fit_atom_count=20,
        measurement_atom_count=20,
        trajectory_format="TRR",
        coordinate_precision="float64",
        tool_version="NumPy synthetic fixture",
    )

    assert math.isfinite(small.threshold_nm) and small.threshold_nm >= 0
    assert large.threshold_nm == pytest.approx(10.0 * small.threshold_nm)


def test_internal_error_bound_covers_synthetic_same_frame_matrix() -> None:
    for atom_count in (4, 20, 200, 2000):
        for scale in (1e-3, 1.0, 1e3):
            rng = np.random.default_rng(20260923 + atom_count + int(scale))
            coordinates = rng.normal(scale=scale, size=(atom_count, 3))
            coordinates += scale * 2.0
            masses = rng.uniform(1.0, 32.0, size=atom_count)
            fit = np.arange(max(3, atom_count // 2))
            measure = np.arange(atom_count)
            observed = mass_weighted_rmsd(
                coordinates, coordinates, masses, fit, measure,
            ) / 10.0
            tolerance = internal_same_frame_zero_tolerance_nm(
                float(np.max(np.abs(coordinates))), len(fit), len(measure),
            )
            assert observed <= tolerance


def test_gromacs_equivalence_compares_every_value_and_timestamp() -> None:
    auto = np.array([[0.0, 0.0], [1.0, 0.2], [2.0, 0.4]])
    same = np.array([[0.0, 0.0], [1.0, 0.205], [2.0, 0.401]])
    evidence = compare_rmsd_series(
        auto, same,
        internal_zero_tolerance_nm=1e-10,
        gromacs_equivalence_tolerance_nm=0.01,
    )
    assert evidence["FULL_SERIES_EQUIVALENCE"] is True
    assert evidence["MAX_SERIES_DIFFERENCE"] == pytest.approx(0.005)
    assert evidence["MEAN_SERIES_DIFFERENCE"] == pytest.approx(0.002)
    assert evidence["AUTO_GMX_FIRST_RMSD"] == 0.0
    assert evidence["GMX_FIRST_RMSD"] == 0.0

    changed = same.copy()
    changed[1, 1] = 0.25
    assert compare_rmsd_series(
        auto, changed,
        internal_zero_tolerance_nm=1e-10,
        gromacs_equivalence_tolerance_nm=0.01,
    )["FULL_SERIES_EQUIVALENCE"] is False
    shifted_time = same.copy()
    shifted_time[2, 0] += 0.01
    assert compare_rmsd_series(
        auto, shifted_time,
        internal_zero_tolerance_nm=1e-10,
        gromacs_equivalence_tolerance_nm=0.01,
    )["FULL_SERIES_EQUIVALENCE"] is False


def test_gromacs_equivalence_tolerance_requires_an_independent_fixture(
    tmp_path,
) -> None:
    candidate_tpr = tmp_path / "candidate.tpr"
    candidate_xtc = tmp_path / "candidate.xtc"
    calibration_tpr = tmp_path / "calibration.tpr"
    calibration_xtc = tmp_path / "calibration.xtc"
    for path, payload in (
        (candidate_tpr, b"candidate tpr"),
        (candidate_xtc, b"candidate xtc"),
        (calibration_tpr, b"calibration tpr"),
        (calibration_xtc, b"calibration xtc"),
    ):
        path.write_bytes(payload)

    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    calibration = {
        "type": "GromacsEquivalenceTolerance",
        "calibration_method": "independent_real_tool_fixture_v1",
        "calibration_fixture": {
            "id": "reviewed-fixture-2020.3",
            "tpr_sha256": sha(calibration_tpr),
            "trajectory_sha256": sha(calibration_xtc),
            "max_abs_difference_nm": 0.00002,
            "frame_count": 100,
            "max_timestamp_difference_ps": 0.0,
        },
        "trajectory_format": "XTC",
        "coordinate_precision": "XTC precision 0.001 nm; frame-zero GRO 0.001 nm",
        "tool": "gmx rms",
        "tool_version": "2020.3",
        "threshold_nm": 0.0001,
        "independent_of_observed_baseline": True,
        "calibration_pass": True,
    }
    calibration_path = tmp_path / "rmsd-calibration.json"
    calibration_path.write_text(json.dumps(calibration), encoding="utf-8")

    result = gromacs_equivalence_evidence_from_calibration(
        calibration_path,
        candidate_tpr=candidate_tpr,
        candidate_trajectory=candidate_xtc,
        gromacs_version="2020.3",
    )
    assert result.type == "GromacsEquivalenceTolerance"
    assert result.independent_of_observed_baseline is True
    assert result.threshold_nm == 0.0001

    calibration["calibration_fixture"]["trajectory_sha256"] = sha(candidate_xtc)
    calibration_path.write_text(json.dumps(calibration), encoding="utf-8")
    with pytest.raises(ValidationError, match="independent fixture"):
        gromacs_equivalence_evidence_from_calibration(
            calibration_path,
            candidate_tpr=candidate_tpr,
            candidate_trajectory=candidate_xtc,
            gromacs_version="2020.3",
        )

    calibration["calibration_fixture"]["trajectory_sha256"] = sha(calibration_xtc)
    calibration["calibration_fixture"]["tpr_sha256"] = sha(candidate_tpr)
    calibration_path.write_text(json.dumps(calibration), encoding="utf-8")
    with pytest.raises(ValidationError, match="independent fixture"):
        gromacs_equivalence_evidence_from_calibration(
            calibration_path,
            candidate_tpr=candidate_tpr,
            candidate_trajectory=candidate_xtc,
            gromacs_version="2020.3",
        )
