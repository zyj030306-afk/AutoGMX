import pytest

from workflow.components import Component
from workflow.errors import ValidationError
from workflow.pipeline import _validate_component_roles


def _component(identifier: str, kind: str) -> Component:
    return Component(identifier, identifier, kind, "A", ["LIG"], [identifier], [1], 1, 1)


def test_multiple_candidate_ligands_require_explicit_opt_in() -> None:
    selected = [
        _component("protein", "protein"),
        _component("ligand_a", "small-molecule ligand"),
        _component("ligand_b", "small-molecule ligand"),
    ]
    config = {"components": {
        "selected": ["protein", "ligand_a", "ligand_b"],
        "proteins": ["protein"],
        "ligands": ["ligand_a", "ligand_b"],
        "primary_ligand": "ligand_a",
    }}
    with pytest.raises(ValidationError, match="Multiple candidate"):
        _validate_component_roles(selected, config)

    config["components"]["allow_multiple_ligands"] = True
    assert _validate_component_roles(selected, config)["ligands"] == ["ligand_a", "ligand_b"]


def test_ligand_only_roles_are_limited_to_standalone_topology() -> None:
    selected = [_component("ligand_a", "small-molecule ligand")]
    config = {"components": {
        "selected": ["ligand_a"],
        "proteins": [],
        "ligands": ["ligand_a"],
        "primary_ligand": "ligand_a",
        "mode": "ligand-topology",
    }}
    with pytest.raises(ValidationError, match="Protein/Receptor"):
        _validate_component_roles(selected, config)
    assert _validate_component_roles(
        selected, config, allow_ligand_only=True,
    )["proteins"] == []
