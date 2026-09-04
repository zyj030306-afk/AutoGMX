"""Scientific geometry for the live VMD simulation-box preview."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from workflow.box_preview import (
    evaluate_containment,
    gromacs_box_vectors,
    gro_box_vectors,
    matrix_volume_nm3,
    measured_box_preview,
    planned_box_preview,
    read_gro_preview,
    render_preview_pdb,
)
from workflow.components import AtomRecord, Component


def _solute() -> tuple[list[AtomRecord], list[Component]]:
    atoms = [
        AtomRecord(0, "ATOM", 1, "CA", "", "ALA", "A", "1", -5.0, -4.0, -3.0, "C"),
        AtomRecord(1, "ATOM", 2, "CB", "", "ALA", "A", "1", 5.0, 4.0, 3.0, "C"),
        AtomRecord(2, "HETATM", 3, "C1", "", "LIG", "L", "2", 1.0, 0.0, 0.0, "C"),
    ]
    components = [
        Component("protein", "Protein A", "protein", "A", ["ALA"], ["1"], [0, 1], 2, 1),
        Component("ligand", "LIG", "small-molecule ligand", "L", ["LIG"], ["2"], [2], 1, 1),
    ]
    return atoms, components


def test_official_gromacs_box_volume_ratios() -> None:
    extents = (6.0, 5.0, 4.0)
    distance = 2.0
    d = math.sqrt(sum(value * value for value in extents)) + 2 * distance
    cube = gromacs_box_vectors("cubic", extents, distance)
    dodeca = gromacs_box_vectors("dodecahedron", extents, distance)
    octa = gromacs_box_vectors("octahedron", extents, distance)
    assert matrix_volume_nm3(cube) == pytest.approx(d**3)
    assert matrix_volume_nm3(dodeca) / d**3 == pytest.approx(math.sqrt(2) / 2)
    assert matrix_volume_nm3(octa) / d**3 == pytest.approx(4 * math.sqrt(3) / 9)


def test_fractional_containment_counts_outside_atoms() -> None:
    vectors = ((4.0, 0.0, 0.0), (0.0, 4.0, 0.0), (0.0, 0.0, 4.0))
    result = evaluate_containment(
        ((1.0, 1.0, 1.0), (3.0, 3.0, 3.0), (4.01, 2.0, 2.0)),
        origin_nm=(0.0, 0.0, 0.0),
        vectors_nm=vectors,
    )
    assert result.atom_count == 3
    assert result.outside_atom_count == 1
    assert not result.inside
    assert result.minimum_face_distance_nm < 0


@pytest.mark.parametrize("box_type", ["cubic", "dodecahedron", "octahedron", "triclinic"])
def test_planned_box_contains_all_selected_solute(box_type: str) -> None:
    atoms, components = _solute()
    state = planned_box_preview(
        atoms, components, ["protein", "ligand"],
        box_type=box_type, distance_nm=1.2,
    )
    assert state.box_type == box_type
    assert state.source == "planned"
    assert state.atom_count == 3
    assert state.outside_atom_count == 0
    assert state.inside
    assert state.minimum_face_distance_nm >= 0
    assert state.volume_nm3 == pytest.approx(matrix_volume_nm3(state.vectors_nm))


def test_render_preview_pdb_contains_only_selected_components() -> None:
    atoms, components = _solute()
    text = render_preview_pdb(atoms, components, ["protein"])
    assert text.count("\n") == 3
    assert " ALA " in text
    assert " LIG " not in text
    assert text.endswith("END\n")


def test_read_gro_preview_parses_nine_component_box(tmp_path: Path) -> None:
    gro = tmp_path / "boxed.gro"
    gro.write_text(
        "preview\n1\n"
        "    1ALA     CA    1   0.100   0.200   0.300\n"
        "4.0 3.0 2.0 0.0 0.0 0.5 0.0 0.25 0.125\n",
        encoding="utf-8",
    )
    coordinates, vectors = read_gro_preview(gro)
    assert coordinates == ((0.1, 0.2, 0.3),)
    assert vectors == ((4.0, 0.0, 0.0), (0.5, 3.0, 0.0), (0.25, 0.125, 2.0))
    assert gro_box_vectors([4.0, 3.0, 2.0]) == (
        (4.0, 0.0, 0.0), (0.0, 3.0, 0.0), (0.0, 0.0, 2.0),
    )


def test_invalid_box_geometry_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported"):
        gromacs_box_vectors("sphere", (1.0, 1.0, 1.0), 1.2)
    with pytest.raises(ValueError, match="non-negative"):
        gromacs_box_vectors("cubic", (1.0, 1.0, 1.0), -0.1)
    with pytest.raises(ValueError, match="zero volume"):
        evaluate_containment(
            ((0.0, 0.0, 0.0),),
            origin_nm=(0.0, 0.0, 0.0),
            vectors_nm=((1.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
        )


def test_measured_preview_uses_unsolvated_boxed_gro(tmp_path: Path) -> None:
    project = tmp_path / "project"
    boxed = project / ".preflight" / "box_preview" / "fixture" / "dodecahedron_boxed.gro"
    boxed.parent.mkdir(parents=True)
    boxed.write_text(
        "boxed\n1\n"
        "    1ALA     CA    1   1.000   1.000   1.000\n"
        "4.0 4.0 2.828427 0 0 0 0 2.0 2.0\n",
        encoding="utf-8",
    )
    report = project / "reports" / "box_comparison.json"
    report.parent.mkdir(parents=True)
    report.write_text(json.dumps({
        "candidates": [{
            "type": "dodecahedron",
            "measurement_status": "measured",
            "preview_boxed_coordinates": str(boxed),
        }],
    }), encoding="utf-8")
    state, pdb_text = measured_box_preview(report, "dodecahedron")
    assert state.source == "actual"
    assert state.atom_count == 1 and state.inside
    assert state.box_type == "dodecahedron"
    assert " CA " in pdb_text and " ALA " in pdb_text


def test_measured_preview_rejects_coordinate_path_outside_preflight(tmp_path: Path) -> None:
    project = tmp_path / "project"
    escaped = tmp_path / "outside.gro"
    escaped.write_text("bad\n0\n1 1 1\n", encoding="utf-8")
    report = project / "reports" / "box_comparison.json"
    report.parent.mkdir(parents=True)
    report.write_text(json.dumps({
        "candidates": [{
            "type": "cubic",
            "measurement_status": "measured",
            "preview_boxed_coordinates": str(escaped),
        }],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="outside|escaped"):
        measured_box_preview(report, "cubic")
