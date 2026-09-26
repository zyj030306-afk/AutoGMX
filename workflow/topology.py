"""Protein topology generation and complex topology assembly."""

from __future__ import annotations

import json
import hashlib
import math
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

from .components import Component, identify_pdb_components
from .checkpoint import file_fingerprints, fingerprint
from .cosolvent import prepare_organic_solvent
from .charge import (
    attach_component_atom_ranges,
    parse_topology_molecule_charges,
    resolve_component_topology_charges,
)
from .errors import ValidationError
from .heme import HEME_RESIDUES, heme_template_directory, install_heme_forcefield
from .ligand import (
    LigandFiles, prepare_ligand, rename_ligand_moleculetype,
    validate_ligand_files,
)
from .molecular_ions import prepare_molecular_ion
from .phosphate_buffer import phosphate_buffer_definition, prepare_phosphate_buffer
from .explicit_buffer import explicit_buffer_definition, prepare_explicit_buffer
from .protonation import apply_manual_overrides, assess_protonation, write_protonation_report
from .runner import CommandRunner
from .structure import write_selected_pdb
from .config import has_multicomponent_solution_schema, solution_definition
from .solution_execution import molecular_component_specs
from .scientific_identity import topology_scientific_identity, artifact_scientific_identity
from .transactions import TransactionJournal, _atomic_json


POLYMER_TYPES = {"protein", "nucleic acid"}


def _ligand_parameter_cache_key(
    ligand_pdb: Path,
    ligand_config: Mapping[str, Any],
    config: Mapping[str, Any],
    molecule_basename: str,
    selected_state: Any | None = None,
) -> str:
    ligand_state = file_fingerprints([ligand_pdb])[0]
    # Separated ligand files are regenerated under staging/run directories.
    # Their content identifies the molecule; the transient absolute path must
    # not prevent reuse between topology preview and full preparation.
    ligand_content = {
        key: value for key, value in ligand_state.items() if key != "path"
    }
    sources = []
    for key in ("itp", "gro", "prm"):
        value = str(ligand_config.get(key) or "").strip()
        if value:
            sources.append(Path(value))
    return fingerprint({
        "schema_version": 3,
        "ligand_pdb": ligand_content,
        "parameter_sources": file_fingerprints(sources),
        "ligand_config": dict(ligand_config),
        "forcefield": dict(config.get("forcefield", {})),
        "ph": config.get("environment", {}).get("ph", 7.4),
        "execution": dict(config.get("execution", {})),
        "wsl": dict(config.get("wsl", {})),
        "molecule_basename": molecule_basename,
        # A changed resolved chemical state must force a fresh topology.
        # ponytail: only the state fingerprint is hashed; full graph identity
        # joins once the resolver owns graph-level state.
        "chemical_state": selected_state.fingerprint() if selected_state is not None else None,
    })


def _ligand_cache_artifacts(cache_entry: Path) -> dict[str, dict[str, Any]]:
    """Content identity independent of the project directory's location."""
    paths = [cache_entry / "ligand.itp", cache_entry / "ligand.gro"]
    if (cache_entry / "ligand.prm").is_file():
        paths.append(cache_entry / "ligand.prm")
    return {
        Path(record["path"]).name: {key: value for key, value in record.items() if key != "path"}
        for record in file_fingerprints(paths)
    }


def _ligand_state_mode(ligand_cfg: Mapping[str, Any]) -> tuple[str, int | None]:
    """Resolve the requested chemical-state mode and manual charge request.

    Legacy projects carry ``net_charge_override`` or ``net_charge``; that becomes an
    explicit ``legacy_manual`` request instead of a second execution authority
    (V4 spec sections 20-21).
    """
    requested = ligand_cfg.get("ligand_state_mode")
    override = ligand_cfg.get("net_charge_override")
    if override is None:
        override = ligand_cfg.get("net_charge")
    if requested is not None:
        mode = requested
    elif override is not None:
        mode = "legacy_manual"
    else:
        mode = "auto"
    from .ligand import validate_ligand_state_request
    return validate_ligand_state_request(mode, override)


def _resolve_ligand_state_for_build(
    ligand_pdb: Path,
    output_dir: Path,
    ligand_cfg: Mapping[str, Any],
    config: Mapping[str, Any],
    runner: CommandRunner,
    *,
    molecule_basename: str,
    number: int,
):
    """Open Babel candidate -> RDKit state, before any cache lookup."""
    from .ligand import resolve_ligand_candidate_state

    mode, requested_charge = _ligand_state_mode(ligand_cfg)
    ph = ligand_cfg.get("ligand_preparation_ph")
    if ph is None:
        ph = config.get("environment", {}).get("ph")
    if ph is None:
        ph = 7.4
    ph = str(ph)
    return resolve_ligand_candidate_state(
        ligand_pdb, output_dir, runner,
        molecule_basename=molecule_basename,
        ph=ph, config=config,
        requested_mode=mode, requested_charge=requested_charge,
        source_identity=ligand_pdb.name,
    )


def _build_state_continuity_audit(
    ligand_metadata: list[dict[str, Any]],
    component_charges: list[dict[str, Any]],
    resolved_state_by_component: Mapping[str, Any],
) -> dict[str, Any]:
    """Prove resolved state == ACPYPE/ITP == topology charge per ligand.

    V4 spec sections 36/64/65: a single charge flowing through the chain is the
    completion criterion.  ``FAIL`` here is not advisory; callers that find any
    FAIL must stop instead of running MD.
    """
    charges_by_component = {
        str(item.get("component_id")): float(item.get("net_charge_e"))
        for item in component_charges
        if isinstance(item, Mapping)
    }
    entries: list[dict[str, Any]] = []
    passed = True
    for metadata in ligand_metadata:
        component_id = str(metadata.get("component_id"))
        state = resolved_state_by_component.get(component_id)
        if state is None:
            # Imported ITP or out-of-scope molecule: no resolved canonical
            # state to defend, but the ITP/topology charge chain still applies.
            entries.append({
                "component_id": component_id,
                "status": "NOT_APPLICABLE",
                "resolved_charge": None,
                "itp_charge": metadata.get("net_charge"),
                "topology_charge": charges_by_component.get(component_id),
            })
            continue
        resolved_charge = int(state.net_formal_charge)
        itp_charge = float(metadata.get("net_charge"))
        topology_charge = charges_by_component.get(component_id)
        fingerprint_matches = (
            metadata.get("chemical_state_fingerprint") == state.fingerprint()
        )
        charges_match = (
            topology_charge is not None
            and math.isclose(resolved_charge, itp_charge, abs_tol=0.05)
            and math.isclose(resolved_charge, topology_charge, abs_tol=0.05)
        )
        ok = fingerprint_matches and charges_match
        passed = passed and ok
        entries.append({
            "component_id": component_id,
            "component_label": metadata.get("component_label"),
            "status": "PASS" if ok else "FAIL",
            "resolved_charge": resolved_charge,
            "itp_charge": itp_charge,
            "topology_charge": topology_charge,
            "chemical_state_fingerprint": state.fingerprint(),
            "fingerprint_recorded": metadata.get("chemical_state_fingerprint"),
            "fingerprint_matches": fingerprint_matches,
            "mode": state.resolution_mode,
            "target_ph": state.target_ph,
            "smiles": state.canonical_smiles,
        })
    return {
        "status": "PASS" if passed else "FAIL",
        "ligands": entries,
    }


