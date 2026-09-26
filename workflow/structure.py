"""Structure conversion, extraction and conservative validation."""

from __future__ import annotations

import math
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from .components import AMINO_ACIDS, AtomRecord, Component, parse_pdb_atoms
from .errors import DependencyError, ValidationError
from .heme_relations import classify_heme_pair, relation_record
from .runner import CommandRunner


def ensure_pdb(path: Path, output: Path, runner: CommandRunner, gmx: str | None) -> Path:
    """Convert supported non-PDB input to PDB with an audited external tool."""
    path, output = Path(path), Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".pdb":
        shutil.copy2(path, output)
        return output
    if path.suffix.lower() == ".gro":
        if not gmx:
            raise DependencyError("GROMACS is required to convert GRO input to PDB")
        runner.run([gmx, "editconf", "-f", str(path), "-o", str(output)], cwd=output.parent,
                   required_inputs=[path], expected_outputs=[output])
        return output
    obabel = shutil.which("obabel")
    if not obabel:
        raise DependencyError("Open Babel (`obabel`) is required to convert MOL2/SDF complex input to PDB")
    runner.run([obabel, str(path), "-O", str(output)], cwd=output.parent,
               required_inputs=[path], expected_outputs=[output])
    return output


def _selected_atom_indices(components: Iterable[Component]) -> set[int]:
    return {index for component in components for index in component.atom_indices}


def write_selected_pdb(
    source: Path,
    components: list[Component],
    output: Path,
    *,
    title: str = "AutoGMX cleaned selected complex",
) -> None:
    """Write selected first-model ATOM/HETATM records in source coordinate order."""
    selected = _selected_atom_indices(components)
    source_lines = Path(source).read_text(encoding="utf-8", errors="replace").splitlines()
    atom_lookup = {atom.source_index: atom for atom in parse_pdb_atoms(source)}
    output.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [f"REMARK 950 {title}"]
    previous_chain: str | None = None
    for index in sorted(selected):
        atom = atom_lookup[index]
        if previous_chain is not None and atom.chain != previous_chain:
            lines.append("TER")
        raw = source_lines[index].ljust(80)
        # Resolve alternate locations by keeping blank/A only; validation reports the choice.
        if atom.altloc not in {"", "A"}:
            continue
        if atom.altloc == "A":
            raw = raw[:16] + " " + raw[17:]
        lines.append(raw.rstrip())
        previous_chain = atom.chain
    selected_serials = {atom_lookup[index].serial for index in selected}
    for raw in source_lines:
        if raw[0:6].strip().upper() != "CONECT":
            continue
        try:
            serials = [int(raw[pos:pos + 5]) for pos in range(6, len(raw), 5) if raw[pos:pos + 5].strip()]
        except ValueError:
            continue
        if len(serials) >= 2 and all(serial in selected_serials for serial in serials):
            lines.append(raw.rstrip())
    lines.extend(["TER", "END"])
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _clashes(atoms: list[AtomRecord], cutoff_angstrom: float = 0.6) -> list[tuple[int, int, float]]:
    """Find severe non-identical coordinate clashes using a spatial hash."""
    cells: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    clashes: list[tuple[int, int, float]] = []
    for idx, atom in enumerate(atoms):
        cell = tuple(math.floor(value / cutoff_angstrom) for value in (atom.x, atom.y, atom.z))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for other_idx in cells.get((cell[0] + dx, cell[1] + dy, cell[2] + dz), []):
                        other = atoms[other_idx]
                        distance = math.dist((atom.x, atom.y, atom.z), (other.x, other.y, other.z))
                        if distance < cutoff_angstrom:
                            clashes.append((other.serial, atom.serial, distance))
                            if len(clashes) >= 100:
                                return clashes
        cells[cell].append(idx)
    return clashes


