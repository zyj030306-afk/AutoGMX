"""High-level prepare/run/analyze/report operations."""

from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
from decimal import Decimal, InvalidOperation
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Mapping

from analysis.pipeline import analyze_project, _publication_transaction
from analysis.artifact_manifest import (
    ArtifactManifest, ArtifactManifestWriter, FINAL_REPORT_CONTROL_PATHS,
    atomic_write_bytes, atomic_write_json, publish_manifest_revision,
)
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.publication_transaction import _diagnostic
from analysis.provenance import RunProvenance, canonical_json, digest_json
from analysis.report_consistency import (
    ReportRenderTrace, RenderedResult, validate_report_consistency,
    ReportConsistencyReport, ConsistencyIssue,
)
from analysis.result_model import AnalysisStatus, AnalysisWarning, FrameSamplingMetadata

from .benchmark import benchmark_mdrun
from .box_selection import compare_box_candidates, measure_box_candidates, write_box_comparison
from .checks import CheckRecordStore
from .checkpoint import CheckpointStore, file_fingerprints
from .control import stop_request_path
from .crash_recovery import (
    RecoveryClassification,
    TopologyRecoveryDecision,
    canonical_topology_metadata,
    classify_topology_recovery,
    first_value_difference,
    write_topology_recovery_report,
)
from .charge import write_component_charge_outputs
from .components import identify_components
from .config import (
    PROTEIN_FORCEFIELD_FAMILIES,
    primary_ligand_id,
    selected_component_ids,
    selected_component_role_lists,
    has_multicomponent_solution_schema,
    solution_recipe_definition,
    solution_definition,
)
from .cosolvent import COSOLVENT_CHARGE_TOLERANCE_E
from .environment import (
    find_gromacs_topology_entry,
    gromacs_topology_search_dirs,
    inspect_environment,
    write_environment_report,
)
from .errors import ValidationError
from .heme import (
    active_qmmm_center,
    embedded_heme_components,
    evaluate_heme_workflow,
    heme_input_files,
    heme_template_directory,
)
from .heme_qmmm import load_qmmm_bundle, qmmm_complete_base_bundle, run_qmmm_bundle
from .heme_runner import completed_mcpb_bundle, run_heme_routes
from .ligand import ACPYPE_REQUIRED_COMMANDS, parse_gro_atom_names, validate_ligand_files
from .md_planning import build_md_execution_plan, write_md_execution_plan
from .project_manifest import write_software_versions
from .molecular_ions import MOLECULAR_ION_CHARGE_TOLERANCE_E, is_reviewed_molecular_ion
from .phosphate_buffer import (
    phosphate_buffer_input_files,
    validate_phosphate_buffer_config,
)
from .explicit_buffer import explicit_buffer_input_files, validate_explicit_buffer_config
from .reporting import generate_report
from .resume import RecoveryReport
from .quantum import run_substrate_qm
from .runner import CommandRunner
from .simulation import production_files, run_simulations
from .solvent_selection import (
    append_gromacs_command_evidence,
    recommend_solvent_plan,
    write_solvent_selection_report,
)
from .structure import (
    blocking_structure_issues,
    ensure_pdb,
    find_components_by_id,
    validate_structure,
    write_selected_pdb,
    write_validation_report,
)
from .structure_repair import repair_pdb_structure
from .system_builder import build_system, water_coordinate_box
from .topology import build_topology, local_topology_dependencies
from .state_machine.compiler import materialize_workflow


PROJECT_DIRS = [
    "config", "input", "01_structure", "02_topology", "03_box", "04_solvation", "05_ions",
    "06_em", "07_heating", "07_nvt", "08_npt", "09_md",
    "analysis/processed", "analysis/rmsd",
    "analysis/rmsf", "analysis/gyration", "analysis/hbond", "analysis/distance", "analysis/sasa",
    "analysis/secondary_structure", "analysis/clustering", "analysis/pca", "analysis/contacts",
    "analysis/free_energy", "analysis/free_energy_landscape", "analysis/dccm", "plots", "reports", "logs",
    "analysis/qm",
]


def _files_have_identical_content(left: Path, right: Path) -> bool:
    """Return true only for two present, byte-identical stage artifacts."""
    left_record, right_record = file_fingerprints([left, right])
    return bool(
        not left_record.get("missing")
        and not right_record.get("missing")
        and left_record.get("size") == right_record.get("size")
        and left_record.get("sha256") == right_record.get("sha256")
    )


def _pdb_structural_records(path: Path) -> tuple[str, ...]:
    """Return only PDB records that affect selected structure/topology content."""
    records: list[str] = []
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        name = raw[0:6].strip().upper()
        if name in {"ATOM", "HETATM", "ANISOU", "SIGATM", "SIGUIJ", "CRYST1"}:
            records.append(raw.rstrip())
        elif name == "TER":
            # Serial/residue annotations on TER are optional presentation data;
            # its position in this sequence still preserves every chain break.
            records.append("TER")
        elif name == "CONECT":
            try:
                serials = tuple(
                    int(raw[position:position + 5])
                    for position in range(6, len(raw), 5)
                    if raw[position:position + 5].strip()
                )
            except ValueError:
                records.append(raw.rstrip())
            else:
                records.append("CONECT:" + ",".join(str(item) for item in serials))
        elif name in {"MODEL", "ENDMDL"}:
            records.append(raw.rstrip())
    return tuple(records)


def _structure_files_match(left: Path, right: Path) -> tuple[bool, str]:
    """Allow PDB provenance-text drift, never atom/coordinate/connectivity drift."""
    if _files_have_identical_content(left, right):
        return True, "byte-identical"
    if left.suffix.lower() == ".pdb" and right.suffix.lower() == ".pdb":
        left_records = _pdb_structural_records(left)
        right_records = _pdb_structural_records(right)
        if left_records and left_records == right_records:
            return True, "identical structural PDB records; provenance text differs"
    return False, "structural content differs"


def _ensure_resumable_input_conversion(
    root: Path,
    input_path: Path,
    prepared_pdb: Path,
    runner: CommandRunner,
    gmx: str,
    checkpoints: CheckpointStore,
    recovery: RecoveryReport,
) -> None:
    """Create or safely adopt the deterministic converted project input."""
    if checkpoints.is_complete(
        "input_conversion", [prepared_pdb], inputs=[input_path],
    ):
        return
    if not prepared_pdb.exists():
        ensure_pdb(input_path, prepared_pdb, runner, gmx)
        checkpoints.complete("input_conversion", [prepared_pdb], inputs=[input_path])
        recovery.record(
            "input_conversion", "created", "converted input was absent",
            files=[prepared_pdb],
        )
        return

    staging_root = root / ".staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="input_conversion_recovery_", dir=staging_root) as temporary:
        expected = Path(temporary) / "complex_input.pdb"
        ensure_pdb(input_path, expected, runner, gmx)
        identical = _files_have_identical_content(prepared_pdb, expected)
    if not identical:
        recovery.record(
            "input_conversion", "blocked",
            "existing output differs from a fresh conversion of the current input",
            files=[prepared_pdb, input_path],
        )
        raise ValidationError(
            "Refusing to overwrite untracked converted input because its content does not "
            f"match the current source: {prepared_pdb}"
        )
    checkpoints.adopt_existing(
        "input_conversion", [prepared_pdb], inputs=[input_path],
        validated_by="byte-identical staged input conversion",
        evidence={"comparison": "size+sha256"},
    )
    recovery.record(
        "input_conversion", "recovered", "byte-identical staged conversion",
        files=[prepared_pdb],
    )


def _topology_outputs(directory: Path) -> tuple[list[Path], dict[str, Any]]:
    """Return a topology tree declared by its metadata without path traversal."""
    directory = Path(directory).resolve()
    metadata_path = directory / "topology_components.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Invalid topology metadata: {metadata_path}") from exc
    if not isinstance(metadata, Mapping):
        raise ValidationError(f"Topology metadata is not a mapping: {metadata_path}")
    dependencies = metadata.get("topology_dependencies")
    if not isinstance(dependencies, list):
        raise ValidationError(f"Topology metadata has no dependency list: {metadata_path}")
    names: list[str] = ["topol.top", "complex.gro", "topology_components.json"]
    for raw in dependencies:
        if not isinstance(raw, str) or not raw.strip():
            raise ValidationError(f"Invalid topology dependency path: {raw!r}")
        candidate = Path(str(raw))
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ValidationError(f"Unsafe topology dependency path: {raw}")
        names.append(candidate.as_posix())
    outputs = list(dict.fromkeys(directory / name for name in names))
    return outputs, metadata


def _normalized_topology_metadata(
    value: Any, *, topology_root: Path, project_root: Path,
) -> Any:
    """Normalize only run-location prefixes in deterministic topology metadata."""
    if isinstance(value, dict):
        return {
            key: _normalized_topology_metadata(
                item, topology_root=topology_root, project_root=project_root,
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _normalized_topology_metadata(
                item, topology_root=topology_root, project_root=project_root,
            )
            for item in value
        ]
    if isinstance(value, str):
        text = value.replace("\\", "/")
        roots = (
            (str(topology_root.resolve()).replace("\\", "/"), "${TOPOLOGY}"),
            (str(project_root.resolve()).replace("\\", "/"), "${PROJECT}"),
        )
        for prefix, token in roots:
            if text == prefix or text.startswith(prefix + "/"):
                text = token + text[len(prefix):]
        return text
    return value


_TOPOLOGY_NONSCIENTIFIC_KEYS = {
    "component_label", "label", "warning", "warnings",
    "uncertainty_basis", "chemical_state_uncertainty", "source", "status",
    "buffer_parameterization_report",
}
_NUMBER_TOKEN = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def _scientific_topology_metadata(
    value: Any, *, topology_root: Path, project_root: Path,
) -> Any:
    """Project topology metadata onto fields that affect the installed system."""
    return canonical_topology_metadata(
        value,
        topology_root=topology_root,
        project_root=project_root,
        scientific_only=True,
    )


def _canonical_number(token: str) -> str:
    if not _NUMBER_TOKEN.fullmatch(token):
        return token
    try:
        value = Decimal(token)
    except InvalidOperation:
        return token
    if not value.is_finite():
        return token
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def _canonical_gromacs_topology(path: Path) -> tuple[tuple[str, ...], ...]:
    """Canonicalize semantic GROMACS statements while discarding comments."""
    statements: list[tuple[str, ...]] = []
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        header = re.fullmatch(r"\[\s*([^]]+?)\s*\]", line)
        if header:
            statements.append(("section", header.group(1).strip().lower()))
            continue
        include = re.fullmatch(r'#\s*include\s+["<]([^">]+)[">]', line, flags=re.I)
        if include:
            statements.append(("include", include.group(1).replace("\\", "/")))
            continue
        tokens = tuple(_canonical_number(token) for token in line.split())
        statements.append(tokens)
    return tuple(statements)


def _canonical_gro(path: Path) -> tuple[tuple[Any, ...], ...]:
    """Compare GRO atoms, coordinates, optional velocities and box, not title text."""
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) < 3:
        raise ValidationError(f"Malformed GRO file: {path}")
    try:
        count = int(lines[1].strip())
    except ValueError as exc:
        raise ValidationError(f"Malformed GRO atom count: {path}") from exc
    if len(lines) < count + 3:
        raise ValidationError(f"Truncated GRO file: {path}")
    records: list[tuple[Any, ...]] = []
    for raw in lines[2:2 + count]:
        padded = raw.ljust(20)
        try:
            identity = (
                int(padded[0:5]), padded[5:10].strip(), padded[10:15].strip(),
                int(padded[15:20]),
            )
            values = tuple(_canonical_number(token) for token in padded[20:].split())
        except ValueError as exc:
            raise ValidationError(f"Malformed GRO atom record in {path}: {raw}") from exc
        records.append((*identity, *values))
    records.append(("box", *(_canonical_number(token) for token in lines[2 + count].split())))
    return tuple(records)