def _restore_cached_ligand(
    cache_entry: Path,
    output_dir: Path,
    file_stem: str,
    expected_charge: int | None,
) -> LigandFiles | None:
    manifest = cache_entry / "result.json"
    source_itp, source_gro = cache_entry / "ligand.itp", cache_entry / "ligand.gro"
    if not manifest.is_file() or not source_itp.is_file() or not source_gro.is_file():
        return None
    try:
        record = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(record, dict) or record.get("status") != "PASS":
            return None
        if record.get("schema_version") != 2 or record.get("cache_key") != cache_entry.name:
            return None
        if record.get("artifacts") != _ligand_cache_artifacts(cache_entry):
            return None
        validated = validate_ligand_files(source_itp, source_gro, expected_charge)
    except (OSError, ValueError, ValidationError, json.JSONDecodeError):
        return None
    destination_itp = output_dir / f"{file_stem}.itp"
    destination_gro = output_dir / f"{file_stem}.gro"
    shutil.copy2(source_itp, destination_itp)
    shutil.copy2(source_gro, destination_gro)
    source_prm = cache_entry / "ligand.prm"
    destination_prm: Path | None = None
    if source_prm.is_file():
        destination_prm = output_dir / f"{file_stem}.prm"
        shutil.copy2(source_prm, destination_prm)
    return LigandFiles(
        destination_itp, destination_gro, destination_prm,
        validated.molecule_name, validated.residue_name,
        validated.atom_count, validated.net_charge,
    )


def _solution_topology_record(
    files: LigandFiles, kind: str, count_basis: str, species: str,
    *, component_id: str | None = None, topology_root: Path | None = None,
) -> dict[str, Any]:
    """One solution-component metadata record consumed by the system builder."""
    def relative(path: Path) -> str:
        if topology_root is None:
            return path.name
        try:
            return path.resolve().relative_to(Path(topology_root).resolve()).as_posix()
        except ValueError as exc:
            raise ValidationError(
                f"Solution component artifact escapes topology root: {path}"
            ) from exc

    return {
        "kind": kind,
        "count_basis": count_basis,
        "species": species,
        "component_id": component_id or species,
        "molecule_name": files.molecule_name,
        "residue_name": files.residue_name,
        "atom_count": files.atom_count,
        "net_charge": files.net_charge,
        "formal_charge": int(round(files.net_charge)),
        "itp": relative(files.itp),
        "gro": relative(files.gro),
        "prm": relative(files.prm) if files.prm else None,
        "parameter_manifest": relative(files.itp.parent / "parameter_manifest.json"),
        "component_directory": relative(files.itp.parent),
    }


def _solution_component_slug(identifier: str, species: str, index: int) -> str:
    """Return a stable, filesystem-safe directory/file stem for one component."""
    value = re.sub(r"[^A-Za-z0-9._-]+", "_", str(identifier).strip().lower()).strip("._-")
    if not value:
        value = re.sub(r"[^A-Za-z0-9._-]+", "_", str(species).strip().lower()).strip("._-")
    return value or f"component_{index:03d}"


def _prepare_solution_components(
    config: Mapping[str, Any], output_dir: Path, runner: CommandRunner,
) -> tuple[list[LigandFiles], list[dict[str, Any]]]:
    """Prepare every solution molecular component and return (files, records).

    Multi-component recipes compile to N components; legacy single-component
    configurations keep their existing behaviour.  ``solution_topologies`` is
    the canonical collection consumed downstream; a legacy project is simply a
    zero/one-element collection after normalization.
    """
    from .solution_package import verify_solution_manifest, solution_component_identity

    files: list[LigandFiles] = []
    records: list[dict[str, Any]] = []
    if has_multicomponent_solution_schema(config):
        component_root = output_dir / "solution_components"
        component_root.mkdir(parents=True, exist_ok=True)
        specs = molecular_component_specs(config)
        claimed = set()
        for index, spec in enumerate(specs, 1):
            identity = solution_component_identity(spec.solution)
            slug = _solution_component_slug(identity["component_id"], spec.species, index)
            if slug.casefold() in claimed:
                raise ValidationError(f"SOLUTION_COMPONENT_COLLISION: duplicate component {slug}")
            claimed.add(slug.casefold())
        for index, spec in enumerate(specs, 1):
            solution = dict(spec.solution)
            identity = solution_component_identity(solution)
            slug = _solution_component_slug(identity["component_id"], spec.species, index)
            component_dir = component_root / slug
            component_dir.mkdir(parents=True, exist_ok=True)
            prepared = (
                prepare_organic_solvent(
                    config, component_dir, runner, solution=solution, file_stem=slug,
                )
                if spec.kind == "organic-solvent" else
                prepare_molecular_ion(
                    config, component_dir, runner, solution=solution, file_stem=slug,
                )
            )
            if prepared is None:
                continue
            verify_solution_manifest(
                component_dir / "parameter_manifest.json", solution,
                itp=prepared.itp, gro=prepared.gro, prm=prepared.prm,
            )
            files.append(prepared)
            records.append(_solution_topology_record(
                prepared, spec.kind, spec.count_basis, spec.species,
                component_id=identity["component_id"], topology_root=output_dir,
            ))
            records[-1]["request_id"] = spec.identifier
        return files, records

    organic_solvent = prepare_organic_solvent(config, output_dir, runner)
    molecular_ion = prepare_molecular_ion(config, output_dir, runner)
    legacy_solution = solution_definition(config)
    for prepared, kind, count_basis in (
        (organic_solvent, "organic-solvent", "solvent_capacity"),
        (molecular_ion, "molecular-ion", "cell_volume"),
    ):
        if prepared is None:
            continue
        verify_solution_manifest(
            output_dir / "parameter_manifest.json", legacy_solution,
            itp=prepared.itp, gro=prepared.gro, prm=prepared.prm,
        )
        files.append(prepared)
        records.append(_solution_topology_record(
            prepared, kind, count_basis, str(legacy_solution.get("component") or ""),
        ))
    return files, records


