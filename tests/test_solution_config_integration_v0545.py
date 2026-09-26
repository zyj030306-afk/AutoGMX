from copy import deepcopy

import pytest

from workflow.config import (
    deep_merge,
    default_config_path,
    has_multicomponent_solution_schema,
    load_yaml,
    salt_definition,
    solution_definition,
    solution_recipe_definition,
)
from workflow.errors import ConfigurationError


def _new_environment() -> dict:
    return {
        "solvents": {
            "schema_version": 1,
            "base": {"species": "water", "model": "tip3p"},
            "composition_basis": "percent_vv",
            "cosolvents": [{
                "id": "dmso", "species": "DMSO",
                "target": {"value": 5, "unit": "percent_vv"},
            }],
        },
        "buffers": {"schema_version": 1, "items": []},
        "salts": {
            "schema_version": 1,
            "items": [{"id": "nacl", "salt": "NaCl", "target": {"value": 150, "unit": "mM"}}],
        },
        "ions": {
            "schema_version": 1, "mode": "salts", "direct": [],
            "target_ionic_strength_M": None, "mixture_ratios": {},
            "neutralize": True, "neutralization_strategy": "add_counterions",
            "preferred_positive_counterion": "Na+", "preferred_negative_counterion": "Cl-",
        },
    }


def test_new_recipe_adapter_ignores_packaged_legacy_defaults_only() -> None:
    defaults = load_yaml(default_config_path())
    merged = deep_merge(defaults, {"environment": _new_environment()})
    original = deepcopy(merged)

    recipe = solution_recipe_definition(merged)

    assert recipe.solvents.cosolvents[0].species == "DMSO"
    assert recipe.salts[0].salt == "NaCl"
    assert merged == original


def test_old_single_component_accessors_block_new_schema_instead_of_truncating() -> None:
    config = {"environment": _new_environment()}
    assert has_multicomponent_solution_schema(config)
    with pytest.raises(ConfigurationError, match="multi-component"):
        solution_definition(config)
    with pytest.raises(ConfigurationError, match="multi-component"):
        salt_definition(config)


def test_default_config_remains_legacy_and_unchanged() -> None:
    defaults = load_yaml(default_config_path())
    assert not has_multicomponent_solution_schema(defaults)
    assert solution_definition(defaults)["component"] == "NaCl"
    assert salt_definition(defaults)["amount_mM"] == 150
