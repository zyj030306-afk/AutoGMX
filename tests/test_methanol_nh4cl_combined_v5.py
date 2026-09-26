"""Methanol + NH4Cl coexistence (V5) — schema/expansion/binding tests.

Covers spec Tests A–C (§112–§114). The execution tests (D–W) are separate; this
file establishes what the canonical layer can already express and documents the
exact point where the current executor still refuses a multi-component recipe.
"""
from __future__ import annotations

import pytest

from workflow.errors import ConfigurationError
from workflow.solution_catalog import salt_record, species_record
from workflow.solution_planner import PlanningContext, plan_solution_recipe
from workflow.solution_schema import (
    normalize_solution_recipe, solution_recipe_to_dict,
)


def combined_config(*, neutralize: bool = True, mM: float = 150.0, methanol_pct: float = 10.0):
    """Water + Methanol 10 % v/v + NH4Cl 150 mM, in the canonical schema."""
    return {
        "forcefield": {"water": "tip3p"},
        "environment": {
            "ph": 7.4,
            "solvents": {
                "schema_version": 1,
                "base": {"species": "water", "model": "tip3p"},
                "composition_basis": "percent_vv",
                "cosolvents": [{
                    "id": "methanol_1",
                    "species": "methanol",
                    "target": {"value": methanol_pct, "unit": "% v/v"},
                    "parameter_status": "generated",
                }],
            },
            "buffers": {"schema_version": 1, "items": []},
            "salts": {
                "schema_version": 1,
                "items": [{
                    "id": "nh4cl_1",
                    "salt": "NH4Cl",
                    "target": {"value": mM, "unit": "mM"},
                }],
            },
            "ions": {
                "schema_version": 1,
                "mode": "salts",
                "direct": [],
                "target_ionic_strength_M": None,
                "mixture_ratios": {},
                "neutralize": neutralize,
                "neutralization_strategy": "add_counterions",
                "preferred_positive_counterion": "NH4+",
                "preferred_negative_counterion": "Cl-",
            },
        }
    }


# ---- Test A (§112): the schema can express both at once -------------------

def test_schema_can_express_methanol_and_nh4cl_together():
    recipe = normalize_solution_recipe(combined_config())
    assert [item.species for item in recipe.solvents.cosolvents] == ["methanol"]
    assert [item.salt for item in recipe.salts] == ["NH4Cl"]
    assert recipe.solvents.base_species == "water"
    assert recipe.ions.neutralize is True


def test_combined_recipe_round_trips_through_the_canonical_dict():
    recipe = normalize_solution_recipe(combined_config())
    payload = solution_recipe_to_dict(recipe)
    assert payload["solvents"]["cosolvents"][0]["species"] == "methanol"
    assert payload["salts"]["items"][0]["salt"] == "NH4Cl"
    again = normalize_solution_recipe({"environment": payload})
    assert again == recipe


def test_new_schema_is_not_silently_confused_with_legacy():
    """A config with both legacy `solution` and new sections must be rejected."""
    config = combined_config()
    config["environment"]["solution"] = {
        "category": "organic-solvent", "component": "methanol", "amount": 10,
        "unit": "% v/v", "incorporation": "automatic-reviewed",
    }
    with pytest.raises(ConfigurationError, match="legacy environment fields"):
        normalize_solution_recipe(config)


# ---- Test B (§113): NH4Cl expands to NH4+ and Cl- ------------------------

def test_nh4cl_is_a_salt_record_not_a_neutral_molecule():
    record = salt_record("NH4Cl")
    assert record is not None
    assert dict(record.stoichiometry) == {"NH4+": 1, "Cl-": 1}


def test_species_roles_are_polyatomic_and_bulk_ion():
    assert species_record("NH4+").role == "polyatomic-ion"
    assert species_record("Cl-").role == "bulk-ion"


def test_planner_expands_nh4cl_stoichiometry():
    recipe = normalize_solution_recipe(combined_config())
    context = PlanningContext(box_volume_nm3=100.0, temperature_K=300.0)
    plan = plan_solution_recipe(recipe, context)
    by_species = {component.species: component for component in plan.components}
    assert "NH4+" in by_species and "Cl-" in by_species
    # 150 mM in 100 nm^3 -> 9.033 -> 9 formula units -> 9 NH4+ and 9 Cl-.
    assert by_species["NH4+"].final_count == 9
    assert by_species["Cl-"].final_count == 9
    assert by_species["NH4+"].final_count == by_species["Cl-"].final_count
    # The parent salt record carries the formula-unit count.
    assert by_species["NH4Cl"].final_count == 9
    assert by_species["NH4+"].charge_e == 1
    assert by_species["Cl-"].charge_e == -1


def test_planner_counts_scale_with_concentration():
    context = PlanningContext(box_volume_nm3=100.0, temperature_K=300.0)
    counts = {}
    for mM in (100.0, 150.0, 500.0):
        recipe = normalize_solution_recipe(combined_config(mM=mM))
        plan = plan_solution_recipe(recipe, context)
        counts[mM] = next(c.final_count for c in plan.components
                          if c.species == "NH4+")
    assert counts == {100.0: 6, 150.0: 9, 500.0: 30}


