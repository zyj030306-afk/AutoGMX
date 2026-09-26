"""Stage-specific scientific identities used by checkpoint and resume logic.

The configuration hash used by older AutoGMX releases is intentionally kept as
an audit field, but it is not a sufficient scientific cache key: a harmless UI
change and a force-field change are both configuration changes.  This module
projects only the inputs that determine a stage's molecular system and gives
each projection a stable digest.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, is_dataclass
from pathlib import Path
from typing import Any, Mapping

from .checkpoint import file_fingerprints


SCIENTIFIC_IDENTITY_SCHEMA_VERSION = 2

IDENTITY_MATCH = "MATCH"
IDENTITY_DIFFERENT = "SCIENTIFIC_DIFFERENCE"
IDENTITY_UNKNOWN = "UNKNOWN"
IDENTITY_UNRESOLVED = "UNRESOLVED_DIFFERENCE"


def _jsonable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _jsonable(asdict(value))
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        return _jsonable(as_dict())
    if isinstance(value, Mapping):
        return {str(key): _jsonable(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value.resolve())
    if isinstance(value, set):
        return sorted((_jsonable(item) for item in value), key=lambda item: repr(item))
    return value


def _digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(_jsonable(payload), sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _path_value(config: Mapping[str, Any], key: str) -> Path | None:
    project = config.get("project", {})
    if not isinstance(project, Mapping):
        return None
    raw = str(project.get(key) or "").strip()
    return Path(raw).expanduser().resolve() if raw else None


def _file_identity(paths: list[Path]) -> list[dict[str, Any]]:
    # ``file_fingerprints`` includes the resolved path to prevent accidentally
    # treating two different user inputs as the same scientific source.
    return file_fingerprints(paths) if paths else []


def _forcefield_projection(config: Mapping[str, Any]) -> dict[str, Any]:
    forcefield = config.get("forcefield", {})
    if not isinstance(forcefield, Mapping):
        forcefield = {}
    return {
        "protein": str(forcefield.get("protein") or "").lower(),
        "water": str(forcefield.get("water") or "").lower(),
        "ligand": str(forcefield.get("ligand") or "").lower(),
        "ligand_charge_method": str(forcefield.get("ligand_charge_method") or "").lower(),
    }


def _component_projection(config: Mapping[str, Any]) -> dict[str, Any]:
    components = config.get("components", {})
    components = components if isinstance(components, Mapping) else {}
    selected = components.get("selected", ())
    if not isinstance(selected, (list, tuple)):
        selected = ()
    return {
        "selected": [str(item) for item in selected],
        "proteins": [str(item) for item in components.get("proteins", ())]
        if isinstance(components.get("proteins", ()), (list, tuple)) else [],
        "ligands": [str(item) for item in components.get("ligands", ())]
        if isinstance(components.get("ligands", ()), (list, tuple)) else [],
        "primary_ligand": components.get("primary_ligand"),
        "mode": components.get("mode"),
    }


def _ligand_projection(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    sources: list[tuple[str, Mapping[str, Any]]] = []
    default = config.get("ligand", {})
    if isinstance(default, Mapping):
        sources.append(("ligand", default))
    per_ligand = config.get("ligands", {})
    if isinstance(per_ligand, Mapping):
        sources.extend((str(identifier), item) for identifier, item in per_ligand.items() if isinstance(item, Mapping))
    rows: list[dict[str, Any]] = []
    for identifier, value in sorted(sources, key=lambda item: item[0]):
        row = {
            "id": identifier,
            "parameterization": str(value.get("parameterization") or "import").lower(),
            "forcefield_family": str(value.get("forcefield_family") or "").lower(),
            "residue_name": value.get("residue_name"),
            "net_charge": value.get("net_charge"),
            "net_charge_override": value.get("net_charge_override"),
            "ligand_state_mode": value.get("ligand_state_mode"),
            "ligand_preparation_ph": value.get("ligand_preparation_ph"),
            "smiles": value.get("smiles"),
            "canonical_smiles": value.get("canonical_smiles"),
            "inchi": value.get("inchi"),
            "state_id": value.get("state_id"),
            "state_fingerprint": value.get("state_fingerprint")
            or value.get("chemical_state_fingerprint"),
            "multiplicity": value.get("multiplicity"),
        }
        paths = []
        for key in ("itp", "gro", "prm", "top"):
            raw = str(value.get(key) or "").strip()
            if raw:
                paths.append(Path(raw).expanduser().resolve())
        row["parameter_sources"] = _file_identity(paths)
        for key in ("selected_state", "chemical_state", "state_provenance"):
            if key in value:
                row[key] = _jsonable(value.get(key))
        rows.append(row)
    return rows


def _solution_parameter_projection(config: Mapping[str, Any]) -> dict[str, Any]:
    """Capture component chemistry/parameter sources omitted by recipe math.

    ``SolutionRecipe`` is authoritative for composition, but legacy imported
    components and reviewed new-schema topology references also carry
    scientific identity.  Keeping that evidence beside the canonical recipe
    prevents a same-name Methanol/NH4+/HTris+ parameter package replacement
    from being mistaken for the old molecular system.
    """

    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    legacy = environment.get("solution", {})
    legacy = legacy if isinstance(legacy, Mapping) else {}
    semantic_keys = (
        "category", "component", "amount", "unit", "incorporation",
        "parameterization", "smiles", "forcefield_family",
        "molar_mass_g_mol", "density_g_ml", "molecular_ion_charge",
        "counterion", "counterion_charge", "residue_name", "molecule_name",
        "chemical_state_fingerprint", "state_fingerprint", "multiplicity",
    )
    legacy_paths = [
        Path(str(legacy[key])).expanduser().resolve()
        for key in ("itp", "gro", "prm", "top", "parameter_manifest")
        if str(legacy.get(key) or "").strip()
    ]
    result: dict[str, Any] = {
        "legacy_component": {
            **{key: _jsonable(legacy.get(key)) for key in semantic_keys if key in legacy},
            "parameter_sources": _file_identity(legacy_paths),
        }
    }

    solvents = environment.get("solvents", {})
    solvents = solvents if isinstance(solvents, Mapping) else {}
    raw_cosolvents = solvents.get("cosolvents", ())
    rows: list[dict[str, Any]] = []
    if isinstance(raw_cosolvents, (list, tuple)):
        for index, item in enumerate(raw_cosolvents):
            if not isinstance(item, Mapping):
                rows.append({"index": index, "unresolved": _jsonable(item)})
                continue
            paths = []
            for key in ("topology_reference", "itp", "gro", "prm", "top", "parameter_manifest"):
                raw = str(item.get(key) or "").strip()
                if raw:
                    paths.append(Path(raw).expanduser().resolve())
            rows.append({
                "id": item.get("id"),
                "species": item.get("species"),
                "parameter_status": item.get("parameter_status"),
                "parameterization": item.get("parameterization"),
                "forcefield_family": item.get("forcefield_family"),
                "smiles": item.get("smiles"),
                "formal_charge": item.get("formal_charge"),
                "state_fingerprint": item.get("state_fingerprint")
                or item.get("chemical_state_fingerprint"),
                "parameter_sources": _file_identity(paths),
            })
    result["cosolvent_parameters"] = rows
    return result


def _solution_projection(config: Mapping[str, Any]) -> dict[str, Any]:
    try:
        from .solution_schema import solution_recipe_to_dict, normalize_solution_recipe

        recipe = normalize_solution_recipe(config)
        value: Any = solution_recipe_to_dict(recipe)
    except Exception as exc:
        # Identity construction must not turn a useful configuration error into
        # an opaque cache failure.  The exception type/message itself makes the
        # identity distinct and the normal validation path still reports it.
        value = {"normalization_error": f"{type(exc).__name__}: {exc}"}
    return _jsonable(value)


_P450_REDOX_PART_FIELDS = ("kind", "name", "confirmed", "provenance")
_P450_STATE_FIELDS = (
    "state", "oxidation_state", "spin_state", "multiplicity",
    "coordination_number", "proximal_ligand", "distal_ligand",
    "reactive_oxygen_species", "oxygen_protonation_state",
    "parameter_source", "validated", "electronic_state",
)
_P450_METADATA_FIELDS = (
    "route", "route_id", "route_identifier", "route_version",
    "template", "template_id", "template_identifier", "template_version",
    "parameter_source", "parameter_provenance", "parameter_set",
    "parameter_set_id", "provenance",
)
_P450_PATH_KEYS = {
    "path", "file", "directory", "input", "output", "topology",
    "coordinates", "reference", "manifest", "bundle", "cp2k_input",
    "imported_topology", "imported_coordinates", "template_directory",
    "parameter_file", "topology_reference", "prmtop", "parm7", "inpcrd",
    "rst7", "gro", "itp", "top", "prm", "mdp", "tpr", "index",
    "custom_cp2k_input", "gromacs_topology", "gromacs_coordinates",
    "validation_tpr", "route_evidence",
}
_P450_PRIVATE_KEYS = (
    "password", "passwd", "secret", "token", "credential", "api_key",
    "private_key", "authorization", "cookie",
)
_P450_PROCESS_KEYS = ("process", "pid", "handle", "session", "runner")
_P450_MECHANISTIC_CLASSES = {
    "CONVENTIONAL_MONOOXYGENASE", "PEROXYGENASE",
    "PEROXIDE_METABOLIZING_ATYPICAL",
}
_P450_CATALYTIC_MODES = {"FIXED_STATE"}
_P450_UNRESOLVED_VALUES = {"", "UNKNOWN", "UNRESOLVED", "UNCONFIRMED", "CUSTOM"}
_P450_SYSTEM_INPUT_FIELDS = {
    "route_evidence", "prepared_coordinate", "prepared_coordinates",
    "prepared_topology", "coordinate_identity", "assembly_evidence",
    "assembly_manifest", "system_evidence",
}
_P450_MD_INPUT_FIELDS = {
    "qmmm", "qm_charge", "qm_multiplicity", "qm_method", "qm_group",
    "cp2k_input", "qmmm_controls", "md_controls",
}


def _p450_mapping(value: Any, label: str) -> Mapping[str, Any]:
    """Return a model/mapping as a mapping without applying model defaults."""

    if isinstance(value, Mapping):
        return value
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        converted = to_dict()
        if isinstance(converted, Mapping):
            return converted
    raise TypeError(f"{label} must be a mapping or expose to_dict()")


def _p450_is_private_key(key: object) -> bool:
    name = str(key).strip().lower()
    return any(marker in name for marker in _P450_PRIVATE_KEYS)


def _p450_is_process_key(key: object) -> bool:
    name = str(key).strip().lower()
    return any(marker in name for marker in _P450_PROCESS_KEYS)


def _p450_is_path_key(key: object) -> bool:
    name = str(key).strip().lower()
    return (
        name in _P450_PATH_KEYS
        or name.endswith(("_path", "_file", "_directory", "_reference", "_manifest", "_bundle"))
    )


def _p450_structured_value(value: Any) -> Any:
    """Expose supported model shapes before recursive filtering."""

    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    for method_name in ("to_dict", "as_dict"):
        method = getattr(value, method_name, None)
        if callable(method):
            converted = method()
            if converted is not value:
                return converted
    return value


def _p450_collect_paths(
    value: Any, paths: dict[str, Path], *, force: bool = False,
    role: str = "parameter_source",
    roles: dict[str, dict[str, Path]] | None = None,
) -> None:
    if value is None:
        return
    converted = _p450_structured_value(value)
    if converted is not value:
        _p450_collect_paths(
            converted, paths, force=force, role=role, roles=roles,
        )
        return
    if isinstance(value, Mapping):
        has_path_key = any(_p450_is_path_key(key) for key in value)
        for key in sorted(value, key=str):
            if _p450_is_private_key(key) or _p450_is_process_key(key):
                continue
            name = str(key).strip().lower()
            _p450_collect_paths(
                value[key], paths,
                force=(
                    _p450_is_path_key(key)
                    or (
                        force and not has_path_key
                        and name not in {"size", "sha256", "missing"}
                    )
                ),
                role=f"{role}.{key}" if role else str(key),
                roles=roles,
            )
        return
    if isinstance(value, (list, tuple, set)):
        items = sorted(value, key=repr) if isinstance(value, set) else value
        for index, item in enumerate(items):
            _p450_collect_paths(
                item, paths, force=force, role=f"{role}[{index}]", roles=roles,
            )
        return
    if isinstance(value, (str, Path)) and (force or isinstance(value, Path)):
        text = str(value).strip()
        if text and "://" not in text:
            path = Path(text).expanduser().resolve()
            if path.is_dir():
                files = sorted(
                    (item.resolve() for item in path.rglob("*") if item.is_file()),
                    key=str,
                )
                if files:
                    for item in files:
                        paths[str(item)] = item
                        if roles is not None:
                            roles.setdefault(role, {})[str(item)] = item
                else:
                    # Existing file-fingerprint semantics represent a directory
                    # itself as ``missing: true``.  Keeping that record makes an
                    # empty directory (and a not-yet-created directory) visible.
                    paths[str(path)] = path
                    if roles is not None:
                        roles.setdefault(role, {})[str(path)] = path
            else:
                paths[str(path)] = path
                if roles is not None:
                    roles.setdefault(role, {})[str(path)] = path


def _p450_safe_metadata(value: Any) -> Any:
    """Keep stable, non-secret metadata while representing paths by hashes."""

    converted = _p450_structured_value(value)
    if converted is not value:
        return _p450_safe_metadata(converted)
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key in sorted(value, key=str):
            if (
                _p450_is_private_key(key)
                or _p450_is_process_key(key)
                or _p450_is_path_key(key)
            ):
                continue
            result[str(key)] = _p450_safe_metadata(value[key])
        return result
    if isinstance(value, (list, tuple, set)):
        items = sorted(value, key=repr) if isinstance(value, set) else value
        return [_p450_safe_metadata(item) for item in items]
    return _jsonable(value)


def _p450_role_fingerprints(
    roles: Mapping[str, Mapping[str, Path]],
) -> list[dict[str, Any]]:
    return [
        {
            "role": role,
            "files": _file_identity([role_paths[key] for key in sorted(role_paths)]),
        }
        for role, role_paths in sorted(roles.items())
    ]


def _p450_normalization_error(exc: Exception) -> dict[str, Any]:
    return {
        "configured": True,
        "fields": {},
        "normalization_error": f"{type(exc).__name__}: {exc}",
    }


def p450_identity_projection(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return the canonical, fail-closed P450 scientific projection.

    Missing P450 configuration is distinct from partially configured chemistry.
    All exceptions are represented in the projection so identity construction
    itself never hides the actionable configuration problem.
    """

    try:
        if not isinstance(config, Mapping):
            raise TypeError("config must be a mapping")
        if "p450" not in config or config.get("p450") is None:
            return {"configured": False, "fields": {}}
        p450 = config.get("p450")
        if not isinstance(p450, Mapping):
            raise TypeError("p450 must be a mapping")
        if not p450:
            raise ValueError("p450 mapping is incomplete")

        mechanism_raw = p450.get("mechanistic_class")
        mode_raw = p450.get("catalytic_mode")
        if not isinstance(mechanism_raw, str) or not isinstance(mode_raw, str):
            raise ValueError("mechanistic_class and catalytic_mode are required")
        mechanism = mechanism_raw.strip().upper()
        catalytic_mode = mode_raw.strip().upper()
        if mechanism not in _P450_MECHANISTIC_CLASSES:
            raise ValueError("mechanistic_class is unknown or unresolved")
        if catalytic_mode not in _P450_CATALYTIC_MODES:
            raise ValueError("catalytic_mode is unknown or unresolved")

        redox_raw = _p450_mapping(p450.get("redox"), "p450.redox")
        if "electron_source_model" in redox_raw:
            # Legacy migration belongs exclusively to the established adapter.
            from .p450.models import P450RedoxInputModel

            redox_raw = P450RedoxInputModel.from_dict(redox_raw).to_dict()
        donor_raw = _p450_mapping(redox_raw.get("electron_donor"), "p450.redox.electron_donor")
        oxidant_raw = _p450_mapping(redox_raw.get("oxidant_source"), "p450.redox.oxidant_source")
        redox = {
            "electron_donor": {
                key: _p450_safe_metadata(donor_raw.get(key))
                for key in _P450_REDOX_PART_FIELDS
            },
            "oxidant_source": {
                key: _p450_safe_metadata(oxidant_raw.get(key))
                for key in _P450_REDOX_PART_FIELDS
            },
            "peroxide_shunt": _p450_safe_metadata(redox_raw.get("peroxide_shunt")),
            "provenance": _p450_safe_metadata(redox_raw.get("provenance")),
        }
        if not isinstance(redox["electron_donor"]["kind"], str) or not redox["electron_donor"]["kind"].strip():
            raise ValueError("electron donor kind is required")
        if not isinstance(redox["oxidant_source"]["kind"], str) or not redox["oxidant_source"]["kind"].strip():
            raise ValueError("oxidant source kind is required")
        if redox["electron_donor"]["kind"].strip().upper() in _P450_UNRESOLVED_VALUES:
            raise ValueError("electron donor kind is unknown or unresolved")
        if redox["oxidant_source"]["kind"].strip().upper() in _P450_UNRESOLVED_VALUES:
            raise ValueError("oxidant source kind is unknown or unresolved")
        if redox["electron_donor"]["confirmed"] is not True:
            raise ValueError("electron donor confirmation is required")
        if redox["oxidant_source"]["confirmed"] is not True:
            raise ValueError("oxidant source confirmation is required")

        state_raw = _p450_mapping(p450.get("catalytic_state"), "p450.catalytic_state")
        catalytic_state = {
            key: _p450_safe_metadata(state_raw.get(key)) for key in _P450_STATE_FIELDS
        }
        if not isinstance(catalytic_state["state"], str) or not catalytic_state["state"].strip():
            raise ValueError("catalytic state is required")
        if catalytic_state["state"].strip().upper() in _P450_UNRESOLVED_VALUES:
            raise ValueError("catalytic state is unknown or unresolved")
        if catalytic_state["validated"] is not True:
            raise ValueError("catalytic state validation is required")

        from .p450.models import P450CatalyticState, P450RedoxInputModel
        from .p450.state_registry import P450StateRegistry
        from .p450.validators import MechanismRedoxConsistencyValidator

        redox_model = P450RedoxInputModel.from_dict(redox)
        redox_issues = MechanismRedoxConsistencyValidator.validate(
            mechanism, redox_model, catalytic_mode,
            p450.get("provenance") if isinstance(p450.get("provenance"), Mapping) else None,
        )
        if redox_issues:
            codes = ", ".join(str(item.code) for item in redox_issues)
            raise ValueError(f"unresolved P450 redox identity: {codes}")
        state_model = P450CatalyticState.from_dict(catalytic_state)
        state_issues = P450StateRegistry.validate(state_model)
        if state_issues:
            codes = ", ".join(str(item.get("code") or "P450_STATE_UNCONFIRMED") for item in state_issues)
            raise ValueError(f"unresolved P450 catalytic state: {codes}")

        paths: dict[str, Path] = {}
        path_roles: dict[str, dict[str, Path]] = {}
        for key in (
            "parameter_sources", "template_directory", "parameter_file",
            "topology_reference",
        ):
            if key in p450:
                _p450_collect_paths(
                    p450.get(key), paths, force=True, role=key, roles=path_roles,
                )
        qm = p450.get("qm")
        if qm is not None:
            qm_mapping = _p450_mapping(qm, "p450.qm")
            _p450_collect_paths(
                qm_mapping, paths, role="qm", roles=path_roles,
            )
        else:
            qm_mapping = {}
        qmmm = p450.get("qmmm")
        qmmm_mapping = _p450_mapping(qmmm, "p450.qmmm") if qmmm is not None else {}
        route_evidence = p450.get("route_evidence")
        route_evidence_mapping = (
            _p450_mapping(route_evidence, "p450.route_evidence")
            if route_evidence is not None else {}
        )
        _p450_collect_paths(
            qmmm_mapping, paths, role="qmmm", roles=path_roles,
        )
        _p450_collect_paths(
            route_evidence_mapping, paths, role="route_evidence", roles=path_roles,
        )
        # Canonical metadata is sanitized below, which intentionally removes
        # path-bearing keys.  Fingerprint those paths first so provenance such
        # as ``parameter_provenance.source_file`` remains scientifically
        # visible instead of disappearing from both metadata and identity.
        for key in _P450_METADATA_FIELDS:
            if key in p450:
                _p450_collect_paths(
                    p450.get(key), paths, role=key, roles=path_roles,
                )
        _p450_collect_paths(
            redox_raw, paths, role="redox", roles=path_roles,
        )
        _p450_collect_paths(
            state_raw, paths, role="catalytic_state", roles=path_roles,
        )

        projection: dict[str, Any] = {
            "configured": True,
            "mechanistic_class": mechanism,
            "catalytic_mode": catalytic_mode,
            "redox": redox,
            "catalytic_state": catalytic_state,
            "parameter_sources": _file_identity([paths[key] for key in sorted(paths)]),
            "parameter_source_roles": _p450_role_fingerprints(path_roles),
        }
        for key in _P450_METADATA_FIELDS:
            if key in p450:
                projection[key] = _p450_safe_metadata(p450.get(key))
        for key, metadata in (
            ("qm", qm_mapping), ("qmmm", qmmm_mapping),
            ("route_evidence", route_evidence_mapping),
        ):
            if key in p450:
                projection[key] = (
                    None if p450.get(key) is None else _p450_safe_metadata(metadata)
                )
        canonical = _jsonable(projection)
        json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return canonical
    except Exception as exc:
        return _p450_normalization_error(exc)


