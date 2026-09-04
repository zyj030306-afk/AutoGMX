"""Common organic co-solvent planning checks, including methanol."""

from __future__ import annotations

import pytest

from workflow.solution_planner import PlanningContext, plan_solution_recipe
from workflow.solution_schema import normalize_solution_recipe


COMMON_COSOLVENTS = (
    "methanol",
    "ethanol",
    "isopropanol",
    "acetonitrile",
    "acetone",
    "DMSO",
    "glycerol",
    "ethylene-glycol",
    "THF",
    "DMF",
)


def _config(species: str) -> dict:
    return {
        "environment": {
            "solvents": {
                "schema_version": 1,
                "base": {"species": "water", "model": "tip3p"},
                "composition_basis": "percent_vv",
                "cosolvents": [{
                    "id": "organic",
                    "species": species,
                    "target": {"value": 5.0, "unit": "percent_vv"},
                    "parameter_status": "reviewed",
                }],
            },
            "buffers": {"schema_version": 1, "items": []},
            "salts": {"schema_version": 1, "items": []},
            "ions": {
                "schema_version": 1,
                "mode": "salts",
                "direct": [],
                "target_ionic_strength_M": None,
                "mixture_ratios": {},
                "neutralize": False,
                "neutralization_strategy": "add_counterions",
                "preferred_positive_counterion": "Na+",
                "preferred_negative_counterion": "Cl-",
            },
        }
    }


@pytest.mark.parametrize("species", COMMON_COSOLVENTS)
def test_common_cosolvent_five_percent_vv_produces_finite_plan(species: str) -> None:
    recipe = normalize_solution_recipe(_config(species))
    plan = plan_solution_recipe(
        recipe,
        PlanningContext(box_volume_nm3=1000.0, temperature_K=298.15),
    )

    organic = plan.by_id("organic")
    assert plan.status == "ready"
    assert organic.status == "ready"
    assert organic.final_count is not None and organic.final_count > 0
    assert organic.recommended_count_raw is not None
    assert plan.by_id("base_solvent").final_count > organic.final_count
    assert organic.provenance
    assert organic.evidence and organic.evidence[0].formula


def test_methanol_count_is_deterministic_and_auditable() -> None:
    recipe = normalize_solution_recipe(_config("methanol"))
    context = PlanningContext(box_volume_nm3=1000.0, temperature_K=298.15)

    first = plan_solution_recipe(recipe, context).by_id("organic")
    second = plan_solution_recipe(recipe, context).by_id("organic")

    assert first.final_count == second.final_count == 744
    assert first.parameter_status == "reviewed"
    assert first.evidence and first.evidence[0].formula