def validate_structure(path: Path, components: list[Component]) -> dict[str, object]:
    """Run checks possible without guessing a force-field topology."""
    atoms = parse_pdb_atoms(path)
    duplicate_keys: dict[tuple[str, str, str, str, str], int] = defaultdict(int)
    altlocs: list[str] = []
    chain_resids: dict[str, list[int]] = defaultdict(list)
    for atom in atoms:
        duplicate_keys[(atom.chain, atom.resid, atom.resname, atom.name, atom.altloc)] += 1
        if atom.altloc:
            altlocs.append(f"{atom.chain}:{atom.resname}{atom.resid}:{atom.name}:{atom.altloc}")
        if atom.resname in AMINO_ACIDS:
            try:
                chain_resids[atom.chain].append(int(''.join(c for c in atom.resid if c.isdigit() or c == '-')))
            except ValueError:
                pass
    duplicates = ["/".join(key) for key, count in duplicate_keys.items() if count > 1]
    gaps: list[str] = []
    for chain, values in chain_resids.items():
        ordered = sorted(set(values))
        for left, right in zip(ordered, ordered[1:]):
            if right - left > 1:
                gaps.append(f"chain {chain}: {left} -> {right}")
    clashes = _clashes(atoms)
    metals = [c.label for c in components if "possible-metal-center" in c.flags]
    cofactors = [c.label for c in components if c.kind == "cofactor"]
    histidines = sorted({f"{a.chain}:{a.resname}{a.resid}" for a in atoms if a.resname in {"HIS", "HID", "HIE", "HIP"}})
    atom_by_serial = {atom.serial: atom for atom in atoms}
    covalent_crosslinks: list[str] = []
    covalent_crosslink_records: list[dict[str, object]] = []
    coordination_links: list[dict[str, object]] = []
    seen_pairs: set[tuple[int, int]] = set()
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if line[0:6].strip().upper() != "CONECT":
            continue
        try:
            serials = [int(line[pos:pos + 5]) for pos in range(6, len(line), 5) if line[pos:pos + 5].strip()]
        except ValueError:
            continue
        if not serials:
            continue
        first = atom_by_serial.get(serials[0])
        for serial in serials[1:]:
            other = atom_by_serial.get(serial)
            if not first or not other:
                continue
            pair = tuple(sorted((first.serial, other.serial)))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            relation_kind = classify_heme_pair(first, other)
            if relation_kind == "metal_coordination":
                relation = relation_record(first, other, distance_A=math.dist(
                    (first.x, first.y, first.z), (other.x, other.y, other.z),
                ))
                relation["metal_atom"] = relation["heme_atom"]
                relation["metal_serial"] = relation["heme_serial"]
                relation["relation_type"] = relation_kind
                relation["is_metal_coordination"] = True
                relation["is_covalent_crosslink"] = False
                coordination_links.append(relation)
                continue
            if relation_kind == "heme_c_covalent":
                covalent_crosslinks.append(f"{first.serial}:{first.resname}-{other.serial}:{other.resname}")
                relation = relation_record(first, other, distance_A=math.dist(
                    (first.x, first.y, first.z), (other.x, other.y, other.z),
                ))
                relation["relation_type"] = relation_kind
                relation["is_metal_coordination"] = False
                relation["is_covalent_crosslink"] = True
                covalent_crosslink_records.append(relation)
                continue
            if (first.resname in AMINO_ACIDS) != (other.resname in AMINO_ACIDS):
                covalent_crosslinks.append(f"{first.serial}:{first.resname}-{other.serial}:{other.resname}")
    severities: list[dict[str, str]] = []
    if duplicates:
        severities.append({"level": "ERROR", "message": f"Duplicate atom identifiers: {duplicates[:10]}"})
    if clashes:
        severities.append({"level": "ERROR", "message": f"Severe clashes <0.6 Å: {clashes[:10]}"})
    if gaps:
        severities.append({"level": "WARNING", "message": f"Possible residue-number gaps: {gaps[:20]}"})
    if altlocs:
        severities.append({"level": "WARNING", "message": f"Alternate locations found; blank/A will be retained: {altlocs[:20]}"})
    if metals:
        severities.append({
            "level": "FATAL",
            "message": "Metal centers require manual bonded/non-bonded model and parameter review",
        })
    if cofactors:
        severities.append({
            "level": "WARNING",
            "message": "Selected cofactors require a manually reviewed, force-field-compatible topology; downstream topology checks remain mandatory",
        })
    if covalent_crosslinks:
        severities.append({"level": "FATAL", "message": "Possible covalent polymer–ligand CONECT record(s): " + ", ".join(covalent_crosslinks)})
    if histidines:
        severities.append({"level": "WARNING", "message": "Histidine states require pH-aware/manual review: " + ", ".join(histidines)})
    return {
        "atom_count": len(atoms),
        "component_count": len(components),
        "alternate_locations": altlocs,
        "duplicate_atoms": duplicates,
        "possible_residue_gaps": gaps,
        "severe_clashes": clashes,
        "metal_centers": metals,
        "cofactors": cofactors,
        "histidines": histidines,
        "covalent_crosslinks": covalent_crosslinks,
        "covalent_crosslink_records": covalent_crosslink_records,
        "coordination_links": coordination_links,
        "issues": severities,
        "limitations": [
            "Missing heavy atoms and bond orders cannot be proven from coordinates alone; pdb2gmx/grompp are authoritative downstream checks.",
            "Only explicit CONECT relationships are classified; bond order and unlisted coordination cannot be proven from coordinates alone.",
            "Target pH denotes a fixed preselected protonation model, not constant-pH MD.",
        ],
    }


