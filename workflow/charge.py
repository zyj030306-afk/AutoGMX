"""Automatic component-charge estimation and topology-based verification.

Coordinate files do not generally contain enough information to determine a
force-field charge.  This module therefore keeps the two stages distinct:

* a documented estimate is produced while the user selects components; and
* the final value is read from the generated GROMACS/ACPYPE topology.

Unknown is represented by ``None`` and is never silently converted to zero.
"""

from __future__ import annotations

import csv
import json
import math
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from .components import AtomRecord, Component
from .errors import ValidationError


POLYMER_TYPES = {"protein", "nucleic acid"}
PROTEIN_SIDECHAIN_CHARGES = {
    "ARG": 1,
    "LYS": 1,
    "HIP": 1,
    "ASP": -1,
    "GLU": -1,
    "CYM": -1,
    "TYM": -1,
    # Explicit neutral protonation-state names are included for clarity.
    "ASH": 0,
    "GLH": 0,
    "HIS": 0,
    "HID": 0,
    "HIE": 0,
    "LYN": 0,
}
ION_CHARGES = {
    "NA": 1,
    "NA+": 1,
    "K": 1,
    "K+": 1,
    "LI": 1,
    "CS": 1,
    "CL": -1,
    "CL-": -1,
    "BR": -1,
    "I": -1,
    "CA": 2,
    "CA2": 2,
    "MG": 2,
    "MG2": 2,
    "ZN": 2,
    "ZN2": 2,
    "FE2": 2,
    "FE3": 3,
}


@dataclass(frozen=True)
class ChargeResult:
    """One charge value together with its provenance and confidence."""

    net_charge: float | None
    status: str
    source: str
    details: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _component_atoms(atoms: Iterable[AtomRecord], component: Component) -> list[AtomRecord]:
    selected = set(component.atom_indices)
    return [atom for atom in atoms if atom.source_index in selected]


def _pdb_formal_charge(raw: str) -> int | None:
    token = raw.ljust(80)[78:80].strip()
    match = re.fullmatch(r"(\d)([+-])", token)
    if match:
        value = int(match.group(1))
        return value if match.group(2) == "+" else -value
    match = re.fullmatch(r"([+-])(\d)", token)
    if match:
        value = int(match.group(2))
        return value if match.group(1) == "+" else -value
    return None


def estimate_component_charge(atoms: Iterable[AtomRecord], component: Component) -> ChargeResult:
    """Return a conservative coordinate/residue-level charge estimate."""
    members = _component_atoms(atoms, component)
    explicit = [_pdb_formal_charge(atom.raw) for atom in members]
    if any(value is not None for value in explicit):
        return ChargeResult(
            float(sum(value or 0 for value in explicit)),
            "estimated",
            "pdb-formal-charge-columns",
            "Summed PDB columns 79-80; the generated topology remains authoritative.",
        )

    if component.kind == "protein":
        residues: dict[tuple[str, str], str] = {}
        for atom in members:
            residues.setdefault((atom.chain, atom.resid), atom.resname)
        charge = sum(PROTEIN_SIDECHAIN_CHARGES.get(name, 0) for name in residues.values())
        return ChargeResult(
            float(charge),
            "estimated",
            "standard-residue-protonation",
            "Standard charged side chains were summed; termini cancel for an uncapped chain. "
            "pdb2gmx topology charges are reported after preparation.",
        )

    if component.kind == "nucleic acid":
        phosphates = {(atom.chain, atom.resid) for atom in members if atom.name.upper() == "P"}
        return ChargeResult(
            float(-len(phosphates)),
            "estimated",
            "nucleic-acid-phosphate-count",
            "One negative charge was assigned per explicit phosphate; the force-field topology is final.",
        )

    if component.kind == "ion" and component.residue_names:
        value = ION_CHARGES.get(component.residue_names[0].upper())
        if value is not None:
            return ChargeResult(float(value), "estimated", "known-ion", "Known monatomic-ion formal charge.")

    return ChargeResult(
        None,
        "pending",
        "topology-required",
        "The coordinate file does not encode a defensible net charge; automatic parameterization/topology is required.",
    )