def p450_identity_digest(config: Mapping[str, Any]) -> str:
    return _digest(p450_identity_projection(config))


def p450_projection_digest(projection: Mapping[str, Any]) -> str:
    """Digest an already-materialized projection without rereading its inputs."""

    return _digest(projection)


def _p450_unresolved_projection(message: str) -> dict[str, Any]:
    return _p450_normalization_error(ValueError(message))


def _p450_projection_issue(
    projection: object, embedded_digest: object,
) -> str | None:
    if not isinstance(projection, Mapping):
        return "p450 projection must be a mapping"
    if (
        not isinstance(embedded_digest, str)
        or embedded_digest != _digest(projection)
    ):
        return "embedded P450 digest does not match its projection"
    configured = projection.get("configured")
    if projection.get("normalization_error") or projection.get("unresolved"):
        return str(projection.get("normalization_error") or "p450 projection is unresolved")
    if configured is False:
        if set(projection) != {"configured", "fields"}:
            return "unconfigured P450 projection contains contradictory fields"
        fields = projection.get("fields")
        return None if isinstance(fields, Mapping) and not fields else "unconfigured P450 fields must be an empty mapping"
    if configured is not True:
        return "p450 configured marker must be boolean"
    mechanism = projection.get("mechanistic_class")
    mode = projection.get("catalytic_mode")
    if not isinstance(mechanism, str) or mechanism.upper() not in _P450_MECHANISTIC_CLASSES:
        return "mechanistic_class is unknown or unresolved"
    if not isinstance(mode, str) or mode.upper() not in _P450_CATALYTIC_MODES:
        return "catalytic_mode is unknown or unresolved"
    redox = projection.get("redox")
    state = projection.get("catalytic_state")
    if not isinstance(redox, Mapping) or not isinstance(state, Mapping):
        return "canonical redox and catalytic state mappings are required"
    if any(key not in redox for key in ("electron_donor", "oxidant_source", "peroxide_shunt", "provenance")):
        return "canonical redox fields are incomplete"
    for label in ("electron_donor", "oxidant_source"):
        item = redox.get(label)
        if not isinstance(item, Mapping):
            return f"{label} must be a mapping"
        if any(key not in item for key in _P450_REDOX_PART_FIELDS):
            return f"{label} canonical fields are incomplete"
        kind = item.get("kind")
        if (
            not isinstance(kind, str)
            or kind.strip().upper() in _P450_UNRESOLVED_VALUES
            or item.get("confirmed") is not True
        ):
            return f"{label} is unknown or unresolved"
    state_name = state.get("state")
    if (
        not isinstance(state_name, str)
        or state_name.strip().upper() in _P450_UNRESOLVED_VALUES
        or state.get("validated") is not True
    ):
        return "catalytic state is unknown or unresolved"
    if any(key not in state for key in _P450_STATE_FIELDS):
        return "canonical catalytic-state fields are incomplete"
    parameter_sources = projection.get("parameter_sources")
    if not isinstance(parameter_sources, list):
        return "P450 parameter_sources must be a list"
    for fingerprint in parameter_sources:
        if not isinstance(fingerprint, Mapping) or not isinstance(fingerprint.get("path"), str):
            return "P450 parameter fingerprint is malformed"
        if fingerprint.get("missing") is not True and (
            not isinstance(fingerprint.get("size"), int)
            or not isinstance(fingerprint.get("sha256"), str)
        ):
            return "P450 parameter fingerprint is incomplete"
    role_rows = projection.get("parameter_source_roles")
    if not isinstance(role_rows, list):
        return "P450 parameter_source_roles must be a list"
    for row in role_rows:
        if (
            not isinstance(row, Mapping)
            or not isinstance(row.get("role"), str)
            or not isinstance(row.get("files"), list)
        ):
            return "P450 role fingerprint is malformed"
        for fingerprint in row["files"]:
            if not isinstance(fingerprint, Mapping) or not isinstance(fingerprint.get("path"), str):
                return "P450 role fingerprint file is malformed"
            if fingerprint.get("missing") is not True and (
                not isinstance(fingerprint.get("size"), int)
                or not isinstance(fingerprint.get("sha256"), str)
            ):
                return "P450 role fingerprint file is incomplete"

    # Structural validity alone is insufficient: a correctly re-signed
    # projection can still describe chemically incompatible redox inputs.
    # Re-run the same family-agnostic semantic validators used at the raw
    # configuration boundary before any checkpoint may reuse this evidence.
    try:
        from .p450.models import P450CatalyticState, P450RedoxInputModel
        from .p450.state_registry import P450StateRegistry
        from .p450.validators import MechanismRedoxConsistencyValidator

        redox_model = P450RedoxInputModel.from_dict(redox)
        redox_issues = MechanismRedoxConsistencyValidator.validate(
            mechanism,
            redox_model,
            mode,
            projection.get("provenance")
            if isinstance(projection.get("provenance"), Mapping) else None,
        )
        if redox_issues:
            codes = ", ".join(str(item.code) for item in redox_issues)
            return f"P450 redox identity is semantically inconsistent: {codes}"
        state_model = P450CatalyticState.from_dict(state)
        state_issues = P450StateRegistry.validate(state_model)
        if state_issues:
            codes = ", ".join(
                str(item.get("code") or "P450_STATE_UNCONFIRMED")
                for item in state_issues
            )
            return f"P450 catalytic state is semantically unresolved: {codes}"
    except (TypeError, ValueError, KeyError) as exc:
        return f"P450 semantic validation failed: {type(exc).__name__}: {exc}"
    return None


