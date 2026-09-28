"""Simulation box, solvation and ion placement."""

from __future__ import annotations

import math
import csv
import json
import os
import re
import shutil
import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory, mkstemp
from typing import Any, Mapping, Sequence

from .checkpoint import CheckpointStore, fingerprint, file_fingerprints
from .charge import parse_topology_molecule_sequence
from .components import AMINO_ACIDS, COFACTORS, IONS, NUCLEIC_ACIDS, WATERS
from .config import (
    AUTOMATIC_SALTS, has_multicomponent_solution_schema, primary_ligand_id,
    salt_definition, selected_component_role_lists, solution_definition,
)
from .cosolvent import achieved_cosolvent_composition, estimate_cosolvent_count
from .errors import ValidationError
from .mdp import write_mdp_set
from .molecular_ions import (
    counterions_per_molecule,
    estimate_molecular_ion_count,
    is_reviewed_molecular_ion,
)
from .phosphate_buffer import phosphate_buffer_counts, phosphate_buffer_definition
from .explicit_buffer import explicit_buffer_counts, explicit_buffer_definition
from .runner import CommandRunner
from .resume import RecoveryReport
from .scientific_identity import (
    artifact_scientific_identity, system_scientific_identity,
    topology_scientific_identity, compare_scientific_identities, IDENTITY_MATCH,
)
from .transactions import TransactionJournal, _atomic_json


ION_FORMAL_CHARGES = {
    "NA": 1,
    "K": 1,
    "LI": 1,
    "CS": 1,
    "CL": -1,
    "BR": -1,
    "I": -1,
    "MG": 2,
    "CA": 2,
    "ZN": 2,
}


def _checkpoint_has_staged_topology_validation(
    checkpoints: CheckpointStore, topology: Path,
) -> bool:
    """Return whether the current root TOP was adopted after a staged semantic rebuild."""
    marker = checkpoints.marker("topology")
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
        outputs = [Path(str(path)) for path in payload.get("outputs", [])]
        metadata = payload.get("metadata") or {}
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return False
    if str(metadata.get("validated_by") or "") != (
        "scientifically equivalent staged topology rebuild"
    ):
        return False
    resolved = Path(topology).resolve()
    if resolved not in {path.expanduser().resolve() for path in outputs}:
        return False
    return checkpoints.is_complete("topology", outputs)


def _atomic_copy(source: Path, destination: Path) -> None:
    """Copy a file into place without exposing a partial destination."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _synchronize_dynamic_topology_rows(
    topology: Path,
    coordinates: Path,
    *,
    solution_topology: Mapping[str, Any] | None = None,
    additional_topologies: tuple[Mapping[str, Any], ...] = (),
    zero_auxiliary: bool = False,
) -> dict[str, int]:
    """Make only solvent/ion/declared-auxiliary rows match reviewed coordinates."""
    coordinate_counts = gro_residue_counts(coordinates)
    sequence = parse_topology_molecule_sequence(topology)
    names = [name for name, _count in sequence]
    if len(names) != len(set(names)):
        raise ValidationError("Cannot recover a topology with duplicate [ molecules ] rows")
    rows = dict(sequence)
    targets: dict[str, int] = {
        "SOL": sum(coordinate_counts.get(name, 0) for name in WATERS),
    }
    targets.update({
        name: coordinate_counts.get(name, 0)
        for name in ION_FORMAL_CHARGES
    })
    auxiliary_names: set[str] = set()
    for item in (
        *([solution_topology] if solution_topology else []),
        *additional_topologies,
    ):
        molecule = str(item.get("molecule_name") or "")
        residue = str(item.get("residue_name") or "").upper()
        if molecule and residue:
            auxiliary_names.add(molecule)
            targets[molecule] = 0 if zero_auxiliary else coordinate_counts.get(residue, 0)

    removable: set[str] = set()
    for molecule, count in targets.items():
        if molecule in auxiliary_names:
            if molecule not in rows:
                raise ValidationError(
                    f"Cannot recover missing declared solution molecule row {molecule!r}"
                )
            set_topology_molecule_count(topology, molecule, count)
        elif molecule in rows:
            if count:
                set_topology_molecule_count(topology, molecule, count)
            else:
                removable.add(molecule)
        elif count:
            raise ValidationError(
                f"Cannot recover missing dynamic molecule row {molecule!r} with count {count}"
            )
    if removable:
        remove_topology_molecule_rows(topology, removable)

    recovered = dict(parse_topology_molecule_sequence(topology))
    mismatches = {
        name: {"topology": recovered.get(name, 0), "coordinates": count}
        for name, count in targets.items()
        if recovered.get(name, 0) != count
    }
    if mismatches:
        raise ValidationError(
            "Recovered topology dynamic counts do not match coordinates: "
            + json.dumps(mismatches, ensure_ascii=False)
        )
    return targets


def _validate_existing_ion_stage(
    preion_coordinates: Path,
    ionized: Path,
    postion_topology: Path,
    *,
    solution_topology: Mapping[str, Any] | None = None,
    additional_topologies: tuple[Mapping[str, Any], ...] = (),
) -> dict[str, Any]:
    """Validate that genion only replaced water and topology counts agree."""
    pre_atoms, pre_box = parse_gro(preion_coordinates)
    final_atoms, final_box = parse_gro(ionized)
    if len(pre_box) != len(final_box) or any(
        not math.isclose(left, right, rel_tol=0.0, abs_tol=1e-6)
        for left, right in zip(pre_box, final_box)
    ):
        raise ValidationError("Ionized coordinates changed the simulation box")
    pre_counts = gro_residue_counts(preion_coordinates)
    final_counts = gro_residue_counts(ionized)
    replaceable = {name.upper() for name in (*WATERS, *ION_FORMAL_CHARGES)}
    for residue, count in pre_counts.items():
        if residue not in replaceable and final_counts.get(residue, 0) != count:
            raise ValidationError(
                f"Ion placement changed non-water residue {residue}: "
                f"{count} -> {final_counts.get(residue, 0)}"
            )
    if len(final_atoms) > len(pre_atoms):
        raise ValidationError("Ionized coordinates contain more atoms than the pre-ion system")

    # ``genion`` replaces complete water molecules; it must not move, rename or
    # reorder protein, ligand, co-solvent, buffer or other non-replaceable atoms.
    # Residue totals alone are insufficient because an unrelated/mutated GRO can
    # have the same composition and box.  Ignore simple ions here because they
    # can legitimately be introduced during this stage.
    pre_stable = [
        atom for atom in pre_atoms if str(atom["resname"]).upper() not in replaceable
    ]
    final_stable = [
        atom for atom in final_atoms if str(atom["resname"]).upper() not in replaceable
    ]
    if len(pre_stable) != len(final_stable):
        raise ValidationError(
            "Ion placement changed the number of non-water/non-simple-ion atoms"
        )
    for position, (before, after) in enumerate(zip(pre_stable, final_stable), start=1):
        # GROMACS output writers may restart or compact GRO residue numbers;
        # ``resid`` is therefore a presentation field, not molecular identity.
        # Atom order + residue name + atom name + coordinates are the stable
        # scientific invariants available in GRO files (which have no chain ID).
        before_identity = (before["resname"], before["name"])
        after_identity = (after["resname"], after["name"])
        if before_identity != after_identity:
            raise ValidationError(
                "Ion placement changed or reordered a protected atom at position "
                f"{position}: {before_identity!r} -> {after_identity!r}"
            )
        if any(
            not math.isclose(
                float(before[axis]), float(after[axis]), rel_tol=0.0, abs_tol=5e-4,
            )
            for axis in ("x", "y", "z")
        ):
            raise ValidationError(
                "Ion placement moved a protected atom at position "
                f"{position}: {before_identity!r}"
            )

    molecule_sequence = parse_topology_molecule_sequence(postion_topology)
    molecule_names = [name for name, _count in molecule_sequence]
    if len(molecule_names) != len(set(molecule_names)):
        raise ValidationError("Post-ion topology contains duplicate [ molecules ] rows")
    molecule_counts = dict(molecule_sequence)
    expected_rows: dict[str, int] = {
        "SOL": sum(final_counts.get(name, 0) for name in WATERS),
        **{
            name: final_counts.get(name, 0)
            for name in ION_FORMAL_CHARGES
            if final_counts.get(name, 0) or name in molecule_counts
        },
    }
    for item in (
        *([solution_topology] if solution_topology else []),
        *additional_topologies,
    ):
        molecule = str(item.get("molecule_name") or "")
        residue = str(item.get("residue_name") or "").upper()
        if molecule and residue:
            expected_rows[molecule] = final_counts.get(residue, 0)
    mismatches = {
        name: {"topology": molecule_counts.get(name), "coordinates": count}
        for name, count in expected_rows.items()
        if molecule_counts.get(name, 0) != count
    }
    if mismatches:
        raise ValidationError(
            "Post-ion topology molecule counts do not match ionized coordinates: "
            + json.dumps(mismatches, ensure_ascii=False)
        )
    return {
        "preion_atoms": len(pre_atoms),
        "ionized_atoms": len(final_atoms),
        "water_molecules": expected_rows["SOL"],
        "ion_counts": {
            name: count for name, count in expected_rows.items()
            if name in ION_FORMAL_CHARGES and count
        },
    }


def assess_composition_accuracy(
    requested_percent: float, unit: str, achieved: Mapping[str, float],
) -> dict[str, Any]:
    """Assess packing error without pretending an integer molecule count is exact."""
    if unit not in achieved:
        raise ValidationError(f"Achieved composition does not contain requested unit {unit!r}")
    requested = float(requested_percent)
    actual = float(achieved[unit])
    deviation = abs(actual - requested)
    # A half percentage point or 10% of the requested value, whichever is
    # larger, is a practical warning threshold for finite mixed-solvent boxes.
    tolerance = max(0.5, 0.10 * requested)
    within = deviation <= tolerance
    return {
        "requested_percent": requested,
        "unit": unit,
        "achieved_percent": actual,
        "absolute_deviation_percentage_points": deviation,
        "warning_tolerance_percentage_points": tolerance,
        "within_warning_tolerance": within,
        "warning": None if within else (
            f"Achieved {actual:.4g} {unit} differs from requested {requested:.4g} {unit} "
            f"by {deviation:.4g} percentage points; enlarge the box or review packing."
        ),
    }


def water_coordinate_box(config: Mapping[str, Any]) -> str:
    """Select a coordinate box with the same site count as the water topology."""
    model = str(config.get("forcefield", {}).get("water", "tip3p")).lower()
    if model in {"tip3p", "spc", "spce"}:
        return "spc216.gro"
    if model == "tip4p":
        return "tip4p.gro"
    raise ValidationError(
        f"No reviewed automatic solvent coordinate box is configured for water model {model!r}"
    )


def parse_gro(path: Path) -> tuple[list[dict[str, Any]], list[float]]:
    """Parse residue/name/index data and box values from a GRO file."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    count = int(lines[1].strip())
    atoms: list[dict[str, Any]] = []
    for line in lines[2:2 + count]:
        padded = line.ljust(44)
        atoms.append({
            "resid": int(padded[0:5]),
            "resname": padded[5:10].strip().upper(),
            "name": padded[10:15].strip(),
            "index": int(padded[15:20]),
            "x": float(padded[20:28]),
            "y": float(padded[28:36]),
            "z": float(padded[36:44]),
        })
    box = [float(item) for item in lines[2 + count].split()]
    return atoms, box


def box_volume_nm3(box: list[float]) -> float:
    """Return the volume of a rectangular or triclinic GRO box."""
    if len(box) == 3:
        return math.prod(box)
    if len(box) == 9:
        xx, yy, zz, v1y, v1z, v2x, v2z, v3x, v3y = box
        return abs(
            xx * (yy * zz - v3y * v2z)
            - v2x * (v1y * zz - v3y * v1z)
            + v3x * (v1y * v2z - yy * v1z)
        )
    raise ValidationError("GRO box must contain either 3 or 9 values")


def gro_residue_counts(path: Path) -> dict[str, int]:
    """Count contiguous single-residue molecules in a GRO coordinate file."""
    atoms, _box = parse_gro(path)
    counts: dict[str, int] = {}
    previous: tuple[int, str] | None = None
    for atom in atoms:
        current = (int(atom["resid"]), str(atom["resname"]).upper())
        if current != previous:
            counts[current[1]] = counts.get(current[1], 0) + 1
            previous = current
    return counts


