"""Real-tool RMSD equivalence; skipped unless an independent calibration exists.

Required environment:

    AUTOGMX_GMX=<real gmx executable>
    AUTOGMX_RMSD_FIXTURE_TPR=<candidate fixture TPR>
    AUTOGMX_RMSD_FIXTURE_XTC=<candidate effective trajectory>
    AUTOGMX_RMSD_EQUIVALENCE_CALIBRATION=<independent calibration JSON>

The calibration JSON is produced from a separate real-tool fixture and is
validated for GROMACS version, trajectory format, file hashes, and independence
before it can set the comparison tolerance.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from analysis.capabilities import parse_boolean_option_capabilities
from analysis.first_frame_rmsd import (
    compare_rmsd_series,
    gromacs_equivalence_evidence_from_calibration,
    write_first_frame_rmsd,
)
from analysis.scientific_validation import validate_scientific_evidence
from analysis.trajectory import read_actual_sampling_evidence


def _gmx() -> str | None:
    return os.environ.get("AUTOGMX_GMX") or shutil.which("gmx") or shutil.which("gmx.exe")


def _fixture() -> tuple[Path, Path] | None:
    tpr = os.environ.get("AUTOGMX_RMSD_FIXTURE_TPR")
    xtc = os.environ.get("AUTOGMX_RMSD_FIXTURE_XTC")
    if not tpr or not xtc:
        return None
    tpr_path, xtc_path = Path(tpr), Path(xtc)
    if not tpr_path.is_file() or not xtc_path.is_file():
        return None
    return tpr_path, xtc_path


def _run_gmx(
    gmx: str,
    args: list[str],
    cwd: Path,
    stdin: str = "",
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [gmx, *args], cwd=str(cwd), input=stdin, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False,
    )


def _read_xvg(path: Path) -> np.ndarray:
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith(("@", "#", "&")):
            continue
        rows.append([float(value) for value in line.split()[:2]])
    return np.asarray(rows, dtype=float)


def _version(gmx: str, tmp_path: Path) -> str:
    result = _run_gmx(gmx, ["--version"], tmp_path)
    match = re.search(r"GROMACS\s+version\s*:\s*([^\s]+)", result.stdout, re.I)
    if result.returncode != 0 or match is None:
        pytest.skip("GROMACS version could not be established for calibration matching")
    return match.group(1)


def _record_equivalence_evidence(tmp_path, result, record_testsuite_property):
    evidence_path = tmp_path / "rmsd_gromacs_equivalence.json"
    evidence_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    record_testsuite_property("rmsd_gromacs_equivalence", json.dumps({
        "test_owner": "test_first_frame_rmsd_gromacs_equivalence.py::test_python_engine_matches_gmx_rms_over_the_full_series",
        "evidence_path": str(evidence_path), "result": result,
    }, sort_keys=True))
    return evidence_path


@pytest.mark.integration
def test_python_engine_matches_gmx_rms_over_the_full_series(tmp_path: Path, record_testsuite_property) -> None:
    gmx = _gmx()
    if gmx is None:
        pytest.skip("REAL_GMX_RMS_EQUIVALENCE = NOT RUN: GROMACS unavailable")
    fixture = _fixture()
    if fixture is None:
        pytest.skip("REAL_GMX_RMS_EQUIVALENCE = NOT RUN: real TPR/XTC fixture unavailable")
    calibration_path = os.environ.get("AUTOGMX_RMSD_EQUIVALENCE_CALIBRATION")
    if not calibration_path or not Path(calibration_path).is_file():
        pytest.skip(
            "REAL_GMX_RMS_EQUIVALENCE = NOT RUN: independent real-tool tolerance calibration is absent"
        )

    tpr, xtc = fixture
    gromacs_version = _version(gmx, tmp_path)
    calibration = gromacs_equivalence_evidence_from_calibration(
        Path(calibration_path),
        candidate_tpr=tpr,
        candidate_trajectory=xtc,
        gromacs_version=gromacs_version,
    )
    help_result = _run_gmx(gmx, ["help", "rms"], tmp_path)
    help_text = help_result.stdout
    bool_options = parse_boolean_option_capabilities(help_text, ("pbc", "mw"))
    pbc_capability = bool_options.get("pbc", {})
    mw_capability = bool_options.get("mw", {})
    if not pbc_capability.get("toggle_supported") or not mw_capability.get("toggle_supported"):
        pytest.skip("gmx rms help does not expose verified PBC and mass-weighting toggles")

    groups = tmp_path / "index.ndx"
    make_ndx = _run_gmx(gmx, ["make_ndx", "-f", str(tpr), "-o", str(groups)], tmp_path, "q\n")
    if make_ndx.returncode != 0 or not groups.is_file():
        pytest.skip(f"could not build a fixture index: {make_ndx.stdout[-500:]}")
    body = groups.read_text(encoding="utf-8", errors="replace")
    if "[ Backbone ]" not in body:
        pytest.skip("fixture index lacks the Backbone group")

    sampling = read_actual_sampling_evidence(xtc, expected_stride=1)
    if sampling.status != "OK" or not sampling.timestamps_ps:
        pytest.skip(f"effective trajectory sampling is not valid: {sampling.status}")
    first_time_ps = float(sampling.timestamps_ps[0])

    reference_gro = tmp_path / "effective_frame0.gro"
    dumped = _run_gmx(
        gmx,
        ["trjconv", "-s", str(tpr), "-f", str(xtc), "-n", str(groups),
         "-o", str(reference_gro), "-dump", f"{first_time_ps:.12g}"],
        tmp_path,
        "System\n",
    )
    assert dumped.returncode == 0 and reference_gro.is_file(), dumped.stdout[-2000:]

    auto_path = tmp_path / "autogmx_rmsd.xvg"
    auto_metadata = write_first_frame_rmsd(
        tpr, xtc, groups, auto_path, "Backbone", "Backbone",
    )
    auto_series = _read_xvg(auto_path)
    internal_validation = validate_scientific_evidence(
        "rmsd",
        {
            "reference_mode": "first_analyzed_frame",
            "first_frame_rmsd_nm": auto_metadata["first_frame_rmsd_nm"],
            "internal_same_frame_zero_tolerance_nm": auto_metadata[
                "internal_same_frame_zero_tolerance_nm"
            ],
            "rmsd_zero_tolerance_evidence": auto_metadata[
                "rmsd_zero_tolerance_evidence"
            ],
        },
    )
    assert internal_validation.allows_scientific_interpretation

    gmx_path = tmp_path / "gmx_rmsd.xvg"
    gmx_result = _run_gmx(
        gmx,
        ["rms", "-s", str(reference_gro), "-f", str(xtc), "-n", str(groups),
         "-o", str(gmx_path), "-fit", "rot+trans",
         str(mw_capability["positive_flag"]), str(pbc_capability["negative_flag"])],
        tmp_path,
        "Backbone\nBackbone\n",
    )
    assert gmx_result.returncode == 0 and gmx_path.is_file(), gmx_result.stdout[-2000:]
    gmx_series = _read_xvg(gmx_path)
    result = compare_rmsd_series(
        auto_series,
        gmx_series,
        internal_zero_tolerance_nm=float(
            auto_metadata["internal_same_frame_zero_tolerance_nm"]
        ),
        gromacs_equivalence_tolerance_nm=calibration.threshold_nm,
    )
    result.update({
        "GROMACS_VERSION": gromacs_version,
        "CALIBRATION_FIXTURE": calibration.calibration_fixture,
        "AUTO_GMX_FIRST_RMSD": auto_metadata["first_frame_rmsd_nm"],
        "INTERNAL_ZERO_TOLERANCE": auto_metadata[
            "internal_same_frame_zero_tolerance_nm"
        ],
        "GMX_EQUIVALENCE_TOLERANCE": calibration.threshold_nm,
        "TIMESTAMP_TOLERANCE_PS": 1e-6,
    })
    evidence_path = _record_equivalence_evidence(tmp_path, result, record_testsuite_property)
    assert result["FULL_SERIES_EQUIVALENCE"] is True, (
        f"Full series RMSD mismatch; evidence: {evidence_path}"
    )


def test_same_frame_engine_floor_is_below_the_independent_internal_bound() -> None:
    from analysis.first_frame_rmsd import mass_weighted_rmsd

    rng = np.random.default_rng(20260915)
    coordinates = rng.normal(scale=3.0, size=(200, 3))
    masses = rng.uniform(1.0, 32.0, size=200)
    fit = np.arange(0, 150)
    measure = np.arange(150, 200)
    value = mass_weighted_rmsd(coordinates, coordinates, masses, fit, measure) / 10.0
    from analysis.first_frame_rmsd import internal_same_frame_zero_tolerance_nm

    tolerance = internal_same_frame_zero_tolerance_nm(
        float(np.max(np.abs(coordinates))), len(fit), len(measure),
    )
    assert value <= tolerance
