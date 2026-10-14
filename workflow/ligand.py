"""Ligand topology import/ACPYPE generation and consistency checks."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from . import wsl_backend
from .acpype_command import build_acpype_command
from .chemical_state import SelectedMolecularState, validate_selected_state
from .route_decision import evaluate_standard_route
from .ligand_state_resolver import resolve_state_from_canonical_smiles
from .components import IONS, WATERS, identify_components, parse_pdb_atoms
from .errors import CommandExecutionError, ConfigurationError, DependencyError, ValidationError
from .ligand_identity import (
    LigandIdentity, identify_ligand_component, verify_rcsb_candidate,
)
from .runner import CommandRunner


ACPYPE_REQUIRED_COMMANDS = ("acpype", "obabel", "antechamber")
# A normal small-molecule ACPYPE/Antechamber job usually finishes in minutes.
# Keep a generous ceiling for larger ligands, but never leave the desktop GUI
# blocked forever when AmberTools or WSL gets stuck.
ACPYPE_TIMEOUT_SECONDS = 30 * 60
_ATOMIC_REPLACE_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)
_ELEMENT_ELECTRONS = {"H": 1, "C": 6, "N": 7, "O": 8, "F": 9, "P": 15,
                      "S": 16, "CL": 17, "BR": 35, "I": 53, "B": 5, "SI": 14}


def _replace_with_windows_retry(source: Path, destination: Path) -> None:
    """Publish a staged ligand file despite a brief Windows sharing lock."""
    for attempt in range(len(_ATOMIC_REPLACE_RETRY_DELAYS) + 1):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if os.name != "nt" or attempt >= len(_ATOMIC_REPLACE_RETRY_DELAYS):
                raise
            time.sleep(_ATOMIC_REPLACE_RETRY_DELAYS[attempt])


def _validate_mol2_electronic_parity(
    path: Path, net_charge: int, multiplicity: int = 1, *,
    selected_state: SelectedMolecularState | None = None,
) -> None:
    """Necessary parity check for the explicit atoms in the pre-ACPYPE MOL2.

    SYBYL element types, not atom names, identify nuclei. This cannot prove
    hydrogen completeness, protonation relevance, or a ground electronic state.
    """
    if type(net_charge) is not int:
        raise ConfigurationError("FORMAL_CHARGE_STATE_INCONSISTENT: integer charge required")
    if type(multiplicity) is not int or multiplicity < 1:
        raise ConfigurationError("MULTIPLICITY_UNRESOLVED")
    if selected_state is not None:
        issues = validate_selected_state(selected_state)
        if issues:
            raise ConfigurationError("; ".join(issues))
        if (net_charge != selected_state.net_formal_charge
                or multiplicity != selected_state.multiplicity):
            raise ConfigurationError(
                "POST_NORMALIZATION_CHEMICAL_STATE_MISMATCH: requested charge/multiplicity differs from selected state")
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    try:
        header = next(i for i, line in enumerate(lines) if line.strip().upper() == "@<TRIPOS>MOLECULE")
        expected_atoms = int(lines[header + 2].split()[0])
    except (StopIteration, IndexError, ValueError) as exc:
        raise ConfigurationError("ELECTRON_COUNT_UNRESOLVED: invalid MOL2 atom count") from exc
    atomic_numbers = []
    ids = set()
    inside = False
    for raw in lines:
        line = raw.strip()
        if line.upper() == "@<TRIPOS>ATOM":
            if inside or atomic_numbers:
                raise ConfigurationError("ELECTRON_COUNT_UNRESOLVED: multiple atom sections")
            inside = True
            continue
        if line.startswith("@<TRIPOS>"):
            inside = False
        if not inside or not line or line.startswith("#"):
            continue
        fields = line.split()
        if len(fields) < 6 or fields[0] in ids:
            raise ConfigurationError("ELECTRON_COUNT_UNRESOLVED: malformed/duplicate MOL2 atom")
        ids.add(fields[0])
        symbol = fields[5].split(".", 1)[0].upper()
        if symbol not in _ELEMENT_ELECTRONS:
            raise ConfigurationError(
                f"ELECTRON_COUNT_UNRESOLVED: unsupported/ambiguous atom type {fields[5]}")
        atomic_numbers.append(_ELEMENT_ELECTRONS[symbol])
    if not atomic_numbers or len(atomic_numbers) != expected_atoms:
        raise ConfigurationError("ELECTRON_COUNT_UNRESOLVED: missing/incomplete atom records")
    # Composition is necessary, not proof of matching graph/protonation sites.
    # Compare the full multiset, since electron parity (or sum Z) alone misses
    # two-H loss and isoelectronic substitutions. Atom reordering is allowed.
    if selected_state is not None and sorted(atomic_numbers) != sorted(
        atom.atomic_number for atom in selected_state.atoms
    ):
        raise ConfigurationError(
            "POST_NORMALIZATION_CHEMICAL_STATE_MISMATCH: normalized MOL2 nuclear composition differs from selected state")
    electrons = sum(atomic_numbers) - net_charge
    if electrons < 0:
        raise ConfigurationError("ELECTRON_COUNT_UNRESOLVED: negative electron count")
    if electrons % 2 != (multiplicity + 1) % 2:
        raise ConfigurationError(
            "ELECTRON_MULTIPLICITY_PARITY_MISMATCH: "
            f"MOL2 contains {electrons} electrons at charge {net_charge:+d}; "
            f"multiplicity {multiplicity} is incompatible. Select a valid molecular state before ACPYPE.")
    # Parity is mathematical; whether AutoGMX approves the standard automatic
    # route is a separate policy layer (V4 spec section 28).  Metal centres are
    # already rejected above because their SYBYL types are unsupported here.
    decision = evaluate_standard_route(
        electron_count=electrons, multiplicity=multiplicity,
        radical_electrons=0, metal=False,
    )
    if decision.status != "READY":
        raise ConfigurationError(f"{decision.reason_code}: {decision.detail or ''}".strip())


def _record_parameterization_attempt(
    output_dir: Path,
    source: str,
    status: str,
    details: Mapping[str, Any],
    error: BaseException | None = None,
) -> Path:
    """Persist both the latest ligand attempt and append-only history."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {
        "schema_version": 1,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "status": status.upper(),
        "details": dict(details),
    }
    if error is not None:
        record["error"] = {"type": type(error).__name__, "message": str(error)}
    latest = output_dir / "parameterization_record.json"
    temporary = latest.with_name(latest.name + ".tmp")
    temporary.write_text(
        json.dumps(record, indent=2, ensure_ascii=False, default=str), encoding="utf-8",
    )
    temporary.replace(latest)
    with (output_dir / "parameterization_history.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    return latest


def missing_acpype_commands() -> list[str]:
    """Return the exact missing executable set for ACPYPE/GAFF2."""
    return [name for name in ACPYPE_REQUIRED_COMMANDS if not shutil.which(name)]


@dataclass(frozen=True)
class LigandFiles:
    """Validated GROMACS ligand inputs."""

    itp: Path
    gro: Path
    prm: Path | None
    molecule_name: str
    residue_name: str
    atom_count: int
    net_charge: float


@dataclass(frozen=True)
class SelectedLigandResult:
    """GROMACS files generated directly from one selected coordinate component."""

    identity: LigandIdentity
    files: LigandFiles
    selected_pdb: Path
    identification_report: Path
    database_search: Any | None = None

    @property
    def itp(self) -> Path:
        return self.files.itp

    @property
    def gro(self) -> Path:
        return self.files.gro


@dataclass(frozen=True)
class LigandStructureDescriptors:
    """Local graph descriptors inferred from the pH-normalized MOL2."""

    canonical_smiles: str
    inchikey: str | None
    source_mol2: Path
    source_sha256: str
    perception: str
    warnings: tuple[str, ...]
    record_path: Path

    def as_dict(self) -> dict[str, Any]:
        return {
            "canonical_smiles": self.canonical_smiles,
            "inchikey": self.inchikey,
            "source_mol2": str(self.source_mol2),
            "source_sha256": self.source_sha256,
            "perception": self.perception,
            "warnings": list(self.warnings),
            "record_path": str(self.record_path),
        }


@dataclass(frozen=True)
class Mol2Inspection:
    """ACPYPE-facing facts obtained while normalizing one MOL2 file."""

    atom_count: int
    bond_count: int
    residue_name: str
    inferred_charge: int | None
    renamed_atom_count: int = 0


def normalize_mol2_for_acpype(path: Path, residue_name: str) -> Mol2Inspection:
    """Validate and normalize an Open Babel MOL2 before invoking ACPYPE.

    ACPYPE 2023.10.27 can raise an opaque ``StopIteration`` when Antechamber
    emits no ATOM records.  Open Babel may also omit MOL2 substructure fields,
    leaving ACPYPE without a residue name.  Reject an empty/bondless molecule
    early and make every atom explicitly belong to one residue.
    """
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise ValidationError(f"Open Babel did not create a usable MOL2 file: {path}")
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    section_indices = {
        line.strip().upper(): index
        for index, line in enumerate(lines)
        if line.strip().upper().startswith("@<TRIPOS>")
    }
    atom_header = section_indices.get("@<TRIPOS>ATOM")
    if atom_header is None:
        raise ValidationError(
            f"Open Babel output has no @<TRIPOS>ATOM section: {path}. "
            "For RCSB placeholders such as UNL, provide the real ligand code or a real SDF/MOL2/SMILES."
        )

    safe_residue = re.sub(r"[^A-Za-z0-9]", "", str(residue_name).upper())[:3] or "LIG"
    if safe_residue[0].isdigit():
        safe_residue = ("R" + safe_residue)[:3]
    # Tripos/Amber identifiers are ASCII.  Open Babel may copy a Unicode title
    # or comment from a docking file into MOL2; tleap can then preserve locale
    # bytes in PRMTOP while ACPYPE 2023.10.27 reads that file as UTF-8.  Keep
    # all structural fields and replace only unsupported text characters.
    lines = [line.encode("ascii", errors="replace").decode("ascii") for line in lines]
    molecule_header = section_indices.get("@<TRIPOS>MOLECULE")
    if molecule_header is not None and molecule_header + 1 < len(lines):
        lines[molecule_header + 1] = safe_residue
    atom_end = next(
        (index for index in range(atom_header + 1, len(lines)) if lines[index].strip().upper().startswith("@<TRIPOS>")),
        len(lines),
    )
    atom_rows = [raw for raw in lines[atom_header + 1:atom_end] if raw.strip()]
    original_names: set[str] = set()
    for raw in atom_rows:
        fields = raw.split()
        if len(fields) >= 2 and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,3}", fields[1]):
            original_names.add(fields[1].upper())

    atom_count = 0
    atom_ids: set[int] = set()
    assigned_atom_names: set[str] = set()
    generated_name_counters: dict[str, int] = {}
    renamed_atom_count = 0
    charge_values: list[float] = []
    every_atom_had_charge = True
    normalized_atoms: list[str] = []
    for raw in atom_rows:
        fields = raw.split()
        if len(fields) < 6:
            raise ValidationError(f"Malformed MOL2 atom row in {path}: {raw}")
        try:
            atom_id = int(fields[0])
            coordinates = tuple(float(fields[index]) for index in (2, 3, 4))
        except ValueError as exc:
            raise ValidationError(f"Invalid MOL2 atom number/coordinates in {path}: {raw}") from exc
        if not all(math.isfinite(value) for value in coordinates):
            raise ValidationError(f"Non-finite MOL2 coordinates in {path}: {raw}")
        if atom_id in atom_ids:
            raise ValidationError(f"Duplicate MOL2 atom id {atom_id} in {path}")
        original_name = fields[1]
        name_key = original_name.upper()
        valid_name = bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,3}", original_name))
        if not valid_name or name_key in assigned_atom_names:
            type_prefix = re.sub(r"[^A-Za-z]", "", fields[5].split(".", 1)[0]).upper()
            fallback_prefix = re.sub(r"[^A-Za-z]", "", original_name).upper()
            prefix = (type_prefix or fallback_prefix or "X")[:2]
            max_counter = (10 ** (4 - len(prefix))) - 1
            counter = generated_name_counters.get(prefix, 0)
            replacement = ""
            while counter < max_counter:
                counter += 1
                candidate = f"{prefix}{counter}"
                candidate_key = candidate.upper()
                if candidate_key not in assigned_atom_names and candidate_key not in original_names:
                    replacement = candidate
                    break
            generated_name_counters[prefix] = counter
            if not replacement:
                raise ValidationError(
                    f"Cannot generate a unique four-character MOL2 atom name for {original_name!r} in {path}"
                )
            fields[1] = replacement
            name_key = replacement.upper()
            renamed_atom_count += 1
        atom_ids.add(atom_id)
        assigned_atom_names.add(name_key)
        atom_count += 1
        had_charge = len(fields) >= 9
        every_atom_had_charge = every_atom_had_charge and had_charge
        while len(fields) < 9:
            fields.append("0.000000" if len(fields) == 8 else "1" if len(fields) == 6 else safe_residue)
        fields[6] = "1"
        fields[7] = safe_residue
        if had_charge:
            try:
                charge_values.append(float(fields[8]))
            except ValueError:
                every_atom_had_charge = False
        normalized_atoms.append(" ".join(fields))
    if atom_count == 0:
        raise ValidationError(
            f"Open Babel generated an empty MOL2 file: {path}. "
            "UNL is an RCSB unknown-ligand placeholder and has no coordinates; use the real CCD code, "
            "the selected docking ligand, or a real SDF/MOL2/SMILES."
        )
    lines[atom_header + 1:atom_end] = normalized_atoms

    # Recompute section positions after normalizing atom rows.
    section_indices = {
        line.strip().upper(): index
        for index, line in enumerate(lines)
        if line.strip().upper().startswith("@<TRIPOS>")
    }
    bond_header = section_indices.get("@<TRIPOS>BOND")
    bond_count = 0
    if bond_header is not None:
        bond_end = next(
            (index for index in range(bond_header + 1, len(lines)) if lines[index].strip().upper().startswith("@<TRIPOS>")),
            len(lines),
        )
        for raw in lines[bond_header + 1:bond_end]:
            if not raw.strip():
                continue
            fields = raw.split()
            if len(fields) < 4:
                raise ValidationError(f"Malformed MOL2 bond row in {path}: {raw}")
            try:
                left, right = int(fields[1]), int(fields[2])
            except ValueError as exc:
                raise ValidationError(f"Invalid MOL2 bond atom id in {path}: {raw}") from exc
            if left not in atom_ids or right not in atom_ids:
                raise ValidationError(f"MOL2 bond references a missing atom in {path}: {raw}")
            bond_count += 1
    if atom_count > 1 and bond_count == 0:
        raise ValidationError(
            f"Open Babel MOL2 contains {atom_count} atoms but no bonds: {path}. "
            "Use an SDF/MOL2/SMILES with explicit bond orders instead of an unknown RCSB placeholder."
        )

    section_indices = {
        line.strip().upper(): index
        for index, line in enumerate(lines)
        if line.strip().upper().startswith("@<TRIPOS>")
    }
    substructure_header = section_indices.get("@<TRIPOS>SUBSTRUCTURE")
    substructure_row = f"1 {safe_residue} 1 TEMP 0 **** **** 0 ROOT"
    if substructure_header is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(["@<TRIPOS>SUBSTRUCTURE", substructure_row])
    else:
        substructure_end = next(
            (index for index in range(substructure_header + 1, len(lines)) if lines[index].strip().upper().startswith("@<TRIPOS>")),
            len(lines),
        )
        lines[substructure_header + 1:substructure_end] = [substructure_row]

    inferred_charge: int | None = None
    if every_atom_had_charge and len(charge_values) == atom_count:
        total = sum(charge_values)
        rounded = round(total)
        if math.isclose(total, rounded, abs_tol=0.15):
            inferred_charge = int(rounded)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return Mol2Inspection(
        atom_count, bond_count, safe_residue, inferred_charge, renamed_atom_count,
    )