def planned_bulk_ion_counts(
    coordinates: Path,
    *,
    cation: str,
    anion: str,
    target_mM: float,
    neutralize: bool,
    current_net_charge_e: float,
    reserved_ion_counts: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Plan explicit monovalent counts, subtracting ions already in the box."""
    _atoms, box = parse_gro(coordinates)
    volume_nm3 = box_volume_nm3(box)
    counts = gro_residue_counts(coordinates)
    reserved = {
        str(name).upper(): max(0, int(count))
        for name, count in (reserved_ion_counts or {}).items()
    }
    observed_cations = int(counts.get(str(cation).upper(), 0))
    observed_anions = int(counts.get(str(anion).upper(), 0))
    existing_cations = max(0, observed_cations - reserved.get(str(cation).upper(), 0))
    existing_anions = max(0, observed_anions - reserved.get(str(anion).upper(), 0))
    target_pairs = max(
        0,
        int(round(float(target_mM) / 1000.0 * 0.602214076 * volume_nm3)),
    )
    add_cations = max(0, target_pairs - existing_cations)
    add_anions = max(0, target_pairs - existing_anions)
    bulk_salt_cations_to_add = add_cations
    bulk_salt_anions_to_add = add_anions
    charge_after_target = float(current_net_charge_e) + add_cations - add_anions
    if neutralize:
        rounded = round(charge_after_target)
        if abs(charge_after_target - rounded) > 0.05:
            raise ValidationError(
                f"Pre-ion system net charge {current_net_charge_e:.6g} e is not close to an integer; "
                "cannot plan exact monovalent neutralization."
            )
        if rounded > 0:
            add_anions += int(rounded)
        elif rounded < 0:
            add_cations += int(-rounded)
    final_cations = existing_cations + add_cations
    final_anions = existing_anions + add_anions
    achieved_pairs = min(final_cations, final_anions)
    achieved_mM = (
        achieved_pairs / (0.602214076 * volume_nm3) * 1000.0
        if volume_nm3 > 0 else 0.0
    )
    return {
        "volume_nm3": volume_nm3,
        "target_mM": float(target_mM),
        "target_pairs": target_pairs,
        "existing_cations": existing_cations,
        "existing_anions": existing_anions,
        "observed_cations": observed_cations,
        "observed_anions": observed_anions,
        "reserved_ion_counts": reserved,
        "add_cations": add_cations,
        "add_anions": add_anions,
        "bulk_salt_cations_to_add": bulk_salt_cations_to_add,
        "bulk_salt_anions_to_add": bulk_salt_anions_to_add,
        "neutralization_cations_to_add": add_cations - bulk_salt_cations_to_add,
        "neutralization_anions_to_add": add_anions - bulk_salt_anions_to_add,
        "final_cations": final_cations,
        "final_anions": final_anions,
        "achieved_pair_mM_initial_box": achieved_mM,
        "preion_net_charge_e": float(current_net_charge_e),
        "neutralize": bool(neutralize),
    }


def _configured_coordinate_charge(
    project_root: Path,
    coordinates: Path,
    solution_topology: Mapping[str, Any] | None,
    additional_topologies: tuple[Mapping[str, Any], ...] = (),
) -> float:
    """Sum audited topology component charges and explicit coordinate ions."""
    metadata_path = Path(project_root) / "02_topology" / "topology_components.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Cannot read component charges for ion planning: {exc}") from exc
    total = sum(
        float(item.get("net_charge_e", 0) or 0)
        for item in metadata.get("component_charges", [])
        if isinstance(item, Mapping)
    )
    counts = gro_residue_counts(coordinates)
    total += sum(
        int(counts.get(name, 0)) * charge
        for name, charge in ION_FORMAL_CHARGES.items()
    )
    if solution_topology is not None:
        residue = str(solution_topology.get("residue_name") or "").upper()
        total += int(counts.get(residue, 0)) * float(solution_topology.get("net_charge", 0) or 0)
    for item in additional_topologies:
        residue = str(item.get("residue_name") or "").upper()
        total += int(counts.get(residue, 0)) * float(item.get("net_charge", 0) or 0)
    return total


def _run_planned_bulk_genion(
    project_root: Path,
    config: Mapping[str, Any],
    coordinates: Path,
    tpr: Path,
    output: Path,
    topology: Path,
    solution_topology: Mapping[str, Any] | None,
    runner: CommandRunner,
    gmx: str,
    cation: str,
    anion: str,
    additional_topologies: tuple[Mapping[str, Any], ...] = (),
    reserved_ion_counts: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Add explicit counts so existing ions are not double-counted by -conc."""
    bulk_salt = salt_definition(config)
    if ION_FORMAL_CHARGES.get(cation) != 1 or ION_FORMAL_CHARGES.get(anion) != -1:
        raise ValidationError(
            "Automatic bulk-salt planning currently requires a reviewed monovalent cation/anion pair"
        )
    current_charge = _configured_coordinate_charge(
        project_root, coordinates, solution_topology, additional_topologies,
    )
    plan = planned_bulk_ion_counts(
        coordinates,
        cation=cation,
        anion=anion,
        # A disabled bulk-salt request still uses the selected monovalent
        # species as the neutralization fallback, but never creates paired
        # salt.  This distinction is what prevents a "no external salt"
        # project from silently becoming NaCl.
        target_mM=(
            float(bulk_salt["amount_mM"])
            if bool(bulk_salt.get("enabled", True)) else 0.0
        ),
        neutralize=bool(bulk_salt["neutralize"]),
        current_net_charge_e=current_charge,
        reserved_ion_counts=reserved_ion_counts,
    )
    plan.update({"cation": cation, "anion": anion, "coordinates": str(coordinates)})
    plan_path = Path(project_root) / "05_ions" / "bulk_ion_plan.json"
    plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    add_cations = int(plan["add_cations"])
    add_anions = int(plan["add_anions"])
    if add_cations == 0 and add_anions == 0:
        shutil.copy2(coordinates, output)
        return plan
    command = [
        gmx, "genion", "-s", str(tpr), "-o", str(output), "-p", str(topology),
        "-pname", cation, "-pq", "1", "-nname", anion, "-nq", "-1",
    ]
    if add_cations:
        command.extend(["-np", str(add_cations)])
    if add_anions:
        command.extend(["-nn", str(add_anions)])
    runner.run(
        command, cwd=Path(project_root) / "05_ions", stdin="SOL\n",
        required_inputs=[tpr, topology], expected_outputs=[output],
    )
    return plan


def set_topology_molecule_count(topology: Path, molecule_name: str, count: int) -> None:
    """Set one exact ``[ molecules ]`` row while preserving surrounding text."""
    if count < 0:
        raise ValidationError("Topology molecule count cannot be negative")
    lines = topology.read_text(encoding="utf-8", errors="replace").splitlines()
    section = ""
    matches: list[int] = []
    for index, raw in enumerate(lines):
        clean = raw.split(";", 1)[0].strip()
        header = re.match(r"^\[\s*([^]]+)\s*\]", clean)
        if header:
            section = header.group(1).strip().lower()
            continue
        if section == "molecules" and clean and not clean.startswith("#"):
            fields = clean.split()
            if fields and fields[0] == molecule_name:
                matches.append(index)
    if len(matches) != 1:
        raise ValidationError(
            f"Expected exactly one [ molecules ] row for {molecule_name!r}; found {len(matches)}"
        )
    index = matches[0]
    comment = ""
    if ";" in lines[index]:
        comment = " ;" + lines[index].split(";", 1)[1]
    lines[index] = f"{molecule_name:<20} {count}{comment}"
    topology.write_text("\n".join(lines) + "\n", encoding="utf-8")


def move_topology_molecule_after(topology: Path, molecule_name: str, predecessor: str) -> None:
    """Place a molecule row after its coordinate-order predecessor."""
    lines = topology.read_text(encoding="utf-8", errors="replace").splitlines()
    section = ""
    positions: dict[str, list[int]] = {molecule_name: [], predecessor: []}
    for index, raw in enumerate(lines):
        clean = raw.split(";", 1)[0].strip()
        header = re.match(r"^\[\s*([^]]+)\s*\]", clean)
        if header:
            section = header.group(1).strip().lower()
            continue
        if section != "molecules" or not clean or clean.startswith("#"):
            continue
        name = clean.split()[0]
        if name in positions:
            positions[name].append(index)
    if any(len(indices) != 1 for indices in positions.values()):
        raise ValidationError(
            f"Cannot order topology rows {predecessor!r} -> {molecule_name!r}; "
            f"found {positions}"
        )
    molecule_index = positions[molecule_name][0]
    predecessor_index = positions[predecessor][0]
    row = lines.pop(molecule_index)
    if molecule_index < predecessor_index:
        predecessor_index -= 1
    lines.insert(predecessor_index + 1, row)
    topology.write_text("\n".join(lines) + "\n", encoding="utf-8")


def remove_topology_molecule_rows(topology: Path, molecule_names: set[str]) -> None:
    """Remove generated ion rows from ``[ molecules ]`` before rerunning genion."""
    names = {str(name) for name in molecule_names}
    lines = topology.read_text(encoding="utf-8", errors="replace").splitlines()
    section = ""
    kept: list[str] = []
    for raw in lines:
        clean = raw.split(";", 1)[0].strip()
        header = re.match(r"^\[\s*([^]]+)\s*\]", clean)
        if header:
            section = header.group(1).strip().lower()
            kept.append(raw)
            continue
        if section == "molecules" and clean and not clean.startswith("#"):
            fields = clean.split()
            if fields and fields[0] in names:
                continue
        kept.append(raw)
    topology.write_text("\n".join(kept) + "\n", encoding="utf-8")


def write_analysis_index(
    coordinates: Path,
    path: Path,
    extra_residue_groups: Mapping[str, list[str]] | None = None,
    extra_atom_groups: Mapping[str, list[int]] | None = None,
    extra_solvent_residue_names: list[str] | None = None,
    complex_ligand_residue_names: Sequence[str] | None = None,
    *,
    allow_empty_solvent: bool = False,
) -> dict[str, int | None]:
    """Create deterministic index groups used by coupling and analysis."""
    atoms, _box = parse_gro(coordinates)
    all_indices = list(range(1, len(atoms) + 1))
    protein = [i for i, a in enumerate(atoms, 1) if a["resname"] in AMINO_ACIDS]
    nucleic = [i for i, a in enumerate(atoms, 1) if a["resname"] in NUCLEIC_ACIDS]
    dynamic_solvents = {str(name).upper() for name in (extra_solvent_residue_names or [])}
    solvent = [
        i for i, a in enumerate(atoms, 1)
        if a["resname"] in WATERS or a["resname"] in IONS or a["resname"] in dynamic_solvents
    ]
    solvent_set = set(solvent)
    protein_set = set(protein)
    nucleic_set = set(nucleic)
    solute = [i for i in all_indices if i not in solvent_set]
    protein_backbone_names = {"N", "CA", "C"}
    nucleic_backbone_names = {"P", "O5'", "C5'", "C4'", "C3'", "O3'", "O5*", "C5*", "C4*", "C3*", "O3*"}
    backbone = [
        i for i, a in enumerate(atoms, 1)
        if (a["resname"] in AMINO_ACIDS and a["name"] in protein_backbone_names)
        or (a["resname"] in NUCLEIC_ACIDS and a["name"] in nucleic_backbone_names)
    ]
    calpha = [i for i, a in enumerate(atoms, 1) if a["resname"] in AMINO_ACIDS and a["name"] == "CA"]
    ligand = [i for i in solute if i not in protein_set and i not in nucleic_set]
    receptor = protein if protein else nucleic
    if complex_ligand_residue_names is None:
        complex_group = solute
    else:
        complex_ligands = {
            str(name).strip().upper()
            for name in complex_ligand_residue_names
            if str(name).strip()
        }
        complex_group = list(dict.fromkeys([
            *receptor,
            *[
                i for i, atom in enumerate(atoms, 1)
                if atom["resname"] in complex_ligands
            ],
        ]))
    groups = {
        "System": all_indices,
        "Solute": solute,
        "Solvent_and_ions": solvent,
        "Receptor": receptor,
        "Protein": protein,
        "Backbone": backbone,
        "C-alpha": calpha,
        "Nucleic": nucleic,
        "Ligand": ligand,
        "Complex": complex_group,
    }
    # Generic contacts are defined on heavy atoms so explicit hydrogen
    # representation cannot change a geometric contact count.  Keep the full
    # receptor group for RMSD/H-bond workflows that intentionally require it.
    receptor_heavy = [
        index for index in receptor
        if not is_hydrogen_atom_name(atoms[index - 1].get("name"))
    ]
    if receptor_heavy:
        groups["Receptor_Heavy"] = receptor_heavy
    for name, residue_names in (extra_residue_groups or {}).items():
        accepted = {str(item).upper() for item in residue_names}
        indices = [i for i, atom in enumerate(atoms, 1) if atom["resname"] in accepted]
        groups[name] = indices
        # Heavy-atom companion group: ligand pose RMSD is defined on heavy
        # atoms, while hydrogen-bond detection still needs the full group.
        heavy = [
            index for index in indices
            if not is_hydrogen_atom_name(atoms[index - 1].get("name"))
        ]
        if heavy:
            groups[f"{name}_Heavy"] = heavy
    for name, indices in (extra_atom_groups or {}).items():
        groups[name] = list(dict.fromkeys(
            int(index) for index in indices if 1 <= int(index) <= len(atoms)
        ))
    for cofactor_name in sorted(COFACTORS):
        cofactor_atoms = [
            i for i, atom in enumerate(atoms, 1)
            if atom["resname"] == cofactor_name
        ]
        if cofactor_atoms:
            groups.setdefault(cofactor_name, cofactor_atoms)
    groups.setdefault("SASA_Selected_Ligands", [])
    groups.setdefault("SASA_Bound_Components", [])
    groups["SASA_Bulk_Water"] = [
        i for i, atom in enumerate(atoms, 1) if atom["resname"] in WATERS
    ]
    groups["SASA_Surface"] = sorted(
        set(solute)
        | set(groups["SASA_Selected_Ligands"])
        | set(groups["SASA_Bound_Components"])
    )
    # Append the new taxonomy after every historic group so all existing
    # GROMACS menu indices remain stable. ``Complex`` above keeps its legacy
    # receptor + primary-ligand membership.
    primary_ligand = list(groups.get("Primary_Ligand") or groups.get("Ligand") or ())
    if complex_ligand_residue_names is not None:
        primary_ligand = [
            index for index, atom in enumerate(atoms, 1)
            if atom["resname"] in complex_ligands
        ]
    groups["Primary_Ligand"] = primary_ligand
    component_ligands = sorted(
        (name for name in groups if re.fullmatch(r"Ligand_Component_\d+", name)),
        key=lambda name: int(name.rsplit("_", 1)[1]),
    )
    selected_ligand_groups = component_ligands or sorted(
        name for name in groups
        if name.startswith("Ligand_")
        and not name.endswith("_Heavy")
        and name != "Ligand_Heavy"
    )
    selected_ligands = sorted({
        index for name in selected_ligand_groups for index in groups.get(name, ())
    })
    if not selected_ligands:
        selected_ligands = primary_ligand
    if not groups.get("Selected_Complex"):
        groups["Selected_Complex"] = sorted(set(receptor) | set(selected_ligands))
    cofactor_members = set(
        groups.get("Molecular_Complex_Cofactors")
        or groups.get("SASA_Bound_Components")
        or ()
    )
    # Recognized prosthetic groups are part of the molecular-complex meaning;
    # arbitrary monatomic solvent ions remain excluded unless topology metadata
    # explicitly identifies them as bound components.
    for name, indices in groups.items():
        if name.upper() in COFACTORS:
            cofactor_members.update(indices)
    groups["Molecular_Complex_Cofactors"] = sorted(cofactor_members)
    groups["Molecular_Complex"] = sorted(
        set(receptor) | set(selected_ligands) | cofactor_members
    )
    lines: list[str] = []
    for name, indices in groups.items():
        required = {"System", "Solute", "Receptor", "Backbone", "Complex"}
        if not allow_empty_solvent:
            required.add("Solvent_and_ions")
        if not indices and name in required:
            raise ValueError(f"Required index group {name} is empty")
        lines.append(f"[ {name} ]")
        lines.extend(" ".join(str(item) for item in indices[start:start + 15]) for start in range(0, len(indices), 15))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {name: (number if indices else None) for number, (name, indices) in enumerate(groups.items())}


@dataclass(frozen=True)
class AnalysisIndexSnapshot:
    """Immutable one-based NDX memberships in first-seen group order."""

    path: Path
    sha256: str
    group_order: tuple[str, ...]
    memberships: tuple[tuple[int, ...], ...]
    group_sizes: tuple[int, ...]
    membership_digests: tuple[str, ...]

    def groups_copy(self) -> dict[str, list[int]]:
        return {name: list(indices) for name, indices in zip(
            self.group_order, self.memberships, strict=True,
        )}


class AnalysisIndexRegistry:
    def __init__(self) -> None:
        self._entries: dict[tuple[object, ...], AnalysisIndexSnapshot] = {}
        self.requests = 0
        self.actual_parses = 0
        self.cache_hits = 0

    def snapshot(self, path: Path) -> AnalysisIndexSnapshot:
        from .file_identity import exact_sha256

        path = Path(path).resolve()
        info = path.stat()
        digest = exact_sha256(path)
        key = (
            str(path), info.st_dev, info.st_ino, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns, digest,
        )
        self.requests += 1
        cached = self._entries.get(key)
        if cached is not None:
            self.cache_hits += 1
            return cached
        groups = _parse_index_atom_groups(path)
        self.actual_parses += 1
        names = tuple(groups)
        memberships = tuple(tuple(groups[name]) for name in names)
        snapshot = AnalysisIndexSnapshot(
            path, digest, names, memberships,
            tuple(len(values) for values in memberships),
            tuple(hashlib.sha256(" ".join(map(str, values)).encode()).hexdigest()
                  for values in memberships),
        )
        if exact_sha256(path) != digest:
            raise OSError(f"NDX changed while parsing: {path}")
        self._entries[key] = snapshot
        return snapshot


_INDEX_REGISTRY: ContextVar[AnalysisIndexRegistry | None] = ContextVar(
    "autogmx_analysis_index_registry", default=None,
)


@contextmanager
def analysis_index_scope():
    registry = AnalysisIndexRegistry()
    token = _INDEX_REGISTRY.set(registry)
    try:
        yield registry
    finally:
        _INDEX_REGISTRY.reset(token)


def current_index_registry() -> AnalysisIndexRegistry | None:
    return _INDEX_REGISTRY.get()


def read_index_atom_groups(path: Path) -> dict[str, list[int]]:
    registry = current_index_registry()
    if registry is not None:
        return registry.snapshot(path).groups_copy()
    return _parse_index_atom_groups(path)


def _parse_index_atom_groups(path: Path) -> dict[str, list[int]]:
    """Read one-based atom membership from an NDX without modifying it.

    Repeated group headers are merged in first-seen order.  This is useful for
    preserving user-defined groups in a run-owned augmented index while the
    canonical AutoGMX groups remain topology-derived.
    """

    result: dict[str, list[int]] = {}
    current: str | None = None
    for line_number, raw in enumerate(
        Path(path).read_text(encoding="utf-8", errors="replace").splitlines(), 1,
    ):
        clean = raw.split(";", 1)[0].strip()
        match = re.match(r"^\[\s*(.*?)\s*\]$", clean)
        if match:
            current = match.group(1).strip()
            if not current:
                raise ValueError(f"NDX group name is empty on line {line_number}")
            result.setdefault(current, [])
            continue
        if not clean:
            continue
        if current is None:
            raise ValueError(
                f"NDX atom row appears before a group header on line {line_number}"
            )
        try:
            indices = [int(token) for token in clean.split()]
        except ValueError as exc:
            raise ValueError(f"Invalid NDX atom index on line {line_number}") from exc
        if any(index <= 0 for index in indices):
            raise ValueError(f"NDX atom indices must be positive on line {line_number}")
        result[current].extend(indices)
    return {
        name: list(dict.fromkeys(indices))
        for name, indices in result.items()
    }


def read_index_groups(path: Path) -> dict[str, int | None]:
    """Recover group numbers and detect intentionally empty groups from an NDX."""
    result: dict[str, int | None] = {}
    current: str | None = None
    counts: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.match(r"^\s*\[\s*(.*?)\s*\]", line)
        if match:
            current = match.group(1)
            counts[current] = 0
            result[current] = len(result)
        elif current and line.strip():
            counts[current] += len(line.split())
    for name, count in counts.items():
        if count == 0:
            result[name] = None
    return result


def is_hydrogen_atom_name(name: Any) -> bool:
    """Return whether a GRO atom name denotes hydrogen (heavy-atom selection).

    GROMACS/GROMOS/CHARMM/AMBER force fields name hydrogens with a leading
    ``H`` after any leading position digit (H, HA, 1HG1, HZ3). This is a
    naming convention, not an element lookup: GROMACS GRO files carry no
    element column, so heavy-atom groups derived this way are a documented
    convention and the atom count is reported for review.
    """
    return re.match(r"^\d*H", str(name or "").strip(), re.IGNORECASE) is not None


def build_project_analysis_atom_groups(
    config: Mapping[str, Any],
    topology_metadata: Mapping[str, Any],
    final_atoms: list[Mapping[str, Any]],
) -> dict[str, list[int]]:
    """Build stable project-owned component and multimer index groups.

    ``Complex`` deliberately retains the historic receptor plus *primary*
    ligand meaning.  ``Multimer_Aggregate`` is the separate all-protein plus
    all-selected-ligand union used for multimer PBC handling; solvent and ions
    are excluded because they are not selected protein/ligand components.
    """

    def stable(indices: list[int]) -> list[int]:
        return list(dict.fromkeys(
            int(index) for index in indices if int(index) > 0
        ))

    extra: dict[str, list[int]] = {}
    component_groups: dict[str, list[int]] = {}
    qm_target = str(config.get("qm", {}).get("target_component") or "")
    components = topology_metadata.get("component_charges", [])
    components = components if isinstance(components, list) else []
    for position, component in enumerate(components, 1):
        if not isinstance(component, Mapping):
            continue
        component_id = str(component.get("component_id") or "")
        if not component_id:
            continue
        start = int(component.get("atom_start", 0))
        end = int(component.get("atom_end", -1))
        indices = list(range(start, end + 1)) if start > 0 and end >= start else []
        indices = stable(indices)
        component_groups[component_id] = indices
        extra[f"Component_{position}"] = indices
        extra[f"Component_{component_id}"] = indices
        if component_id == qm_target:
            extra["QM_Substrate"] = indices

    roles = selected_component_role_lists(config)
    selected_roles = (*roles["proteins"], *roles["ligands"])
    for identifier in selected_roles:
        if identifier not in component_groups:
            raise ValueError(
                f"Selected component {identifier!r} is missing from topology metadata"
            )
        indices = component_groups[identifier]
        if not indices:
            raise ValueError(
                f"Selected component {identifier!r} has an empty atom range"
            )
        invalid = [
            index for index in indices
            if index < 1 or index > len(final_atoms)
        ]
        if invalid:
            raise ValueError(
                f"Selected component {identifier!r} atom range is outside "
                f"1..{len(final_atoms)}"
            )
    protein_components = [
        stable(component_groups.get(identifier, []))
        for identifier in roles["proteins"]
    ]
    ligand_components = [
        stable(component_groups.get(identifier, []))
        for identifier in roles["ligands"]
    ]
    receptor = stable([
        index for component in protein_components for index in component
    ])
    all_ligands = stable([
        index for component in ligand_components for index in component
    ])
    primary = primary_ligand_id(config)
    ligand = stable(component_groups.get(primary, [])) if primary else []

    if receptor:
        extra["Receptor"] = receptor
        extra["Complex"] = stable([*receptor, *ligand])
        extra["Primary_Ligand"] = ligand
        extra["Multimer_Aggregate"] = stable([*receptor, *all_ligands])
        if ligand:
            extra["Ligand"] = ligand
        if all_ligands:
            extra["All_Ligands"] = all_ligands
            extra["Selected_Complex"] = stable([*receptor, *all_ligands])
            extra["SASA_Selected_Ligands"] = all_ligands
    reviewed_bound: list[int] = []
    for component in components:
        if not isinstance(component, Mapping):
            continue
        if str(component.get("component_kind") or "").casefold() not in {"cofactor", "ion"}:
            continue
        identifier = str(component.get("component_id") or "")
        if identifier in component_groups:
            reviewed_bound.extend(component_groups[identifier])
    if reviewed_bound:
        extra["SASA_Bound_Components"] = stable(reviewed_bound)
        extra["Molecular_Complex_Cofactors"] = stable(reviewed_bound)

    backbone_names = {"N", "CA", "C"}
    for position, atoms in enumerate(protein_components, 1):
        extra[f"Protein_Chain_{position}"] = atoms
        extra[f"Protein_Chain_{position}_Backbone"] = [
            index for index in atoms
            if index <= len(final_atoms)
            and str(final_atoms[index - 1].get("name") or "").upper() in backbone_names
        ]
    for position, atoms in enumerate(ligand_components, 1):
        extra[f"Ligand_Component_{position}"] = atoms
        # Ligand pose RMSD/contacts are defined on heavy atoms, while
        # hydrogen-bond detection needs the hydrogens. Keep both selections so
        # each metric uses the scientifically correct one.
        heavy = [
            index for index in atoms
            if index <= len(final_atoms)
            and not is_hydrogen_atom_name(final_atoms[index - 1].get("name"))
        ]
        if heavy:
            extra[f"Ligand_Component_{position}_Heavy"] = heavy
    if ligand:
        ligand_heavy = [
            index for index in ligand
            if index <= len(final_atoms)
            and not is_hydrogen_atom_name(final_atoms[index - 1].get("name"))
        ]
        if ligand_heavy:
            extra["Ligand_Heavy"] = ligand_heavy
    return extra


def system_summary(coordinates: Path, topology: Path) -> dict[str, Any]:
    """Summarize the final solvated coordinate set and net charge if logged by grompp."""
    atoms, box = parse_gro(coordinates)
    residue_counts = gro_residue_counts(coordinates)
    water_molecules = sum(residue_counts.get(name, 0) for name in WATERS)
    ion_counts = {name: residue_counts[name] for name in IONS if residue_counts.get(name, 0)}
    volume = box_volume_nm3(box)
    charge = None
    grompp_log = topology.parent.parent / "logs" / "commands.log"
    if grompp_log.is_file():
        last_ions_grompp: dict[str, Any] | None = None
        for raw in grompp_log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            command = [str(item) for item in record.get("command", [])]
            if "grompp" not in command or not any(item.lower().endswith("ions.tpr") for item in command):
                continue
            if int(record.get("returncode", 1)) == 0:
                last_ions_grompp = record
        if last_ions_grompp is not None:
            combined = str(last_ions_grompp.get("stdout", "")) + "\n" + str(last_ions_grompp.get("stderr", ""))
            matches = re.findall(r"total charge\s*:?\s*([-+]?\d+(?:\.\d+)?)", combined, re.I)
            # Successful grompp emits the warning only for a non-zero charge.
            charge = float(matches[-1]) if matches else 0.0
    ion_charge = sum(count * ION_FORMAL_CHARGES.get(name, 0) for name, count in ion_counts.items())
    final_charge = charge + ion_charge if charge is not None else None
    return {
        "total_atoms": len(atoms),
        "residue_count": sum(residue_counts.values()),
        "water_molecules": water_molecules,
        "ion_counts": ion_counts,
        "box_values_nm": box,
        "volume_nm3": volume,
        "pre_ionization_net_charge_e": charge,
        "ion_charge_e": ion_charge,
        "final_net_charge_e": final_charge,
    }


def _load_solution_topology(
    project_root: Path, solution: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Load and validate installed organic-solvent or molecular-ion metadata."""
    needs_topology = (
        solution["category"] == "organic-solvent" and float(solution["amount"]) > 0
    ) or is_reviewed_molecular_ion(solution)
    if not needs_topology:
        return None
    metadata_path = project_root / "02_topology" / "topology_components.json"
    if not metadata_path.is_file():
        raise ValidationError("Solution-component topology metadata is missing")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    raw = metadata.get("solution_topology")
    if not isinstance(raw, dict):
        raise ValidationError("Reviewed solution-component topology was not installed")
    expected_kind = "organic-solvent" if solution["category"] == "organic-solvent" else "molecular-ion"
    if str(raw.get("kind")) != expected_kind:
        raise ValidationError(
            f"Installed solution topology kind is {raw.get('kind')!r}; expected {expected_kind!r}"
        )
    component_gro = project_root / "02_topology" / str(raw.get("gro") or "")
    component_itp = project_root / "02_topology" / str(raw.get("itp") or "")
    if not component_gro.is_file() or not component_itp.is_file():
        raise ValidationError("Installed solution-component ITP/GRO files are missing")
    if not str(raw.get("residue_name") or "").strip():
        raise ValidationError("Solution-component residue name is missing")
    return raw


def _load_solution_topologies(
    project_root: Path,
) -> tuple[dict[str, Any], ...]:
    """Load every installed solution molecular component (0..N)."""
    metadata_path = project_root / "02_topology" / "topology_components.json"
    if not metadata_path.is_file():
        return ()
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Cannot read solution topology metadata: {exc}") from exc
    collection = metadata.get("solution_topologies")
    if isinstance(collection, list):
        records = [dict(item) for item in collection if isinstance(item, Mapping)]
    else:
        legacy = metadata.get("solution_topology")
        records = [dict(legacy)] if isinstance(legacy, Mapping) else []
    seen_artifacts: dict[str, str] = {}
    for record in records:
        if not str(record.get("kind")) or not str(record.get("residue_name")):
            raise ValidationError("Installed solution-component record is missing kind/residue_name")
        for key in ("itp", "gro"):
            path = project_root / "02_topology" / str(record.get(key) or "")
            if not path.is_file():
                raise ValidationError(f"Installed solution-component {key.upper()} file is missing")
            try:
                relative = path.resolve().relative_to((project_root / "02_topology").resolve()).as_posix()
            except ValueError as exc:
                raise ValidationError("Solution component artifact escapes topology directory") from exc
            owner = str(record.get("component_id") or record.get("species") or "unknown")
            previous = seen_artifacts.get(relative)
            if previous is not None and previous != owner:
                raise ValidationError(
                    f"Solution components {previous!r} and {owner!r} share {key.upper()} artifact {relative!r}; "
                    "component-specific storage is required"
                )
            seen_artifacts[relative] = owner
        manifest_value = record.get("parameter_manifest")
        if manifest_value:
            manifest_path = project_root / "02_topology" / str(manifest_value)
            if not manifest_path.is_file():
                raise ValidationError("Installed solution-component parameter manifest is missing")
            from .solution_package import verify_solution_manifest
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            solution = {
                "category": "organic-solvent" if record["kind"] == "organic-solvent" else "ion",
                "component": manifest.get("component"),
                "molecular_species": record.get("species"),
                "molecular_ion_charge": record.get("formal_charge", record.get("net_charge")),
            }
            verified = verify_solution_manifest(
                manifest_path, solution,
                itp=project_root / "02_topology" / record["itp"],
                gro=project_root / "02_topology" / record["gro"],
                prm=project_root / "02_topology" / record["prm"] if record.get("prm") else None,
            )
            if (verified["molecule_type_name"] != record.get("molecule_name")
                    or verified["residue_name"] != record["residue_name"]
                    or (record.get("component_id") and verified["component_id"] != record["component_id"])):
                raise ValidationError("SOLUTION_PARAMETER_IDENTITY_MISMATCH: topology metadata differs")
    return tuple(records)


def _solution_record_for_species(
    solution_topologies: Sequence[Mapping[str, Any]], species: str,
) -> Mapping[str, Any]:
    for record in solution_topologies:
        if str(record.get("species") or "").lower() == str(species).lower():
            return record
    raise ValidationError(f"No installed solution topology record for species {species!r}")


def _build_multi_component_solution(
    project_root: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    checkpoints: CheckpointStore,
    boxed: Path,
    topol: Path,
    solution_topologies: tuple[Mapping[str, Any], ...],
    solvation_dir: Path,
    composition_path: Path,
    water_box: str,
) -> tuple[Path, dict[str, Any]]:
    """Insert every molecular solution component before the single water fill.

    This is the compiled execution path that the legacy single-``solution``
    builder could not express: Methanol (solvent-capacity basis) and NH4+
    (cell-volume basis) are both inserted molecularly, then the remaining volume
    is filled once with water.  The charge ledger is complete before the first
    insertion, so neutralizing NH4+ never waits for the genion stage.
    """
    from .solution_execution import compile_solution_execution

    metadata_path = project_root / "02_topology" / "topology_components.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Cannot read component charges for solution planning: {exc}") from exc
    system_charge = sum(
        float(item.get("net_charge_e", 0) or 0)
        for item in metadata.get("component_charges", [])
        if isinstance(item, Mapping)
    )
    _boxed_atoms, boxed_values = parse_gro(boxed)
    box_volume = box_volume_nm3(boxed_values)
    temperature_K = float(
        config.get("simulation", {}).get("temperature_K", 300) or 300
    )

    # Accessible solvent capacity is estimated from a no-topology pure-water
    # pass, exactly as the legacy co-solvent path does.  NH4Cl uses cell volume.
    water_reference = solvation_dir / "water_reference.gro"
    if not checkpoints.is_complete("organic_cosolvent_reference", [water_reference], inputs=[boxed]):
        runner.run(
            [gmx, "solvate", "-cp", str(boxed), "-cs", water_box, "-o", str(water_reference)],
            cwd=solvation_dir, required_inputs=[boxed], expected_outputs=[water_reference],
        )
        checkpoints.complete("organic_cosolvent_reference", [water_reference], inputs=[boxed])
    accessible_water = sum(
        gro_residue_counts(water_reference).get(name, 0) for name in WATERS
    )

    execution = compile_solution_execution(
        config, box_volume_nm3=box_volume, temperature_K=temperature_K,
        existing_net_charge_e=system_charge,
        accessible_solvent_water_count=accessible_water,
    )

    current = boxed
    inserted_outputs: list[Path] = []
    inputs = [boxed, water_reference]
    for position, binding in enumerate(execution.molecular_components, 1):
        record = _solution_record_for_species(solution_topologies, binding.species)
        molecule_gro = project_root / "02_topology" / str(record["gro"])
        molecule_itp = project_root / "02_topology" / str(record["itp"])
        inputs.extend([molecule_gro, molecule_itp])
        # Every insertion gets a deterministic, component-specific artifact.
        # Reusing ``solute_with_cosolvent.gro``/``solute_with_molecular_ion.gro``
        # allowed the second component to overwrite the first component's
        # recovery evidence when multiple solvents/ions were requested.
        safe_id = re.sub(
            r"[^A-Za-z0-9._-]+", "_", str(binding.identifier),
        ).strip("._-") or f"component_{position:03d}"
        output = solvation_dir / f"solute_with_{safe_id}_{position:03d}.gro"
        inserted_outputs.append(output)
        if binding.count:
            runner.run(
                [gmx, "insert-molecules", "-f", str(current), "-ci", str(molecule_gro),
                 "-o", str(output), "-nmol", str(binding.count), "-try", "100"],
                cwd=solvation_dir, required_inputs=[current, molecule_gro],
                expected_outputs=[output],
            )
        else:
            shutil.copy2(current, output)
        found = gro_residue_counts(output).get(
            str(record["residue_name"]).upper(), 0,
        )
        if found != binding.count:
            raise ValidationError(
                f"GROMACS inserted {found} {binding.species} molecules; {binding.count} were requested"
            )
        set_topology_molecule_count(topol, str(record["molecule_name"]), binding.count)
        current = output

    # Fill the remaining volume once with water; never use a molecular or
    # polyatomic component as a replaceable water surrogate.
    mixed = solvation_dir / "mixed_solvent.gro"
    runner.run(
        [gmx, "solvate", "-cp", str(current), "-cs", water_box,
         "-o", str(mixed), "-p", str(topol)],
        cwd=solvation_dir, required_inputs=[current, topol], expected_outputs=[mixed],
    )
    final_counts = gro_residue_counts(mixed)
    water_count = sum(final_counts.get(name, 0) for name in WATERS)
    if water_count < 1:
        raise ValidationError("Mixed-solvent construction left no water for ion replacement")
    set_topology_molecule_count(topol, "SOL", water_count)
    for binding in execution.molecular_components:
        record = _solution_record_for_species(solution_topologies, binding.species)
        found = final_counts.get(str(record["residue_name"]).upper(), 0)
        if found != binding.count:
            raise ValidationError(
                f"{binding.species} count changed during water fill: expected {binding.count}, found {found}"
            )
        set_topology_molecule_count(topol, str(record["molecule_name"]), found)
        move_topology_molecule_after(topol, "SOL", str(record["molecule_name"]))

    composition = {
        "schema_version": 1,
        "requested": {
            "cosolvents": [
                {"species": item.species, "target": dict(item.solution.get("target", {})) or
                 {"value": item.solution.get("amount"), "unit": item.solution.get("unit")}}
                for item in execution.molecular_components if item.kind == "organic-solvent"
            ],
            "salts": [
                {"salt": key, "formula_units": value}
                for key, value in execution.bulk_formula_units.items()
            ],
        },
        "box_volume_nm3": box_volume,
        "accessible_solvent_water_count": accessible_water,
        "system_charge_e": system_charge,
        "molecular_components": [
            {
                "species": item.species, "kind": item.kind, "count": item.count,
                "charge_e": item.charge_e, "count_basis": item.count_basis,
            }
            for item in execution.molecular_components
        ],
        "monatomic_components": [
            {"species": item.species, "count": item.count, "charge_e": item.charge_e}
            for item in execution.monatomic_components
        ],
        "bulk_formula_units": execution.bulk_formula_units,
        "neutralization_ledger": execution.neutralization_ledger,
        "water_molecules_after_filling": water_count,
    }
    _atomic_json(composition_path, composition)
    checkpoints.complete(
        "molecular_ion_solution",
        [*inserted_outputs, mixed, composition_path],
        inputs=inputs,
    )
    return mixed, composition


def _build_multi_component_system(
    project_root: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    checkpoints: CheckpointStore,
    *,
    capabilities: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Full box -> molecular insert -> water fill -> genion pipeline."""
    topol = project_root / "02_topology" / "topol.top"
    complex_gro = project_root / "02_topology" / "complex.gro"
    water_box = water_coordinate_box(config)
    box_dir = project_root / "03_box"
    solvation_dir = project_root / "04_solvation"
    ion_dir = project_root / "05_ions"
    base_topology = topol.parent / "topol_before_solvation.top"
    solution_topologies = _load_solution_topologies(project_root)
    base_inputs = [complex_gro, topol.parent / "topology_components.json"]
    for component in solution_topologies:
        for key in ("itp", "gro", "prm"):
            if component.get(key):
                base_inputs.append(topol.parent / str(component[key]))
    # Include local parameter dependencies without hashing the mutable root
    # topol.top as an input to its own pre-solvation snapshot.
    from .topology import local_topology_dependencies
    source_topology = base_topology if base_topology.is_file() else topol
    for relative in local_topology_dependencies(source_topology):
        dependency = topol.parent / relative
        if dependency.resolve() != source_topology.resolve():
            base_inputs.append(dependency)
    base_inputs = list(dict.fromkeys(base_inputs))
    # Generic checkpoint adoption can migrate config hashes when files match.
    # That is not evidence that a changed solution recipe is safe to reuse.
    base_marker = checkpoints.marker("topology_before_solvation")
    if base_marker.is_file():
        try:
            base_record = json.loads(base_marker.read_text(encoding="utf-8"))
            same_config = isinstance(base_record, Mapping) and base_record.get("config_hash") == fingerprint(config)
        except (OSError, ValueError):
            same_config = False
        if not same_config:
            raise ValidationError("SOLUTION_BASE_TOPOLOGY_UNVERIFIED: starting snapshot configuration differs or is unreadable")
    base_complete = checkpoints.is_complete(
        "topology_before_solvation", [base_topology], inputs=base_inputs,
    )
    if not base_complete:
        # Never promote a possibly post-solvation topology into the immutable
        # starting snapshot after a configuration change or missing marker.
        prior_artifacts = (base_topology, topol.parent / "topol_preion.top",
                           topol.parent / "topol_postion.top", ion_dir / "ionized.gro",
                           solvation_dir / "mixed_solvent.gro")
        prior_markers = ("topology_before_solvation", "molecular_ion_solution", "ions")
        if (any(path.exists() for path in prior_artifacts)
                or any(checkpoints.marker(name).exists() for name in prior_markers)):
            raise ValidationError(
                "SOLUTION_BASE_TOPOLOGY_UNVERIFIED: configuration or starting topology "
                "identity changed; refusing to replace the pre-solvation snapshot "
                "with an already modified topology. Rebuild in a fresh system workspace."
            )
    for directory in (box_dir, solvation_dir, ion_dir):
        directory.mkdir(parents=True, exist_ok=True)

    mdp_files = write_mdp_set(
        config, project_root / "config" / "mdp", capabilities,
    )
    boxed = box_dir / "boxed.gro"
    if not checkpoints.is_complete("box", [boxed], inputs=[complex_gro]):
        box_cfg = config.get("box", {})
        runner.run([
            gmx, "editconf", "-f", str(complex_gro), "-o", str(boxed), "-c",
            "-d", str(box_cfg.get("distance_nm")), "-bt", str(box_cfg.get("type")),
        ], cwd=box_dir, required_inputs=[complex_gro], expected_outputs=[boxed])
        checkpoints.complete("box", [boxed], inputs=[complex_gro])

    if not base_complete:
        shutil.copy2(topol, base_topology)
        checkpoints.complete("topology_before_solvation", [base_topology], inputs=base_inputs)
    shutil.copy2(base_topology, topol)

    composition_path = solvation_dir / "mixed_solvent_composition.json"
    ion_input, _composition = _build_multi_component_solution(
        project_root, config, runner, gmx, checkpoints, boxed, topol,
        solution_topologies, solvation_dir, composition_path, water_box,
    )

    # Monatomic components go through genion; molecular components are already
    # inserted and must not be replaced.  Charge ledger was finalized before the
    # molecular insertion, so only monatomic neutralizers remain here.
    from .solution_execution import compile_solution_execution
    metadata = json.loads(
        (project_root / "02_topology" / "topology_components.json").read_text(encoding="utf-8"),
    )
    system_charge = sum(
        float(item.get("net_charge_e", 0) or 0)
        for item in metadata.get("component_charges", [])
        if isinstance(item, Mapping)
    )
    _boxed_atoms, boxed_values = parse_gro(boxed)
    box_volume = box_volume_nm3(boxed_values)
    temperature_K = float(config.get("simulation", {}).get("temperature_K", 300) or 300)
    accessible_water = sum(
        gro_residue_counts(solvation_dir / "water_reference.gro").get(name, 0) for name in WATERS
    )
    execution = compile_solution_execution(
        config, box_volume_nm3=box_volume, temperature_K=temperature_K,
        existing_net_charge_e=system_charge, accessible_solvent_water_count=accessible_water,
    )
    required_monatomic = sum(item.count for item in execution.monatomic_components)
    replaceable_water = sum(
        gro_residue_counts(ion_input).get(name, 0) for name in WATERS
    )
    if replaceable_water < required_monatomic:
        raise ValidationError(
            "Insufficient replaceable water for genion: "
            f"required {required_monatomic} monatomic ions, available water {replaceable_water}. "
            "Methanol/NH4+ are protected and cannot be used for replacement."
        )

    ions_tpr = ion_dir / "ions.tpr"
    ionized = ion_dir / "ionized.gro"
    preion_topology = topol.parent / "topol_preion.top"
    postion_topology = topol.parent / "topol_postion.top"
    runner.run([
        gmx, "grompp", "-f", str(mdp_files["ions"]), "-c", str(ion_input),
        "-p", str(topol), "-o", str(ions_tpr), "-maxwarn", "0",
    ], cwd=ion_dir, required_inputs=[mdp_files["ions"], ion_input, topol],
        expected_outputs=[ions_tpr])
    shutil.copy2(topol, preion_topology)

    current = ion_input
    # Chemical species identifiers are not GROMACS residue/type names.
    ion_names = {"Na+": "NA", "K+": "K", "Cl-": "CL"}
    active_tpr = ions_tpr
    for position, component in enumerate(execution.monatomic_components):
        if component.count == 0:
            continue
        species = ion_names.get(component.species)
        charge = int(component.charge_e)
        if species is None or ION_FORMAL_CHARGES.get(species) != charge or charge not in {-1, 1}:
            raise ValidationError(
                f"Automatic genion only supports monovalent monatomic ions, got {species} ({charge:+d})"
            )
        if current != ion_input:
            active_tpr = ion_dir / f"ions_stage_{position}.tpr"
            runner.run([
                gmx, "grompp", "-f", str(mdp_files["ions"]), "-c", str(current),
                "-p", str(topol), "-o", str(active_tpr), "-maxwarn", "0",
            ], cwd=ion_dir, required_inputs=[mdp_files["ions"], current, topol],
                expected_outputs=[active_tpr])
        output = ion_dir / f"ionized_{species}.gro"
        command = [
            gmx, "genion", "-s", str(active_tpr), "-o", str(output),
            "-p", str(topol), "-pname", species if charge > 0 else "NA",
            "-pq", str(charge if charge > 0 else 1),
            "-nname", species if charge < 0 else "CL",
            "-nq", str(charge if charge < 0 else -1),
        ]
        command.extend(["-np", str(component.count)] if charge > 0 else ["-nn", str(component.count)])
        runner.run(command, cwd=ion_dir, stdin="SOL\n",
                   required_inputs=[active_tpr, topol], expected_outputs=[output])
        current = output
    shutil.copy2(current, ionized)
    shutil.copy2(topol, postion_topology)

    _validate_existing_ion_stage(
        ion_input, ionized, postion_topology,
        solution_topology=None, additional_topologies=solution_topologies,
    )
    final_tpr = ion_dir / "final_system.tpr"
    runner.run([
        gmx, "grompp", "-f", str(mdp_files["ions"]), "-c", str(ionized),
        "-p", str(topol), "-o", str(final_tpr), "-maxwarn", "0",
    ], cwd=ion_dir, required_inputs=[mdp_files["ions"], ionized, topol],
        expected_outputs=[final_tpr])
    checkpoints.complete(
        "ions", [ionized, ions_tpr, postion_topology, final_tpr],
        inputs=[preion_topology, ion_input],
    )
    return _finalize_system_result(
        project_root, config, topol, ionized,
        None,
        composition_path,
    )


def _load_phosphate_topologies(
    project_root: Path, config: Mapping[str, Any],
) -> tuple[dict[str, Any], ...]:
    """Load the two reviewed phosphate-anion topology records."""
    definition = phosphate_buffer_definition(config)
    if not definition["enabled"]:
        return ()
    metadata_path = project_root / "02_topology" / "topology_components.json"
    if not metadata_path.is_file():
        raise ValidationError("Phosphate-buffer topology metadata is missing")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    records = metadata.get("buffer_topologies")
    if not isinstance(records, list) or len(records) != 2:
        raise ValidationError("Reviewed KH2PO4/K2HPO4 topology pair was not installed")
    by_formula = {
        str(item.get("formula")): dict(item)
        for item in records if isinstance(item, Mapping)
    }
    if set(by_formula) != {"KH2PO4", "K2HPO4"}:
        raise ValidationError("Phosphate topology metadata must contain KH2PO4 and K2HPO4 forms")
    result: list[dict[str, Any]] = []
    for formula, charge in (("KH2PO4", -1.0), ("K2HPO4", -2.0)):
        item = by_formula[formula]
        if not math.isclose(float(item.get("net_charge", 99)), charge, abs_tol=1e-4):
            raise ValidationError(f"{formula} installed topology has the wrong net charge")
        for key in ("itp", "gro"):
            path = project_root / "02_topology" / str(item.get(key) or "")
            if not path.is_file():
                raise ValidationError(f"Installed {formula} {key.upper()} file is missing")
        result.append(item)
    return tuple(result)


def _load_explicit_buffer_topologies(
    project_root: Path, config: Mapping[str, Any],
) -> tuple[dict[str, Any], ...]:
    """Load every installed reviewed form for a non-phosphate explicit buffer."""
    definition = explicit_buffer_definition(config)
    if not definition["enabled"]:
        return ()
    metadata_path = project_root / "02_topology" / "topology_components.json"
    if not metadata_path.is_file():
        raise ValidationError("Explicit-buffer topology metadata is missing")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    records = [
        dict(item) for item in metadata.get("buffer_topologies", [])
        if isinstance(item, Mapping) and item.get("kind") == "explicit-buffer-form"
    ]
    expected = {str(item["form_id"]): item for item in definition["forms"]}
    installed = {str(item.get("form_id")): item for item in records}
    if set(installed) != set(expected):
        raise ValidationError(
            "Installed explicit-buffer forms do not match the current configuration"
        )
    result: list[dict[str, Any]] = []
    for form in definition["forms"]:
        form_id = str(form["form_id"])
        item = installed[form_id]
        if not math.isclose(
            float(item.get("net_charge", 99)), float(form["formal_charge"]), abs_tol=1e-4,
        ):
            raise ValidationError(f"Installed explicit-buffer form {form_id} has the wrong charge")
        for key in ("itp", "gro"):
            path = project_root / "02_topology" / str(item.get(key) or "")
            if not path.is_file():
                raise ValidationError(f"Installed explicit-buffer form {form_id} {key.upper()} is missing")
        result.append(item)
    return tuple(result)


def _finalize_system_result(
    project_root: Path,
    config: Mapping[str, Any],
    topol: Path,
    ionized: Path,
    solution_topology: Mapping[str, Any] | None,
    composition_path: Path,
    phosphate_topologies: tuple[Mapping[str, Any], ...] = (),
    explicit_buffer_topologies: tuple[Mapping[str, Any], ...] = (),
) -> dict[str, Any]:
    """Create index groups and summaries without mutating the ionized topology."""
    if has_multicomponent_solution_schema(config):
        # The multi-component builder composes its own summary; legacy single-
        # slot normalisers would raise here.  Use inert placeholders and skip
        # the single organic-solvent / molecular-ion finalize branches below.
        solution = {
            "category": "none", "component": "", "amount": 0, "unit": "mM",
            "incorporation": "automatic", "neutralize": True,
        }
        bulk_salt = {
            "component": None, "amount_mM": 0.0, "enabled": False,
            "neutralize": True,
        }
    else:
        solution = solution_definition(config)
        bulk_salt = salt_definition(config)
    index = project_root / "config" / "index.ndx"
    extra_atom_groups: dict[str, list[int]] = {}
    final_atoms, final_box_values = parse_gro(ionized)
    topology_components = project_root / "02_topology" / "topology_components.json"
    topology_metadata: Mapping[str, Any] = {}
    if topology_components.is_file():
        topology_metadata = json.loads(topology_components.read_text(encoding="utf-8"))
        if isinstance(topology_metadata, Mapping):
            extra_atom_groups.update(build_project_analysis_atom_groups(
                config, topology_metadata, final_atoms,
            ))
    solution_residue_names = [
        *([str(solution_topology["residue_name"])] if solution_topology else []),
        *(str(item["residue_name"]) for item in phosphate_topologies),
        *(str(item["residue_name"]) for item in explicit_buffer_topologies),
    ]
    solution_group_name = (
        "Organic_cosolvent"
        if solution_topology and solution_topology.get("kind") == "organic-solvent"
        else "Molecular_ion"
    )
    extra_residue_groups: dict[str, list[str]] = {}
    if solution_topology:
        extra_residue_groups[solution_group_name] = [str(solution_topology["residue_name"])]
    if has_multicomponent_solution_schema(config):
        for record in topology_metadata.get("solution_topologies", []):
            residue = str(record["residue_name"])
            solution_residue_names.append(residue)
            group = "Organic_cosolvent" if record["kind"] == "organic-solvent" else "Molecular_ion"
            extra_residue_groups.setdefault(group, []).append(residue)
    if phosphate_topologies:
        extra_residue_groups["Phosphate_buffer"] = [
            str(item["residue_name"]) for item in phosphate_topologies
        ]
    if explicit_buffer_topologies:
        extra_residue_groups["Experimental_buffer"] = [
            str(item["residue_name"]) for item in explicit_buffer_topologies
        ]
    group_numbers = write_analysis_index(
        ionized,
        index,
        extra_residue_groups=extra_residue_groups or None,
        extra_atom_groups=extra_atom_groups,
        extra_solvent_residue_names=solution_residue_names,
    )
    summary = system_summary(ionized, topol)
    summary["scientific_identity"] = system_scientific_identity(config)
    composition_evidence = {}
    if composition_path.is_file():
        composition_evidence = json.loads(composition_path.read_text(encoding="utf-8"))
    summary["artifact_scientific_identity"] = artifact_scientific_identity(
        summary["scientific_identity"],
        {"topology_identity": topology_metadata.get("artifact_scientific_identity"),
         "execution_plan": composition_evidence,
         "coordinates": file_fingerprints([ionized]),
         "topology": file_fingerprints([topol])},
    )
    if has_multicomponent_solution_schema(config):
        from .solution_schema import normalize_solution_recipe, solution_recipe_to_dict
        summary["solution_recipe"] = solution_recipe_to_dict(normalize_solution_recipe(config))
        summary["solution_execution_plan"] = composition_evidence
    box_config = dict(config.get("box", {}))
    summary["box_type"] = box_config.get("type")
    summary["box_selection_mode"] = box_config.get("selection_mode", "manual")
    summary["box_distance_nm"] = box_config.get("distance_nm")
    summary["box_vectors_nm"] = final_box_values
    summary["requested_solution"] = solution
    summary["requested_bulk_salt"] = bulk_salt
    bulk_plan_path = project_root / "05_ions" / "bulk_ion_plan.json"
    bulk_plan: dict[str, Any] = {}
    if bulk_plan_path.is_file():
        try:
            loaded_plan = json.loads(bulk_plan_path.read_text(encoding="utf-8"))
            if isinstance(loaded_plan, Mapping):
                bulk_plan = dict(loaded_plan)
        except (OSError, json.JSONDecodeError):
            bulk_plan = {}
    final_counts_for_categories = gro_residue_counts(ionized)
    molecular_counterion = (
        str(solution.get("counterion") or "").upper()
        if is_reviewed_molecular_ion(solution) else ""
    )
    molecular_counterion_count = (
        int(final_counts_for_categories.get(str(solution_topology.get("residue_name") or "").upper(), 0))
        * counterions_per_molecule(solution)
        if molecular_counterion and solution_topology else 0
    )
    target_pairs = int(bulk_plan.get("target_pairs", 0) or 0)
    summary["ion_categories"] = {
        "bulk_salt": {
            "enabled": bool(bulk_salt.get("enabled", False)),
            "component": bulk_salt.get("component"),
            "target_mM": float(bulk_salt.get("amount_mM", 0) or 0),
            "target_pairs": target_pairs if bool(bulk_salt.get("enabled", False)) else 0,
        },
        "molecular_counterions": {
            "species": molecular_counterion or None,
            "count": molecular_counterion_count,
        },
        "neutralization": {
            "cation_added": int(bulk_plan.get("neutralization_cations_to_add", 0) or 0),
            "anion_added": int(bulk_plan.get("neutralization_anions_to_add", 0) or 0),
        },
    }
    if has_multicomponent_solution_schema(config):
        summary["ion_categories"] = {
            "bulk_salt": {"formula_units": composition_evidence.get("bulk_formula_units", {})},
            "neutralization": composition_evidence.get("neutralization_ledger", {}),
            "molecular_components": composition_evidence.get("molecular_components", []),
            "monatomic_components": composition_evidence.get("monatomic_components", []),
        }
    final_charge = summary.get("final_net_charge_e")
    if bulk_salt["neutralize"] and final_charge is not None and abs(float(final_charge)) > 0.05:
        raise ValidationError(
            f"Ion placement did not neutralize the system; final net charge is {float(final_charge):.4f} e"
        )
    if solution_topology and solution_topology.get("kind") == "organic-solvent":
        final_counts = gro_residue_counts(ionized)
        final_water_count = sum(final_counts.get(name, 0) for name in WATERS)
        final_cosolvent_count = final_counts.get(str(solution_topology["residue_name"]).upper(), 0)
        achieved_final = achieved_cosolvent_composition(
            final_water_count,
            final_cosolvent_count,
            float(solution["molar_mass_g_mol"]),
            float(solution["density_g_ml"]),
        )
        summary["organic_cosolvent"] = {
            **solution_topology,
            "water_molecules": final_water_count,
            "cosolvent_molecules": final_cosolvent_count,
            "achieved_final": achieved_final,
            "accuracy_final": assess_composition_accuracy(
                float(solution["amount"]),
                str(solution["unit"]),
                achieved_final,
            ),
            "composition_file": str(composition_path),
        }
    elif solution_topology and solution_topology.get("kind") == "molecular-ion":
        final_counts = gro_residue_counts(ionized)
        residue_name = str(solution_topology["residue_name"]).upper()
        inserted_count = final_counts.get(residue_name, 0)
        volume_nm3 = float(summary.get("volume_nm3") or 0.0)
        achieved_mM = (
            inserted_count / (0.602214076 * volume_nm3) * 1000.0
            if inserted_count and volume_nm3 > 0 else 0.0
        )
        summary["molecular_ion"] = {
            **solution_topology,
            "molecule_count": inserted_count,
            "requested_mM": float(solution["amount"]),
            "achieved_mM": achieved_mM,
            "counterion": str(solution["counterion"]),
            "counterions_per_molecule": counterions_per_molecule(solution),
            "composition_file": str(composition_path),
        }
    if phosphate_topologies:
        final_counts = gro_residue_counts(ionized)
        by_formula = {str(item["formula"]): item for item in phosphate_topologies}
        kh2po4 = final_counts.get(str(by_formula["KH2PO4"]["residue_name"]).upper(), 0)
        k2hpo4 = final_counts.get(str(by_formula["K2HPO4"]["residue_name"]).upper(), 0)
        volume_nm3 = float(summary.get("volume_nm3") or 0.0)
        total = kh2po4 + k2hpo4
        achieved_mM = (
            total / (0.602214076 * volume_nm3) * 1000.0
            if total and volume_nm3 > 0 else 0.0
        )
        summary["phosphate_buffer"] = {
            "requested": phosphate_buffer_definition(config),
            "KH2PO4_count": kh2po4,
            "K2HPO4_count": k2hpo4,
            "total_phosphate_count": total,
            "stoichiometric_K_count": kh2po4 + 2 * k2hpo4,
            "achieved_total_mM": achieved_mM,
            "composition_file": str(composition_path),
        }
    if explicit_buffer_topologies:
        final_counts = gro_residue_counts(ionized)
        definition = explicit_buffer_definition(config)
        rows: list[dict[str, Any]] = []
        total = 0
        total_charge = 0
        for item in explicit_buffer_topologies:
            count = final_counts.get(str(item["residue_name"]).upper(), 0)
            charge = int(round(float(item.get("net_charge", 0))))
            total += count
            total_charge += count * charge
            rows.append({
                "form_id": item.get("form_id"), "label": item.get("label"),
                "residue_name": item.get("residue_name"), "formal_charge": charge,
                "count": count,
            })
        volume_nm3 = float(summary.get("volume_nm3") or 0.0)
        summary["explicit_buffer"] = {
            "requested": definition,
            "forms": rows,
            "total_buffer_count": total,
            "buffer_charge_before_counterions_e": total_charge,
            "stoichiometric_counterion": (
                definition["counter_cation"] if total_charge < 0
                else definition["counter_anion"] if total_charge > 0 else None
            ),
            "stoichiometric_counterion_count": abs(total_charge),
            "achieved_total_mM": (
                total / (0.602214076 * volume_nm3) * 1000.0
                if total and volume_nm3 > 0 else 0.0
            ),
            "composition_file": str(composition_path),
        }
    final_residue_counts = gro_residue_counts(ionized)
    reports_dir = project_root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    composition_json = reports_dir / "system_composition.json"
    composition_csv = reports_dir / "system_composition.csv"
    composition_record = {
        "scientific_identity": summary["scientific_identity"],
        "artifact_scientific_identity": summary["artifact_scientific_identity"],
        "coordinates": str(ionized),
        "topology": str(topol),
        "total_atoms": summary.get("total_atoms"),
        "volume_nm3": summary.get("volume_nm3"),
        "box_type": summary.get("box_type"),
        "box_selection_mode": summary.get("box_selection_mode"),
        "box_distance_nm": summary.get("box_distance_nm"),
        "box_vectors_nm": summary.get("box_vectors_nm"),
        "final_net_charge_e": summary.get("final_net_charge_e"),
        "requested_bulk_salt": bulk_salt,
        "requested_additional_solution": solution,
        "requested_phosphate_buffer": phosphate_buffer_definition(config),
        "requested_explicit_buffer": explicit_buffer_definition(config),
        "ion_categories": summary["ion_categories"],
        "residue_counts": final_residue_counts,
    }
    if has_multicomponent_solution_schema(config):
        composition_record["solution_recipe"] = summary["solution_recipe"]
        composition_record["solution_execution_plan"] = composition_evidence
    _atomic_json(composition_json, composition_record)
    with composition_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["residue_name", "molecule_count", "classification"])
        solution_residue = (
            str(solution_topology.get("residue_name") or "").upper()
            if solution_topology else ""
        )
        additional_residues = {
            solution_residue,
            *(str(item.get("residue_name") or "").upper() for item in phosphate_topologies),
            *(str(item.get("residue_name") or "").upper() for item in explicit_buffer_topologies),
        } - {""}
        if has_multicomponent_solution_schema(config):
            additional_residues.update(
                str(record["residue_name"]).upper()
                for record in topology_metadata.get("solution_topologies", [])
            )
        for residue_name, count in sorted(final_residue_counts.items()):
            classification = (
                "water" if residue_name in WATERS else
                "ion" if residue_name in IONS else
                "additional-solution-component" if residue_name in additional_residues else
                "solute"
            )
            writer.writerow([residue_name, count, classification])
    summary["system_composition_json"] = str(composition_json)
    summary["system_composition_csv"] = str(composition_csv)
    return {
        "coordinates": str(ionized),
        "topology": str(topol),
        "index": str(index),
        "groups": group_numbers,
        "summary": summary,
    }


def build_system(
    project_root: Path, config: Mapping[str, Any], runner: CommandRunner, gmx: str,
    checkpoints: CheckpointStore, *, capabilities: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Journal the complete system build, including its metadata commit."""
    metadata_path = project_root / "02_topology" / "topology_components.json"
    if metadata_path.is_file():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        recorded = metadata.get("scientific_identity")
        if recorded is not None and compare_scientific_identities(
            topology_scientific_identity(config), recorded,
        ) != IDENTITY_MATCH:
            raise ValidationError("TOPOLOGY_SCIENTIFIC_IDENTITY_MISMATCH: rebuild topology before system")
    outputs = [project_root / "05_ions" / "ionized.gro",
               project_root / "reports" / "system_composition.json"]
    journal = TransactionJournal(project_root)
    with journal.run("system", outputs=outputs,
                     scientific_identity=system_scientific_identity(config)):
        result = _build_system_impl(project_root, config, runner, gmx, checkpoints,
                                    capabilities=capabilities)
        journal.mark_outputs_ready(outputs)
        journal.commit(outputs=outputs)
        return result


def _build_system_impl(
    project_root: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    checkpoints: CheckpointStore,
    *,
    capabilities: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a water/mixed-solvent box and add neutralizing/salt ions."""
    topol = project_root / "02_topology" / "topol.top"
    complex_gro = project_root / "02_topology" / "complex.gro"
    water_box = water_coordinate_box(config)
    box_dir, solvation_dir, ion_dir = (
        project_root / "03_box", project_root / "04_solvation", project_root / "05_ions"
    )
    for directory in (box_dir, solvation_dir, ion_dir):
        directory.mkdir(parents=True, exist_ok=True)
    if has_multicomponent_solution_schema(config):
        return _build_multi_component_system(
            project_root, config, runner, gmx, checkpoints,
            capabilities=capabilities,
        )
    solution = solution_definition(config)
    bulk_salt = salt_definition(config)
    solution_topology = _load_solution_topology(project_root, solution)
    phosphate_topologies = _load_phosphate_topologies(project_root, config)
    explicit_buffer_topologies = _load_explicit_buffer_topologies(project_root, config)
    if phosphate_topologies and explicit_buffer_topologies:
        raise ValidationError("A project cannot enable both phosphate-specific and generic buffer builders")
    active_buffer_topologies = phosphate_topologies or explicit_buffer_topologies
    if active_buffer_topologies and solution_topology is not None:
        raise ValidationError(
            "An explicit buffer cannot currently be packed together with an additional "
            "molecular ion or organic co-solvent; use a manually preassembled system"
        )
    molecular_solution = bool(
        solution_topology and solution_topology.get("kind") == "molecular-ion"
    )
    composition_path = solvation_dir / (
        "phosphate_buffer_composition.json" if phosphate_topologies
        else "explicit_buffer_composition.json" if explicit_buffer_topologies
        else "molecular_ion_composition.json" if molecular_solution
        else "organic_cosolvent_composition.json"
    )
    expected_ion_input = solvation_dir / (
        "phosphate_buffer_solution.gro" if phosphate_topologies
        else "explicit_buffer_solution.gro" if explicit_buffer_topologies
        else "molecular_ion_solution.gro" if molecular_solution
        else "mixed_solvent.gro" if solution_topology
        else "solvated.gro"
    )
    ions_tpr = ion_dir / "ions.tpr"
    ionized = ion_dir / "ionized.gro"
    preion_topology = topol.parent / "topol_preion.top"
    postion_topology = topol.parent / "topol_postion.top"
    ion_config_signature_path = ion_dir / "ion_config_signature.json"
    ion_config_signature = fingerprint({
        "bulk_salt": bulk_salt,
        "solution": {
            key: solution.get(key)
            for key in (
                "category", "component", "amount", "unit", "incorporation",
                "molecular_ion_charge", "counterion", "counterion_charge",
            )
        },
    })
    old_ion_outputs = [ionized, ions_tpr, postion_topology]
    if any(path.is_file() and path.stat().st_size > 0 for path in old_ion_outputs):
        previous_signature = None
        if ion_config_signature_path.is_file():
            try:
                previous_signature = json.loads(
                    ion_config_signature_path.read_text(encoding="utf-8")
                ).get("signature")
            except (OSError, json.JSONDecodeError, AttributeError):
                previous_signature = None
        legacy_plan_matches = None
        legacy_plan_path = ion_dir / "bulk_ion_plan.json"
        if legacy_plan_path.is_file():
            try:
                legacy_plan = json.loads(legacy_plan_path.read_text(encoding="utf-8"))
                legacy_plan_matches = (
                    math.isclose(
                        float(legacy_plan.get("target_mM", -1)),
                        float(bulk_salt.get("amount_mM", 0) or 0),
                        rel_tol=0.0,
                        abs_tol=1e-9,
                    )
                    and bool(legacy_plan.get("neutralize", True))
                    == bool(bulk_salt.get("neutralize", True))
                )
            except (OSError, json.JSONDecodeError, AttributeError, TypeError, ValueError):
                legacy_plan_matches = False
        incompatible = (
            previous_signature is not None and previous_signature != ion_config_signature
        ) or (
            previous_signature is None
            and (
                legacy_plan_matches is False
                or (legacy_plan_matches is None and not bool(bulk_salt.get("enabled", False)))
            )
        )
        if incompatible:
            raise ValidationError(
                "Existing ion-stage outputs were created with a different or unverifiable salt configuration; "
                "delete/rebuild 05_ions or choose a new output directory."
            )
    ion_config_signature_path.write_text(
        json.dumps({"schema_version": 1, "signature": ion_config_signature, "bulk_salt": bulk_salt}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    legacy_root_topology = topol.read_bytes() if topol.is_file() else None
    # Keep the historical checkpoint input list stable; the normalized salt
    # signature is validated separately before an existing ion stage can be
    # adopted, so older projects remain resumable when their chemistry is
    # unchanged.
    ion_checkpoint_inputs = [preion_topology, expected_ion_input]
    ion_checkpoint_outputs = [ionized, ions_tpr, postion_topology]
    ions_complete = checkpoints.is_complete(
        "ions", ion_checkpoint_outputs, inputs=ion_checkpoint_inputs,
    )
    if ions_complete:
        # Never rebuild solvation against a topology that genion has already
        # mutated.  Restore the exact post-ion snapshot and finalize read-only.
        shutil.copy2(postion_topology, topol)
        return _finalize_system_result(
            project_root, config, topol, ionized, solution_topology, composition_path,
            phosphate_topologies, explicit_buffer_topologies,
        )

    # Keep an immutable topology from before any solvate/genion mutation.  It
    # makes retries deterministic even if an upstream solvent file disappears.
    base_topology = topol.parent / "topol_before_solvation.top"
    topology_metadata = topol.parent / "topology_components.json"
    base_inputs = [complex_gro] + ([topology_metadata] if topology_metadata.is_file() else [])
    if not checkpoints.is_complete("topology_before_solvation", [base_topology], inputs=base_inputs):
        if checkpoints.is_complete("preion_topology", [preion_topology]):
            # Migrate a pre-0.5.2 interrupted/completed project by deriving a
            # clean base from its config-matching pre-ion snapshot.
            shutil.copy2(preion_topology, base_topology)
            remove_topology_molecule_rows(base_topology, {"SOL", *IONS})
            if solution_topology:
                set_topology_molecule_count(
                    base_topology, str(solution_topology["molecule_name"]), 0,
                )
            for item in phosphate_topologies:
                set_topology_molecule_count(
                    base_topology, str(item["molecule_name"]), 0,
                )
            for item in explicit_buffer_topologies:
                set_topology_molecule_count(
                    base_topology, str(item["molecule_name"]), 0,
                )
        elif legacy_root_topology is not None and _checkpoint_has_staged_topology_validation(
            checkpoints, topol,
        ):
            # v0.5.71-v0.5.76 could adopt a scientifically equivalent
            # post-ion root topology but discarded the staged pre-solvation
            # copy. Reconstruct only reviewed dynamic rows from the validated
            # topology; static molecule/include/parameter statements stay byte-for-byte.
            with TemporaryDirectory(prefix="base_topology_recovery_", dir=topol.parent) as temporary:
                candidate = Path(temporary) / "topol_before_solvation.top"
                candidate.write_bytes(legacy_root_topology)
                _synchronize_dynamic_topology_rows(
                    candidate,
                    complex_gro,
                    solution_topology=solution_topology,
                    additional_topologies=tuple(active_buffer_topologies),
                    zero_auxiliary=True,
                )
                _atomic_copy(candidate, base_topology)
            RecoveryReport(project_root).record(
                "topology_before_solvation",
                "recovered",
                "derived from the staged-validated root topology and current solute coordinates",
                files=[base_topology],
            )
        else:
            suspicious_stage = any(
                checkpoints.marker(name).is_file()
                for name in (
                    "solvate", "organic_cosolvent", "molecular_ion_solution",
                    "phosphate_buffer_solution", "explicit_buffer_solution",
                    "preion_topology", "ions",
                )
            )
            generated_rows = re.search(
                r"(?m)^\s*(?:SOL|NA|CL|K)\s+\d+\s*(?:;.*)?$",
                topol.read_text(encoding="utf-8", errors="replace"),
            )
            if suspicious_stage or ionized.is_file() or generated_rows:
                raise ValidationError(
                    "Cannot safely reconstruct the topology before solvation. Restore "
                    "02_topology/topol_preion.top or start a new project directory."
                )
            shutil.copy2(topol, base_topology)
        checkpoints.complete(
            "topology_before_solvation", [base_topology], inputs=base_inputs,
        )
    shutil.copy2(base_topology, topol)

    mdp_files = write_mdp_set(
        config, project_root / "config" / "mdp", capabilities,
    )
    boxed = box_dir / "boxed.gro"
    if not checkpoints.is_complete("box", [boxed], inputs=[complex_gro]):
        box_cfg = config.get("box", {})
        runner.run([
            gmx, "editconf", "-f", str(complex_gro), "-o", str(boxed), "-c",
            "-d", str(box_cfg.get("distance_nm")), "-bt", str(box_cfg.get("type")),
        ], cwd=box_dir, required_inputs=[complex_gro], expected_outputs=[boxed])
        checkpoints.complete("box", [boxed], inputs=[complex_gro])
    ion_input: Path
    if phosphate_topologies:
        definition = phosphate_buffer_definition(config)
        _boxed_atoms, boxed_values = parse_gro(boxed)
        count_plan = phosphate_buffer_counts(
            box_volume_nm3(boxed_values),
            float(definition["total_mM"]),
            float(definition["k2hpo4_fraction"]),
        )
        by_formula = {str(item["formula"]): item for item in phosphate_topologies}
        acid_output = solvation_dir / "solute_with_kh2po4.gro"
        both_output = solvation_dir / "solute_with_phosphate.gro"
        buffered = solvation_dir / "phosphate_buffer_solution.gro"
        phosphate_inputs = [boxed]
        for item in phosphate_topologies:
            phosphate_inputs.extend([
                project_root / "02_topology" / str(item["gro"]),
                project_root / "02_topology" / str(item["itp"]),
            ])
        if not checkpoints.is_complete(
            "phosphate_buffer_solution",
            [acid_output, both_output, buffered, composition_path],
            inputs=phosphate_inputs,
        ):
            current = boxed
            for formula, output in (("KH2PO4", acid_output), ("K2HPO4", both_output)):
                item = by_formula[formula]
                count = int(count_plan[formula])
                molecule_gro = project_root / "02_topology" / str(item["gro"])
                if count:
                    runner.run([
                        gmx, "insert-molecules", "-f", str(current), "-ci", str(molecule_gro),
                        "-o", str(output), "-nmol", str(count), "-try", "100",
                    ], cwd=solvation_dir, required_inputs=[current, molecule_gro],
                        expected_outputs=[output])
                else:
                    shutil.copy2(current, output)
                found = gro_residue_counts(output).get(str(item["residue_name"]).upper(), 0)
                if found != count:
                    raise ValidationError(
                        f"GROMACS inserted {found} {formula} anions; {count} were requested"
                    )
                set_topology_molecule_count(topol, str(item["molecule_name"]), count)
                current = output
            runner.run([
                gmx, "solvate", "-cp", str(both_output), "-cs", water_box,
                "-o", str(buffered), "-p", str(topol),
            ], cwd=solvation_dir, required_inputs=[both_output, topol],
                expected_outputs=[buffered])
            final_counts = gro_residue_counts(buffered)
            water_count = sum(final_counts.get(name, 0) for name in WATERS)
            if water_count < int(count_plan["potassium_counterions"]) + 1:
                raise ValidationError(
                    "Phosphate-buffer solution does not contain enough water molecules for K+ placement"
                )
            set_topology_molecule_count(topol, "SOL", water_count)
            for formula in ("KH2PO4", "K2HPO4"):
                item = by_formula[formula]
                found = final_counts.get(str(item["residue_name"]).upper(), 0)
                if found != int(count_plan[formula]):
                    raise ValidationError(f"{formula} count changed while filling water")
                set_topology_molecule_count(topol, str(item["molecule_name"]), found)
            move_topology_molecule_after(
                topol, "SOL", str(by_formula["K2HPO4"]["molecule_name"]),
            )
            volume_nm3 = box_volume_nm3(parse_gro(buffered)[1])
            composition = {
                "requested": definition,
                "box_volume_nm3": volume_nm3,
                **count_plan,
            }
            composition_path.write_text(
                json.dumps(composition, indent=2, ensure_ascii=False), encoding="utf-8",
            )
            checkpoints.complete(
                "phosphate_buffer_solution",
                [acid_output, both_output, buffered, composition_path],
                inputs=phosphate_inputs,
            )
        final_counts = gro_residue_counts(buffered)
        set_topology_molecule_count(
            topol, "SOL", sum(final_counts.get(name, 0) for name in WATERS),
        )
        for formula in ("KH2PO4", "K2HPO4"):
            item = by_formula[formula]
            set_topology_molecule_count(
                topol, str(item["molecule_name"]),
                final_counts.get(str(item["residue_name"]).upper(), 0),
            )
        move_topology_molecule_after(
            topol, "SOL", str(by_formula["K2HPO4"]["molecule_name"]),
        )
        ion_input = buffered
    elif explicit_buffer_topologies:
        definition = explicit_buffer_definition(config)
        _boxed_atoms, boxed_values = parse_gro(boxed)
        count_plan = explicit_buffer_counts(box_volume_nm3(boxed_values), definition)
        planned_rows = {str(item["form_id"]): item for item in count_plan["forms"]}
        inserted_outputs = [
            solvation_dir / f"solute_with_buffer_form_{index}.gro"
            for index in range(1, len(explicit_buffer_topologies) + 1)
        ]
        buffered = solvation_dir / "explicit_buffer_solution.gro"
        buffer_inputs = [boxed]
        boxed_counts = gro_residue_counts(boxed)
        for item in explicit_buffer_topologies:
            if boxed_counts.get(str(item["residue_name"]).upper(), 0):
                raise ValidationError(
                    f"Explicit-buffer residue {item['residue_name']!r} already exists in the solute"
                )
            buffer_inputs.extend([
                project_root / "02_topology" / str(item["gro"]),
                project_root / "02_topology" / str(item["itp"]),
            ])
        checkpoint_outputs = [*inserted_outputs, buffered, composition_path]
        if not checkpoints.is_complete(
            "explicit_buffer_solution", checkpoint_outputs, inputs=buffer_inputs,
        ):
            current = boxed
            for item, output in zip(explicit_buffer_topologies, inserted_outputs):
                form_id = str(item["form_id"])
                count = int(planned_rows[form_id]["count"])
                molecule_gro = project_root / "02_topology" / str(item["gro"])
                if count:
                    runner.run([
                        gmx, "insert-molecules", "-f", str(current), "-ci", str(molecule_gro),
                        "-o", str(output), "-nmol", str(count), "-try", "100",
                    ], cwd=solvation_dir, required_inputs=[current, molecule_gro],
                        expected_outputs=[output])
                else:
                    shutil.copy2(current, output)
                found = gro_residue_counts(output).get(str(item["residue_name"]).upper(), 0)
                if found != count:
                    raise ValidationError(
                        f"GROMACS inserted {found} molecules of buffer form {form_id}; {count} requested"
                    )
                set_topology_molecule_count(topol, str(item["molecule_name"]), count)
                current = output
            runner.run([
                gmx, "solvate", "-cp", str(current), "-cs", water_box,
                "-o", str(buffered), "-p", str(topol),
            ], cwd=solvation_dir, required_inputs=[current, topol], expected_outputs=[buffered])
            final_counts = gro_residue_counts(buffered)
            water_count = sum(final_counts.get(name, 0) for name in WATERS)
            if water_count < int(count_plan["counterion_count"]) + 1:
                raise ValidationError(
                    "Explicit-buffer solution does not contain enough water for counterion placement"
                )
            set_topology_molecule_count(topol, "SOL", water_count)
            for item in explicit_buffer_topologies:
                form_id = str(item["form_id"])
                found = final_counts.get(str(item["residue_name"]).upper(), 0)
                if found != int(planned_rows[form_id]["count"]):
                    raise ValidationError(f"Buffer form {form_id} count changed while filling water")
                set_topology_molecule_count(topol, str(item["molecule_name"]), found)
            move_topology_molecule_after(
                topol, "SOL", str(explicit_buffer_topologies[-1]["molecule_name"]),
            )
            volume_nm3 = box_volume_nm3(parse_gro(buffered)[1])
            composition = {
                "requested": definition,
                "box_volume_nm3": volume_nm3,
                **count_plan,
            }
            composition_path.write_text(
                json.dumps(composition, indent=2, ensure_ascii=False), encoding="utf-8",
            )
            checkpoints.complete(
                "explicit_buffer_solution", checkpoint_outputs, inputs=buffer_inputs,
            )
        final_counts = gro_residue_counts(buffered)
        set_topology_molecule_count(
            topol, "SOL", sum(final_counts.get(name, 0) for name in WATERS),
        )
        for item in explicit_buffer_topologies:
            set_topology_molecule_count(
                topol, str(item["molecule_name"]),
                final_counts.get(str(item["residue_name"]).upper(), 0),
            )
        move_topology_molecule_after(
            topol, "SOL", str(explicit_buffer_topologies[-1]["molecule_name"]),
        )
        ion_input = buffered
    elif solution["category"] == "organic-solvent" and float(solution["amount"]) > 0:
        assert solution_topology is not None
        cosolvent_gro = project_root / "02_topology" / str(solution_topology.get("gro") or "")
        cosolvent_itp = project_root / "02_topology" / str(solution_topology.get("itp") or "")
        cosolvent_residue_name = str(solution_topology.get("residue_name") or "").upper()
        boxed_counts = gro_residue_counts(boxed)
        if boxed_counts.get(cosolvent_residue_name, 0):
            raise ValidationError(
                f"Organic co-solvent residue name {cosolvent_residue_name!r} already exists in the solute; "
                "use an unambiguous reviewed residue name"
            )

        # Official GROMACS mixed-solvent guidance inserts the co-solvent first
        # and fills the remainder with water.  A no-topology pure-water pass is
        # used only to estimate the accessible solvent volume.
        water_reference = solvation_dir / "water_reference.gro"
        if not checkpoints.is_complete("organic_cosolvent_reference", [water_reference], inputs=[boxed]):
            runner.run([
                gmx, "solvate", "-cp", str(boxed), "-cs", water_box, "-o", str(water_reference),
            ], cwd=solvation_dir, required_inputs=[boxed], expected_outputs=[water_reference])
            checkpoints.complete("organic_cosolvent_reference", [water_reference], inputs=[boxed])
        reference_counts = gro_residue_counts(water_reference)
        initial_water_count = sum(reference_counts.get(name, 0) for name in WATERS)
        requested_count = estimate_cosolvent_count(
            initial_water_count,
            float(solution["amount"]),
            str(solution["unit"]),
            float(solution["molar_mass_g_mol"]),
            float(solution["density_g_ml"]),
        )
        cumulative_residual_charge = abs(
            float(solution_topology.get("net_charge", 0.0)) * requested_count
        )
        if cumulative_residual_charge > 0.05:
            raise ValidationError(
                "Organic co-solvent partial-charge residual accumulates above 0.05 e for the requested "
                f"copy count ({cumulative_residual_charge:.6f} e); correct the ITP charge normalization"
            )
        solute_with_cosolvent = solvation_dir / "solute_with_cosolvent.gro"
        mixed = solvation_dir / "mixed_solvent.gro"
        cosolvent_inputs = [boxed, water_reference, cosolvent_gro, cosolvent_itp]
        if not checkpoints.is_complete(
            "organic_cosolvent", [solute_with_cosolvent, mixed, composition_path], inputs=cosolvent_inputs,
        ):
            runner.run([
                gmx, "insert-molecules", "-f", str(boxed), "-ci", str(cosolvent_gro),
                "-o", str(solute_with_cosolvent), "-nmol", str(requested_count), "-try", "100",
            ], cwd=solvation_dir, required_inputs=[boxed, cosolvent_gro], expected_outputs=[solute_with_cosolvent])
            inserted_counts = gro_residue_counts(solute_with_cosolvent)
            inserted_count = inserted_counts.get(cosolvent_residue_name, 0)
            if inserted_count != requested_count:
                raise ValidationError(
                    f"GROMACS inserted {inserted_count} organic co-solvent molecules; "
                    f"{requested_count} were requested"
                )
            set_topology_molecule_count(
                topol, str(solution_topology["molecule_name"]), inserted_count,
            )
            runner.run([
                gmx, "solvate", "-cp", str(solute_with_cosolvent), "-cs", water_box,
                "-o", str(mixed), "-p", str(topol),
            ], cwd=solvation_dir, required_inputs=[solute_with_cosolvent, topol], expected_outputs=[mixed])
            final_counts = gro_residue_counts(mixed)
            final_cosolvent_count = final_counts.get(cosolvent_residue_name, 0)
            if final_cosolvent_count != requested_count:
                raise ValidationError(
                    f"Co-solvent count changed during water filling: expected {requested_count}, "
                    f"found {final_cosolvent_count}"
                )
            water_count = sum(final_counts.get(name, 0) for name in WATERS)
            if water_count < 1:
                raise ValidationError("Mixed-solvent construction left no water for ion replacement")
            set_topology_molecule_count(topol, "SOL", water_count)
            set_topology_molecule_count(
                topol, str(solution_topology["molecule_name"]), final_cosolvent_count,
            )
            move_topology_molecule_after(topol, "SOL", str(solution_topology["molecule_name"]))
            achieved_after_solvation = achieved_cosolvent_composition(
                water_count,
                final_cosolvent_count,
                float(solution["molar_mass_g_mol"]),
                float(solution["density_g_ml"]),
            )
            composition = {
                "requested": solution,
                "pure_water_reference_molecules": initial_water_count,
                "requested_cosolvent_molecules": requested_count,
                "water_molecules_after_filling": water_count,
                "inserted_cosolvent_molecules": final_cosolvent_count,
                "achieved_after_solvation": achieved_after_solvation,
                "accuracy_after_solvation": assess_composition_accuracy(
                    float(solution["amount"]),
                    str(solution["unit"]),
                    achieved_after_solvation,
                ),
            }
            composition_path.write_text(
                json.dumps(composition, indent=2, ensure_ascii=False), encoding="utf-8",
            )
            checkpoints.complete(
                "organic_cosolvent", [solute_with_cosolvent, mixed, composition_path], inputs=cosolvent_inputs,
            )
        ion_input = mixed
    elif is_reviewed_molecular_ion(solution):
        assert solution_topology is not None
        molecular_gro = project_root / "02_topology" / str(solution_topology.get("gro") or "")
        molecular_itp = project_root / "02_topology" / str(solution_topology.get("itp") or "")
        molecular_residue_name = str(solution_topology.get("residue_name") or "").upper()
        boxed_counts = gro_residue_counts(boxed)
        if boxed_counts.get(molecular_residue_name, 0):
            raise ValidationError(
                f"Molecular-ion residue name {molecular_residue_name!r} already exists in the solute; "
                "use an unambiguous reviewed residue name"
            )
        _boxed_atoms, boxed_values = parse_gro(boxed)
        requested_count = estimate_molecular_ion_count(
            box_volume_nm3(boxed_values), float(solution["amount"]),
        )
        solute_with_molecular_ion = solvation_dir / "solute_with_molecular_ion.gro"
        molecular_solution_gro = solvation_dir / "molecular_ion_solution.gro"
        molecular_inputs = [boxed, molecular_gro, molecular_itp]
        if not checkpoints.is_complete(
            "molecular_ion_solution",
            [solute_with_molecular_ion, molecular_solution_gro, composition_path],
            inputs=molecular_inputs,
        ):
            runner.run([
                gmx, "insert-molecules", "-f", str(boxed), "-ci", str(molecular_gro),
                "-o", str(solute_with_molecular_ion), "-nmol", str(requested_count),
                "-try", "100",
            ], cwd=solvation_dir, required_inputs=[boxed, molecular_gro],
                expected_outputs=[solute_with_molecular_ion])
            inserted_counts = gro_residue_counts(solute_with_molecular_ion)
            inserted_count = inserted_counts.get(molecular_residue_name, 0)
            if inserted_count != requested_count:
                raise ValidationError(
                    f"GROMACS inserted {inserted_count} molecular ions; {requested_count} were requested"
                )
            set_topology_molecule_count(
                topol, str(solution_topology["molecule_name"]), inserted_count,
            )
            runner.run([
                gmx, "solvate", "-cp", str(solute_with_molecular_ion), "-cs", water_box,
                "-o", str(molecular_solution_gro), "-p", str(topol),
            ], cwd=solvation_dir, required_inputs=[solute_with_molecular_ion, topol],
                expected_outputs=[molecular_solution_gro])
            final_counts = gro_residue_counts(molecular_solution_gro)
            final_molecular_count = final_counts.get(molecular_residue_name, 0)
            if final_molecular_count != requested_count:
                raise ValidationError(
                    f"Molecular-ion count changed during water filling: expected {requested_count}, "
                    f"found {final_molecular_count}"
                )
            water_count = sum(final_counts.get(name, 0) for name in WATERS)
            if water_count < 1:
                raise ValidationError("Molecular-ion solution construction left no water for counterion replacement")
            set_topology_molecule_count(topol, "SOL", water_count)
            set_topology_molecule_count(
                topol, str(solution_topology["molecule_name"]), final_molecular_count,
            )
            move_topology_molecule_after(
                topol, "SOL", str(solution_topology["molecule_name"]),
            )
            volume_nm3 = box_volume_nm3(parse_gro(molecular_solution_gro)[1])
            achieved_mM = final_molecular_count / (0.602214076 * volume_nm3) * 1000.0
            composition = {
                "requested": solution,
                "box_volume_nm3": volume_nm3,
                "requested_molecular_ions": requested_count,
                "inserted_molecular_ions": final_molecular_count,
                "counterion": str(solution["counterion"]),
                "counterions_per_molecule": counterions_per_molecule(solution),
                "requested_counterions": final_molecular_count * counterions_per_molecule(solution),
                "achieved_mM": achieved_mM,
            }
            composition_path.write_text(
                json.dumps(composition, indent=2, ensure_ascii=False), encoding="utf-8",
            )
            checkpoints.complete(
                "molecular_ion_solution",
                [solute_with_molecular_ion, molecular_solution_gro, composition_path],
                inputs=molecular_inputs,
            )
        ion_input = molecular_solution_gro
    else:
        solvated = solvation_dir / "solvated.gro"
        if not checkpoints.is_complete(
            "solvate", [solvated], inputs=[boxed, base_topology],
        ):
            runner.run([
                gmx, "solvate", "-cp", str(boxed), "-cs", water_box,
                "-o", str(solvated), "-p", str(topol),
            ], cwd=solvation_dir, required_inputs=[boxed, topol], expected_outputs=[solvated])
            checkpoints.complete(
                "solvate", [solvated], inputs=[boxed, base_topology],
            )
        ion_input = solvated

    legacy_postion_bytes = (
        postion_topology.read_bytes()
        if postion_topology.is_file() and postion_topology.stat().st_size > 0
        else legacy_root_topology
    )
    if (
        (not preion_topology.is_file() or not postion_topology.is_file())
        and legacy_postion_bytes is not None
        and ionized.is_file() and ionized.stat().st_size > 0
        and ions_tpr.is_file() and ions_tpr.stat().st_size > 0
    ):
        try:
            with TemporaryDirectory(prefix="ion_snapshot_recovery_", dir=topol.parent) as temporary:
                temporary_root = Path(temporary)
                postion_candidate = temporary_root / "topol_postion.top"
                preion_candidate = temporary_root / "topol_preion.top"
                postion_candidate.write_bytes(
                    postion_topology.read_bytes()
                    if postion_topology.is_file() else legacy_postion_bytes
                )
                preion_candidate.write_bytes(
                    preion_topology.read_bytes()
                    if preion_topology.is_file() else legacy_postion_bytes
                )
                original_preion_counts = dict(
                    parse_topology_molecule_sequence(preion_candidate)
                )
                preion_dynamic_counts = _synchronize_dynamic_topology_rows(
                    preion_candidate,
                    ion_input,
                    solution_topology=solution_topology,
                    additional_topologies=tuple(active_buffer_topologies),
                )
                if preion_topology.is_file():
                    synchronized_preion_counts = dict(
                        parse_topology_molecule_sequence(preion_candidate)
                    )
                    scientific_changes = {
                        name: {
                            "existing": original_preion_counts.get(name, 0),
                            "expected": synchronized_preion_counts.get(name, 0),
                        }
                        for name in set(original_preion_counts) | set(synchronized_preion_counts)
                        if original_preion_counts.get(name, 0)
                        != synchronized_preion_counts.get(name, 0)
                    }
                    if scientific_changes:
                        raise ValidationError(
                            "Existing topol_preion.top does not match the pre-ion coordinates: "
                            + json.dumps(scientific_changes, ensure_ascii=False)
                        )
                _validate_existing_ion_stage(
                    ion_input,
                    ionized,
                    postion_candidate,
                    solution_topology=solution_topology,
                    additional_topologies=tuple(active_buffer_topologies),
                )
                if not preion_topology.is_file():
                    _atomic_copy(preion_candidate, preion_topology)
                if not postion_topology.is_file():
                    _atomic_copy(postion_candidate, postion_topology)
        except (OSError, ValueError, ValidationError) as exc:
            RecoveryReport(project_root).record(
                "ion_snapshots",
                "blocked",
                f"legacy ion snapshot reconstruction failed: {exc}",
                files=[ion_input, ionized, ions_tpr, topol],
            )
            raise ValidationError(
                "Existing ionized outputs could not be validated while reconstructing "
                "topol_preion.top/topol_postion.top; all old files were preserved. "
                f"Reason: {exc}"
            ) from exc
        checkpoints.adopt_existing(
            "preion_topology",
            [preion_topology],
            inputs=[ion_input],
            validated_by="dynamic molecule counts reconstructed from pre-ion coordinates",
            evidence={"dynamic_counts": preion_dynamic_counts},
        )
        RecoveryReport(project_root).record(
            "ion_snapshots",
            "recovered",
            "reconstructed missing pre/post-ion topology snapshot(s) and validated ionized coordinates",
            files=[preion_topology, postion_topology, ionized, ions_tpr],
        )
    ion_checkpoint_inputs = [preion_topology, ion_input]
    ions_complete = checkpoints.is_complete(
        "ions", ion_checkpoint_outputs, inputs=ion_checkpoint_inputs,
    )
    if (
        not ions_complete
        and preion_topology.is_file()
        and all(path.is_file() and path.stat().st_size > 0 for path in ion_checkpoint_outputs)
    ):
        try:
            evidence = _validate_existing_ion_stage(
                ion_input, ionized, postion_topology,
                solution_topology=solution_topology,
                additional_topologies=tuple(phosphate_topologies or explicit_buffer_topologies),
            )
        except (OSError, ValueError, ValidationError) as exc:
            RecoveryReport(project_root).record(
                "ions", "blocked", f"existing ion stage validation failed: {exc}",
                files=[*ion_checkpoint_inputs, *ion_checkpoint_outputs],
            )
            raise ValidationError(
                "Existing complete ion-stage outputs failed scientific validation; "
                "refusing to rerun solvate/genion or overwrite old files. "
                f"Reason: {exc}"
            ) from exc
        else:
            checkpoints.adopt_existing(
                "ions", ion_checkpoint_outputs, inputs=ion_checkpoint_inputs,
                validated_by="GRO solute/box preservation plus post-ion topology molecule counts",
                evidence=evidence,
            )
            RecoveryReport(project_root).record(
                "ions", "recovered", "existing ionized system and post-ion topology agree",
                files=[*ion_checkpoint_inputs, *ion_checkpoint_outputs],
            )
            ions_complete = True
    if ions_complete:
        shutil.copy2(postion_topology, topol)
    salt = AUTOMATIC_SALTS.get(str(bulk_salt["component"]))
    cation = str(salt["cation"]) if salt else "NA"
    anion = str(salt["anion"]) if salt else "CL"
    molecular_counterion = (
        str(solution.get("counterion") or "").upper()
        if is_reviewed_molecular_ion(solution) else ""
    )
    phosphate_potassium = 0
    if phosphate_topologies:
        phosphate_by_formula = {
            str(item["formula"]): item for item in phosphate_topologies
        }
        phosphate_counts = gro_residue_counts(ion_input)
        phosphate_potassium = (
            phosphate_counts.get(
                str(phosphate_by_formula["KH2PO4"]["residue_name"]).upper(), 0,
            )
            + 2 * phosphate_counts.get(
                str(phosphate_by_formula["K2HPO4"]["residue_name"]).upper(), 0,
            )
        )
    explicit_buffer_counterion = ""
    explicit_buffer_counterion_count = 0
    if explicit_buffer_topologies:
        explicit_counts = gro_residue_counts(ion_input)
        buffer_charge = sum(
            explicit_counts.get(str(item["residue_name"]).upper(), 0)
            * int(round(float(item.get("net_charge", 0))))
            for item in explicit_buffer_topologies
        )
        definition = explicit_buffer_definition(config)
        explicit_buffer_counterion = (
            str(definition["counter_cation"]) if buffer_charge < 0
            else str(definition["counter_anion"]) if buffer_charge > 0 else ""
        )
        explicit_buffer_counterion_count = abs(buffer_charge)
    if not ions_complete:
        # genion mutates topol.top.  Keep a pre-ion snapshot beside the local
        # includes so an interrupted genion can be retried without duplicate
        # ion rows or a water-count mismatch.  If ions are already checkpointed
        # we intentionally do not touch the post-ion topology.
        preion_inputs = [ion_input]
        if checkpoints.is_complete(
            "preion_topology", [preion_topology], inputs=preion_inputs,
        ):
            shutil.copy2(preion_topology, topol)
        else:
            preion_counts = gro_residue_counts(ion_input)
            set_topology_molecule_count(
                topol, "SOL", sum(preion_counts.get(name, 0) for name in WATERS),
            )
            remove_topology_molecule_rows(
                topol,
                {
                    name for name in (
                        cation, anion, molecular_counterion,
                        "K" if phosphate_topologies else "",
                        explicit_buffer_counterion,
                    ) if name
                },
            )
            if solution_topology:
                set_topology_molecule_count(
                    topol,
                    str(solution_topology["molecule_name"]),
                    preion_counts.get(str(solution_topology["residue_name"]).upper(), 0),
                )
                move_topology_molecule_after(
                    topol, "SOL", str(solution_topology["molecule_name"]),
                )
            if phosphate_topologies:
                for item in phosphate_topologies:
                    set_topology_molecule_count(
                        topol,
                        str(item["molecule_name"]),
                        preion_counts.get(str(item["residue_name"]).upper(), 0),
                    )
                move_topology_molecule_after(
                    topol, "SOL", str(phosphate_topologies[-1]["molecule_name"]),
                )
            if explicit_buffer_topologies:
                for item in explicit_buffer_topologies:
                    set_topology_molecule_count(
                        topol,
                        str(item["molecule_name"]),
                        preion_counts.get(str(item["residue_name"]).upper(), 0),
                    )
                move_topology_molecule_after(
                    topol, "SOL", str(explicit_buffer_topologies[-1]["molecule_name"]),
                )
            shutil.copy2(topol, preion_topology)
            checkpoints.complete(
                "preion_topology", [preion_topology], inputs=preion_inputs,
            )
        runner.run([
            gmx, "grompp", "-f", str(mdp_files["ions"]), "-c", str(ion_input),
            "-p", str(topol), "-o", str(ions_tpr), "-maxwarn", "0",
        ], cwd=ion_dir, required_inputs=[mdp_files["ions"], ion_input, topol], expected_outputs=[ions_tpr])
        if phosphate_topologies:
            if phosphate_potassium < 1:
                raise ValidationError("No phosphate-buffer potassium counterions were planned")
            potassiumized = ion_dir / "phosphate_counterionized.gro"
            runner.run([
                gmx, "genion", "-s", str(ions_tpr), "-o", str(potassiumized),
                "-p", str(topol), "-pname", "K", "-pq", "1",
                "-nname", "CL", "-nq", "-1", "-np", str(phosphate_potassium),
            ], cwd=ion_dir, stdin="SOL\n", required_inputs=[ions_tpr, topol],
                expected_outputs=[potassiumized])
            neutralize_tpr = ion_dir / "neutralize.tpr"
            runner.run([
                gmx, "grompp", "-f", str(mdp_files["ions"]), "-c", str(potassiumized),
                "-p", str(topol), "-o", str(neutralize_tpr), "-maxwarn", "0",
            ], cwd=ion_dir, required_inputs=[mdp_files["ions"], potassiumized, topol],
                expected_outputs=[neutralize_tpr])
            _run_planned_bulk_genion(
                project_root, config, potassiumized, neutralize_tpr, ionized,
                topol, solution_topology, runner, gmx, cation, anion,
                phosphate_topologies,
                {"K": phosphate_potassium},
            )
        elif explicit_buffer_topologies:
            if explicit_buffer_counterion_count:
                counterionized = ion_dir / "explicit_buffer_counterionized.gro"
                counterion_charge = ION_FORMAL_CHARGES.get(explicit_buffer_counterion)
                if counterion_charge not in {-1, 1}:
                    raise ValidationError("Explicit-buffer counterion must be monovalent")
                counter_command = [
                    gmx, "genion", "-s", str(ions_tpr), "-o", str(counterionized),
                    "-p", str(topol), "-pname",
                    explicit_buffer_counterion if counterion_charge > 0 else "NA",
                    "-pq", "1", "-nname",
                    explicit_buffer_counterion if counterion_charge < 0 else "CL",
                    "-nq", "-1",
                ]
                counter_command.extend(
                    ["-np", str(explicit_buffer_counterion_count)]
                    if counterion_charge > 0
                    else ["-nn", str(explicit_buffer_counterion_count)]
                )
                runner.run(
                    counter_command, cwd=ion_dir, stdin="SOL\n",
                    required_inputs=[ions_tpr, topol], expected_outputs=[counterionized],
                )
                neutralize_tpr = ion_dir / "neutralize.tpr"
                runner.run([
                    gmx, "grompp", "-f", str(mdp_files["ions"]), "-c", str(counterionized),
                    "-p", str(topol), "-o", str(neutralize_tpr), "-maxwarn", "0",
                ], cwd=ion_dir, required_inputs=[mdp_files["ions"], counterionized, topol],
                    expected_outputs=[neutralize_tpr])
                _run_planned_bulk_genion(
                    project_root, config, counterionized, neutralize_tpr, ionized,
                    topol, solution_topology, runner, gmx, cation, anion,
                    explicit_buffer_topologies,
                    {explicit_buffer_counterion: explicit_buffer_counterion_count},
                )
            else:
                _run_planned_bulk_genion(
                    project_root, config, ion_input, ions_tpr, ionized,
                    topol, solution_topology, runner, gmx, cation, anion,
                    explicit_buffer_topologies,
                )
        elif is_reviewed_molecular_ion(solution):
            molecular_residue = str(solution_topology["residue_name"]).upper() if solution_topology else ""
            molecular_count = gro_residue_counts(ion_input).get(molecular_residue, 0)
            if molecular_count < 1:
                raise ValidationError("No inserted molecular ions were found before counterion placement")
            counterion_count = molecular_count * counterions_per_molecule(solution)
            counterion_charge = int(solution["counterion_charge"])
            counterionized = ion_dir / "counterionized.gro"
            counter_command = [
                gmx, "genion", "-s", str(ions_tpr), "-o", str(counterionized),
                "-p", str(topol), "-pname", molecular_counterion if counterion_charge > 0 else "NA",
                "-pq", str(counterion_charge if counterion_charge > 0 else 1),
                "-nname", molecular_counterion if counterion_charge < 0 else "CL",
                "-nq", str(counterion_charge if counterion_charge < 0 else -1),
            ]
            counter_command.extend(
                ["-np", str(counterion_count)]
                if counterion_charge > 0 else ["-nn", str(counterion_count)]
            )
            runner.run(
                counter_command, cwd=ion_dir, stdin="SOL\n",
                required_inputs=[ions_tpr, topol], expected_outputs=[counterionized],
            )
            if bulk_salt["neutralize"] or float(bulk_salt["amount_mM"]) > 0:
                neutralize_tpr = ion_dir / "neutralize.tpr"
                runner.run([
                    gmx, "grompp", "-f", str(mdp_files["ions"]), "-c", str(counterionized),
                    "-p", str(topol), "-o", str(neutralize_tpr), "-maxwarn", "0",
                ], cwd=ion_dir, required_inputs=[mdp_files["ions"], counterionized, topol],
                    expected_outputs=[neutralize_tpr])
                _run_planned_bulk_genion(
                    project_root, config, counterionized, neutralize_tpr, ionized,
                    topol, solution_topology, runner, gmx, cation, anion,
                )
            else:
                shutil.copy2(counterionized, ionized)
        else:
            _run_planned_bulk_genion(
                project_root, config, ion_input, ions_tpr, ionized, topol,
                solution_topology, runner, gmx, cation, anion,
            )
        shutil.copy2(topol, postion_topology)
        checkpoints.complete(
            "ions", ion_checkpoint_outputs, inputs=ion_checkpoint_inputs,
        )
    return _finalize_system_result(
        project_root, config, topol, ionized, solution_topology, composition_path,
        phosphate_topologies, explicit_buffer_topologies,
    )
