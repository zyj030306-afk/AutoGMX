"""Canonical, membership-audited solvent-accessible surface selections."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from workflow.components import COFACTORS
from workflow.system_builder import read_index_atom_groups


def _membership_digest(indices: Sequence[int]) -> str:
    encoded = json.dumps(sorted(set(int(index) for index in indices)), separators=(",", ":"))
    return sha256(encoded.encode("ascii")).hexdigest()


def canonical_sasa_surface_membership(
    *,
    solute_atoms: Sequence[int],
    bound_component_atoms: Sequence[int] = (),
    bulk_solvent_atoms: Sequence[int] = (),
) -> list[int]:
    """Add only reviewed bound atoms to molecular solute membership."""

    bulk = {int(index) for index in bulk_solvent_atoms}
    members = {int(index) for index in (*solute_atoms, *bound_component_atoms)}
    if not members or any(index < 1 for index in members) or members & bulk:
        raise ValueError("SASA_SURFACE_UNAVAILABLE: surface is empty or includes bulk solvent")
    return sorted(members)


def audit_sasa_surface(
    index: Path,
    *,
    required_ligand_groups: Sequence[str] = (),
    required_cofactor_groups: Sequence[str] = (),
    p450_mode: bool = False,
    component_membership: Mapping[str, Sequence[int]] | None = None,
) -> dict[str, Any]:
    """Validate index membership before any GROMACS surface calculation."""

    try:
        groups = read_index_atom_groups(Path(index))
    except (OSError, ValueError) as exc:
        return {"status": "INVALID", "code": "SASA_SURFACE_UNAVAILABLE", "reason": str(exc)}
    surface = set(groups.get("SASA_Surface") or ())
    reviewed = (
        set(groups.get("SASA_Selected_Ligands") or ())
        | set(groups.get("SASA_Bound_Components") or ())
    )
    bulk = (
        set(groups.get("Solvent_and_ions") or ()) - reviewed
    ) | set(groups.get("SASA_Bulk_Water") or ())
    overlap = sorted(surface & bulk)
    if not surface or overlap:
        return {
            "status": "INVALID", "code": "SASA_SURFACE_UNAVAILABLE",
            "reason": "SASA_Surface is absent or includes bulk solvent",
            "surface_atoms": sorted(surface),
            "bulk_solvent_overlap_atoms": overlap,
        }
    required = tuple(dict.fromkeys((*required_ligand_groups, *required_cofactor_groups)))
    missing_groups = [group for group in required if not groups.get(group)]
    missing_atoms = {
        group: sorted(set(groups[group]) - surface)
        for group in required if groups.get(group) and set(groups[group]) - surface
    }
    if missing_groups or missing_atoms:
        return {
            "status": "INVALID", "code": "SASA_SURFACE_REQUIRED_COMPONENT_MISSING",
            "surface_atoms": sorted(surface),
            "missing_groups": missing_groups,
            "missing_atoms_by_group": missing_atoms,
        }
    heme_atoms = {
        index_number
        for name, indices in groups.items()
        if name.upper() in COFACTORS and name.upper() in {"HEM", "HEME", "HEC"}
        for index_number in indices
    }
    if component_membership:
        heme_atoms.update(
            int(index_number)
            for name, indices in component_membership.items()
            if name.upper() in {"HEM", "HEME", "HEC"}
            for index_number in indices
        )
    if p450_mode and (not heme_atoms or not heme_atoms <= surface):
        return {
            "status": "INVALID", "code": "SASA_HEME_MISSING",
            "surface_atoms": sorted(surface),
            "heme_atoms": sorted(heme_atoms),
        }
    components = {
        name: len(set(indices) & surface)
        for name, indices in groups.items()
        if name in required or name in {"Protein", "Nucleic", "Receptor", "SASA_Bound_Components"}
    }
    return {
        "status": "VALID",
        "code": "SASA_SURFACE_VALID",
        "surface_group": "SASA_Surface",
        "surface_atoms": sorted(surface),
        "surface_atom_count": len(surface),
        "surface_membership_sha256": _membership_digest(surface),
        "surface_components": components,
        "required_ligand_groups": list(required_ligand_groups),
        "required_cofactor_groups": list(required_cofactor_groups),
        "heme_atom_count": len(heme_atoms & surface),
        "bulk_solvent_overlap_atoms": overlap,
        "bound_component_atoms": sorted(set(groups.get("SASA_Bound_Components") or ()) & surface),
    }


def validate_sasa_output_subset(
    surface: Mapping[str, Any],
    output_group: str,
    index: Path,
) -> dict[str, Any]:
    try:
        groups = read_index_atom_groups(Path(index))
    except (OSError, ValueError):
        groups = {}
    output = set(groups.get(str(output_group)) or ())
    members = set(surface.get("surface_atoms") or ())
    if not output or not output <= members:
        return {
            "status": "INVALID", "code": "SASA_OUTPUT_NOT_SUBSET_OF_SURFACE",
            "output_group": str(output_group),
            "output_atom_indices": sorted(output),
            "missing_atoms": sorted(output - members),
        }
    if surface.get("status") != "VALID":
        return {
            "status": "INVALID", "code": str(surface.get("code") or "SASA_SURFACE_UNAVAILABLE"),
            "output_group": str(output_group),
            "output_atom_indices": sorted(output),
        }
    return {
        "status": "VALID", "code": "SASA_OUTPUT_SUBSET_VALID",
        "output_group": str(output_group),
        "output_atom_indices": sorted(output),
        "output_atom_count": len(output),
    }
