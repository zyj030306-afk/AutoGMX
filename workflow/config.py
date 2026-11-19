"""Project configuration loading, defaults and validation."""

from __future__ import annotations

import copy
import math
import re
from pathlib import Path
from typing import Any, Mapping

try:
    import yaml
except ImportError:  # Keep --help and dependency diagnostics usable before installation.
    yaml = None  # type: ignore[assignment]

from .errors import ConfigurationError
from .md_policy import validate_md_policy


MULTIMER_SOURCES = {
    "structure-auto",
    "tpr-auto",
    "user",
    "legacy-auto-migration",
    "unavailable",
}


TIME_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(fs|ps|ns|us|µs)\s*$", re.I)
AUTOMATIC_SALTS = {
    "NaCl": {"cation": "NA", "anion": "CL"},
    "KCl": {"cation": "K", "anion": "CL"},
}
MOLECULAR_ION_PRESETS = {
    # NH4+ is a multi-atom molecule, not a one-atom genion species.  AutoGMX
    # therefore requires a reviewed ITP/GRO definition and only automates its
    # insertion plus the stoichiometric monatomic counterion.  ``smiles`` lets
    # the optional automatic GAFF2 route build the cation geometry on the AMBER
    # protein path instead of importing a reviewed topology.
    "NH4Cl": {
        "molecular_ion_charge": 1,
        "counterion": "CL",
        "counterion_charge": -1,
        "smiles": "[NH4+]",
    },
    # Fixed protonated Tris hydrochloride.  The molecular cation is HTris+
    # and is always inserted as a reviewed molecule; chloride remains a
    # monatomic genion component.  The optional SMILES is only a hint for a
    # reviewed ACPYPE route and is not used to infer a dynamic buffer pH.
    "Tris-HCl": {
        "molecular_ion_charge": 1,
        "counterion": "CL",
        "counterion_charge": -1,
        # Fixed protonated Tris (HTris+), not the neutral/dynamic buffer form.
        "smiles": "[NH3+]C(CO)(CO)CO",
    },
}
ION_FORMAL_CHARGES_FOR_CONFIG = {
    "NA": 1, "K": 1, "LI": 1, "CS": 1,
    "CL": -1, "BR": -1, "I": -1,
    "MG": 2, "CA": 2, "ZN": 2,
}
ORGANIC_CONTENT_UNITS = {"% v/v", "% w/w", "mol%"}
ORGANIC_SOLVENT_PRESETS = {
    # Approximate room-temperature values used only to convert a requested
    # composition into an initial molecule count.  The achieved composition
    # is recalculated from the final coordinate file and reported explicitly.
    # ``smiles`` is the canonical structure used by the optional automatic
    # GAFF2/AM1-BCC route (Open Babel --gen3d + ACPYPE) on the AMBER path.
    "DMSO": {"molar_mass_g_mol": 78.13, "density_g_ml": 1.095, "smiles": "CS(C)=O"},
    "ethanol": {"molar_mass_g_mol": 46.068, "density_g_ml": 0.789, "smiles": "CCO"},
    "methanol": {"molar_mass_g_mol": 32.042, "density_g_ml": 0.792, "smiles": "CO"},
    "acetonitrile": {"molar_mass_g_mol": 41.052, "density_g_ml": 0.786, "smiles": "CC#N"},
    "glycerol": {"molar_mass_g_mol": 92.094, "density_g_ml": 1.261, "smiles": "OCC(O)CO"},
    "isopropanol": {"molar_mass_g_mol": 60.096, "density_g_ml": 0.785, "smiles": "CC(C)O"},
    "acetone": {"molar_mass_g_mol": 58.080, "density_g_ml": 0.784, "smiles": "CC(C)=O"},
    # Keep identifiers aligned with workflow.solution_catalog.  In particular,
    # the catalog uses the hyphenated ``ethylene-glycol`` spelling.
    "ethylene-glycol": {"molar_mass_g_mol": 62.068, "density_g_ml": 1.1132, "smiles": "OCCO"},
    "THF": {"molar_mass_g_mol": 72.107, "density_g_ml": 0.8892, "smiles": "C1CCOC1"},
    "DMF": {"molar_mass_g_mol": 73.095, "density_g_ml": 0.9440, "smiles": "CN(C)C=O"},
}
PROTEIN_FORCEFIELD_FAMILIES = {
    "amber99sb-ildn": "amber",
    "amber14sb": "amber",
    "charmm36-jul2022": "charmm",
    "charmm36m": "charmm",  # Backward-compatible alias.
    "oplsaa": "opls",
    "opls-aa": "opls",  # Backward-compatible alias.
    "gromos54a7": "gromos",
}
FORCEFIELD_WATER_MODELS = {
    "amber99sb-ildn": ("tip3p", "spce", "tip4p"),
    "amber14sb": ("tip3p", "spce", "tip4p"),
    "charmm36-jul2022": ("tip3p",),
    "charmm36m": ("tip3p",),
    "oplsaa": ("tip3p", "spce", "tip4p"),
    "opls-aa": ("tip3p", "spce", "tip4p"),
    "gromos54a7": ("spc",),
}


def imported_ligand_forcefield(protein_forcefield: str) -> str:
    """Return the reviewed/imported ligand-family label for a protein force field."""
    family = PROTEIN_FORCEFIELD_FAMILIES.get(str(protein_forcefield).lower())
    if not family:
        raise ConfigurationError(f"Unsupported protein force field: {protein_forcefield}")
    return f"user-{family}"


def time_to_ps(value: Any, *, default_unit: str = "ps") -> float:
    """Convert a duration such as ``100 ns`` to picoseconds."""
    if isinstance(value, (int, float)):
        number, unit = float(value), default_unit
    elif isinstance(value, str):
        match = TIME_RE.match(value)
        if not match:
            raise ConfigurationError(f"Invalid duration: {value!r}; use ps, ns or us")
        number, unit = float(match.group(1)), match.group(2).lower()
    else:
        raise ConfigurationError(f"Invalid duration type: {type(value).__name__}")
    factors = {"fs": 0.001, "ps": 1.0, "ns": 1000.0, "us": 1_000_000.0, "µs": 1_000_000.0}
    if number <= 0:
        raise ConfigurationError("Simulation durations must be positive")
    return number * factors[unit]


