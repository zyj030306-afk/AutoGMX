"""Immutable topology contract for shared multimer trajectory processing.

This module deliberately has no GROMACS runner or GUI dependencies.  Atom
indices exposed by the public contract are one-based so they can be written to
GROMACS index files without another implicit conversion.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable


MULTIMER_SOURCES = frozenset({
    "structure-auto",
    "tpr-auto",
    "user",
    "legacy-auto-migration",
    "unavailable",
})


def multimer_aggregate_fingerprint(atom_indices: Iterable[Any]) -> str:
    """Hash exact one-based aggregate membership for cache/provenance identity."""

    members = sorted(_stable_positive(atom_indices))
    payload = json.dumps(
        {"group": "Multimer_Aggregate", "atom_indices": members},
        separators=(",", ":"),
    ).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def _stable_one_based(indices: Iterable[Any]) -> tuple[int, ...]:
    """Return stable, unique one-based indices from MDAnalysis indices."""

    result: list[int] = []
    seen: set[int] = set()
    for raw in indices:
        index = int(raw) + 1
        if index <= 0 or index in seen:
            continue
        seen.add(index)
        result.append(index)
    return tuple(result)


def _stable_positive(indices: Iterable[Any]) -> tuple[int, ...]:
    result: list[int] = []
    seen: set[int] = set()
    for raw in indices:
        index = int(raw)
        if index <= 0:
            raise ValueError("Multimer atom indices must be positive one-based integers")
        if index not in seen:
            seen.add(index)
            result.append(index)
    return tuple(result)


@dataclass(frozen=True)
class MultimerAtomGroup:
    """One immutable protein-chain, backbone, or ligand component group."""

    name: str
    label: str
    atom_indices: tuple[int, ...]
    kind: str
    component_id: str | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Multimer atom group name cannot be empty")
        if not self.label.strip():
            raise ValueError("Multimer atom group label cannot be empty")
        if self.kind not in {"protein", "protein_backbone", "ligand"}:
            raise ValueError(f"Unsupported multimer atom group kind: {self.kind!r}")
        object.__setattr__(self, "atom_indices", _stable_positive(self.atom_indices))


@dataclass(frozen=True)
class MultimerTopology:
    """Stable protein-chain and per-ligand groups discovered from a topology."""

    protein_groups: tuple[MultimerAtomGroup, ...]
    protein_backbone_groups: tuple[MultimerAtomGroup, ...]
    ligand_groups: tuple[MultimerAtomGroup, ...]
    source: str
    warning: str | None = None

    def __post_init__(self) -> None:
        if self.source not in MULTIMER_SOURCES:
            raise ValueError(f"Unsupported multimer topology source: {self.source!r}")
        object.__setattr__(self, "protein_groups", tuple(self.protein_groups))
        object.__setattr__(self, "protein_backbone_groups", tuple(self.protein_backbone_groups))
        object.__setattr__(self, "ligand_groups", tuple(self.ligand_groups))

    @property
    def protein_chain_count(self) -> int:
        return len(self.protein_groups)

    @property
    def aggregate_indices(self) -> tuple[int, ...]:
        return tuple(dict.fromkeys(
            index
            for group in (*self.protein_groups, *self.ligand_groups)
            for index in group.atom_indices
        ))

    @property
    def aggregate_fingerprint(self) -> str:
        """Hash ordered aggregate membership for cache and provenance checks."""

        return multimer_aggregate_fingerprint(self.aggregate_indices)

    def validate_for_multimer(self) -> None:
        """Reject a topology that cannot safely drive multimer processing."""

        if not self.aggregate_indices:
            raise ValueError("Multimer_Aggregate is empty")
        if not self.protein_groups:
            raise ValueError("Multimer_Aggregate contains no detected protein chain")
        aggregate = set(self.aggregate_indices)
        omitted = [
            group.label for group in self.protein_groups
            if not group.atom_indices or not set(group.atom_indices).issubset(aggregate)
        ]
        if omitted:
            raise ValueError(
                "Multimer_Aggregate omits detected protein chain(s): " + ", ".join(omitted)
            )


def _atom_indices(atoms: Any) -> tuple[int, ...]:
    return _stable_one_based(_safe_tuple(atoms, "indices"))


def _safe_text(owner: Any, attribute: str) -> str:
    try:
        return str(getattr(owner, attribute, "")).strip()
    except Exception:  # noqa: BLE001 - optional topology label may be absent
        return ""


def _safe_tuple(owner: Any, attribute: str) -> tuple[Any, ...]:
    try:
        return tuple(getattr(owner, attribute, ()))
    except Exception:  # noqa: BLE001 - optional topology label may be absent
        return ()


def _protein_groups(protein: Any) -> tuple[tuple[MultimerAtomGroup, ...], tuple[MultimerAtomGroup, ...]]:
    """Split protein atoms by stable segment, then by chain ID when needed."""

    segment_groups: list[tuple[str, str, Any]] = []
    for segment in _safe_tuple(protein, "segments"):
        segment_atoms = getattr(segment, "atoms", None)
        if segment_atoms is None:
            continue
        try:
            segment_protein = segment_atoms.select_atoms("protein")
        except Exception as exc:
            # Segment atom groups can include ligand, water, and ions.  Using
            # the entire segment after a failed protein selection would make
            # Multimer_Aggregate scientifically unsafe, so abort detection.
            raise ValueError(
                "Unable to isolate protein atoms from topology segment"
            ) from exc
        indices = _atom_indices(segment_protein)
        if not indices:
            continue
        segid = _safe_text(segment, "segid")
        label = segid or f"segment_{len(segment_groups) + 1}"
        segment_groups.append((label, segid or label, segment_protein))

    chain_ids = tuple(str(item).strip() for item in _safe_tuple(protein, "chainIDs"))
    protein_indices = tuple(int(item) for item in _safe_tuple(protein, "indices"))
    protein_names = tuple(str(item).strip().upper() for item in _safe_tuple(protein, "names"))
    members: dict[str, list[int]] = {}
    backbone_members: dict[str, list[int]] = {}
    for position, (chain_id, atom_index) in enumerate(zip(chain_ids, protein_indices)):
        if chain_id:
            members.setdefault(chain_id, []).append(atom_index)
            if position < len(protein_names) and protein_names[position] in {"N", "CA", "C"}:
                backbone_members.setdefault(chain_id, []).append(atom_index)
    chain_groups = [
        (
            f"chain {chain_id}",
            chain_id,
            _IndexOnlyAtoms(indices, backbone_members.get(chain_id, ())),
        )
        for chain_id, indices in members.items()
    ]

    # Prefer the label source that distinguishes the most chains.  This keeps
    # two chain IDs from collapsing into one generic TPR segment.
    raw_groups = chain_groups if len(chain_groups) > len(segment_groups) else segment_groups

    # A topology may expose one unlabeled protein atom group without segments.
    # It is still a valid monomer observation, but never creates a false dimer.
    if not raw_groups and _atom_indices(protein):
        raw_groups.append(("protein", "protein", protein))

    groups: list[MultimerAtomGroup] = []
    backbones: list[MultimerAtomGroup] = []
    for position, (label, component_id, atoms) in enumerate(raw_groups, 1):
        atom_indices = _atom_indices(atoms)
        groups.append(MultimerAtomGroup(
            f"Protein_Chain_{position}",
            label,
            atom_indices,
            "protein",
            component_id,
        ))
        try:
            backbone_atoms = atoms.select_atoms("name N CA C")
        except Exception:  # noqa: BLE001 - missing backbone labels are recorded as empty
            try:
                backbone_atoms = atoms.select_atoms("backbone")
            except Exception:  # noqa: BLE001
                backbone_atoms = _IndexOnlyAtoms(())
        backbones.append(MultimerAtomGroup(
            f"Protein_Chain_{position}_Backbone",
            f"{label} backbone",
            _atom_indices(backbone_atoms),
            "protein_backbone",
            component_id,
        ))
    return tuple(groups), tuple(backbones)


class _IndexOnlyAtoms:
    """Minimal local adapter used for chain-ID-only topologies."""

    def __init__(self, indices: Iterable[int], backbone_indices: Iterable[int] = ()) -> None:
        self.indices = tuple(indices)
        self._backbone_indices = tuple(backbone_indices)

    def select_atoms(self, selection: str) -> "_IndexOnlyAtoms":
        if selection in {"backbone", "name N CA C"}:
            return _IndexOnlyAtoms(self._backbone_indices)
        return _IndexOnlyAtoms(())


def _ligand_groups(universe: Any, ligand_resnames: Sequence[str]) -> tuple[MultimerAtomGroup, ...]:
    wanted = {str(name).strip().upper() for name in ligand_resnames if str(name).strip()}
    if not wanted:
        return ()
    groups: list[MultimerAtomGroup] = []
    for residue_position, residue in enumerate(_safe_tuple(universe, "residues"), 1):
        resname = _safe_text(residue, "resname").upper()
        if resname not in wanted:
            continue
        atom_indices = _atom_indices(getattr(residue, "atoms", None))
        if not atom_indices:
            continue
        segid = _safe_text(residue, "segid")
        resid = _safe_text(residue, "resid") or str(residue_position)
        residue_index = _safe_text(residue, "ix") or str(residue_position - 1)
        component_id = ":".join(part for part in (segid, resname, resid, residue_index) if part)
        label = " ".join(part for part in (segid, resname, resid) if part)
        groups.append(MultimerAtomGroup(
            f"Ligand_Component_{len(groups) + 1}",
            label or f"{resname} {resid}",
            atom_indices,
            "ligand",
            component_id,
        ))
    return tuple(groups)


def inspect_tpr_multimer(
    topology: Path,
    ligand_resnames: Sequence[str],
) -> MultimerTopology:
    """Inspect a TPR without coordinates and return stable multimer groups.

    Unsupported or incomplete TPR readers are advisory failures: callers get
    an unavailable topology and warning so a GUI can still permit a manual
    mode choice.  A caller that actually starts multimer processing must call
    :meth:`MultimerTopology.validate_for_multimer` first.
    """

    try:
        import MDAnalysis as mda

        resolved = Path(topology).expanduser().resolve()
        universe = mda.Universe(str(resolved), topology_format="TPR")
    except Exception as exc:  # noqa: BLE001 - topology detection is advisory
        return MultimerTopology((), (), (), "unavailable", str(exc))
    return multimer_from_universe(universe, ligand_resnames)


def multimer_from_universe(universe, ligand_resnames: Sequence[str]) -> MultimerTopology:
    """Derive the same contract using a topology already opened by a caller."""
    try:
        protein = universe.select_atoms("protein")
        protein_groups, backbone_groups = _protein_groups(protein)
        return MultimerTopology(
            protein_groups,
            backbone_groups,
            _ligand_groups(universe, ligand_resnames),
            "tpr-auto",
        )
    except Exception as exc:  # noqa: BLE001 - topology detection is advisory
        return MultimerTopology((), (), (), "unavailable", str(exc))


def _selected_protein_count(project_data: Mapping[str, Any]) -> int | None:
    components = project_data.get("components", {})
    if not isinstance(components, Mapping):
        return None
    if "proteins" in components:
        proteins = components.get("proteins")
        if isinstance(proteins, (list, tuple)):
            return len(tuple(item for item in proteins if item))
        return None
    legacy_protein = components.get("protein") or components.get("component_1")
    return 1 if legacy_protein else None


def _configured_ligand_resnames(project_data: Mapping[str, Any]) -> tuple[str, ...]:
    names: list[str] = []
    ligand = project_data.get("ligand", {})
    if isinstance(ligand, Mapping) and ligand.get("residue_name"):
        names.append(str(ligand["residue_name"]))
    ligands = project_data.get("ligands", {})
    if isinstance(ligands, Mapping):
        for value in ligands.values():
            if isinstance(value, Mapping) and value.get("residue_name"):
                names.append(str(value["residue_name"]))
    return tuple(dict.fromkeys(names))


def migrate_multimer_analysis_config(
    project_data: Mapping[str, Any],
    merged: MutableMapping[str, Any],
    *,
    topology: Path | None = None,
) -> None:
    """Migrate a project that predates the persisted multimer setting.

    The raw project mapping is authoritative for deciding whether the key was
    absent.  This prevents the packaged ``false`` default from overwriting a
    legacy dimer inferred from its selected protein components.
    """

    raw_analysis = project_data.get("analysis", {})
    if isinstance(raw_analysis, Mapping) and "multimer_mode" in raw_analysis:
        return

    analysis = merged.setdefault("analysis", {})
    if not isinstance(analysis, MutableMapping):
        # Strict validation later will provide the user-facing configuration error.
        return

    count = _selected_protein_count(project_data)
    # One legacy protein component can still contain multiple chains.  An
    # existing production TPR is the stronger read-only source in that
    # ambiguous case; two or more explicit protein components already prove
    # multimer intent and retain priority as required by migration policy.
    if (count is None or count < 2) and topology is not None:
        detected = inspect_tpr_multimer(topology, _configured_ligand_resnames(project_data))
        if detected.source != "unavailable":
            count = detected.protein_chain_count

    analysis["multimer_mode"] = bool(count is not None and count >= 2)
    analysis["multimer_detection_source"] = "legacy-auto-migration"
    analysis["detected_protein_chain_count"] = count


__all__ = [
    "MULTIMER_SOURCES",
    "MultimerAtomGroup",
    "MultimerTopology",
    "inspect_tpr_multimer",
    "migrate_multimer_analysis_config",
    "multimer_aggregate_fingerprint",
]