def _p450_stage_additions(
    config: Mapping[str, Any], stage: str,
) -> dict[str, Any]:
    p450 = config.get("p450") if isinstance(config, Mapping) else None
    if not isinstance(p450, Mapping):
        return {}
    fields = _P450_SYSTEM_INPUT_FIELDS if stage == "system" else _P450_MD_INPUT_FIELDS
    metadata: dict[str, Any] = {}
    paths: dict[str, Path] = {}
    path_roles: dict[str, dict[str, Path]] = {}
    for key in sorted(fields):
        if key not in p450:
            continue
        value = p450.get(key)
        metadata[key] = _p450_safe_metadata(value)
        _p450_collect_paths(
            value, paths,
            force=_p450_is_path_key(key) and not isinstance(value, Mapping),
            role=key, roles=path_roles,
        )
    if not metadata and not paths:
        return {}
    return _jsonable({
        "metadata": metadata,
        "parameter_sources": _file_identity([paths[key] for key in sorted(paths)]),
        "parameter_source_roles": _p450_role_fingerprints(path_roles),
    })


def _p450_with_stage_additions(
    projection: Mapping[str, Any], stage: str, additions: Mapping[str, Any],
) -> dict[str, Any]:
    combined = _jsonable(dict(projection))
    if additions:
        combined[f"{stage}_inputs"] = _jsonable(dict(additions))
    return combined