def _repair_acpype_prmtop_encoding(
    output_dir: Path, molecule_basename: str,
) -> list[tuple[Path, int]]:
    """Make a failed ACPYPE PRMTOP ASCII-readable without changing field widths."""
    generated = Path(output_dir) / f"{molecule_basename}.acpype"
    repaired: list[tuple[Path, int]] = []
    for path in generated.glob("*_AC.prmtop"):
        payload = path.read_bytes()
        try:
            payload.decode("utf-8")
        except UnicodeDecodeError:
            replacement_count = sum(byte >= 128 for byte in payload)
            backup = path.with_name(path.name + ".autogmx-nonutf8.bak")
            if not backup.exists():
                shutil.copy2(path, backup)
            normalized = bytes(byte if byte < 128 else ord("?") for byte in payload)
            temporary = path.with_name(path.name + ".autogmx-encoding.tmp")
            temporary.write_bytes(normalized)
            _replace_with_windows_retry(temporary, path)
            repaired.append((path, replacement_count))
    return repaired


def _run_acpype_with_encoding_retry(
    command: list[str],
    *,
    output_dir: Path,
    molecule_basename: str,
    mol2: Path,
    runner: CommandRunner,
) -> None:
    """Retry only ACPYPE's known PRMTOP decoding failure, reusing completed work."""
    try:
        runner.run(
            command, cwd=output_dir, required_inputs=[mol2],
            timeout=ACPYPE_TIMEOUT_SECONDS,
        )
        return
    except CommandExecutionError as exc:
        error_text = str(exc).casefold()
        is_encoding_failure = (
            "utf-8" in error_text
            and ("unicodedecodeerror" in error_text or "codec can't decode" in error_text)
        )
        repaired = (
            _repair_acpype_prmtop_encoding(output_dir, molecule_basename)
            if is_encoding_failure else []
        )
        if not repaired:
            raise
    runner.logger.warning(
        "ACPYPE generated a non-UTF-8 PRMTOP; repaired %s byte(s) and resumed conversion: %s",
        sum(count for _path, count in repaired),
        ", ".join(str(path) for path, _count in repaired),
    )
    runner.run(
        command, cwd=output_dir, required_inputs=[mol2],
        timeout=ACPYPE_TIMEOUT_SECONDS,
    )


