import pytest

from workflow.components import Component
from workflow.errors import ValidationError
from workflow.structure import find_components_by_id


def _component(identifier: str) -> Component:
    return Component(identifier, identifier, "protein", identifier[-1], [], [], [], 0, 0)


def test_requested_order_for_two_components_is_preserved() -> None:
    components = [_component(f"component_{index}") for index in range(1, 4)]
    selected = find_components_by_id(components, ["component_3", "component_1"])
    assert [item.id for item in selected] == ["component_3", "component_1"]


@pytest.mark.parametrize("requested", [[], ["component_1", "component_1"], ["component_1", "component_2"]])
def test_invalid_selection_is_rejected(requested: list[str]) -> None:
    with pytest.raises(ValidationError):
        find_components_by_id([_component("component_1")], requested)


def test_three_existing_components_are_accepted_in_requested_order() -> None:
    components = [_component(f"component_{index}") for index in range(1, 4)]
    selected = find_components_by_id(
        components, ["component_2", "component_1", "component_3"],
    )
    assert [item.id for item in selected] == ["component_2", "component_1", "component_3"]