def _p450_stage_projection(
    *identities: Mapping[str, Any] | str | None,
) -> tuple[dict[str, Any], str] | None:
    """Extract P450 evidence from the first supplied stage that carries it."""

    selected: tuple[dict[str, Any], str] | None = None
    for identity in identities:
        if not isinstance(identity, Mapping):
            continue
        if "payload" in identity or "digest" in identity or "schema_version" in identity:
            valid, status = validate_scientific_identity(identity)
            if not valid:
                unresolved = _p450_unresolved_projection(
                    f"upstream scientific identity is invalid: {status}",
                )
                return unresolved, _digest(unresolved)
        nested = identity.get("payload")
        payload = nested if isinstance(nested, Mapping) else identity
        if "p450" not in payload and "p450_identity_digest" not in payload:
            continue
        if "p450" not in payload or "p450_identity_digest" not in payload:
            unresolved = _p450_unresolved_projection(
                "upstream P450 projection and digest must both be present",
            )
            return unresolved, _digest(unresolved)
        projection = payload.get("p450")
        issue = _p450_projection_issue(
            projection, payload.get("p450_identity_digest"),
        )
        if issue:
            unresolved = _p450_unresolved_projection(
                f"upstream P450 identity is invalid: {issue}",
            )
            return unresolved, _digest(unresolved)
        assert isinstance(projection, Mapping)
        if selected is None:
            canonical = _jsonable(dict(projection))
            selected = canonical, _digest(canonical)
    return selected


