"""Ligand pose RMSD must measure heavy atoms, not hydrogens (spec §28, §66)."""
from __future__ import annotations

from pathlib import Path

import pytest

from analysis.standard import legacy_ligand_group_names
from workflow.system_builder import (
    build_project_analysis_atom_groups,
    is_hydrogen_atom_name,
    write_analysis_index,
)


@pytest.mark.parametrize("name,expected", [
    ("H", True), ("HA", True), ("1H", True), ("1HG1", True), ("HZ3", True),
    ("hb", True),
    ("C", False), ("CA", False), ("O", False), ("N", False), ("SG", False),
    ("FE", False), ("ZN", False), ("CL", False), ("NA", False),
])
def test_hydrogen_name_convention(name, expected):
    assert is_hydrogen_atom_name(name) is expected


def _protein_with_ligand(tmp_path: Path) -> tuple[Path, list[dict]]:
    atoms = [
        # resname, name
        ("ALA", "N"), ("ALA", "CA"), ("ALA", "C"), ("ALA", "O"), ("ALA", "HA"),
        ("L01", "C1"), ("L01", "C2"), ("L01", "H1"), ("L01", "H2"), ("L01", "O1"),
    ]
    lines = ["test system", str(len(atoms))]
    for index, (resname, name) in enumerate(atoms, 1):
        lines.append(
            f"{1:>5}{resname:<5}{name:>5}{index:>5}"
            f"{0.1 * index:8.3f}{0.0:8.3f}{0.0:8.3f}"
        )
    lines.append("   5.00000   5.00000   5.00000")
    gro = tmp_path / "system.gro"
    gro.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return gro, atoms


def test_write_analysis_index_adds_heavy_companion_group(tmp_path):
    gro, _ = _protein_with_ligand(tmp_path)
    index = tmp_path / "index.ndx"
    groups = write_analysis_index(
        gro, index,
        extra_residue_groups={"Ligand_L01": ["L01"]},
        allow_empty_solvent=True,
    )
    assert groups.get("Ligand_L01") is not None
    assert groups.get("Ligand_L01_Heavy") is not None
    body = index.read_text(encoding="utf-8")
    heavy_block = body.split("[ Ligand_L01_Heavy ]")[1].split("[")[0]
    assert set(heavy_block.split()) == {"6", "7", "10"}  # C1, C2, O1


def test_project_analysis_groups_expose_component_and_aggregate_heavy():
    final_atoms = [
        {"name": "N", "resname": "ALA"},
        {"name": "CA", "resname": "ALA"},
        {"name": "C1", "resname": "L01"},
        {"name": "H1", "resname": "L01"},
        {"name": "O1", "resname": "L01"},
        {"name": "H2", "resname": "L01"},
    ]
    topology_metadata = {"component_charges": [
        {"component_id": "component_1", "atom_start": 1, "atom_end": 2},
        {"component_id": "component_2", "atom_start": 3, "atom_end": 6},
    ]}
    config = {
        "components": {"proteins": ["component_1"], "ligands": ["component_2"]},
        "ligand": {"primary": "component_2"},
    }
    groups = build_project_analysis_atom_groups(config, topology_metadata, final_atoms)
    assert groups["Ligand_Component_1"] == [3, 4, 5, 6]
    assert groups["Ligand_Component_1_Heavy"] == [3, 5]
    assert groups["Ligand_Heavy"] == [3, 5]


def test_heavy_groups_are_never_mistaken_for_extra_ligands():
    groups = {
        "Ligand": 3, "Ligand_Heavy": 4,
        "Ligand_Component_1": 5, "Ligand_Component_1_Heavy": 6,
        "Ligand_L01": 7, "Ligand_L01_Heavy": 8,
        "Protein": 9,
    }
    assert legacy_ligand_group_names(groups) == ["Ligand_L01"]


def test_ligand_rmsd_prefers_the_heavy_group_and_reports_it():
    import inspect
    import analysis.standard as standard

    source = inspect.getsource(standard.run_standard_analyses)
    assert 'heavy_group = f"{ligand_group}_Heavy"' in source
    assert "groups.get(heavy_group) is not None else ligand_group" in source


def test_report_maps_heavy_selection_to_the_ligand_component():
    from analysis.scientific_report import analyze_figure
    from test_figure_reporting_v0533 import _context, _xvg

    import tempfile

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        source = _xvg(
            tmp / "rmsd" / "ligand_l01_after_protein_fit.xvg",
            [(i * 1000.0, 0.2 + i * 0.002) for i in range(20)],
            title="Ligand RMSD", xlabel="Time (ps)", ylabel="RMSD (nm)",
        )
        analysis = analyze_figure({
            "source": str(source),
            "kind": "timeseries",
            "_report_context": _context(),
            "provenance": {
                "metric": "least-squares-fitted root-mean-square displacement",
                "unit": "nm",
                "selection": {"measure": "Ligand_L01_Heavy", "fit": "Backbone"},
                "fit": {"group": "Backbone"},
                "reference": "effective trajectory frame[0]; dataset-local",
                "object_a": {"name": "Ligand_L01_Heavy", "role": "ligand",
                             "group": "Ligand_L01_Heavy", "selection": "Ligand_L01_Heavy"},
                "object_b": {"name": "Ligand_L01_Heavy", "role": "reference-structure",
                             "group": "Ligand_L01_Heavy", "selection": "Ligand_L01_Heavy"},
            },
        })
        metadata = analysis["figure_metadata"]
        assert metadata["object_a"]["component_id"] == "component_2"
        assert metadata["object_a"]["heavy_atoms_only"] is True
        assert "L01" in metadata["object_a"]["name"]
