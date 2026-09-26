"""Read-only restart planning and journaled production-MD transactions.

Planning compares configuration and validates existing stage evidence without
mutation. Explicit commit/recovery operations own project-confined writes.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any

from version import __version__

from .checkpoint import (
    CheckpointStore,  # noqa: F401 - compatibility re-export; preview validation is pure
    _record_config_hash_migration,
    _same_output_content,
    file_fingerprints,
    fingerprint,
    output_fingerprints,
)
from .config import (
    has_multicomponent_solution_schema,
    save_yaml,
    solution_definition,
    solution_recipe_definition,
    time_to_ps,
)
from .state_machine.store import _file_lock
from .explicit_buffer import explicit_buffer_definition
from .molecular_ions import is_reviewed_molecular_ion
from .phosphate_buffer import phosphate_buffer_definition
from .solution_catalog import salt_record, species_record


# Windows can briefly hold a destination while an indexer/antivirus or a
# concurrent reader closes its handle.  Keep this bounded and local to the
# atomic journal publication; a persistent denial must still be reported.
_ATOMIC_REPLACE_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)


def _immutable_snapshot(value: object) -> object:
    """Freeze JSON/YAML-shaped data into an audit-safe value snapshot."""

    if isinstance(value, Mapping):
        return tuple(
            (_immutable_snapshot(key), _immutable_snapshot(item))
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        )
    if isinstance(value, (list, tuple)):
        return tuple(_immutable_snapshot(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return tuple(sorted(
            (_immutable_snapshot(item) for item in value), key=repr,
        ))
    if isinstance(value, bytearray):
        return bytes(value)
    return copy.deepcopy(value)


def _immutable_mapping(value: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return a recursively read-only, detached mapping snapshot."""

    def freeze(item: object) -> object:
        if isinstance(item, Mapping):
            return MappingProxyType({
                str(key): freeze(child) for key, child in item.items()
            })
        if isinstance(item, (list, tuple)):
            return tuple(freeze(child) for child in item)
        if isinstance(item, (set, frozenset)):
            return tuple(sorted((freeze(child) for child in item), key=repr))
        if isinstance(item, bytearray):
            return bytes(item)
        return copy.deepcopy(item)

    frozen = freeze(value)
    assert isinstance(frozen, Mapping)
    return frozen