def topology_identity_payload(
    config: Mapping[str, Any], *, input_paths: list[Path] | None = None,
    topology_schema_version: int = 4,
) -> dict[str, Any]:
    """Return the canonical topology identity payload (without a digest)."""

    input_path = _path_value(config, "input_structure")
    paths = list(input_paths or ([] if input_path is None else [input_path]))
    p450 = p450_identity_projection(config)
    return {
        "identity_schema_version": SCIENTIFIC_IDENTITY_SCHEMA_VERSION,
        "stage": "topology",
        "topology_schema_version": int(topology_schema_version),
        "forcefield": _forcefield_projection(config),
        "components": _component_projection(config),
        "input_structure": _file_identity(paths),
        "protein_preparation": {
            "protonation": _jsonable((config.get("environment", {}) or {}).get("protonation", {}))
            if isinstance(config.get("environment", {}), Mapping) else {},
            "ph": (config.get("environment", {}) or {}).get("ph")
            if isinstance(config.get("environment", {}), Mapping) else None,
        },
        "ligands": _ligand_projection(config),
        "solution": _solution_projection(config),
        "solution_parameters": _solution_parameter_projection(config),
        "p450": p450,
        "p450_identity_digest": _digest(p450),
    }


def _identity_record(stage: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    record = {
        "schema_version": SCIENTIFIC_IDENTITY_SCHEMA_VERSION,
        "stage": str(stage),
        "payload": _jsonable(dict(payload)),
    }
    record["digest"] = _digest(record)
    return record


def topology_scientific_identity(
    config: Mapping[str, Any], *, input_paths: list[Path] | None = None,
    topology_schema_version: int = 4,
) -> dict[str, Any]:
    return _identity_record(
        "topology", topology_identity_payload(
            config, input_paths=input_paths, topology_schema_version=topology_schema_version,
        ),
    )


def artifact_scientific_identity(
    requested_identity: Mapping[str, Any], artifacts: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind actual prepared artifacts to the requested scientific settings.

    Keep this evidence separate from the pre-build identity used to decide
    invalidation: generated outputs cannot be required before their first build.
    """
    return _identity_record(str(requested_identity["stage"]), {
        "requested_identity": requested_identity["digest"],
        "artifacts": _jsonable(artifacts),
    })


def system_identity_payload(
    config: Mapping[str, Any], *, topology_identity: Mapping[str, Any] | str | None = None,
    solution_plan: Any | None = None, execution_plan: Any | None = None,
    coordinate_identity: Any | None = None,
) -> dict[str, Any]:
    topology = (
        topology_identity
        if topology_identity is not None else topology_scientific_identity(config)
    )
    if isinstance(topology, Mapping):
        topology_value: Any = topology.get("digest", topology)
    else:
        topology_value = str(topology)
    inherited_p450 = _p450_stage_projection(topology)
    if inherited_p450 is None:
        p450 = p450_identity_projection(config)
        p450_digest = _digest(p450)
    else:
        p450, p450_digest = inherited_p450
    p450 = _p450_with_stage_additions(
        p450, "system", _p450_stage_additions(config, "system"),
    )
    p450_digest = _digest(p450)
    box = config.get("box", {})
    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    salt = environment.get("salt", {})
    salt = salt if isinstance(salt, Mapping) else {}
    payload: dict[str, Any] = {
        "identity_schema_version": SCIENTIFIC_IDENTITY_SCHEMA_VERSION,
        "stage": "system",
        "topology_identity": topology_value,
        "box": _jsonable(box),
        "water_model": _forcefield_projection(config).get("water"),
        "solution": _solution_projection(config),
        "solution_parameters": _solution_parameter_projection(config),
        "salt": _jsonable(salt),
        "bulk_salt_ledger": _jsonable((environment.get("ions", {}) or {}).get("mixture_ratios", {}))
        if isinstance(environment.get("ions", {}), Mapping) else {},
        "neutralization_ledger": _jsonable((environment.get("ions", {}) or {}).get("neutralization_strategy"))
        if isinstance(environment.get("ions", {}), Mapping) else None,
        "p450": p450,
        "p450_identity_digest": p450_digest,
    }
    if solution_plan is not None:
        payload["solution_plan"] = _jsonable(solution_plan)
    if execution_plan is not None:
        payload["execution_plan"] = _jsonable(execution_plan)
    if coordinate_identity is not None:
        payload["coordinate_identity"] = _jsonable(coordinate_identity)
    return payload


def system_scientific_identity(
    config: Mapping[str, Any], *, topology_identity: Mapping[str, Any] | str | None = None,
    solution_plan: Any | None = None, execution_plan: Any | None = None,
    coordinate_identity: Any | None = None,
) -> dict[str, Any]:
    return _identity_record(
        "system", system_identity_payload(
            config, topology_identity=topology_identity, solution_plan=solution_plan,
            execution_plan=execution_plan, coordinate_identity=coordinate_identity,
        ),
    )


def md_input_identity_payload(
    config: Mapping[str, Any], *, system_identity: Mapping[str, Any] | str | None = None,
    topology_identity: Mapping[str, Any] | str | None = None,
    mdp_settings: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    system = (
        system_identity
        if system_identity is not None
        else system_scientific_identity(config, topology_identity=topology_identity)
    )
    def value(item: Mapping[str, Any] | str) -> Any:
        return item.get("digest", item) if isinstance(item, Mapping) else str(item)
    system_payload = None
    if isinstance(system, Mapping):
        nested = system.get("payload")
        system_payload = nested if isinstance(nested, Mapping) else system
    system_topology = (
        system_payload.get("topology_identity")
        if isinstance(system_payload, Mapping) else None
    )
    if topology_identity is not None:
        topology = topology_identity
    elif system_identity is not None and system_topology is not None:
        topology = system_topology
    else:
        topology = topology_scientific_identity(config)
    ancestry_error = None
    if topology_identity is not None and system_topology is not None:
        explicit_topology = value(topology_identity)
        if explicit_topology != system_topology:
            ancestry_error = (
                "supplied topology identity disagrees with supplied system ancestry"
            )
    simulation = config.get("simulation", {})
    simulation = simulation if isinstance(simulation, Mapping) else {}
    md = config.get("md", {})
    md = md if isinstance(md, Mapping) else {}
    inherited_p450 = _p450_stage_projection(system, topology)
    if inherited_p450 is None:
        p450 = p450_identity_projection(config)
        p450_digest = _digest(p450)
    else:
        p450, p450_digest = inherited_p450
    p450 = _p450_with_stage_additions(
        p450, "md", _p450_stage_additions(config, "md"),
    )
    p450_digest = _digest(p450)
    payload: dict[str, Any] = {
        "identity_schema_version": SCIENTIFIC_IDENTITY_SCHEMA_VERSION,
        "stage": "md",
        "system_identity": value(system),
        "topology_identity": value(topology),
        "simulation": _jsonable(simulation),
        "md": _jsonable(md),
        "equilibration": _jsonable(config.get("equilibration", {})),
        "production": _jsonable(config.get("production", {})),
        "workflow": _jsonable(config.get("workflow", {})),
        "mdp_settings": _jsonable(mdp_settings or {}),
        "p450": p450,
        "p450_identity_digest": p450_digest,
    }
    if ancestry_error is not None:
        payload["ancestry_error"] = ancestry_error
    return payload


def md_input_scientific_identity(
    config: Mapping[str, Any], *, system_identity: Mapping[str, Any] | str | None = None,
    topology_identity: Mapping[str, Any] | str | None = None,
    mdp_settings: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return _identity_record(
        "md", md_input_identity_payload(
            config, system_identity=system_identity, topology_identity=topology_identity,
            mdp_settings=mdp_settings,
        ),
    )


def scientific_identity_for_stage(
    config: Mapping[str, Any], stage: str, **kwargs: Any,
) -> dict[str, Any] | None:
    """Return the stage identity used by :class:`CheckpointStore`.

    Non-scientific bookkeeping stages deliberately return ``None`` so legacy
    config-hash migration semantics remain intact for logs and reports.
    """

    name = str(stage).lower()
    if name in {"topology", "topology_before_solvation", "input_topology"}:
        return topology_scientific_identity(config, **{
            key: value for key, value in kwargs.items()
            if key in {"input_paths", "topology_schema_version"}
        })
    if name in {
        "box", "solvate", "organic_cosolvent_reference", "organic_cosolvent",
        "molecular_ion_solution", "preion_topology", "ions", "system", "system_build",
    }:
        return system_scientific_identity(config, **{
            key: value for key, value in kwargs.items()
            if key in {"topology_identity", "solution_plan", "execution_plan", "coordinate_identity"}
        })
    if name.startswith((
        "em", "heating", "md", "nvt", "npt", "production", "equilibration",
    )):
        return md_input_scientific_identity(config, **{
            key: value for key, value in kwargs.items()
            if key in {"system_identity", "topology_identity", "mdp_settings"}
        })
    return None


def validate_scientific_identity(value: object) -> tuple[bool, str]:
    """Validate an identity record and its digest without trusting either.

    A missing identity is ``UNKNOWN``; malformed records or records whose
    digest does not cover their payload are ``UNRESOLVED_DIFFERENCE``.  Both
    states are intentionally non-reusable.
    """

    if value is None:
        return False, IDENTITY_UNKNOWN
    if not isinstance(value, Mapping):
        return False, IDENTITY_UNRESOLVED
    if value.get("schema_version") != SCIENTIFIC_IDENTITY_SCHEMA_VERSION:
        return False, IDENTITY_UNKNOWN
    stage = value.get("stage")
    payload = value.get("payload")
    digest = value.get("digest")
    if not isinstance(stage, str) or not stage or not isinstance(payload, Mapping):
        return False, IDENTITY_UNRESOLVED
    if payload.get("ancestry_error"):
        return False, IDENTITY_UNRESOLVED
    if isinstance(payload.get("solution"), Mapping) and payload["solution"].get("normalization_error"):
        return False, IDENTITY_UNRESOLVED
    if "p450" in payload or "p450_identity_digest" in payload:
        if "p450" not in payload or "p450_identity_digest" not in payload:
            return False, IDENTITY_UNRESOLVED
        if _p450_projection_issue(
            payload.get("p450"), payload.get("p450_identity_digest"),
        ):
            return False, IDENTITY_UNRESOLVED
    if not isinstance(digest, str) or len(digest) != 64:
        return False, IDENTITY_UNRESOLVED
    unsigned = {
        "schema_version": SCIENTIFIC_IDENTITY_SCHEMA_VERSION,
        "stage": stage,
        "payload": _jsonable(dict(payload)),
    }
    if _digest(unsigned) != digest:
        return False, IDENTITY_UNRESOLVED
    return True, IDENTITY_MATCH


def compare_scientific_identities(expected: object, recorded: object) -> str:
    """Return a fail-closed classification for two identity records."""

    expected_valid, expected_status = validate_scientific_identity(expected)
    recorded_valid, recorded_status = validate_scientific_identity(recorded)
    if not expected_valid:
        return expected_status
    if not recorded_valid:
        return recorded_status
    assert isinstance(expected, Mapping) and isinstance(recorded, Mapping)
    if expected.get("stage") != recorded.get("stage"):
        return IDENTITY_UNRESOLVED
    return (
        IDENTITY_MATCH
        if expected.get("digest") == recorded.get("digest")
        else IDENTITY_DIFFERENT
    )


# Short aliases make the identity contract easy to discover for integrations.
build_topology_identity = topology_scientific_identity
build_system_identity = system_scientific_identity
build_md_input_identity = md_input_scientific_identity
stage_scientific_identity = scientific_identity_for_stage


@dataclass(frozen=True, slots=True)
class StageScientificIdentity:
    """Small typed wrapper for callers that prefer an object over a mapping."""

    stage: str
    payload: Mapping[str, Any]
    digest: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "StageScientificIdentity":
        return cls(str(value.get("stage") or ""), value.get("payload", {}), str(value.get("digest") or ""))

    def as_dict(self) -> dict[str, Any]:
        return {"schema_version": SCIENTIFIC_IDENTITY_SCHEMA_VERSION, "stage": self.stage,
                "payload": _jsonable(self.payload), "digest": self.digest}


__all__ = [
    "SCIENTIFIC_IDENTITY_SCHEMA_VERSION", "StageScientificIdentity",
    "IDENTITY_DIFFERENT", "IDENTITY_MATCH", "IDENTITY_UNKNOWN", "IDENTITY_UNRESOLVED",
    "build_md_input_identity", "build_system_identity", "build_topology_identity",
    "md_input_identity_payload", "md_input_scientific_identity",
    "p450_identity_digest", "p450_identity_projection", "p450_projection_digest",
    "scientific_identity_for_stage", "stage_scientific_identity",
    "compare_scientific_identities", "validate_scientific_identity",
    "system_identity_payload", "system_scientific_identity",
    "topology_identity_payload", "topology_scientific_identity",
]