def _topology_artifacts_match(actual: Path, staged: Path) -> bool:
    suffix = actual.suffix.lower()
    if suffix in {".top", ".itp", ".prm"}:
        return _canonical_gromacs_topology(actual) == _canonical_gromacs_topology(staged)
    if suffix == ".gro":
        return _canonical_gro(actual) == _canonical_gro(staged)
    return _files_have_identical_content(actual, staged)


_DYNAMIC_SYSTEM_MOLECULES = {
    "SOL", "NA", "K", "LI", "CS", "CL", "BR", "I", "MG", "CA", "ZN",
}


def _dynamic_molecule_names(*metadata_records: Mapping[str, Any]) -> set[str]:
    names = set(_DYNAMIC_SYSTEM_MOLECULES)
    for metadata in metadata_records:
        solution = metadata.get("solution_topology")
        if isinstance(solution, Mapping) and solution.get("molecule_name"):
            names.add(str(solution["molecule_name"]))
        # Multi-component solutions publish a collection.  Component molecule
        # rows are materialized during insertion and their counts can differ
        # between a staged dry-run and an already-adopted production topology;
        # compare their scientific component files/metadata separately instead
        # of treating the dynamic molecule count as a topology conflict.
        solutions = metadata.get("solution_topologies")
        if isinstance(solutions, (list, tuple)):
            names.update(
                str(item["molecule_name"])
                for item in solutions
                if isinstance(item, Mapping) and item.get("molecule_name")
            )
        buffers = metadata.get("buffer_topologies")
        if isinstance(buffers, list):
            names.update(
                str(item["molecule_name"])
                for item in buffers
                if isinstance(item, Mapping) and item.get("molecule_name")
            )
    return names


def _canonical_root_topology(
    path: Path, *, dynamic_molecules: set[str],
) -> tuple[tuple[str, ...], ...]:
    """Ignore root-TOP display text and reviewed post-build molecule rows."""
    result: list[tuple[str, ...]] = []
    section = ""
    for statement in _canonical_gromacs_topology(path):
        if statement and statement[0] == "section":
            section = statement[1]
            result.append(statement)
            continue
        # ``[ system ]`` contains only the free-text title written to the TPR.
        # pdb2gmx commonly writes ``Protein`` while gmx solvate changes it to
        # ``Protein in water``.  It has no atoms, parameters or molecule counts.
        if section == "system":
            continue
        if section == "molecules" and statement and statement[0] in dynamic_molecules:
            continue
        result.append(statement)
    return tuple(result)


def _first_value_difference(left: Any, right: Any, path: str = "$.") -> dict[str, Any] | None:
    return first_value_difference(left, right, path)