def _write_component_pdb(source: Path, component: Component, output: Path) -> None:
    source_lines = Path(source).read_text(encoding="utf-8", errors="replace").splitlines()
    lines = ["REMARK 950 AutoGMX temporary charge-estimation structure"]
    for index in sorted(set(component.atom_indices)):
        if 0 <= index < len(source_lines):
            raw = source_lines[index]
            if raw[0:6].strip().upper() in {"ATOM", "HETATM"}:
                lines.append(raw)
    lines.extend(["TER", "END"])
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _mol2_charge(path: Path) -> float:
    in_atoms = False
    total = 0.0
    count = 0
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if raw.startswith("@<TRIPOS>ATOM"):
            in_atoms = True
            continue
        if raw.startswith("@<TRIPOS>"):
            if in_atoms:
                break
            continue
        if not in_atoms or not raw.strip():
            continue
        fields = raw.split()
        if len(fields) < 9:
            raise ValidationError(f"Open Babel produced a malformed MOL2 atom row: {raw}")
        total += float(fields[8])
        count += 1
    if count == 0:
        raise ValidationError("Open Babel MOL2 output contains no atoms")
    return total


def estimate_component_charge_automatically(
    source: Path,
    atoms: Iterable[AtomRecord],
    component: Component,
    ph: float,
    *,
    obabel: str | None = None,
) -> ChargeResult:
    """Estimate charge, using Open Babel for an otherwise unknown PDB ligand."""
    base = estimate_component_charge(atoms, component)
    if base.net_charge is not None or Path(source).suffix.lower() != ".pdb":
        return base
    executable = obabel or shutil.which("obabel")
    if not executable:
        return base
    try:
        with tempfile.TemporaryDirectory(prefix="autogmx-charge-") as temporary:
            directory = Path(temporary)
            pdb = directory / "component.pdb"
            mol2 = directory / "component.mol2"
            _write_component_pdb(Path(source), component, pdb)
            completed = subprocess.run(
                [str(executable), str(pdb), "-O", str(mol2), "-p", f"{float(ph):g}"],
                cwd=directory,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
                check=False,
            )
            if completed.returncode != 0 or not mol2.is_file():
                return ChargeResult(
                    None,
                    "pending",
                    "topology-required",
                    "Open Babel charge estimation failed; ACPYPE/imported topology will determine the charge.",
                )
            partial_total = _mol2_charge(mol2)
            rounded = round(partial_total)
            if not math.isclose(partial_total, rounded, abs_tol=0.15):
                return ChargeResult(
                    None,
                    "pending",
                    "topology-required",
                    f"Open Babel partial-charge sum {partial_total:.4f} was not close to an integer.",
                )
            warning = ""
            if "warning" in completed.stderr.lower():
                warning = " Open Babel emitted a warning; inspect the generated topology carefully."
            return ChargeResult(
                float(rounded),
                "estimated",
                "openbabel-gasteiger-at-target-ph",
                f"Open Babel at pH {float(ph):g} gave partial-charge sum {partial_total:.4f}; rounded to {rounded:+d}."
                + warning,
            )
    except (OSError, subprocess.SubprocessError, ValueError, ValidationError) as exc:
        return ChargeResult(None, "pending", "topology-required", f"Automatic pre-topology estimate unavailable: {exc}")


def charge_from_itp(path: Path) -> ChargeResult:
    """Read the exact molecule charge from an imported GROMACS ITP."""
    from .ligand import parse_itp_atoms

    _name, atoms = parse_itp_atoms(Path(path))
    charge = sum(atom[3] for atom in atoms)
    if not math.isclose(charge, round(charge), abs_tol=0.05):
        raise ValidationError(f"Imported ITP has non-integral net charge {charge:.4f}: {path}")
    return ChargeResult(charge, "exact", "imported-itp", "Summed the [ atoms ] charge column.")


