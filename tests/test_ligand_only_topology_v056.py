import pytest

from workflow.config import (
    default_config_path,
    load_yaml,
    selected_component_role_lists,
    validate_config,
)
from workflow.errors import ConfigurationError


def _ligand_only_config() -> dict:
    config = load_yaml(default_config_path())
    config["components"].update({
        "selected": ["component_1"],
        "proteins": [],
        "ligands": ["component_1"],
        "protein": None,
        "ligand": "component_1",
        "primary_ligand": "component_1",
        "mode": "ligand-topology",
        "component_1": "component_1",
        "component_2": None,
    })
    return config


def test_explicit_empty_protein_list_is_not_replaced_by_legacy_fallback() -> None:
    roles = selected_component_role_lists(_ligand_only_config())
    assert roles == {"proteins": [], "ligands": ["component_1"]}


def test_ligand_only_configuration_is_valid_for_topology_scope() -> None:
    validate_config(
        _ligand_only_config(), require_files=False, validation_scope="topology",
    )


def test_ligand_only_configuration_is_rejected_for_full_md() -> None:
    with pytest.raises(ConfigurationError, match="protein/receptor"):
        validate_config(
            _ligand_only_config(), require_files=False, validation_scope="full",
        )
