"""Reviewed organic co-solvent import and composition calculations.

AutoGMX deliberately does not invent force-field parameters for a solvent.
For a non-zero organic-solvent composition the user must provide a compatible
single-molecule ITP/GRO pair.  The system builder inserts those molecules before
filling the remaining volume with water and reports the measured composition.
"""

from __future__ import annotations

import math
import re
import shutil
from pathlib import Path
from typing import Any, Mapping

from .components import IONS, WATERS
from .config import solution_definition
from .solution_schema import round_half_up
from .errors import ConfigurationError, ValidationError
from .ligand import (
    LigandFiles,
    copy_flattened_parameter_package,
    generate_gaff2_topology_from_smiles,
    parse_gro_atom_names,
    parse_gro_residue_instances,
    parse_itp_atoms,
    solvent_molecule_basename,
    validate_ligand_files,
)
from .runner import CommandRunner


WATER_MOLAR_MASS_G_MOL = 18.01528
WATER_DENSITY_G_ML = 0.997
COSOLVENT_CHARGE_TOLERANCE_E = 1e-4


def estimate_cosolvent_count(
    initial_water_count: int,
    amount_percent: float,
    unit: str,
    molar_mass_g_mol: float,
    density_g_ml: float,
) -> int:
    """Estimate molecules to insert into an initially water-filled volume.

    A pure-water reference count estimates the accessible solvent volume.  A
    co-solvent molecule displaces approximately its molar-volume equivalent of
    water.  Exact achieved composition is recalculated after GROMACS inserts the
    co-solvent and fills the remaining volume with water.
    """
    if initial_water_count < 1:
        raise ValidationError("Cannot add organic co-solvent because the solvated box contains no water")
    fraction = float(amount_percent) / 100.0
    if not 0 < fraction < 1:
        raise ValidationError("Organic co-solvent content must be greater than 0 and less than 100%")
    if molar_mass_g_mol <= 0 or density_g_ml <= 0:
        raise ValidationError("Organic co-solvent molar mass and density must be positive")

    water_molar_volume = WATER_MOLAR_MASS_G_MOL / WATER_DENSITY_G_ML
    solvent_molar_volume = molar_mass_g_mol / density_g_ml
    volume_ratio = solvent_molar_volume / water_molar_volume
    if unit == "% v/v":
        raw = fraction * initial_water_count / volume_ratio
    elif unit == "% w/w":
        raw = (
            fraction * initial_water_count * WATER_MOLAR_MASS_G_MOL
            / ((1.0 - fraction) * molar_mass_g_mol
               + fraction * volume_ratio * WATER_MOLAR_MASS_G_MOL)
        )
    elif unit == "mol%":
        raw = fraction * initial_water_count / (1.0 - fraction + fraction * volume_ratio)
    else:
        raise ValidationError(f"Unsupported organic co-solvent content unit: {unit}")
    # Shared ROUND_HALF_UP authority: legacy and planner routes must agree.
    count = round_half_up(raw)
    if count < 1:
        raise ValidationError(
            "Requested organic co-solvent content rounds to zero molecules for this box; "
            "increase the box or requested content"
        )
    return count


def achieved_cosolvent_composition(
    water_count: int,
    solvent_count: int,
    molar_mass_g_mol: float,
    density_g_ml: float,
) -> dict[str, float]:
    """Return mol%, mass% and volume% from final molecule counts."""
    if water_count < 0 or solvent_count < 0 or water_count + solvent_count == 0:
        raise ValidationError("Final solvent molecule counts are invalid")
    water_mass = water_count * WATER_MOLAR_MASS_G_MOL
    solvent_mass = solvent_count * molar_mass_g_mol
    water_volume = water_mass / WATER_DENSITY_G_ML
    solvent_volume = solvent_mass / density_g_ml
    return {
        "mol%": 100.0 * solvent_count / (water_count + solvent_count),
        "% w/w": 100.0 * solvent_mass / (water_mass + solvent_mass),
        "% v/v": 100.0 * solvent_volume / (water_volume + solvent_volume),
    }


