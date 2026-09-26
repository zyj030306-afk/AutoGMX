"""Compile a SolutionRecipe into molecular/monatomic execution bindings."""

import pytest

from workflow.errors import ConfigurationError
from workflow.config import ORGANIC_SOLVENT_PRESETS
from workflow.solution_execution import compile_solution_execution
from workflow.solution_catalog import species_record

from test_methanol_nh4cl_combined_v5 import combined_config


def _compile(config, *, charge=0.0):
    return compile_solution_execution(
        config, box_volume_nm3=100.0, temperature_K=300.0, existing_net_charge_e=charge,
    )


def _by_species(plan):
    return {item.species: item for item in plan.molecular_components}, {
        item.species: item for item in plan.monatomic_components
    }


CATALOG_ORGANIC_SOLVENTS = (
    "DMSO", "ethanol", "methanol", "isopropanol", "acetonitrile",
    "acetone", "glycerol", "ethylene-glycol", "THF", "DMF",
)


def _catalog_solvent_with_nh4cl(species: str) -> dict:
    """Build the canonical recipe used for the all-catalog compiler check."""
    assert species_record(species) is not None
    return {
        "forcefield": {"water": "tip3p"},
        "environment": {
            "solvents": {
                "schema_version": 1,
                "base": {"species": "water", "model": "tip3p"},
                "composition_basis": "percent_vv",
                "cosolvents": [{
                    "id": f"{species}_1", "species": species,
                    "target": {"value": 5.0, "unit": "% v/v"},
                    "parameter_status": "generated",
                }],
            },
            "buffers": {"schema_version": 1, "items": []},
            "salts": {"schema_version": 1, "items": [{
                "id": "nh4cl_1", "salt": "NH4Cl",
                "target": {"value": 150.0, "unit": "mM"},
            }]},
            "ions": {
                "schema_version": 1, "mode": "salts", "direct": [],
                "target_ionic_strength_M": None, "mixture_ratios": {},
                "neutralize": True,
                "neutralization_strategy": "add_counterions",
                "preferred_positive_counterion": "NH4+",
                "preferred_negative_counterion": "Cl-",
            },
        },
    }


@pytest.mark.parametrize("species", CATALOG_ORGANIC_SOLVENTS)
def test_every_catalog_organic_solvent_compiles_with_nh4cl(species: str) -> None:
    preset = ORGANIC_SOLVENT_PRESETS[species]
    assert preset["molar_mass_g_mol"] > 0
    assert preset["density_g_ml"] > 0
    assert preset["smiles"]
    molecular, monatomic = _by_species(_compile(_catalog_solvent_with_nh4cl(species)))
    assert len(molecular) == 2
    assert len(monatomic) == 1
    assert set(molecular) == {species, "NH4+"}
    assert set(monatomic) == {"Cl-"}
    assert len({item.identifier for item in molecular.values()}) == 2
    assert len({item.species for item in molecular.values()}) == 2
    assert molecular[species].kind == "organic-solvent"
    assert molecular[species].count > 0
    assert molecular["NH4+"].kind == "molecular-ion"
    assert molecular["NH4+"].count > 0
    assert monatomic["Cl-"].count == molecular["NH4+"].count


def test_unknown_cosolvent_fails_closed_in_compiler():
    config = _catalog_solvent_with_nh4cl("methanol")
    config["environment"]["solvents"]["cosolvents"][0]["species"] = "bogus-solvent"
    with pytest.raises(ConfigurationError, match="Unknown organic solvent"):
        _compile(config)


def test_missing_cosolvent_parameterization_fails_closed_in_compiler():
    config = _catalog_solvent_with_nh4cl("methanol")
    config["environment"]["solvents"]["cosolvents"][0].pop("parameter_status")
    with pytest.raises(ConfigurationError, match="lacks reviewed parameterization"):
        _compile(config)


def test_compiles_methanol_and_nh4cl_together():
    molecular, monatomic = _by_species(_compile(combined_config()))
    assert set(molecular) == {"methanol", "NH4+"}
    assert set(monatomic) == {"Cl-"}
    assert molecular["methanol"].kind == "organic-solvent"
    assert molecular["methanol"].count_basis == "solvent_capacity"
    assert molecular["NH4+"].kind == "molecular-ion"
    assert molecular["NH4+"].count_basis == "cell_volume"
    # 150 mM in 100 nm^3 -> 9 formula units -> 9 NH4+ and 9 Cl-.
    assert molecular["NH4+"].count == 9
    assert monatomic["Cl-"].count == 9


def test_negative_solute_charge_adds_polyatomic_nh4_before_solvation():
    execution = _compile(combined_config(), charge=-2.0)
    molecular, monatomic = _by_species(execution)
    # bulk 9 + neutralization 2 = 11 NH4+ inserted molecularly.
    assert molecular["NH4+"].count == 11
    assert monatomic["Cl-"].count == 9
    assert execution.neutralization_ledger == {"NH4+": 2}
    assert execution.bulk_formula_units["NH4Cl"] == 9


def test_positive_solute_charge_adds_monatomic_cl_at_genion():
    execution = _compile(combined_config(), charge=2.0)
    molecular, monatomic = _by_species(execution)
    assert molecular["NH4+"].count == 9
    assert monatomic["Cl-"].count == 11  # bulk 9 + neutralization 2
    assert execution.neutralization_ledger == {"Cl-": 2}


def test_neutralization_never_waits_for_genion_for_polyatomic_nh4():
    execution = _compile(combined_config(), charge=-2.0)
    molecular, _monatomic = _by_species(execution)
    # The neutralizer is already folded into the pre-solvation insertion count.
    assert execution.neutralization_ledger == {"NH4+": 2}
    assert molecular["NH4+"].count == 11


def test_legacy_single_component_config_is_rejected_by_compiler():
    legacy = {"environment": {"solution": {"category": "ion", "component": "NaCl", "amount": 150, "unit": "mM"}}}
    with pytest.raises(ConfigurationError, match="multi-component solution schema"):
        _compile(legacy)


def test_blocked_plan_raises():
    config = combined_config(neutralize=False)
    with pytest.raises(ConfigurationError, match="SOLUTION_EXECUTION_BLOCKED"):
        _compile(config, charge=-2.0)