def parse_topology_molecule_charges(topology: Path) -> dict[str, float]:
    """Return per-molecule-type charge sums from a local GROMACS topology tree."""
    charges: dict[str, float] = {}
    visited: set[Path] = set()

    def visit(path: Path) -> None:
        path = path.resolve()
        if path in visited or not path.is_file():
            return
        visited.add(path)
        section = ""
        molecule: str | None = None
        need_molecule_name = False
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            include = re.match(r'^\s*#include\s+"([^"]+)"', raw)
            if include:
                local = (path.parent / include.group(1)).resolve()
                if local.is_file():
                    visit(local)
                continue
            line = raw.split(";", 1)[0].strip()
            header = re.match(r"^\[\s*([^]]+)\s*\]", line)
            if header:
                section = header.group(1).strip().lower()
                need_molecule_name = section == "moleculetype"
                continue
            if not line or line.startswith("#"):
                continue
            fields = line.split()
            if section == "moleculetype" and need_molecule_name:
                molecule = fields[0]
                charges.setdefault(molecule, 0.0)
                need_molecule_name = False
            elif section == "atoms" and molecule:
                if len(fields) < 7:
                    raise ValidationError(f"Malformed [ atoms ] row in {path}: {raw}")
                try:
                    charges[molecule] += float(fields[6])
                except ValueError as exc:
                    raise ValidationError(f"Invalid atom charge in {path}: {raw}") from exc

    visit(Path(topology))
    if not charges:
        raise ValidationError(f"No molecule charges could be read from topology: {topology}")
    return charges


def parse_topology_molecule_atom_counts(topology: Path) -> dict[str, int]:
    """Return the number of atoms in each local ``[ moleculetype ]``."""
    counts: dict[str, int] = {}
    visited: set[Path] = set()

    def visit(path: Path) -> None:
        path = path.resolve()
        if path in visited or not path.is_file():
            return
        visited.add(path)
        section = ""
        molecule: str | None = None
        need_molecule_name = False
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            include = re.match(r'^\s*#include\s+"([^"]+)"', raw)
            if include:
                local = (path.parent / include.group(1)).resolve()
                if local.is_file():
                    visit(local)
                continue
            line = raw.split(";", 1)[0].strip()
            header = re.match(r"^\[\s*([^]]+)\s*\]", line)
            if header:
                section = header.group(1).strip().lower()
                need_molecule_name = section == "moleculetype"
                continue
            if not line or line.startswith("#"):
                continue
            fields = line.split()
            if section == "moleculetype" and need_molecule_name:
                molecule = fields[0]
                counts.setdefault(molecule, 0)
                need_molecule_name = False
            elif section == "atoms" and molecule:
                counts[molecule] += 1

    visit(Path(topology))
    if not counts:
        raise ValidationError(f"No molecule atom counts could be read from topology: {topology}")
    return counts


def parse_topology_molecule_sequence(topology: Path) -> list[tuple[str, int]]:
    """Read the ordered molecule counts from the root topology."""
    section = ""
    sequence: list[tuple[str, int]] = []
    for raw in Path(topology).read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split(";", 1)[0].strip()
        header = re.match(r"^\[\s*([^]]+)\s*\]", line)
        if header:
            section = header.group(1).strip().lower()
            continue
        if section != "molecules" or not line or line.startswith("#"):
            continue
        fields = line.split()
        if len(fields) < 2:
            raise ValidationError(f"Malformed [ molecules ] row in {topology}: {raw}")
        try:
            count = int(fields[1])
        except ValueError as exc:
            raise ValidationError(f"Invalid molecule count in {topology}: {raw}") from exc
        if count < 0:
            raise ValidationError(f"Negative molecule count in {topology}: {raw}")
        sequence.append((fields[0], count))
    if not sequence:
        raise ValidationError(f"No [ molecules ] entries in topology: {topology}")
    return sequence


