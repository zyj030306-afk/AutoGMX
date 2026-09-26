from pathlib import Path
import unittest

from workflow.components import (
    Component,
    automatic_receptor_components,
    default_selected_ligand_ids,
    identify_components,
    ligand_candidate_components,
    selectable_components,
)
from workflow.structure import find_components_by_id, validate_structure


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "two_peptide_complex.pdb"


class ComponentTests(unittest.TestCase):
    def test_pdb_component_recognition(self) -> None:
        atoms, components = identify_components(EXAMPLE)
        self.assertEqual(len(atoms), 30)
        self.assertEqual(len(components), 2)
        self.assertEqual([item.kind for item in components], ["protein", "protein"])
        self.assertEqual([item.chain for item in components], ["A", "B"])
        self.assertEqual([item.atom_count for item in components], [15, 15])

    def test_two_distinct_component_selection(self) -> None:
        _atoms, components = identify_components(EXAMPLE)
        chosen = find_components_by_id(components, ["component_1", "component_2"])
        self.assertEqual(len(chosen), 2)
        with self.assertRaises(Exception):
            find_components_by_id(components, ["component_1", "component_1"])

    def test_any_number_of_distinct_components_can_be_selected(self) -> None:
        _atoms, components = identify_components(EXAMPLE)
        self.assertEqual(
            [item.id for item in find_components_by_id(components, ["component_1"])],
            ["component_1"],
        )
        third = type(components[0])(**{**components[0].__dict__, "id": "component_3", "label": "Extra chain"})
        self.assertEqual(
            [item.id for item in find_components_by_id(
                [*components, third], ["component_1", "component_2", "component_3"],
            )],
            ["component_1", "component_2", "component_3"],
        )

    def test_structure_validation_passes_minimal_coordinates(self) -> None:
        _atoms, components = identify_components(EXAMPLE)
        report = validate_structure(EXAMPLE, components)
        blocking = [item for item in report["issues"] if item["level"] in {"ERROR", "FATAL"}]
        self.assertEqual(blocking, [])

    def test_selectable_components(self) -> None:
        _atoms, components = identify_components(EXAMPLE)
        self.assertEqual(len(selectable_components(components)), 2)

    def test_streamlined_role_helpers_keep_all_receptors_and_only_nonpolymers(self) -> None:
        _atoms, proteins = identify_components(EXAMPLE)
        ligand = Component(
            "ligand", "Ligand LIG", "small-molecule ligand", "L",
            ["LIG"], ["1"], [31], 1, 1,
        )
        water = Component(
            "water", "Water", "water", "W", ["HOH"], ["1"], [32], 1, 1,
        )
        components = [*proteins, ligand, water]
        self.assertEqual(
            [item.id for item in automatic_receptor_components(components)],
            ["component_1", "component_2"],
        )
        self.assertEqual(
            [item.id for item in ligand_candidate_components(components)],
            ["ligand"],
        )

    def test_default_selection_contains_all_and_only_small_molecule_ligands(self) -> None:
        components = [
            Component("protein", "Protein", "protein", "A", ["ALA"], ["1"], [1], 1, 1),
            Component(
                "ligand_a", "Ligand A", "small-molecule ligand", "L",
                ["L01"], ["1"], [2], 1, 1,
            ),
            Component("cofactor", "HEM", "cofactor", "H", ["HEM"], ["1"], [3], 1, 1),
            Component(
                "ligand_b", "Ligand B", "small-molecule ligand", "M",
                ["L02"], ["1"], [4], 1, 1,
            ),
            Component("water", "Water", "water", "W", ["HOH"], ["1"], [5], 1, 1),
            Component("ion", "Zinc", "ion", "Z", ["ZN"], ["1"], [6], 1, 1),
            Component(
                "buffer", "HEPES", "buffer/additive", "B", ["HEP"], ["1"], [7], 1, 1,
            ),
            Component(
                "nucleic", "DNA", "nucleic acid", "D", ["DA"], ["1"], [8], 1, 1,
            ),
        ]
        self.assertEqual(
            default_selected_ligand_ids(components),
            ["ligand_a", "ligand_b"],
        )
        self.assertEqual(
            [item.id for item in ligand_candidate_components(components)],
            ["ligand_a", "cofactor", "ligand_b"],
        )


if __name__ == "__main__":
    unittest.main()