def copy_flattened_parameter_package(
    source_itp: Path,
    destination_itp: Path,
    source_prm: Path | None = None,
    destination_prm: Path | None = None,
) -> Path | None:
    """Copy one reviewed ITP/PRM pair without breaking relative includes.

    AutoGMX installs the explicit PRM before every ``moleculetype``.  A direct
    include of that same PRM is therefore removed from the copied ITP.  Any
    other include (quoted, angle-bracket, or macro form) is rejected because
    renaming a partial CHARMM-GUI/third-party package would otherwise leave a
    hidden dependency that fails only later at ``grompp``.
    """
    source_itp = Path(source_itp)
    destination_itp = Path(destination_itp)
    if not source_itp.is_file():
        raise ConfigurationError(f"Reviewed ITP file not found: {source_itp}")
    if source_prm is not None:
        source_prm = Path(source_prm)
        if not source_prm.is_file():
            raise ConfigurationError(f"Configured PRM file not found: {source_prm}")
        if destination_prm is None:
            raise ConfigurationError("A destination PRM path is required when importing a PRM")

    flattened: list[str] = []
    for raw in source_itp.read_text(encoding="utf-8", errors="replace").splitlines():
        direct = re.match(r'^\s*#\s*include\s+"([^"]+)"\s*(?:;.*)?$', raw)
        if direct and source_prm is not None:
            included = (source_itp.parent / direct.group(1)).resolve()
            if included == source_prm.resolve():
                continue
        if re.match(r"^\s*#\s*include\b", raw):
            raise ValidationError(
                f"Imported ITP has an untracked #include dependency: {raw.strip()}. "
                "Provide a flattened reviewed ITP plus at most one explicit PRM."
            )
        flattened.append(raw)
    destination_itp.parent.mkdir(parents=True, exist_ok=True)
    destination_itp.write_text("\n".join(flattened) + "\n", encoding="utf-8")

    if source_prm is None:
        return None
    prm_text = source_prm.read_text(encoding="utf-8", errors="replace")
    if re.search(r"^\s*#\s*include\b", prm_text, re.M):
        raise ValidationError(
            "Imported PRM has a nested #include dependency; provide one flattened reviewed parameter include"
        )
    assert destination_prm is not None
    shutil.copy2(source_prm, destination_prm)
    return destination_prm


def _sections(path: Path) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split(";", 1)[0].strip()
        match = re.match(r"^\[\s*([^]]+)\s*\]", line)
        if match:
            current = match.group(1).strip().lower()
            sections.setdefault(current, [])
        elif current and line and not line.startswith("#"):
            sections[current].append(line)
    return sections


def parse_itp_atoms(path: Path) -> tuple[str, list[tuple[int, str, str, float]]]:
    """Parse molecule name and ``nr/type/residue/atom/charge`` from an ITP."""
    sections = _sections(path)
    molecule_lines = sections.get("moleculetype", [])
    if not molecule_lines:
        raise ValidationError(f"No [ moleculetype ] in {path}")
    molecule_name = molecule_lines[0].split()[0]
    atoms: list[tuple[int, str, str, float]] = []
    for line in sections.get("atoms", []):
        fields = line.split()
        if len(fields) < 7:
            raise ValidationError(f"Malformed [ atoms ] row in {path}: {line}")
        try:
            atoms.append((int(fields[0]), fields[4], fields[3], float(fields[6])))
        except ValueError as exc:
            raise ValidationError(f"Malformed atom number/charge in {path}: {line}") from exc
    if not atoms:
        raise ValidationError(f"No [ atoms ] entries in {path}")
    return molecule_name, atoms


def parse_gro_atom_names(path: Path) -> tuple[list[str], list[str]]:
    """Return GRO atom and residue names."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        count = int(lines[1].strip())
    except (IndexError, ValueError) as exc:
        raise ValidationError(f"Invalid GRO file: {path}") from exc
    if len(lines) < count + 3:
        raise ValidationError(f"Truncated GRO file: {path}")
    atom_names = [line.ljust(20)[10:15].strip() for line in lines[2:2 + count]]
    residue_names = [line.ljust(10)[5:10].strip() for line in lines[2:2 + count]]
    return atom_names, residue_names


def parse_gro_residue_instances(path: Path) -> list[tuple[int, str]]:
    """Return contiguous residue instances from a GRO file in coordinate order."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        count = int(lines[1].strip())
    except (IndexError, ValueError) as exc:
        raise ValidationError(f"Invalid GRO file: {path}") from exc
    if len(lines) < count + 3:
        raise ValidationError(f"Truncated GRO file: {path}")
    result: list[tuple[int, str]] = []
    previous: tuple[int, str] | None = None
    for line in lines[2:2 + count]:
        padded = line.ljust(10)
        try:
            current = (int(padded[0:5]), padded[5:10].strip())
        except ValueError as exc:
            raise ValidationError(f"Invalid GRO residue number in {path}: {line}") from exc
        if current != previous:
            result.append(current)
            previous = current
    return result


def pdb_to_gro(pdb: Path, gro: Path, title: str = "Ligand coordinates from docking pose") -> None:
    """Convert PDB Cartesian coordinates (Å) to a coordinate-only GRO (nm)."""
    atoms = parse_pdb_atoms(pdb)
    lines = [title, str(len(atoms))]
    for number, atom in enumerate(atoms, 1):
        try:
            resid = int("".join(ch for ch in atom.resid if ch.isdigit()) or "1")
        except ValueError:
            resid = 1
        lines.append(
            f"{resid % 100000:5d}{atom.resname[:5]:<5}{atom.name[:5]:>5}{number % 100000:5d}"
            f"{atom.x / 10:8.3f}{atom.y / 10:8.3f}{atom.z / 10:8.3f}"
        )
    lines.append("   0.00000   0.00000   0.00000")
    gro.parent.mkdir(parents=True, exist_ok=True)
    gro.write_text("\n".join(lines) + "\n", encoding="utf-8")


def validate_ligand_files(itp: Path, gro: Path, expected_charge: int | None = None) -> LigandFiles:
    """Validate coordinate/topology order, names, count and integral charge."""
    itp_text = Path(itp).read_text(encoding="utf-8", errors="replace")
    if len(re.findall(r"^\s*\[\s*moleculetype\s*\]", itp_text, re.M | re.I)) != 1:
        raise ValidationError(f"Imported ITP must define exactly one [ moleculetype ]: {itp}")
    molecule_name, itp_atoms = parse_itp_atoms(itp)
    gro_names, residue_names = parse_gro_atom_names(gro)
    if len(itp_atoms) != len(gro_names):
        raise ValidationError(
            f"Ligand atom-count mismatch: ITP={len(itp_atoms)}, GRO={len(gro_names)}"
        )
    topology_names = [item[1] for item in itp_atoms]
    mismatches = [
        f"{index + 1}:{left}!={right}"
        for index, (left, right) in enumerate(zip(topology_names, gro_names))
        if left != right
    ]
    if mismatches:
        raise ValidationError(
            "Ligand atom names/order differ between topology and coordinates: "
            + ", ".join(mismatches[:20])
        )
    net_charge = sum(item[3] for item in itp_atoms)
    if abs(net_charge - round(net_charge)) > 0.05:
        raise ValidationError(f"Ligand topology has non-integral total charge {net_charge:.4f}")
    if expected_charge is not None and not math.isclose(net_charge, expected_charge, abs_tol=0.05):
        raise ValidationError(
            f"Ligand charge {net_charge:.3f} does not match configured charge {expected_charge}"
        )
    return LigandFiles(
        itp=Path(itp), gro=Path(gro), prm=None, molecule_name=molecule_name,
        residue_name=residue_names[0] if residue_names else molecule_name,
        atom_count=len(itp_atoms), net_charge=net_charge,
    )


