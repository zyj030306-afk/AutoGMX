from __future__ import annotations

from pathlib import Path

from analysis.selection_identity import build_selection_identity, validate_selection_identity
from analysis.scientific_report import build_figure_metadata
from analysis.standalone import AnalysisInputs, write_augmented_analysis_index
from workflow.system_builder import (
    build_project_analysis_atom_groups, read_index_atom_groups, write_analysis_index,
)


def _gro(path: Path) -> Path:
    rows = [
        (1, "ALA", "CA", 1, 0.00),
        (1, "ALA", "CB", 2, 0.10),
        (2, "HEM", "FE", 3, 0.20),
        (2, "HEM", "C1", 4, 0.25),
        (3, "LIA", "C1", 5, 0.30),
        (4, "LIB", "C1", 6, 0.35),
        (5, "SOL", "OW", 7, 0.50),
        (6, "NA", "NA", 8, 0.60),
    ]
    path.write_text(
        "identity fixture\n8\n"
        + "\n".join(
            f"{resid:5d}{resname:<5s}{atom:>5s}{serial:5d}"
            f"{x:8.3f}{0.0:8.3f}{0.0:8.3f}"
            for resid, resname, atom, serial, x in rows
        )
        + "\n   3.0   3.0   3.0\n",
        encoding="ascii",
    )
    return path


def _index(tmp_path: Path) -> Path:
    path = tmp_path / "index.ndx"
    write_analysis_index(
        _gro(tmp_path / "system.gro"), path,
        extra_residue_groups={"Ligand_A": ["LIA"], "Ligand_B": ["LIB"]},
        extra_atom_groups={"SASA_Bound_Components": [3, 4]},
        complex_ligand_residue_names=["LIA"],
    )
    return path


def test_index_materializes_backward_compatible_complex_taxonomy(tmp_path: Path) -> None:
    index = _index(tmp_path)
    groups = read_index_atom_groups(index)
    assert set(groups["Complex"]) == {1, 2, 5}
    assert set(groups["Primary_Ligand"]) == {5}
    assert set(groups["Selected_Complex"]) == {1, 2, 5, 6}
    assert set(groups["Molecular_Complex"]) == {1, 2, 3, 4, 5, 6}
    assert 7 not in groups["Molecular_Complex"]  # bulk water
    assert 8 not in groups["Molecular_Complex"]  # bulk ion


def test_selection_identity_hashes_actual_membership_and_component_roles(tmp_path: Path) -> None:
    index = _index(tmp_path)
    expected = {
        "Complex": ("legacy_complex_primary_ligand", 3),
        "Selected_Complex": ("selected_complex", 4),
        "Molecular_Complex": ("molecular_complex", 6),
    }
    for group, (semantic_type, count) in expected.items():
        identity = build_selection_identity(index, group)
        assert identity["status"] == "VALID"
        assert identity["semantic_type"] == semantic_type
        assert identity["atom_count"] == count
        assert identity["membership_sha256"]
        assert validate_selection_identity(identity)["status"] == "VALID"


def test_selection_identity_rejects_tampered_index_or_reported_hash(tmp_path: Path) -> None:
    index = _index(tmp_path)
    identity = build_selection_identity(index, "Complex")
    corrupted = dict(identity, membership_sha256="0" * 64)
    assert validate_selection_identity(corrupted)["code"] == "SELECTION_IDENTITY_MISMATCH"

    text = index.read_text(encoding="ascii").replace("[ Complex ]\n1 2 5", "[ Complex ]\n1 2 6")
    index.write_text(text, encoding="ascii")
    assert validate_selection_identity(identity)["code"] == "SELECTION_IDENTITY_MISMATCH"


def test_complex_figure_reports_primary_ligand_membership_only(tmp_path: Path) -> None:
    index = _index(tmp_path)
    identity = build_selection_identity(index, "Complex")
    figure = build_figure_metadata(
        {
            "source": str(tmp_path / "gyration" / "complex.xvg"),
            "kind": "timeseries",
            "provenance": {
                "analysis": "gyration",
                "object_a": {
                    "name": "Complex", "role": "complex", "group": "Complex",
                    "selection_identity": identity,
                },
                "selection": {"measure": "Complex"},
                "metric": "mass-weighted radius of gyration",
            },
        },
        report_context={
            "receptor_group": "Protein",
            "receptor_component_ids": ["PROTEIN_1"],
            "ligand_groups": ["Ligand_A", "Ligand_B"],
            "ligand_component_ids": {"Ligand_A": "LIG_A", "Ligand_B": "LIG_B"},
        },
    )
    assert figure["objects"][0]["selection_semantic_type"] == "legacy_complex_primary_ligand"
    assert figure["objects"][0]["component_id"] == "PROTEIN_1, LIG_A"
    assert figure["objects"][0]["selection_membership_sha256"] == identity["membership_sha256"]
    assert "index_path" not in figure["objects"][0]["selection_identity"]


def test_project_topology_groups_keep_complex_selected_and_molecular_members_distinct(tmp_path: Path) -> None:
    coordinates = _gro(tmp_path / "system.gro")
    components = [
        {"component_id": "PROTEIN_1", "component_kind": "protein", "atom_start": 1, "atom_end": 2},
        {"component_id": "HEME_1", "component_kind": "cofactor", "atom_start": 3, "atom_end": 4},
        {"component_id": "LIG_A", "component_kind": "ligand", "atom_start": 5, "atom_end": 5},
        {"component_id": "LIG_B", "component_kind": "ligand", "atom_start": 6, "atom_end": 6},
    ]
    config = {"components": {
        "proteins": ["PROTEIN_1"], "ligands": ["LIG_A", "LIG_B"],
        "primary_ligand": "LIG_A",
    }}
    final_atoms = [
        {"name": name}
        for name in ("CA", "C", "FE", "C1", "C1", "C1", "OW", "NA")
    ]
    extras = build_project_analysis_atom_groups(
        config, {"component_charges": components}, final_atoms,
    )
    index = tmp_path / "project_index.ndx"
    write_analysis_index(coordinates, index, extra_atom_groups=extras, allow_empty_solvent=True)
    groups = read_index_atom_groups(index)
    assert set(groups["Complex"]) == {1, 2, 5}
    assert set(groups["Selected_Complex"]) == {1, 2, 5, 6}
    assert set(groups["Molecular_Complex"]) == {1, 2, 3, 4, 5, 6}
    assert build_selection_identity(index, "Complex")["semantic_type"] == "legacy_complex_primary_ligand"


def test_standalone_index_keeps_primary_complex_and_assembles_bound_cofactor(tmp_path: Path) -> None:
    coordinates = _gro(tmp_path / "system.gro")
    supplied_index = tmp_path / "components.ndx"
    supplied_index.write_text("[ SASA_Bound_Components ]\n3 4\n", encoding="ascii")
    inputs = AnalysisInputs(
        coordinates=coordinates, index=supplied_index,
        ligand_resnames=["LIA", "LIB"], primary_ligand_resname="LIA",
    )
    output_index = tmp_path / "analysis_index.ndx"
    write_augmented_analysis_index(
        inputs, coordinates, output_index, allow_empty_solvent=True,
    )
    groups = read_index_atom_groups(output_index)
    assert set(groups["Complex"]) == {1, 2, 5}
    assert set(groups["Selected_Complex"]) == {1, 2, 5, 6}
    assert set(groups["Molecular_Complex"]) == {1, 2, 3, 4, 5, 6}