def _store_cached_ligand(cache_entry: Path, prepared: LigandFiles) -> None:
    cache_entry.mkdir(parents=True, exist_ok=True)
    # Invalidate the old success marker before replacing any of its artifacts.
    (cache_entry / "result.json").unlink(missing_ok=True)
    shutil.copy2(prepared.itp, cache_entry / "ligand.itp")
    shutil.copy2(prepared.gro, cache_entry / "ligand.gro")
    if prepared.prm is not None:
        shutil.copy2(prepared.prm, cache_entry / "ligand.prm")
    else:
        (cache_entry / "ligand.prm").unlink(missing_ok=True)
    (cache_entry / "result.json").write_text(
        json.dumps({
            "schema_version": 2,
            "status": "PASS",
            "cache_key": cache_entry.name,
            "artifacts": _ligand_cache_artifacts(cache_entry),
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
            "molecule_name": prepared.molecule_name,
            "residue_name": prepared.residue_name,
            "atom_count": prepared.atom_count,
            "net_charge": prepared.net_charge,
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def local_topology_dependencies(topology: Path) -> list[str]:
    """List the root topology and every recursively included local file."""
    root = Path(topology).resolve().parent
    visited: set[Path] = set()

    def visit(path: Path) -> None:
        path = path.resolve()
        if path in visited or not path.is_file():
            return
        visited.add(path)
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r'^\s*#include\s+"([^"]+)"', raw)
            if not match:
                continue
            included = (path.parent / match.group(1)).resolve()
            try:
                included.relative_to(root)
            except ValueError:
                continue
            if included.is_file():
                visit(included)

    visit(Path(topology))
    return sorted(path.relative_to(root).as_posix() for path in visited)


def enable_variable_position_restraints(topology: Path) -> list[str]:
    """Make local pdb2gmx position-restraint files accept one force macro.

    ``gmx pdb2gmx`` writes literal force constants.  Replacing only the three
    force columns inside ``[ position_restraints ]`` lets reviewed EM stages
    use ``-DAUTOGMX_POSRES_FC=<value>`` while ordinary NVT/NPT retain the
    original 1000 kJ mol^-1 nm^-2 default.  Atom indices and topology sections
    are never changed.
    """
    root = Path(topology).resolve().parent
    updated: list[str] = []
    for relative in local_topology_dependencies(topology):
        path = root / relative
        if path.suffix.lower() != ".itp" or "posre" not in path.name.lower():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        in_restraints = False
        changed = False
        output: list[str] = []
        for line in lines:
            section = re.match(r"^\s*\[\s*([^]]+)\s*]\s*$", line)
            if section:
                in_restraints = section.group(1).strip().lower() == "position_restraints"
                output.append(line)
                continue
            content, separator, comment = line.partition(";")
            fields = content.split()
            if in_restraints and len(fields) >= 5:
                try:
                    int(fields[0])
                    int(fields[1])
                    float(fields[2])
                    float(fields[3])
                    float(fields[4])
                except ValueError:
                    output.append(line)
                    continue
                fields[2:5] = ["AUTOGMX_POSRES_FC"] * 3
                rewritten = " ".join(fields)
                if separator:
                    rewritten += " ;" + comment
                output.append(rewritten)
                changed = True
            else:
                output.append(line)
        if not changed:
            continue
        prefix = [
            "; AutoGMX: variable position-restraint force for staged EM",
            "#ifndef AUTOGMX_POSRES_FC",
            "#define AUTOGMX_POSRES_FC 1000",
            "#endif",
        ]
        path.write_text("\n".join(prefix + output) + "\n", encoding="utf-8")
        updated.append(relative)
    return updated


def _gro_parts(path: Path) -> tuple[str, list[str], str]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) < 3:
        raise ValidationError(f"Invalid GRO file: {path}")
    try:
        count = int(lines[1].strip())
    except ValueError as exc:
        raise ValidationError(f"Invalid GRO atom count: {path}") from exc
    atoms = lines[2:2 + count]
    if len(atoms) != count:
        raise ValidationError(f"Truncated GRO file: {path}")
    return lines[0], atoms, lines[2 + count]


def merge_gro_many(protein_gro: Path, ligand_gros: list[Path], output: Path) -> None:
    """Merge one polymer GRO with any number of independently parameterized components."""
    _title, protein_atoms, box = _gro_parts(protein_gro)
    ligand_atoms: list[str] = []
    for ligand_gro in ligand_gros:
        _lig_title, atoms, _lig_box = _gro_parts(ligand_gro)
        ligand_atoms.extend(atoms)
    combined: list[str] = []
    for number, line in enumerate(protein_atoms + ligand_atoms, 1):
        padded = line.ljust(44)
        combined.append(padded[:15] + f"{number % 100000:5d}" + padded[20:].rstrip())
    output.write_text(
        "AutoGMX selected complex\n" + str(len(combined)) + "\n" + "\n".join(combined) + "\n" + box + "\n",
        encoding="utf-8",
    )


def merge_gro(protein_gro: Path, ligand_gro: Path, output: Path) -> None:
    """Backward-compatible two-file GRO merge."""
    merge_gro_many(protein_gro, [ligand_gro], output)


_PARAMETER_SECTIONS = {
    "atomtypes",
    "bondtypes",
    "constrainttypes",
    "pairtypes",
    "angletypes",
    "dihedraltypes",
    "nonbond_params",
    "implicit_genborn_params",
    "cmaptypes",
}
_PARAMETER_SECTION_ORDER = (
    "atomtypes",
    "bondtypes",
    "constrainttypes",
    "pairtypes",
    "angletypes",
    "dihedraltypes",
    "nonbond_params",
    "implicit_genborn_params",
    "cmaptypes",
)


@dataclass(frozen=True)
class _ParameterRow:
    section: str
    key: tuple[str, ...]
    signature: tuple[object, ...]
    text: str
    source: Path
    line_number: int


def _semantic_token(token: str) -> object:
    """Compare numerically equivalent GROMACS values without rewriting user precision."""
    try:
        return Decimal(token)
    except InvalidOperation:
        return token


def _parameter_key_and_signature(
    section: str, tokens: list[str], *, source: Path, line_number: int,
) -> tuple[tuple[str, ...], tuple[object, ...]]:
    atom_columns = {
        "bondtypes": 2,
        "constrainttypes": 2,
        "pairtypes": 2,
        "angletypes": 3,
        "dihedraltypes": 4,
        "nonbond_params": 2,
        "cmaptypes": 5,
    }
    if section in {"atomtypes", "implicit_genborn_params"}:
        if not tokens:
            raise ValidationError(f"Empty [{section}] row in {source}:{line_number}")
        key = (tokens[0],)
        return key, tuple(_semantic_token(item) for item in tokens)
    count = atom_columns[section]
    if len(tokens) < count + 1:
        raise ValidationError(
            f"Malformed [{section}] row in {source}:{line_number}; expected atom types and a function"
        )
    atoms = tuple(tokens[:count])
    reverse = tuple(reversed(atoms))
    canonical_atoms = min(atoms, reverse)
    function = tokens[count]
    key = canonical_atoms + (function,)
    # Periodic proper/improper dihedrals may legally provide several Fourier
    # terms. Multiplicity is part of that parameter identity; two definitions
    # for the same multiplicity remain a hard conflict.
    if section == "dihedraltypes" and function in {"1", "4", "9"} and len(tokens) >= count + 4:
        key += (tokens[-1],)
    signature = key + tuple(_semantic_token(item) for item in tokens[count + 1:])
    return key, signature


def _parse_parameter_text(text: str, source: Path) -> list[_ParameterRow]:
    """Parse a standalone, unconditional force-field parameter include."""
    rows: list[_ParameterRow] = []
    section: str | None = None
    for line_number, raw in enumerate(text.splitlines(), 1):
        code = raw.split(";", 1)[0].strip()
        if not code:
            continue
        if code.endswith("\\"):
            raise ValidationError(
                f"Cannot safely merge continued preprocessor/parameter rows in {source}:{line_number}"
            )
        if code.startswith("#"):
            kind = "nested #include" if re.match(r"^#\s*include\b", code, re.I) else "preprocessor directive"
            raise ValidationError(f"Cannot safely merge {kind} in PRM {source}:{line_number}")
        header = re.fullmatch(r"\[\s*([^\]]+)\s*\]", code)
        if header:
            section = header.group(1).strip().lower()
            if section == "moleculetype":
                raise ValidationError(f"PRM must not contain [ moleculetype ]: {source}")
            if section == "defaults":
                raise ValidationError(
                    f"PRM must not redefine [ defaults ] after the selected force field: {source}"
                )
            if section not in _PARAMETER_SECTIONS:
                raise ValidationError(
                    f"Cannot safely merge unsupported PRM section [{section}] in {source}"
                )
            continue
        if section is None:
            raise ValidationError(f"Parameter row outside a section in {source}:{line_number}")
        tokens = code.split()
        key, signature = _parameter_key_and_signature(
            section, tokens, source=source, line_number=line_number,
        )
        rows.append(_ParameterRow(section, key, signature, " ".join(tokens), source, line_number))
    return rows


def _split_itp_atomtypes(itp: Path) -> tuple[str, list[_ParameterRow], bool]:
    """Return an ITP without atomtypes and parsed atomtype rows, without modifying it."""
    lines = itp.read_text(encoding="utf-8", errors="replace").splitlines()
    kept: list[str] = []
    extracted: list[str] = []
    in_atomtypes = False
    found = False
    for raw in lines:
        header = re.match(r"^\s*\[\s*([^\]]+)\s*\]", raw)
        if header:
            in_atomtypes = header.group(1).strip().lower() == "atomtypes"
            found = found or in_atomtypes
            if in_atomtypes:
                continue
        (extracted if in_atomtypes else kept).append(raw)
    rows = _parse_parameter_text("[ atomtypes ]\n" + "\n".join(extracted), itp) if found else []
    return "\n".join(kept).strip() + "\n", rows, found


def _merge_parameter_rows(rows: list[_ParameterRow]) -> dict[str, list[_ParameterRow]]:
    merged: dict[str, list[_ParameterRow]] = {section: [] for section in _PARAMETER_SECTION_ORDER}
    seen: dict[tuple[str, tuple[str, ...]], _ParameterRow] = {}
    for row in rows:
        identity = (row.section, row.key)
        previous = seen.get(identity)
        if previous is not None:
            if previous.signature != row.signature:
                label = "atom type" if row.section == "atomtypes" else f"[{row.section}] parameter"
                raise ValidationError(
                    f"Conflicting {label} {' '.join(row.key)!r}: "
                    f"{previous.source}:{previous.line_number} versus {row.source}:{row.line_number}"
                )
            continue
        seen[identity] = row
        merged[row.section].append(row)
    return merged


def consolidate_ligand_atomtypes(ligands: list[LigandFiles], output: Path) -> Path | None:
    """Merge/deduplicate ITP atomtypes and standalone PRMs into one safe include."""
    rewritten_itps: dict[Path, str] = {}
    rows: list[_ParameterRow] = []
    for ligand in ligands:
        rewritten, extracted, found = _split_itp_atomtypes(ligand.itp)
        if found and not extracted:
            raise ValidationError(f"Molecule ITP has an empty [ atomtypes ] section: {ligand.itp}")
        rewritten_itps[ligand.itp] = rewritten
        rows.extend(extracted)
    seen_prms: set[Path] = set()
    for ligand in ligands:
        if ligand.prm is None:
            continue
        prm = ligand.prm.resolve()
        if prm in seen_prms:
            continue
        seen_prms.add(prm)
        parsed = _parse_parameter_text(prm.read_text(encoding="utf-8", errors="replace"), prm)
        if not parsed:
            raise ValidationError(f"PRM contains no mergeable force-field parameters: {prm}")
        rows.extend(parsed)
    if not rows:
        return None
    merged = _merge_parameter_rows(rows)
    rendered: list[str] = ["; AutoGMX merged and conflict-checked molecule parameters"]
    for section in _PARAMETER_SECTION_ORDER:
        section_rows = merged[section]
        if section_rows:
            rendered.extend(("", f"[ {section} ]", *(row.text for row in section_rows)))
    manifests = {}
    for ligand in ligands:
        manifest_path = ligand.itp.parent / "parameter_manifest.json"
        if not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("files", {}).get("itp_sha256") != hashlib.sha256(ligand.itp.read_bytes()).hexdigest():
            raise ValidationError("SOLUTION_STALE_PARAMETER_CACHE: ITP changed before parameter consolidation")
        manifests[ligand.itp] = (manifest_path, manifest)
    # Mutate the source ITPs only after every PRM and cross-file conflict passed.
    for itp, rewritten in rewritten_itps.items():
        itp.write_text(rewritten, encoding="utf-8")
    output.write_text("\n".join(rendered).rstrip() + "\n", encoding="utf-8")
    for itp, (manifest_path, manifest) in manifests.items():
        manifest.setdefault("source_files", dict(manifest["files"]))
        manifest["files"]["itp_sha256"] = hashlib.sha256(itp.read_bytes()).hexdigest()
        import os
        manifest["installed_parameter_include"] = {
            "path": Path(os.path.relpath(output, itp.parent)).as_posix(),
            "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "transformation": "validated_atomtype_consolidation",
        }
        _atomic_json(manifest_path, manifest)
    return output


def install_ligand_in_topology(
    topol: Path, ligand: LigandFiles, *, molecule_count: int = 1,
) -> None:
    """Insert molecule includes at valid directive positions and add its count."""
    install_molecules_in_topology(topol, [(ligand, molecule_count)])


def install_ligands_in_topology(topol: Path, ligands: list[LigandFiles]) -> None:
    """Install multiple ligand definitions while keeping atomtypes before moleculetypes."""
    install_molecules_in_topology(topol, [(ligand, 1) for ligand in ligands])


def install_molecules_in_topology(
    topol: Path, molecules: list[tuple[LigandFiles, int]],
) -> None:
    """Install molecules with one merged parameter include before all moleculetypes."""
    files = [molecule for molecule, _count in molecules]
    molecule_names = [molecule.molecule_name for molecule in files]
    duplicates = sorted({name for name in molecule_names if molecule_names.count(name) > 1})
    if duplicates:
        raise ValidationError(
            "Selected components/co-solvent must use globally unique [ moleculetype ] names; "
            "duplicate name(s): " + ", ".join(duplicates)
        )
    if any(count < 0 for _molecule, count in molecules):
        raise ValidationError("Topology molecule count cannot be negative")
    text = topol.read_text(encoding="utf-8", errors="replace")
    forcefield_include = re.compile(r'(^\s*#include\s+"[^\n]*forcefield\.itp"\s*$)', re.M)
    if not forcefield_include.search(text):
        raise ValidationError("Cannot locate forcefield.itp include in generated topology")
    marker = re.search(r"^\s*\[\s*system\s*\]", text, re.M | re.I)
    if not marker:
        raise ValidationError("Cannot locate [ system ] in generated topology")
    if not re.search(r"^\s*\[\s*molecules\s*\]", text, re.M | re.I):
        raise ValidationError("Cannot locate [ molecules ] in generated topology")
    forbidden_itp_sections = {"defaults", *(_PARAMETER_SECTIONS - {"atomtypes"})}
    for molecule in files:
        itp_text = molecule.itp.read_text(encoding="utf-8", errors="replace")
        if any(
            re.search(rf"^\s*\[\s*{section}\s*\]", itp_text, re.M | re.I)
            for section in forbidden_itp_sections
        ):
            raise ValidationError(
                f"Molecule ITP contains force-field-level parameter sections after atomtype extraction: "
                f"{molecule.itp}. Move those sections into the single reviewed PRM include."
            )
    shared = consolidate_ligand_atomtypes(files, topol.parent / "ligand_atomtypes.itp")

    early_includes = [f'#include "{shared.name}"'] if shared else []
    if early_includes:
        text = forcefield_include.sub(r"\1\n" + "\n".join(early_includes), text, count=1)
        marker = re.search(r"^\s*\[\s*system\s*\]", text, re.M | re.I)
        assert marker is not None
    def include_name(path: Path) -> str:
        try:
            return path.resolve().relative_to(topol.parent.resolve()).as_posix()
        except ValueError as exc:
            raise ValidationError(
                f"Molecule ITP must be stored inside topology directory: {path}"
            ) from exc

    late_includes = "\n".join(
        f'#include "{include_name(molecule.itp)}"' for molecule in files
    )
    text = text[:marker.start()] + late_includes + "\n\n" + text[marker.start():]
    for molecule, count in molecules:
        text = text.rstrip() + f"\n{molecule.molecule_name:<20} {count}\n"
    topol.write_text(text, encoding="utf-8")


def build_topology(
    clean_pdb: Path, selected: list[Component], config: Mapping[str, Any],
    output_dir: Path, reports_dir: Path, runner: CommandRunner, gmx: str, *,
    ligand_cache_dir: Path | None = None,
    resolved_states: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Journal intent before topology generation touches formal outputs."""
    journal = TransactionJournal(output_dir.parent)
    outputs = [output_dir / "topol.top", output_dir / "complex.gro",
               output_dir / "topology_components.json"]
    with journal.run("topology", outputs=outputs,
                     scientific_identity=topology_scientific_identity(config)):
        result = _build_topology_impl(
            clean_pdb, selected, config, output_dir, reports_dir, runner, gmx,
            ligand_cache_dir=ligand_cache_dir, resolved_states=resolved_states,
        )
        journal.mark_outputs_ready(outputs)
        journal.commit(outputs=outputs)
        return result


def _build_topology_impl(
    clean_pdb: Path,
    selected: list[Component],
    config: Mapping[str, Any],
    output_dir: Path,
    reports_dir: Path,
    runner: CommandRunner,
    gmx: str,
    *,
    ligand_cache_dir: Path | None = None,
    resolved_states: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run pdb2gmx and merge all selected, independently parameterized components."""
    ordinary_hemes = [
        component.id for component in selected
        if set(component.residue_names) & HEME_RESIDUES
    ]
    if ordinary_hemes:
        raise ValidationError(
            "HEM/HEME/HEC cannot be parameterized as an ordinary ligand; "
            "configure the dedicated heme workflow first: " + ", ".join(ordinary_hemes)
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    atoms, refreshed = identify_pdb_components(clean_pdb)
    template_hemes = (
        [
            component for component in refreshed
            if component.kind == "cofactor"
            and set(component.residue_names) & HEME_RESIDUES
        ]
        if heme_template_directory(config) is not None else []
    )
    protonation = assess_protonation(config, atoms)
    write_protonation_report(protonation, reports_dir / "protonation.md")

    topol = output_dir / "topol.top"
    protein_gro = output_dir / "protein_processed.gro"
    forcefield = config.get("forcefield", {})
    ligand_files: list[tuple[Component, LigandFiles]] = []
    # Resolved chemical states, keyed by component id, so the topology metadata
    # downstream (system charge, ion planning, resume) can see the identity the
    # charge actually came from.
    resolved_state_by_component: dict[str, Any] = {}
    cache_root = Path(ligand_cache_dir or (reports_dir.parent / ".parameter_cache" / "ligands"))
    cache_root.mkdir(parents=True, exist_ok=True)
    parameterization_report = reports_dir / "ligand_parameterization.json"
    parameterization_audit: dict[str, Any] = {
        "schema_version": 1,
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "primary_ligand": (
            config.get("components", {}).get("primary_ligand")
            if isinstance(config.get("components"), Mapping) else None
        ),
        "ligands": [],
    }

    def write_parameterization_audit() -> None:
        parameterization_audit["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        parameterization_report.parent.mkdir(parents=True, exist_ok=True)
        parameterization_report.write_text(
            json.dumps(parameterization_audit, indent=2, ensure_ascii=False), encoding="utf-8",
        )

    original_ligands = [component for component in selected if component.kind not in POLYMER_TYPES]
    template_heme_ids = {component.id for component in template_hemes}
    refreshed_candidates = [
        component for component in refreshed
        if component.kind not in POLYMER_TYPES
        and component.kind not in {"water", "ion", "buffer/additive"}
        and component.id not in template_heme_ids
    ]
    if len(original_ligands) != len(refreshed_candidates):
        raise ValidationError("Selected non-polymer components changed during structure cleaning")
    # Component IDs are regenerated whenever a cleaned PDB is parsed.  Map by
    # stable molecular identity instead of assuming the parser's sort order,
    # otherwise per-ligand ITP files could be assigned to the wrong molecule
    # when the user intentionally changes role/order or selects many ligands.
    refreshed_ligands: list[Component] = []
    unmatched = list(refreshed_candidates)
    for original in original_ligands:
        exact = [
            candidate for candidate in unmatched
            if candidate.kind == original.kind
            and candidate.chain == original.chain
            and candidate.residue_names == original.residue_names
            and candidate.residue_ids == original.residue_ids
            and candidate.atom_count == original.atom_count
        ]
        if len(exact) != 1:
            raise ValidationError(
                f"Cannot map cleaned non-polymer component {original.id} unambiguously; "
                f"matched {len(exact)} candidates by chain/residue/atom identity"
            )
        refreshed_ligands.append(exact[0])
        unmatched.remove(exact[0])
    if original_ligands:
        polymer_components = [component for component in refreshed if component.kind in POLYMER_TYPES]
        pdb2gmx_input: Path | None = None
        if polymer_components:
            protein_pdb = output_dir / "protein.pdb"
            retained_waters = [component for component in refreshed if component.kind == "water"]
            write_selected_pdb(
                clean_pdb,
                [*polymer_components, *template_hemes, *retained_waters],
                protein_pdb,
            )
            pdb2gmx_input = protein_pdb
        else:
            # A pair of non-polymers is assembled from two independently
            # reviewed/imported (or ACPYPE-generated) molecule definitions.
            protein_gro.write_text(
                "AutoGMX non-polymer complex base\n0\n   0.00000   0.00000   0.00000\n",
                encoding="utf-8",
            )
            protein_forcefield = str(forcefield.get("protein"))
            topol.write_text(
                f'#include "{protein_forcefield}.ff/forcefield.itp"\n\n'
                "[ system ]\nAutoGMX selected non-polymer complex\n\n"
                "[ molecules ]\n; Compound             #mols\n",
                encoding="utf-8",
            )
        per_ligand = config.get("ligands", {})
        for number, (original, refreshed_component) in enumerate(zip(original_ligands, refreshed_ligands), 1):
            if original.atom_count != refreshed_component.atom_count:
                raise ValidationError(f"Component mapping changed for {original.id}: atom-count mismatch")
            stem = f"ligand_{number:03d}"
            ligand_pdb = output_dir / f"{stem}.pdb"
            write_selected_pdb(clean_pdb, [refreshed_component], ligand_pdb)
            ligand_cfg = dict(config.get("ligand", {}))
            override = per_ligand.get(original.id, {}) if isinstance(per_ligand, Mapping) else {}
            if isinstance(override, Mapping):
                ligand_cfg.update(override)
            molecule_basename = f"L{number:02d}"
            # The resolved chemical state is the chemistry truth for this
            # ligand.  It must exist BEFORE the cache lookup (V4 spec section
            # 42), so a changed state can never reuse an older ACPYPE topology.
            ligand_state = (resolved_states or {}).get(original.id)
            if ligand_state is None and str(
                ligand_cfg.get("parameterization", "import")
            ).lower() == "acpype":
                ligand_state = _resolve_ligand_state_for_build(
                    ligand_pdb, output_dir, ligand_cfg, config, runner,
                    molecule_basename=molecule_basename, number=number,
                )
            cache_key = _ligand_parameter_cache_key(
                ligand_pdb, ligand_cfg, config, molecule_basename, ligand_state,
            )
            cache_entry = cache_root / cache_key
            expected_charge_value = ligand_cfg.get("net_charge")
            expected_charge = (
                ligand_state.net_formal_charge if ligand_state is not None
                else int(expected_charge_value) if expected_charge_value is not None else None
            )
            prepared = _restore_cached_ligand(
                cache_entry, output_dir, stem, expected_charge,
            )
            reused = prepared is not None
            if prepared is None:
                try:
                    prepared = prepare_ligand(
                        ligand_pdb, config, output_dir, runner,
                        ligand_config=ligand_cfg, file_stem=stem,
                        molecule_basename=molecule_basename,
                        selected_state=ligand_state,
                    )
                    _store_cached_ligand(cache_entry, prepared)
                except Exception as exc:
                    parameterization_audit["ligands"].append({
                        "component_id": original.id,
                        "component_label": original.label,
                        "status": "FAIL",
                        "method": str(ligand_cfg.get("parameterization", "import")),
                        "cache_key": cache_key,
                        "chemical_state": (
                            ligand_state.fingerprint() if ligand_state is not None else None
                        ),
                        "input": file_fingerprints([ligand_pdb])[0],
                        "error": {"type": type(exc).__name__, "message": str(exc)},
                    })
                    write_parameterization_audit()
                    raise
            assert prepared is not None
            source_molecule_name = prepared.molecule_name
            prepared = rename_ligand_moleculetype(prepared, molecule_basename)
            if ligand_state is not None:
                resolved_state_by_component[original.id] = ligand_state
            parameterization_audit["ligands"].append({
                "component_id": original.id,
                "component_label": original.label,
                "status": "PASS",
                "method": str(ligand_cfg.get("parameterization", "import")),
                "cache_key": cache_key,
                "reused": reused,
                "source_molecule_name": source_molecule_name,
                "molecule_name": prepared.molecule_name,
                "residue_name": prepared.residue_name,
                "atom_count": prepared.atom_count,
                "net_charge": prepared.net_charge,
                "chemical_state": (
                    ligand_state.fingerprint() if ligand_state is not None else None
                ),
            })
            write_parameterization_audit()
            ligand_files.append((original, prepared))
    else:
        pdb2gmx_input = clean_pdb

    overrides = protonation.get("manual_overrides", {})
    if overrides and pdb2gmx_input is not None:
        pdb2gmx_input = apply_manual_overrides(
            pdb2gmx_input, output_dir / "pdb2gmx_fixed_states.pdb", overrides
        )
    if pdb2gmx_input is not None:
        local_heme_forcefield = install_heme_forcefield(config, output_dir)
        protein_forcefield = local_heme_forcefield or str(forcefield.get("protein"))
        command = [
            gmx, "pdb2gmx", "-f", str(pdb2gmx_input), "-o", protein_gro.name,
            "-p", topol.name, "-i", "posre.itp",
            "-ff", protein_forcefield, "-water", str(forcefield.get("water")), "-ignh",
        ]
        runner.run(
            command, cwd=output_dir, required_inputs=[pdb2gmx_input], expected_outputs=[protein_gro, topol]
        )

    solution_files, solution_topologies = _prepare_solution_components(
        config, output_dir, runner,
    )
    phosphate_buffer = prepare_phosphate_buffer(config, output_dir, runner)
    explicit_buffer_forms = prepare_explicit_buffer(config, output_dir, runner)
    auxiliary_molecules = list(solution_files)
    auxiliary_molecules.extend(phosphate_buffer)
    auxiliary_molecules.extend(item.files for item in explicit_buffer_forms)
    occupied_molecule_names = {
        item.molecule_name for _component, item in ligand_files
    }
    for auxiliary in auxiliary_molecules:
        if auxiliary.molecule_name in occupied_molecule_names:
            raise ValidationError(
                f"Solution molecule type conflicts with a selected component: "
                f"{auxiliary.molecule_name}"
            )
        occupied_molecule_names.add(auxiliary.molecule_name)

    complex_gro = output_dir / "complex.gro"
    if ligand_files:
        merge_gro_many(protein_gro, [item.gro for _component, item in ligand_files], complex_gro)
    else:
        shutil.copy2(protein_gro, complex_gro)
    topology_molecules = [(item, 1) for _component, item in ligand_files]
    topology_molecules.extend((item, 0) for item in auxiliary_molecules)
    if topology_molecules:
        install_molecules_in_topology(topol, topology_molecules)
    variable_restraint_files = enable_variable_position_restraints(topol)
    _title, polymer_atoms, _box = _gro_parts(protein_gro)
    next_atom = len(polymer_atoms) + 1
    ligand_metadata: list[dict[str, Any]] = []
    for component, ligand in ligand_files:
        state = resolved_state_by_component.get(component.id)
        ligand_metadata.append({
            "component_id": component.id,
            "component_label": component.label,
            "molecule_name": ligand.molecule_name,
            "residue_name": ligand.residue_name,
            "atom_count": ligand.atom_count,
            "atom_start": next_atom,
            "atom_end": next_atom + ligand.atom_count - 1,
            "net_charge": ligand.net_charge,
            # Chemistry identity behind the charge.  ``None`` means the ligand
            # is outside the standard resolved-state route (for example an
            # imported ITP), never "the state equals zero".
            "chemical_state_fingerprint": state.fingerprint() if state is not None else None,
            "chemical_state_mode": state.resolution_mode if state is not None else None,
            "chemical_state_target_ph": state.target_ph if state is not None else None,
            "chemical_state_smiles": state.canonical_smiles if state is not None else None,
            "chemical_state_route": state.route if state is not None else None,
        })
        next_atom += ligand.atom_count
    molecule_charges = parse_topology_molecule_charges(topol)
    component_charges = resolve_component_topology_charges(
        selected,
        molecule_charges,
        ligand_metadata,
        ignored_molecule_types=(
            [item.molecule_name for item in auxiliary_molecules]
        ),
    )
    attach_component_atom_ranges(component_charges, topol)
    state_continuity = _build_state_continuity_audit(
        ligand_metadata, component_charges, resolved_state_by_component,
    )
    if state_continuity.get("status") == "FAIL":
        raise ValidationError(
            "STATE_CONTINUITY_FAIL: resolved ligand state, ITP and topology "
            "charge disagree; refusing to continue (V4 spec section 65)."
        )

    # Canonical collection: 0, 1 or N additional molecular components.  The
    # legacy single ``solution_topology`` field is kept as a compatibility view
    # (first element or None) so old consumers keep working unchanged.
    solution_topology = solution_topologies[0] if solution_topologies else None
    phosphate_definition = phosphate_buffer_definition(config)
    explicit_definition = explicit_buffer_definition(config)
    explicit_form_config = {
        str(item["form_id"]): item for item in explicit_definition.get("forms", [])
    }
    buffer_topologies = [
        {
            "kind": "phosphate-buffer-form",
            "parameterization": phosphate_definition["parameterization"],
            "smiles": phosphate_definition["forms"].get(formula, {}).get("smiles"),
            "formula": formula,
            "species": species,
            "molecule_name": molecule.molecule_name,
            "residue_name": molecule.residue_name,
            "atom_count": molecule.atom_count,
            "net_charge": molecule.net_charge,
            "itp": molecule.itp.name,
            "gro": molecule.gro.name,
            "prm": molecule.prm.name if molecule.prm else None,
        }
        for (formula, species), molecule in zip(
            (("KH2PO4", "H2PO4-"), ("K2HPO4", "HPO4^2-")),
            phosphate_buffer,
        )
    ]
    buffer_topologies.extend({
        "kind": "explicit-buffer-form",
        "parameterization": explicit_definition["parameterization"],
        "smiles": explicit_form_config.get(item.form_id, {}).get("smiles"),
        "form_id": item.form_id,
        "label": item.label,
        "fraction": item.fraction,
        "formal_charge": item.formal_charge,
        "molecule_name": item.files.molecule_name,
        "residue_name": item.files.residue_name,
        "atom_count": item.files.atom_count,
        "net_charge": item.files.net_charge,
        "itp": item.files.itp.name,
        "gro": item.files.gro.name,
        "prm": item.files.prm.name if item.files.prm else None,
    } for item in explicit_buffer_forms)

    buffer_parameterization_report = None
    if buffer_topologies:
        buffer_parameterization_report = reports_dir / "buffer_parameterization.json"
        buffer_parameterization_report.write_text(json.dumps({
            "schema_version": 1,
            "warning": (
                "ACPYPE/GAFF2 outputs are automatically generated candidate parameters, not "
                "experimental validation. Review inorganic and highly charged forms carefully."
            ),
            "forms": [
                {
                    **item,
                    "generated": item["parameterization"] == "acpype",
                    "itp": str(output_dir / str(item["itp"])),
                    "gro": str(output_dir / str(item["gro"])),
                    "prm": str(output_dir / str(item["prm"])) if item.get("prm") else None,
                }
                for item in buffer_topologies
            ],
        }, indent=2, ensure_ascii=False), encoding="utf-8")

    forcefield_info = output_dir / "forcefield_info.txt"
    forcefield_info.write_text(
        f"protein_forcefield={forcefield.get('protein')}\n"
        f"local_heme_forcefield={heme_template_directory(config) or ''}\n"
        f"water_model={forcefield.get('water')}\n"
        f"ligand_forcefield={forcefield.get('ligand')}\n"
        "ligand_molecules=" + ",".join(item.molecule_name for _component, item in ligand_files) + "\n"
        + f"solution_molecule={','.join(item['molecule_name'] for item in solution_topologies)}\n"
        + f"solution_molecule_kind={','.join(item['kind'] for item in solution_topologies)}\n"
        + "buffer_molecules="
        + ",".join(item["molecule_name"] for item in buffer_topologies)
        + "\n",
        encoding="utf-8",
    )
    dependencies = local_topology_dependencies(topol)
    topology_components = {
        "schema_version": 4,
        "scientific_identity": topology_scientific_identity(config),
        "ligands": ligand_metadata,
        "molecule_charges": molecule_charges,
        "component_charges": component_charges,
        "state_continuity": state_continuity,
        "protonation": protonation,
        "embedded_hemes": [component.as_dict() for component in template_hemes],
        "solution_topology": solution_topology,
        "solution_topologies": solution_topologies,
        "buffer_topologies": buffer_topologies,
        "buffer_parameterization_report": (
            str(buffer_parameterization_report) if buffer_parameterization_report else None
        ),
        "variable_position_restraint_files": variable_restraint_files,
        "topology_dependencies": dependencies,
    }
    topology_components["artifact_scientific_identity"] = artifact_scientific_identity(
        topology_components["scientific_identity"],
        {"prepared_structure": file_fingerprints([clean_pdb]),
         "ligands": ligand_metadata, "solution_components": solution_topologies,
         "parameters": file_fingerprints([output_dir / item for item in dependencies]),
         "component_manifests": [json.loads((output_dir / item["parameter_manifest"]).read_text(encoding="utf-8"))
                                 for item in solution_topologies]},
    )
    _atomic_json(output_dir / "topology_components.json", topology_components)
    return {
        "schema_version": 4,
        "scientific_identity": topology_components["scientific_identity"],
        "artifact_scientific_identity": topology_components["artifact_scientific_identity"],
        "topology": str(topol),
        "coordinates": str(complex_gro),
        "ligand": ligand_metadata[0] if ligand_metadata else None,
        "ligands": ligand_metadata,
        "molecule_charges": molecule_charges,
        "component_charges": component_charges,
        "state_continuity": state_continuity,
        "protonation": protonation,
        "embedded_hemes": [component.as_dict() for component in template_hemes],
        "solution_topology": solution_topology,
        "solution_topologies": solution_topologies,
        "buffer_topologies": buffer_topologies,
        "buffer_parameterization_report": (
            str(buffer_parameterization_report) if buffer_parameterization_report else None
        ),
        "variable_position_restraint_files": variable_restraint_files,
        "topology_dependencies": dependencies,
    }