def _json_safe_copy(value: object) -> object:
    """Thaw plan snapshots into mutable JSON/YAML-shaped copies."""

    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, Mapping):
        return {str(key): _json_safe_copy(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return [_json_safe_copy(item) for item in sorted(value, key=repr)]
    if isinstance(value, (tuple, list)):
        return [_json_safe_copy(item) for item in value]
    if isinstance(value, bytearray):
        return bytes(value).hex()
    if isinstance(value, bytes):
        return value.hex()
    return copy.deepcopy(value)


@dataclass(frozen=True)
class RestartChange:
    """One effective configuration change and its invalidation boundary."""

    path: str
    before: object
    after: object
    earliest_stage: str | None
    reason: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "before", _immutable_snapshot(self.before))
        object.__setattr__(self, "after", _immutable_snapshot(self.after))


_DURATION_FIELDS = {
    "simulation.nvt_time_ps": "ps",
    "simulation.npt_time_ps": "ps",
    "simulation.production_time_ns": "ns",
    "simulation.trajectory_interval_ps": "ps",
    "simulation.energy_interval_ps": "ps",
}

_STAGE_RANK = {
    "prepare": 0,
    "em": 1,
    "heating": 2,
    "nvt": 3,
    "npt": 4,
    "md": 5,
}

_MD_FIELDS = {
    "simulation.production_time_ns",
    "simulation.trajectory_interval_ps",
    "simulation.energy_interval_ps",
    "simulation.production_position_restraints",
    "simulation.allow_production_restraints",
    "simulation.production_restraint_reason",
}
_NPT_FIELDS = {
    "simulation.pressure_bar",
    "simulation.npt_time_ps",
    "simulation.equilibration_pressure_coupling",
    "equilibration.require_stable_before_production",
    "workflow.protocol.npt_auto_extend_ps",
    "workflow.protocol.npt_max_total_ps",
}
_NVT_FIELDS = {
    "simulation.temperature_K",
    "simulation.nvt_time_ps",
    "simulation.random_seed",
    "simulation.position_restraints",
    "simulation.timestep_fs",
    "simulation.constraints",
    "simulation.mass_repartition_factor",
    "workflow.protocol.heating.enabled",
    "workflow.protocol.heating.start_K",
    "workflow.protocol.heating.duration_ps",
}
_EM_FIELDS = {
    "simulation.minimization_steps",
    "simulation.em_force_tolerance_kj_mol_nm",
}
_REPLICA_FIELDS = {"simulation.replicas"}
_RUNTIME_PREFIXES = ("hardware.", "analysis.", "free_energy.")
_PREPARE_PREFIXES = (
    "project.input_structure",
    "components.",
    "environment.",
    "forcefield.",
    "ligand.",
    "ligands.",
    "heme.",
    "qm.",
    "box.",
)


def _canonical_scalar(path: str, value: object) -> object:
    if isinstance(value, bool):
        return value
    if path in _DURATION_FIELDS:
        return time_to_ps(value, default_unit=_DURATION_FIELDS[path])
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return copy.deepcopy(value)


def _canonical_mapping(config: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    result: dict[str, Any] = {}
    for raw_key in sorted(config, key=str):
        key = str(raw_key)
        if not prefix and key in {"_config_path", "runtime"}:
            continue
        path = f"{prefix}.{key}" if prefix else key
        value = config[raw_key]
        if isinstance(value, Mapping):
            result[key] = _canonical_mapping(value, path)
        else:
            result[key] = _canonical_scalar(path, value)
    return result


def canonical_restart_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return a sorted, comparison-safe copy of restart-relevant settings."""

    return _canonical_mapping(config)


def _flatten(config: Mapping[str, Any], prefix: str = "") -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in config.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, Mapping):
            result.update(_flatten(value, path))
        else:
            result[path] = value
    return result


def _classify_path(path: str) -> tuple[str | None, str]:
    if path in _REPLICA_FIELDS:
        return None, (
            "Replica count changed; defer reuse and layout decisions to "
            "per-replica planning."
        )
    if path in _MD_FIELDS:
        return "md", "Production-MD input changed; regenerate the production run."
    if path in _NPT_FIELDS:
        return "npt", "Pressure equilibration policy changed; rebuild from NPT."
    if path in _NVT_FIELDS:
        return "nvt", (
            "Dynamics or temperature equilibration changed; rebuild from "
            "the first dynamics stage."
        )
    if path in _EM_FIELDS:
        return "em", "Energy-minimization policy changed; rebuild from EM."
    if path.startswith(_RUNTIME_PREFIXES):
        return None, "Runtime or post-processing setting; apply it to the new attempt."
    if path.startswith(_PREPARE_PREFIXES):
        return "prepare", (
            "Molecular-system preparation input changed; rebuild from "
            "preparation."
        )
    return "prepare", "Unrecognized setting; conservatively rebuild system preparation."


def classify_restart_changes(
    old_config: Mapping[str, Any], new_config: Mapping[str, Any],
) -> tuple[RestartChange, ...]:
    """Compare normalized configurations and classify each effective change."""

    before = _flatten(canonical_restart_config(old_config))
    after = _flatten(canonical_restart_config(new_config))
    changes: list[RestartChange] = []
    for path in sorted(before.keys() | after.keys()):
        old_present = path in before
        new_present = path in after
        old_value = before[path] if old_present else None
        new_value = after[path] if new_present else None
        same_value = old_value == new_value
        if isinstance(old_value, bool) != isinstance(new_value, bool):
            same_value = False
        if old_present == new_present and same_value:
            continue
        stage, reason = _classify_path(path)
        changes.append(RestartChange(path, old_value, new_value, stage, reason))
    return tuple(changes)


def earliest_restart_stage(
    changes: Sequence[RestartChange], *, heating_enabled: bool,
) -> str:
    """Return the earliest invalidated stage, defaulting every restart to MD."""

    stages = [change.earliest_stage for change in changes if change.earliest_stage]
    if not stages:
        return "md"
    effective = [
        "heating" if heating_enabled and stage == "nvt" else stage
        for stage in stages
    ]
    return min(effective, key=_STAGE_RANK.__getitem__)


# ---------------------------------------------------------------------------
# Validated stage-reuse planning
# ---------------------------------------------------------------------------

# The simulation adapter deliberately keeps one stem per stage.  Keeping the
# contract here, instead of guessing from whatever files happen to be in a
# directory, makes a restart preview deterministic and auditable.
_SIMULATION_DIRECTORIES = {
    "em": "06_em",
    "heating": "07_heating",
    "nvt": "07_nvt",
    "npt": "08_npt",
    "md": "09_md",
}
_SIMULATION_STAGES = ("em", "heating", "nvt", "npt", "md")


def _replica_count(config: Mapping[str, Any]) -> int:
    simulation = config.get("simulation", {})
    if not isinstance(simulation, Mapping):
        return 1
    try:
        value = int(simulation.get("replicas", 1) or 1)
    except (TypeError, ValueError):
        return 1
    return max(1, value)


def _restart_heating_enabled(config: Mapping[str, Any]) -> bool:
    workflow = config.get("workflow", {})
    protocol = workflow.get("protocol", {}) if isinstance(workflow, Mapping) else {}
    heating = protocol.get("heating", {}) if isinstance(protocol, Mapping) else {}
    if not isinstance(heating, Mapping):
        return False
    try:
        duration = float(heating.get("duration_ps", 0) or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return bool(heating.get("enabled", False)) and duration > 0


@dataclass(frozen=True)
class StageContract:
    """Filesystem contract for one completed simulation stage.

    ``outputs`` intentionally excludes the TPR.  In the workflow the TPR is
    the stage-specific input recorded by :class:`CheckpointStore`; it is not
    an mdrun output and is therefore validated through ``inputs=[tpr]``.
    """

    stage: str
    replica: int
    stage_dir: Path
    stem: str
    marker_name: str
    tpr: Path
    outputs: tuple[Path, ...]

    @property
    def marker(self) -> str:
        """Compatibility alias used by callers that call it a marker."""

        return self.marker_name

    @property
    def expected_outputs(self) -> tuple[Path, ...]:
        return self.outputs


def _stage_contract(
    root: Path, config: Mapping[str, Any], stage: str, replica: int,
) -> StageContract:
    """Return the exact directory/stem/marker/output contract used by MD.

    EM is shared by all replicas.  Every other stage gets a replica directory
    only for a multi-replica project, matching ``workflow.simulation._paths``.
    """

    if stage not in _SIMULATION_STAGES:
        raise ValueError(f"Unknown simulation stage: {stage}")
    if replica < 1:
        raise ValueError("replica must be a positive integer")
    replicas = _replica_count(config)
    if stage == "em" and replica != 1:
        # There is only one shared EM marker/output set.
        raise ValueError("EM is shared and only has replica 1")
    stage_dir = Path(root) / _SIMULATION_DIRECTORIES[stage]
    if stage != "em" and replicas > 1:
        stage_dir /= f"replica_{replica:03d}"
    stem = stage
    marker_name = "em" if stage == "em" else f"{stage}_r{replica:03d}"
    tpr = stage_dir / f"{stem}.tpr"
    suffixes: list[str] = ["gro", "edr", "log"]
    if stage != "em":
        suffixes.extend(("cpt", "xtc"))
    outputs = [stage_dir / f"{stem}.{suffix}" for suffix in suffixes]
    outputs.append(stage_dir / f"{stem}_summary.xvg")
    # NPT extension diagnostics are a required output whenever extension is
    # enabled in the protocol, just as in ``run_simulations``.
    if stage == "npt":
        workflow = config.get("workflow", {})
        protocol = workflow.get("protocol", {}) if isinstance(workflow, Mapping) else {}
        try:
            extension = float(protocol.get("npt_auto_extend_ps", 0) or 0) if isinstance(protocol, Mapping) else 0.0
        except (TypeError, ValueError):
            extension = 0.0
        if extension > 0:
            outputs.append(stage_dir / "npt_extension.json")
    return StageContract(
        stage=stage,
        replica=replica,
        stage_dir=stage_dir,
        stem=stem,
        marker_name=marker_name,
        tpr=tpr,
        outputs=tuple(outputs),
    )


_WINDOWS_REPARSE_POINT = 0x400


def _is_link_or_reparse(path: Path) -> bool:
    """Recognize links and Windows junction/reparse objects without following."""

    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        attributes = int(getattr(path.lstat(), "st_file_attributes", 0) or 0)
        return bool(attributes & _WINDOWS_REPARSE_POINT)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ValueError(f"Cannot inspect path for reparse traversal: {path}") from exc


def _assert_project_root(path: Path) -> Path:
    """Return an absolute project root after checking every parent component.

    ``Path.resolve()`` must not be used before this check: resolving a root
    symlink or junction would hide the traversal and make all later lexical
    confinement checks operate on a different directory than the caller
    supplied.  Missing final components are allowed (the planner is
    read-only), but any existing link/reparse component is rejected.
    """

    root = Path(path).absolute()
    current = Path(root.anchor) if root.anchor else Path()
    parts = root.parts[1:] if root.anchor else root.parts
    for part in parts:
        current /= part
        if _is_link_or_reparse(current):
            raise ValueError(
                f"Symlink/junction/reparse project root is not allowed: {root}"
            )
    return root


def _assert_confined_path(
    root: Path, candidate: Path, *, inspect_descendants: bool = False,
) -> Path:
    """Return a lexical project path after rejecting every reparse traversal."""

    root = _assert_project_root(Path(root))
    candidate = Path(candidate).absolute()
    try:
        relative = candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path escapes project root: {candidate}") from exc
    current = root
    for part in relative.parts:
        current /= part
        # Check before ``exists`` so broken symlinks are rejected too.
        if _is_link_or_reparse(current):
            raise ValueError(
                f"Symlink/junction/reparse path is not allowed under project root: {candidate}"
            )
        if not current.exists():
            break
    try:
        candidate.resolve(strict=False).relative_to(root.resolve(strict=False))
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"Path escapes project root: {candidate}") from exc
    if inspect_descendants and candidate.is_dir():
        pending = [candidate]
        while pending:
            directory = pending.pop()
            try:
                children = tuple(directory.iterdir())
            except OSError as exc:
                raise ValueError(f"Cannot inspect project path safely: {directory}") from exc
            for child in children:
                _assert_confined_path(root, child)
                if child.is_dir():
                    pending.append(child)
    return candidate


def _readonly_marker_complete(
    root: Path,
    config: Mapping[str, Any],
    marker_path: Path,
    *,
    expected_outputs: Sequence[Path] | None = None,
    expected_inputs: Sequence[Path] | None = None,
    required_output: Path | None = None,
    required_outputs: Sequence[Path] = (),
    required_inputs: Sequence[Path] = (),
    topology_snapshot: Path | None = None,
) -> bool:
    """Apply the checkpoint fingerprint contract without any filesystem write.

    This mirrors the strict, modern branch of ``CheckpointStore.is_complete``
    using its pure helpers.  Legacy markers without input/output fingerprints
    are not reusable during a preview because adopting/upgrading them would be
    a mutation and would lack the exact evidence required by this feature.
    """

    root = _assert_project_root(Path(root))
    marker_path = _assert_confined_path(root, marker_path)
    if not marker_path.is_file():
        return False
    try:
        data = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(data, Mapping):
        return False
    if data.get("step") != marker_path.stem:
        return False
    recorded_output_paths = data.get("outputs")
    recorded_output_fingerprints = data.get("output_fingerprints")
    recorded_inputs = data.get("inputs")
    if (
        not isinstance(recorded_output_paths, list)
        or not recorded_output_paths
        or not isinstance(recorded_output_fingerprints, list)
        or not isinstance(recorded_inputs, list)
    ):
        return False
    outputs = [
        _assert_confined_path(root, Path(str(path)))
        for path in recorded_output_paths
    ]
    if expected_outputs is not None:
        requested = [
            _assert_confined_path(root, path) for path in expected_outputs
        ]
        if [str(path.resolve()) for path in outputs] != [
            str(path.resolve()) for path in requested
        ]:
            return False
        outputs = requested
    input_paths: list[Path] = []
    for item in recorded_inputs:
        if not isinstance(item, Mapping) or "path" not in item:
            return False
        # Original PDB/ligand inputs may live outside the project. They are
        # read-only evidence, never move/delete targets. Reject links on both
        # kinds of input, but confine only project-owned outputs and markers.
        source = Path(str(item["path"])).absolute()
        input_paths.append(_assert_project_root(source))
    if expected_inputs is not None:
        requested_inputs = [
            _assert_project_root(path) for path in expected_inputs
        ]
        if [str(path.resolve()) for path in input_paths] != [
            str(path.resolve()) for path in requested_inputs
        ]:
            return False
        input_paths = requested_inputs
    output_requirements = list(required_outputs)
    if required_output is not None:
        output_requirements.append(required_output)
    output_set = {path.resolve() for path in outputs}
    for requirement in output_requirements:
        required = _assert_confined_path(root, requirement).resolve()
        if required not in output_set:
            return False
    input_set = {path.resolve() for path in input_paths}
    for requirement in required_inputs:
        required = _assert_project_root(requirement).resolve()
        if required not in input_set:
            return False
    try:
        if any(item.get("missing") or int(item.get("size", 0)) <= 0 for item in recorded_inputs):
            return False
        if recorded_inputs != file_fingerprints(input_paths):
            return False
        current_outputs = output_fingerprints(outputs)
    except OSError:
        return False
    if any(
        item.get("missing") or int(item.get("size", 0)) <= 0
        for item in current_outputs
    ):
        return False
    # Planning is stricter than cross-version recovery: it never migrates a
    # marker during preview, and therefore requires the exact baseline hash.
    if data.get("config_hash") != fingerprint(_json_safe_copy(config)):
        return False
    if (
        recorded_output_fingerprints == current_outputs
        or _same_output_content(recorded_output_fingerprints, current_outputs)
    ):
        return True
    if topology_snapshot is not None and marker_path.stem == "topology":
        # solvate/genion intentionally mutate topol.top after the topology
        # marker is written. Authenticate its original bytes through the
        # independently checkpointed pre-solvation snapshot, not by ignoring
        # the topology fingerprint. The caller also verifies topol == postion.
        snapshot = _assert_confined_path(root, topology_snapshot)
        snapshot_fingerprint = output_fingerprints([snapshot])[0]
        topology_path = str((root / "02_topology/topol.top").resolve())
        original_outputs = [
            {**snapshot_fingerprint, "path": topology_path}
            if item.get("path") == topology_path else item
            for item in current_outputs
        ]
        return _same_output_content(recorded_output_fingerprints, original_outputs)
    return False


def _readonly_checkpoint_complete(
    root: Path, config: Mapping[str, Any], contract: StageContract,
) -> bool:
    marker_path = Path(root) / ".checkpoints" / f"{contract.marker_name}.json"
    return _readonly_marker_complete(
        root,
        config,
        marker_path,
        expected_outputs=contract.outputs,
        expected_inputs=(contract.tpr,),
    )


def _preparation_solvent_branch(
    config: Mapping[str, Any],
) -> tuple[tuple[str, ...], Path, tuple[Path, ...]]:
    """Return the exact solvent marker branch and its ion-stage endpoint."""

    phosphate = phosphate_buffer_definition(config)
    explicit = explicit_buffer_definition(config)
    solvation = Path("04_solvation")
    if bool(phosphate.get("enabled")) and bool(explicit.get("enabled")):
        raise ValueError("Only one explicit-buffer preparation branch may be active")
    if bool(phosphate.get("enabled")):
        output = solvation / "phosphate_buffer_solution.gro"
        required = (
            solvation / "solute_with_kh2po4.gro",
            solvation / "solute_with_phosphate.gro",
            output,
            solvation / "phosphate_buffer_composition.json",
        )
        return ("phosphate_buffer_solution",), output, required
    if bool(explicit.get("enabled")):
        output = solvation / "explicit_buffer_solution.gro"
        required = (
            output,
            solvation / "explicit_buffer_composition.json",
        )
        return ("explicit_buffer_solution",), output, required
    if has_multicomponent_solution_schema(config):
        # The canonical system builder always uses the compiled multi-component
        # route.  It writes one water-reference marker and a final mixed box,
        # even when the recipe contains only water or monatomic salts.  Never
        # collapse this recipe back into the legacy single-slot descriptor.
        recipe = solution_recipe_definition(config)
        inserted = []
        position = 0
        for request in recipe.solvents.cosolvents:
            position += 1
            safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", request.identifier).strip("._-")
            inserted.append(solvation / f"solute_with_{safe_id or f'component_{position:03d}'}_{position:03d}.gro")
        for request in recipe.salts:
            record = salt_record(request.salt)
            if record is None:
                continue
            for species_id, _coefficient in record.stoichiometry:
                species = species_record(species_id)
                if species is None or species.execution_capability != "pre_solvation_molecular_component":
                    continue
                position += 1
                safe_id = re.sub(
                    r"[^A-Za-z0-9._-]+", "_", f"{request.identifier}:{species_id}",
                ).strip("._-")
                inserted.append(solvation / f"solute_with_{safe_id or f'component_{position:03d}'}_{position:03d}.gro")
        output = solvation / "mixed_solvent.gro"
        required = (
            solvation / "water_reference.gro",
            *inserted,
            output,
            solvation / "mixed_solvent_composition.json",
        )
        return ("organic_cosolvent_reference", "molecular_ion_solution"), output, required
    solution = solution_definition(config)
    if (
        str(solution.get("category")) == "organic-solvent"
        and float(solution.get("amount", 0) or 0) > 0
    ):
        output = solvation / "mixed_solvent.gro"
        required = (
            solvation / "solute_with_cosolvent.gro",
            output,
            solvation / "organic_cosolvent_composition.json",
        )
        return (
            "organic_cosolvent_reference", "organic_cosolvent",
        ), output, required
    if is_reviewed_molecular_ion(solution):
        output = solvation / "molecular_ion_solution.gro"
        required = (
            solvation / "solute_with_molecular_ion.gro",
            output,
            solvation / "molecular_ion_composition.json",
        )
        return ("molecular_ion_solution",), output, required
    output = solvation / "solvated.gro"
    return ("solvate",), output, (output,)


def _same_file_bytes(left: Path, right: Path) -> bool:
    """Compare the two small topology snapshots without changing metadata."""

    try:
        if left.stat().st_size <= 0 or left.stat().st_size != right.stat().st_size:
            return False
        with left.open("rb") as left_handle, right.open("rb") as right_handle:
            return all(
                left_chunk == right_chunk
                for left_chunk, right_chunk in zip(
                    iter(lambda: left_handle.read(1024 * 1024), b""),
                    iter(lambda: right_handle.read(1024 * 1024), b""),
                )
            )
    except OSError:
        return False


def _preparation_is_reusable(root: Path, config: Mapping[str, Any]) -> bool:
    """Validate the complete applicable preparation chain without mutation."""

    root = Path(root)
    checkpoints = root / ".checkpoints"
    project = config.get("project", {})
    raw_source = (
        Path(str(project.get("input_structure") or ""))
        if isinstance(project, Mapping) else Path()
    )
    source = raw_source if raw_source.is_absolute() else root / raw_source
    staged = root / "input" / "complex_input.pdb"
    clean = root / "01_structure" / "complex_clean.pdb"
    topology = root / "02_topology" / "topol.top"
    topology_coordinates = root / "02_topology" / "complex.gro"
    topology_metadata = root / "02_topology" / "topology_components.json"
    base_topology = root / "02_topology" / "topol_before_solvation.top"
    boxed = root / "03_box" / "boxed.gro"
    preion = root / "02_topology" / "topol_preion.top"
    postion = root / "02_topology" / "topol_postion.top"
    ionized = root / "05_ions" / "ionized.gro"
    ions_tpr = root / "05_ions" / "ions.tpr"
    index = root / "config" / "index.ndx"
    try:
        branch, ion_input_relative, branch_outputs_relative = (
            _preparation_solvent_branch(config)
        )
        ion_input = root / ion_input_relative
        required = (
            (
                "input_conversion",
                {"required_outputs": (staged,), "required_inputs": (source,)},
            ),
            (
                "structure",
                {"required_outputs": (clean,), "required_inputs": (staged,)},
            ),
            (
                "topology",
                {
                    "required_outputs": (
                        topology, topology_coordinates, topology_metadata,
                    ),
                    "required_inputs": (clean,),
                    "topology_snapshot": base_topology,
                },
            ),
            (
                "topology_before_solvation",
                {
                    "expected_outputs": (base_topology,),
                    "required_inputs": (topology_coordinates,),
                },
            ),
            (
                "box",
                {
                    "expected_outputs": (boxed,),
                    "expected_inputs": (topology_coordinates,),
                },
            ),
        )
        for name, expectations in required:
            if not _readonly_marker_complete(
                root, config, checkpoints / f"{name}.json", **expectations,
            ):
                return False

        selected_branch = set(branch)
        solvent_markers = {
            "solvate", "organic_cosolvent_reference", "organic_cosolvent",
            "molecular_ion_solution", "phosphate_buffer_solution",
            "explicit_buffer_solution",
        }
        for name in solvent_markers - selected_branch:
            marker = checkpoints / f"{name}.json"
            # Check the path before querying its type so a broken link cannot
            # masquerade as an absent optional marker.
            _assert_confined_path(root, marker)
            if marker.exists() or marker.is_symlink():
                return False

        if branch and branch[0] == "organic_cosolvent_reference":
            reference = root / "04_solvation" / "water_reference.gro"
            if not _readonly_marker_complete(
                root, config, checkpoints / "organic_cosolvent_reference.json",
                expected_outputs=(reference,), expected_inputs=(boxed,),
            ):
                return False
            branch_inputs = (boxed, reference)
            branch_name = branch[-1]
        else:
            branch_inputs = (
                (boxed, base_topology) if branch == ("solvate",) else (boxed,)
            )
            branch_name = branch[-1]
        if not _readonly_marker_complete(
            root, config, checkpoints / f"{branch_name}.json",
            required_outputs=tuple(root / path for path in branch_outputs_relative),
            required_inputs=branch_inputs,
        ):
            return False
        if not _readonly_marker_complete(
            root, config, checkpoints / "preion_topology.json",
            expected_outputs=(preion,), expected_inputs=(ion_input,),
        ):
            return False
        if not _readonly_marker_complete(
            root, config, checkpoints / "ions.json",
            expected_outputs=(ionized, ions_tpr, postion),
            expected_inputs=(preion, ion_input),
        ):
            return False

        # ``topol.top`` and ``index.ndx`` are the direct EM preparation
        # inputs.  The root topology must be the exact post-ion snapshot;
        # unlike the checkpointed snapshots, the generated index has no
        # marker, so at minimum require a confined, non-empty regular file.
        for path in (topology, postion, index):
            confined = _assert_confined_path(root, path)
            if not confined.is_file() or confined.stat().st_size <= 0:
                return False
        return (
            _topology_state_continuity_ok(topology_metadata)
            and _same_file_bytes(topology, postion)
        )
    except (OSError, RuntimeError, ValueError, TypeError):
        return False


def _topology_state_continuity_ok(metadata_path: Path) -> bool:
    """Refuse to reuse a topology whose resolved state did not reach it.

    Newer builds persist a ``state_continuity`` audit.  If it is present and
    reports ``FAIL``, the topology is internally inconsistent and must be
    rebuilt rather than reused as the MD input (V4 spec section 65).  Legacy
    metadata without the audit stays reusable for backward compatibility.
    """
    path = Path(metadata_path)
    if not path.is_file():
        return True
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    audit = data.get("state_continuity") if isinstance(data, Mapping) else None
    if not isinstance(audit, Mapping):
        # No audit recorded (older build): do not falsely invalidate it.
        return True
    return audit.get("status") == "PASS"


def _stage_is_reusable(
    root: Path, config: Mapping[str, Any], stage: str, replica: int,
) -> bool:
    try:
        contract = _stage_contract(root, config, stage, replica)
    except (TypeError, ValueError):
        return False
    return _readonly_checkpoint_complete(root, config, contract)


def _previous_enabled_stage(stage: str, config: Mapping[str, Any]) -> str | None:
    if stage == "md":
        return "npt"
    if stage == "npt":
        return "nvt"
    if stage == "nvt":
        return "heating" if _restart_heating_enabled(config) else "em"
    if stage == "heating":
        return "em"
    return None


def _required_predecessors(
    stage: str, config: Mapping[str, Any],
) -> tuple[str, ...]:
    """Return enabled predecessors from nearest to oldest."""

    result: list[str] = []
    current = _previous_enabled_stage(stage, config)
    while current is not None:
        result.append(current)
        current = _previous_enabled_stage(current, config)
    return tuple(result)


def _marker_path(root: Path, stage: str, replica: int) -> Path:
    marker = "em" if stage == "em" else f"{stage}_r{replica:03d}"
    return Path(root) / ".checkpoints" / f"{marker}.json"


def _collect_invalidated_markers(
    root: Path,
    decisions: Sequence[ReplicaRestartDecision],
    *,
    old_replicas: int,
    new_replicas: int,
) -> tuple[Path, ...]:
    """Collect existing confined marker files invalidated by the plan."""

    root = _assert_project_root(Path(root))
    checkpoint_dir = _assert_confined_path(
        root, root / ".checkpoints", inspect_descendants=True,
    )
    if not checkpoint_dir.exists():
        return ()
    result: set[Path] = set()

    def add(path: Path) -> None:
        path = _assert_confined_path(root, path)
        if path.is_file():
            result.add(path)

    # Preparation invalidates every completion identity: all of them were
    # ultimately built from preparation outputs.  This also covers optional
    # force-field/ligand/heme/QM checkpoint families without guessing names.
    if any(row.restart_from == "prepare" for row in decisions):
        for marker in checkpoint_dir.glob("*.json"):
            add(marker)
        return tuple(sorted(result, key=lambda path: path.as_posix()))

    for row in decisions:
        if row.restart_from not in _SIMULATION_STAGES:
            continue
        start = _SIMULATION_STAGES.index(row.restart_from)
        for stage in _SIMULATION_STAGES[start:]:
            replica = 1 if stage == "em" else row.replica
            marker = _marker_path(root, stage, replica)
            add(marker)
            add(marker.with_name(marker.stem + "_grompp.json"))
        if row.restart_from == "em":
            for marker in checkpoint_dir.glob("em_restrained_*.json"):
                add(marker)
        add(checkpoint_dir / f"analysis_r{row.replica:03d}.json")
    add(checkpoint_dir / "final_report.json")

    # Rows removed from the new plan still own markers even though no decision
    # row is emitted for them.  Invalidate normal and grompp identities.
    for replica in range(new_replicas + 1, old_replicas + 1):
        for stage in _SIMULATION_STAGES:
            if stage == "em":
                continue
            marker = _marker_path(root, stage, replica)
            add(marker)
            add(marker.with_name(marker.stem + "_grompp.json"))
        add(checkpoint_dir / f"analysis_r{replica:03d}.json")
    return tuple(sorted(result, key=lambda path: path.as_posix()))


@dataclass(frozen=True)
class ReplicaRestartDecision:
    replica: int
    restart_from: str
    reuse_through: str | None
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class RestartArtifact:
    relative_path: Path
    size_bytes: int
    category: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "relative_path", Path(self.relative_path))
        object.__setattr__(self, "size_bytes", int(self.size_bytes))
        object.__setattr__(self, "category", str(self.category))


def _artifact_size(path: Path) -> int:
    if path.is_file():
        try:
            return int(path.stat().st_size)
        except OSError:
            return 0
    if path.is_dir():
        total = 0
        try:
            for child in path.rglob("*"):
                if child.is_file():
                    total += int(child.stat().st_size)
        except OSError:
            return total
        return total
    return 0


def _artifact_has_content(path: Path) -> bool:
    if path.is_file():
        try:
            return path.stat().st_size > 0
        except OSError:
            return False
    if path.is_dir():
        try:
            return any(child.is_file() for child in path.rglob("*"))
        except OSError:
            return False
    return False


def _confined_existing(root: Path, candidate: Path) -> Path | None:
    """Validate an artifact tree and reject linked/reparse descendants."""

    candidate = _assert_confined_path(
        Path(root), Path(candidate), inspect_descendants=True,
    )
    if not candidate.exists():
        return None
    return candidate


def _decision_for_replica(
    root: Path, old: Mapping[str, Any], new: Mapping[str, Any],
    replica: int, policy_stage: str, old_replicas: int,
) -> ReplicaRestartDecision:
    heating_enabled = _restart_heating_enabled(new)
    # Scientific invalidation always outranks replica allocation/layout rules.
    # A force-field/input change cannot retain preparation merely because the
    # requested replica count also changed; likewise for EM changes.
    if policy_stage == "prepare":
        return ReplicaRestartDecision(
            replica, "prepare", None,
            ("系统准备输入发生变化，不能复用下游阶段",),
        )
    if policy_stage == "em":
        return ReplicaRestartDecision(
            replica, "em" if _preparation_is_reusable(root, old) else "prepare", None,
            ("参数变化要求重跑 EM；准备链无效时需先重新准备体系",),
        )

    # Crossing the flat/single and replica-directory layouts invalidates all
    # per-replica equilibration identities, including newly allocated rows.
    # Shared EM remains reusable.  Evaluate this before the new-replica branch
    # so every row in the preview explains the same layout boundary.
    old_count = old_replicas
    new_count = _replica_count(new)
    layout_changed = (old_count == 1) != (new_count == 1)
    if layout_changed:
        start = "heating" if heating_enabled else "nvt"
        reuse = "em" if _stage_is_reusable(root, old, "em", 1) else None
        if reuse is None:
            return ReplicaRestartDecision(
                replica,
                "em" if _preparation_is_reusable(root, old) else "prepare",
                None,
                ("目录布局变化且共享 EM 未通过内容指纹验证；重建共享 EM",),
            )
        return ReplicaRestartDecision(
            replica, start, reuse,
            ("目录布局在单重复与多重复之间变化；重建重复特异平衡",),
        )

    # A newly-created replica must establish independent velocities and
    # equilibration.  Shared EM is safe to reuse when it is valid.
    if replica > old_replicas:
        start = "heating" if heating_enabled else "nvt"
        reuse = "em" if _stage_is_reusable(root, old, "em", 1) else None
        if reuse is None:
            return ReplicaRestartDecision(
                replica,
                "em" if _preparation_is_reusable(root, old) else "prepare",
                None,
                ("新增独立重复，但共享 EM 未通过内容指纹验证；重建共享 EM",),
            )
        return ReplicaRestartDecision(
            replica, start, reuse,
            ("新增独立重复；从共享 EM 后重新平衡",),
        )

    # Walk every predecessor from the requested policy boundary back through
    # EM.  A stage is reusable only when the complete chain it depends on also
    # validates.  When the chain is broken, restart at the oldest invalid
    # predecessor; if EM itself is invalid, preparation is the only safe input.
    start = policy_stage
    if start == "nvt" and heating_enabled:
        start = "heating"
    invalid: list[str] = []
    valid: dict[str, bool] = {}
    for predecessor in _required_predecessors(start, new):
        endpoint_replica = 1 if predecessor == "em" else replica
        valid[predecessor] = _stage_is_reusable(
            root, old, predecessor, endpoint_replica,
        )
        if not valid[predecessor]:
            invalid.append(predecessor)
    if "em" in invalid:
        return ReplicaRestartDecision(
            replica,
            "em" if _preparation_is_reusable(root, old) else "prepare",
            None,
            ("共享 EM 或其输入未通过内容指纹验证；重建共享 EM",),
        )
    if invalid:
        earliest_invalid = min(invalid, key=_STAGE_RANK.__getitem__)
        previous = _previous_enabled_stage(earliest_invalid, new)
        reuse = previous if previous and valid.get(previous, False) else None
        return ReplicaRestartDecision(
            replica, earliest_invalid, reuse,
            (f"{earliest_invalid} 或其输入未通过内容指纹验证",),
        )
    previous = _previous_enabled_stage(start, new)
    reuse = previous if previous and valid.get(previous, False) else None
    reason = (
        "已验证 NPT 及前置端点；重新生成生产输入"
        if start == "md" else "参数变化决定重跑阶段"
    )
    return ReplicaRestartDecision(replica, start, reuse, (reason,))


def _collect_artifacts(
    root: Path, old: Mapping[str, Any], new: Mapping[str, Any],
    decisions: Sequence[ReplicaRestartDecision],
) -> tuple[RestartArtifact, ...]:
    """Collect superseded outputs, collapsing nested paths to one artifact."""

    root = _assert_project_root(Path(root))
    old_count = _replica_count(old)
    new_count = _replica_count(new)
    candidates: list[tuple[Path, str]] = []

    def add(candidate: Path, category: str) -> None:
        confined = _confined_existing(root, candidate)
        if confined is None or not _artifact_has_content(confined):
            return
        candidates.append((confined, category))

    def stage_path(stage: str, replica: int) -> Path:
        return _stage_contract(root, old, stage, replica).stage_dir

    if any(decision.restart_from == "prepare" for decision in decisions):
        # These are generated preparation products.  Preserve the user-owned
        # input directory and project.yaml while removing all outputs that
        # could otherwise masquerade as compatible with a changed system.
        for relative in (
            "01_structure", "02_topology", "03_box", "04_solvation", "05_ions",
            "config/mdp", "config/index.ndx", "config/workflow_definition.yaml",
            "config/validation.json", "config/project_metadata.json",
            "config/environment.yaml", "software_versions.txt", "workflow_state.json",
            "artifacts.json",
            "logs/commands.log", "logs/command_checkpoints",
            ".checks",
            "reports/protocol_preview.md",
            "reports/heme_workflow.json", "reports/heme_workflow.md",
            "reports/md_reference_evidence.yaml",
            "reports/structure_validation.md",
            "reports/structural_water_audit.json",
            "reports/structural_water_audit.md",
            "reports/solvent_selection_report.md",
            "reports/topology_recovery_diff.json",
            "reports/system_composition.csv",
            "reports/system_composition.json",
            "reports/box_comparison.md",
            "reports/box_comparison.json",
            "reports/md_execution_plan.md",
            "reports/md_execution_plan.json",
            "reports/component_charges.md", "reports/protonation.md",
            "reports/ligand_parameterization.json", "reports/buffer_parameterization.json",
            "reports/equilibration_report.html",
        ):
            add(root / relative, "preparation")
        staged_input = root / "input" / "complex_input.pdb"
        project = new.get("project", {})
        configured_input = (
            Path(str(project.get("input_structure", ""))).expanduser()
            if isinstance(project, Mapping) else Path()
        )
        if configured_input and not configured_input.is_absolute():
            configured_input = root / "config" / configured_input
        try:
            is_selected_source = (
                bool(str(configured_input))
                and configured_input.resolve(strict=False) == staged_input.resolve(strict=False)
            )
        except (OSError, RuntimeError):
            is_selected_source = False
        if not is_selected_source:
            add(staged_input, "preparation")

    # Include the affected stage onward for retained replicas.  Per-replica
    # paths avoid hiding removed replicas behind the parent 09_md directory.
    for decision in decisions:
        if decision.replica > old_count:
            continue
        if decision.restart_from == "prepare":
            start_index = 0
        elif decision.restart_from in _SIMULATION_STAGES:
            start_index = _SIMULATION_STAGES.index(decision.restart_from)
        else:
            continue
        for stage in _SIMULATION_STAGES[start_index:]:
            if stage == "em":
                if decision.replica == 1:
                    add(stage_path(stage, 1), "stage")
            else:
                add(stage_path(stage, decision.replica), stage)

    # Removed replicas are never copied into a new layout, so collect all of
    # their stage outputs explicitly (production is the important case for a
    # partial-MD restart).
    if old_count > new_count:
        for replica in range(new_count + 1, old_count + 1):
            for stage in _SIMULATION_STAGES:
                if stage != "em":
                    add(stage_path(stage, replica), stage)

    # Every analysis/report derivative is tied to the superseded trajectory,
    # even when all simulation endpoints are reused.
    for path, category in (
        (root / "analysis", "analysis"),
        (root / "plots", "analysis"),
        (root / "reports" / "ensemble_analysis.json", "report"),
        (root / "reports" / "ensemble_analysis.md", "report"),
        (root / "reports" / "final_report.md", "report"),
        (root / "reports" / "final_report.html", "report"),
        (root / "reports" / "quality_control.md", "report"),
        (root / "reports" / "error_report.md", "report"),
        (root / "reports" / "resume_recovery.json", "report"),
        (root / "reports" / "gromacs_benchmark.md", "report"),
        (root / "reports" / "gromacs_benchmark.json", "report"),
        (root / "reports" / "gromacs_benchmark_progress.json", "report"),
        (root / "file_manifest.csv", "manifest"),
    ):
        add(path, category)

    # Normalize and collapse nested candidates.  A parent directory artifact
    # is sufficient to archive/delete all of its children.
    candidates.sort(key=lambda item: (len(item[0].relative_to(root).parts), item[0].as_posix()))
    selected: list[tuple[Path, str]] = []
    for candidate, category in candidates:
        if any(candidate == parent or candidate.is_relative_to(parent) for parent, _ in selected):
            continue
        selected = [item for item in selected if not item[0].is_relative_to(candidate)]
        selected.append((candidate, category))
    selected.sort(key=lambda item: item[0].relative_to(root).as_posix())
    return tuple(
        RestartArtifact(path.relative_to(root), _artifact_size(path), category)
        for path, category in selected
    )


@dataclass(frozen=True)
class RestartPlan:
    restart_id: str
    project_root: Path
    config_path: Path
    retention: str
    old_config: Mapping[str, Any]
    new_config: Mapping[str, Any]
    changes: tuple[RestartChange, ...]
    replicas: tuple[ReplicaRestartDecision, ...]
    artifacts: tuple[RestartArtifact, ...]
    invalidated_markers: tuple[Path, ...]
    created_at_utc: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "project_root", Path(self.project_root))
        object.__setattr__(self, "config_path", Path(self.config_path))
        object.__setattr__(self, "old_config", _immutable_mapping(self.old_config))
        object.__setattr__(self, "new_config", _immutable_mapping(self.new_config))
        object.__setattr__(self, "changes", tuple(
            RestartChange(
                item.path, item.before, item.after, item.earliest_stage, item.reason,
            ) for item in self.changes
        ))
        object.__setattr__(self, "replicas", tuple(
            ReplicaRestartDecision(
                int(item.replica), str(item.restart_from),
                str(item.reuse_through) if item.reuse_through is not None else None,
                tuple(str(reason) for reason in item.reasons),
            ) for item in self.replicas
        ))
        object.__setattr__(self, "artifacts", tuple(
            RestartArtifact(item.relative_path, item.size_bytes, item.category)
            for item in self.artifacts
        ))
        object.__setattr__(self, "invalidated_markers", tuple(Path(p) for p in self.invalidated_markers))

    @property
    def earliest_stage(self) -> str:
        if not self.replicas:
            return "md"
        return min((row.restart_from for row in self.replicas), key=_STAGE_RANK.__getitem__)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "restart_id": self.restart_id,
            "project_root": str(self.project_root),
            "config_path": str(self.config_path),
            "retention": self.retention,
            "old_config": _json_safe_copy(self.old_config),
            "new_config": _json_safe_copy(self.new_config),
            "changes": _json_safe_copy([asdict(item) for item in self.changes]),
            "replicas": _json_safe_copy([asdict(item) for item in self.replicas]),
            "artifacts": _json_safe_copy([
                {**asdict(item), "relative_path": item.relative_path.as_posix()}
                for item in self.artifacts
            ]),
            "invalidated_markers": [
                path.relative_to(self.project_root).as_posix()
                if path.is_absolute() and path.is_relative_to(self.project_root)
                else path.as_posix()
                for path in self.invalidated_markers
            ],
            "created_at_utc": self.created_at_utc,
            "earliest_stage": self.earliest_stage,
        }


def build_restart_plan(
    project_root: Path,
    config_path: Path,
    old_config: Mapping[str, Any],
    new_config: Mapping[str, Any],
    retention: str,
    *,
    restart_id: str | None = None,
) -> RestartPlan:
    """Build a read-only, per-replica restart plan.

    No files are moved, deleted, or regenerated by this function.  Existing
    checkpoint markers and exact stage fingerprints are consulted to decide
    the earliest safe restart point.
    """

    if retention not in {"archive", "delete"}:
        raise ValueError("retention must be 'archive' or 'delete'")
    root = _assert_project_root(Path(project_root))
    cfg_path = Path(config_path)
    if not cfg_path.is_absolute():
        cfg_path = root / cfg_path
    cfg_path = _assert_confined_path(root, cfg_path)
    try:
        cfg_path.resolve(strict=False).relative_to(root)
    except ValueError as exc:
        raise ValueError("config_path must remain inside project root") from exc
    old = copy.deepcopy(dict(old_config))
    new = copy.deepcopy(dict(new_config))
    changes = classify_restart_changes(old, new)
    policy_stage = earliest_restart_stage(
        changes, heating_enabled=_restart_heating_enabled(new),
    )
    old_count = _replica_count(old)
    new_count = _replica_count(new)
    decisions = tuple(
        _decision_for_replica(root, old, new, replica, policy_stage, old_count)
        for replica in range(1, new_count + 1)
    )

    invalidated_markers = _collect_invalidated_markers(
        root, decisions, old_replicas=old_count, new_replicas=new_count,
    )
    artifacts = _collect_artifacts(root, old, new, decisions)
    timestamp = datetime.now(timezone.utc).isoformat()
    return RestartPlan(
        restart_id=str(restart_id or uuid.uuid4().hex),
        project_root=root,
        config_path=cfg_path,
        retention=retention,
        old_config=old,
        new_config=new,
        changes=changes,
        replicas=decisions,
        artifacts=artifacts,
        invalidated_markers=invalidated_markers,
        created_at_utc=timestamp,
    )


# ---------------------------------------------------------------------------
# Transactional archive/delete engine
# ---------------------------------------------------------------------------

class RestartTransactionError(RuntimeError):
    """Raised when a restart journal or path cannot be safely processed."""


@dataclass(frozen=True)
class RestartCommitResult:
    restart_id: str
    status: str
    archive_path: Path | None
    earliest_stage: str
    attempt: int
    pending_cleanup: bool


def _control_root(root: Path) -> Path:
    return _assert_confined_path(_assert_project_root(root), Path(root) / ".autogmx-control")


def _restart_dir(root: Path) -> Path:
    return _control_root(root) / "restarts"


def _journal_path(root: Path, restart_id: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}", restart_id):
        raise RestartTransactionError("非法重启事务 ID")
    return _assert_confined_path(root, _restart_dir(root) / f"{restart_id}.json")


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    _write_bytes_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))


def _write_bytes_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(len(_ATOMIC_REPLACE_RETRY_DELAYS) + 1):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                # POSIX permission failures are deterministic and should not
                # be delayed.  On Windows, a short sharing/access lock can be
                # transient; bounded retries preserve the original error if
                # the lock is persistent or otherwise genuine.
                if os.name != "nt" or attempt >= len(_ATOMIC_REPLACE_RETRY_DELAYS):
                    raise
                time.sleep(_ATOMIC_REPLACE_RETRY_DELAYS[attempt])
    finally:
        temporary.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RestartTransactionError(f"重启日志无法读取: {path}") from exc
    if not isinstance(data, dict):
        raise RestartTransactionError("重启日志格式无效")
    return data


def _journal_update(path: Path, **updates: Any) -> dict[str, Any]:
    payload = _read_json(path)
    payload.update(updates)
    _write_json_atomic(path, payload)
    return payload


def _relative_path(root: Path, value: str) -> Path:
    relative = Path(value)
    if relative.is_absolute() or not relative.parts or any(part in {".", ".."} for part in relative.parts):
        raise RestartTransactionError(f"事务路径必须是项目内相对路径: {value}")
    try:
        result = _assert_confined_path(root, root / relative, inspect_descendants=True)
    except (ValueError, OSError) as exc:
        raise RestartTransactionError(f"事务路径超出 project root 或含链接: {value}") from exc
    if result == root:
        raise RestartTransactionError("事务不能以项目根目录为目标")
    return result


def _read_journal(root: Path, path: Path) -> dict[str, Any]:
    payload = _read_json(_assert_confined_path(root, path))
    if (payload.get("schema_version") != 1
            or payload.get("restart_id") != path.stem
            or Path(str(payload.get("project_root", ""))) != root
            or path != _journal_path(root, str(payload.get("restart_id", "")))):
        raise RestartTransactionError("重启日志身份或项目路径不一致，必须手动恢复")
    _assert_confined_path(root, Path(str(payload.get("config_path", ""))))
    return payload


def _unfinished_journals(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    directory = _assert_confined_path(root, _restart_dir(root), inspect_descendants=True)
    if not directory.exists():
        return []
    return [(path, payload) for path in sorted(directory.glob("*.json"))
            if (payload := _read_journal(root, path)).get("status") != "cleaned"]


def _restart_lock(root: Path):
    return _file_lock(_assert_confined_path(root, _control_root(root) / "restart.lock"))


def begin_restart_record(project_root: Path, config_path: Path, requested_stop_mode: str) -> str:
    """Create a planned/stopping journal before touching a running process."""
    root = _assert_project_root(Path(project_root))
    try:
        cfg = _assert_confined_path(root, Path(config_path) if Path(config_path).is_absolute() else root / config_path)
    except (ValueError, OSError) as exc:
        raise RestartTransactionError("配置文件必须位于项目根目录内") from exc
    rid = uuid.uuid4().hex
    journal = _journal_path(root, rid)
    payload = {
        "schema_version": 1, "restart_id": rid, "project_root": str(root),
        "autogmx_version": __version__,
        "config_path": str(cfg), "requested_stop_mode": str(requested_stop_mode),
        "status": "planned", "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "config_sha256": hashlib.sha256(cfg.read_bytes()).hexdigest(),
    }
    if requested_stop_mode not in {"safe", "force", "already-stopped"}:
        raise RestartTransactionError("未知停止方式")
    with _restart_lock(root):
        if _unfinished_journals(root):
            raise RestartTransactionError("已有未完成重启事务，请先恢复或取消")
        _write_json_atomic(journal, payload)
        payload["status"] = "stopping"
        _write_json_atomic(journal, payload)
    return rid


def record_restart_stopped(
    project_root: Path, restart_id: str, *, actual_stop_mode: str,
    checkpoint_written: bool,
) -> None:
    root = _assert_project_root(Path(project_root))
    journal = _journal_path(root, restart_id)
    with _restart_lock(root):
        payload = _read_journal(root, journal)
        if payload.get("status") not in {"planned", "stopping"}:
            raise RestartTransactionError("重启事务当前不在停止阶段")
        payload.update({"status": "stopped", "actual_stop_mode": str(actual_stop_mode),
                        "checkpoint_written": bool(checkpoint_written),
                        "stopped_at_utc": datetime.now(timezone.utc).isoformat()})
        _write_json_atomic(journal, payload)


def cancel_restart_record(project_root: Path, restart_id: str, *, reason: str) -> None:
    root = _assert_project_root(Path(project_root))
    journal = _journal_path(root, restart_id)
    with _restart_lock(root):
        payload = _read_journal(root, journal)
        if payload.get("status") not in {"planned", "stopping", "stopped"}:
            raise RestartTransactionError("已开始文件事务，不能取消；请恢复")
        payload.update({"status": "cleaned", "outcome": "cancelled", "reason": str(reason),
                        "cleaned_at_utc": datetime.now(timezone.utc).isoformat()})
        _write_json_atomic(journal, payload)


def _transaction_destination(plan: RestartPlan) -> Path:
    root = _assert_project_root(plan.project_root)
    if plan.retention == "archive":
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return _assert_confined_path(root, root / "restart_archive" / f"{stamp}_{plan.restart_id}")
    if plan.retention == "delete":
        return _assert_confined_path(root, root / ".autogmx-trash" / plan.restart_id)
    raise RestartTransactionError("未知旧结果处理方式")


def _manifest_sources(plan: RestartPlan) -> list[Path]:
    root = _assert_project_root(plan.project_root)
    paths: list[Path] = []
    for item in plan.artifacts:
        paths.append(_relative_path(root, item.relative_path.as_posix()))
    for marker in plan.invalidated_markers:
        paths.append(_assert_confined_path(root, marker))
    # collapse nested entries while preserving parent directories
    unique = sorted(set(paths), key=lambda p: (len(p.relative_to(root).parts), p.as_posix()))
    selected: list[Path] = []
    for path in unique:
        relative = path.relative_to(root)
        if (not relative.parts or relative.parts[0] in {"restart_archive", ".autogmx-trash", ".autogmx-control"}
                or path == plan.config_path or plan.config_path.is_relative_to(path)):
            raise RestartTransactionError(f"不能移动配置或事务控制目录: {path}")
        if not path.exists() and not path.is_symlink():
            continue
        if any(path == parent or path.is_relative_to(parent) for parent in selected):
            continue
        selected.append(path)
    return selected


def _stage_artifacts(root: Path, moved: Sequence[Mapping[str, str]]) -> None:
    for item in moved:
        source = _relative_path(root, item["source"])
        target = _relative_path(root, item["destination"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise RestartTransactionError(f"事务目标已存在: {target}")
        source.rename(target)


def _restore_moved(root: Path, moved: Sequence[Mapping[str, Any]]) -> None:
    for item in reversed(tuple(moved)):
        src = _relative_path(root, str(item["source"]))
        dst = _relative_path(root, str(item["destination"]))
        if src.exists() and dst.exists():
            raise RestartTransactionError(f"回滚目标已被其他文件占用，不覆盖: {src}")
        if not src.exists() and not dst.exists():
            raise RestartTransactionError(f"回滚源与归档同时缺失: {src}")
        if dst.exists():
            src.parent.mkdir(parents=True, exist_ok=True)
            dst.rename(src)


def _record_attempt(root: Path, plan: RestartPlan) -> int:
    path = _assert_confined_path(root, root / ".autogmx-control" / "md_attempt.json")
    attempt = 1  # A restart supersedes the original (first) MD attempt.
    if path.is_file():
        try:
            attempt = max(1, int(_read_json(path).get("attempt", 1)))
        except (ValueError, TypeError) as exc:
            raise RestartTransactionError("MD 尝试次数记录无效") from exc
    attempt += 1
    _write_json_atomic(path, {"attempt": attempt, "restart_id": plan.restart_id,
                               "earliest_stage": plan.earliest_stage,
                               "updated_at_utc": datetime.now(timezone.utc).isoformat()})
    return attempt


def _snapshot_paths(root: Path, cfg: Path) -> list[Path]:
    return [cfg, root / "stage_status.json", root / "workflow_state.json",
            root / "artifacts.json", root / "logs/workflow_events.jsonl",
            _control_root(root) / "md_attempt.json"]


def _retained_marker_migrations(plan: RestartPlan) -> dict[Path, dict[str, Any]]:
    old_hash = fingerprint(_json_safe_copy(plan.old_config))
    new_hash = fingerprint(_json_safe_copy(plan.new_config))
    if old_hash == new_hash or plan.earliest_stage == "prepare":
        return {}
    root = plan.project_root
    candidates: set[Path] = set()
    preparation_valid = _preparation_is_reusable(root, plan.old_config)
    if preparation_valid:
        branch, _, _ = _preparation_solvent_branch(plan.old_config)
        candidates.update(root / ".checkpoints" / f"{name}.json" for name in (
            "input_conversion", "structure", "topology", "topology_before_solvation",
            "box", *branch, "preion_topology", "ions",
        ))
    for decision in plan.replicas:
        for stage in _required_predecessors(decision.restart_from, plan.new_config):
            replica = 1 if stage == "em" else decision.replica
            marker = _marker_path(root, stage, replica)
            candidates.update((marker, marker.with_name(marker.stem + "_grompp.json")))
    migrations: dict[Path, dict[str, Any]] = {}
    for marker in sorted(candidates):
        if marker in plan.invalidated_markers:
            continue
        snapshot = root / "02_topology/topol_before_solvation.top" if preparation_valid else None
        if not _readonly_marker_complete(root, plan.old_config, marker, topology_snapshot=snapshot):
            continue
        data = _read_json(marker)
        _record_config_hash_migration(data, old_hash, new_hash)
        migrations[marker] = data
    return migrations


def _transaction_snapshots(
    root: Path, cfg: Path, retained_markers: Sequence[Path] = (),
) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    _assert_confined_path(root, root / ".workflow_state.lock")
    for path in [*_snapshot_paths(root, cfg), *retained_markers]:
        path = _assert_confined_path(root, path)
        # The existing status stores use this fixed temporary-file name.
        # Validate it too, before any rename/write can follow an old link.
        _assert_confined_path(root, path.with_suffix(path.suffix + ".tmp"))
        result[path.relative_to(root).as_posix()] = path.read_bytes().hex() if path.exists() else None
    return result


def _restore_snapshots(root: Path, snapshots: Mapping[str, Any]) -> None:
    for relative, value in snapshots.items():
        path = _relative_path(root, relative)
        if value is None:
            path.unlink(missing_ok=True)
        else:
            _write_bytes_atomic(path, bytes.fromhex(value))


def _invalidate_restart_state(plan: RestartPlan) -> None:
    """Invalidate affected replica stages and stored graph descendants only."""
    from .stage_status import mark_stages_stale
    from .state_machine.store import WorkflowStore

    for marker in plan.invalidated_markers:
        if marker.exists():
            raise RestartTransactionError(f"旧检查点未移入事务目录: {marker}")
    root = plan.project_root
    detail = f"MD restart {plan.restart_id}: superseded"
    prepare = plan.earliest_stage == "prepare"
    targets: set[tuple[str, int]] = set()
    for decision in plan.replicas:
        start = 0 if decision.restart_from == "prepare" else _SIMULATION_STAGES.index(decision.restart_from)
        for stage in _SIMULATION_STAGES[start:]:
            targets.add((stage, 1 if stage == "em" else decision.replica))
    for replica in range(_replica_count(plan.new_config) + 1, _replica_count(plan.old_config) + 1):
        targets.update((stage, replica) for stage in _SIMULATION_STAGES if stage != "em")
    targets.update(("equilibration_gate", replica) for stage, replica in tuple(targets) if stage == "npt")
    downstream = {"analysis", "analysis_window", "replica_convergence", "report", "final_report"}
    for replica in range(1, max(_replica_count(plan.old_config), _replica_count(plan.new_config)) + 1):
        targets.update((stage, replica) for stage in downstream)
    legacy = root / "stage_status.json"
    if prepare and legacy.is_file():
        for record in _read_json(legacy).get("stages", {}).values():
            if isinstance(record, Mapping) and record.get("stage") and record.get("replica"):
                targets.add((str(record["stage"]), int(record["replica"])))
    for replica in sorted({replica for _, replica in targets}):
        mark_stages_stale(root, {stage for stage, number in targets if number == replica},
                          [replica], detail=detail)
    store = WorkflowStore(root)
    if not store.state_path.is_file():
        return
    state = store.read_state()
    selected = set(downstream)
    for stage, replica in targets:
        selected.update((f"{stage}:r{replica:03d}", f"{stage}:replica_{replica:03d}", stage))
    if ("em", 1) in targets:
        selected.update(node for node in state["nodes"] if node.startswith("em:restrained_"))
    if prepare:
        selected.update(state["nodes"])
    if store.definition_path.is_file():
        _assert_confined_path(root, store.definition_path)
        selected = store.read_definition().descendants(tuple(selected))
    store.mark_stale(selected, detail=detail)


def _validate_transaction_payload(root: Path, payload: Mapping[str, Any]) -> Path:
    """Validate all recovery targets before performing any file operation."""
    rid = str(payload["restart_id"])
    destination = _relative_path(root, str(payload.get("destination", "")))
    rel = destination.relative_to(root)
    retention = payload.get("retention")
    if retention == "delete":
        valid_destination = rel == Path(".autogmx-trash") / rid
    elif retention == "archive":
        valid_destination = (len(rel.parts) == 2 and rel.parts[0] == "restart_archive"
                             and re.fullmatch(r"\d{8}T\d{6}Z_" + re.escape(rid), rel.parts[1]))
    else:
        valid_destination = False
    if not valid_destination:
        raise RestartTransactionError("事务目标不是本次重启专属目录")
    cfg = _assert_confined_path(root, Path(str(payload["config_path"])))
    snapshots = payload.get("snapshots")
    retained = payload.get("retained_markers", [])
    if not isinstance(retained, list) or not all(isinstance(item, str) for item in retained):
        raise RestartTransactionError("保留检查点路径格式无效")
    if len(retained) != len(set(retained)):
        raise RestartTransactionError("保留检查点路径重复")
    for relative in retained:
        marker = _relative_path(root, relative)
        if marker.parent != root / ".checkpoints" or marker.suffix != ".json":
            raise RestartTransactionError("保留检查点路径不一致")
    if not isinstance(snapshots, dict) or set(snapshots) != {
        path.relative_to(root).as_posix() for path in _snapshot_paths(root, cfg)
    } | set(retained):
        raise RestartTransactionError("事务快照路径不一致")
    for relative, value in snapshots.items():
        _relative_path(root, relative)
        if value is not None:
            try:
                bytes.fromhex(value)
            except (ValueError, TypeError) as exc:
                raise RestartTransactionError("事务快照内容无效") from exc
    plan = payload.get("plan")
    if not isinstance(plan, dict) or plan.get("restart_id") != rid:
        raise RestartTransactionError("重跑计划与日志不一致")
    if Path(str(plan.get("project_root", ""))) != root or Path(str(plan.get("config_path", ""))) != cfg:
        raise RestartTransactionError("重跑计划项目路径不一致")
    expected_sources = {str(item["relative_path"]) for item in plan.get("artifacts", ())}
    expected_sources.update(str(item) for item in plan.get("invalidated_markers", ()))
    if any(Path(marker).is_relative_to(Path(source)) for marker in retained for source in expected_sources):
        raise RestartTransactionError("保留检查点与作废文件重叠")
    manifest = payload.get("moved")
    if not isinstance(manifest, list) or len(manifest) != len({item.get("source") for item in manifest}):
        raise RestartTransactionError("事务清单格式无效或包含重复路径")
    sources = {str(item.get("source", "")) for item in manifest}
    if sources != expected_sources:
        raise RestartTransactionError("事务清单与计划路径不一致")
    checked: list[Path] = []
    for item in manifest:
        source = _relative_path(root, str(item["source"]))
        target = _relative_path(root, str(item["destination"]))
        relative = source.relative_to(root)
        if (relative.parts[0] in {"restart_archive", ".autogmx-trash", ".autogmx-control"}
                or source == cfg or cfg.is_relative_to(source)
                or target != destination / relative):
            raise RestartTransactionError("事务清单包含受保护路径")
        if any(source == path or source.is_relative_to(path) or path.is_relative_to(source) for path in checked):
            raise RestartTransactionError("事务清单存在路径重叠")
        checked.append(source)
    return destination


def _remove_restart_directory(root: Path, payload: Mapping[str, Any]) -> None:
    destination = _validate_transaction_payload(root, payload)
    if destination.exists():
        shutil.rmtree(destination)


def _rollback_transaction(root: Path, payload: Mapping[str, Any]) -> None:
    _validate_transaction_payload(root, payload)
    _restore_moved(root, payload["moved"])
    _restore_snapshots(root, payload["snapshots"])
    _remove_restart_directory(root, payload)


def _result_from_payload(payload: Mapping[str, Any], *, status: str | None = None, pending: bool = False) -> RestartCommitResult:
    archive = payload.get("archive_path")
    return RestartCommitResult(str(payload.get("restart_id", "")), status or str(payload.get("status", "cleaned")),
                               Path(str(archive)) if archive else None,
                               str(payload.get("earliest_stage", "md")), int(payload.get("attempt", 0) or 0), pending)


def commit_restart(plan: RestartPlan) -> RestartCommitResult:
    from .project_lock import project_run_lock
    with project_run_lock(plan.project_root, plan.config_path, operation='restart'):
        return _commit_restart_locked(plan)


def _commit_restart_locked(plan: RestartPlan) -> RestartCommitResult:
    """Atomically supersede production derivatives, with rollback before commit."""
    root = _assert_project_root(plan.project_root)
    journal = _journal_path(root, plan.restart_id)
    cfg = _assert_confined_path(root, plan.config_path)
    with _restart_lock(root):
        payload = _read_journal(root, journal)
        if payload.get("status") != "stopped":
            raise RestartTransactionError("重启事务尚未安全停止，无法提交")
        if any(path != journal for path, _ in _unfinished_journals(root)):
            raise RestartTransactionError("另一个未完成重启事务需要恢复")
        if payload.get("config_path") != str(cfg) or payload.get("config_sha256") != hashlib.sha256(cfg.read_bytes()).hexdigest():
            raise RestartTransactionError("原配置已改变，请重新生成重跑计划")
        current = build_restart_plan(root, cfg, _json_safe_copy(plan.old_config),
                                     _json_safe_copy(plan.new_config), plan.retention,
                                     restart_id=plan.restart_id)
        for field in ("artifacts", "invalidated_markers", "replicas"):
            if getattr(current, field) != getattr(plan, field):
                raise RestartTransactionError("文件或前置阶段在预览后改变，请重新生成计划")
        destination = _transaction_destination(plan)
        if destination.exists():
            raise RestartTransactionError(f"事务目录已存在，拒绝覆盖: {destination}")
        migrations = _retained_marker_migrations(plan)
        snapshots = _transaction_snapshots(root, cfg, tuple(migrations))
        moved = [{"source": source.relative_to(root).as_posix(),
                  "destination": (destination / source.relative_to(root)).relative_to(root).as_posix()}
                 for source in _manifest_sources(plan)]
        payload.update({"plan": plan.to_dict(), "retention": plan.retention,
                        "earliest_stage": plan.earliest_stage,
                        "snapshots": snapshots, "moved": moved,
                        "retained_markers": [path.relative_to(root).as_posix() for path in migrations],
                        "destination": destination.relative_to(root).as_posix(),
                        "archive_path": str(destination) if plan.retention == "archive" else None,
                        "status": "staged"})
        _validate_transaction_payload(root, payload)
        # Write-ahead: recording every intended move BEFORE the first rename
        # also covers abrupt process exits in the middle of staging.
        _write_json_atomic(journal, payload)
        try:
            destination.mkdir(parents=True)
            _write_bytes_atomic(destination / "project.before.yaml", cfg.read_bytes())
            save_yaml(_json_safe_copy(plan.new_config), destination / "project.after.yaml")
            _write_json_atomic(destination / "restart-plan.json", plan.to_dict())
            _write_json_atomic(destination / "file-manifest.json", {"entries": moved})
            _stage_artifacts(root, moved)
            _write_bytes_atomic(cfg, (destination / "project.after.yaml").read_bytes())
            _invalidate_restart_state(plan)
            for marker, data in migrations.items():
                _write_json_atomic(marker, data)
            attempt = _record_attempt(root, plan)
            payload.update({"status": "committed", "attempt": attempt})
            _write_json_atomic(journal, payload)
        except Exception as exc:
            # If replacement succeeded but the caller received an error,
            # the committed journal remains the authoritative commit point.
            on_disk = _read_journal(root, journal)
            if on_disk.get("status") == "committed":
                raise RestartTransactionError("事务已提交，请恢复以完成后续清理") from exc
            try:
                _rollback_transaction(root, payload)
            except Exception as rollback_exc:
                payload.update({"status": "failed", "rollback_status": "failed", "error": str(rollback_exc)})
                _write_json_atomic(journal, payload)
                raise RestartTransactionError("重启事务回滚失败，请检查重启日志") from rollback_exc
            payload.update({"status": "cleaned", "rollback_status": "complete", "outcome": "rolled_back", "error": str(exc)})
            _write_json_atomic(journal, payload)
            raise
        if plan.retention == "delete":
            try:
                _remove_restart_directory(root, payload)
            except OSError:
                return _result_from_payload(payload, status="committed", pending=True)
        payload["status"] = "cleaned"
        payload["cleaned_at_utc"] = datetime.now(timezone.utc).isoformat()
        _write_json_atomic(journal, payload)
        return _result_from_payload(payload, status="cleaned")


def recover_restart_transaction(project_root: Path) -> RestartCommitResult | None:
    from .project_lock import project_run_lock
    root = _assert_project_root(Path(project_root))
    if not _assert_confined_path(root, _restart_dir(root), inspect_descendants=True).exists():
        return None
    with project_run_lock(root, operation='restart'):
        return _recover_restart_locked(root)


def _recover_restart_locked(project_root: Path) -> RestartCommitResult | None:
    root = _assert_project_root(Path(project_root))
    if not _assert_confined_path(root, _restart_dir(root), inspect_descendants=True).exists():
        return None
    with _restart_lock(root):
        unfinished = _unfinished_journals(root)
        if not unfinished:
            return None
        if len(unfinished) != 1:
            raise RestartTransactionError("存在多个未完成重启事务，需检查日志恢复")
        journal, payload = unfinished[0]
        status = payload.get("status")
        if status in {"planned", "stopping", "stopped"}:
            if any(key in payload for key in ("moved", "snapshots", "destination")):
                raise RestartTransactionError("事务阶段与文件清单不一致")
            payload.update({"status": "cleaned", "outcome": "recovered-without-file-work"})
        elif status == "staged" or (status == "failed" and payload.get("rollback_status") == "failed"):
            _rollback_transaction(root, payload)
            payload.update({"status": "cleaned", "recovered": "rolled_back"})
        elif status == "committed":
            _validate_transaction_payload(root, payload)
            if payload.get("retention") == "delete":
                try:
                    _remove_restart_directory(root, payload)
                except OSError:
                    return _result_from_payload(payload, status="committed", pending=True)
            payload["status"] = "cleaned"
        else:
            raise RestartTransactionError("重启事务状态无法自动恢复，请检查重启日志")
        _write_json_atomic(journal, payload)
        return _result_from_payload(payload, status="cleaned")


def assert_restart_ready(project_root: Path) -> None:
    root = _assert_project_root(Path(project_root))
    if _unfinished_journals(root):
        raise RestartTransactionError("存在未完成的重启事务，请先恢复重启日志")
