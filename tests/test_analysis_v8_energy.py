from __future__ import annotations

import pytest

from analysis.thermodynamics import (
    canonical_energy_term_name,
    parse_gmx_energy_statistics,
)


@pytest.mark.parametrize(
    ("term", "line", "unit"),
    [
        ("Temperature", "Temperature 300.125 0.032 1.250 0.010 (K)", "K"),
        ("Pressure", "Pressure 1.150 0.270 308.222 -0.507 (bar)", "bar"),
        ("Total-Energy", "Total Energy -12345.600 2.000 10.000 1.000 (kJ/mol)", "kJ/mol"),
        ("Potential", "Potential -345.0 0.2 2.0 -0.1 (kJ/mol)", "kJ/mol"),
        ("Density", "Density 998.4 0.1 1.2 -0.02 (kg/m^3)", "kg/m^3"),
    ],
)
def test_real_gmx_energy_summary_rows_parse_trailing_unit(term, line, unit) -> None:
    result = parse_gmx_energy_statistics(
        "Energy Average Err.Est. RMSD Tot-Drift\n" + line + "\n",
        term=term,
    )

    assert result is not None
    assert result["unit"] == unit
    assert result["unit_source"] == "gmx_energy_stdout"
    assert result["raw_evidence"] == line
    assert result["source"] == "gmx_energy_edr"


@pytest.mark.parametrize("term", ["Total-Energy", "Total Energy", "Total_Energy"])
def test_total_energy_aliases_match_exact_canonical_term(term) -> None:
    line = "Total Energy -12345.6 2.0 10.0 1.0 (kJ/mol)"
    result = parse_gmx_energy_statistics(
        "Energy Average Err.Est. RMSD Tot-Drift\n" + line,
        term=term,
    )
    assert result is not None
    assert canonical_energy_term_name(term) == canonical_energy_term_name("Total Energy")


def test_energy_term_match_is_exact_after_alias_normalization() -> None:
    text = (
        "Energy Average Err.Est. RMSD Tot-Drift\n"
        "Potential Energy -500 1 10 0 (kJ/mol)\n"
    )
    assert parse_gmx_energy_statistics(text, term="Potential") is None
    assert parse_gmx_energy_statistics(text, term="Energy") is None


def test_expected_unit_is_labeled_as_fallback_when_stdout_has_no_unit() -> None:
    text = (
        "Energy Average Err.Est. RMSD Tot-Drift\n"
        "Temperature 300 0.1 1.0 0.0\n"
    )
    result = parse_gmx_energy_statistics(text, term="Temperature", unit="K")
    assert result is not None
    assert result["unit"] == "K"
    assert result["unit_source"] == "term_definition_fallback"