def rename_ligand_moleculetype(ligand: LigandFiles, molecule_name: str) -> LigandFiles:
    """Give a staged ligand ITP its project-unique GROMACS molecule name.

    Imported ACPYPE packages frequently reuse a generic name such as ``L01``.
    The source package is never changed: this function only rewrites the copied
    ITP inside AutoGMX's staging topology directory.  Residue and atom names are
    intentionally left unchanged because ``[ molecules ]`` refers to the
    ``[ moleculetype ]`` identifier, not to the coordinate residue name.
    """
    target = wsl_backend.validate_basename(molecule_name)
    if ligand.molecule_name == target:
        return ligand

    itp = Path(ligand.itp)
    text = itp.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    in_moleculetype = False
    replaced = False
    for index, raw in enumerate(lines):
        header = re.match(r"^\s*\[\s*([^]]+)\s*]", raw)
        if header:
            in_moleculetype = header.group(1).strip().lower() == "moleculetype"
            continue
        if not in_moleculetype:
            continue
        content, separator, comment = raw.partition(";")
        stripped = content.strip()
        if not stripped or stripped.startswith("#"):
            continue
        row = re.match(r"^(\s*)\S+(.*)$", content)
        if row is None:
            continue
        lines[index] = row.group(1) + target + row.group(2) + (
            separator + comment if separator else ""
        )
        replaced = True
        break
    if not replaced:
        raise ValidationError(f"Cannot rename [ moleculetype ] in staged ITP: {itp}")

    temporary = itp.with_suffix(itp.suffix + ".tmp")
    temporary.write_text(
        "\n".join(lines) + ("\n" if text.endswith(("\n", "\r")) else ""),
        encoding="utf-8",
    )
    _replace_with_windows_retry(temporary, itp)
    parsed_name, _atoms = parse_itp_atoms(itp)
    if parsed_name != target:
        raise ValidationError(
            f"Staged ligand molecule rename did not persist: expected {target}, got {parsed_name}"
        )
    return replace(ligand, molecule_name=target)


def solvent_molecule_basename(component: str, fallback: str) -> str:
    """Return a short, GROMACS-safe residue/molecule name for a solvent species.

    ACPYPE labels the generated ``[ moleculetype ]`` with the ``-b`` basename,
    which becomes the residue name.  It must be alphanumeric, short and must not
    collide with a built-in water or monatomic-ion name.
    """
    cleaned = "".join(ch for ch in str(component).upper() if ch.isalnum())[:4]
    reserved = {name.upper() for name in WATERS | IONS}
    if not cleaned or cleaned in reserved:
        return fallback
    return cleaned


def _resolve_wsl_ligand_settings(config: Mapping[str, Any]):
    """Return validated WSL settings for the ligand backend, or raise with guidance."""
    settings = wsl_backend.wsl_settings_from_config(config)
    status = wsl_backend.detect_wsl()
    if not status.available:
        raise DependencyError(
            "配体参数化配置为 WSL 后端，但未检测到可用的 WSL2 发行版。请以管理员身份运行 "
            "`wsl --install -d Ubuntu`，或将 execution.ligand_backend 设为 windows/import 路线。"
            + (f"（{status.error}）" if status.error else "")
        )
    chosen = status.best_distribution(settings.distribution)
    if chosen is None:
        raise DependencyError("未找到可用的 WSL 发行版。")
    if chosen.version != 2:
        raise DependencyError(f"WSL 发行版 {chosen.name} 为 WSL1；请运行 `wsl --set-version {chosen.name} 2`。")
    settings = replace(settings, distribution=chosen.name)
    missing = wsl_backend.missing_ligand_tools(settings)
    if missing:
        # The tools may already exist in another Conda root/env — discover and
        # reuse an existing environment instead of demanding autogmx-ligand.
        upgraded, scan = wsl_backend.discover_wsl_conda(settings)
        if upgraded is not None and not wsl_backend.missing_ligand_tools(upgraded):
            return upgraded
        found_conda = (
            f"已在 {chosen.name} 发现 Conda（{scan.conda_base}），"
            "但没有任何环境同时具备 acpype/antechamber/obabel。\n"
            if scan is not None and scan.conda_base else ""
        )
        raise DependencyError(
            "未能使用当前选择的配体参数化环境。\n"
            f"已选择环境：{chosen.name} / Conda: {settings.conda_root} · {settings.conda_environment}\n"
            f"缺少命令：{', '.join(missing)}\n"
            + found_conda
            + "可选操作：\n"
            "1. 在「环境管理」页选择另一个已有环境；\n"
            "2. 只安装缺失的组件（不会重装或删除其它环境）；\n"
            "3. 重新检测；\n"
            "4. 或按下述命令安装：\n" + wsl_backend.install_guidance(settings)
        )
    return settings


_INCHIKEY_OUTPUT_RE = re.compile(r"\b[A-Z]{14}-[A-Z]{10}-[A-Z]\b")


def _descriptor_record_path(output_dir: Path, file_stem: str) -> Path:
    return Path(output_dir) / f"{file_stem}_structure_descriptors.json"