def write_validation_report(report: dict[str, object], components: list[Component], path: Path) -> None:
    """Write structure validation as Markdown."""
    lines = ["# Structure validation", "", "## Components", ""]
    lines.extend(
        f"- `{c.id}`: {c.label}; type={c.kind}; residues={c.residue_count}; atoms={c.atom_count}; flags={', '.join(c.flags) or 'none'}"
        for c in components
    )
    lines.extend(["", "## Checks", ""])
    issues = report.get("issues", [])
    if issues:
        lines.extend(f"- **{item['level']}** — {item['message']}" for item in issues)  # type: ignore[index]
    else:
        lines.append("- INFO — No coordinate-level blocking issue detected.")
    coordination = report.get("coordination_links", [])
    if coordination:
        lines.extend(["", "## Explicit metal coordination", ""])
        lines.extend(
            f"- `{item.get('metal_atom', item.get('heme_atom'))}` ↔ `{item.get('partner')}`; distance={item.get('distance_A')} Å"
            for item in coordination  # type: ignore[union-attr]
        )
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in report.get("limitations", []))  # type: ignore[arg-type]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def blocking_structure_issues(
    report: dict[str, object], *, allow_reviewed_heme_crosslinks: bool = False,
) -> list[dict[str, str]]:
    """Return ERROR/FATAL issues that make automatic preparation unsafe."""
    blocking = [
        item for item in report.get("issues", [])
        if item.get("level") in {"ERROR", "FATAL"}
    ]  # type: ignore[union-attr]
    if allow_reviewed_heme_crosslinks:
        crosslinks = [str(item) for item in report.get("covalent_crosslinks", [])]
        only_heme = bool(crosslinks) and all(
            any(name in item.upper() for name in ("HEM", "HEME", "HEC"))
            for item in crosslinks
        )
        if only_heme:
            blocking = [
                item for item in blocking
                if not str(item.get("message", "")).startswith(
                    "Possible covalent polymer"
                )
            ]
    return blocking


def find_components_by_id(components: list[Component], ids: Iterable[str]) -> list[Component]:
    """Resolve component IDs with strict duplicate and existence checks."""
    requested = list(ids)
    if not requested or len(set(requested)) != len(requested):
        raise ValidationError("Select at least one distinct component")
    lookup = {component.id: component for component in components}
    missing = [identifier for identifier in requested if identifier not in lookup]
    if missing:
        raise ValidationError(f"Unknown component ID(s): {', '.join(missing)}")
    selected = [lookup[identifier] for identifier in requested]
    if any(not component.selectable for component in selected):
        raise ValidationError("Water, simple ions and crystallization additives cannot be primary components")
    return selected