def prepare_organic_solvent(
    config: Mapping[str, Any], output_dir: Path, runner: CommandRunner | None = None,
    solution: Mapping[str, Any] | None = None, *, file_stem: str = "cosolvent",
) -> LigandFiles | None:
    """Prepare and validate a co-solvent in an isolated parameter package."""
    if solution is None:
        solution = solution_definition(config)
    if solution["category"] != "organic-solvent" or float(solution["amount"]) <= 0:
        return None
    from .solution_package import prepare_solution_package
    def prepare(cfg, out, run):
        return _prepare_organic_solvent_attempt(
            cfg, out, run, solution=solution, file_stem=file_stem,
        )
    return prepare_solution_package(
        config, solution, output_dir, runner, stem=file_stem,
        prepare=prepare)


def _prepare_organic_solvent_attempt(
    config: Mapping[str, Any], output_dir: Path, runner: CommandRunner | None = None,
    solution: Mapping[str, Any] | None = None, *, file_stem: str = "cosolvent",
) -> LigandFiles | None:
    """Import a reviewed molecule or auto-generate one, then validate it.

    ``parameterization: import`` (default) copies a reviewed neutral single-residue
    ITP/GRO.  ``parameterization: acpype`` builds a GAFF2/AM1-BCC topology from the
    solvent SMILES via Open Babel + ACPYPE on the AMBER route.  Both paths run the
    identical neutrality, single-residue and name-conflict checks below.
    """
    if solution is None:
        solution = solution_definition(config)
    if solution["category"] != "organic-solvent" or float(solution["amount"]) <= 0:
        return None
    if solution["incorporation"] != "automatic-reviewed":
        raise ConfigurationError("Non-zero organic co-solvent content requires automatic-reviewed insertion")

    output_dir.mkdir(parents=True, exist_ok=True)
    destination_itp = output_dir / f"{file_stem}.itp"
    destination_gro = output_dir / f"{file_stem}.gro"
    method = str(solution.get("parameterization") or "import").lower()
    if method == "acpype":
        if str(config.get("forcefield", {}).get("protein", "")).lower() not in {"amber99sb-ildn", "amber14sb"}:
            raise ConfigurationError(
                "Automatic GAFF2 co-solvent parameterization is accepted only with the AMBER protein route"
            )
        if runner is None:
            raise ConfigurationError("Automatic co-solvent parameterization requires a command runner")
        basename = ("MOH" if str(solution.get("component") or "").lower() == "methanol"
                    else solvent_molecule_basename(str(solution.get("component") or ""), "COS"))
        generate_gaff2_topology_from_smiles(
            str(solution.get("smiles") or ""), output_dir, runner,
            file_stem=file_stem, molecule_basename=basename, net_charge=0, config=config,
        )
        destination_prm = None
    elif method == "import":
        source_itp = Path(str(solution.get("itp") or ""))
        source_gro = Path(str(solution.get("gro") or ""))
        if not source_itp.is_file() or not source_gro.is_file():
            raise ConfigurationError("Reviewed organic co-solvent ITP and single-molecule GRO files are required")
        shutil.copy2(source_gro, destination_gro)
        prm_value = str(solution.get("prm") or "")
        source_prm = Path(prm_value) if prm_value else None
        destination_prm = copy_flattened_parameter_package(
            source_itp,
            destination_itp,
            source_prm,
            output_dir / f"{file_stem}.prm" if source_prm is not None else None,
        )
    else:
        raise ConfigurationError(f"Unsupported organic co-solvent parameterization method: {method}")
    # Methanol has a reserved protein residue spelling (MET) in many legacy
    # packages.  Migrate only this isolated, explicitly identified Methanol
    # component; never perform a project-wide MET replacement.
    if str(solution.get("component") or "").strip().lower() == "methanol":
        _canonicalize_component_identity(destination_itp, destination_gro)
    validated = validate_ligand_files(destination_itp, destination_gro)
    _atom_names, residue_names = parse_gro_atom_names(destination_gro)
    distinct_residues = {name.upper() for name in residue_names if name}
    residue_instances = parse_gro_residue_instances(destination_gro)
    if len(distinct_residues) != 1 or len(residue_instances) != 1:
        raise ValidationError("Organic co-solvent GRO must contain exactly one single-residue molecule")
    itp_text = destination_itp.read_text(encoding="utf-8", errors="replace")
    if len(re.findall(r"^\s*\[\s*moleculetype\s*\]", itp_text, re.M | re.I)) != 1:
        raise ValidationError("Organic co-solvent ITP must define exactly one [ moleculetype ]")
    _molecule_name, itp_atoms = parse_itp_atoms(destination_itp)
    itp_residue_names = {atom[2].upper() for atom in itp_atoms}
    if len(itp_residue_names) != 1 or itp_residue_names != distinct_residues:
        raise ValidationError(
            "Organic co-solvent ITP/GRO must describe the same single residue name"
        )
    reserved_names = {name.upper() for name in WATERS | IONS}
    if validated.molecule_name.upper() in reserved_names or next(iter(distinct_residues)) in reserved_names:
        raise ValidationError(
            "Organic co-solvent molecule/residue name conflicts with a built-in water or ion name"
        )
    if not math.isclose(validated.net_charge, 0.0, abs_tol=COSOLVENT_CHARGE_TOLERANCE_E):
        raise ValidationError(
            f"Organic co-solvent molecule must be neutral within {COSOLVENT_CHARGE_TOLERANCE_E:g} e; "
            f"imported topology charge is {validated.net_charge:.8f} e"
        )

    return LigandFiles(
        validated.itp,
        validated.gro,
        destination_prm,
        validated.molecule_name,
        validated.residue_name,
        validated.atom_count,
        validated.net_charge,
    )


