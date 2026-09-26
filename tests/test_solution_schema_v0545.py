from copy import deepcopy
from dataclasses import FrozenInstanceError

import pytest

from workflow.errors import ConfigurationError
from workflow.solution_schema import (
    migrate_legacy_solution_recipe,
    normalize_solution_recipe,
    solution_recipe_to_dict,
)


def _new_config() -> dict:
    return {
        "forcefield": {"water": "tip3p"},
        "environment": {
            "ph": 7.4,
            "solvents": {
                "schema_version": 1,
                "base": {"species": "water", "model": "tip3p"},
                "composition_basis": "percent_vv",
                "cosolvents": [
                    {
                        "id": "dmso_bulk",
                        "species": "DMSO",
                        "target": {"value": 5, "unit": "% v/v"},
                        "parameter_status": "missing",
                    }
                ],
            },
            "buffers": {
                "schema_version": 1,
                "items": [
                    {
                        "id": "tris_buffer",
                        "system": "Tris",
                        "total": {"value": 50, "unit": "mM"},
                        "target_ph": 7.5,
                        "ratio_mode": "auto",
                        "confirmed": False,
                        "manual_form_counts": {},
                    }
                ],
            },
            "salts": {
                "schema_version": 1,
                "items": [
                    {
                        "id": "physiological_nacl",
                        "salt": "NaCl",
                        "target": {"value": 150, "unit": "mM"},
                    }
                ],
            },
            "ions": {
                "schema_version": 1,
                "mode": "salts",
                "direct": [],
                "target_ionic_strength_M": None,
                "mixture_ratios": {},
                "neutralize": True,
                "neutralization_strategy": "add_counterions",
                "preferred_positive_counterion": "Na+",
                "preferred_negative_counterion": "Cl-",
            },
        },
    }


def test_new_schema_normalizes_aliases_and_is_immutable() -> None:
    recipe = normalize_solution_recipe(_new_config())
    assert recipe.solvents.cosolvents[0].target.unit == "percent_vv"
    assert recipe.ions.mode == "salts"
    with pytest.raises(FrozenInstanceError):
        recipe.provenance = "changed"  # type: ignore[misc]


def test_new_schema_round_trip_is_stable() -> None:
    recipe = normalize_solution_recipe(_new_config())
    serialized = solution_recipe_to_dict(recipe)
    assert normalize_solution_recipe({"environment": serialized}) == recipe


def test_legacy_nacl_and_dmso_migrate_without_mutation() -> None:
    config = {
        "forcefield": {"water": "tip3p"},
        "environment": {
            "ph": 7.4,
            "solution": {
                "category": "organic-solvent",
                "component": "DMSO",
                "amount": 5,
                "unit": "% v/v",
                "incorporation": "automatic-reviewed",
                "itp": "dmso.itp",
                "gro": "dmso.gro",
            },
            "salt": {"component": "NaCl", "amount_mM": 150, "neutralize": True},
            "buffer": {"name": "Tris", "concentration_mM": 50, "explicit": False},
        },
    }
    original = deepcopy(config)
    recipe = migrate_legacy_solution_recipe(config)

    assert config == original
    assert recipe.provenance == "legacy_migration"
    assert recipe.solvents.cosolvents[0].species == "DMSO"
    assert recipe.salts[0].salt == "NaCl"
    assert recipe.buffers[0].record_only is True


def test_legacy_custom_molecular_ion_and_bulk_salt_are_both_preserved_for_review() -> None:
    config = {
        "environment": {
            "solution": {
                "category": "ion", "component": "CUSTOM+", "amount": 25, "unit": "mM",
            },
            "salt": {"component": "NaCl", "amount_mM": 150, "neutralize": True},
        }
    }
    recipe = migrate_legacy_solution_recipe(config)
    assert {item.salt for item in recipe.salts} == {"CUSTOM+", "NaCl"}
    assert recipe.ions.direct == ()
    assert any("preserved" in warning for warning in recipe.warnings)


def test_new_and_legacy_conflict_requires_explicit_replacement() -> None:
    config = _new_config()
    config["environment"]["solution"] = {
        "category": "organic-solvent", "component": "glycerol",
        "amount": 5, "unit": "% v/v",
    }
    with pytest.raises(ConfigurationError, match="replaces_legacy"):
        normalize_solution_recipe(config)

    config["environment"]["solvents"]["cosolvents"][0]["replaces_legacy"] = True
    assert normalize_solution_recipe(config).solvents.cosolvents[0].species == "DMSO"


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("solvents", "cosolvents", 0, "target", "value"), -1, "non-negative"),
        (("solvents", "cosolvents", 0, "target", "value"), float("nan"), "finite"),
        (("solvents", "cosolvents", 0, "target", "unit"), "percent", "unit"),
    ],
)
def test_invalid_target_values_have_field_specific_errors(path: tuple, value: object, message: str) -> None:
    config = _new_config()
    node: object = config["environment"]
    for key in path[:-1]:
        node = node[key]  # type: ignore[index]
    node[path[-1]] = value  # type: ignore[index]
    with pytest.raises(ConfigurationError, match=message):
        normalize_solution_recipe(config)


def test_count_must_be_an_integer() -> None:
    config = _new_config()
    target = config["environment"]["salts"]["items"][0]["target"]
    target.update({"value": 1.5, "unit": "count"})
    with pytest.raises(ConfigurationError, match="integer"):
        normalize_solution_recipe(config)


def test_duplicate_ids_and_inactive_ion_fields_are_rejected() -> None:
    config = _new_config()
    duplicate = deepcopy(config["environment"]["salts"]["items"][0])
    config["environment"]["salts"]["items"].append(duplicate)
    with pytest.raises(ConfigurationError, match="duplicate"):
        normalize_solution_recipe(config)

    config = _new_config()
    config["environment"]["ions"]["direct"] = [
        {"id": "extra_chloride", "species": "Cl-", "target": {"value": 1, "unit": "count"}}
    ]
    with pytest.raises(ConfigurationError, match="inactive"):
        normalize_solution_recipe(config)


def test_direct_and_ionic_strength_modes_have_explicit_shapes() -> None:
    direct_config = _new_config()
    direct_config["environment"]["salts"]["items"] = []
    direct_config["environment"]["ions"].update({
        "mode": "direct",
        "direct": [{"id": "chloride", "species": "Cl-", "target": {"value": 2, "unit": "count"}}],
    })
    assert normalize_solution_recipe(direct_config).ions.direct[0].species == "Cl-"

    strength_config = _new_config()
    del strength_config["environment"]["salts"]["items"][0]["target"]
    strength_config["environment"]["ions"].update({
        "mode": "ionic_strength",
        "target_ionic_strength_M": 0.15,
        "mixture_ratios": {"physiological_nacl": 1.0},
    })
    recipe = normalize_solution_recipe(strength_config)
    assert recipe.ions.mixture_ratios == (("physiological_nacl", 1.0),)


def test_mixed_cosolvent_composition_bases_are_rejected() -> None:
    config = _new_config()
    config["environment"]["solvents"]["cosolvents"].append({
        "id": "glycerol_bulk",
        "species": "glycerol",
        "target": {"value": 2, "unit": "% w/w"},
    })
    with pytest.raises(ConfigurationError, match="composition basis"):
        normalize_solution_recipe(config)
