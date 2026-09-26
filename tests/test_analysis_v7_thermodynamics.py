"""v0.6.18 thermodynamic-source regressions."""

from pathlib import Path

from analysis.scientific_validation import validate_scientific_evidence
from analysis.thermodynamics import (
    parse_gmx_energy_output,
    parse_gmx_energy_statistics,
)


def test_gmx_energy_table_is_parsed_as_primary_edr_statistics() -> None:
    text = """
Statistics over 1001 steps [ 0.0000 through 1000.0000 ps ]
Energy                      Average       Err.Est.       RMSD      Tot-Drift
Temperature                 300.125       0.032       1.250       0.010
"""
    result = parse_gmx_energy_statistics(text, term="Temperature", unit="K")
    assert result is not None
    assert result["type"] == "PrimaryThermodynamicStatistics"
    assert result["source"] == "gmx_energy_edr"
    assert result["average"] == 300.125
    assert result["error_estimate"] == 0.032
    assert result["rmsd"] == 1.25
    assert result["total_drift"] == 0.01
    assert parse_gmx_energy_output(text, term="Temperature", unit="K") == result


def test_unparsed_edr_cannot_claim_full_precision() -> None:
    evidence = {
        "statistics_source": "gmx_energy_edr",
        "primary_statistics": {},
    }
    validation = validate_scientific_evidence("thermodynamics", evidence)
    assert validation.code == "THERMODYNAMICS_SOURCE_MISMATCH"
    assert not validation.allows_scientific_interpretation


def test_xvg_approximation_is_explicitly_suspect() -> None:
    validation = validate_scientific_evidence(
        "thermodynamics", {"statistics_source": "python_xvg_approximation"}
    )
    assert validation.code == "THERMODYNAMICS_XVG_APPROXIMATION"
    assert validation.status.value == "SUSPECT"

