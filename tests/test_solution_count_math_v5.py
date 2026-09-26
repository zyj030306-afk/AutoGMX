"""One authority for concentration → count and rounding (spec §21–§26).

Tests: §116 (formula units at 100/150/500 mM) and §117 (rounding boundaries),
plus the §22/§26 requirement that the legacy route and the planner agree.
"""
from __future__ import annotations

import math

import pytest

from workflow.errors import ConfigurationError, ValidationError
from workflow.molecular_ions import estimate_molecular_ion_count
from workflow.solution_schema import (
    AVOGADRO_PER_MOLAR_NM3, ROUND_HALF_UP, concentration_to_formula_units,
    round_half_up,
)


@pytest.mark.parametrize("raw,expected", [
    (0.4, 0), (0.5, 1), (0.6, 1),
    (1.4, 1), (1.5, 2), (1.6, 2),
    (2.5, 3),
])
def test_rounding_policy_is_half_up_not_bankers(raw, expected):
    assert round_half_up(raw) == expected
    # Document exactly where the built-in disagrees. Banker's rounding picks the
    # even neighbour, so 0.5 -> 0 and 2.5 -> 2, while 1.5 -> 2 happens to match.
    if raw in {0.5, 2.5}:
        assert round(raw) != expected
    if raw == 1.5:
        assert round(raw) == expected


def test_rounding_policy_name_is_declared():
    assert ROUND_HALF_UP == "ROUND_HALF_UP"


@pytest.mark.parametrize("volume_nm3,mM,expected_units", [
    # raw = (mM/1000) * V * 0.602214076
    (100.0, 100.0, 6),    # 6.022 -> 6
    (100.0, 150.0, 9),    # 9.033 -> 9
    (100.0, 500.0, 30),   # 30.111 -> 30
])
def test_formula_units_from_concentration(volume_nm3, mM, expected_units):
    raw, units = concentration_to_formula_units(mM, volume_nm3)
    assert raw == pytest.approx((mM / 1000.0) * volume_nm3 * AVOGADRO_PER_MOLAR_NM3)
    assert units == expected_units


def test_legacy_and_shared_authority_agree_everywhere():
    """Spec §22/§26: one authoritative concentration → count implementation."""
    for volume in (12.5, 100.0, 337.75, 1000.0):
        for mM in (0.5, 25.0, 100.0, 150.0, 500.0, 1000.0):
            raw, shared = concentration_to_formula_units(mM, volume)
            if shared < 1:
                with pytest.raises(ValidationError, match="rounds to zero"):
                    estimate_molecular_ion_count(volume, mM)
                continue
            assert estimate_molecular_ion_count(volume, mM) == shared, (volume, mM, raw)


def test_zero_concentration_requires_no_molecules():
    assert estimate_molecular_ion_count(100.0, 0.0) == 0
    assert concentration_to_formula_units(0.0, 100.0) == (0.0, 0)


@pytest.mark.parametrize("concentration,volume,message", [
    (-1.0, 100.0, "non-negative"),
    (float("nan"), 100.0, "finite"),
    (100.0, 0.0, "positive"),
    (100.0, -5.0, "positive"),
])
def test_invalid_concentration_or_volume_is_rejected(concentration, volume, message):
    with pytest.raises(ConfigurationError, match=message):
        concentration_to_formula_units(concentration, volume)


def test_round_half_up_rejects_non_finite():
    with pytest.raises(ConfigurationError, match="finite"):
        round_half_up(float("inf"))


def test_legacy_route_reports_invalid_box_volume():
    with pytest.raises(ValidationError, match="simulation-box volume is invalid"):
        estimate_molecular_ion_count(0.0, 150.0)


def test_no_legacy_banker_rounding_remains_in_solution_counts():
    """Guard against reintroducing the divergence found in the audit."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for name in ("workflow/cosolvent.py", "workflow/molecular_ions.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert "int(round(" not in source, name
        assert "round_half_up" in source or "concentration_to_formula_units" in source, name
