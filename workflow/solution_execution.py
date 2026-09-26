"""Compile a multi-component SolutionRecipe into a GROMACS execution plan.

The chemistry schema must not embed GROMACS primitives.  This module maps each
chemical role to one execution binding:

- base solvent        -> ``gmx solvate`` (water fill)
- molecular cosolvent -> ``gmx insert-molecules`` (pre-solvation)
- polyatomic ion      -> ``gmx insert-molecules`` (pre-solvation, e.g. NH4+)
- monatomic ion       -> ``gmx genion`` (post-solvation, e.g. Cl-)

This is the bridge that the legacy single-``solution_definition`` executor was
missing: it consumes the already-correct ``SolutionRecipe``/``SolutionPlan`` and
emits per-component parameterization descriptors plus the charge ledger.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .config import (
    MOLECULAR_ION_PRESETS, ORGANIC_SOLVENT_PRESETS, has_multicomponent_solution_schema,
)
from .cosolvent import estimate_cosolvent_count
from .errors import ConfigurationError
from .solution_catalog import salt_record, species_record
from .solution_planner import PlanningContext, SolutionPlan, plan_solution_recipe
from .solution_schema import normalize_solution_recipe


MOLECULAR_INSERTION_CAPABILITY = "pre_solvation_molecular_component"


def _uses_molecular_insertion(species_id: str) -> bool:
    """Return the catalog-reviewed execution capability for one species.

    Dispatching on this capability keeps NH4+, HTris+, and future reviewed
    polyatomic components on the same insertion primitive without embedding a
    species-name allow-list in the executor.
    """
    record = species_record(species_id)
    return bool(record and record.execution_capability == MOLECULAR_INSERTION_CAPABILITY)

# Canonical schema unit -> legacy estimator unit.
_LEGACY_COMPOSITION_UNITS = {
    "percent_vv": "% v/v",
    "percent_ww": "% w/w",
    "percent_wv": "% w/v",
    "mole_fraction": "mol%",
}


@dataclass(frozen=True, slots=True)
class MolecularComponentBinding:
    """One pre-solvation molecular insertion (cosolvent or polyatomic ion)."""

    identifier: str
    kind: str  # "organic-solvent" | "molecular-ion"
    stem: str  # "cosolvent" | "molecular_ion"
    species: str
    count: int
    charge_e: int
    solution: Mapping[str, Any]
    count_basis: str  # "solvent_capacity" | "cell_volume"


@dataclass(frozen=True, slots=True)
class MolecularComponentSpec:
    """A parameterization descriptor independent of box volume and charge.

    ``topology`` stage needs these to produce one ITP/GRO per molecular
    component before any box is known.  Counts are added later by the builder
    stage, which has the box volume and system charge.
    """

    identifier: str
    kind: str  # "organic-solvent" | "molecular-ion"
    stem: str  # "cosolvent" | "molecular_ion"
    species: str
    charge_e: int
    solution: Mapping[str, Any]
    count_basis: str  # "solvent_capacity" | "cell_volume"


@dataclass(frozen=True, slots=True)
class MonatomicComponentBinding:
    """One post-solvation genion species and its final planned count."""

    species: str
    charge_e: int
    count: int


@dataclass(frozen=True, slots=True)
class SolutionExecutionPlan:
    """Compiled execution bindings plus the distinct bulk/neutralization ledger."""

    molecular_components: tuple[MolecularComponentBinding, ...]
    monatomic_components: tuple[MonatomicComponentBinding, ...]
    bulk_formula_units: Mapping[str, int]
    neutralization_ledger: Mapping[str, int]
    total_charge_e: float
    plan: SolutionPlan


def _legacy_cosolvent_solution(
    request, *, species: str, parameter_status: str, topology_reference: str | None,
) -> dict[str, Any]:
    preset = ORGANIC_SOLVENT_PRESETS.get(species, {})
    parameterization = "import" if topology_reference else "acpype"
    if parameterization == "acpype" and not preset.get("smiles"):
        raise ConfigurationError(
            f"Cosolvent species {species!r} has no automatic GAFF2 SMILES; provide a reviewed topology"
        )
    return {
        "category": "organic-solvent",
        "component_id": request.identifier,
        "component": species,
        "molecule_type_name": (
            species_record(species).molecule_type_name
            if species_record(species) is not None else None
        ),
        "residue_name": (
            species_record(species).residue_name
            if species_record(species) is not None else None
        ),
        "amount": request.target.value,
        "unit": _LEGACY_COMPOSITION_UNITS.get(request.target.unit, request.target.unit),
        "incorporation": "automatic-reviewed",
        "parameterization": parameterization,
        "smiles": preset.get("smiles", ""),
        "itp": topology_reference or "",
        "gro": "",
        "prm": "",
        "molar_mass_g_mol": preset.get("molar_mass_g_mol", 0.0),
        "density_g_ml": preset.get("density_g_ml", 0.0),
    }


def _legacy_molecular_ion_solution(
    salt: str, *, amount_mM: float, counterion: str, counterion_charge: int,
    molecular_ion_charge: int, smiles: str, molecular_species: str | None = None,
) -> dict[str, Any]:
    """Build the legacy-shaped descriptor used by the parameterization routes.

    The descriptor remains deliberately small for old callers, but the
    canonical molecular species is carried explicitly.  In particular this
    prevents the Tris-HCl parent salt label from being mistaken for the
    protonated HTris+ molecule when metadata/manifests are generated.
    """
    species_id = str(molecular_species or salt)
    record = species_record(species_id)
    return {
        "category": "ion",
        "component_id": species_id,
        "molecular_species": species_id,
        "component": salt,
        "display_name": record.display_name if record else species_id,
        "molecule_type_name": record.molecule_type_name if record else None,
        "residue_name": record.residue_name if record else None,
        "amount": amount_mM,
        "unit": "mM",
        "incorporation": "automatic-reviewed",
        "parameterization": "acpype",
        "smiles": smiles,
        "itp": "",
        "gro": "",
        "prm": "",
        "molecular_ion_charge": molecular_ion_charge,
        "counterion": counterion,
        "counterion_charge": counterion_charge,
    }


def _plan_for_recipe(recipe, box_volume_nm3: float, temperature_K: float, existing_charge_e: float) -> SolutionPlan:
    context = PlanningContext(
        box_volume_nm3=box_volume_nm3, temperature_K=temperature_K,
        existing_net_charge_e=existing_charge_e,
    )
    return plan_solution_recipe(recipe, context)


def _component_by_species(plan: SolutionPlan, species: str):
    for component in plan.components:
        if component.species == species:
            return component
    return None


def compile_solution_execution(
    config: Mapping[str, Any],
    *,
    box_volume_nm3: float,
    temperature_K: float,
    existing_net_charge_e: float,
    accessible_solvent_water_count: int | None = None,
) -> SolutionExecutionPlan:
    """Compile molecular/monatomic execution bindings from the solution recipe."""
    if not has_multicomponent_solution_schema(config):
        raise ConfigurationError(
            "Solution execution compilation requires the multi-component solution schema"
        )
    recipe = normalize_solution_recipe(config)
    # A compiler result is executable, so every requested cosolvent must have
    # both a catalog identity and an explicit parameterization review state.
    # The planner intentionally reports these as ``needs_review`` for UI/report
    # use; do not turn that diagnostic into a binding (or a zero-count skip)
    # here.  ``generated`` is a successful automatic parameterization state and
    # remains valid alongside imported/reviewed topology states.
    for request in recipe.solvents.cosolvents:
        if species_record(request.species) is None:
            raise ConfigurationError(
                f"Unknown organic solvent {request.species!r}; a reviewed catalog identity is required"
            )
        if request.parameter_status == "missing":
            raise ConfigurationError(
                f"Organic solvent {request.species!r} lacks reviewed parameterization; "
                "set parameter_status to imported, generated or reviewed"
            )
    plan = _plan_for_recipe(
        recipe, box_volume_nm3, temperature_K, existing_net_charge_e,
    )
    if plan.status == "blocked":
        raise ConfigurationError("SOLUTION_EXECUTION_BLOCKED: " + "; ".join(plan.errors))

    molecular: list[MolecularComponentBinding] = []
    monatomic: list[MonatomicComponentBinding] = []
    bulk_formula_units: dict[str, int] = {}
    neutralization_ledger: dict[str, int] = {}

    # Molecular cosolvents are pre-solvation insert-molecules with a
    # solvent-capacity basis (their legacy %v/v semantics).
    for request in recipe.solvents.cosolvents:
        record = species_record(request.species)
        if accessible_solvent_water_count is not None:
            preset = ORGANIC_SOLVENT_PRESETS.get(request.species, {})
            count = estimate_cosolvent_count(
                accessible_solvent_water_count, request.target.value,
                _LEGACY_COMPOSITION_UNITS.get(request.target.unit, request.target.unit),
                float(preset.get("molar_mass_g_mol", 0.0) or 0.0),
                float(preset.get("density_g_ml", 0.0) or 0.0),
            )
        else:
            component = _component_by_species(plan, request.species)
            count = int(component.final_count) if component and component.final_count is not None else 0
        if count <= 0:
            continue
        solution = _legacy_cosolvent_solution(
            request, species=request.species,
            parameter_status=request.parameter_status,
            topology_reference=request.topology_reference,
        )
        molecular.append(MolecularComponentBinding(
            identifier=request.identifier, kind="organic-solvent", stem="cosolvent",
            species=request.species, count=count,
            charge_e=int(record.charge_e or 0) if record else 0,
            solution=solution, count_basis="solvent_capacity",
        ))

    # Salts expand to polyatomic (insert-molecules) and monatomic (genion) ions.
    for request in recipe.salts:
        record = salt_record(request.salt)
        if record is None:
            raise ConfigurationError(f"Unknown salt {request.salt!r} for execution")
        parent = _component_by_species(plan, request.salt)
        formula_units = int(parent.final_count) if parent and parent.final_count is not None else 0
        bulk_formula_units[request.salt] = formula_units
        for species_id, coefficient in record.stoichiometry:
            ion = _component_by_species(plan, species_id)
            bulk_count = int(ion.final_count) if ion and ion.final_count is not None else 0
            if bulk_count <= 0:
                continue
            species = species_record(species_id)
            charge = int(species.charge_e or 0) if species else 0
            if _uses_molecular_insertion(species_id):
                preset = MOLECULAR_ION_PRESETS.get(request.salt, {})
                counterion_species = next(
                    (sid for sid, _ in record.stoichiometry if sid != species_id), "CL",
                )
                counterion = species_record(counterion_species)
                solution = _legacy_molecular_ion_solution(
                    request.salt, amount_mM=request.target.value,
                    counterion=counterion_species,
                    counterion_charge=int(counterion.charge_e or 0) if counterion else 0,
                    molecular_ion_charge=charge,
                    smiles=preset.get("smiles", ""), molecular_species=species_id,
                )
                # ``component_id`` identifies the recipe request while
                # ``molecular_species`` identifies the actual inserted
                # molecule.  Keep both fields distinct for multi-salt recipes.
                solution["component_id"] = request.identifier
                molecular.append(MolecularComponentBinding(
                    identifier=f"{request.identifier}:{species_id}",
                    kind="molecular-ion", stem="molecular_ion",
                    species=species_id, count=bulk_count, charge_e=charge,
                    solution=solution, count_basis="cell_volume",
                ))
            else:
                monatomic.append(MonatomicComponentBinding(
                    species=species_id, charge_e=charge, count=bulk_count,
                ))

    # Neutralization must be assigned to the same execution stage as its
    # species: polyatomic neutralizer joins the pre-solvation insertion, while
    # a monatomic neutralizer joins genion (never waits for genion incorrectly).
    for species_id, count in plan.added_counterions:
        species = species_record(species_id)
        charge = int(species.charge_e or 0) if species else 0
        neutralization_ledger[species_id] = count
        if _uses_molecular_insertion(species_id):
            binding = next(
                (item for item in molecular if item.species == species_id), None,
            )
            if binding is None:
                raise ConfigurationError(
                    f"Neutralizing polyatomic ion {species_id!r} has no molecular binding"
                )
            updated = MolecularComponentBinding(
                binding.identifier, binding.kind, binding.stem, binding.species,
                binding.count + count, binding.charge_e, binding.solution, binding.count_basis,
            )
            molecular = [updated if item.species == species_id else item for item in molecular]
        else:
            binding = next(
                (item for item in monatomic if item.species == species_id), None,
            )
            if binding is None:
                monatomic.append(MonatomicComponentBinding(
                    species=species_id, charge_e=charge, count=count,
                ))
            else:
                monatomic = [
                    MonatomicComponentBinding(item.species, item.charge_e, item.count + count)
                    if item.species == species_id else item
                    for item in monatomic
                ]

    return SolutionExecutionPlan(
        molecular_components=tuple(molecular),
        monatomic_components=tuple(monatomic),
        bulk_formula_units=bulk_formula_units,
        neutralization_ledger=neutralization_ledger,
        total_charge_e=plan.total_charge_e,
        plan=plan,
    )


def molecular_component_specs(config: Mapping[str, Any]) -> tuple[MolecularComponentSpec, ...]:
    """Return every molecular parameterization descriptor from the recipe.

    Counts are intentionally absent: parameterization happens before the box is
    built, so only the chemistry-to-binding mapping is needed here.
    """
    if not has_multicomponent_solution_schema(config):
        raise ConfigurationError(
            "Solution parameterization compilation requires the multi-component solution schema"
        )
    recipe = normalize_solution_recipe(config)
    specs: list[MolecularComponentSpec] = []
    for request in recipe.solvents.cosolvents:
        record = species_record(request.species)
        specs.append(MolecularComponentSpec(
            identifier=request.identifier, kind="organic-solvent", stem="cosolvent",
            species=request.species,
            charge_e=int(record.charge_e or 0) if record else 0,
            solution=_legacy_cosolvent_solution(
                request, species=request.species,
                parameter_status=request.parameter_status,
                topology_reference=request.topology_reference,
            ),
            count_basis="solvent_capacity",
        ))
    for request in recipe.salts:
        record = salt_record(request.salt)
        if record is None:
            raise ConfigurationError(f"Unknown salt {request.salt!r} for parameterization")
        for species_id, _coefficient in record.stoichiometry:
            if not _uses_molecular_insertion(species_id):
                continue
            species = species_record(species_id)
            charge = int(species.charge_e or 0) if species else 0
            preset = MOLECULAR_ION_PRESETS.get(request.salt, {})
            counterion_species = next(
                (sid for sid, _ in record.stoichiometry if sid != species_id), "CL",
            )
            counterion = species_record(counterion_species)
            descriptor = _legacy_molecular_ion_solution(
                    request.salt, amount_mM=request.target.value,
                    counterion=counterion_species,
                    counterion_charge=int(counterion.charge_e or 0) if counterion else 0,
                    molecular_ion_charge=charge,
                    smiles=preset.get("smiles", ""), molecular_species=species_id,
                )
            descriptor["component_id"] = request.identifier
            specs.append(MolecularComponentSpec(
                identifier=f"{request.identifier}:{species_id}",
                kind="molecular-ion", stem="molecular_ion", species=species_id,
                charge_e=charge,
                solution=descriptor,
                count_basis="cell_volume",
            ))
    return tuple(specs)
