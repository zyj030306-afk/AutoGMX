"""Pure atom-pair semantics shared by heme and structure validation."""

from __future__ import annotations

from typing import Any, FrozenSet

from .components import AtomRecord


HEME_RESIDUES: FrozenSet[str] = frozenset({"HEM", "HEME", "HEC"})
METAL_COORDINATION_ELEMENTS: FrozenSet[str] = frozenset({"C", "N", "O", "S"})
HEME_C_PARTNER_RESIDUES: FrozenSet[str] = frozenset({"CYS", "CYX"})


def _normalized(value: object) -> str:
    return str(value or "").strip().upper()


def _heme_side_and_partner(
    left: AtomRecord,
    right: AtomRecord,
    heme_residues: FrozenSet[str] = HEME_RESIDUES,
) -> tuple[AtomRecord, AtomRecord] | None:
    left_is_heme = _normalized(left.resname) in heme_residues
    right_is_heme = _normalized(right.resname) in heme_residues
    if left_is_heme == right_is_heme:
        return None
    return (left, right) if left_is_heme else (right, left)


def is_metal_coordination_pair(
    left: AtomRecord,
    right: AtomRecord,
    heme_residues: FrozenSet[str] = HEME_RESIDUES,
) -> bool:
    """Return whether a heme iron and external donor form coordination evidence."""

    pair = _heme_side_and_partner(left, right, heme_residues)
    if pair is None:
        return False
    heme_atom, partner = pair
    is_iron = _normalized(heme_atom.element) == "FE" or _normalized(heme_atom.name) == "FE"
    return is_iron and _normalized(partner.element) in METAL_COORDINATION_ELEMENTS


def is_heme_c_covalent_pair(
    left: AtomRecord,
    right: AtomRecord,
    heme_residues: FrozenSet[str] = HEME_RESIDUES,
) -> bool:
    """Return whether an external Cys sulfur is bonded to a non-Fe heme carbon."""

    pair = _heme_side_and_partner(left, right, heme_residues)
    if pair is None:
        return False
    heme_atom, partner = pair
    partner_is_sulfur = (
        _normalized(partner.element) == "S" or _normalized(partner.name) == "SG"
    )
    return (
        _normalized(heme_atom.element) == "C"
        and _normalized(heme_atom.name) != "FE"
        and _normalized(partner.resname) in HEME_C_PARTNER_RESIDUES
        and partner_is_sulfur
    )


def classify_heme_pair(
    left: AtomRecord,
    right: AtomRecord,
    heme_residues: FrozenSet[str] = HEME_RESIDUES,
) -> str | None:
    """Classify one undirected heme/external pair for a CONECT record."""

    if is_metal_coordination_pair(left, right, heme_residues):
        return "metal_coordination"
    if is_heme_c_covalent_pair(left, right, heme_residues):
        return "heme_c_covalent"
    return None


def relation_record(
    left: AtomRecord,
    right: AtomRecord,
    *,
    distance_A: float | None = None,
    heme_residues: FrozenSet[str] = HEME_RESIDUES,
) -> dict[str, Any]:
    """Build a stable, atom-explicit relation record for reports."""

    pair = _heme_side_and_partner(left, right, heme_residues)
    if pair is None:
        raise ValueError("relation_record requires exactly one heme-residue atom")
    heme_atom, partner = pair
    record: dict[str, Any] = {
        "heme_atom": f"{heme_atom.chain}:{heme_atom.resname}{heme_atom.resid}:{heme_atom.name}",
        "heme_serial": heme_atom.serial,
        "heme_atom_name": heme_atom.name,
        "heme_element": heme_atom.element,
        "partner": f"{partner.chain}:{partner.resname}{partner.resid}:{partner.name}",
        "partner_serial": partner.serial,
        "partner_atom_name": partner.name,
        "partner_element": partner.element,
        "partner_resname": partner.resname,
    }
    if distance_A is not None:
        record["distance_A"] = round(float(distance_A), 3)
    return record


__all__ = [
    "HEME_C_PARTNER_RESIDUES",
    "HEME_RESIDUES",
    "METAL_COORDINATION_ELEMENTS",
    "classify_heme_pair",
    "is_heme_c_covalent_pair",
    "is_metal_coordination_pair",
    "relation_record",
]
