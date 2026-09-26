"""Dependency-light molecular component recognition."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .errors import ValidationError


AMINO_ACIDS = {
    "ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS", "HID",
    "HIE", "HIP", "ILE", "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR",
    "TRP", "TYR", "VAL", "ASH", "GLH", "LYN", "CYX", "MSE",
}
NUCLEIC_ACIDS = {
    "A", "C", "G", "U", "DA", "DC", "DG", "DT", "ADE", "CYT", "GUA", "THY", "URA",
}
WATERS = {"HOH", "WAT", "SOL", "TIP3", "TIP3P", "SPC", "SPCE"}
MONATOMIC_IONS = {
    "NA", "NA+", "CL", "CL-", "K", "K+", "CA", "CA2", "MG", "MG2", "ZN", "ZN2",
    "MN", "FE", "FE2", "FE3", "CU", "CO", "NI", "CS", "LI", "BR", "I",
}
MOLECULAR_IONS = {"NH4", "NH4+"}
IONS = MONATOMIC_IONS | MOLECULAR_IONS
BUFFERS = {
    "TRS", "TRIS", "HEP", "HEPES", "MES", "MOPS", "ACT", "ACE", "PO4", "HPO4", "SO4",
    "GOL", "EDO", "PEG", "MPD", "DMS", "BME",
}
COFACTORS = {"HEM", "HEME", "HEC", "FAD", "FMN", "NAD", "NAP", "ADP", "ATP", "SAM", "SAH", "PLP"}


@dataclass(frozen=True)
class AtomRecord:
    """Minimal atom record shared by component and validation code."""

    source_index: int
    record: str
    serial: int
    name: str
    altloc: str
    resname: str
    chain: str
    resid: str
    x: float
    y: float
    z: float
    element: str
    raw: str = ""


@dataclass
class Component:
    """A selectable molecular component."""

    id: str
    label: str
    kind: str
    chain: str
    residue_names: list[str]
    residue_ids: list[str]
    atom_indices: list[int]
    atom_count: int
    residue_count: int
    flags: list[str] = field(default_factory=list)

    @property
    def selectable(self) -> bool:
        return self.kind not in {"water", "ion", "buffer/additive"}

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "label": self.label,
            "type": self.kind,
            "chain": self.chain,
            "residue_names": self.residue_names,
            "residue_count": self.residue_count,
            "atom_count": self.atom_count,
            "flags": self.flags,
            "selectable": self.selectable,
        }


def classify_residue(resname: str, atom_count: int = 0) -> str:
    """Classify one residue conservatively."""
    name = resname.upper()
    if name in AMINO_ACIDS:
        return "protein"
    if name in NUCLEIC_ACIDS:
        return "nucleic acid"
    if name in WATERS:
        return "water"
    if name in IONS or atom_count == 1:
        return "ion"
    if name in BUFFERS:
        return "buffer/additive"
    if name in COFACTORS:
        return "cofactor"
    return "small-molecule ligand"


def parse_pdb_atoms(path: Path) -> list[AtomRecord]:
    """Parse atoms from the first PDB MODEL, preserving source line indices."""
    atoms: list[AtomRecord] = []
    in_first_model = True
    seen_model = False
    source_lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    model_count = sum(1 for line in source_lines if line[0:6].strip().upper() == "MODEL")
    if model_count > 1:
        raise ValidationError(
            f"PDB contains {model_count} MODEL records. Extract and review exactly one docking pose/conformation before initialization."
        )
    for index, line in enumerate(source_lines):
        record = line[0:6].strip().upper()
        if record == "MODEL":
            if seen_model:
                in_first_model = False
            seen_model = True
            continue
        if record == "ENDMDL" and seen_model:
            break
        if record not in {"ATOM", "HETATM"} or not in_first_model:
            continue
        padded = line.ljust(80)
        try:
            atom = AtomRecord(
                source_index=index,
                record=record,
                serial=int(padded[6:11].strip() or len(atoms) + 1),
                name=padded[12:16].strip(),
                altloc=padded[16:17].strip(),
                resname=padded[17:20].strip().upper(),
                chain=padded[21:22].strip() or "_",
                resid=(padded[22:26].strip() + padded[26:27].strip()) or "0",
                x=float(padded[30:38]),
                y=float(padded[38:46]),
                z=float(padded[46:54]),
                element=(padded[76:78].strip() or padded[12:16].strip()[0:1]).upper(),
                raw=line,
            )
        except (ValueError, IndexError) as exc:
            raise ValidationError(f"Cannot parse PDB atom line {index + 1}: {line}") from exc
        atoms.append(atom)
    if not atoms:
        raise ValidationError(f"No ATOM/HETATM records found in {path}")
    return atoms


def _component_from_atoms(identifier: str, kind: str, atoms: list[AtomRecord], flags: list[str] | None = None) -> Component:
    # Ordered, de-duplicated residues in a single pass.  ``dict`` preserves
    # insertion order, replacing the previous O(n^2) ``list`` membership scan
    # that ran once per component on every scan/validate/prepare.
    residues: list[tuple[str, str]] = list(
        dict.fromkeys((atom.resname, atom.resid) for atom in atoms)
    )
    names = sorted({name for name, _ in residues})
    chain = atoms[0].chain if len({a.chain for a in atoms}) == 1 else "multiple"
    if kind in {"protein", "nucleic acid"}:
        label = f"{kind.title()} chain {chain}"
    else:
        label = f"{names[0] if len(names) == 1 else '+'.join(names)} chain {chain}"
    return Component(
        id=identifier,
        label=label,
        kind=kind,
        chain=chain,
        residue_names=names,
        residue_ids=[resid for _, resid in residues],
        atom_indices=[a.source_index for a in atoms],
        atom_count=len(atoms),
        residue_count=len(residues),
        flags=list(flags or []),
    )


def identify_pdb_components(path: Path) -> tuple[list[AtomRecord], list[Component]]:
    """Recognize polymer chains and discrete hetero residues in a PDB file."""
    atoms = parse_pdb_atoms(path)
    residue_atoms: dict[tuple[str, str, str], list[AtomRecord]] = {}
    for atom in atoms:
        residue_atoms.setdefault((atom.chain, atom.resid, atom.resname), []).append(atom)

    polymer_groups: dict[tuple[str, str], list[AtomRecord]] = {}
    discrete: list[tuple[str, list[AtomRecord]]] = []
    counts: dict[str, int] = {}
    for (chain, _resid, resname), members in residue_atoms.items():
        kind = classify_residue(resname, len(members))
        if kind in {"protein", "nucleic acid"}:
            polymer_groups.setdefault((chain, kind), []).extend(members)
        else:
            counts[resname] = counts.get(resname, 0) + 1
            discrete.append((kind, members))

    components: list[Component] = []
    for (_chain, kind), members in polymer_groups.items():
        components.append(_component_from_atoms("", kind, members))
    for kind, members in discrete:
        flags: list[str] = []
        if counts[members[0].resname] > 1 and kind == "small-molecule ligand":
            flags.append("duplicate-residue-name")
        if kind == "cofactor":
            flags.append("manual-parameterization-recommended")
            if members[0].resname in {"HEM", "HEME", "HEC"} and any(
                atom.element == "FE" or atom.name.upper() == "FE" for atom in members
            ):
                flags.extend(["heme-center", "metal-center"])
        if kind == "ion" and members[0].resname in {"ZN", "ZN2", "FE", "FE2", "FE3", "CU", "MN"}:
            flags.append("possible-metal-center")
        components.append(_component_from_atoms("", kind, members, flags))

    kind_order = {"protein": 0, "nucleic acid": 1, "small-molecule ligand": 2, "cofactor": 3, "water": 8, "buffer/additive": 9, "ion": 10}
    components.sort(key=lambda c: (kind_order.get(c.kind, 5), -c.atom_count, c.label))
    for number, component in enumerate(components, 1):
        component.id = f"component_{number}"
    return atoms, components


def _identify_gro(path: Path) -> tuple[list[AtomRecord], list[Component]]:
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) < 3:
        raise ValidationError("Invalid GRO file")
    try:
        count = int(lines[1].strip())
    except ValueError as exc:
        raise ValidationError("Invalid GRO atom count") from exc
    atoms: list[AtomRecord] = []
    for idx, line in enumerate(lines[2:2 + count]):
        padded = line.ljust(44)
        try:
            resid = padded[0:5].strip()
            resname = padded[5:10].strip().upper()
            name = padded[10:15].strip()
            atoms.append(AtomRecord(idx + 2, "ATOM", int(padded[15:20]), name, "", resname, "_", resid,
                                    float(padded[20:28]) * 10, float(padded[28:36]) * 10,
                                    float(padded[36:44]) * 10, name[0:1].upper(), line))
        except ValueError as exc:
            raise ValidationError(f"Invalid GRO atom line {idx + 3}") from exc
    # GRO has no chains: group all polymer residues, but keep hetero residues discrete.
    residue_groups: dict[tuple[str, str], list[AtomRecord]] = {}
    for atom in atoms:
        residue_groups.setdefault((atom.resid, atom.resname), []).append(atom)
    polymer: dict[str, list[AtomRecord]] = {}
    components: list[Component] = []
    for (_resid, resname), members in residue_groups.items():
        kind = classify_residue(resname, len(members))
        if kind in {"protein", "nucleic acid"}:
            polymer.setdefault(kind, []).extend(members)
        else:
            components.append(_component_from_atoms("", kind, members, ["gro-has-no-chain-id"]))
    components = [_component_from_atoms("", k, v, ["gro-has-no-chain-id"]) for k, v in polymer.items()] + components
    for number, component in enumerate(components, 1):
        component.id = f"component_{number}"
    return atoms, components


def _identify_single_molecule(path: Path) -> tuple[list[AtomRecord], list[Component]]:
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".mol2":
        lines = text.splitlines()
        try:
            start = lines.index("@<TRIPOS>ATOM") + 1
        except ValueError as exc:
            raise ValidationError("MOL2 file has no ATOM section") from exc
        atoms: list[AtomRecord] = []
        for idx in range(start, len(lines)):
            if lines[idx].startswith("@<TRIPOS>"):
                break
            fields = lines[idx].split()
            if len(fields) >= 6:
                atoms.append(AtomRecord(idx, "HETATM", int(fields[0]), fields[1], "", (fields[7] if len(fields) > 7 else "LIG")[:3].upper(), "_", fields[6] if len(fields) > 6 else "1", float(fields[2]), float(fields[3]), float(fields[4]), fields[5].split(".")[0].upper(), lines[idx]))
    else:
        lines = text.splitlines()
        if len(lines) < 4:
            raise ValidationError("Invalid SDF file")
        try:
            count = int(lines[3][0:3])
        except ValueError as exc:
            raise ValidationError("Invalid SDF counts line") from exc
        atoms = []
        for offset, line in enumerate(lines[4:4 + count], 1):
            fields = line.split()
            atoms.append(AtomRecord(offset + 3, "HETATM", offset, f"{fields[3]}{offset}", "", "LIG", "_", "1", float(fields[0]), float(fields[1]), float(fields[2]), fields[3].upper(), line))
    if not atoms:
        raise ValidationError(f"No atoms recognized in {path}")
    component = _component_from_atoms("component_1", "small-molecule ligand", atoms, ["single-molecule-format"])
    return atoms, [component]


def identify_components(path: Path) -> tuple[list[AtomRecord], list[Component]]:
    """Identify components in PDB, GRO, MOL2 or SDF input."""
    suffix = Path(path).suffix.lower()
    if suffix == ".pdb":
        return identify_pdb_components(path)
    if suffix == ".gro":
        return _identify_gro(path)
    if suffix in {".mol2", ".sdf"}:
        return _identify_single_molecule(path)
    raise ValidationError(f"Unsupported structure format: {suffix}")


def selectable_components(components: Iterable[Component]) -> list[Component]:
    """Return components that are eligible for inclusion in the MD system."""
    return [component for component in components if component.selectable]


def automatic_receptor_components(components: Iterable[Component]) -> list[Component]:
    """Return every selectable protein or nucleic-acid component.

    The GUI deliberately does not ask users to distribute polymer chains between
    competing role columns.  All recognized receptor chains are retained so a
    multi-chain protein, protein complex, DNA or RNA receptor cannot be silently
    truncated by a default single-chain selection.
    """
    return [
        component for component in components
        if component.selectable and component.kind in {"protein", "nucleic acid"}
    ]


def ligand_candidate_components(components: Iterable[Component]) -> list[Component]:
    """Return selectable non-polymer components shown in the Ligand checklist."""
    return [
        component for component in components
        if component.selectable and component.kind not in {"protein", "nucleic acid"}
    ]


def default_selected_ligand_ids(components: Iterable[Component]) -> list[str]:
    """Return every selectable small-molecule ligand in input order.

    Cofactors remain available for an explicit user choice, but are never
    silently promoted to ligands by this default-selection helper.
    """

    return [
        component.id for component in components
        if component.selectable and component.kind == "small-molecule ligand"
    ]


def component_table(components: Iterable[Component]) -> str:
    """Render recognized components for the terminal."""
    lines: list[str] = []
    for index, component in enumerate(components, 1):
        flags = f"; Flags: {', '.join(component.flags)}" if component.flags else ""
        lines.append(
            f"[{index}] {component.label}\n"
            f"    ID: {component.id}; Type: {component.kind}; Residues: {component.residue_count}; "
            f"Atoms: {component.atom_count}{flags}"
        )
    return "\n\n".join(lines)