def attach_component_atom_ranges(
    component_charges: list[dict[str, Any]], topology: Path
) -> list[dict[str, Any]]:
    """Attach pre-solvation GRO atom ranges for every selected component."""
    atom_counts = parse_topology_molecule_atom_counts(topology)
    ranges: dict[str, list[tuple[int, int]]] = {}
    cursor = 1
    for molecule, copies in parse_topology_molecule_sequence(topology):
        if molecule not in atom_counts:
            raise ValidationError(f"No [ atoms ] definition found for molecule type {molecule!r}")
        atom_count = atom_counts[molecule]
        for _copy in range(copies):
            ranges.setdefault(molecule, []).append((cursor, cursor + atom_count - 1))
            cursor += atom_count
    used: dict[str, int] = {}
    for item in component_charges:
        molecule = str(item["molecule_type"])
        occurrence = used.get(molecule, 0)
        candidates = ranges.get(molecule, [])
        if occurrence >= len(candidates):
            raise ValidationError(
                f"Cannot assign coordinate atom range for {item['component_id']} / {molecule}"
            )
        start, end = candidates[occurrence]
        used[molecule] = occurrence + 1
        item["atom_start"] = start
        item["atom_end"] = end
        item["atom_count_topology"] = end - start + 1
    return component_charges


