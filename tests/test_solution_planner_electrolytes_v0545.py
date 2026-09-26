import pytest

from workflow.solution_planner import ExistingSpecies, PlanningContext, plan_solution_recipe
from workflow.solution_schema import normalize_solution_recipe


def _electrolyte_config(*, neutralize: bool = True) -> dict:
    return {
        "environment": {
            "solvents": {
                "schema_version": 1, "base": {"species": "water", "model": "tip3p"},
                "composition_basis": "percent_vv", "cosolvents": [],
            },
            "buffers": {
                "schema_version": 1,
                "items": [{
                    "id": "tris_buffer", "system": "Tris",
                    "total": {"value": 50, "unit": "mM"},
                    "target_ph": 7.5, "ratio_mode": "auto", "confirmed": True,
                    "manual_form_counts": {},
                }],
            },
            "salts": {
                "schema_version": 1,
                "items": [
                    {"id": "physiological_nacl", "salt": "NaCl", "target": {"value": 150, "unit": "mM"}},
                    {"id": "magnesium_chloride", "salt": "MgCl2", "target": {"value": 2, "unit": "mM"}},
                ],
            },
            "ions": {
                "schema_version": 1, "mode": "salts", "direct": [],
                "target_ionic_strength_M": None, "mixture_ratios": {},
                "neutralize": neutralize, "neutralization_strategy": "add_counterions",
                "preferred_positive_counterion": "Na+", "preferred_negative_counterion": "Cl-",
            },
        }
    }


def test_150_mm_nacl_in_1000_nm3_uses_avogadro_conversion() -> None:
    plan = plan_solution_recipe(
        normalize_solution_recipe(_electrolyte_config()),
        PlanningContext(box_volume_nm3=1000, temperature_K=300),
    )
    assert plan.by_id("physiological_nacl").recommended_count == 90
    assert plan.by_id("magnesium_chloride").recommended_count == 1
    chloride = plan.by_id("ion:Cl-")
    assert chloride.final_count == 92
    assert plan.ionic_strength_M > 0.15


def test_single_pka_distribution_matches_henderson_hasselbalch() -> None:
    plan = plan_solution_recipe(
        normalize_solution_recipe(_electrolyte_config()),
        PlanningContext(box_volume_nm3=1000, temperature_K=300),
    )
    acid = plan.buffer_fraction("Tris", "HTris+")
    base = plan.buffer_fraction("Tris", "Tris")
    assert base / acid == pytest.approx(10 ** (7.5 - 8.06))
    assert acid + base == pytest.approx(1.0)


def test_bulk_and_structural_same_species_are_not_conflated() -> None:
    context = PlanningContext(
        box_volume_nm3=1000,
        temperature_K=300,
        existing_species=(
            ExistingSpecies("Na+", 10, "bulk", "coordinates"),
            ExistingSpecies("Na+", 2, "structural", "active_site"),
        ),
        existing_net_charge_e=12,
    )
    plan = plan_solution_recipe(normalize_solution_recipe(_electrolyte_config()), context)
    assert plan.deductions["Na+"] == 10
    assert plan.preserved_structural["Na+"] == 2
    assert plan.by_id("ion:Na+").final_count == 80


def test_counterions_neutralize_the_complete_added_system() -> None:
    context = PlanningContext(box_volume_nm3=1000, temperature_K=300, existing_net_charge_e=3)
    plan = plan_solution_recipe(normalize_solution_recipe(_electrolyte_config()), context)
    assert plan.total_charge_e == 0
    assert sum(count for _, count in plan.added_counterions) > 0


def test_non_neutral_system_is_blocked_when_neutralization_is_disabled() -> None:
    plan = plan_solution_recipe(
        normalize_solution_recipe(_electrolyte_config(neutralize=False)),
        PlanningContext(box_volume_nm3=1000, temperature_K=300, existing_net_charge_e=1),
    )
    assert plan.status == "blocked"
    assert plan.total_charge_e != 0
    assert any("not neutral" in message for message in plan.errors)


def test_ionic_strength_mode_uses_explicit_salt_ratios() -> None:
    config = _electrolyte_config()
    config["environment"]["buffers"]["items"] = []
    for salt in config["environment"]["salts"]["items"]:
        del salt["target"]
    config["environment"]["ions"].update({
        "mode": "ionic_strength",
        "target_ionic_strength_M": 0.15,
        "mixture_ratios": {"physiological_nacl": 1.0, "magnesium_chloride": 0.0},
    })
    plan = plan_solution_recipe(
        normalize_solution_recipe(config),
        PlanningContext(box_volume_nm3=1000, temperature_K=300),
    )
    assert plan.by_id("physiological_nacl").final_count == 90
    assert plan.by_id("magnesium_chloride").final_count == 0
    assert plan.ionic_strength_M == pytest.approx(0.14945, rel=0.02)


def test_multilevel_phosphate_fractions_are_normalized() -> None:
    config = _electrolyte_config()
    config["environment"]["salts"]["items"] = []
    config["environment"]["buffers"]["items"][0].update({
        "id": "phosphate_buffer", "system": "phosphate", "target_ph": 7.4,
    })
    plan = plan_solution_recipe(
        normalize_solution_recipe(config),
        PlanningContext(box_volume_nm3=1000, temperature_K=298.15),
    )
    fractions = [plan.buffer_fraction("phosphate", form) for form in ("H3PO4", "H2PO4-", "HPO4^2-", "PO4^3-")]
    assert sum(fractions) == pytest.approx(1.0)
    assert all(value >= 0 for value in fractions)


def test_manual_buffer_form_counts_replace_the_aggregate_total_consistently() -> None:
    config = _electrolyte_config()
    config["environment"]["salts"]["items"] = []
    config["environment"]["buffers"]["items"][0].update({
        "ratio_mode": "manual", "manual_form_counts": {"HTris+": 2, "Tris": 8},
    })
    plan = plan_solution_recipe(
        normalize_solution_recipe(config),
        PlanningContext(box_volume_nm3=1000, temperature_K=300),
    )
    assert plan.by_id("tris_buffer").final_count == 10
    assert plan.by_id("tris_buffer:HTris+").final_count == 2
    assert plan.by_id("tris_buffer:Tris").final_count == 8


def test_adjust_target_ions_is_review_only() -> None:
    config = _electrolyte_config()
    config["environment"]["ions"]["neutralization_strategy"] = "adjust_target_ions"
    plan = plan_solution_recipe(
        normalize_solution_recipe(config),
        PlanningContext(box_volume_nm3=1000, temperature_K=300, existing_net_charge_e=1),
    )
    assert plan.status == "needs_review"
    assert not plan.added_counterions
