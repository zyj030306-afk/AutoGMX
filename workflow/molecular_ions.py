"""Reviewed multi-atom ion preparation and concentration bookkeeping."""

from __future__ import annotations

import math
import re
import shutil
from pathlib import Path
from typing import Any, Mapping

from .components import MONATOMIC_IONS, WATERS
from .config import AUTOMATIC_SALTS, solution_definition
from .solution_schema import (
    AVOGADRO_PER_MOLAR_NM3, ROUND_HALF_UP, concentration_to_formula_units,
)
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


MOLECULAR_ION_CHARGE_TOLERANCE_E = 1e-4


def is_reviewed_molecular_ion(solution: Mapping[str, Any]) -> bool:
    """Return whether a solution component uses a reviewed molecular topology."""
    return (
        str(solution.get("category")) == "ion"
        and str(solution.get("component")) not in AUTOMATIC_SALTS
        and float(solution.get("amount", 0) or 0) > 0
    )


def estimate_molecular_ion_count(volume_nm3: float, amount_mM: float) -> int:
    """Convert a requested molecular-ion concentration and box volume to copies.

    Uses the shared count authority so a legacy NH4Cl project and an equivalent
    SolutionRecipe request always produce the same integer at the same volume.
    """
    if float(amount_mM) <= 0:
        return 0
    try:
        _raw, count = concentration_to_formula_units(amount_mM, volume_nm3)
    except ConfigurationError as exc:
        raise ValidationError(
            f"Cannot add a molecular ion because the simulation-box volume is invalid: {exc}"
        ) from exc
    if count < 1:
        raise ValidationError(
            "Requested molecular-ion concentration rounds to zero molecules for this box; "
            "increase the box or requested concentration"
        )
    return count


def counterions_per_molecule(solution: Mapping[str, Any]) -> int:
    """Return the exact monatomic counterion stoichiometry for one molecular ion."""
    molecular_charge = abs(int(solution.get("molecular_ion_charge", 0)))
    counterion_charge = abs(int(solution.get("counterion_charge", 0)))
    if not molecular_charge or not counterion_charge or molecular_charge % counterion_charge:
        raise ValidationError("Molecular-ion and counterion charges do not give integral stoichiometry")
    return molecular_charge // counterion_charge


def prepare_molecular_ion(
    config: Mapping[str, Any], output_dir: Path, runner: CommandRunner | None = None,
    solution: Mapping[str, Any] | None = None, *, file_stem: str = "molecular_ion",
) -> LigandFiles | None:
    """Stage both imported and generated molecular ions before publication."""
    if solution is None:
        solution = solution_definition(config)
    if not is_reviewed_molecular_ion(solution):
        return None
    from .solution_package import prepare_solution_package
    def prepare(cfg, out, run):
        return _prepare_molecular_ion_attempt(
            cfg, out, run, solution=solution, file_stem=file_stem,
        )
    return prepare_solution_package(
        config, solution, output_dir, runner, stem=file_stem,
        prepare=prepare, validate_catalog_charge=False)