def resolve_component_topology_charges(
    selected: list[Component],
    molecule_charges: Mapping[str, float],
    ligand_metadata: Iterable[Mapping[str, Any]],
    ignored_molecule_types: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """Map exact molecule-type charges back to every separated component."""
    ligand_by_component = {str(item.get("component_id")): dict(item) for item in ligand_metadata}
    ligand_molecules = {str(item.get("molecule_name")) for item in ligand_by_component.values()}
    ignored = {"SOL", "WAT", "NA", "CL", "K", "MG", "CA"}
    ignored.update(str(name).upper() for name in ignored_molecule_types)
    polymer_molecules = [
        name for name in molecule_charges
        if name not in ligand_molecules and name.upper() not in ignored
    ]
    used: set[str] = set()
    results: list[dict[str, Any]] = []
    polymer_components = [component for component in selected if component.kind in POLYMER_TYPES]

    def exact_integral_charge(value: float, label: str) -> float:
        if not math.isfinite(value) or not math.isclose(value, round(value), abs_tol=0.05):
            raise ValidationError(f"Topology charge for {label} is not integral: {value:.6f} e")
        return float(int(round(value)))

    for index, component in enumerate(selected, 1):
        if component.id in ligand_by_component:
            metadata = ligand_by_component[component.id]
            molecule = str(metadata.get("molecule_name"))
            if not molecule or molecule not in molecule_charges:
                raise ValidationError(
                    f"Ligand molecule type for {component.id} is missing from the final topology: {molecule!r}"
                )
            topology_charge = float(molecule_charges[molecule])
            metadata_charge = float(metadata.get("net_charge", topology_charge))
            if not math.isclose(metadata_charge, topology_charge, abs_tol=0.05):
                raise ValidationError(
                    f"Ligand charge mismatch for {component.id}: prepared={metadata_charge:.6f}, "
                    f"topology={topology_charge:.6f}"
                )
            charge = exact_integral_charge(topology_charge, component.id)
            source = "gromacs-ligand-itp"
        else:
            chain_token = re.compile(rf"(?:^|_)chain_{re.escape(component.chain)}(?:$|_)", re.I)
            candidates = [name for name in polymer_molecules if name not in used and chain_token.search(name)]
            if not candidates and len(polymer_components) == 1:
                candidates = [name for name in polymer_molecules if name not in used]
            if len(candidates) != 1:
                raise ValidationError(
                    f"Cannot map generated topology molecule type to {component.id} ({component.label}); "
                    f"candidates={candidates or polymer_molecules}"
                )
            molecule = candidates[0]
            used.add(molecule)
            charge = exact_integral_charge(float(molecule_charges[molecule]), component.id)
            source = "gromacs-pdb2gmx-topology"
        results.append({
            "component_id": component.id,
            "component_label": component.label,
            "component_kind": component.kind,
            "file": f"component_{index}.pdb",
            "molecule_type": molecule,
            "net_charge_e": charge,
            "status": "exact",
            "source": source,
            # The sum of the topology partial charges is numerically exact to
            # the validated integral molecular charge.  That does not make the
            # chosen protonation/tautomer/force-field model experimentally
            # certain, so keep the two uncertainty concepts separate.
            "numerical_uncertainty_e": 0.0,
            "chemical_state_uncertainty": "model-dependent-not-quantified",
            "uncertainty_basis": (
                "Exact integral sum of the generated GROMACS [ atoms ] charges; "
                "protonation, tautomer and force-field assignment remain model-dependent."
            ),
        })
    return results


def _display_charge(value: float) -> str:
    if math.isclose(value, round(value), abs_tol=1e-6):
        return f"{int(round(value)):+d}"
    return f"{value:+.6f}"


def annotate_component_pdb(
    path: Path,
    charge: float,
    source: str,
    *,
    numerical_uncertainty_e: float = 0.0,
    chemical_state_uncertainty: str = "model-dependent-not-quantified",
) -> None:
    """Add or replace machine-readable charge evidence in a separated PDB."""
    if not Path(path).is_file():
        raise ValidationError(f"Separated component structure is missing: {path}")
    lines = [
        line for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        if not line.startswith((
            "REMARK 951 AUTOGMX NET CHARGE",
            "REMARK 952 AUTOGMX CHARGE UNCERTAINTY",
        ))
    ]
    remark = f"REMARK 951 AUTOGMX NET CHARGE {_display_charge(charge)} e SOURCE {source}"
    uncertainty = (
        "REMARK 952 AUTOGMX CHARGE UNCERTAINTY "
        f"NUMERICAL {float(numerical_uncertainty_e):g} e "
        f"CHEMICAL_STATE {chemical_state_uncertainty}"
    )
    insert_at = 1 if lines and lines[0].startswith("REMARK") else 0
    lines[insert_at:insert_at] = [remark, uncertainty]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_component_charge_outputs(
    results: list[Mapping[str, Any]],
    structure_dir: Path,
    reports_dir: Path,
) -> dict[str, str]:
    """Write JSON/CSV/Markdown evidence and annotate both separated files."""
    structure_dir, reports_dir = Path(structure_dir), Path(reports_dir)
    json_path = structure_dir / "component_charges.json"
    csv_path = structure_dir / "component_charges.csv"
    report_path = reports_dir / "component_charges.md"
    json_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "component_id", "component_label", "component_kind", "file",
            "molecule_type", "net_charge_e", "status", "source",
            "numerical_uncertainty_e", "chemical_state_uncertainty",
            "uncertainty_basis",
            "atom_start", "atom_end", "atom_count_topology",
        ])
        writer.writeheader()
        writer.writerows(dict(item) for item in results)
    report_lines = [
        "# Separated component charge report",
        "",
        "Final charges are sums of the generated GROMACS topology `[ atoms ]` charges.",
        "They supersede coordinate-level estimates.",
        "",
        "`numerical_uncertainty_e = 0` means the generated topology charge sum "
        "passed the integral-charge check; it does not remove chemical-state/model uncertainty.",
        "",
        "| File | Component | Molecule type | Net charge (e) | Numerical uncertainty (e) | Chemical-state uncertainty | Source |",
        "|---|---|---|---:|---:|---|---|",
    ]
    for item in results:
        charge = float(item["net_charge_e"])
        report_lines.append(
            f"| `{item['file']}` | {item['component_id']} — {item['component_label']} | "
            f"`{item['molecule_type']}` | {_display_charge(charge)} | "
            f"{float(item.get('numerical_uncertainty_e', 0.0)):g} | "
            f"`{item.get('chemical_state_uncertainty', 'not-recorded')}` | "
            f"`{item['source']}` |"
        )
        annotate_component_pdb(
            structure_dir / str(item["file"]), charge, str(item["source"]),
            numerical_uncertainty_e=float(item.get("numerical_uncertainty_e", 0.0)),
            chemical_state_uncertainty=str(
                item.get("chemical_state_uncertainty", "model-dependent-not-quantified")
            ),
        )
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "csv": str(csv_path), "report": str(report_path)}
