from dataclasses import FrozenInstanceError

import pytest

from workflow.solution_catalog import (
    buffer_record,
    salt_record,
    species_record,
)


def test_catalog_exposes_reviewable_species_and_stoichiometry() -> None:
    dmso = species_record("DMSO")
    phosphate = buffer_record("phosphate")
    magnesium_chloride = salt_record("MgCl2")

    assert dmso is not None
    assert dmso.molar_mass_g_mol == pytest.approx(78.13)
    assert dmso.density_g_ml == pytest.approx(1.095)
    assert phosphate is not None
    assert phosphate.pka_values == pytest.approx((2.15, 7.20, 12.35))
    assert magnesium_chloride is not None
    assert magnesium_chloride.stoichiometry == (("Mg2+", 1), ("Cl-", 2))


def test_catalog_records_are_immutable() -> None:
    water = species_record("water")
    assert water is not None
    with pytest.raises(FrozenInstanceError):
        water.charge_e = 1  # type: ignore[misc]


@pytest.mark.parametrize(
    "identifier",
    [
        "water", "DMSO", "ethanol", "methanol", "isopropanol",
        "acetonitrile", "acetone", "glycerol", "ethylene-glycol",
        "THF", "DMF", "Na+", "K+", "Cl-", "Mg2+", "Ca2+",
        "NH4+", "acetate-", "H2PO4-", "HPO4^2-", "PO4^3-",
        "HCO3-", "CO3^2-",
    ],
)
def test_required_species_are_present(identifier: str) -> None:
    assert species_record(identifier) is not None


@pytest.mark.parametrize(
    "identifier",
    ["Tris", "HEPES", "MES", "MOPS", "phosphate", "acetate", "citrate", "carbonate"],
)
def test_required_buffers_are_present(identifier: str) -> None:
    record = buffer_record(identifier)
    assert record is not None
    assert len(record.form_identifiers) == len(record.pka_values) + 1
    assert tuple(sorted(record.pka_values)) == record.pka_values


@pytest.mark.parametrize(
    "identifier",
    ["NaCl", "KCl", "MgCl2", "CaCl2", "NH4Cl", "NaH2PO4", "Na2HPO4", "KH2PO4", "K2HPO4"],
)
def test_required_salts_are_present_and_charge_balanced(identifier: str) -> None:
    salt = salt_record(identifier)
    assert salt is not None
    charge = 0
    for species_id, coefficient in salt.stoichiometry:
        species = species_record(species_id)
        assert species is not None
        assert species.charge_e is not None
        charge += species.charge_e * coefficient
    assert charge == 0


def test_unknown_catalog_identifiers_do_not_use_fuzzy_fallback() -> None:
    assert species_record("dmso") is None
    assert buffer_record("tris-buffer") is None
    assert salt_record("sodium chloride") is None