def _canonicalize_component_identity(
    itp: Path, gro: Path, *, molecule_name: str = "METHANOL", residue_name: str = "MOH",
) -> None:
    """Rewrite names only within a staged, explicitly identified component.

    The operation is intentionally scoped to the component's private files so
    a protein's Methionine ``MET`` residues can never be renamed.
    """
    text = Path(itp).read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    section = ""
    moleculetype_done = False
    out: list[str] = []
    for raw in lines:
        match = re.match(r"^\s*\[\s*([^]]+)\s*]", raw)
        if match:
            section = match.group(1).strip().lower()
            out.append(raw)
            continue
        content, separator, comment = raw.partition(";")
        fields = content.split()
        if section == "moleculetype" and fields and not moleculetype_done and not fields[0].startswith("#"):
            indent = content[: len(content) - len(content.lstrip())]
            rewritten = indent + molecule_name + (" " + " ".join(fields[1:]) if len(fields) > 1 else "")
            out.append(rewritten + ((";" + comment) if separator else ""))
            moleculetype_done = True
            continue
        if section == "atoms" and len(fields) >= 5 and fields[0].lstrip("+-").isdigit():
            # [ atoms ] fields: nr type resnr residue atom cgnr charge ...
            fields[3] = residue_name
            indent = content[: len(content) - len(content.lstrip())]
            out.append(indent + " ".join(fields) + ((";" + comment) if separator else ""))
            continue
        out.append(raw)
    Path(itp).write_text("\n".join(out) + "\n", encoding="utf-8")

    gro_path = Path(gro)
    gro_lines = gro_path.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        count = int(gro_lines[1].strip())
    except (IndexError, ValueError):
        return
    for index in range(2, min(2 + count, len(gro_lines))):
        line = gro_lines[index].ljust(20)
        gro_lines[index] = line[:5] + f"{residue_name:<5}" + line[10:]
    gro_path.write_text("\n".join(gro_lines) + "\n", encoding="utf-8")