def test_planner_keeps_methanol_on_its_own_composition_basis():
    """Methanol %v/v and NH4Cl mM are different physical dimensions (§14–§16)."""
    recipe = normalize_solution_recipe(combined_config())
    context = PlanningContext(box_volume_nm3=100.0, temperature_K=300.0)
    plan = plan_solution_recipe(recipe, context)
    methanol = next(c for c in plan.components if c.category == "cosolvent")
    salt = next(c for c in plan.components if c.species == "NH4+")
    assert methanol.category != salt.category
    assert methanol.final_count > 0


def test_neutralization_disabled_keeps_stoichiometric_chloride():
    """Spec §120: turning neutralization off must not remove Cl-."""
    recipe = normalize_solution_recipe(combined_config(neutralize=False))
    context = PlanningContext(box_volume_nm3=100.0, temperature_K=300.0)
    plan = plan_solution_recipe(recipe, context)
    by_species = {component.species: component for component in plan.components}
    assert by_species["NH4+"].final_count == by_species["Cl-"].final_count == 9


# ---- Test G/H/I (§118–§120): bulk vs neutralization bookkeeping ----------

def _counts(plan):
    bulk = {c.species: c.final_count for c in plan.components if c.category == "ion"}
    neutral = {c.species: c.final_count for c in plan.components
               if c.category == "neutralization"}
    return bulk, neutral


def test_negative_solute_adds_solution_native_nh4():
    """Spec §118: charge -2 with bulk NH4Cl 9 -> bulk 9 NH4+/9 Cl-, +2 NH4+."""
    recipe = normalize_solution_recipe(combined_config())
    plan = plan_solution_recipe(
        recipe,
        PlanningContext(box_volume_nm3=100.0, temperature_K=300.0,
                        existing_net_charge_e=-2.0),
    )
    bulk, neutral = _counts(plan)
    assert bulk["NH4+"] == 9          # bulk stoichiometric NH4+
    assert bulk["Cl-"] == 9           # bulk stoichiometric Cl-
    assert neutral == {"NH4+": 2}     # solution-native neutralizer, not NaCl
    assert "Na+" not in bulk and "Na+" not in neutral
    assert bulk["NH4+"] + neutral["NH4+"] == 11   # total to insert


def test_positive_solute_adds_extra_chloride_only():
    """Spec §119: charge +2 -> bulk unchanged, 2 extra Cl- via genion."""
    recipe = normalize_solution_recipe(combined_config())
    plan = plan_solution_recipe(
        recipe,
        PlanningContext(box_volume_nm3=100.0, temperature_K=300.0,
                        existing_net_charge_e=2.0),
    )
    bulk, neutral = _counts(plan)
    assert bulk["NH4+"] == 9
    assert bulk["Cl-"] == 9
    assert neutral == {"Cl-": 2}
    assert bulk["Cl-"] + neutral["Cl-"] == 11


def test_bulk_formula_units_exclude_neutralization_excess():
    """Spec §31/§71/§72: bulk NH4Cl stays 9 even when totals reach 11."""
    recipe = normalize_solution_recipe(combined_config())
    plan = plan_solution_recipe(
        recipe,
        PlanningContext(box_volume_nm3=100.0, temperature_K=300.0,
                        existing_net_charge_e=-2.0),
    )
    parent = next(c for c in plan.components if c.species == "NH4Cl")
    assert parent.final_count == 9
    # Achieved bulk concentration must come from the parent record, not totals.
    # C[M] = formula_units / (0.602214076 * V_nm3) -> 9 / 60.22 = 0.1494 M.
    assert parent.achieved_concentration_M == pytest.approx(9 / (0.602214076 * 100.0))
    assert parent.achieved_concentration_M * 1000.0 == pytest.approx(149.45, abs=0.05)


def test_neutralization_disabled_with_charged_solute_is_blocked_not_truncated():
    recipe = normalize_solution_recipe(combined_config(neutralize=False))
    plan = plan_solution_recipe(
        recipe,
        PlanningContext(box_volume_nm3=100.0, temperature_K=300.0,
                        existing_net_charge_e=-2.0),
    )
    assert plan.status == "blocked"
    assert any("neutralization is disabled" in item for item in plan.errors)
    bulk, _neutral = _counts(plan)
    assert bulk["Cl-"] == 9  # chloride is never dropped to hide the charge


# ---- The current execution blocker --------------------------------------

def test_legacy_executor_still_refuses_the_combined_recipe():
    """Documents the real remaining gap.

    The canonical schema and planner handle Methanol + NH4Cl, but the system
    builder's input path still goes through the single-slot
    ``environment.solution`` normaliser, which deliberately refuses a
    multi-component recipe. Until the execution compiler lands, this stays a
    hard block rather than a silent partial build (spec §91: no silent
    truncation).
    """
    from workflow.config import has_multicomponent_solution_schema, solution_definition

    config = combined_config()
    assert has_multicomponent_solution_schema(config) is True
    with pytest.raises(ConfigurationError, match="cannot be truncated to the legacy single-component builder"):
        solution_definition(config)