def _prepare_molecular_ion_attempt(
    config: Mapping[str, Any], output_dir: Path, runner: CommandRunner | None = None,
    solution: Mapping[str, Any] | None = None, *, file_stem: str = "molecular_ion",
) -> LigandFiles | None:
    """Import a reviewed molecular ion or auto-generate one, then validate it.

    ``parameterization: import`` (default) copies a reviewed single-residue ITP/GRO
    whose topology charge equals the declared formal charge.  ``parameterization:
    acpype`` builds a GAFF2/AM1-BCC topology from the ion SMILES (e.g. ``[NH4+]``)
    with the declared integer charge on the AMBER route.  Both paths run the same
    charge, single-residue and name-conflict checks below.
    """
    if solution is None:
        solution = solution_definition(config)
    if not is_reviewed_molecular_ion(solution):
        return None
    if solution["incorporation"] != "automatic-reviewed":
        raise ConfigurationError("A molecular ion requires automatic-reviewed insertion")

    output_dir.mkdir(parents=True, exist_ok=True)
    destination_itp = output_dir / f"{file_stem}.itp"
    destination_gro = output_dir / f"{file_stem}.gro"
    method = str(solution.get("parameterization") or "import").lower()
    if method == "acpype":
        if str(config.get("forcefield", {}).get("protein", "")).lower() not in {"amber99sb-ildn", "amber14sb"}:
            raise ConfigurationError(
                "Automatic GAFF2 molecular-ion parameterization is accepted only with the AMBER protein route"
            )
        if runner is None:
            raise ConfigurationError("Automatic molecular-ion parameterization requires a command runner")
        basename = solvent_molecule_basename(str(solution.get("component") or ""), "MIO")
        generate_gaff2_topology_from_smiles(
            str(solution.get("smiles") or ""), output_dir, runner,
            file_stem=file_stem, molecule_basename=basename,
            net_charge=int(solution["molecular_ion_charge"]), config=config,
        )
        destination_prm = None
    elif method == "import":
        source_itp = Path(str(solution.get("itp") or ""))
        source_gro = Path(str(solution.get("gro") or ""))
        if not source_itp.is_file() or not source_gro.is_file():
            raise ConfigurationError("Reviewed molecular-ion ITP and single-molecule GRO files are required")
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
        raise ConfigurationError(f"Unsupported molecular-ion parameterization method: {method}")
    # Canonicalize only this private component package.  HTris+ must not be
    # confused with neutral Tris or a truncated generator residue spelling.
    from .solution_package import solution_component_identity
    from .solution_catalog import species_record
    # Let the topology validator report a declared-vs-imported charge mismatch
    # with the actionable ``topology charge`` diagnostic.  Catalog identity is
    # still enforced by manifest verification after a successful publication.
    identity = solution_component_identity(solution, validate_catalog_charge=False)
    species = species_record(identity["molecular_species"])
    if species and species.molecule_type_name and species.residue_name:
        from .cosolvent import _canonicalize_component_identity
        _canonicalize_component_identity(
            destination_itp, destination_gro,
            molecule_name=species.molecule_type_name, residue_name=species.residue_name,
        )
    validated = validate_ligand_files(destination_itp, destination_gro)
    _atom_names, residue_names = parse_gro_atom_names(destination_gro)
    distinct_residues = {name.upper() for name in residue_names if name}
    residue_instances = parse_gro_residue_instances(destination_gro)
    if len(distinct_residues) != 1 or len(residue_instances) != 1:
        raise ValidationError("Molecular-ion GRO must contain exactly one single-residue molecule")
    itp_text = destination_itp.read_text(encoding="utf-8", errors="replace")
    if len(re.findall(r"^\s*\[\s*moleculetype\s*\]", itp_text, re.M | re.I)) != 1:
        raise ValidationError("Molecular-ion ITP must define exactly one [ moleculetype ]")
    _molecule_name, itp_atoms = parse_itp_atoms(destination_itp)
    itp_residue_names = {atom[2].upper() for atom in itp_atoms}
    if len(itp_residue_names) != 1 or itp_residue_names != distinct_residues:
        raise ValidationError("Molecular-ion ITP/GRO must describe the same single residue name")
    reserved_names = {name.upper() for name in WATERS | MONATOMIC_IONS}
    residue_name = next(iter(distinct_residues))
    if validated.molecule_name.upper() in reserved_names or residue_name in reserved_names:
        raise ValidationError(
            "Molecular-ion molecule/residue name conflicts with a built-in water or monatomic ion name"
        )
    declared_charge = int(solution["molecular_ion_charge"])
    if not math.isclose(
        validated.net_charge,
        float(declared_charge),
        abs_tol=MOLECULAR_ION_CHARGE_TOLERANCE_E,
    ):
        raise ValidationError(
            f"Molecular-ion topology charge is {validated.net_charge:.8f} e, but the configured "
            f"formal charge is {declared_charge:+d} e"
        )
    if species and species.charge_e is not None and species.charge_e != declared_charge:
        raise ValidationError("SOLUTION_PARAMETER_IDENTITY_MISMATCH: catalog formal charge differs")

    return LigandFiles(
        validated.itp,
        validated.gro,
        destination_prm,
        validated.molecule_name,
        validated.residue_name,
        validated.atom_count,
        validated.net_charge,
    )