def _canonical_smiles_from_output(value: str) -> str | None:
    """Extract the first canonical SMILES token from Open Babel stdout."""
    for raw in str(value or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        token = line.split("\t", 1)[0].split(None, 1)[0].strip()
        if token and not token.startswith("InChI="):
            return token
    return None


def _write_obabel_descriptor_record(
    mol2: Path,
    output_dir: Path,
    file_stem: str,
    runner: CommandRunner,
    *,
    settings: Any | None = None,
    obabel_executable: str | None = None,
) -> Path:
    """Derive graph descriptors from an existing MOL2 without reconverting it.

    Descriptor generation is intentionally non-fatal for parameterization.  A
    failed reverse-identity check is recorded but cannot discard otherwise
    valid ACPYPE output.
    """
    mol2 = Path(mol2)
    output_dir = Path(output_dir)
    record_path = _descriptor_record_path(output_dir, file_stem)
    source_sha256 = hashlib.sha256(mol2.read_bytes()).hexdigest()
    if record_path.is_file():
        try:
            previous = json.loads(record_path.read_text(encoding="utf-8"))
            if previous.get("source_sha256") == source_sha256:
                return record_path
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            pass

    payload: dict[str, Any] = {
        "schema_version": 1,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "status": "UNAVAILABLE",
        "source_mol2": str(mol2),
        "source_sha256": source_sha256,
        "perception": "openbabel-from-pdb-coordinates",
        "canonical_smiles": None,
        "inchikey": None,
        "warnings": [
            "PDB coordinates do not preserve authoritative bond orders; Open Babel inferred the graph."
        ],
    }
    try:
        if settings is not None:
            cwd_wsl = wsl_backend.windows_to_wsl_path(
                output_dir, distribution=settings.distribution,
            )
            source_arg = (
                mol2.name
                if mol2.parent.resolve() == output_dir.resolve()
                else wsl_backend.windows_to_wsl_path(
                    mol2, distribution=settings.distribution,
                )
            )
            obabel = settings.executable_paths.get("obabel") or "obabel"
            smiles_command = wsl_backend.build_wsl_command(
                [obabel, source_arg, "-ocan"], settings, cwd_wsl=cwd_wsl,
            )
            key_command = wsl_backend.build_wsl_command(
                [obabel, source_arg, "-oinchi", "-xK"], settings, cwd_wsl=cwd_wsl,
            )
        else:
            obabel = obabel_executable or shutil.which("obabel")
            if not obabel:
                raise DependencyError("Open Babel is unavailable for ligand reverse identification")
            smiles_command = [obabel, str(mol2), "-ocan"]
            key_command = [obabel, str(mol2), "-oinchi", "-xK"]
        smiles_result = runner.run(
            smiles_command, cwd=output_dir, required_inputs=[mol2], allow_failure=True,
        )
        canonical_smiles = (
            _canonical_smiles_from_output(smiles_result.stdout)
            if smiles_result.returncode == 0 and getattr(smiles_result, "output_complete", True)
            else None
        )
        key_result = runner.run(
            key_command, cwd=output_dir, required_inputs=[mol2], allow_failure=True,
        )
        key_match = (
            _INCHIKEY_OUTPUT_RE.search(key_result.stdout.upper())
            if key_result.returncode == 0 and getattr(key_result, "output_complete", True)
            else None
        )
        if not canonical_smiles:
            raise ValidationError("Open Babel did not produce canonical SMILES from the normalized MOL2")
        payload["status"] = "PASS"
        payload["canonical_smiles"] = canonical_smiles
        payload["inchikey"] = key_match.group(0) if key_match else None
        if key_match is None:
            payload["warnings"].append(
                "Open Babel did not produce an InChIKey; only candidate graph search is available."
            )
    except Exception as exc:  # identity lookup must not invalidate ACPYPE output
        payload["error"] = {"type": type(exc).__name__, "message": str(exc)}
    temporary = record_path.with_name(record_path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    temporary.replace(record_path)
    return record_path


def _load_ligand_structure_descriptors(
    output_dir: Path, file_stem: str,
) -> LigandStructureDescriptors | None:
    record_path = _descriptor_record_path(output_dir, file_stem)
    if not record_path.is_file():
        return None
    try:
        data = json.loads(record_path.read_text(encoding="utf-8"))
        if data.get("status") != "PASS" or not data.get("canonical_smiles"):
            return None
        return LigandStructureDescriptors(
            canonical_smiles=str(data["canonical_smiles"]),
            inchikey=str(data.get("inchikey") or "") or None,
            source_mol2=Path(str(data["source_mol2"])),
            source_sha256=str(data["source_sha256"]),
            perception=str(data.get("perception") or "openbabel"),
            warnings=tuple(str(item) for item in data.get("warnings", [])),
            record_path=record_path,
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


LIGAND_STATE_MODES = frozenset({"auto", "manual", "legacy_manual"})


def validate_ligand_state_request(mode: str, charge: int | None) -> tuple[str, int | None]:
    """Reject invalid manual requests before conversion or cache lookup."""
    if not isinstance(mode, str) or mode.strip().lower() not in LIGAND_STATE_MODES:
        raise ConfigurationError("LIGAND_STATE_MODE_UNSUPPORTED")
    mode = mode.strip().lower()
    if mode != "auto" and type(charge) is not int:
        raise ConfigurationError("MANUAL_FORMAL_CHARGE_REQUIRED: supply an integer formal charge")
    return mode, charge


def _ligand_uses_wsl(config: Mapping[str, Any] | None) -> bool:
    return bool(
        config is not None
        and wsl_backend.should_use_wsl_for_ligand(config)
        and (
            wsl_backend.ligand_backend_mode(config) == "wsl"
            or bool(missing_acpype_commands())
        )
    )


def _obabel_candidate_smiles(
    structure_path: Path,
    output_dir: Path,
    runner: CommandRunner,
    *,
    ph: str,
    config: Mapping[str, Any] | None,
) -> str | None:
    """Return the target-pH canonical SMILES Open Babel perceives for a structure.

    Open Babel is the candidate generator here; it is never treated as an
    experimentally proven protonation oracle.
    """
    if _ligand_uses_wsl(config):
        settings = _resolve_wsl_ligand_settings(config)
        cwd_wsl = wsl_backend.windows_to_wsl_path(
            output_dir, distribution=settings.distribution,
        )
        source = wsl_backend.windows_to_wsl_path(
            structure_path, distribution=settings.distribution,
        )
        obabel = settings.executable_paths.get("obabel") or "obabel"
        command = wsl_backend.build_wsl_command(
            [obabel, source, "-ocan", "-p", str(ph)], settings, cwd_wsl=cwd_wsl,
        )
    else:
        obabel = shutil.which("obabel")
        if not obabel:
            raise DependencyError(
                "LIGAND_STATE_RDKIT_UNAVAILABLE: automatic ligand chemical-state "
                "resolution needs the Open Babel command line (obabel) to generate "
                "the target-pH candidate."
            )
        command = [obabel, str(structure_path), "-ocan", "-p", str(ph)]
    result = runner.run(
        command, cwd=output_dir, required_inputs=[structure_path],
        allow_failure=True,
    )
    if result.returncode != 0 or not getattr(result, "output_complete", True):
        return None
    return _canonical_smiles_from_output(result.stdout)


def resolve_ligand_candidate_state(
    structure_path: Path,
    output_dir: Path,
    runner: CommandRunner,
    *,
    molecule_basename: str,
    ph: str = "7.4",
    config: Mapping[str, Any] | None = None,
    requested_mode: str = "auto",
    requested_charge: int | None = None,
    source_identity: str | None = None,
):
    """Open Babel candidate -> RDKit canonical state -> route policy.

    Runs *before* the parameter cache lookup (V4 spec section 42) so a changed
    chemical state can never reuse an older ACPYPE topology.
    """
    requested_mode, requested_charge = validate_ligand_state_request(requested_mode, requested_charge)
    candidate = _obabel_candidate_smiles(
        Path(structure_path), Path(output_dir), runner,
        ph=str(ph), config=config,
    )
    if not candidate:
        raise ConfigurationError(
            "LIGAND_STATE_CANDIDATE_MISSING: Open Babel produced no canonical SMILES "
            f"for {Path(structure_path).name}; refusing to guess a formal charge from "
            "MOL2 partial charges."
        )
    state, decision = resolve_state_from_canonical_smiles(
        candidate,
        state_id=str(molecule_basename),
        target_ph=float(ph) if str(ph).strip() else None,
        resolution_mode=requested_mode,
        source_identity=source_identity or Path(structure_path).name,
    )
    if requested_charge is not None and requested_mode != "auto":
        # A manual/legacy charge stays a *request*.  It must agree with the
        # candidate graph instead of overriding it silently (spec section 34).
        if int(requested_charge) != state.net_formal_charge:
            raise ConfigurationError(
                "MANUAL_CHARGE_DISAGREES_WITH_CANDIDATE_GRAPH: requested "
                f"{int(requested_charge):+d} e but the Open Babel/RDKit candidate "
                f"{state.canonical_smiles!r} is {state.net_formal_charge:+d} e. "
                "Fix the input protonation state, or use automatic resolution."
            )
    if decision.status != "READY":
        raise ConfigurationError(
            f"{decision.reason_code}: {decision.detail or ''}".strip()
        )
    return state.with_route(decision.route, tuple(state.reason_codes) + tuple(
        code for code in [decision.detail] if code
    ))


def _run_acpype_via_wsl(
    output_dir: Path,
    runner: CommandRunner,
    settings,
    *,
    file_stem: str,
    molecule_basename: str,
    net_charge: int | None,
    input_structure: Path | None = None,
    smiles: str | None = None,
    ph: str = "7.4",
    write_descriptors: bool = False,
    selected_state=None,
) -> None:
    """Run Open Babel + ACPYPE inside WSL2; outputs land in the mounted Windows dir."""
    if selected_state is not None:
        build_acpype_command("acpype", molecule_basename, selected_state)
        net_charge = selected_state.net_formal_charge
    if net_charge is None:
        raise ConfigurationError(
            "运行 ACPYPE 前必须明确提供并确认分子的整数形式净电荷；"
            "不能用 MOL2 部分电荷求和静默代替。"
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    basename = wsl_backend.validate_basename(molecule_basename)
    cwd_wsl = wsl_backend.windows_to_wsl_path(output_dir, distribution=settings.distribution)
    mol2 = output_dir / f"{file_stem}_from_wsl.mol2"
    if smiles is not None:
        obabel_argv = ["obabel", f"-:{smiles}", "-O", mol2.name, "--gen3d"]
        obabel_inputs: list[Path] = []
    else:
        assert input_structure is not None
        source = wsl_backend.windows_to_wsl_path(input_structure, distribution=settings.distribution)
        obabel_argv = ["obabel", source, "-O", mol2.name, "-p", str(ph)]
        obabel_inputs = [input_structure]
    runner.run(
        wsl_backend.build_wsl_command(obabel_argv, settings, cwd_wsl=cwd_wsl),
        cwd=output_dir, required_inputs=obabel_inputs, expected_outputs=[mol2],
    )
    normalize_mol2_for_acpype(mol2, basename)
    _validate_mol2_electronic_parity(
        mol2, int(net_charge), selected_state.multiplicity if selected_state is not None else 1,
        selected_state=selected_state,
    )
    if write_descriptors:
        _write_obabel_descriptor_record(
            mol2, output_dir, file_stem, runner, settings=settings,
        )
    acpype_argv = ["acpype", "-i", mol2.name, "-b", basename, "-c", "bcc", "-a", "gaff2"]
    acpype_argv += ["-n", str(int(net_charge))]
    if selected_state is not None:
        acpype_argv = build_acpype_command(["acpype", "-i", mol2.name], basename, selected_state)
    _run_acpype_with_encoding_retry(
        wsl_backend.build_wsl_command(acpype_argv, settings, cwd_wsl=cwd_wsl),
        output_dir=output_dir, molecule_basename=basename, mol2=mol2, runner=runner,
    )


def _collect_acpype_outputs(output_dir: Path, molecule_basename: str, file_stem: str, *, context: str) -> tuple[Path, Path]:
    """Collect and copy ACPYPE's *_GMX.itp/*_GMX.gro; do not trust the return code alone."""
    generated = output_dir / f"{molecule_basename}.acpype"
    candidates_itp = list(generated.glob("*_GMX.itp"))
    candidates_gro = list(generated.glob("*_GMX.gro"))
    if not candidates_itp or not candidates_gro:
        raise ValidationError(
            f"ACPYPE completed but expected *_GMX.itp/*_GMX.gro files were not found for the {context}"
        )
    destination_itp = output_dir / f"{file_stem}.itp"
    destination_gro = output_dir / f"{file_stem}.gro"
    shutil.copy2(candidates_itp[0], destination_itp)
    shutil.copy2(candidates_gro[0], destination_gro)
    for path in (destination_itp, destination_gro):
        if not path.is_file() or path.stat().st_size == 0:
            raise ValidationError(f"ACPYPE output {path.name} is missing or empty for the {context}")
    return destination_itp, destination_gro


def _verify_itp_state_continuity(
    itp: Path, gro: Path, selected_state: SelectedMolecularState | None,
) -> None:
    """Prove the ACPYPE topology reproduces the resolved formal charge.

    Without this the resolved ligand state could stop at the resolver while the
    topology keeps a different charge, so downstream system charge and ion
    planning would silently disagree with the reported state.
    """
    if selected_state is None:
        return
    try:
        validated = validate_ligand_files(itp, gro, selected_state.net_formal_charge)
    except ValidationError as exc:
        raise ConfigurationError(f"STATE_CONTINUITY_FAIL: {exc}") from exc
    if not math.isclose(validated.net_charge, selected_state.net_formal_charge, abs_tol=0.05):
        raise ConfigurationError(
            "STATE_CONTINUITY_FAIL: ACPYPE ITP charge "
            f"{validated.net_charge:.3f} != resolved state charge "
            f"{selected_state.net_formal_charge}"
        )


def generate_gaff2_topology_from_smiles(
    smiles: str,
    output_dir: Path,
    runner: CommandRunner,
    *,
    file_stem: str,
    molecule_basename: str,
    net_charge: int = 0,
    config: Mapping[str, Any] | None = None,
    selected_state=None,
) -> tuple[Path, Path]:
    """Build a single-molecule GAFF2 ITP/GRO from a SMILES via Open Babel + ACPYPE.

    This reuses the AM1-BCC/GAFF2 route already sanctioned for AMBER ligands and
    extends it to a named solvent or molecular-ion whose 3D geometry is generated
    from SMILES instead of taken from the docking pose.  The caller is responsible
    for validating residue count, naming and net charge afterwards.
    """
    smiles = str(smiles or "").strip()
    if selected_state is not None:
        from .acpype_command import build_acpype_command
        build_acpype_command("acpype", molecule_basename, selected_state)
        net_charge = selected_state.net_formal_charge
    if not smiles:
        raise ConfigurationError(
            "Automatic solvent parameterization requires a SMILES string for the molecule"
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    use_wsl = bool(
        config is not None
        and wsl_backend.should_use_wsl_for_ligand(config)
        and (
            wsl_backend.ligand_backend_mode(config) == "wsl"
            or bool(missing_acpype_commands())
        )
    )
    if use_wsl:
        settings = _resolve_wsl_ligand_settings(config)
        _run_acpype_via_wsl(
            output_dir, runner, settings, file_stem=file_stem,
            molecule_basename=molecule_basename, net_charge=int(net_charge), smiles=smiles,
            selected_state=selected_state,
        )
    else:
        missing = missing_acpype_commands()
        if missing:
            hint = (
                "Use the WSL2/Linux installation mode for automatic solvent parameterization."
                if os.name == "nt"
                else "Run the full installer/repair so AmberTools, Open Babel and ACPYPE are available."
            )
            from .solution_preflight import SolutionComponentPreflight
            from .config import solution_definition
            solution = solution_definition(config) if config is not None else {}
            if solution.get("category") == "organic-solvent" or solution.get("molecular_ion_charge"):
                assessment = SolutionComponentPreflight.evaluate(
                    {**solution, "parameterization": "acpype", "smiles": smiles},
                    str(config.get("forcefield", {}).get("protein") or ""),
                    available_tools={name: name not in missing for name in ACPYPE_REQUIRED_COMMANDS},
                )
                raise DependencyError(
                    f"{assessment['status']} / {assessment['error_code']}: "
                    + assessment["message"] + " missing command(s): " + ", ".join(missing) + ". " + hint)
            raise DependencyError(
                "Automatic GAFF2 solvent parameterization is unavailable; missing command(s): "
                + ", ".join(missing) + ". " + hint)
        acpype = shutil.which("acpype")
        obabel = shutil.which("obabel")
        assert acpype is not None and obabel is not None
        mol2 = output_dir / f"{file_stem}_from_smiles.mol2"
        # Open Babel builds an explicit-hydrogen 3D structure from the SMILES; the
        # protonation/charge state is taken from the SMILES itself (e.g. [NH4+]).
        runner.run(
            [obabel, f"-:{smiles}", "-O", str(mol2), "--gen3d"],
            cwd=output_dir, expected_outputs=[mol2],
        )
        normalize_mol2_for_acpype(mol2, molecule_basename)
        _validate_mol2_electronic_parity(
            mol2, int(net_charge), selected_state.multiplicity if selected_state is not None else 1,
            selected_state=selected_state,
        )
        command = (
            build_acpype_command([acpype, "-i", str(mol2)], molecule_basename, selected_state)
            if selected_state is not None else
            [acpype, "-i", str(mol2), "-b", molecule_basename,
             "-c", "bcc", "-a", "gaff2", "-n", str(int(net_charge))]
        )
        _run_acpype_with_encoding_retry(
            command,
            output_dir=output_dir, molecule_basename=molecule_basename,
            mol2=mol2, runner=runner,
        )
    itp, gro = _collect_acpype_outputs(
        output_dir, molecule_basename, file_stem, context="solvent molecule",
    )
    _verify_itp_state_continuity(itp, gro, selected_state)
    return itp, gro


def generate_gaff2_topology_from_structure(
    structure_path: Path,
    output_dir: Path,
    runner: CommandRunner,
    *,
    file_stem: str,
    molecule_basename: str,
    net_charge: int | None = None,
    ph: str = "7.4",
    config: Mapping[str, Any] | None = None,
    selected_state: SelectedMolecularState | None = None,
) -> tuple[Path, Path]:
    """Build a GAFF2 ITP/GRO from a structure file (SDF/MOL2/PDB) via Open Babel + ACPYPE."""
    structure_path = Path(structure_path)
    if not structure_path.is_file():
        raise ConfigurationError(f"配体结构文件不存在：{structure_path}")
    if selected_state is not None:
        # The resolved state is chemistry truth; it overrides a legacy net_charge.
        build_acpype_command("acpype", molecule_basename, selected_state)
        net_charge = selected_state.net_formal_charge
    if net_charge is None:
        raise ConfigurationError(
            "从结构生成 GAFF2 拓扑前必须显式确认整数形式净电荷；"
            "Open Babel/Gasteiger 的部分电荷总和仅可作为人工核对提示。"
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    use_wsl = bool(
        config is not None
        and wsl_backend.should_use_wsl_for_ligand(config)
        and (
            wsl_backend.ligand_backend_mode(config) == "wsl"
            or bool(missing_acpype_commands())
        )
    )
    if use_wsl:
        settings = _resolve_wsl_ligand_settings(config)
        _run_acpype_via_wsl(
            output_dir, runner, settings, file_stem=file_stem,
            molecule_basename=molecule_basename, net_charge=net_charge,
            input_structure=structure_path, ph=str(ph),
            selected_state=selected_state,
        )
    else:
        missing = missing_acpype_commands()
        if missing:
            hint = (
                "Use the WSL2/Linux installation mode for automatic ligand parameterization."
                if os.name == "nt"
                else "Run the full installer/repair so AmberTools, Open Babel and ACPYPE are available."
            )
            raise DependencyError(
                "GAFF2 parameterization is unavailable; missing command(s): "
                + ", ".join(missing) + ". " + hint
            )
        acpype = shutil.which("acpype")
        obabel = shutil.which("obabel")
        assert acpype is not None and obabel is not None
        mol2 = output_dir / f"{file_stem}_from_structure.mol2"
        runner.run([obabel, str(structure_path), "-O", str(mol2), "-p", str(ph)],
                   cwd=output_dir, required_inputs=[structure_path], expected_outputs=[mol2])
        normalize_mol2_for_acpype(mol2, molecule_basename)
        _validate_mol2_electronic_parity(
            mol2, int(net_charge),
            selected_state.multiplicity if selected_state is not None else 1,
            selected_state=selected_state,
        )
        command = (
            build_acpype_command([acpype, "-i", str(mol2)], molecule_basename, selected_state)
            if selected_state is not None else
            [acpype, "-i", str(mol2), "-b", molecule_basename, "-c", "bcc", "-a", "gaff2",
             "-n", str(int(net_charge))]
        )
        _run_acpype_with_encoding_retry(
            command, output_dir=output_dir, molecule_basename=molecule_basename,
            mol2=mol2, runner=runner,
        )
    itp, gro = _collect_acpype_outputs(
        output_dir, molecule_basename, file_stem, context="ligand structure",
    )
    _verify_itp_state_continuity(itp, gro, selected_state)
    return itp, gro


@dataclass(frozen=True)
class RcsbLigandResult:
    """A ligand fetched from RCSB and parameterized to GROMACS ITP/GRO."""

    structure: Any
    itp: Path
    gro: Path


def parameterize_ligand_from_rcsb(
    code: str,
    output_dir: Path,
    runner: CommandRunner,
    config: Mapping[str, Any],
    *,
    molecule_basename: str | None = None,
    net_charge: int | None = None,
    ph: str | None = None,
    cache_dir: Path | None = None,
    expected_identity: LigandIdentity | None = None,
) -> RcsbLigandResult:
    """Fetch a ligand structure from the RCSB Chemical Component Dictionary and
    generate its GAFF2 topology.  Returns the structure record plus ITP/GRO paths.
    """
    from . import rcsb_fetch
    if str(config.get("forcefield", {}).get("protein", "")).lower() not in {"amber99sb-ildn", "amber14sb"}:
        raise ConfigurationError("RCSB→ACPYPE 生成的是 GAFF2（AMBER）参数，仅可搭配 AMBER 蛋白力场。")
    output_dir = Path(output_dir)
    details: dict[str, Any] = {
        "requested_code": str(code).strip().upper(),
        "net_charge": net_charge,
        "ph": ph if ph is not None else config.get("environment", {}).get("ph", 7.4),
    }
    try:
        structure = rcsb_fetch.fetch_ligand_structure(code, output_dir, cache_dir=cache_dir)
        if expected_identity is not None:
            signature = verify_rcsb_candidate(
                expected_identity, structure.path, structure.code,
            )
            details["selected_component"] = expected_identity.as_dict()
            details["rcsb_signature"] = {
                "atom_count": signature.atom_count,
                "heavy_atom_count": signature.heavy_atom_count,
                "element_counts": signature.element_counts,
                "heavy_element_counts": signature.heavy_element_counts,
                "formula": signature.formula,
            }
        basename = wsl_backend.validate_basename(molecule_basename or structure.code)
        resolved_ph = str(ph if ph is not None else config.get("environment", {}).get("ph", 7.4))
        itp, gro = generate_gaff2_topology_from_structure(
            structure.path, output_dir, runner, file_stem="ligand",
            molecule_basename=basename, net_charge=net_charge, ph=resolved_ph, config=config,
        )
    except Exception as exc:
        _record_parameterization_attempt(output_dir, "rcsb", "FAIL", details, exc)
        raise
    details.update({
        "resolved_code": structure.code,
        "structure": str(structure.path),
        "structure_sha256": structure.sha256,
        "atom_count": structure.atom_count,
        "bond_count": structure.bond_count,
        "itp": str(itp),
        "gro": str(gro),
    })
    _record_parameterization_attempt(output_dir, "rcsb", "PASS", details)
    return RcsbLigandResult(structure=structure, itp=itp, gro=gro)


# SMILES uses a specific character set; reject anything outside it up front. The
# string is passed to Open Babel as an argv value (no shell), so this guards UX
# and rules out obviously malformed input, not shell injection.
_SMILES_ALLOWED = re.compile(r"^[A-Za-z0-9@+\-\[\]()=#$:.,/\\%*~]+$")


def validate_smiles(smiles: str) -> str:
    """Return a stripped SMILES or raise ConfigurationError with a clear reason."""
    text = str(smiles or "").strip()
    if not text:
        raise ConfigurationError("请提供 SMILES 字符串。")
    if len(text) > 500:
        raise ConfigurationError("SMILES 过长（超过 500 字符）。")
    if any(character.isspace() for character in text):
        raise ConfigurationError("SMILES 不应包含空格或换行。")
    if not _SMILES_ALLOWED.match(text):
        raise ConfigurationError(f"SMILES 含不支持的字符：{text!r}")
    return text


@dataclass(frozen=True)
class SmilesLigandResult:
    smiles: str
    name: str
    itp: Path
    gro: Path
    net_charge: int


def parameterize_ligand_from_smiles(
    smiles: str,
    output_dir: Path,
    runner: CommandRunner,
    config: Mapping[str, Any],
    *,
    molecule_basename: str = "LIG",
    net_charge: int = 0,
) -> SmilesLigandResult:
    """Build a ligand's GAFF2 topology directly from a SMILES string.

    Open Babel generates a 3D structure (``--gen3d``) from the SMILES and ACPYPE
    assigns GAFF2 / AM1-BCC parameters. The protonation/charge state comes from
    the SMILES itself (e.g. ``[NH3+]``). GAFF2 pairs only with an AMBER protein
    force field. Returns the produced ITP/GRO for user review before use.
    """
    if str(config.get("forcefield", {}).get("protein", "")).lower() not in {"amber99sb-ildn", "amber14sb"}:
        raise ConfigurationError("SMILES→ACPYPE 生成的是 GAFF2（AMBER）参数，仅可搭配 AMBER 蛋白力场。")
    output_dir = Path(output_dir)
    details: dict[str, Any] = {
        "molecule_basename": molecule_basename,
        "net_charge": int(net_charge),
    }
    try:
        text = validate_smiles(smiles)
        basename = wsl_backend.validate_basename(molecule_basename)
        itp, gro = generate_gaff2_topology_from_smiles(
            text, output_dir, runner, file_stem="ligand",
            molecule_basename=basename, net_charge=int(net_charge), config=config,
        )
    except Exception as exc:
        _record_parameterization_attempt(output_dir, "smiles", "FAIL", details, exc)
        raise
    details.update({"smiles": text, "itp": str(itp), "gro": str(gro)})
    _record_parameterization_attempt(output_dir, "smiles", "PASS", details)
    return SmilesLigandResult(smiles=text, name=basename, itp=itp, gro=gro, net_charge=int(net_charge))


def prepare_ligand(
    ligand_pdb: Path,
    config: Mapping[str, Any],
    output_dir: Path,
    runner: CommandRunner,
    *,
    ligand_config: Mapping[str, Any] | None = None,
    file_stem: str = "ligand",
    molecule_basename: str = "LIG",
    selected_state: SelectedMolecularState | None = None,
) -> LigandFiles:
    """Import reviewed ligand files or run the GAFF/ACPYPE route."""
    ligand_cfg = ligand_config if ligand_config is not None else config.get("ligand", {})
    method = str(ligand_cfg.get("parameterization", "import")).lower()
    output_dir.mkdir(parents=True, exist_ok=True)
    expected_charge = ligand_cfg.get("net_charge")
    expected_charge = int(expected_charge) if expected_charge is not None else None
    if selected_state is not None:
        # A resolved state supersedes the legacy per-ligand net_charge.
        build_acpype_command("acpype", molecule_basename, selected_state)
        expected_charge = selected_state.net_formal_charge

    if method == "import":
        source_itp = Path(str(ligand_cfg.get("itp") or ""))
        if not source_itp.is_file():
            raise ConfigurationError(
                "Selected ligand lacks topology parameters. Provide ligand.itp (and optional ligand.prm), "
                "or set ligand.parameterization: acpype after installing AmberTools and ACPYPE."
            )
        destination_itp = output_dir / f"{file_stem}.itp"
        source_gro = Path(str(ligand_cfg.get("gro") or ""))
        destination_gro = output_dir / f"{file_stem}.gro"
        if source_gro.is_file():
            shutil.copy2(source_gro, destination_gro)
        else:
            pdb_to_gro(ligand_pdb, destination_gro)
        prm_value = str(ligand_cfg.get("prm") or "")
        source_prm = Path(prm_value) if prm_value else None
        destination_prm = copy_flattened_parameter_package(
            source_itp,
            destination_itp,
            source_prm,
            output_dir / f"{file_stem}.prm" if source_prm is not None else None,
        )
        validated = validate_ligand_files(destination_itp, destination_gro, expected_charge)
        return LigandFiles(
            validated.itp, validated.gro, destination_prm, validated.molecule_name,
            validated.residue_name, validated.atom_count, validated.net_charge,
        )

    if method != "acpype":
        raise ConfigurationError(f"Unsupported ligand parameterization method: {method}")
    if expected_charge is None:
        raise ConfigurationError(
            "ACPYPE/Antechamber 需要已确认的配体形式净电荷。"
            "Open Babel 的部分电荷求和只能作为提示，不能自动代替形式净电荷；"
            "请在界面勾选‘手动指定该配体净电荷’并逐配体确认。"
        )
    if str(config.get("forcefield", {}).get("protein", "")).lower() not in {"amber99sb-ildn", "amber14sb"}:
        raise ConfigurationError("ACPYPE/GAFF output is accepted only with the AMBER protein route")
    ph = str(
        selected_state.target_ph
        if selected_state is not None and selected_state.target_ph is not None
        else config.get("environment", {}).get("ph", 7.4)
    )
    use_wsl = bool(
        wsl_backend.should_use_wsl_for_ligand(config)
        and (
            wsl_backend.ligand_backend_mode(config) == "wsl"
            or bool(missing_acpype_commands())
        )
    )
    if use_wsl:
        # Windows: run Open Babel + ACPYPE inside WSL2; GROMACS stays native.
        settings = _resolve_wsl_ligand_settings(config)
        _run_acpype_via_wsl(
            output_dir, runner, settings, file_stem=file_stem,
            molecule_basename=molecule_basename, net_charge=expected_charge,
            input_structure=ligand_pdb, ph=ph, write_descriptors=True,
            selected_state=selected_state,
        )
    else:
        missing = missing_acpype_commands()
        if missing:
            # 原生 Windows 常常缺少 acpype/antechamber；给出全部可行的回退路径，
            # 而不是只提示 WSL，方便用户按已内置的能力自行解决。
            if os.name == "nt":
                hint = (
                    "On native Windows choose any of: (1) enable the WSL2 ligand backend "
                    "(execution.ligand_backend: wsl) so ACPYPE/AmberTools run inside WSL; "
                    "(2) fetch a known ligand straight from RCSB by its 3-letter code so its "
                    "topology is built automatically; or (3) drop a ready-made <resname>.itp into "
                    "the docking input folder (or a params/toppar/ligand subfolder) for auto-discovery."
                )
            else:
                hint = "Run the full installer/repair so AmberTools, Open Babel and ACPYPE are available."
            raise DependencyError(
                "ACPYPE/GAFF2 ligand generation is unavailable; missing command(s): "
                + ", ".join(missing) + ". " + hint
            )
        acpype = shutil.which("acpype")
        obabel = shutil.which("obabel")
        assert acpype is not None and obabel is not None
        mol2 = output_dir / f"{file_stem}_at_target_ph.mol2"
        runner.run([obabel, str(ligand_pdb), "-O", str(mol2), "-p", ph], cwd=output_dir,
                   required_inputs=[ligand_pdb], expected_outputs=[mol2])
        normalize_mol2_for_acpype(mol2, molecule_basename)
        _validate_mol2_electronic_parity(
            mol2, int(expected_charge),
            selected_state.multiplicity if selected_state is not None else 1,
            selected_state=selected_state,
        )
        _write_obabel_descriptor_record(
            mol2, output_dir, file_stem, runner, obabel_executable=obabel,
        )
        command = (
            build_acpype_command([acpype, "-i", str(mol2)], molecule_basename, selected_state)
            if selected_state is not None else
            [acpype, "-i", str(mol2), "-b", molecule_basename,
             "-c", "bcc", "-a", "gaff2", "-n", str(expected_charge)]
        )
        _run_acpype_with_encoding_retry(
            command, output_dir=output_dir, molecule_basename=molecule_basename,
            mol2=mol2, runner=runner,
        )
    # ACPYPE's GRO matches its atom naming/order and retains the converted coordinates.
    destination_itp, destination_gro = _collect_acpype_outputs(
        output_dir, molecule_basename, file_stem, context="ligand",
    )
    _verify_itp_state_continuity(destination_itp, destination_gro, selected_state)
    return validate_ligand_files(destination_itp, destination_gro, expected_charge)


def parameterize_selected_ligand(
    source: Path,
    component_id: str,
    output_dir: Path,
    runner: CommandRunner,
    config: Mapping[str, Any],
    *,
    net_charge: int | None = None,
) -> SelectedLigandResult:
    """Separate one recognized ligand and generate pose-preserving ITP/GRO files.

    This is the automatic route for generic PDB residue names such as ``UNL``.
    Open Babel perceives bonds/protonation from the selected coordinates and
    creates canonical descriptors for an exact-first RCSB reverse search.
    ACPYPE generates GAFF2/AM1-BCC parameters from the same normalized MOL2, so
    database identification never substitutes an ideal database pose for the
    selected docking coordinates.
    """
    source = Path(source)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    details: dict[str, Any] = {
        "source_structure": str(source),
        "component_id": str(component_id),
        "net_charge": net_charge,
        "route": "selected-coordinates-acpype",
    }
    try:
        if not source.is_file():
            raise ConfigurationError(f"Input structure not found: {source}")
        atoms, components = identify_components(source)
        matches = [component for component in components if component.id == str(component_id)]
        if len(matches) != 1:
            raise ValidationError(
                f"Selected ligand {component_id!r} is not uniquely present in {source}"
            )
        component = matches[0]
        identity = identify_ligand_component(atoms, component)
        selected_pdb = output_dir / "selected_ligand.pdb"
        selected_indices = set(component.atom_indices)
        members = [atom for atom in atoms if atom.source_index in selected_indices]
        lines = [
            "REMARK 950 AutoGMX selected-coordinate ligand parameterization",
            f"REMARK 950 COMPONENT {component.id} {component.label}",
        ]
        for serial, atom in enumerate(members, 1):
            try:
                residue_number = int(re.sub(r"[^0-9-]", "", atom.resid) or "1")
            except ValueError:
                residue_number = 1
            chain = atom.chain if len(atom.chain) == 1 and atom.chain != "_" else "A"
            resname = re.sub(r"[^A-Za-z0-9]", "", atom.resname.upper())[:3] or "LIG"
            element = re.sub(r"[^A-Za-z]", "", atom.element)[:2].upper()
            lines.append(
                f"HETATM{serial:5d} {atom.name[:4]:>4} {resname:>3} {chain}{residue_number:4d}    "
                f"{atom.x:8.3f}{atom.y:8.3f}{atom.z:8.3f}{1.0:6.2f}{0.0:6.2f}          {element:>2}"
            )
        lines.extend(["TER", "END"])
        selected_pdb.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ligand_config = {
            "parameterization": "acpype",
            "forcefield_family": "amber",
            "net_charge": int(net_charge) if net_charge is not None else None,
        }
        parameterization_error: Exception | None = None
        files: LigandFiles | None = None
        try:
            files = prepare_ligand(
                selected_pdb,
                config,
                output_dir,
                runner,
                ligand_config=ligand_config,
                file_stem="ligand",
                molecule_basename="L01",
            )
        except Exception as exc:  # preserve identity evidence even if ACPYPE fails
            parameterization_error = exc

        descriptors = _load_ligand_structure_descriptors(output_dir, "ligand")
        database_search = None
        if descriptors is None:
            descriptor_record = _descriptor_record_path(output_dir, "ligand")
            descriptor_failure: dict[str, Any] = {
                "status": "not_run",
                "reason": "No normalized MOL2 descriptors were available.",
                "record": str(descriptor_record),
            }
            if descriptor_record.is_file():
                try:
                    raw_descriptor_record = json.loads(
                        descriptor_record.read_text(encoding="utf-8")
                    )
                    descriptor_failure["status"] = str(
                        raw_descriptor_record.get("status") or "unavailable"
                    ).lower()
                    descriptor_failure["error"] = raw_descriptor_record.get("error")
                except (OSError, TypeError, ValueError, json.JSONDecodeError):
                    pass
            database_record: dict[str, Any] = {
                "status": "not_run",
                "reason": "Canonical structure descriptors were unavailable.",
            }
        else:
            descriptor_failure = descriptors.as_dict()
            identification_config = config.get("ligand_identification", {})
            search_enabled = not isinstance(identification_config, Mapping) or bool(
                identification_config.get("rcsb_reverse_search", True)
            )
            if search_enabled:
                try:
                    from .rcsb_search import reverse_search_rcsb
                    database_search = reverse_search_rcsb(
                        descriptors.canonical_smiles,
                        descriptors.inchikey,
                        output_dir.parent / ".autogmx_cache" / "rcsb_reverse",
                        expected_heavy_elements=identity.heavy_element_counts,
                    )
                    database_record = database_search.as_dict()
                except Exception as exc:  # network identity is optional and audited
                    database_record = {
                        "status": "unavailable",
                        "error": {"type": type(exc).__name__, "message": str(exc)},
                    }
            else:
                database_record = {
                    "status": "disabled",
                    "reason": "ligand_identification.rcsb_reverse_search is false",
                }
        report = output_dir / "ligand_identification.json"
        report.write_text(
            json.dumps({
                "schema_version": 2,
                "identity": identity.as_dict(),
                "structure_descriptors": descriptor_failure,
                "database_search": database_record,
                "scientific_boundary": (
                    "Element counts alone do not identify constitutional or stereo isomers. "
                    "The graph was inferred from PDB coordinates; review bond orders, "
                    "protonation, tautomer and net charge before production MD."
                ),
                "parameterization": {
                    "status": "PASS" if files is not None else "FAIL",
                    "route": "selected-coordinates-acpype",
                    "itp": str(files.itp) if files else None,
                    "gro": str(files.gro) if files else None,
                    "molecule_name": files.molecule_name if files else None,
                    "residue_name": files.residue_name if files else None,
                    "atom_count": files.atom_count if files else None,
                    "net_charge": files.net_charge if files else None,
                    "error": (
                        {
                            "type": type(parameterization_error).__name__,
                            "message": str(parameterization_error),
                        }
                        if parameterization_error else None
                    ),
                },
            }, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        if parameterization_error is not None:
            details.update({
                "identity": identity.as_dict(),
                "identification_report": str(report),
                "database_search": database_record,
            })
            raise parameterization_error
        assert files is not None
    except Exception as exc:
        _record_parameterization_attempt(output_dir, "selected-coordinates", "FAIL", details, exc)
        raise
    details.update({
        "identity": identity.as_dict(),
        "selected_pdb": str(selected_pdb),
        "itp": str(files.itp),
        "gro": str(files.gro),
        "net_charge_result": files.net_charge,
        "identification_report": str(report),
        "database_search": database_record,
    })
    _record_parameterization_attempt(output_dir, "selected-coordinates", "PASS", details)
    return SelectedLigandResult(identity, files, selected_pdb, report, database_search)
