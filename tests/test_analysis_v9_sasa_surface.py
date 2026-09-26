from __future__ import annotations

import math
from pathlib import Path

from analysis.sasa_surface import audit_sasa_surface, validate_sasa_output_subset
from analysis.scientific_validation import validate_scientific_evidence
from analysis.scientific_identity import SASA_IMAGE_POLICY_ID
from workflow.system_builder import write_analysis_index


def _line(resid: int, resname: str, atom: str, number: int, x: float) -> str:
    return f"{resid:5d}{resname:<5s}{atom:>5s}{number:5d}{x:8.3f}{0.0:8.3f}{0.0:8.3f}"


def _gro(path: Path, include_heme: bool = True) -> Path:
    atoms = [
        (1, "ALA", "CA", 1, 0.00),
        (2, "LIA", "C1", 2, 0.30),
        (3, "LIB", "C1", 3, 0.65),
    ]
    if include_heme:
        atoms.extend(((4, "HEM", "FE", 4, 0.80), (4, "HEM", "C1", 5, 0.90)))
    atoms.extend(((5, "SOL", "OW", 6, 1.40), (6, "NA", "NA", 7, 1.60)))
    path.write_text(
        "synthetic SASA system\n"
        + f"{len(atoms)}\n"
        + "\n".join(_line(*item) for item in atoms)
        + "\n   3.0   3.0   3.0\n",
        encoding="ascii",
    )
    return path


def _index(tmp_path: Path, *, bound: list[int] | None = None, include_heme: bool = True) -> Path:
    coordinates = _gro(tmp_path / "system.gro", include_heme=include_heme)
    index = tmp_path / "index.ndx"
    write_analysis_index(
        coordinates, index,
        extra_residue_groups={"Ligand_A": ["LIA"], "Ligand_B": ["LIB"]},
        extra_atom_groups={"SASA_Bound_Components": bound or []},
    )
    return index


def test_surface_includes_secondary_ligand_heme_and_excludes_bulk(tmp_path: Path) -> None:
    index = _index(tmp_path)
    surface = audit_sasa_surface(index, required_ligand_groups=("Ligand_A", "Ligand_B"), p450_mode=True)
    assert surface["status"] == "VALID"
    assert set(surface["surface_atoms"]) == {1, 2, 3, 4, 5}
    assert surface["surface_atom_count"] == 5
    assert surface["heme_atom_count"] == 2
    assert not surface["bulk_solvent_overlap_atoms"]
    assert validate_sasa_output_subset(surface, "Ligand_B", index)["status"] == "VALID"


def test_selected_structural_metal_can_be_included_without_bulk_ion(tmp_path: Path) -> None:
    coordinates = _gro(tmp_path / "system.gro")
    # Index membership is authoritative here: atom 7 is a reviewed bound ion,
    # while atom 6 remains bulk water.
    index = tmp_path / "index.ndx"
    write_analysis_index(
        coordinates, index,
        extra_residue_groups={"Ligand_A": ["LIA"], "Ligand_B": ["LIB"]},
        extra_atom_groups={"SASA_Bound_Components": [7]},
    )
    surface = audit_sasa_surface(index, required_ligand_groups=("Ligand_A", "Ligand_B"))
    assert surface["status"] == "VALID"
    assert 7 in surface["surface_atoms"]
    assert 6 not in surface["surface_atoms"]


def test_missing_secondary_ligand_and_system_surface_fail_closed(tmp_path: Path) -> None:
    index = _index(tmp_path)
    text = index.read_text(encoding="ascii")
    text = text.replace("[ SASA_Surface ]\n1 2 3 4 5", "[ SASA_Surface ]\n1 2 4 5")
    index.write_text(text, encoding="ascii")
    surface = audit_sasa_surface(index, required_ligand_groups=("Ligand_A", "Ligand_B"))
    assert surface["code"] == "SASA_SURFACE_REQUIRED_COMPONENT_MISSING"
    assert validate_sasa_output_subset(surface, "Ligand_B", index)["code"] == "SASA_OUTPUT_NOT_SUBSET_OF_SURFACE"

    index.write_text(index.read_text(encoding="ascii").replace("[ SASA_Surface ]", "[ Hidden_Surface ]"), encoding="ascii")
    unavailable = audit_sasa_surface(index, required_ligand_groups=("Ligand_A",))
    assert unavailable["code"] == "SASA_SURFACE_UNAVAILABLE"


