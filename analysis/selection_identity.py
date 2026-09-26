"""Selection identity derived from actual index atom membership."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence, TypedDict

from workflow.components import COFACTORS
from workflow.system_builder import read_index_atom_groups


class SelectionIdentity(TypedDict, total=False):
    status: str
    code: str
    group_name: str
    semantic_type: str
    atom_count: int
    membership_sha256: str | None
    index_path: str
    index_sha256: str | None
    component_ids: list[str]
    component_roles: list[dict[str, Any]]
    reason: str | None


def _member_hash(indices: Sequence[int]) -> str:
    payload = json.dumps(sorted(set(map(int, indices))), separators=(",", ":")).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _selected_ligand_groups(groups: Mapping[str, Sequence[int]]) -> list[str]:
    component_groups = sorted(
        (name for name in groups if re.fullmatch(r"Ligand_Component_\d+", name)),
        key=lambda name: int(name.rsplit("_", 1)[1]),
    )
    if component_groups:
        return component_groups
    return sorted(
        name for name in groups
        if name.startswith("Ligand_")
        and name != "Ligand_Heavy"
        and not name.endswith("_Heavy")
    )


def _cofactor_component_groups(groups: Mapping[str, Sequence[int]]) -> list[str]:
    bound = set(groups.get("Molecular_Complex_Cofactors") or ())
    if not bound:
        bound = set(groups.get("SASA_Bound_Components") or ())
    candidates = [
        name for name, members in groups.items()
        if name.upper() in COFACTORS and members and set(members) <= bound
    ]
    candidates.extend(
        name for name, members in groups.items()
        if name.startswith("Component_") and members and set(members) <= bound
    )
    unique: list[str] = []
    seen: set[frozenset[int]] = set()
    for name in sorted(set(candidates), key=lambda item: (
        0 if item.startswith("Component_") and not item.removeprefix("Component_").isdigit()
        else 1 if item.upper() in COFACTORS else 2, item,
    )):
        members = frozenset(groups[name])
        if members and members not in seen:
            seen.add(members)
            unique.append(name)
    if bound and set().union(*(set(groups[name]) for name in unique)) != bound:
        return ["Molecular_Complex_Cofactors"] if groups.get("Molecular_Complex_Cofactors") else ["SASA_Bound_Components"]
    return unique


def _component_role_groups(
    group_name: str, groups: Mapping[str, Sequence[int]],
) -> tuple[str, list[tuple[str, str]]]:
    receptor_group = "Receptor" if groups.get("Receptor") else (
        "Protein" if groups.get("Protein") else "Nucleic"
    )
    ligands = _selected_ligand_groups(groups)
    if group_name == "Complex":
        if not groups.get("Primary_Ligand"):
            return "legacy_complex_membership_only", [("actual_legacy_membership", "Complex")]
        return "legacy_complex_primary_ligand", [
            ("receptor", receptor_group), ("primary_ligand", "Primary_Ligand"),
        ]
    if group_name == "Selected_Complex":
        return "selected_complex", [
            ("receptor", receptor_group),
            *(("selected_ligand", ligand) for ligand in ligands),
        ]
    if group_name == "Molecular_Complex":
        cofactors = _cofactor_component_groups(groups)
        return "molecular_complex", [
            ("receptor", receptor_group),
            *(("selected_ligand", ligand) for ligand in ligands),
            *(("configured_cofactor", name) for name in cofactors),
        ]
    if group_name in groups and group_name.startswith("Ligand_"):
        base_group = group_name[:-len("_Heavy")] if group_name.endswith("_Heavy") else group_name
        return (
            "selected_ligand_heavy_atoms" if group_name.endswith("_Heavy") else "selected_ligand",
            [("selected_ligand", group_name)],
        )
    if group_name in {"Receptor", "Protein", "Nucleic", "Backbone", "C-alpha"}:
        return "receptor_selection", [("receptor", group_name)]
    return "named_selection", [("selection", group_name)]


def build_selection_identity(index_path: Path, group_name: str) -> SelectionIdentity:
    """Build identity and verify its semantic members against an actual NDX."""

    path = Path(index_path).expanduser().resolve()
    try:
        groups = read_index_atom_groups(path)
        if group_name not in groups:
            raise ValueError(f"NDX selection {group_name!r} is absent")
        semantic_type, role_groups = _component_role_groups(group_name, groups)
        selected = set(groups[group_name])
        component_roles: list[dict[str, Any]] = []
        expected: set[int] = set()
        component_ids: list[str] = []
        for role, name in role_groups:
            indices = set(groups.get(name) or ())
            if not indices and group_name != "Complex" and role in {
                "receptor", "selected_ligand", "configured_cofactor",
            }:
                raise ValueError(f"required {role} selection {name!r} is empty")
            if role == "primary_ligand" and not indices:
                raise ValueError("legacy Complex is missing Primary_Ligand membership")
            expected.update(indices)
            component_roles.append({
                "role": role,
                "group_name": name,
                "atom_count": len(indices),
                "membership_sha256": _member_hash(indices),
            })
            if role in {"selected_ligand", "configured_cofactor"} and indices:
                base_group = name[:-len("_Heavy")] if name.endswith("_Heavy") else name
                component_ids.append(base_group)
            elif role == "actual_legacy_membership" and indices:
                component_ids.append(name)
            elif role == "primary_ligand" and indices:
                matching_group = next(
                    (candidate for candidate in _selected_ligand_groups(groups)
                     if set(groups.get(candidate) or ()) == indices),
                    name,
                )
                component_ids.append(matching_group)
        if group_name == "Molecular_Complex":
            component_ids.extend(_cofactor_component_groups(groups))
        valid = bool(selected) and selected == expected
        return {
            "status": "VALID" if valid else "INVALID",
            "code": "SELECTION_IDENTITY_VALID" if valid else "SELECTION_IDENTITY_MISMATCH",
            "group_name": group_name,
            "semantic_type": semantic_type,
            "atom_count": len(selected),
            "membership_sha256": _member_hash(selected),
            "index_path": str(path),
            "index_sha256": _file_hash(path),
            "component_ids": sorted(set(component_ids)),
            "component_roles": component_roles,
            "reason": None if valid else "actual group membership differs from its declared component union",
        }
    except (OSError, ValueError, TypeError) as exc:
        return {
            "status": "INVALID", "code": "SELECTION_IDENTITY_MISMATCH",
            "group_name": str(group_name), "semantic_type": "unresolved",
            "atom_count": 0, "membership_sha256": None,
            "index_path": str(path), "index_sha256": None,
            "component_ids": [], "component_roles": [], "reason": str(exc),
        }


def validate_selection_identity(evidence: Mapping[str, Any] | None) -> dict[str, Any]:
    """Re-read the run-owned index and compare every reported identity field."""

    data = dict(evidence or {})
    recorded = data.get("selection_identity", data)
    if not isinstance(recorded, Mapping) or not recorded.get("index_path"):
        return {"status": "INVALID", "code": "SELECTION_IDENTITY_MISMATCH", "reason": "selection identity or NDX source is absent"}
    actual = build_selection_identity(
        Path(str(recorded["index_path"])), str(recorded.get("group_name") or ""),
    )
    fields = (
        "semantic_type", "atom_count", "membership_sha256", "index_sha256",
        "component_ids", "component_roles",
    )
    if actual.get("status") != "VALID" or any(actual.get(key) != recorded.get(key) for key in fields):
        return {
            "status": "INVALID", "code": "SELECTION_IDENTITY_MISMATCH",
            "reason": "actual index membership differs from reported selection identity",
            "actual": actual,
        }
    return {"status": "VALID", "code": "SELECTION_IDENTITY_VALID", "identity": actual}
