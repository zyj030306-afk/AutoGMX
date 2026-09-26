from pathlib import Path

import pytest

from workflow.charge import (
    attach_component_atom_ranges, estimate_component_charge,
    parse_topology_molecule_charges, resolve_component_topology_charges,
)
from workflow.components import AtomRecord, Component


def _atom(index: int, resname: str) -> AtomRecord:
    return AtomRecord(index, "ATOM", index + 1, "CA", "", resname, "A", str(index + 1), 0, 0, 0, "C", "")


def _component(identifier: str, kind: str, indices: list[int], chain: str) -> Component:
    return Component(identifier, identifier, kind, chain, [], [], indices, len(indices), 1)


def test_unknown_small_molecule_charge_stays_pending() -> None:
    result = estimate_component_charge([_atom(0, "LIG")], _component("c1", "small-molecule ligand", [0], "G"))
    assert result.net_charge is None
    assert result.status == "pending"


def test_exact_topology_charges_map_to_more_than_two_components(tmp_path: Path) -> None:
    topol = tmp_path / "topol.top"
    topol.write_text(
        "[ moleculetype ]\nProtein_chain_A 3\n[ atoms ]\n1 C 1 ALA C 1 0.0 12\n"
        "[ moleculetype ]\nProtein_chain_B 3\n[ atoms ]\n1 C 1 ASP C 1 -1.0 12\n"
        "[ moleculetype ]\nL01 3\n[ atoms ]\n1 C 1 LIG C 1 1.0 12\n"
        "[ system ]\ntest\n[ molecules ]\nProtein_chain_A 1\nProtein_chain_B 1\nL01 1\n",
        encoding="utf-8",
    )
    selected = [
        _component("component_1", "protein", [0], "A"),
        _component("component_2", "protein", [1], "B"),
        _component("component_3", "small-molecule ligand", [2], "G"),
    ]
    molecule_charges = parse_topology_molecule_charges(topol)
    mapped = resolve_component_topology_charges(
        selected, molecule_charges,
        [{"component_id": "component_3", "molecule_name": "L01", "net_charge": 1.0}],
    )
    assert [item["net_charge_e"] for item in mapped] == pytest.approx([0, -1, 1])
    attach_component_atom_ranges(mapped, topol)
    assert [(item["atom_start"], item["atom_end"]) for item in mapped] == [(1, 1), (2, 2), (3, 3)]