def _write_topology_recovery_diff(
    actual_dir: Path,
    staged_dir: Path,
    mismatches: list[str],
    output: Path,
) -> Path:
    """Write the first scientific difference for every rejected artifact."""
    details: list[dict[str, Any]] = []
    try:
        actual_metadata = json.loads(
            (Path(actual_dir) / "topology_components.json").read_text(encoding="utf-8")
        )
        staged_metadata = json.loads(
            (Path(staged_dir) / "topology_components.json").read_text(encoding="utf-8")
        )
        dynamic_molecules = _dynamic_molecule_names(actual_metadata, staged_metadata)
    except (OSError, json.JSONDecodeError):
        dynamic_molecules = set(_DYNAMIC_SYSTEM_MOLECULES)
    for name in mismatches:
        actual = Path(actual_dir) / name
        staged = Path(staged_dir) / name
        row: dict[str, Any] = {"file": name}
        try:
            if name == "topology_components.json":
                old = _scientific_topology_metadata(
                    json.loads(actual.read_text(encoding="utf-8")),
                    topology_root=Path(actual_dir), project_root=Path(actual_dir).parent,
                )
                new = _scientific_topology_metadata(
                    json.loads(staged.read_text(encoding="utf-8")),
                    topology_root=Path(staged_dir), project_root=Path(actual_dir).parent,
                )
            elif name == "topol.top":
                old = _canonical_root_topology(
                    actual, dynamic_molecules=dynamic_molecules,
                )
                new = _canonical_root_topology(
                    staged, dynamic_molecules=dynamic_molecules,
                )
            elif actual.suffix.lower() in {".top", ".itp", ".prm"}:
                old = _canonical_gromacs_topology(actual)
                new = _canonical_gromacs_topology(staged)
            elif actual.suffix.lower() == ".gro":
                old = _canonical_gro(actual)
                new = _canonical_gro(staged)
            else:
                old = file_fingerprints([actual])[0]
                new = file_fingerprints([staged])[0]
            row["first_scientific_difference"] = _first_value_difference(old, new)
        except (OSError, ValueError, ValidationError, json.JSONDecodeError) as exc:
            row["comparison_error"] = f"{type(exc).__name__}: {exc}"
        details.append(row)
    payload = {
        "schema_version": 1,
        "policy": (
            "Comments, whitespace, path roots, display labels and equivalent numeric formats are ignored; "
            "GROMACS sections/tokens/parameters, GRO atoms/coordinates/box and scientific metadata must match."
        ),
        "mismatches": details,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(output, payload)
    return output


def _classify_topology_trees(
    actual_dir: Path, staged_dir: Path,
) -> tuple[list[Path], list[str], TopologyRecoveryDecision]:
    """Classify every declared artifact without modifying either topology tree."""
    actual_dir = Path(actual_dir).resolve()
    staged_dir = Path(staged_dir).resolve()
    try:
        actual_outputs, actual_metadata = _topology_outputs(actual_dir)
        staged_outputs, staged_metadata = _topology_outputs(staged_dir)
    except ValidationError as exc:
        decision = classify_topology_recovery(
            {}, {},
            actual_topology_root=actual_dir,
            rebuilt_topology_root=staged_dir,
            comparison_error=f"{type(exc).__name__}: {exc}",
        )
        return [], [], decision
    actual_by_name = {
        path.relative_to(actual_dir).as_posix(): path
        for path in actual_outputs
    }
    staged_by_name = {
        path.relative_to(staged_dir).as_posix(): path
        for path in staged_outputs
    }
    dynamic_molecules = _dynamic_molecule_names(actual_metadata, staged_metadata)
    mismatches = sorted(set(actual_by_name) ^ set(staged_by_name))
    try:
        for name in sorted(set(actual_by_name) & set(staged_by_name)):
            if name == "topology_components.json":
                continue
            if name == "topol.top":
                if _canonical_root_topology(
                    actual_by_name[name], dynamic_molecules=dynamic_molecules,
                ) != _canonical_root_topology(
                    staged_by_name[name], dynamic_molecules=dynamic_molecules,
                ):
                    mismatches.append(name)
            elif not _topology_artifacts_match(actual_by_name[name], staged_by_name[name]):
                mismatches.append(name)
        declared = set(str(item) for item in actual_metadata["topology_dependencies"])
        discovered = set(local_topology_dependencies(actual_dir / "topol.top"))
        if declared != discovered:
            mismatches.append("topology dependency graph")
    except (OSError, KeyError, TypeError, ValueError, ValidationError) as exc:
        decision = classify_topology_recovery(
            actual_metadata,
            staged_metadata,
            actual_topology_root=actual_dir,
            rebuilt_topology_root=staged_dir,
            artifact_mismatches=mismatches,
            comparison_error=f"{type(exc).__name__}: {exc}",
        )
        return actual_outputs, sorted(set(mismatches)), decision
    decision = classify_topology_recovery(
        actual_metadata,
        staged_metadata,
        actual_topology_root=actual_dir,
        rebuilt_topology_root=staged_dir,
        rebuilt_project_root=actual_dir.parent,
        artifact_mismatches=mismatches,
    )
    if (
        decision.classification is RecoveryClassification.SCIENTIFIC_DIFFERENCE
        and decision.first_scientific_difference is not None
    ):
        mismatches.append("topology_components.json")
    return actual_outputs, sorted(set(mismatches)), decision


def _compare_topology_trees(
    actual_dir: Path, staged_dir: Path,
) -> tuple[list[Path], list[str]]:
    """Compatibility wrapper returning artifacts and scientific mismatches."""
    outputs, mismatches, decision = _classify_topology_trees(actual_dir, staged_dir)
    if decision.classification is RecoveryClassification.UNRESOLVED:
        raise ValidationError(decision.error or decision.reason)
    return outputs, mismatches


def _adopt_staged_base_topology(
    actual_dir: Path,
    staged_dir: Path,
    checkpoints: CheckpointStore,
    recovery: RecoveryReport,
) -> Path:
    """Preserve the validated pre-solvation root topology before staging is removed."""
    actual_dir = Path(actual_dir)
    staged_dir = Path(staged_dir)
    actual_metadata_path = actual_dir / "topology_components.json"
    staged_metadata_path = staged_dir / "topology_components.json"
    actual_metadata = json.loads(actual_metadata_path.read_text(encoding="utf-8"))
    staged_metadata = json.loads(staged_metadata_path.read_text(encoding="utf-8"))
    dynamic_molecules = _dynamic_molecule_names(actual_metadata, staged_metadata)
    staged_topology = staged_dir / "topol.top"
    base_topology = actual_dir / "topol_before_solvation.top"
    if base_topology.is_file() and _canonical_root_topology(
        base_topology, dynamic_molecules=dynamic_molecules,
    ) != _canonical_root_topology(
        staged_topology, dynamic_molecules=dynamic_molecules,
    ):
        raise ValidationError(
            "Existing 02_topology/topol_before_solvation.top does not match the "
            "validated staged topology; it was preserved."
        )
    if not base_topology.is_file():
        shutil.copy2(staged_topology, base_topology)
    base_inputs = [actual_dir / "complex.gro", actual_metadata_path]
    checkpoints.adopt_existing(
        "topology_before_solvation",
        [base_topology],
        inputs=base_inputs,
        validated_by="scientifically equivalent staged pre-solvation topology",
        evidence={
            "ignored_only": (
                "[ system ] display title and reviewed post-build solvent/ion/buffer counts"
            ),
        },
    )
    recovery.record(
        "topology_before_solvation",
        "recovered",
        "saved the validated staged root topology before deleting the recovery workspace",
        files=[base_topology],
    )
    return base_topology


def _validate_component_roles(
    selected: list[Any], config: Mapping[str, Any], *, allow_ligand_only: bool = False,
) -> dict[str, list[str]]:
    """Validate every Protein/Receptor and Ligand role assignment."""
    roles = selected_component_role_lists(config)
    by_id = {component.id: component for component in selected}
    components_cfg = config.get("components", {})
    component_mode = str(
        components_cfg.get("mode") or "" if isinstance(components_cfg, Mapping) else ""
    )
    ligand_topology_only = (
        allow_ligand_only
        and
        component_mode == "ligand-topology"
        and not roles["proteins"]
        and bool(roles["ligands"])
    )
    if not roles["proteins"] and not ligand_topology_only:
        raise ValidationError("The Protein/Receptor column must select at least one component")
    invalid_proteins = [
        identifier for identifier in roles["proteins"]
        if identifier not in by_id or by_id[identifier].kind not in {"protein", "nucleic acid"}
    ]
    if invalid_proteins:
        raise ValidationError(
            "Every Protein/Receptor selection must be a protein or nucleic-acid component: "
            + ", ".join(invalid_proteins)
        )
    missing_ligands = [identifier for identifier in roles["ligands"] if identifier not in by_id]
    if missing_ligands:
        raise ValidationError(
            "Configured Ligand components are not among selected MD components: "
            + ", ".join(missing_ligands)
        )
    overlap = set(roles["proteins"]) & set(roles["ligands"])
    if overlap:
        raise ValidationError("Protein and Ligand roles overlap: " + ", ".join(sorted(overlap)))
    primary = primary_ligand_id(config)
    if roles["ligands"] and primary not in roles["ligands"]:
        raise ValidationError("The primary ligand must be one of the selected Ligand components")
    candidate_ligands = [
        by_id[identifier]
        for identifier in roles["ligands"]
        if identifier in by_id and by_id[identifier].kind == "small-molecule ligand"
    ]
    allow_multiple = bool(
        components_cfg.get("allow_multiple_ligands", False)
        if isinstance(components_cfg, Mapping) else False
    )
    if len(candidate_ligands) > 1 and not allow_multiple:
        raise ValidationError(
            "Multiple candidate small-molecule ligands were selected for one MD system: "
            + ", ".join(component.id for component in candidate_ligands)
            + ". Choose one final primary ligand for an independent simulation, or explicitly enable "
            "components.allow_multiple_ligands only for a real multi-ligand complex."
        )
    return roles


def _select_structural_waters(
    atoms: list[Any], components: list[Any], selected: list[Any], config: Mapping[str, Any],
) -> tuple[list[Any], dict[str, Any]]:
    """Apply the audited structural-water policy to coordinate components."""
    special = config.get("environment", {}).get("special_components", {})
    special = special if isinstance(special, Mapping) else {}
    mode = str(special.get("structural_water") or "remove")
    cutoff_nm = float(special.get("structural_water_cutoff_nm", 0.5) or 0.5)
    waters = [component for component in components if component.kind == "water"]
    retained: list[Any] = []
    atom_by_index = {atom.source_index: atom for atom in atoms}
    primary = primary_ligand_id(config)
    references = [component for component in selected if component.id == primary]
    if not references:
        references = list(selected)
    reference_atoms = [
        atom_by_index[index]
        for component in references for index in component.atom_indices
        if index in atom_by_index
    ]
    rows: list[dict[str, Any]] = []
    for water in waters:
        water_atoms = [atom_by_index[index] for index in water.atom_indices if index in atom_by_index]
        minimum_nm: float | None = None
        if water_atoms and reference_atoms:
            minimum_angstrom = min(
                math.sqrt(
                    (water_atom.x - reference_atom.x) ** 2
                    + (water_atom.y - reference_atom.y) ** 2
                    + (water_atom.z - reference_atom.z) ** 2
                )
                for water_atom in water_atoms for reference_atom in reference_atoms
            )
            minimum_nm = minimum_angstrom / 10.0
        keep = mode in {"keep", "review-retain"} or (
            mode == "keep-active-site"
            and minimum_nm is not None and minimum_nm <= cutoff_nm
        )
        if keep:
            retained.append(water)
        rows.append({
            "component_id": water.id,
            "label": water.label,
            "minimum_reference_distance_nm": minimum_nm,
            "retained": keep,
            "policy": mode,
        })
    return retained, {
        "schema_version": 1,
        "policy": mode,
        "cutoff_nm": cutoff_nm,
        "reference_components": [component.id for component in references],
        "detected": len(waters),
        "retained": len(retained),
        "waters": rows,
        "note": (
            "Distances are measured from input coordinates. Retained waters are rebuilt/validated "
            "by pdb2gmx with the selected water model; retention is not proof of functional relevance."
        ),
    }


def project_root(config: Mapping[str, Any]) -> Path:
    return Path(str(config.get("project", {}).get("output_directory"))).resolve()


def initialize_directories(root: Path) -> None:
    """Create the stable result tree without removing anything."""
    for name in PROJECT_DIRS:
        (root / name).mkdir(parents=True, exist_ok=True)


def _set_workflow_nodes(
    root: Path, node_ids: list[str], status: str, detail: str,
) -> None:
    """Best-effort bridge while legacy pipeline stages migrate to the DAG."""
    try:
        from .state_machine.store import WorkflowStore

        store = WorkflowStore(root)
        state = store.read_state()
        for node_id in node_ids:
            if node_id in state.get("nodes", {}):
                store.transition(node_id, status, detail=detail, force=True)
    except Exception:
        # Legacy CLI output remains usable if a state file needs repair on the
        # next open; the scientific operation must not be hidden or discarded.
        pass


def _validation_input_paths(config: Mapping[str, Any]) -> list[Path]:
    """Return every user-supplied file whose content affects preflight."""
    paths: list[Path] = [Path(str(config["project"]["input_structure"]))]
    sources: list[Mapping[str, Any]] = []
    if isinstance(config.get("ligand"), Mapping):
        sources.append(config["ligand"])
    if isinstance(config.get("ligands"), Mapping):
        sources.extend(
            item for item in config["ligands"].values() if isinstance(item, Mapping)
        )
    if has_multicomponent_solution_schema(config):
        # Canonical recipes may contain several independently reviewed
        # component references.  Do not collapse them into the legacy single
        # ``environment.solution`` slot (which intentionally raises for a
        # multi-component declaration).
        recipe = solution_recipe_definition(config)
        for request in recipe.solvents.cosolvents:
            if request.topology_reference:
                sources.append({"itp": request.topology_reference})
    else:
        solution = solution_definition(config)
        if isinstance(solution, Mapping):
            sources.append(solution)
    for source in sources:
        for key in ("itp", "gro", "prm", "top"):
            value = str(source.get(key) or "").strip()
            if value:
                path = Path(value)
                if path not in paths:
                    paths.append(path)
    paths.extend(path for path in heme_input_files(config) if path not in paths)
    paths.extend(path for path in phosphate_buffer_input_files(config) if path not in paths)
    paths.extend(path for path in explicit_buffer_input_files(config) if path not in paths)
    return paths


def create_runtime(
    config: Mapping[str, Any],
    *,
    require_gmx: bool = True,
    environment_override: Mapping[str, Any] | None = None,
) -> tuple[Path, CommandRunner, CheckpointStore, dict[str, Any]]:
    """Initialize logging, runner, checkpoints and dependency metadata."""
    from .md_restart import assert_restart_ready

    root = project_root(config)
    assert_restart_ready(root)
    initialize_directories(root)
    # The project lock publishes generation identity while a workflow owns the
    # project.  Keep these attributes optional for legacy callers that create
    # a runner outside the lock, but make them available to mdrun builders.
    run_id = None
    project_id = None
    execution_id = None
    try:
        active = json.loads((root / ".autogmx-control" / "active.json").read_text(encoding="utf-8"))
        if isinstance(active, Mapping):
            run_id = active.get("run_id")
            project_id = active.get("project_id")
            execution_id = active.get("execution_id")
    except (OSError, ValueError, TypeError):
        pass
    runner = CommandRunner(
        root / "logs",
        stop_file=stop_request_path(root, "workflow"),
        resume=True,
        run_id=str(run_id) if run_id else None,
        project_id=str(project_id) if project_id else None,
        execution_id=str(execution_id) if execution_id else None,
    )
    checkpoints = CheckpointStore(root, config)
    environment = (
        dict(environment_override)
        if environment_override is not None
        else inspect_environment(
            runner, str(config.get("hardware", {}).get("gmx_executable") or "") or None,
            require_gmx=require_gmx, config=config,
        )
    )
    write_environment_report(environment, root / "config" / "environment.yaml")
    write_software_versions(root, environment)
    return root, runner, checkpoints, environment


def prepare_heme_routes(
    config: Mapping[str, Any], *, phase: str = "preflight", force: bool = False,
) -> dict[str, Any]:
    """Run selected heme routes before validation or after system construction."""
    root, runner, _checkpoints, environment = create_runtime(config, require_gmx=True)
    input_path = Path(str(config["project"]["input_structure"]))
    atoms, components = identify_components(input_path)
    result = run_heme_routes(
        config, input_path, atoms, components, environment, runner, phase=phase,
    )
    reports = root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    output = reports / f"heme_routes_{phase}.json"
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    result["report"] = str(output)
    return result


def _mcpb_unmerged_additions(
    config: Mapping[str, Any], bundle: Mapping[str, Any],
) -> list[str]:
    """List configured species that the complete-system MCPB adopter cannot merge.

    MCPB/ParmEd owns the full solute topology.  Reusing the ordinary per-ligand
    topology merger after that conversion can duplicate atoms or silently drop
    molecule counts.  Until that merge is scientifically validated, stop with
    a precise list; water, neutralizing counterions and ordinary NaCl/KCl salt
    remain safe because they are added by the later system builder.
    """
    reasons: list[str] = []
    center_id = str(bundle.get("center_id") or "")
    roles = selected_component_role_lists(config)
    ordinary_ligands = [item for item in roles["ligands"] if str(item) != center_id]
    if ordinary_ligands:
        reasons.append("ordinary ligand component(s): " + ", ".join(ordinary_ligands))

    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    raw_buffer = environment.get("buffer", {})
    if isinstance(raw_buffer, Mapping) and bool(raw_buffer.get("explicit", False)):
        reasons.append("explicit buffer: " + str(raw_buffer.get("name") or "configured buffer"))
    raw_solution = environment.get("solution", {})
    raw_solution = raw_solution if isinstance(raw_solution, Mapping) else {}
    recipe_components = raw_solution.get("components", [])
    if isinstance(recipe_components, (list, tuple)) and recipe_components:
        reasons.append("multi-component solution recipe")
    elif float(raw_solution.get("amount", 0) or 0) > 0:
        category = str(raw_solution.get("category") or "ion")
        component = str(raw_solution.get("component") or "configured component")
        if category == "organic-solvent" or component not in {"NaCl", "KCl"}:
            reasons.append(f"additional solution component: {component}")
    return reasons


def _materialize_mcpb_topology(
    bundle: Mapping[str, Any], output_dir: Path,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Adopt one already validated complete-system MCPB GROMACS bundle."""
    source_type = str(bundle.get("complete_topology_source") or "mcpb")
    if config is not None and source_type == "mcpb":
        unsupported = _mcpb_unmerged_additions(config, bundle)
        if unsupported:
            raise ValidationError(
                "Complete-system MCPB topology cannot yet be safely merged with "
                + "; ".join(unsupported)
                + ". Build/review one preassembled complete topology containing every solute, "
                  "or remove those additions; AutoGMX will not silently omit them."
            )
    source_top = Path(str(bundle.get("gromacs_topology") or ""))
    source_gro = Path(str(bundle.get("gromacs_coordinates") or ""))
    if not source_top.is_file() or not source_gro.is_file():
        raise ValidationError("Completed whole-system bundle is missing its GROMACS .top/.gro")
    output_dir.mkdir(parents=True, exist_ok=True)
    target_top = output_dir / "topol.top"
    target_gro = output_dir / "complex.gro"
    shutil.copy2(source_top, target_top)
    shutil.copy2(source_gro, target_gro)
    source_root = source_top.parent.resolve()
    for relative in local_topology_dependencies(source_top):
        source = source_root / relative
        if source.resolve() == source_top.resolve():
            continue
        target = output_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    dependencies = local_topology_dependencies(target_top)
    metadata = {
        "schema_version": 4,
        "ligand": None,
        "ligands": [],
        "molecule_charges": [],
        "component_charges": [],
        "protonation": {},
        "embedded_hemes": [],
        "solution_topology": None,
        "buffer_topologies": [],
        "variable_position_restraint_files": [],
        "topology_dependencies": dependencies,
        "mcpb_complete_system": source_type == "mcpb",
        "mcpb_center_id": bundle.get("center_id"),
        "complete_topology_source": source_type,
        "charge_note": "Per-component charges are not decomposed from the complete MCPB system topology.",
    }
    (output_dir / "topology_components.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    return {
        **metadata, "topology": str(target_top), "coordinates": str(target_gro),
    }


def _validate_project_uncached(config: Mapping[str, Any], *, require_gmx: bool = True) -> dict[str, Any]:
    """Validate dependencies, component selection and coordinate-level structure."""
    root, runner, checkpoints, environment = create_runtime(config, require_gmx=require_gmx)
    if require_gmx and environment.get("gromacs_executable"):
        protein_forcefield = str(config.get("forcefield", {}).get("protein") or "")
        forcefield_entry = f"{protein_forcefield}.ff"
        if heme_template_directory(config) is None and find_gromacs_topology_entry(environment, forcefield_entry) is None:
            searched = ", ".join(str(path) for path in gromacs_topology_search_dirs(environment)) or "none"
            raise ValidationError(
                f"Selected GROMACS force field is not installed: {forcefield_entry}. "
                f"Searched: {searched}. Install that exact force field; do not substitute or mix another family."
            )
        solvent_box = water_coordinate_box(config)
        if find_gromacs_topology_entry(environment, solvent_box) is None:
            raise ValidationError(
                f"GROMACS solvent coordinate box is missing for the selected water model: {solvent_box}"
            )
    input_path = Path(str(config["project"]["input_structure"]))
    # Stage and repair a project-owned copy before any component scan.  This is
    # intentionally done during preflight as well as prepare so recoverable
    # naming errors cannot stop validation before the repair stage is reached.
    staged_input = root / "input" / "complex_input.pdb"
    _ensure_resumable_input_conversion(
        root, input_path, staged_input, runner,
        str(environment.get("gromacs_executable") or ""), checkpoints,
        RecoveryReport(root),
    )
    repaired_input = root / "01_structure" / "complex_input.repaired.pdb"
    repair_result = repair_pdb_structure(
        staged_input, repaired_input, root / "01_structure",
    )
    input_path = repaired_input
    atoms, components = identify_components(input_path)
    heme_report = evaluate_heme_workflow(
        config, input_path, atoms, components, root / "reports",
    )
    if heme_report["blocking"]:
        raise ValidationError(
            "Heme/iron-porphyrin preflight stopped: "
            + "; ".join(heme_report["blocking"])
            + ". See reports/heme_workflow.md."
        )
    validate_phosphate_buffer_config(config)
    validate_explicit_buffer_config(config)
    solvent_plan = recommend_solvent_plan(config, components)
    write_solvent_selection_report(
        solvent_plan, root / "reports" / "solvent_selection_report.md",
    )
    if solvent_plan["blocking"]:
        raise ValidationError(
            "Solvent/system preflight requires manual review: "
            + "; ".join(str(item) for item in solvent_plan["blocking"])
            + ". See reports/solvent_selection_report.md."
        )
    selected = find_components_by_id(components, selected_component_ids(config))
    embedded_hemes = embedded_heme_components(components, config, heme_report)
    _validate_component_roles(selected, config)
    non_polymers = [
        component for component in selected
        if component.kind not in {"protein", "nucleic acid"}
    ]
    configured_ligands = config.get("ligands", {})
    default_ligand = config.get("ligand", {})
    system_family = PROTEIN_FORCEFIELD_FAMILIES.get(
        str(config.get("forcefield", {}).get("protein") or "").lower()
    )
    tools = environment.get("optional_tools", {})
    for component in non_polymers:
        ligand_cfg = (
            configured_ligands.get(component.id, default_ligand)
            if isinstance(configured_ligands, Mapping)
            else default_ligand
        )
        ligand_cfg = ligand_cfg if isinstance(ligand_cfg, Mapping) else {}
        method = str(ligand_cfg.get("parameterization", "import")).lower()
        if method == "acpype":
            missing = [name for name in ACPYPE_REQUIRED_COMMANDS if not tools.get(name)]
            if missing:
                hint = (
                    "Select the WSL2/Linux installation mode for automatic parameterization."
                    if os.name == "nt"
                    else "Run the full installer/repair before starting the workflow."
                )
                raise ValidationError(
                    f"Ligand preflight failed for {component.id}; missing command(s): "
                    + ", ".join(missing)
                    + ". "
                    + hint
                )
        elif method == "import":
            declared_family = str(ligand_cfg.get("forcefield_family") or "").lower()
            if declared_family != system_family:
                raise ValidationError(
                    f"Ligand preflight failed for {component.id}; imported parameter family must be "
                    "explicitly confirmed and match the system force field: "
                    f"declared={declared_family or 'missing'}, required={system_family or 'unsupported'}"
                )
            itp = Path(str(ligand_cfg.get("itp") or ""))
            if not itp.is_file():
                raise ValidationError(
                    f"Ligand preflight failed for {component.id}; reviewed ITP file is missing: {itp}"
                )
        else:
            raise ValidationError(
                f"Unsupported ligand parameterization method for {component.id}: {method}"
            )
    # Production preflight consumes the canonical recipe.  The legacy branch
    # below remains solely for pre-0.5.45 projects and is never reached for a
    # schema-versioned multi-component declaration.
    canonical_recipe = (
        solution_recipe_definition(config)
        if has_multicomponent_solution_schema(config) else None
    )

    def _auto_solvent_preflight(label: str, solution: Mapping[str, Any]) -> None:
        """Preflight the automatic GAFF2 route: AMBER route, SMILES and tools."""
        protein_ff = str(config.get("forcefield", {}).get("protein", "")).lower()
        if protein_ff not in {"amber99sb-ildn", "amber14sb"}:
            raise ValidationError(
                f"{label} preflight failed: automatic GAFF2 parameterization is accepted only "
                "with the AMBER protein route"
            )
        if not str(solution.get("smiles") or "").strip():
            raise ValidationError(
                f"{label} preflight failed: automatic parameterization requires a SMILES string "
                "(built in for presets, or provide one for a custom molecule)"
            )
        missing = [name for name in ACPYPE_REQUIRED_COMMANDS if not tools.get(name)]
        if missing:
            hint = (
                "Select the WSL2/Linux installation mode for automatic parameterization."
                if os.name == "nt"
                else "Run the full installer/repair before starting the workflow."
            )
            raise ValidationError(
                f"{label} preflight failed; missing command(s) for automatic parameterization: "
                + ", ".join(missing) + ". " + hint
            )

    if canonical_recipe is not None:
        from .solution_catalog import salt_record, species_record
        if canonical_recipe.solvents.cosolvents:
            for request in canonical_recipe.solvents.cosolvents:
                record = species_record(request.species)
                if record is None or record.role != "cosolvent":
                    raise ValidationError(
                        f"Organic co-solvent preflight failed: unknown catalog species {request.species!r}"
                    )
                if request.parameter_status == "missing":
                    raise ValidationError(
                        f"Organic co-solvent preflight failed: {request.species!r} has no reviewed parameterization"
                    )
                # A canonical request may be generated by the reviewed
                # parameterization route, in which case its files do not yet
                # exist at preflight.  Imported references are checked when the
                # isolated component package is prepared.
        for request in canonical_recipe.salts:
            record = salt_record(request.salt)
            if record is None:
                raise ValidationError(f"System-salt preflight failed: unknown salt {request.salt!r}")
            for species_id, _coefficient in record.stoichiometry:
                species = species_record(species_id)
                if species is None or species.charge_e in (None, 0):
                    raise ValidationError(
                        f"System-salt preflight failed: unresolved ion {species_id!r} in {request.salt!r}"
                    )
    else:
        solution = solution_definition(config)
        solution_method = str(solution.get("parameterization") or "import").lower()
        if solution["category"] == "organic-solvent" and float(solution["amount"]) > 0:
            if solution_method == "acpype":
                _auto_solvent_preflight("Organic co-solvent", solution)
            else:
                solvent_files = validate_ligand_files(
                    Path(str(solution.get("itp") or "")),
                    Path(str(solution.get("gro") or "")),
                )
                _names, residue_names = parse_gro_atom_names(solvent_files.gro)
                if len({name.upper() for name in residue_names if name}) != 1:
                    raise ValidationError(
                        "Organic co-solvent preflight failed: GRO must contain one single-residue molecule"
                    )
                if not math.isclose(
                    solvent_files.net_charge, 0.0, abs_tol=COSOLVENT_CHARGE_TOLERANCE_E,
                ):
                    raise ValidationError(
                        "Organic co-solvent preflight failed: the imported molecule topology must be neutral"
                    )
        elif is_reviewed_molecular_ion(solution):
            if solution_method == "acpype":
                _auto_solvent_preflight("Molecular-ion", solution)
            else:
                molecular_files = validate_ligand_files(
                    Path(str(solution.get("itp") or "")),
                    Path(str(solution.get("gro") or "")),
                )
                _names, residue_names = parse_gro_atom_names(molecular_files.gro)
                if len({name.upper() for name in residue_names if name}) != 1:
                    raise ValidationError(
                        "Molecular-ion preflight failed: GRO must contain one single-residue molecule"
                    )
                if not math.isclose(
                    molecular_files.net_charge,
                    float(solution["molecular_ion_charge"]),
                    abs_tol=MOLECULAR_ION_CHARGE_TOLERANCE_E,
                ):
                    raise ValidationError(
                        "Molecular-ion preflight failed: imported topology charge does not match the "
                        "configured formal charge"
                    )
    qm_cfg = config.get("qm", {})
    if qm_cfg.get("enabled", False):
        target = next((item for item in selected if item.id == qm_cfg.get("target_component")), None)
        if target is None:
            raise ValidationError("Configured QM target is not among the selected MD components")
        if target.kind in {"protein", "nucleic acid"} or "heme-center" in target.flags:
            raise ValidationError("Substrate QM requires an ordinary small molecule or cofactor")
        required = ("xtb", "obabel")
        if qm_cfg.get("engine") == "gaussian":
            required = ()
            if qm_cfg.get("mode", "export") == "run":
                from .gaussian import gaussian_program
                gaussian_program(qm_cfg.get("executable"), environment)
        missing = [name for name in required if not tools.get(name)]
        if missing:
            raise ValidationError(
                "QM calculation requires installed tool(s): " + ", ".join(missing)
                + ". Run the installer instead of existing-environment-only check to add them."
            )
    structure_report: dict[str, Any] | None = None
    if input_path.suffix.lower() == ".pdb":
        structure_components = [
            *selected,
            *embedded_hemes,
        ]
        structure_report = validate_structure(input_path, structure_components)
        write_validation_report(
            structure_report, structure_components, root / "reports" / "structure_validation.md",
        )
    charge_estimates = config.get("components", {}).get("charge_estimates", {})
    selected_data: list[dict[str, Any]] = []
    for component in selected:
        item = component.as_dict()
        if isinstance(charge_estimates, Mapping) and component.id in charge_estimates:
            item["charge_estimate"] = charge_estimates[component.id]
        selected_data.append(item)
    box_cfg = config.get("box", {})
    box_comparison = compare_box_candidates(
        atoms,
        components,
        [*selected_component_ids(config), *(component.id for component in embedded_hemes)],
        distance_nm=float(box_cfg.get("distance_nm", 1.2)),
        system_type=str(
            config.get("environment", {}).get("system_type", "protein-ligand")
        ),
    )
    if (
        require_gmx and environment.get("gromacs_executable")
        and input_path.suffix.lower() == ".pdb" and not runner.dry_run
    ):
        preview_root = root / ".preflight" / "box_preview"
        preview_root.mkdir(parents=True, exist_ok=True)
        preview_solute = preview_root / "selected_solute.pdb"
        write_selected_pdb(input_path, [*selected, *embedded_hemes], preview_solute)
        box_comparison = measure_box_candidates(
            preview_solute, box_comparison, runner=runner,
            gmx=str(environment["gromacs_executable"]),
            water_box=water_coordinate_box(config), work_root=preview_root,
        )
    else:
        box_comparison["measurement_method"] = (
            "estimate-only during this preflight; exact editconf/solvate values are recorded during prepare"
        )
    box_json, box_markdown = write_box_comparison(
        box_comparison, root / "reports",
    )
    execution_plan = build_md_execution_plan(config, selected_data, box_comparison)
    evidence_source = Path(__file__).resolve().parents[1] / "config" / "md_reference_evidence.yaml"
    evidence_target = root / "reports" / "md_reference_evidence.yaml"
    if evidence_source.is_file():
        shutil.copy2(evidence_source, evidence_target)
        execution_plan["method_evidence"]["record"] = str(evidence_target)
    plan_json, plan_markdown = write_md_execution_plan(
        execution_plan, root / "reports",
    )
    return {
        "root": str(root),
        "environment": environment,
        "components": [component.as_dict() for component in components],
        "selected": selected_data,
        "solvent_selection": solvent_plan,
        "structure_validation": structure_report or {"deferred": "Non-PDB validation runs after audited conversion during prepare"},
        "structure_repair": {
            "changed": repair_result.changed,
            "staged_path": str(staged_input),
            "path": str(repair_result.path),
            "report_json": str(repair_result.report_json),
            "report_txt": str(repair_result.report_txt),
            "actions": [action.as_dict() for action in repair_result.actions],
        },
        "heme_workflow": heme_report,
        "box_comparison": {
            **box_comparison,
            "json": str(box_json),
            "markdown": str(box_markdown),
        },
        "md_execution_plan": {
            **execution_plan,
            "json": str(plan_json),
            "markdown": str(plan_markdown),
        },
    }


def validate_project(
    config: Mapping[str, Any], *, require_gmx: bool = True, force: bool = False,
) -> dict[str, Any]:
    """Validate once per unchanged configuration/input and persist the result.

    ``force=True`` is the explicit escape hatch after an external environment
    change, such as installing a previously missing WSL command.
    """
    root = project_root(config)
    initialize_directories(root)
    workflow_definition, workflow_store, workflow_preview = materialize_workflow(root, config)
    workflow_store.migrate_legacy_stage_status()
    records = CheckRecordStore(root)
    inputs = _validation_input_paths(config)
    result_path = root / "config" / "validation.json"
    outputs = [
        result_path,
        root / "config" / "environment.yaml",
        root / "reports" / "solvent_selection_report.md",
        root / "reports" / "heme_workflow.json",
        root / "reports" / "heme_workflow.md",
        workflow_store.definition_path,
        workflow_preview,
    ]
    # Repair artifacts are added to the cache contract only after they exist.
    # This keeps compatibility with legacy/custom validation hooks that return
    # a minimal result while still invalidating a real cached run if a repair
    # copy or report is later removed.
    repair_outputs = [
        root / "input" / "complex_input.pdb",
        root / "01_structure" / "complex_input.repaired.pdb",
        root / "01_structure" / "structure_repair.json",
        root / "01_structure" / "structure_repair.txt",
    ]
    if all(path.is_file() for path in repair_outputs):
        outputs.extend(repair_outputs)
    input_path = Path(str(config["project"]["input_structure"]))
    if input_path.suffix.lower() == ".pdb":
        outputs.append(root / "reports" / "structure_validation.md")
    context = {
        "schema_version": 2,
        "structure_repair_policy": 1,
        "require_gmx": bool(require_gmx),
        "config": dict(config),
    }
    cached = None if force else records.current(
        "project_validation", context, inputs=inputs, outputs=outputs,
    )
    if cached is not None:
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            result = None
        if isinstance(result, dict):
            _set_workflow_nodes(
                root,
                [
                    "environment_check", "component_review", "structure_repair",
                    "ligand_state_review", "protonation_review",
                    "crystal_water_selection", "forcefield_selection",
                    "box_design", "solution_recipe",
                ],
                "passed", "Verified preflight result reused from unchanged inputs",
            )
            result["check_cache"] = {
                "reused": True,
                "checked_at_utc": cached.get("checked_at_utc"),
                "record": str(records.marker("project_validation")),
            }
            result["workflow"] = {
                "definition": str(workflow_store.definition_path),
                "state": str(workflow_store.state_path),
                "protocol_preview": str(workflow_preview),
                "template_id": workflow_definition.template_id,
            }
            return result

    try:
        result = _validate_project_uncached(config, require_gmx=require_gmx)
    except Exception as exc:
        records.fail_check(
            "project_validation", context, exc, inputs=inputs,
            details={"forced": bool(force)},
        )
        raise

    check_names = [
        "environment",
        "forcefield_assets",
        "solvent_and_system",
        "component_roles",
        "ligand_parameter_sources",
        "solution_parameters",
        "heme_metal_center",
        "qm_requirements",
        "structure",
    ]
    result["checks"] = [
        {"name": name, "status": "PASS"} for name in check_names
    ]
    result["check_cache"] = {"reused": False, "forced": bool(force)}
    result["workflow"] = {
        "definition": str(workflow_store.definition_path),
        "state": str(workflow_store.state_path),
        "protocol_preview": str(workflow_preview),
        "template_id": workflow_definition.template_id,
    }
    result_repair = result.get("structure_repair")
    if isinstance(result_repair, Mapping):
        outputs.extend(
            Path(str(result_repair[key]))
            for key in ("staged_path", "path", "report_json", "report_txt")
            if result_repair.get(key)
        )
    result_path.write_text(
        json.dumps(result, indent=2, ensure_ascii=False, default=str), encoding="utf-8",
    )
    for name in check_names:
        records.pass_check(
            f"validation.{name}",
            {**context, "check": name},
            inputs=inputs,
            details={"project_validation": str(result_path)},
        )
    records.pass_check(
        "project_validation", context, inputs=inputs, outputs=outputs,
        details={"checks": check_names, "forced": bool(force)},
    )
    _set_workflow_nodes(
        root,
        [
            "environment_check", "component_review", "structure_repair",
            "ligand_state_review", "protonation_review",
            "crystal_water_selection", "forcefield_selection",
            "box_design", "solution_recipe",
        ],
        "passed", "Project preflight and scientific configuration checks passed",
    )
    return result


def parameterize_project(config: Mapping[str, Any]) -> dict[str, Any]:
    """Generate a standalone, non-solvated topology preview without MD stages."""
    root, runner, _checkpoints, environment = create_runtime(config, require_gmx=True)
    gmx = str(environment["gromacs_executable"])
    # Parameterization is part of the same project.  Legacy separate-output
    # settings remain readable but are no longer used for new work.
    parameterization_root = root / "parameterization"
    parameterization_root.mkdir(parents=True, exist_ok=True)
    run_number = 1
    while (parameterization_root / f"run_{run_number:03d}").exists():
        run_number += 1
    run_root = parameterization_root / f"run_{run_number:03d}"
    structure_dir = run_root / "structure"
    topology_dir = run_root / "topology"
    reports_dir = run_root / "reports"
    for directory in (structure_dir, topology_dir, reports_dir):
        directory.mkdir(parents=True, exist_ok=False)

    input_path = Path(str(config["project"]["input_structure"]))
    staged_pdb = structure_dir / "input.pdb"
    ensure_pdb(input_path, staged_pdb, runner, gmx)
    repair_result = repair_pdb_structure(
        staged_pdb, structure_dir / "input.repaired.pdb", reports_dir,
    )
    prepared_pdb = repair_result.path
    atoms, components = identify_components(prepared_pdb)
    heme_report = evaluate_heme_workflow(
        config, prepared_pdb, atoms, components, reports_dir,
    )
    if heme_report["blocking"]:
        raise ValidationError(
            "Heme/iron-porphyrin parameterization stopped: "
            + "; ".join(heme_report["blocking"])
            + ". See reports/heme_workflow.md."
        )
    solvent_plan = recommend_solvent_plan(config, components)
    write_solvent_selection_report(
        solvent_plan, reports_dir / "solvent_selection_report.md",
    )
    selected = find_components_by_id(components, selected_component_ids(config))
    roles = _validate_component_roles(selected, config, allow_ligand_only=True)
    embedded_hemes = embedded_heme_components(components, config, heme_report)
    component_files = [
        # Keep this name identical to resolve_component_topology_charges().
        # v0.5.33 used zero padding here but the charge writer looked for
        # component_1.pdb, so standalone parameterization failed only after an
        # otherwise successful topology build.
        structure_dir / f"component_{index}.pdb"
        for index in range(1, len(selected) + 1)
    ]
    for index, (component, output) in enumerate(zip(selected, component_files), 1):
        write_selected_pdb(
            prepared_pdb, [component], output,
            title=f"AutoGMX parameterization component {index}: {component.id} ({component.label})",
        )
    clean = structure_dir / "selected_complex.pdb"
    structure_components = [*selected, *embedded_hemes]
    write_selected_pdb(prepared_pdb, structure_components, clean)
    structure_report = validate_structure(clean, structure_components)
    write_validation_report(
        structure_report, structure_components, reports_dir / "structure_validation.md",
    )
    blocking = blocking_structure_issues(
        structure_report, allow_reviewed_heme_crosslinks=bool(embedded_hemes),
    )
    if blocking:
        raise ValidationError(
            "Standalone parameterization stopped after structure validation: "
            + "; ".join(item["message"] for item in blocking)
        )

    topology_config = copy.deepcopy(dict(config))
    topology_environment = topology_config.setdefault("environment", {})
    if has_multicomponent_solution_schema(topology_config):
        # Standalone parameterization deliberately builds no solution.  Remove
        # canonical recipe sections from this private topology config before
        # installing the zero-concentration legacy placeholder; otherwise the
        # normalization boundary would (correctly) reject mixed schemas.
        for key in ("solvents", "buffers", "salts", "ions"):
            topology_environment.pop(key, None)
    topology_environment["solution"] = {
        "category": "ion", "component": "NaCl", "amount": 0,
        "unit": "mM", "incorporation": "automatic", "neutralize": False,
    }
    topology_data = build_topology(
        clean, selected, topology_config, topology_dir, reports_dir, runner, gmx,
        ligand_cache_dir=parameterization_root / ".parameter_cache" / "ligands",
    )
    append_gromacs_command_evidence(
        reports_dir / "solvent_selection_report.md", root / "logs" / "commands.log",
    )
    component_charges = list(topology_data.get("component_charges", []))
    if len(component_charges) != len(selected):
        raise ValidationError("Standalone topology did not provide exact charges for every selected component")
    charge_outputs = write_component_charge_outputs(component_charges, structure_dir, reports_dir)
    charges_by_id = {str(item["component_id"]): item for item in component_charges}
    metadata = {
        "mode": "standalone-topology-parameterization",
        "run_directory": str(run_root),
        "structure_repair": {
            "changed": repair_result.changed,
            "path": str(repair_result.path),
            "report_json": str(repair_result.report_json),
            "report_txt": str(repair_result.report_txt),
            "actions": [action.as_dict() for action in repair_result.actions],
        },
        "selected_components": [
            {
                "id": component.id,
                "label": component.label,
                "kind": component.kind,
                "role": (
                    "protein" if component.id in roles["proteins"] else
                    "primary_ligand" if component.id == primary_ligand_id(config) else
                    "ligand"
                ),
                "structure_file": str(component_files[index]),
                "net_charge_e": charges_by_id[component.id]["net_charge_e"],
                "charge_source": charges_by_id[component.id]["source"],
                "charge_status": charges_by_id[component.id]["status"],
                "charge_numerical_uncertainty_e": charges_by_id[component.id][
                    "numerical_uncertainty_e"
                ],
                "charge_chemical_state_uncertainty": charges_by_id[component.id][
                    "chemical_state_uncertainty"
                ],
                "charge_uncertainty_basis": charges_by_id[component.id][
                    "uncertainty_basis"
                ],
            }
            for index, component in enumerate(selected)
        ],
        "component_roles": roles,
        "heme_workflow": heme_report,
        "topology": topology_data,
        "charge_outputs": charge_outputs,
        "note": "Topology preview only; no box, solvent, ions, minimization or MD was run.",
    }
    manifest = run_root / "parameterization.json"
    manifest.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    metadata["manifest"] = str(manifest)
    return metadata


def prepare_project(config: Mapping[str, Any], *, force_checks: bool = False) -> dict[str, Any]:
    """Clean selected components, create topology, box, solvent and ions."""
    validation = validate_project(config, require_gmx=True, force=force_checks)
    root, runner, checkpoints, environment = create_runtime(
        config, require_gmx=True, environment_override=validation["environment"],
    )
    gmx = str(environment["gromacs_executable"])
    recovery = RecoveryReport(root)
    staged_pdb = root / "input" / "complex_input.pdb"
    input_path = Path(str(config["project"]["input_structure"]))
    _ensure_resumable_input_conversion(
        root, input_path, staged_pdb, runner, gmx, checkpoints, recovery,
    )
    # ``validate_project`` normally guarantees that conversion produced a
    # staged structure.  Keep a defensive fallback for resumed/test runs that
    # provide an already-identified component list without a physical file;
    # the subsequent structure stage will still validate the actual outputs.
    if staged_pdb.is_file():
        repair_result = repair_pdb_structure(
            staged_pdb, root / "01_structure" / "complex_input.repaired.pdb",
            root / "01_structure",
        )
        prepared_pdb = repair_result.path
    else:
        prepared_pdb = staged_pdb
        repair_result = None
    atoms, components = identify_components(prepared_pdb)
    solvent_plan = recommend_solvent_plan(config, components)
    write_solvent_selection_report(
        solvent_plan, root / "reports" / "solvent_selection_report.md",
    )
    if solvent_plan["blocking"]:
        raise ValidationError(
            "Automatic solvent/system preparation stopped: "
            + "; ".join(str(item) for item in solvent_plan["blocking"])
            + ". See reports/solvent_selection_report.md."
        )
    selected = find_components_by_id(components, selected_component_ids(config))
    roles = _validate_component_roles(selected, config)
    heme_report = validation.get("heme_workflow", {})
    embedded_hemes = embedded_heme_components(components, config, heme_report)
    retained_waters, water_audit = _select_structural_waters(
        atoms, components, selected, config,
    )
    water_json = root / "reports" / "structural_water_audit.json"
    water_json.write_text(
        json.dumps(water_audit, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    water_lines = [
        "# Structural water audit", "",
        f"- Policy: {water_audit['policy']}",
        f"- Reference components: {', '.join(water_audit['reference_components']) or 'none'}",
        f"- Detected / retained: {water_audit['detected']} / {water_audit['retained']}",
        f"- Distance cutoff: {water_audit['cutoff_nm']} nm", "",
        "| Component | Minimum distance (nm) | Retained |", "| --- | ---: | --- |",
    ]
    water_lines.extend(
        f"| {row['component_id']} | "
        f"{row['minimum_reference_distance_nm'] if row['minimum_reference_distance_nm'] is not None else 'n/a'} | "
        f"{row['retained']} |"
        for row in water_audit["waters"]
    )
    water_lines.extend(["", water_audit["note"]])
    (root / "reports" / "structural_water_audit.md").write_text(
        "\n".join(water_lines) + "\n", encoding="utf-8",
    )
    structure_dir = root / "01_structure"
    component_files = [structure_dir / f"component_{index}.pdb" for index in range(1, len(selected) + 1)]
    clean = structure_dir / "complex_clean.pdb"
    structure_outputs = component_files + [clean]
    structure_components = [*selected, *embedded_hemes]

    # The structure checkpoint/recovery block lives outside the renderer
    # closure.  Keeping it here avoids accidentally treating stage orchestration
    # as part of the helper that merely writes PDB files.
    def render_structure_outputs(outputs: list[Path], combined: Path) -> None:
        for index, (component, output) in enumerate(zip(selected, outputs), 1):
            write_selected_pdb(
                prepared_pdb, [component], output,
                title=f"AutoGMX separated component {index}: {component.id} ({component.label})",
            )
        write_selected_pdb(
            prepared_pdb, [*structure_components, *retained_waters], combined,
        )

    if not checkpoints.is_complete("structure", structure_outputs, inputs=[staged_pdb]):
        existing = [path for path in structure_outputs if path.exists()]
        metadata_only: list[str] = []
        if existing:
            if len(existing) != len(structure_outputs):
                missing = [str(path) for path in structure_outputs if not path.exists()]
                raise ValidationError(
                    "Refusing to overwrite incomplete untracked files in 01_structure; missing: "
                    + ", ".join(missing)
                )
            staging_root = root / ".staging"
            staging_root.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix="structure_recovery_", dir=staging_root) as temporary:
                expected_dir = Path(temporary)
                expected_components = [
                    expected_dir / f"component_{index}.pdb"
                    for index in range(1, len(selected) + 1)
                ]
                expected_clean = expected_dir / "complex_clean.pdb"
                render_structure_outputs(expected_components, expected_clean)
                expected_outputs = expected_components + [expected_clean]
                comparisons = [
                    (actual, *_structure_files_match(actual, expected))
                    for actual, expected in zip(structure_outputs, expected_outputs)
                ]
                mismatched = [actual.name for actual, matches, _method in comparisons if not matches]
                metadata_only = [
                    actual.name for actual, matches, method in comparisons
                    if matches and method != "byte-identical"
                ]
            if mismatched:
                recovery.record(
                    "structure", "blocked",
                    "structural records differ: " + ", ".join(mismatched),
                    files=structure_outputs,
                )
                raise ValidationError(
                    "Refusing to overwrite untracked files in 01_structure because content "
                    "does not match the current input/configuration: " + ", ".join(mismatched)
                )
        else:
            render_structure_outputs(component_files, clean)
        report = validate_structure(clean, structure_components)
        write_validation_report(
            report, structure_components, root / "reports" / "structure_validation.md",
        )
        blocking = blocking_structure_issues(
            report, allow_reviewed_heme_crosslinks=bool(embedded_hemes),
        )
        if blocking:
            messages = "; ".join(item["message"] for item in blocking)
            raise ValidationError(
                "Automatic preparation stopped after structure validation: " + messages
                + ". Resolve these issues or provide a manually reviewed structure/topology."
            )
        checkpoints.complete(
            "structure", structure_outputs,
            {
                "recovered_matching_outputs": bool(existing),
                "validation": "structural PDB records and chain/connectivity order",
                "validated_structure": str(prepared_pdb),
                    "repair_report_json": (
                        str(repair_result.report_json) if repair_result else None
                    ),
                    "repair_report_txt": (
                        str(repair_result.report_txt) if repair_result else None
                    ),
                "provenance_text_only_differences": metadata_only,
            },
            inputs=[staged_pdb],
        )
        if existing:
            recovery.record(
                "structure", "recovered",
                (
                    "structural records matched; provenance text differed in "
                    + ", ".join(metadata_only)
                    if metadata_only else "all staged structure files were byte-identical"
                ),
                files=structure_outputs,
            )

    topology_dir = root / "02_topology"
    topology_metadata_path = topology_dir / "topology_components.json"
    selected_mcpb_bundle = completed_mcpb_bundle(config)
    qmmm_base_bundle = qmmm_complete_base_bundle(config)
    if active_qmmm_center(config) is not None and selected_mcpb_bundle is not None:
        if qmmm_base_bundle is None or Path(str(qmmm_base_bundle["gromacs_topology"])).resolve() != Path(
            str(selected_mcpb_bundle["gromacs_topology"])
        ).resolve():
            raise ValidationError(
                "A whole-system QM/MM route cannot be combined with a separate MCPB whole-system "
                "bundle from another center; review one coherent complete topology."
            )
    mcpb_bundle = qmmm_base_bundle or selected_mcpb_bundle

    def recorded_topology_outputs() -> list[Path]:
        try:
            return _topology_outputs(topology_dir)[0]
        except ValidationError:
            return [topology_dir / "topol.top", topology_dir / "complex.gro", topology_metadata_path]

    topology_inputs = [
        clean,
        *heme_input_files(config),
        *phosphate_buffer_input_files(config),
        *explicit_buffer_input_files(config),
    ]
    if mcpb_bundle is not None:
        for key in ("gromacs_topology", "gromacs_coordinates"):
            source = Path(str(mcpb_bundle.get(key) or ""))
            if source.is_file() and source not in topology_inputs:
                topology_inputs.append(source)
    ligand_sources: list[Mapping[str, Any]] = []
    if isinstance(config.get("ligand"), Mapping):
        ligand_sources.append(config["ligand"])
    if isinstance(config.get("ligands"), Mapping):
        ligand_sources.extend(
            item for item in config["ligands"].values() if isinstance(item, Mapping)
        )
    for ligand_config in ligand_sources:
        for key in ("itp", "gro", "prm"):
            source = Path(str(ligand_config.get(key) or ""))
            if source.is_file() and source not in topology_inputs:
                topology_inputs.append(source)
    if has_multicomponent_solution_schema(config):
        recipe = solution_recipe_definition(config)
        # ``topology_reference`` is the canonical input-side dependency for a
        # reviewed cosolvent.  Molecular-ion sources are carried by their
        # component package and therefore are discovered during preparation.
        for request in recipe.solvents.cosolvents:
            source = Path(str(request.topology_reference or ""))
            if source.is_file() and source not in topology_inputs:
                topology_inputs.append(source)
    else:
        solution = solution_definition(config)
        if (
            solution["category"] == "organic-solvent" and float(solution["amount"]) > 0
        ) or is_reviewed_molecular_ion(solution):
            for key in ("itp", "gro", "prm"):
                source = Path(str(solution.get(key) or ""))
                if source.is_file() and source not in topology_inputs:
                    topology_inputs.append(source)

    topology_outputs = recorded_topology_outputs()
    if not checkpoints.is_complete("topology", topology_outputs, inputs=topology_inputs):
        existing = list(topology_dir.iterdir())
        staging_root = root / ".staging"
        staging_root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="topology_recovery_", dir=staging_root) as temporary:
            temporary_root = Path(temporary)
            staging = temporary_root / "topology"
            staging_reports = temporary_root / "reports"
            staging.mkdir()
            staging_reports.mkdir()
            report_target = staging_reports if existing else root / "reports"
            staged_data = (
                _materialize_mcpb_topology(mcpb_bundle, staging, config)
                if mcpb_bundle is not None else
                build_topology(
                    clean, selected, config, staging, report_target, runner, gmx,
                    ligand_cache_dir=root / ".parameter_cache" / "ligands",
                )
            )
            if existing:
                topology_outputs, mismatches, recovery_decision = _classify_topology_trees(
                    topology_dir, staging,
                )
                classification_report = write_topology_recovery_report(
                    root / "reports" / "topology_recovery_classification.json",
                    recovery_decision,
                )
                if recovery_decision.classification is RecoveryClassification.UNRESOLVED:
                    reason = recovery_decision.error or recovery_decision.reason
                    recovery.record(
                        "topology", "blocked", reason,
                        files=[*existing, classification_report],
                    )
                    raise ValidationError(
                        "Refusing to overwrite incomplete or invalid untracked topology outputs: "
                        f"{reason}. See {classification_report}."
                    )
                if recovery_decision.classification is RecoveryClassification.SCIENTIFIC_DIFFERENCE:
                    difference_report = _write_topology_recovery_diff(
                        topology_dir, staging, mismatches,
                        root / "reports" / "topology_recovery_diff.json",
                    )
                    recovery.record(
                        "topology", "blocked",
                        "staged topology differs: " + ", ".join(mismatches)
                        + f"; details={difference_report}",
                        files=[*topology_outputs, classification_report, difference_report],
                    )
                    raise ValidationError(
                        "Refusing to overwrite untracked topology outputs because they do not "
                        "match the current structure/configuration: " + ", ".join(mismatches)
                        + f". See {difference_report} for the first scientific difference in each file."
                    )
                _adopt_staged_base_topology(
                    topology_dir, staging, checkpoints, recovery,
                )
                checkpoints.adopt_existing(
                    "topology", topology_outputs, inputs=topology_inputs,
                    validated_by="scientifically equivalent staged topology rebuild",
                    evidence={
                        "comparison": (
                            "declared dependency graph; canonical GROMACS sections/tokens/numbers; "
                            "GRO atoms/coordinates/box; scientific metadata projection"
                        )
                    },
                )
                recovery.record(
                    "topology", "recovered",
                    "full staged topology tree was scientifically equivalent",
                    files=[*topology_outputs, classification_report],
                )
                topology_data = json.loads(
                    topology_metadata_path.read_text(encoding="utf-8")
                )
            else:
                for child in staging.iterdir():
                    shutil.move(str(child), str(topology_dir / child.name))
                topology_data = staged_data
                topology_outputs = recorded_topology_outputs()
                checkpoints.complete("topology", topology_outputs, inputs=topology_inputs)
                recovery.record(
                    "topology", "created", "topology outputs were absent",
                    files=topology_outputs,
                )
        topology_data.update({
            "topology": str(topology_dir / "topol.top"),
            "coordinates": str(topology_dir / "complex.gro"),
        })
    else:
        topology_data = json.loads(topology_metadata_path.read_text(encoding="utf-8"))
        topology_data.update({"topology": str(topology_outputs[0]), "coordinates": str(topology_outputs[1])})
        topology_data["ligand"] = topology_data.get("ligands", [None])[0] if topology_data.get("ligands") else None
    component_charges = list(topology_data.get("component_charges", []))
    complete_mcpb_system = bool(topology_data.get("mcpb_complete_system"))
    if not complete_mcpb_system and len(component_charges) != len(selected):
        raise ValidationError("Generated topology did not provide exact charges for every selected component")
    charge_outputs = (
        [] if complete_mcpb_system else
        write_component_charge_outputs(component_charges, structure_dir, root / "reports")
    )

    # QM runs after topology generation so its integer charge is automatic and
    # comes from the same parameter set used by MD.
    qm_data = None
    qm_cfg = config.get("qm", {})
    if qm_cfg.get("enabled", False):
        target_id = str(qm_cfg.get("target_component"))
        target_index = next((index for index, item in enumerate(selected) if item.id == target_id), None)
        if target_index is None:
            raise ValidationError("QM target is not one of the selected MD components")
        target_charge = next(
            (float(item["net_charge_e"]) for item in component_charges if item["component_id"] == target_id),
            None,
        )
        if target_charge is None or abs(target_charge - round(target_charge)) > 0.05:
            raise ValidationError(f"QM target {target_id} does not have an integral topology charge")
        resolved_config = copy.deepcopy(dict(config))
        resolved_config.setdefault("qm", {})["charge"] = int(round(target_charge))
        geometry_files = None
        if qm_cfg.get("engine") == "gaussian":
            ligand_number = next((i for i, item in enumerate(topology_data.get("ligands", []), 1)
                                  if item["component_id"] == target_id), None)
            if ligand_number is None:
                raise ValidationError("Gaussian target lacks a parameterized ligand atom mapping")
            stem = f"ligand_{ligand_number:03d}"
            geometry_files = (topology_dir / f"{stem}.itp", topology_dir / f"{stem}.gro",
                              topology_dir / "ligand_atomtypes.itp")
        qm_data = run_substrate_qm(
            component_files[target_index], selected[target_index], resolved_config, root,
            runner, checkpoints, environment, topology=geometry_files,
        )
    runtime_config = copy.deepcopy(dict(config))
    runtime_config.setdefault("runtime", {})["gromacs_capabilities"] = dict(
        environment.get("gromacs_capabilities") or {}
    )
    system_data = build_system(
        root, runtime_config, runner, gmx, checkpoints,
        capabilities=environment.get("gromacs_capabilities"),
    )
    qmmm_route_data = None
    if active_qmmm_center(config) is not None:
        qmmm_route_data = run_heme_routes(
            config, prepared_pdb, atoms, components, environment, runner,
            phase="post-system",
        )
    append_gromacs_command_evidence(
        root / "reports" / "solvent_selection_report.md", root / "logs" / "commands.log",
    )
    charges_by_id = {str(item["component_id"]): item for item in component_charges}
    selected_component_metadata: list[dict[str, Any]] = []
    for index, component in enumerate(selected):
        charge = charges_by_id.get(component.id)
        selected_component_metadata.append({
                "id": component.id, "label": component.label, "kind": component.kind,
                "atom_count": component.atom_count, "residue_count": component.residue_count,
                "structure_file": str(component_files[index]),
                "net_charge_e": charge.get("net_charge_e") if charge else None,
                "charge_source": charge.get("source") if charge else "complete MCPB system topology",
                "charge_status": charge.get("status") if charge else "not-decomposed",
                "charge_numerical_uncertainty_e": (
                    charge.get("numerical_uncertainty_e") if charge else None
                ),
                "charge_chemical_state_uncertainty": (
                    charge.get("chemical_state_uncertainty") if charge
                    else "Per-component charge is intentionally not inferred from a complete MCPB topology."
                ),
                "charge_uncertainty_basis": (
                    charge.get("uncertainty_basis") if charge
                    else "Complete-system MCPB topology; GROMACS/grompp validates the whole-system charge."
                ),
                "role": (
                    "protein" if component.id in roles["proteins"] else
                    "primary_ligand" if component.id == primary_ligand_id(config) else
                    "ligand"
                ),
            })
    metadata = {
        "selected_components": selected_component_metadata,
        "component_charges": component_charges,
        "component_roles": roles,
        "charge_outputs": charge_outputs,
        "topology": topology_data,
        "system": system_data["summary"],
        "solvent_selection": solvent_plan,
        "structural_water_audit": water_audit,
        "heme_workflow": heme_report,
        "heme_qmmm": qmmm_route_data,
        "qm": qm_data,
    }
    metadata_path = root / "config" / "project_metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    completed_nodes = ["system_build"]
    if qm_data and qm_data.get("status") == "exported":
        _set_workflow_nodes(root, ["qm_export"], "passed", "Gaussian input exported")
    elif qm_data is not None:
        completed_nodes.extend(["qm", "qm_review"])
    _set_workflow_nodes(
        root, completed_nodes, "passed",
        "Topology, solvent box, ions and prepared system artifacts verified",
    )
    return metadata


def run_project(
    config: Mapping[str, Any],
    from_stage: str | None = None,
    to_stage: str | None = None,
    *,
    force_checks: bool = False,
) -> list[dict[str, Any]]:
    """Run simulation stages after preparation."""
    qmmm_center = active_qmmm_center(config)
    validation = validate_project(config, require_gmx=True, force=force_checks)
    root, runner, checkpoints, environment = create_runtime(
        config, require_gmx=True, environment_override=validation["environment"],
    )
    runtime_config = copy.deepcopy(dict(config))
    runtime_config.setdefault("runtime", {})["gromacs_capabilities"] = dict(
        environment.get("gromacs_capabilities") or {}
    )
    if qmmm_center is not None:
        if from_stage not in {None, "md"} or to_stage not in {None, "md"}:
            raise ValidationError("QM/MM route accepts only its prepared production stage")
        bundle = load_qmmm_bundle(config)
        # QM/MM production does not use the ordinary MdrunInvocation adapter,
        # so retain the equivalent active metadata on the shared runner for
        # the safe-stop process owner.
        runner.stage = "qmmm"
        runner.replica = 1
        runner.checkpoint_paths = (bundle.root / "production" / "qmmm.cpt",)
        return [run_qmmm_bundle(
            bundle, runner, str(environment["gromacs_executable"]),
            config, resume=True,
        )]
    return run_simulations(
        root, runtime_config, runner, str(environment["gromacs_executable"]), checkpoints,
        from_stage=from_stage, to_stage=to_stage,
    )


def benchmark_project(
    config: Mapping[str, Any], *, steps: int | None = None,
    force: bool = False, force_checks: bool = False,
) -> dict[str, Any]:
    """Benchmark an existing production TPR without starting the full run."""
    validation = validate_project(config, require_gmx=True, force=force_checks)
    root, runner, _checkpoints, environment = create_runtime(
        config, require_gmx=True, environment_override=validation["environment"],
    )
    tpr, _trajectory, _energy = production_files(root, config, replica=1)
    if not tpr.is_file():
        raise ValidationError(
            "尚未找到生产期 md.tpr。请启用“生产 MD 前自动测速”并开始完整工作流，"
            "或先运行到 MD 的 grompp 阶段后再单独测速。"
        )
    return benchmark_mdrun(
        root, tpr, config, runner, str(environment["gromacs_executable"]),
        steps=steps, force=force,
    )


def analyze(
    config: Mapping[str, Any], *, skip_free_energy: bool = False, force_checks: bool = False,
) -> dict[str, Any]:
    """Run trajectory analysis."""
    validation = validate_project(config, require_gmx=True, force=force_checks)
    root, runner, checkpoints, environment = create_runtime(
        config, require_gmx=True, environment_override=validation["environment"],
    )
    _set_workflow_nodes(
        root, ["replica_convergence", "analysis_window"], "passed",
        "All requested production replicas are available; full production interval selected by default",
    )
    _set_workflow_nodes(root, ["analysis"], "running", "Trajectory analysis started")
    try:
        result = analyze_project(
            root, config, runner, str(environment["gromacs_executable"]), checkpoints,
            skip_free_energy=skip_free_energy,
        )
    except Exception:
        _set_workflow_nodes(root, ["analysis"], "failed", "Trajectory analysis failed; inspect analysis log")
        raise
    _set_workflow_nodes(root, ["analysis"], "passed", "Selected trajectory analyses completed")
    return result


def _read_report_trace(path: Path) -> ReportRenderTrace:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if "summary_evidence" in payload:
        if not isinstance(payload.pop("summary_evidence"), Mapping):
            raise TypeError("summary_evidence must be a mapping")
    rows = []
    for item in payload.pop("rendered_results"):
        item["warnings"] = tuple(AnalysisWarning.from_dict(w) for w in item.get("warnings", ()))
        if item.get("sampling") is not None:
            item["sampling"] = FrameSamplingMetadata.from_dict(item["sampling"])
        rows.append(RenderedResult(**item))
    return ReportRenderTrace(**payload, rendered_results=tuple(rows))


def _write_consistency_evidence(path: Path, consistency, identity):
    """Publish identity and diagnostics in a single atomic write."""
    payload = canonical_json({**asdict(consistency), **identity}).encode("utf-8")
    if not path.is_file() or path.read_bytes() != payload:
        atomic_write_bytes(path, payload)


def report(config: Mapping[str, Any]) -> tuple[Path, Path]:
    """Generate reports without requiring GROMACS to be installed on the reporting host."""
    root = project_root(config)
    initialize_directories(root)
    checkpoints = CheckpointStore(root, config)
    recovery = RecoveryReport(root)
    outputs = (
        root / "reports" / "final_report.md",
        root / "reports" / "final_report.html",
    )
    replicas = max(1, int(config.get("simulation", {}).get("replicas", 1)))
    analysis_root = root / "analysis" / "replica_001" if replicas > 1 else root / "analysis"
    analysis_root.mkdir(parents=True, exist_ok=True)
    loaded = load_snapshot_or_legacy(analysis_root)
    if loaded.status is AnalysisStatus.INVALID:
        _set_workflow_nodes(root, ["report"], "failed", "Invalid analysis trust publication")
        raise ValidationError(f"Invalid analysis trust publication: {loaded.failure}")
    snapshot = loaded.snapshot
    if loaded.status is AnalysisStatus.LEGACY_UNVERIFIED:
        if any(path.exists() for path in outputs):
            if not all(path.is_file() and path.stat().st_size for path in outputs):
                raise ValidationError("Incomplete legacy report pair preserved; rerun analysis.")
        else:
            generate_report(root, config, result_snapshot=snapshot)
        recovery.record("final_report", "blocked", "LEGACY_UNVERIFIED: reports preserved; rerun analysis", files=outputs)
        _set_workflow_nodes(root, ["report"], "blocked", "Legacy report is not current trusted success")
        return outputs
    manifest_path = analysis_root / "manifest/artifact_manifest.json"
    manifest = ArtifactManifest.from_dict(json.loads(manifest_path.read_text(encoding="utf-8")))
    provenance = RunProvenance(**json.loads(
        (analysis_root / manifest.run_manifest_relative_path).read_text(encoding="utf-8")))
    trace_path = root / "reports/final_report_trace.json"
    consistency_path = analysis_root / "evidence/report_consistency.json"
    detailed_trace = analysis_root / "report/MD_analysis_report_trace.json"
    report_inputs = [
        path for path in (
            root / "config" / "project_metadata.json",
            root / "config" / "environment.yaml",
            root / "analysis" / "analysis_summary.json",
            root / "reports" / "quality_control.md",
            root / "reports" / "solvent_selection_report.md",
            analysis_root / "analysis_summary.json",
            analysis_root / "manifest/run_manifest.json",
            manifest_path,
            analysis_root / "results/analysis_results.json",
            detailed_trace,
        )
        if path.is_file()
    ]
    checkpoint_outputs = (*outputs, trace_path, consistency_path)
    if config.get("qm", {}).get("engine") == "gaussian":
        from .gaussian_substrate import read_verified_gaussian_preparation
        prepared = read_verified_gaussian_preparation(root, config)
        if prepared:
            report_inputs.extend([
                checkpoints.marker("qm_gaussian_" + prepared["identity"][:20]),
                Path(prepared["input"]).parent.parent / "qm_summary.json",
                *map(Path, prepared["artifacts"]),
                *(Path(item["path"]) for item in prepared["sources"]),
            ])
    identity = {key: getattr(snapshot, key) for key in ("run_id", "execution_id", "result_set_digest")}
    reusable = False
    if manifest.publication_state == "reports_complete" and trace_path.is_file():
        try:
            trace_payload = json.loads(trace_path.read_text(encoding="utf-8"))
            marker_payload = json.loads(checkpoints.marker("final_report").read_text(encoding="utf-8"))
            # Old markers without recorded output hashes may not adopt trusted reports.
            reusable = (all(trace_payload.get(k) == v for k, v in identity.items())
                        # Report prose consumes config directly; do not allow
                        # the shared checkpoint's cross-config migration here.
                        and marker_payload.get("config_hash") == checkpoints.config_hash
                        and bool(marker_payload.get("output_fingerprints"))
                        and checkpoints.is_complete("final_report", checkpoint_outputs, inputs=report_inputs))
        except (OSError, ValueError, TypeError):
            pass
    if reusable:
        recovery.record(
            "final_report", "reused", "report outputs and source evidence are unchanged",
            files=[*outputs, *report_inputs],
        )
        _set_workflow_nodes(root, ["report"], "passed", "Validated report checkpoint reused")
        return outputs
    solvent_report = root / "reports" / "solvent_selection_report.md"
    append_gromacs_command_evidence(solvent_report, root / "logs" / "commands.log")
    consistency = None
    try:
        # The final report pair and its checkpoint live at the workflow root,
        # outside the analysis publication root. Capture those exact paths
        # before rendering so rollback cannot expose a partial report.
        transaction_controls = (*checkpoint_outputs, checkpoints.marker("final_report"),
                                root / "workflow_state.json")
        with _publication_transaction(
            analysis_root, provenance, control_paths=transaction_controls,
        ) as transaction:
            try:
                # Workflow state is part of the transaction controls.  Do not
                # publish a running/failed state before ownership is acquired.
                _set_workflow_nodes(root, ["report"], "running", "Generating scientific report")
                generated_outputs = generate_report(root, config, result_snapshot=snapshot)
                final = _read_report_trace(trace_path)
                detailed = _read_report_trace(detailed_trace)
                consistency = validate_report_consistency(final, detailed, current_execution=True)
                if any(getattr(final, k) != v or getattr(detailed, k) != v for k, v in identity.items()):
                    consistency = ReportConsistencyReport("FAIL", consistency.numeric_comparison_performed,
                        (*consistency.issues, ConsistencyIssue("SNAPSHOT_IDENTITY_MISMATCH", "Trace differs from current snapshot")))
                expected_final = {result.key: RenderedResult(
                    result.key, result.status,
                    result.statistics if result.allows_scientific_interpretation else {},
                    result.sampling, result.warnings, result.artifacts,
                    result.allows_scientific_interpretation,
                ) for result in snapshot.results}
                if {item.result_key: item for item in final.rendered_results} != expected_final:
                    consistency = ReportConsistencyReport("FAIL", consistency.numeric_comparison_performed,
                        (*consistency.issues, ConsistencyIssue("SNAPSHOT_RESULT_MISMATCH", "Final trace fields differ from frozen results")))
                _write_consistency_evidence(consistency_path, consistency, identity)
                if consistency.status != "PASS":
                    raise ValidationError(f"Dual-report consistency failed: {consistency.status}")
                writer = ArtifactManifestWriter(analysis_root, provenance)
                for oid, relative in FINAL_REPORT_CONTROL_PATHS.items():
                    destination = analysis_root / relative
                    if destination != consistency_path:
                        atomic_write_bytes(destination, (root / "reports" / destination.name).read_bytes())
                    writer.register_file(destination, analysis_id="publication_control", object_id=oid,
                        status=AnalysisStatus.NOT_APPLICABLE, method="dual-report publication", method_version="1",
                        analysis_definition_digest=digest_json({"renderer": "final_report"}),
                        source_hashes={"result_set_digest": snapshot.result_set_digest})
                records = [item for item in manifest.artifacts if not (
                    item.analysis_id == "publication_control" and item.object_id in FINAL_REPORT_CONTROL_PATHS)]
                records.extend(writer._records.values())
                publish_manifest_revision(analysis_root, provenance, records, results=snapshot.results,
                                          publication_state="reports_complete", transaction=transaction)
                # Public readers stay blocked while the marker is pending; use
                # the exact writer token for candidate verification and commit it
                # only after the final-report checkpoint has been written.
                from analysis.publication_transaction import verify_publication_candidate
                verify_publication_candidate(analysis_root, transaction)
                checkpoints.complete("final_report", checkpoint_outputs, inputs=report_inputs)
                _set_workflow_nodes(root, ["report"], "passed", "Scientific report generated")
                transaction.commit()
            except BaseException as primary:
                # Preserve attempted evidence while the transaction still owns
                # controls. Diagnostics never replace the primary exception.
                from analysis.publication_transaction import _assert_active
                from uuid import uuid4
                diagnostic = analysis_root / "evidence" / ("report-failure-" + uuid4().hex)
                try:
                    _assert_active(analysis_root, transaction)
                    for path in checkpoint_outputs:
                        try:
                            if path.is_file():
                                atomic_write_bytes(diagnostic / path.name, path.read_bytes())
                        except BaseException as secondary:
                            _diagnostic(primary, "Report diagnostic copy failed", secondary=secondary)
                    try:
                        failure = consistency
                        if failure is None or failure.status == "PASS":
                            failure = ReportConsistencyReport("FAIL", False,
                                (ConsistencyIssue("REPORT_PUBLICATION_FAILED", str(primary)),))
                        _write_consistency_evidence(diagnostic / "report_consistency.json", failure, identity)
                    except BaseException as secondary:
                        _diagnostic(primary, "Report diagnostic write failed", secondary=secondary)
                except BaseException as secondary:
                    _diagnostic(primary, "Report diagnostics ownership unavailable", secondary=secondary)
                raise
    except Exception as exc:
        # The owned transaction already attempted every control restoration.
        # Never mutate public controls or initiate a second publication here:
        # entry failure or owner loss may mean another writer owns this root.
        raise ValidationError(f"Final report publication failed: {exc}") from exc
    return generated_outputs


def status(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return checkpoint and major-output status."""
    root = project_root(config)
    store = CheckpointStore(root, config)
    replicas = int(config.get("simulation", {}).get("replicas", 1))
    production = root / "09_md" / ("replica_001/md.xtc" if replicas > 1 else "md.xtc")
    key_outputs = {
        "component_charges": root / "01_structure" / "component_charges.json",
        "topology": root / "02_topology" / "topol.top",
        "ionized": root / "05_ions" / "ionized.gro",
        "solvent_selection": root / "reports" / "solvent_selection_report.md",
        "system_composition": root / "reports" / "system_composition.csv",
        "box_comparison": root / "reports" / "box_comparison.md",
        "md_execution_plan": root / "reports" / "md_execution_plan.md",
        "equilibration_report": root / "reports" / "equilibration_report.html",
        "stage_status": root / "stage_status.json",
        "file_manifest": root / "file_manifest.csv",
        "software_versions": root / "software_versions.txt",
        "production": production,
        "gromacs_benchmark": root / "reports" / "gromacs_benchmark.md",
        "analysis": root / "analysis" / "analysis_summary.json",
        "report": root / "reports" / "final_report.html",
    }
    for index, _identifier in enumerate(selected_component_ids(config), 1):
        key_outputs[f"component_{index}"] = root / "01_structure" / f"component_{index}.pdb"
    workflow_state_path = root / "workflow_state.json"
    try:
        workflow_state = json.loads(workflow_state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        workflow_state = None
    return {
        "project_root": str(root),
        "checks": CheckRecordStore(root).status(),
        "checkpoints": store.status(),
        "workflow_state": workflow_state,
        "outputs": {name: {"path": str(path), "exists": path.is_file(), "size": path.stat().st_size if path.is_file() else 0} for name, path in key_outputs.items()},
    }