def deep_merge(base: Mapping[str, Any], update: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge mappings without mutating inputs."""
    result = copy.deepcopy(dict(base))
    for key, value in update.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML mapping."""
    if yaml is None:
        raise ConfigurationError("PyYAML is required. Install dependencies with `python -m pip install -r requirements.txt`.")
    path = Path(path).resolve()
    if not path.is_file():
        raise ConfigurationError(f"Configuration file not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ConfigurationError("Top-level YAML value must be a mapping")
    return data


def save_yaml(data: Mapping[str, Any], path: Path) -> None:
    """Save YAML atomically enough for a local project."""
    if yaml is None:
        raise ConfigurationError("PyYAML is required. Install dependencies with `python -m pip install -r requirements.txt`.")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(yaml.safe_dump(dict(data), sort_keys=False, allow_unicode=True), encoding="utf-8")
    temporary.replace(path)


def default_config_path() -> Path:
    return Path(__file__).resolve().parents[1] / "configs" / "default.yaml"


def _existing_production_topology(
    config: Mapping[str, Any], project_path: Path,
) -> Path | None:
    """Return a run-owned production TPR without modifying or opening it.

    Legacy project output paths are resolved relative to the project YAML,
    matching the normalization performed later in :func:`load_config`.
    """

    project = config.get("project", {})
    project = project if isinstance(project, Mapping) else {}
    raw_output = project.get("output_directory", project_path.parent)
    output = Path(str(raw_output)).expanduser()
    if not output.is_absolute():
        output = project_path.parent / output
    output = output.resolve()
    candidates = (
        output / "09_md" / "md.tpr",
        output / "09_md" / "replica_001" / "md.tpr",
    )
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def has_multicomponent_solution_schema(config: Mapping[str, Any]) -> bool:
    """Return whether ``config`` explicitly contains the 0.5.45 recipe schema."""

    environment = config.get("environment", {})
    if not isinstance(environment, Mapping):
        return False
    for name in ("solvents", "buffers", "salts"):
        section = environment.get(name)
        if isinstance(section, Mapping) and section.get("schema_version") == 1:
            return True
    ions = environment.get("ions")
    return isinstance(ions, Mapping) and ions.get("schema_version") == 1


def solution_recipe_definition(config: Mapping[str, Any]):
    """Return the immutable multi-component recipe without mutating ``config``.

    A project loaded on top of packaged defaults still contains legacy default
    fields.  Exact default copies are removed from the temporary normalization
    input so they cannot masquerade as explicit user conflicts.
    """

    from .solution_schema import normalize_solution_recipe

    if not has_multicomponent_solution_schema(config):
        return normalize_solution_recipe(config)
    normalized_input = copy.deepcopy(dict(config))
    environment = normalized_input.setdefault("environment", {})
    defaults_environment = load_yaml(default_config_path()).get("environment", {})
    if isinstance(environment, dict) and isinstance(defaults_environment, Mapping):
        for name in ("solution", "salt", "buffer"):
            if environment.get(name) == defaults_environment.get(name):
                environment.pop(name, None)
        ions = environment.get("ions")
        default_ions = defaults_environment.get("ions")
        if isinstance(ions, dict) and isinstance(default_ions, Mapping):
            for name in ("NaCl_mM", "KCl_mM", "MgCl2_mM", "CaCl2_mM"):
                if ions.get(name) == default_ions.get(name):
                    ions.pop(name, None)
    return normalize_solution_recipe(normalized_input)


def load_config(path: Path, *, validation_scope: str = "full") -> dict[str, Any]:
    """Load project YAML on top of packaged defaults and normalize paths."""
    defaults = load_yaml(default_config_path())
    project_path = Path(path).resolve()
    project_data = load_yaml(project_path)
    project_has_new_recipe = has_multicomponent_solution_schema(project_data)
    if project_has_new_recipe:
        # Validate the raw project declaration before packaged legacy defaults
        # are merged, so explicit new/old conflicts remain observable.
        from .solution_schema import normalize_solution_recipe
        normalize_solution_recipe(project_data)
    config = deep_merge(defaults, project_data)
    # The raw project mapping must be inspected before the packaged default can
    # hide a missing legacy key.  Import locally to keep basic config helpers
    # usable without importing the analysis package during module startup.
    from analysis.multimer import migrate_multimer_analysis_config
    migrate_multimer_analysis_config(
        project_data,
        config,
        topology=_existing_production_topology(config, project_path),
    )
    # Migrate 0.5.0 projects that only recorded buffer/ions.  This must inspect
    # the project data (not the merged defaults), otherwise the new default
    # solution block would mask the legacy NaCl value.
    project_environment = project_data.get("environment", {})
    if isinstance(project_environment, Mapping):
        project_salt = project_environment.get("salt", {})
        if isinstance(project_salt, Mapping) and project_salt and "enabled" not in project_salt:
            # Do not let the packaged default's ``enabled: true`` change an
            # older project's explicit 0 mM salt into an apparently active
            # NaCl request after deep merge.
            config.setdefault("environment", {}).setdefault("salt", {})["enabled"] = (
                float(project_salt.get("amount_mM", 0) or 0) > 0
            )
    if (
        not project_has_new_recipe
        and isinstance(project_environment, Mapping)
        and "solution" not in project_environment
    ):
        legacy_ions = project_environment.get("ions", {})
        if isinstance(legacy_ions, Mapping):
            legacy_kcl = float(legacy_ions.get("KCl_mM", 0) or 0)
            # AutoGMX 0.5.0 defaulted to 150 mM NaCl.  A legacy project that
            # omitted ``ions`` (or only changed neutralization) relied on that
            # value, so preserve it during migration.  Explicit KCl selects
            # KCl only when legacy NaCl was not also explicitly requested.
            implicit_nacl = 0.0 if legacy_kcl > 0 and "NaCl_mM" not in legacy_ions else 150.0
            legacy_nacl = float(legacy_ions.get("NaCl_mM", implicit_nacl) or 0)
            legacy_component = "KCl" if legacy_kcl > 0 and legacy_nacl <= 0 else "NaCl"
            config.setdefault("environment", {})["solution"] = {
                "category": "ion",
                "component": legacy_component,
                "amount": legacy_kcl if legacy_component == "KCl" else legacy_nacl,
                "unit": "mM",
                "incorporation": "automatic",
                "neutralize": bool(legacy_ions.get("neutralize", True)),
            }
    if (
        not project_has_new_recipe
        and isinstance(project_environment, Mapping)
        and "salt" not in project_environment
    ):
        # Use the already migrated/merged solution.  Legacy projects without a
        # solution block were converted just above and must keep their old salt.
        project_solution = config.setdefault("environment", {}).get("solution", {})
        if isinstance(project_solution, Mapping):
            component = str(project_solution.get("component") or "")
            is_bulk_salt = (
                str(project_solution.get("category", "ion")) == "ion"
                and component in AUTOMATIC_SALTS
            )
            config.setdefault("environment", {})["salt"] = {
                "enabled": bool(is_bulk_salt and float(project_solution.get("amount", 0) or 0) > 0),
                "component": component if is_bulk_salt else "NaCl",
                "amount_mM": float(project_solution.get("amount", 0) or 0) if is_bulk_salt else 0.0,
                "neutralize": bool(project_solution.get("neutralize", True)),
            }
    config["_config_path"] = str(project_path)
    base = project_path.parent
    project = config.setdefault("project", {})
    output = Path(project.get("output_directory", base))
    if not output.is_absolute():
        output = (base / output).resolve()
    project["output_directory"] = str(output)
    parameterization_output = project.get("parameterization_output_directory")
    if parameterization_output:
        parameterization_path = Path(str(parameterization_output))
        if not parameterization_path.is_absolute():
            parameterization_path = (base / parameterization_path).resolve()
        project["parameterization_output_directory"] = str(parameterization_path)
    input_path = Path(project.get("input_structure", ""))
    if input_path and not input_path.is_absolute():
        input_path = (base / input_path).resolve()
    project["input_structure"] = str(input_path)
    ligand = config.setdefault("ligand", {})
    for key in ("itp", "gro", "prm", "top", "parameter_folder"):
        if ligand.get(key):
            item = Path(ligand[key])
            ligand[key] = str((base / item).resolve() if not item.is_absolute() else item)
    for ligand_cfg in config.setdefault("ligands", {}).values():
        if not isinstance(ligand_cfg, dict):
            continue
        for key in ("itp", "gro", "prm", "top", "parameter_folder"):
            if ligand_cfg.get(key):
                item = Path(ligand_cfg[key])
                ligand_cfg[key] = str((base / item).resolve() if not item.is_absolute() else item)
    qm = config.get("qm", {})
    if qm.get("executable"):
        qm["executable"] = str((base / str(qm["executable"])).resolve())
    heme = config.setdefault("heme", {})
    if isinstance(heme, dict):
        centers = heme.setdefault("centers", {})
        if isinstance(centers, dict):
            for center in centers.values():
                if not isinstance(center, dict):
                    continue
                if center.get("template_directory"):
                    item = Path(str(center["template_directory"]))
                    center["template_directory"] = str(
                        (base / item).resolve() if not item.is_absolute() else item
                    )
                mcpb = center.get("mcpb", {})
                if isinstance(mcpb, dict):
                    for key in ("qm_executable", "reviewed_input"):
                        if mcpb.get(key):
                            mcpb[key] = str((base / str(mcpb[key])).resolve())
                qmmm = center.get("qmmm", {})
                if isinstance(qmmm, dict):
                    for key in (
                        "mcpb_bundle", "imported_topology", "imported_coordinates", "cp2k_input",
                    ):
                        if not qmmm.get(key):
                            continue
                        item = Path(str(qmmm[key]))
                        qmmm[key] = str(
                            (base / item).resolve() if not item.is_absolute() else item
                        )
    buffer_cfg = config.setdefault("environment", {}).setdefault("buffer", {})
    if isinstance(buffer_cfg, dict):
        forms = buffer_cfg.get("forms", {})
        if isinstance(forms, dict):
            for form in forms.values():
                if not isinstance(form, dict):
                    continue
                for key in ("itp", "gro", "prm"):
                    if form.get(key):
                        item = Path(str(form[key]))
                        form[key] = str(
                            (base / item).resolve() if not item.is_absolute() else item
                        )
        explicit_model = buffer_cfg.get("explicit_model", {})
        if isinstance(explicit_model, dict):
            explicit_forms = explicit_model.get("forms", [])
            if isinstance(explicit_forms, list):
                for form in explicit_forms:
                    if not isinstance(form, dict):
                        continue
                    for key in ("itp", "gro", "prm"):
                        if form.get(key):
                            item = Path(str(form[key]))
                            form[key] = str(
                                (base / item).resolve() if not item.is_absolute() else item
                            )
    solution = config.setdefault("environment", {}).setdefault("solution", {})
    if isinstance(solution, dict):
        for key in ("itp", "gro", "prm"):
            if solution.get(key):
                item = Path(str(solution[key]))
                solution[key] = str((base / item).resolve() if not item.is_absolute() else item)
    validate_config(config, validation_scope=validation_scope)
    return config


def selected_component_ids(config: Mapping[str, Any]) -> list[str]:
    """Return all protein-role IDs followed by all ligand-role IDs."""
    components = config.get("components", {})
    raw = components.get("selected", []) if isinstance(components, Mapping) else []
    if isinstance(raw, (list, tuple)) and raw:
        return [str(item) for item in raw if item]
    if not isinstance(components, Mapping):
        return []
    roles = selected_component_role_lists(config)
    if roles["proteins"]:
        return [*roles["proteins"], *roles["ligands"]]
    return [
        str(components[key]) for key in ("component_1", "component_2")
        if components.get(key)
    ]


def selected_component_role_lists(config: Mapping[str, Any]) -> dict[str, list[str]]:
    """Return normalized multi-component role lists with legacy fallback."""
    components = config.get("components", {})
    components = components if isinstance(components, Mapping) else {}
    selected_raw = components.get("selected", [])
    selected = [str(item) for item in selected_raw if item] if isinstance(selected_raw, (list, tuple)) else []
    proteins_are_explicit = "proteins" in components
    raw_proteins = components.get("proteins", [])
    proteins = [str(item) for item in raw_proteins if item] if isinstance(raw_proteins, (list, tuple)) else []
    if not proteins and not proteins_are_explicit:
        legacy_protein = components.get("protein") or components.get("component_1")
        if legacy_protein:
            proteins = [str(legacy_protein)]
        elif selected:
            proteins = [selected[0]]
    ligands_are_explicit = "ligands" in components
    raw_ligands = components.get("ligands", [])
    ligands = [str(item) for item in raw_ligands if item] if isinstance(raw_ligands, (list, tuple)) else []
    if not ligands and not ligands_are_explicit:
        legacy_ligand = components.get("ligand") or components.get("component_2")
        if legacy_ligand:
            ligands = [str(legacy_ligand)]
        elif selected:
            ligands = [item for item in selected if item not in proteins]
    return {"proteins": proteins, "ligands": ligands}


def selected_component_roles(config: Mapping[str, Any]) -> dict[str, str | None]:
    """Return first protein/ligand IDs for compatibility with older consumers."""
    roles = selected_component_role_lists(config)
    return {
        "protein": roles["proteins"][0] if roles["proteins"] else None,
        "ligand": roles["ligands"][0] if roles["ligands"] else None,
    }


def primary_ligand_id(config: Mapping[str, Any]) -> str | None:
    """Return the explicit ligand used by receptor-ligand analyses.

    Older projects fall back to their first ligand, but new projects persist
    this choice so a multi-component complex cannot silently change targets.
    """
    components = config.get("components", {})
    components = components if isinstance(components, Mapping) else {}
    configured = components.get("primary_ligand") or components.get("ligand")
    if configured:
        return str(configured)
    ligands = selected_component_role_lists(config)["ligands"]
    return ligands[0] if ligands else None


def _solution_integer(value: Any, field: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"environment.solution.{field} must be an integer") from exc
    if isinstance(value, float) and not value.is_integer():
        raise ConfigurationError(f"environment.solution.{field} must be an integer")
    return number


def _legacy_neutralize_definition(environment: Mapping[str, Any]) -> bool:
    """Read one neutralization decision across old duplicated config layouts.

    New projects store the decision in ``environment.salt.neutralize`` only.
    Older solution/ions mirrors remain readable, in that priority order, so
    existing projects do not change behavior when loaded by the merged UI.
    """
    for section_name in ("salt", "solution", "ions"):
        section = environment.get(section_name, {})
        if isinstance(section, Mapping) and "neutralize" in section:
            return bool(section.get("neutralize"))
    return True


def solution_definition(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return normalized solution-composition settings with 0.5.0 fallback."""
    if has_multicomponent_solution_schema(config):
        raise ConfigurationError(
            "The multi-component solution schema cannot be truncated to the legacy single-component builder; "
            "use solution_recipe_definition() for planning"
        )
    environment = config.get("environment", {})
    if not isinstance(environment, Mapping):
        environment = {}
    solution = environment.get("solution", {})
    if isinstance(solution, Mapping) and solution.get("component"):
        normalized = {
            "category": str(solution.get("category", "ion")),
            "component": str(solution.get("component")),
            "amount": float(solution.get("amount", 0) or 0),
            "unit": str(solution.get("unit", "mM")),
            "incorporation": str(solution.get("incorporation", "automatic")),
            "neutralize": _legacy_neutralize_definition(environment),
        }
        if normalized["category"] == "ion" and normalized["component"] not in AUTOMATIC_SALTS:
            preset = MOLECULAR_ION_PRESETS.get(normalized["component"], {})
            normalized.update({
                "parameterization": str(solution.get("parameterization") or "import").lower(),
                "smiles": str(solution.get("smiles") or preset.get("smiles", "")),
                "itp": str(solution.get("itp") or ""),
                "gro": str(solution.get("gro") or ""),
                "prm": str(solution.get("prm") or ""),
                "forcefield_family": str(solution.get("forcefield_family") or "").lower(),
                "molecular_ion_charge": _solution_integer(
                    solution.get(
                        "molecular_ion_charge",
                        preset.get("molecular_ion_charge", 0),
                    ) or 0,
                    "molecular_ion_charge",
                ),
                "counterion": str(
                    solution.get("counterion") or preset.get("counterion", "CL")
                ).upper(),
                "counterion_charge": _solution_integer(
                    solution.get(
                        "counterion_charge",
                        preset.get("counterion_charge", -1),
                    ) or 0,
                    "counterion_charge",
                ),
            })
        elif normalized["category"] == "organic-solvent":
            preset = ORGANIC_SOLVENT_PRESETS.get(normalized["component"], {})
            normalized.update({
                "parameterization": str(solution.get("parameterization") or "import").lower(),
                "smiles": str(solution.get("smiles") or preset.get("smiles", "")),
                "itp": str(solution.get("itp") or ""),
                "gro": str(solution.get("gro") or ""),
                "prm": str(solution.get("prm") or ""),
                "molar_mass_g_mol": float(
                    solution.get("molar_mass_g_mol", preset.get("molar_mass_g_mol", 0)) or 0
                ),
                "density_g_ml": float(
                    solution.get("density_g_ml", preset.get("density_g_ml", 0)) or 0
                ),
                "forcefield_family": str(solution.get("forcefield_family") or "").lower(),
            })
        return normalized
    ions = environment.get("ions", {})
    if not isinstance(ions, Mapping):
        ions = {}
    return {
        "category": "ion",
        "component": "NaCl",
        "amount": float(ions.get("NaCl_mM", 0) or 0),
        "unit": "mM",
        "incorporation": "automatic",
        "neutralize": _legacy_neutralize_definition(environment),
    }


def salt_definition(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return the independently configured bulk monovalent salt."""
    if has_multicomponent_solution_schema(config):
        raise ConfigurationError(
            "The multi-component salt schema cannot be truncated to the legacy single-component builder; "
            "use solution_recipe_definition() for planning"
        )
    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    salt = environment.get("salt", {})
    # New configurations carry an explicit enabled flag.  Keep the component
    # as ``None`` when bulk salt is disabled so reports and downstream planners
    # cannot mistake the legacy NaCl placeholder for an actual salt request.
    if isinstance(salt, Mapping) and "enabled" in salt and not bool(salt.get("enabled")):
        amount = float(salt.get("amount_mM", 0) or 0)
        if amount > 0:
            raise ConfigurationError(
                "environment.salt.enabled=false cannot be combined with a non-zero amount_mM"
            )
        return {
            "component": None,
            "amount_mM": 0.0,
            "enabled": False,
            "neutralize": _legacy_neutralize_definition(environment),
        }
    if isinstance(salt, Mapping) and salt.get("component"):
        amount = float(salt.get("amount_mM", 0) or 0)
        return {
            "component": str(salt.get("component")),
            "amount_mM": amount,
            "enabled": bool(salt.get("enabled", amount > 0)),
            "neutralize": _legacy_neutralize_definition(environment),
        }
    solution = solution_definition(config)
    if solution["category"] == "ion" and solution["component"] in AUTOMATIC_SALTS:
        amount = float(solution["amount"])
        return {
            "component": str(solution["component"]),
            "amount_mM": amount,
            "enabled": amount > 0,
            "neutralize": bool(solution["neutralize"]),
        }
    return {
        "component": None,
        "amount_mM": 0.0,
        "enabled": False,
        "neutralize": bool(solution["neutralize"]),
    }


def target_ionic_strength_molar(config: Mapping[str, Any]) -> float:
    """Return target ionic strength for an automatic or reviewed salt."""
    if has_multicomponent_solution_schema(config):
        recipe = solution_recipe_definition(config)
        from .solution_catalog import salt_record, species_record
        if recipe.ions.mode == "ionic_strength" and recipe.ions.target_ionic_strength_M is not None:
            return float(recipe.ions.target_ionic_strength_M)
        strength = 0.0
        for request in recipe.salts:
            if request.target is None:
                continue
            concentration = (
                float(request.target.value) / 1000.0
                if request.target.unit == "mM" else
                float(request.target.value)
            )
            record = salt_record(request.salt)
            if record is None:
                continue
            for species_id, coefficient in record.stoichiometry:
                species = species_record(species_id)
                if species is not None and species.charge_e is not None:
                    strength += 0.5 * concentration * coefficient * species.charge_e ** 2
        return strength
    solution = solution_definition(config)
    bulk_salt = salt_definition(config)
    strength = float(bulk_salt["amount_mM"]) / 1000.0
    if solution["category"] == "ion" and solution["component"] not in AUTOMATIC_SALTS:
        molecular_charge = abs(int(solution.get("molecular_ion_charge", 0)))
        counterion_charge = abs(int(solution.get("counterion_charge", 0)))
        if molecular_charge and counterion_charge and molecular_charge % counterion_charge == 0:
            counterions = molecular_charge // counterion_charge
            concentration = float(solution["amount"]) / 1000.0
            strength += 0.5 * concentration * (
                molecular_charge ** 2 + counterions * counterion_charge ** 2
            )
    return strength


def _require_range(name: str, value: Any, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"{name} must be numeric") from exc
    if not minimum <= number <= maximum:
        raise ConfigurationError(f"{name} must be between {minimum} and {maximum}")
    return number


def checkpoint_interval_minutes(config: Mapping[str, Any]) -> int:
    """Return one strict GROMACS ``mdrun -cpt`` interval for every run path."""
    hardware = config.get("hardware", {})
    hardware = hardware if isinstance(hardware, Mapping) else {}
    raw = hardware.get("checkpoint_interval_minutes", 5)
    message = "hardware.checkpoint_interval_minutes must be an integer from 1 to 60"
    if isinstance(raw, bool):
        raise ConfigurationError(message)
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(message) from exc
    if not math.isfinite(value) or not value.is_integer() or not 1 <= value <= 60:
        raise ConfigurationError(message)
    return int(value)


def validate_config(
    config: Mapping[str, Any], *, require_files: bool = True, validation_scope: str = "full",
) -> None:
    """Validate scientific compatibility and basic runtime safety."""
    if validation_scope not in {"full", "topology"}:
        raise ConfigurationError(f"Unsupported validation scope: {validation_scope}")
    project = config.get("project", {})
    if require_files:
        input_path = Path(str(project.get("input_structure", "")))
        if not input_path.is_file():
            raise ConfigurationError(f"Input structure not found: {input_path}")
        if input_path.suffix.lower() not in {".pdb", ".gro", ".mol2", ".sdf"}:
            raise ConfigurationError("Input format must be PDB, GRO, MOL2 or SDF")
    selected = selected_component_ids(config)
    if not selected or len(set(selected)) != len(selected):
        raise ConfigurationError("Select at least one distinct component")
    roles = selected_component_role_lists(config)
    expected = [*roles["proteins"], *roles["ligands"]]
    components_cfg = config.get("components", {})
    component_mode = str(
        components_cfg.get("mode") or "" if isinstance(components_cfg, Mapping) else ""
    )
    ligand_topology_only = (
        validation_scope == "topology"
        and component_mode == "ligand-topology"
        and not roles["proteins"]
        and bool(roles["ligands"])
    )
    if not roles["proteins"] and not ligand_topology_only:
        raise ConfigurationError("Select at least one protein/receptor component for MD")
    if selected != expected:
        raise ConfigurationError(
            "components.selected must list all Protein/Receptor components first, followed by all Ligand components"
        )
    if set(roles["proteins"]) & set(roles["ligands"]):
        raise ConfigurationError("A component cannot appear in both Protein and Ligand roles")
    primary_ligand = primary_ligand_id(config)
    if primary_ligand is not None and primary_ligand not in roles["ligands"]:
        raise ConfigurationError(
            "components.primary_ligand must be one of components.ligands"
        )
    if not roles["ligands"] and config.get("free_energy", {}).get("enabled", False):
        raise ConfigurationError("MM/PBSA or MM/GBSA requires at least one selected ligand component")
    from .gaussian import GaussianSettings
    for center in (config.get("heme", {}).get("centers") or {}).values():
        if isinstance(center, Mapping) and center.get("route") == "mcpb":
            GaussianSettings.from_config(center.get("mcpb", {}), template=True)
    qm = config.get("qm", {})
    if qm.get("enabled", False):
        target = str(qm.get("target_component") or "")
        if not target or target not in selected:
            raise ConfigurationError("QM target_component must be one of the selected MD components")
        engine = str(qm.get("engine", "xtb")).lower()
        if engine == "gaussian":
            from .gaussian_substrate import substrate_settings
            substrate_settings(qm)
        elif engine != "xtb":
            raise ConfigurationError("QM engine must be xtb or gaussian")
        elif str(qm.get("method", "gfn2")).lower() not in {"gfn1", "gfn2"}:
            raise ConfigurationError("QM method must be gfn1 or gfn2")
        try:
            charge = qm.get("charge")
            if charge is not None and charge != "auto":
                int(charge)
            unpaired = int(qm.get("unpaired_electrons", 0))
        except (TypeError, ValueError) as exc:
            raise ConfigurationError("QM charge and unpaired_electrons must be integers") from exc
        if not 0 <= unpaired <= 20:
            raise ConfigurationError("QM unpaired_electrons must be between 0 and 20")
    env = config.get("environment", {})
    # Normalize the canonical recipe before any validation-scope early return.
    # A v0.5.45+ project may still contain packaged legacy defaults after
    # ``load_config``; ``solution_recipe_definition`` removes only those exact
    # defaults and never truncates an explicit multi-component declaration.
    canonical_recipe = None
    if has_multicomponent_solution_schema(config):
        canonical_recipe = solution_recipe_definition(config)
    _require_range("pH", env.get("ph", 7.4), 2.0, 12.0)
    sim = config.get("simulation", {})
    _require_range("temperature_K", sim.get("temperature_K"), 250.0, 400.0)
    _require_range("pressure_bar", sim.get("pressure_bar"), 0.0, 1000.0)
    timestep = _require_range("timestep_fs", sim.get("timestep_fs"), 0.1, 4.0)
    if timestep > 2.0 and sim.get("constraints", "h-bonds") == "none":
        raise ConfigurationError("Timestep >2 fs requires an explicitly validated constraint strategy")
    for key, unit in (("nvt_time_ps", "ps"), ("npt_time_ps", "ps"), ("production_time_ns", "ns")):
        time_to_ps(sim.get(key), default_unit=unit)
    if int(sim.get("replicas", 1)) < 1:
        raise ConfigurationError("replicas must be at least 1")
    analysis = config.get("analysis", {})
    if not isinstance(analysis, Mapping):
        raise ConfigurationError("analysis must be a mapping")
    if not isinstance(analysis.get("multimer_mode", False), bool):
        raise ConfigurationError("analysis.multimer_mode must be true or false")
    multimer_source = str(analysis.get("multimer_detection_source", "unavailable"))
    if multimer_source not in MULTIMER_SOURCES:
        raise ConfigurationError("analysis.multimer_detection_source is invalid")
    protein_chain_count = analysis.get("detected_protein_chain_count")
    if protein_chain_count is not None and (
        isinstance(protein_chain_count, bool)
        or not isinstance(protein_chain_count, int)
        or protein_chain_count < 0
    ):
        raise ConfigurationError(
            "analysis.detected_protein_chain_count must be null or a non-negative integer"
        )
    if str(analysis.get("replica_weighting", "equal")).lower() != "equal":
        raise ConfigurationError(
            "analysis.replica_weighting currently supports equal only"
        )
    if str(sim.get("equilibration_pressure_coupling", "auto")).lower() not in {
        "auto", "c-rescale", "berendsen", "parrinello-rahman",
    }:
        raise ConfigurationError(
            "simulation.equilibration_pressure_coupling must be auto, c-rescale, "
            "berendsen or parrinello-rahman"
        )
    hardware = config.get("hardware", {})
    if not isinstance(hardware, Mapping):
        raise ConfigurationError("hardware must be a mapping")
    cpu_mode = str(hardware.get("cpu_limit_mode", "threads")).lower()
    if cpu_mode not in {"percent", "threads"}:
        raise ConfigurationError("hardware.cpu_limit_mode must be percent or threads")
    _require_range(
        "hardware.cpu_limit_value", hardware.get("cpu_limit_value", 8),
        1.0 if cpu_mode == "threads" else 5.0,
        1024.0 if cpu_mode == "threads" else 100.0,
    )
    _require_range("hardware.openmp_threads", hardware.get("openmp_threads", 1), 1.0, 1024.0)
    _require_range("hardware.mpi_ranks", hardware.get("mpi_ranks", 1), 1.0, 1024.0)
    if not isinstance(hardware.get("auto_benchmark", False), bool):
        raise ConfigurationError("hardware.auto_benchmark must be true or false")
    benchmark_goal = str(hardware.get("benchmark_goal", "single")).strip().lower()
    if benchmark_goal not in {"single", "throughput"}:
        raise ConfigurationError("hardware.benchmark_goal must be single or throughput")
    _require_range(
        "hardware.max_parallel_replicas",
        hardware.get("max_parallel_replicas", 2), 1.0, 2.0,
    )
    _require_range(
        "hardware.production_parallel_jobs",
        hardware.get("production_parallel_jobs", 1), 1.0, 2.0,
    )
    for key in ("benchmark_cuda_graphs", "cuda_graphs"):
        if not isinstance(hardware.get(key, False), bool):
            raise ConfigurationError(f"hardware.{key} must be true or false")
    if (
        (hardware.get("benchmark_cuda_graphs", False) or hardware.get("cuda_graphs", False))
        and not hardware.get("use_gpu", False)
    ):
        raise ConfigurationError("CUDA Graphs can only be tested or used with GPU enabled")
    assignment = hardware.get("gpu_task_assignment")
    if assignment is not None:
        if not isinstance(assignment, Mapping):
            raise ConfigurationError("hardware.gpu_task_assignment must be a mapping")
        expected_tasks = {"nb", "pme", "bonded", "update"}
        if set(assignment) != expected_tasks or any(
            str(value).lower() not in {"cpu", "gpu"}
            for value in assignment.values()
        ):
            raise ConfigurationError(
                "hardware.gpu_task_assignment must define nb/pme/bonded/update as cpu or gpu"
            )
    _require_range(
        "hardware.benchmark_steps", hardware.get("benchmark_steps", 1000),
        500.0, 1_000_000.0,
    )
    _require_range(
        "hardware.benchmark_timeout_seconds",
        hardware.get("benchmark_timeout_seconds", 60), 10.0, 3600.0,
    )
    checkpoint_interval_minutes(config)
    gpu_target = _require_range(
        "hardware.gpu_target_percent", hardware.get("gpu_target_percent", 0), 0.0, 100.0,
    )
    if hardware.get("use_gpu", False) and gpu_target <= 0:
        raise ConfigurationError(
            "hardware.gpu_target_percent must be greater than zero when CUDA is enabled"
        )
    memory_mode = str(hardware.get("memory_limit_mode", "percent")).lower()
    if memory_mode not in {"percent", "gib"}:
        raise ConfigurationError("hardware.memory_limit_mode must be percent or gib")
    _require_range(
        "hardware.memory_limit_value", hardware.get("memory_limit_value", 80),
        0.25 if memory_mode == "gib" else 10.0,
        4096.0 if memory_mode == "gib" else 100.0,
    )
    box = config.get("box", {})
    if str(box.get("type", "")).lower() not in {"dodecahedron", "cubic", "triclinic", "octahedron"}:
        raise ConfigurationError("Unsupported box type")
    _require_range("box.distance_nm", box.get("distance_nm"), 0.5, 5.0)
    if str(box.get("selection_mode", "manual")).lower() not in {"auto", "manual"}:
        raise ConfigurationError("box.selection_mode must be auto or manual")
    equilibration = config.get("equilibration", {})
    if not isinstance(equilibration, Mapping):
        raise ConfigurationError("equilibration must be a mapping")
    if not isinstance(equilibration.get("require_stable_before_production", False), bool):
        raise ConfigurationError("equilibration.require_stable_before_production must be true or false")
    validate_md_policy(config)
    forcefield = config.get("forcefield", {})
    protein_ff = str(forcefield.get("protein", "")).lower()
    ligand_ff = str(forcefield.get("ligand", "")).lower()
    family = PROTEIN_FORCEFIELD_FAMILIES.get(protein_ff)
    compatible = {
        "amber": {"gaff", "gaff2", "user-amber"},
        "charmm": {"cgenff", "user-charmm"},
        "opls": {"ligpargen", "user-opls"},
        "gromos": {"user-gromos"},
    }
    if family and ligand_ff not in compatible[family]:
        raise ConfigurationError(
            f"Incompatible force fields: protein={protein_ff}, ligand={ligand_ff}. "
            "Do not directly mix AMBER, CHARMM and OPLS parameter families."
        )
    ligand_configs: list[tuple[str, Mapping[str, Any]]] = []
    default_ligand = config.get("ligand", {})
    if isinstance(default_ligand, Mapping):
        ligand_configs.append(("ligand", default_ligand))
    per_ligand = config.get("ligands", {})
    if isinstance(per_ligand, Mapping):
        ligand_configs.extend(
            (f"ligands.{identifier}", item)
            for identifier, item in per_ligand.items()
            if isinstance(item, Mapping)
        )
    for label, ligand_cfg in ligand_configs:
        if (
            str(ligand_cfg.get("parameterization", "import")).lower() == "import"
            and ligand_cfg.get("itp")
        ):
            declared_family = str(ligand_cfg.get("forcefield_family") or "").lower()
            if declared_family != family:
                raise ConfigurationError(
                    f"{label}.forcefield_family must be explicitly confirmed for imported parameters "
                    f"and match the system family: declared={declared_family or 'missing'}, "
                    f"required={family or 'unsupported'}"
                )
            expected_label = f"user-{declared_family}"
            if ligand_ff != expected_label:
                raise ConfigurationError(
                    f"forcefield.ligand must be {expected_label!r} for the explicitly confirmed "
                    f"imported parameter family, not {ligand_ff!r}"
                )
    water = str(forcefield.get("water", "")).lower()
    compatible_water = FORCEFIELD_WATER_MODELS
    if protein_ff in compatible_water and water not in compatible_water[protein_ff]:
        raise ConfigurationError(
            f"Water model {water!r} is not accepted by the built-in compatibility policy for {protein_ff}. "
            "Use a force-field-supported model or extend the reviewed compatibility table."
        )
    if validation_scope == "topology":
        return
    buffer_cfg = env.get("buffer", {})
    if isinstance(buffer_cfg, Mapping):
        _require_range(
            "environment.buffer.concentration_mM",
            buffer_cfg.get("concentration_mM", 0), 0.0, 1000.0,
        )
        if not str(buffer_cfg.get("name") or "none").strip():
            raise ConfigurationError("environment.buffer.name cannot be empty")
    special_cfg = env.get("special_components", {})
    if isinstance(special_cfg, Mapping):
        if str(special_cfg.get("structural_water", "remove")) not in {
            "remove", "keep", "keep-active-site",
        }:
            raise ConfigurationError(
                "environment.special_components.structural_water must be remove, keep or keep-active-site"
            )
    if canonical_recipe is not None:
        # The canonical schema is the production authority.  Keep all recipe
        # validation here deliberately structural: topology availability and
        # parameterization are checked by the project preflight after the
        # normalized recipe has reached the planner/builder chain.
        from .solution_catalog import salt_record, species_record

        for request in canonical_recipe.solvents.cosolvents:
            record = species_record(request.species)
            if record is None or record.role != "cosolvent":
                raise ConfigurationError(
                    f"Unknown organic solvent {request.species!r}; use a reviewed solution catalog identity"
                )
            if request.target.value <= 0:
                raise ConfigurationError(
                    f"environment.solvents.cosolvents.{request.identifier}.target must be positive"
                )
        for request in canonical_recipe.salts:
            record = salt_record(request.salt)
            if record is None:
                raise ConfigurationError(
                    f"Unknown system salt {request.salt!r}; reviewed salts include None, NaCl, KCl, NH4Cl and Tris-HCl"
                )
            if request.target is not None and request.target.value < 0:
                raise ConfigurationError(
                    f"environment.salts.items.{request.identifier}.target must be non-negative"
                )
            for species_id, _coefficient in record.stoichiometry:
                species = species_record(species_id)
                if species is None or species.charge_e in (None, 0):
                    raise ConfigurationError(
                        f"Salt {request.salt!r} references an unresolved ion species {species_id!r}"
                    )
        for request in canonical_recipe.ions.direct:
            species = species_record(request.species)
            if species is None or species.charge_e in (None, 0):
                raise ConfigurationError(
                    f"Direct ion {request.species!r} has no reviewed catalog charge"
                )
        return

    bulk_salt = salt_definition(config)
    if bulk_salt.get("enabled") and bulk_salt["component"] not in AUTOMATIC_SALTS:
        raise ConfigurationError("Bulk salt currently supports NaCl or KCl; use the reviewed molecular-ion route for other salts")
    _require_range("environment.salt.amount_mM", bulk_salt["amount_mM"], 0.0, 5000.0)
    solution = solution_definition(config)
    category = solution["category"]
    amount = float(solution["amount"])
    if category == "ion":
        component = str(solution["component"]).strip()
        if not component:
            raise ConfigurationError("Ion/salt component name is required")
        if solution["unit"] != "mM":
            raise ConfigurationError("Ion/salt solution content must use mM")
        _require_range("environment.solution.amount", amount, 0.0, 5000.0)
        if component in AUTOMATIC_SALTS:
            if solution["incorporation"] != "automatic":
                raise ConfigurationError(
                    "Supported NaCl/KCl solution composition must use incorporation: automatic"
                )
        else:
            parameterization = str(solution.get("parameterization") or "import").lower()
            if parameterization not in {"import", "acpype"}:
                raise ConfigurationError(
                    "environment.solution.parameterization must be import or acpype"
                )
            if amount > 0 and solution["incorporation"] != "automatic-reviewed":
                raise ConfigurationError(
                    "A molecular ion such as NH4+ requires incorporation: automatic-reviewed"
                )
            if amount == 0 and solution["incorporation"] not in {"none", "automatic-reviewed"}:
                raise ConfigurationError(
                    "A zero-concentration molecular ion must use incorporation: none or automatic-reviewed"
                )
            molecular_charge = int(solution.get("molecular_ion_charge", 0))
            counterion_charge = int(solution.get("counterion_charge", 0))
            counterion = str(solution.get("counterion") or "").upper()
            if molecular_charge == 0:
                raise ConfigurationError("Molecular-ion charge must be a non-zero integer")
            if counterion_charge == 0 or molecular_charge * counterion_charge >= 0:
                raise ConfigurationError(
                    "Counterion charge must be a non-zero integer with the opposite sign"
                )
            if abs(molecular_charge) % abs(counterion_charge) != 0:
                raise ConfigurationError(
                    "Molecular-ion/counterion charges do not give an integral salt stoichiometry"
                )
            if counterion not in ION_FORMAL_CHARGES_FOR_CONFIG:
                raise ConfigurationError(
                    "Reviewed molecular salts currently require a supported monatomic counterion: "
                    + ", ".join(sorted(ION_FORMAL_CHARGES_FOR_CONFIG))
                )
            if ION_FORMAL_CHARGES_FOR_CONFIG[counterion] != counterion_charge:
                raise ConfigurationError(
                    f"Counterion {counterion} has formal charge "
                    f"{ION_FORMAL_CHARGES_FOR_CONFIG[counterion]:+d}, not {counterion_charge:+d}"
                )
            if amount > 0:
                if parameterization == "acpype":
                    if family != "amber":
                        raise ConfigurationError(
                            "Automatic ACPYPE/GAFF2 molecular-ion parameterization requires an AMBER protein force field"
                        )
                    if not str(solution.get("smiles") or "").strip():
                        raise ConfigurationError(
                            "Automatic molecular-ion parameterization requires environment.solution.smiles"
                        )
                    declared_family = str(solution.get("forcefield_family") or "amber").lower()
                    if declared_family != "amber":
                        raise ConfigurationError(
                            "Automatically generated GAFF2 molecular-ion parameters belong to the AMBER family"
                        )
                else:
                    for key in ("itp", "gro"):
                        value = str(solution.get(key) or "")
                        if not value:
                            from .solution_preflight import SolutionComponentPreflight
                            advice = SolutionComponentPreflight.evaluate(
                                solution, str(config.get("forcefield", {}).get("protein") or ""))["message"]
                            raise ConfigurationError(
                                f"Molecular-ion insertion requires environment.solution.{key}. {advice}"
                            )
                        if require_files and not Path(value).is_file():
                            raise ConfigurationError(f"Molecular-ion {key.upper()} file not found: {value}")
                    prm_value = str(solution.get("prm") or "")
                    if prm_value and require_files and not Path(prm_value).is_file():
                        raise ConfigurationError(f"Molecular-ion PRM file not found: {prm_value}")
                    declared_family = str(solution.get("forcefield_family") or "").lower()
                    if declared_family != family:
                        raise ConfigurationError(
                            "Molecular-ion parameter family must be explicitly confirmed and match the system force field: "
                            f"declared={declared_family or 'missing'}, required={family or 'unsupported'}"
                        )
    elif category == "organic-solvent":
        parameterization = str(solution.get("parameterization") or "import").lower()
        if parameterization not in {"import", "acpype"}:
            raise ConfigurationError(
                "environment.solution.parameterization must be import or acpype"
            )
        if not str(solution["component"]).strip():
            raise ConfigurationError("Organic-solvent component name is required")
        if solution["unit"] not in ORGANIC_CONTENT_UNITS:
            raise ConfigurationError("Organic-solvent content unit must be % v/v, % w/w or mol%")
        _require_range("environment.solution.amount", amount, 0.0, 100.0)
        if amount >= 100.0:
            raise ConfigurationError(
                "Automatic water replacement requires organic-solvent content below 100%; "
                "use a separately equilibrated neat-solvent box for 100% solvent"
            )
        incorporation = solution["incorporation"]
        if amount == 0 and incorporation in {"record-only", "none", "automatic-reviewed"}:
            pass
        elif incorporation != "automatic-reviewed":
            raise ConfigurationError(
                "A non-zero organic-solvent content cannot be record-only because that would simulate pure water. "
                "Use incorporation: automatic-reviewed with a reviewed single-molecule ITP/GRO parameter set."
            )
        if amount > 0:
            _require_range(
                "environment.solution.molar_mass_g_mol",
                solution.get("molar_mass_g_mol", 0), 1.0, 2000.0,
            )
            _require_range(
                "environment.solution.density_g_ml",
                solution.get("density_g_ml", 0), 0.1, 5.0,
            )
            if parameterization == "acpype":
                if family != "amber":
                    raise ConfigurationError(
                        "Automatic ACPYPE/GAFF2 organic-solvent parameterization requires an AMBER protein force field"
                    )
                if not str(solution.get("smiles") or "").strip():
                    raise ConfigurationError(
                        "Automatic organic-solvent parameterization requires environment.solution.smiles"
                    )
                declared_family = str(solution.get("forcefield_family") or "amber").lower()
                if declared_family != "amber":
                    raise ConfigurationError(
                        "Automatically generated GAFF2 organic-solvent parameters belong to the AMBER family"
                    )
            else:
                for key in ("itp", "gro"):
                    value = str(solution.get(key) or "")
                    if not value:
                        from .solution_preflight import SolutionComponentPreflight
                        advice = SolutionComponentPreflight.evaluate(
                            solution, str(config.get("forcefield", {}).get("protein") or ""))["message"]
                        raise ConfigurationError(
                            f"Organic-solvent import requires environment.solution.{key}. {advice}"
                        )
                    if require_files and not Path(value).is_file():
                        raise ConfigurationError(f"Organic-solvent {key.upper()} file not found: {value}")
                prm_value = str(solution.get("prm") or "")
                if prm_value and require_files and not Path(prm_value).is_file():
                    raise ConfigurationError(f"Organic-solvent PRM file not found: {prm_value}")
                declared_family = str(solution.get("forcefield_family") or "").lower()
                if declared_family != family:
                    raise ConfigurationError(
                        "Organic-solvent parameter family must be explicitly confirmed and match the system force field: "
                        f"declared={declared_family or 'missing'}, required={family or 'unsupported'}"
                    )
    else:
        raise ConfigurationError("environment.solution.category must be ion or organic-solvent")
    ions = env.get("ions", {})
    if not isinstance(ions, Mapping):
        ions = {}
    if any(float(ions.get(name, 0) or 0) > 0 for name in ("MgCl2_mM", "CaCl2_mM")):
        raise ConfigurationError(
            "Divalent salts require an explicit, reviewed ion-count protocol."
        )
    legacy_nacl = float(ions.get("NaCl_mM", 0) or 0)
    legacy_kcl = float(ions.get("KCl_mM", 0) or 0)
    if legacy_nacl > 0 and legacy_kcl > 0:
        raise ConfigurationError("Mixed legacy NaCl/KCl settings are not supported; choose one environment.solution component")


def nsteps(duration: Any, timestep_fs: float, *, default_unit: str) -> int:
    """Convert a duration and time step to an integral GROMACS step count."""
    steps = time_to_ps(duration, default_unit=default_unit) / (float(timestep_fs) / 1000.0)
    rounded = round(steps)
    if abs(steps - rounded) > 1e-7:
        raise ConfigurationError(f"Duration {duration!r} is not divisible by timestep {timestep_fs} fs")
    return int(rounded)
