import pytest

from workflow.errors import ConfigurationError
from workflow.solution_planner import PlanningContext, apply_solution_overrides, plan_solution_recipe
from workflow.solution_schema import normalize_solution_recipe


def _composition_config(unit: str = "percent_vv") -> dict:
    values = {
        "percent_vv": (5.0, 2.0),
        "percent_ww": (5.0, 2.0),
        "percent_wv": (5.0, 2.0),
        "mole_fraction": (0.05, 0.02),
    }
    dmso, glycerol = values[unit]
    return {
        "environment": {
            "solvents": {
                "schema_version": 1,
                "base": {"species": "water", "model": "tip3p"},
                "composition_basis": unit,
                "cosolvents": [
                    {"id": "dmso_bulk", "species": "DMSO", "target": {"value": dmso, "unit": unit}},
                    {"id": "glycerol_bulk", "species": "glycerol", "target": {"value": glycerol, "unit": unit}},
                ],
            },
            "buffers": {"schema_version": 1, "items": []},
            "salts": {"schema_version": 1, "items": []},
            "ions": {
                "schema_version": 1, "mode": "salts", "direct": [],
                "target_ionic_strength_M": None, "mixture_ratios": {},
                "neutralize": True, "neutralization_strategy": "add_counterions",
                "preferred_positive_counterion": "Na+", "preferred_negative_counterion": "Cl-",
            },
        }
    }


def test_three_component_vv_preserves_shared_denominator() -> None:
    recipe = normalize_solution_recipe(_composition_config())
    plan = plan_solution_recipe(recipe, PlanningContext(box_volume_nm3=1000, temperature_K=300))

    assert plan.by_id("dmso_bulk").recommended_count_raw > 0
    assert plan.by_id("glycerol_bulk").recommended_count_raw > 0
    assert plan.base_solvent_fraction == pytest.approx(0.93)
    assert plan.by_id("base_solvent").final_count > plan.by_id("dmso_bulk").final_count
    assert plan.volume_source == "box_volume_nm3"
    assert any("solute exclusion" in risk for risk in plan.risks)


@pytest.mark.parametrize("unit", ["percent_ww", "percent_wv", "mole_fraction"])
def test_supported_composition_bases_produce_finite_counts(unit: str) -> None:
    plan = plan_solution_recipe(
        normalize_solution_recipe(_composition_config(unit)),
        PlanningContext(box_volume_nm3=800, temperature_K=298.15),
    )
    assert plan.by_id("base_solvent").final_count > 0
    assert plan.by_id("dmso_bulk").final_count > 0
    assert plan.by_id("glycerol_bulk").final_count > 0


def test_effective_volume_and_measured_water_count_take_precedence() -> None:
    plan = plan_solution_recipe(
        normalize_solution_recipe(_composition_config()),
        PlanningContext(
            box_volume_nm3=1000,
            effective_solvent_volume_nm3=700,
            base_solvent_count=21000,
            temperature_K=300,
            stage="post_solvation",
        ),
    )
    assert plan.planning_volume_nm3 == pytest.approx(700)
    assert plan.volume_source == "effective_solvent_volume_nm3"
    assert plan.by_id("base_solvent").final_count == 21000


def test_unknown_cosolvent_is_needs_review_and_is_not_guessed() -> None:
    config = _composition_config()
    config["environment"]["solvents"]["cosolvents"][0]["species"] = "custom-solvent"
    plan = plan_solution_recipe(
        normalize_solution_recipe(config),
        PlanningContext(box_volume_nm3=1000, temperature_K=300),
    )
    component = plan.by_id("dmso_bulk")
    assert component.status == "needs_review"
    assert component.recommended_count is None
    assert plan.by_id("glycerol_bulk").recommended_count is not None
    assert plan.by_id("base_solvent").recommended_count is not None
    assert plan.status == "needs_review"


def test_manual_override_requires_confirmation_and_reason_then_recomputes() -> None:
    plan = plan_solution_recipe(
        normalize_solution_recipe(_composition_config()),
        PlanningContext(box_volume_nm3=1000, temperature_K=300),
    )
    with pytest.raises(ConfigurationError, match="confirmed"):
        apply_solution_overrides(plan, {"dmso_bulk": {"count": 300, "reason": "match experiment"}})
    with pytest.raises(ConfigurationError, match="reason"):
        apply_solution_overrides(plan, {"dmso_bulk": {"count": 300, "confirmed": True}})

    overridden = apply_solution_overrides(plan, {
        "dmso_bulk": {"count": 300, "reason": "match experiment", "confirmed": True},
    })
    component = overridden.by_id("dmso_bulk")
    assert component.user_override_count == 300
    assert component.final_count == 300
    assert component.achieved_concentration_M != plan.by_id("dmso_bulk").achieved_concentration_M


def test_unknown_override_identifier_is_rejected() -> None:
    plan = plan_solution_recipe(
        normalize_solution_recipe(_composition_config()),
        PlanningContext(box_volume_nm3=1000, temperature_K=300),
    )
    with pytest.raises(ConfigurationError, match="unknown component"):
        apply_solution_overrides(plan, {"not-present": {"count": 1, "reason": "test", "confirmed": True}})