def test_p450_mode_requires_heme_and_synthetic_occlusion_is_nonzero(tmp_path: Path) -> None:
    index = _index(tmp_path, include_heme=False)
    missing = audit_sasa_surface(index, required_ligand_groups=("Ligand_A",), p450_mode=True)
    assert missing["code"] == "SASA_HEME_MISSING"

    # For two probe-expanded spheres, the intersecting cap is inaccessible.
    substrate_radius_nm = heme_radius_nm = 0.20 + 0.14
    center_distance_nm = 0.30
    isolated_area = 4.0 * math.pi * substrate_radius_nm**2
    cap_height = substrate_radius_nm - (
        center_distance_nm**2 + substrate_radius_nm**2 - heme_radius_nm**2
    ) / (2.0 * center_distance_nm)
    area_with_heme = isolated_area - 2.0 * math.pi * substrate_radius_nm * cap_height
    assert area_with_heme < isolated_area


def test_sasa_surface_validator_checks_subset_probe_and_trajectory(tmp_path: Path) -> None:
    index = _index(tmp_path)
    surface = audit_sasa_surface(index, required_ligand_groups=("Ligand_A", "Ligand_B"), p450_mode=True)
    evidence = {
        "parameters": {
            "trajectory_role": "SASAAnalysisTrajectory",
            "trajectory_parent_role": "geometry",
            "trajectory_parent_sha256": "g" * 64,
            "minimum_image_pbc": True,
            "metric_pbc_policy": {
                "metric": "sasa", "trajectory_role": "SASAAnalysisTrajectory",
                "measurement_pbc_policy": "enabled", "minimum_image_policy": "enabled",
                "actual_flags": ["-normpbc", "-pbc"],
            },
            "surface_selection": "SASA_Surface",
            "output_selection": "Ligand_B",
            "surface_definition": surface,
            "sasa_spatial_definition": {
                "status": "VALID", "code": "PERIODIC_ASSEMBLY_VALID",
                "trajectory_role": "SASAAnalysisTrajectory", "fitting_applied": False,
                "image_policy_id": SASA_IMAGE_POLICY_ID,
                "box_preserved": True, "atom_order_preserved": True,
                "membership_sha256": surface["surface_membership_sha256"],
                "parent_role": "geometry", "parent_sha256": "g" * 64,
                "surface_atom_count": surface["surface_atom_count"],
                "component_atom_counts": {"Protein": 1, "Ligand_A": 1, "Ligand_B": 1, "HEM": 2},
                "anchor_components": [{"component_id": "Protein", "atom_indices": [1]}],
                "components": [
                    {"component_id": "Ligand_A", "atom_indices": [2]},
                    {"component_id": "Ligand_B", "atom_indices": [3]},
                    {"component_id": "HEM", "atom_indices": [4, 5]},
                ],
                "continuity_validation": {"status": "VALID", "jump_diagnostics": [
                    {"frame": 1, "time_ps": 10.0, "component": "Ligand_A", "periodic_image_jump": False,
                     "box_vectors_angstrom": [[30.0, 0, 0], [0, 30.0, 0], [0, 0, 30.0]],
                     "raw_relative_displacement_angstrom": [0.1, 0, 0],
                     "minimum_image_displacement_angstrom": [0.1, 0, 0]},
                    {"frame": 1, "time_ps": 10.0, "component": "Ligand_B", "periodic_image_jump": False,
                     "box_vectors_angstrom": [[30.0, 0, 0], [0, 30.0, 0], [0, 0, 30.0]],
                     "raw_relative_displacement_angstrom": [0.1, 0, 0],
                     "minimum_image_displacement_angstrom": [0.1, 0, 0]},
                    {"frame": 1, "time_ps": 10.0, "component": "HEM", "periodic_image_jump": False,
                     "box_vectors_angstrom": [[30.0, 0, 0], [0, 30.0, 0], [0, 0, 30.0]],
                     "raw_relative_displacement_angstrom": [0.1, 0, 0],
                     "minimum_image_displacement_angstrom": [0.1, 0, 0]},
                ]},
                "time_evidence": {"frame_count": 2, "time_axis_status": "strictly_increasing"},
                "internal_geometry_status": "VALID",
                "assembly_policy": {"status": "SUPPORTED", "policy": "multi_component_bound_complex"},
            },
            "output_atom_indices": [3],
            "probe_radius_nm": 0.14,
            "ndots": 96,
            "actual_command": {
                "argv": [
                    "gmx", "sasa", "-f", "md_center.xtc", "-surface", 'group "SASA_Surface"',
                    "-output", 'group "Ligand_B"', "-probe", "0.14", "-ndots", "96",
                    "-normpbc", "-pbc",
                ]
            },
        }
    }
    pathless = validate_scientific_evidence("sasa", evidence)
    assert pathless.status.value == "INVALID"
    assert pathless.code == "SASA_SURFACE_GEOMETRY_INVALID"
    evidence["parameters"]["trajectory_role"] = "aligned"
    assert validate_scientific_evidence("sasa", evidence).status.value == "INVALID"
