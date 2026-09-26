"""Pure planning engine for multi-component solvent and electrolyte recipes."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any, Mapping

from .errors import ConfigurationError
from .solution_catalog import BufferRecord, buffer_record, salt_record, species_record
from .solution_schema import (
    AVOGADRO_PER_MOLAR_NM3, ROUND_HALF_UP, CompositionTarget, SolutionRecipe,
    concentration_to_formula_units, round_half_up,
)


AVOGADRO = 6.02214076e23
MOLECULES_PER_MOLAR_NM3 = AVOGADRO_PER_MOLAR_NM3
_STAGES = {"geometric_estimate", "post_solvation", "post_npt"}
_ROLES = {"bulk", "structural", "catalytic", "unknown"}
_STATUS_RANK = {"ready": 0, "needs_review": 1, "blocked": 2}


@dataclass(frozen=True, slots=True)
class ExistingSpecies:
    species_id: str
    count: int
    role: str
    source: str


@dataclass(frozen=True, slots=True)
class PlanningContext:
    box_volume_nm3: float
    temperature_K: float
    effective_solvent_volume_nm3: float | None = None
    target_ph: float | None = None
    existing_species: tuple[ExistingSpecies, ...] = ()
    existing_net_charge_e: float = 0.0
    base_solvent_count: int | None = None
    stage: str = "geometric_estimate"


@dataclass(frozen=True, slots=True)
class CalculationEvidence:
    label: str
    formula: str
    inputs: tuple[tuple[str, float | int | str], ...]
    result: float | int | None


@dataclass(frozen=True, slots=True)
class ComponentPlan:
    identifier: str
    species: str
    category: str
    parent_id: str | None
    target: CompositionTarget | None
    recommended_count_raw: float | None
    recommended_count: int | None
    user_override_count: int | None
    override_reason: str | None
    final_count: int | None
    achieved_concentration_M: float | None
    achieved_composition: float | None
    charge_e: int | None
    parameter_status: str
    provenance: str
    status: str
    evidence: tuple[CalculationEvidence, ...] = ()
    warnings: tuple[str, ...] = ()


SpeciesPlan = ComponentPlan


@dataclass(frozen=True, slots=True)
class BufferDistribution:
    buffer_id: str
    system: str
    form_identifier: str
    fraction: float
    recommended_count_raw: float | None
    final_count: int | None
    charge_e: int | None
    pka_source: str


@dataclass(frozen=True, slots=True)
class _CountOverride:
    identifier: str
    count: int
    reason: str
    confirmed: bool


@dataclass(frozen=True, slots=True)
class SolutionPlan:
    schema_version: int
    recipe: SolutionRecipe
    context: PlanningContext
    status: str
    planning_volume_nm3: float
    volume_source: str
    base_solvent_fraction: float
    components: tuple[ComponentPlan, ...]
    buffer_distributions: tuple[BufferDistribution, ...]
    existing_deductions: tuple[tuple[str, int], ...]
    preserved_existing: tuple[tuple[str, str, int, str], ...]
    added_counterions: tuple[tuple[str, int], ...]
    total_charge_e: float
    ionic_strength_M: float
    warnings: tuple[str, ...]
    risks: tuple[str, ...]
    errors: tuple[str, ...]
    overrideable_ids: tuple[str, ...]
    overrides: tuple[_CountOverride, ...] = ()

    def by_id(self, identifier: str) -> ComponentPlan:
        for component in self.components:
            if component.identifier == identifier:
                return component
        raise KeyError(identifier)

    def buffer_fraction(self, system: str, form_identifier: str) -> float:
        for distribution in self.buffer_distributions:
            if distribution.system == system and distribution.form_identifier == form_identifier:
                return distribution.fraction
        raise KeyError((system, form_identifier))

    @property
    def deductions(self) -> dict[str, int]:
        return dict(self.existing_deductions)

    @property
    def preserved_structural(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for species_id, role, count, _source in self.preserved_existing:
            if role in {"structural", "catalytic", "unknown"}:
                result[species_id] = result.get(species_id, 0) + count
        return result


def _validate_context(context: PlanningContext) -> tuple[float, str, tuple[str, ...]]:
    if not math.isfinite(float(context.box_volume_nm3)) or context.box_volume_nm3 <= 0:
        raise ConfigurationError("PlanningContext.box_volume_nm3 must be finite and positive")
    if not math.isfinite(float(context.temperature_K)) or context.temperature_K <= 0:
        raise ConfigurationError("PlanningContext.temperature_K must be finite and positive")
    if context.stage not in _STAGES:
        raise ConfigurationError(f"PlanningContext.stage must be one of {sorted(_STAGES)}")
    if not math.isfinite(float(context.existing_net_charge_e)):
        raise ConfigurationError("PlanningContext.existing_net_charge_e must be finite")
    if context.base_solvent_count is not None:
        if isinstance(context.base_solvent_count, bool) or context.base_solvent_count < 0:
            raise ConfigurationError("PlanningContext.base_solvent_count must be a non-negative integer")
    for index, existing in enumerate(context.existing_species):
        if not existing.species_id or not existing.source:
            raise ConfigurationError(f"PlanningContext.existing_species[{index}] requires species_id and source")
        if existing.role not in _ROLES:
            raise ConfigurationError(f"PlanningContext.existing_species[{index}].role is unsupported")
        if isinstance(existing.count, bool) or not isinstance(existing.count, int) or existing.count < 0:
            raise ConfigurationError(f"PlanningContext.existing_species[{index}].count must be a non-negative integer")

    risks: list[str] = []
    if context.effective_solvent_volume_nm3 is not None:
        effective = float(context.effective_solvent_volume_nm3)
        if not math.isfinite(effective) or effective <= 0 or effective > context.box_volume_nm3:
            raise ConfigurationError(
                "PlanningContext.effective_solvent_volume_nm3 must be positive and no greater than box_volume_nm3"
            )
        volume, source = effective, "effective_solvent_volume_nm3"
    else:
        if context.stage == "post_npt":
            raise ConfigurationError("post_npt planning requires an actual effective_solvent_volume_nm3")
        volume, source = float(context.box_volume_nm3), "box_volume_nm3"
        risks.append("Geometric box volume is used without solute exclusion volume correction.")
    return volume, source, tuple(risks)


# Delegates to the single shared authority in solution_schema so the legacy
# routes and this planner cannot round differently.
_round_half_up = round_half_up


def _largest_remainder(values: Mapping[str, float], target_total: int | None = None) -> dict[str, int]:
    if any(not math.isfinite(value) or value < 0 for value in values.values()):
        raise ConfigurationError("Largest-remainder inputs must be finite and non-negative")
    floors = {key: math.floor(value) for key, value in values.items()}
    if target_total is None:
        target_total = _round_half_up(sum(values.values()))
    remaining = target_total - sum(floors.values())
    if remaining < 0 or remaining > len(values):
        raise ConfigurationError("Largest-remainder target is inconsistent with raw counts")
    order = sorted(values, key=lambda key: (-(values[key] - floors[key]), key))
    for key in order[:remaining]:
        floors[key] += 1
    return floors


def _target_count(target: CompositionTarget, volume_nm3: float) -> tuple[float, CalculationEvidence]:
    if target.unit == "M":
        concentration = target.value
    elif target.unit == "mM":
        concentration = target.value / 1000.0
    elif target.unit == "count":
        return target.value, CalculationEvidence(
            "specified_count", "Nraw = requested_count", (("requested_count", target.value),), target.value,
        )
    else:
        raise ConfigurationError(f"Target unit {target.unit!r} is not an additive unit")
    raw = concentration * volume_nm3 * MOLECULES_PER_MOLAR_NM3
    return raw, CalculationEvidence(
        "molarity_count",
        "Nraw = C_M * V_nm3 * 0.602214076",
        (("C_M", concentration), ("V_nm3", volume_nm3), ("factor", MOLECULES_PER_MOLAR_NM3)),
        raw,
    )


def _severity(statuses: list[str], errors: list[str]) -> str:
    if errors:
        return "blocked"
    return max(statuses or ["ready"], key=lambda value: _STATUS_RANK[value])


def _resolve_count(
    identifier: str,
    recommended: int,
    overrides: Mapping[str, _CountOverride],
) -> tuple[int, int | None, str | None]:
    override = overrides.get(identifier)
    if override is None:
        return recommended, None, None
    return override.count, override.count, override.reason


def _concentration(count: int | None, volume_nm3: float) -> float | None:
    if count is None:
        return None
    return count / (volume_nm3 * MOLECULES_PER_MOLAR_NM3)


def _solvent_raw_counts(
    recipe: SolutionRecipe,
    volume_nm3: float,
) -> tuple[float, dict[str, float | None], list[CalculationEvidence], list[str], list[str]]:
    base = species_record(recipe.solvents.base_species)
    evidence: list[CalculationEvidence] = []
    warnings: list[str] = []
    unresolved: list[str] = []
    values: dict[str, float | None] = {"base_solvent": None}
    records = {item.identifier: species_record(item.species) for item in recipe.solvents.cosolvents}
    basis = recipe.solvents.composition_basis
    fractions = {
        item.identifier: item.target.value / 100.0 if basis.startswith("percent_") else item.target.value
        for item in recipe.solvents.cosolvents
    }
    base_fraction = 1.0 - sum(fractions.values())
    if base_fraction <= 0:
        raise ConfigurationError("Mixed-solvent composition leaves no positive base-solvent fraction")
    all_records = {"base_solvent": base, **records}
    missing = [key for key, record in all_records.items() if record is None or record.molar_mass_g_mol is None]
    if basis in {"percent_vv", "percent_ww", "percent_wv"}:
        missing.extend(
            key for key, record in all_records.items()
            if record is not None and record.density_g_ml is None
        )
    if missing and basis in {"percent_ww", "mole_fraction"}:
        for key in sorted(set(missing)):
            unresolved.append(f"{key}: missing catalog molecular mass or density required for {basis}")
        return base_fraction, values, evidence, warnings, unresolved

    volume_ml = volume_nm3 * 1.0e-21
    if basis == "percent_vv":
        component_fractions = {"base_solvent": base_fraction, **fractions}
        for key, fraction in component_fractions.items():
            record = all_records[key]
            if record is None or record.density_g_ml is None or record.molar_mass_g_mol is None:
                unresolved.append(f"{key}: missing catalog molecular mass or density required for {basis}")
                continue
            raw = AVOGADRO * (fraction * volume_ml * record.density_g_ml / record.molar_mass_g_mol)
            values[key] = raw
            evidence.append(CalculationEvidence(
                f"{key}_percent_vv",
                "Nraw = N_A * fraction * V_mL * density_g_mL / molar_mass_g_mol",
                (("fraction", fraction), ("V_mL", volume_ml), ("density_g_mL", record.density_g_ml), ("molar_mass_g_mol", record.molar_mass_g_mol)),
                raw,
            ))
    elif basis == "percent_ww":
        weights = {"base_solvent": base_fraction, **fractions}
        specific_volume = sum(weights[key] / all_records[key].density_g_ml for key in weights)  # type: ignore[union-attr]
        total_mass = volume_ml / specific_volume
        for key, weight in weights.items():
            record = all_records[key]
            assert record is not None and record.molar_mass_g_mol is not None
            raw = AVOGADRO * total_mass * weight / record.molar_mass_g_mol
            values[key] = raw
            evidence.append(CalculationEvidence(
                f"{key}_percent_ww",
                "Nraw = N_A * total_mass_g * mass_fraction / molar_mass_g_mol",
                (("mass_fraction", weight), ("total_mass_g", total_mass), ("molar_mass_g_mol", record.molar_mass_g_mol)),
                raw,
            ))
    elif basis == "percent_wv":
        occupied_ml = 0.0
        unresolved_volume = False
        for item in recipe.solvents.cosolvents:
            record = records[item.identifier]
            if record is None or record.density_g_ml is None or record.molar_mass_g_mol is None:
                unresolved.append(f"{item.identifier}: missing catalog molecular mass or density required for {basis}")
                unresolved_volume = True
                continue
            mass_g = item.target.value / 100.0 * volume_ml
            occupied_ml += mass_g / record.density_g_ml
            raw = AVOGADRO * mass_g / record.molar_mass_g_mol
            values[item.identifier] = raw
            evidence.append(CalculationEvidence(
                f"{item.identifier}_percent_wv",
                "Nraw = N_A * (g_per_100mL / 100) * V_mL / molar_mass_g_mol",
                (("g_per_100mL", item.target.value), ("V_mL", volume_ml), ("molar_mass_g_mol", record.molar_mass_g_mol)),
                raw,
            ))
        if occupied_ml >= volume_ml:
            raise ConfigurationError("percent_wv cosolvents occupy all available ideal-mixture volume")
        if base is None or base.density_g_ml is None or base.molar_mass_g_mol is None or unresolved_volume:
            unresolved.append(f"base_solvent: missing complete component volumes required for {basis}")
        else:
            base_mass = (volume_ml - occupied_ml) * base.density_g_ml
            values["base_solvent"] = AVOGADRO * base_mass / base.molar_mass_g_mol
            base_fraction = (volume_ml - occupied_ml) / volume_ml
    elif basis == "mole_fraction":
        mole_fractions = {"base_solvent": base_fraction, **fractions}
        average_molar_volume = 0.0
        for key, fraction in mole_fractions.items():
            record = all_records[key]
            assert record is not None and record.molar_mass_g_mol is not None and record.density_g_ml is not None
            average_molar_volume += fraction * record.molar_mass_g_mol / record.density_g_ml
        total_moles = volume_ml / average_molar_volume
        for key, fraction in mole_fractions.items():
            raw = AVOGADRO * fraction * total_moles
            values[key] = raw
            evidence.append(CalculationEvidence(
                f"{key}_mole_fraction",
                "Nraw = N_A * mole_fraction * V_mL / average_molar_volume_mL_mol",
                (("mole_fraction", fraction), ("V_mL", volume_ml), ("average_molar_volume_mL_mol", average_molar_volume)),
                raw,
            ))
    else:
        raise ConfigurationError(f"Unsupported solvent composition basis: {basis}")
    warnings.append("Initial solvent counts assume pure-component densities and ideal volume additivity.")
    return base_fraction, values, evidence, warnings, unresolved


def _achieved_compositions(
    recipe: SolutionRecipe,
    counts: Mapping[str, int | None],
) -> dict[str, float | None]:
    records = {"base_solvent": species_record(recipe.solvents.base_species)}
    records.update({item.identifier: species_record(item.species) for item in recipe.solvents.cosolvents})
    if any(counts.get(key) is None or records.get(key) is None for key in records):
        return {key: None for key in records}
    basis = recipe.solvents.composition_basis
    moles = {key: counts[key] / AVOGADRO for key in records}  # type: ignore[operator]
    masses = {
        key: moles[key] * records[key].molar_mass_g_mol  # type: ignore[union-attr,operator]
        for key in records
    }
    volumes = {
        key: masses[key] / records[key].density_g_ml  # type: ignore[union-attr,operator]
        for key in records
    }
    if basis == "percent_vv":
        denominator = sum(volumes.values())
        return {key: 100.0 * volumes[key] / denominator for key in records}
    if basis == "percent_ww":
        denominator = sum(masses.values())
        return {key: 100.0 * masses[key] / denominator for key in records}
    if basis == "percent_wv":
        denominator = sum(volumes.values())
        return {key: 100.0 * masses[key] / denominator for key in records}
    denominator = sum(moles.values())
    return {key: moles[key] / denominator for key in records}


def _buffer_fractions(record: BufferRecord, target_ph: float) -> tuple[float, ...]:
    logs = [sum(target_ph - pka for pka in record.pka_values[:index]) for index in range(len(record.pka_values) + 1)]
    shift = max(logs)
    weights = [10.0 ** (value - shift) for value in logs]
    total = sum(weights)
    return tuple(value / total for value in weights)


def _plan_solution_recipe(
    recipe: SolutionRecipe,
    context: PlanningContext,
    overrides: Mapping[str, _CountOverride],
) -> SolutionPlan:
    volume, volume_source, initial_risks = _validate_context(context)
    components: list[ComponentPlan] = []
    distributions: list[BufferDistribution] = []
    statuses: list[str] = []
    warnings: list[str] = list(recipe.warnings)
    risks: list[str] = list(initial_risks)
    errors: list[str] = []
    overrideable: list[str] = []

    base_fraction, raw_solvents, solvent_evidence, solvent_warnings, unresolved = _solvent_raw_counts(recipe, volume)
    warnings.extend(solvent_warnings)
    solvent_known = {key: value for key, value in raw_solvents.items() if value is not None}
    rounded_solvents = _largest_remainder(solvent_known) if solvent_known else {}
    solvent_ids = {"base_solvent": recipe.solvents.base_species}
    solvent_ids.update({item.identifier: item.species for item in recipe.solvents.cosolvents})
    request_by_id = {item.identifier: item for item in recipe.solvents.cosolvents}
    final_solvent_counts: dict[str, int | None] = {}
    for identifier, species_id in solvent_ids.items():
        record = species_record(species_id)
        raw = raw_solvents.get(identifier)
        recommended = rounded_solvents.get(identifier) if raw is not None else None
        user_count: int | None = None
        reason: str | None = None
        final = recommended
        parameter_status = "missing" if record is None else record.parameter_status
        provenance = "catalog" if identifier == "base_solvent" else request_by_id[identifier].provenance
        component_warnings: list[str] = []
        status = "ready"
        if identifier != "base_solvent":
            request = request_by_id[identifier]
            parameter_status = request.parameter_status
            overrideable.append(identifier)
            if recommended is not None:
                final, user_count, reason = _resolve_count(identifier, recommended, overrides)
            if parameter_status != "reviewed":
                status = "needs_review"
                component_warnings.append(
                    "Chemical count is available, but a reviewed or successfully validated topology is still required before insertion."
                )
        elif context.base_solvent_count is not None:
            final = context.base_solvent_count
            component_warnings.append("Measured/provided base solvent count replaced the geometric estimate.")
        if raw is None or record is None or record.molar_mass_g_mol is None:
            status = "needs_review"
            recommended = final = None
            component_warnings.extend(message for message in unresolved if message.startswith(identifier + ":"))
        statuses.append(status)
        final_solvent_counts[identifier] = final
        components.append(ComponentPlan(
            identifier, species_id, "base-solvent" if identifier == "base_solvent" else "cosolvent", None,
            None if identifier == "base_solvent" else request_by_id[identifier].target,
            raw, recommended, user_count, reason, final, _concentration(final, volume), None,
            None if record is None else record.charge_e, parameter_status, provenance, status,
            tuple(item for item in solvent_evidence if item.label.startswith(identifier + "_")), tuple(component_warnings),
        ))
    achieved = _achieved_compositions(recipe, final_solvent_counts)
    components = [
        replace(component, achieved_composition=achieved.get(component.identifier))
        if component.category in {"base-solvent", "cosolvent"} else component
        for component in components
    ]

    # Buffer totals and individual protonation forms.
    for request in recipe.buffers:
        overrideable.append(request.identifier)
        record = buffer_record(request.system)
        raw_total, total_evidence = _target_count(request.total, volume)
        recommended_total = _round_half_up(raw_total)
        final_total, user_count, reason = _resolve_count(request.identifier, recommended_total, overrides)
        buffer_status = "ready"
        buffer_warnings: list[str] = []
        if request.record_only:
            final_total = 0
            buffer_warnings.append("Legacy buffer is record-only and will not add molecules.")
        if record is None:
            buffer_status = "needs_review"
            buffer_warnings.append("Unknown buffer system; pKa, ordered forms, charges and sources are required.")
        if request.target_ph is None and context.target_ph is None:
            buffer_status = "needs_review"
            buffer_warnings.append("Target pH is required for automatic buffer-form allocation.")
        if not request.confirmed and not request.record_only:
            buffer_status = "needs_review"
            buffer_warnings.append("Buffer protonation forms require explicit user confirmation.")
        components.append(ComponentPlan(
            request.identifier, request.system, "buffer", None, request.total, raw_total, recommended_total,
            user_count, reason, final_total, _concentration(final_total, volume), None, 0, "missing",
            request.provenance, buffer_status, (total_evidence,), tuple(buffer_warnings),
        ))
        statuses.append(buffer_status)
        if record is None:
            continue
        target_ph = request.target_ph if request.target_ph is not None else context.target_ph
        if target_ph is None:
            fractions = tuple(0.0 for _ in record.form_identifiers)
            form_counts = {form: None for form in record.form_identifiers}
        elif request.ratio_mode == "manual":
            manual = dict(request.manual_form_counts)
            unknown = sorted(set(manual) - set(record.form_identifiers))
            if unknown:
                errors.append(f"Buffer {request.identifier} manual_form_counts contains unknown forms: {unknown}")
            manual_total = sum(manual.get(form, 0) for form in record.form_identifiers)
            fractions = tuple(
                (manual.get(form, 0) / manual_total if manual_total else 0.0)
                for form in record.form_identifiers
            )
            form_counts = {form: manual.get(form, 0) for form in record.form_identifiers}
            if manual_total != final_total:
                warnings.append(
                    f"Buffer {request.identifier} manual form total {manual_total} differs from planned total {final_total}; manual counts are used."
                )
                final_total = manual_total
                for component_index in range(len(components) - 1, -1, -1):
                    if components[component_index].identifier == request.identifier:
                        components[component_index] = replace(
                            components[component_index],
                            final_count=final_total,
                            achieved_concentration_M=_concentration(final_total, volume),
                        )
                        break
        else:
            fractions = _buffer_fractions(record, target_ph)
            raw_forms = {form: fraction * final_total for form, fraction in zip(record.form_identifiers, fractions)}
            form_counts = _largest_remainder(raw_forms, final_total)
        if abs(context.temperature_K - record.pka_reference_temperature_K) > 5.0:
            risks.append(
                f"Buffer {request.identifier} pKa reference temperature differs from planning temperature by more than 5 K."
            )
        for form, fraction in zip(record.form_identifiers, fractions):
            species = species_record(form)
            count = form_counts.get(form)
            raw_form = None if count is None else fraction * final_total
            form_status = buffer_status
            form_warnings: list[str] = []
            if species is None or species.charge_e is None:
                form_status = "needs_review"
                form_warnings.append("Buffer form is missing a reviewed catalog charge.")
            elif count and species.parameter_status != "reviewed":
                form_status = "needs_review"
                form_warnings.append("Buffer form topology is not reviewed for insertion.")
            statuses.append(form_status)
            components.append(ComponentPlan(
                f"{request.identifier}:{form}", form, "buffer-form", request.identifier, None,
                raw_form, count, None, None, count, _concentration(count, volume), fraction,
                None if species is None else species.charge_e,
                "missing" if species is None else species.parameter_status,
                record.source, form_status, (), tuple(form_warnings),
            ))
            distributions.append(BufferDistribution(
                request.identifier, request.system, form, fraction, raw_form, count,
                None if species is None else species.charge_e, record.source,
            ))

    # Salt formula units or direct-ion targets are converted into aggregated ion goals.
    salt_raw: dict[str, float] = {}
    salt_evidence: dict[str, CalculationEvidence] = {}
    if recipe.ions.mode == "salts":
        for request in recipe.salts:
            if request.target is None:
                continue
            raw, evidence = _target_count(request.target, volume)
            salt_raw[request.identifier] = raw
            salt_evidence[request.identifier] = evidence
    elif recipe.ions.mode == "ionic_strength":
        ratios = dict(recipe.ions.mixture_ratios)
        total_ratio = sum(ratios.values())
        normalized = {key: value / total_ratio for key, value in ratios.items()}
        denominator = 0.0
        for request in recipe.salts:
            record = salt_record(request.salt)
            if record is None:
                continue
            ion_factor = 0.0
            for species_id, coefficient in record.stoichiometry:
                species = species_record(species_id)
                if species is None or species.charge_e is None:
                    ion_factor = 0.0
                    break
                ion_factor += coefficient * species.charge_e ** 2
            denominator += 0.5 * normalized.get(request.identifier, 0.0) * ion_factor
        if denominator <= 0:
            errors.append("Target ionic strength cannot be solved from the selected salt ratios and charges.")
        else:
            scale_M = float(recipe.ions.target_ionic_strength_M) / denominator
            for request in recipe.salts:
                concentration = scale_M * normalized.get(request.identifier, 0.0)
                raw = concentration * volume * MOLECULES_PER_MOLAR_NM3
                salt_raw[request.identifier] = raw
                salt_evidence[request.identifier] = CalculationEvidence(
                    "ionic_strength_salt_units",
                    "Nraw = normalized_ratio * ionic_strength_scale_M * V_nm3 * 0.602214076",
                    (("normalized_ratio", normalized.get(request.identifier, 0.0)), ("scale_M", scale_M), ("V_nm3", volume)),
                    raw,
                )
    if recipe.ions.mode == "ionic_strength":
        # Ratio-constrained salts share one jointly allocated formula-unit total.
        rounded_salts = _largest_remainder(salt_raw) if salt_raw else {}
    else:
        # Independent concentration targets are rounded independently; pooling
        # their remainders would silently change one user's requested salt.
        rounded_salts = {key: _round_half_up(value) for key, value in salt_raw.items()}
    desired_ions: dict[str, int] = {}
    for request in recipe.salts:
        overrideable.append(request.identifier)
        record = salt_record(request.salt)
        raw = salt_raw.get(request.identifier)
        recommended = rounded_salts.get(request.identifier) if raw is not None else None
        status = "ready"
        item_warnings: list[str] = []
        final = recommended
        user_count = None
        reason = None
        if record is None:
            status = "needs_review"
            recommended = final = None
            item_warnings.append("Unknown salt; integer ion stoichiometry and charge-balanced catalog record are required.")
        elif recommended is not None:
            final, user_count, reason = _resolve_count(request.identifier, recommended, overrides)
            for species_id, coefficient in record.stoichiometry:
                desired_ions[species_id] = desired_ions.get(species_id, 0) + final * coefficient
        statuses.append(status)
        components.append(ComponentPlan(
            request.identifier, request.salt, "salt", None, request.target, raw, recommended,
            user_count, reason, final, _concentration(final, volume), None, 0, "missing",
            request.provenance, status,
            () if request.identifier not in salt_evidence else (salt_evidence[request.identifier],), tuple(item_warnings),
        ))

    direct_raw: dict[str, tuple[float, CalculationEvidence]] = {}
    if recipe.ions.mode == "direct":
        for request in recipe.ions.direct:
            direct_raw[request.identifier] = _target_count(request.target, volume)
            overrideable.append(request.identifier)
            raw, evidence = direct_raw[request.identifier]
            recommended = _round_half_up(raw)
            final, user_count, reason = _resolve_count(request.identifier, recommended, overrides)
            species = species_record(request.species)
            status = "ready"
            item_warnings: list[str] = []
            if species is None or species.charge_e is None:
                status = "needs_review"
                item_warnings.append("Direct ion lacks a reviewed catalog charge and molecular mass.")
            else:
                desired_ions[request.species] = desired_ions.get(request.species, 0) + final
            statuses.append(status)
            components.append(ComponentPlan(
                request.identifier, request.species, "direct-ion-request", None, request.target,
                raw, recommended, user_count, reason, final, _concentration(final, volume), None,
                None if species is None else species.charge_e,
                "missing" if species is None else species.parameter_status,
                request.provenance, status, (evidence,), tuple(item_warnings),
            ))

    existing_bulk: dict[str, int] = {}
    preserved: list[tuple[str, str, int, str]] = []
    for existing in context.existing_species:
        if existing.role == "bulk":
            existing_bulk[existing.species_id] = existing_bulk.get(existing.species_id, 0) + existing.count
        else:
            preserved.append((existing.species_id, existing.role, existing.count, existing.source))
    deductions: dict[str, int] = {}
    actual_ion_counts: dict[str, int] = {}
    for species_id, desired_count in sorted(desired_ions.items()):
        deduction = min(desired_count, existing_bulk.get(species_id, 0))
        deductions[species_id] = deduction
        add_count = desired_count - deduction
        actual_ion_counts[species_id] = add_count
        species = species_record(species_id)
        status = "ready"
        item_warnings: list[str] = []
        if existing_bulk.get(species_id, 0) > desired_count:
            item_warnings.append("Existing bulk count already exceeds the requested target; no matching ions are removed.")
        if species is None or species.charge_e is None:
            status = "needs_review"
            item_warnings.append("Ion charge is missing; count is not guessed.")
        elif add_count and species.parameter_status != "reviewed":
            status = "needs_review"
            item_warnings.append("Ion count is planned, but force-field parameter compatibility remains a build-time gate.")
        statuses.append(status)
        achieved_total = existing_bulk.get(species_id, 0) + add_count
        components.append(ComponentPlan(
            f"ion:{species_id}", species_id, "ion", None, None, float(desired_count), desired_count,
            None, None, add_count, _concentration(achieved_total, volume), None,
            None if species is None else species.charge_e,
            "missing" if species is None else species.parameter_status,
            "aggregated_salt_or_direct_ion", status, (), tuple(item_warnings),
        ))

    # Charge starts from the complete existing system. Existing-species records
    # are used for concentration/deduction only and are deliberately not added again.
    total_charge = float(context.existing_net_charge_e)
    mobile_counts: dict[str, int] = dict(existing_bulk)
    for component in components:
        if component.final_count is None or component.charge_e is None:
            continue
        if component.category in {"cosolvent", "buffer-form", "ion"}:
            total_charge += component.final_count * component.charge_e
        if component.category in {"buffer-form", "ion"}:
            mobile_counts[component.species] = mobile_counts.get(component.species, 0) + component.final_count

    added_counterions: list[tuple[str, int]] = []
    if abs(total_charge - round(total_charge)) > 1.0e-6:
        errors.append(f"System charge {total_charge} e is not integral; automatic integer counterions cannot solve it.")
    elif round(total_charge) != 0:
        integer_charge = int(round(total_charge))
        if not recipe.ions.neutralize:
            errors.append(f"Planned system is not neutral ({integer_charge:+d} e) and neutralization is disabled.")
        elif recipe.ions.neutralization_strategy == "adjust_target_ions":
            statuses.append("needs_review")
            warnings.append("adjust_target_ions is review-only in the foundation planner; target salt ratios were not changed.")
        else:
            counterion_id = (
                recipe.ions.preferred_negative_counterion if integer_charge > 0
                else recipe.ions.preferred_positive_counterion
            )
            counterion = species_record(counterion_id)
            if counterion is None or counterion.charge_e in {None, 0}:
                errors.append(f"Preferred counterion {counterion_id!r} has no reviewed non-zero charge.")
            elif integer_charge * counterion.charge_e >= 0:
                errors.append(f"Preferred counterion {counterion_id!r} has the wrong charge sign.")
            elif abs(integer_charge) % abs(counterion.charge_e) != 0:
                errors.append(f"Preferred counterion {counterion_id!r} cannot neutralize {integer_charge:+d} e with an integer count.")
            else:
                count = abs(integer_charge) // abs(counterion.charge_e)
                total_charge += count * counterion.charge_e
                mobile_counts[counterion_id] = mobile_counts.get(counterion_id, 0) + count
                added_counterions.append((counterion_id, count))
                status = "ready" if counterion.parameter_status == "reviewed" else "needs_review"
                statuses.append(status)
                components.append(ComponentPlan(
                    f"neutralization:{counterion_id}", counterion_id, "neutralization", None, None,
                    float(count), count, None, None, count, _concentration(count, volume), None,
                    counterion.charge_e, counterion.parameter_status, "automatic_neutralization", status, (),
                    ("Counterion parameters remain a force-field compatibility gate.",) if status == "needs_review" else (),
                ))

    ionic_strength = 0.0
    for species_id, count in mobile_counts.items():
        species = species_record(species_id)
        if species is None or species.charge_e is None:
            warnings.append(f"Ionic strength excludes {species_id!r} because its charge is unknown.")
            continue
        concentration = _concentration(count, volume) or 0.0
        ionic_strength += 0.5 * concentration * species.charge_e ** 2

    if context.stage != "post_npt":
        risks.append("Recalculate counts and achieved composition from the average post-NPT box volume.")
    plan_status = _severity(statuses, errors)
    return SolutionPlan(
        schema_version=1,
        recipe=recipe,
        context=context,
        status=plan_status,
        planning_volume_nm3=volume,
        volume_source=volume_source,
        base_solvent_fraction=base_fraction,
        components=tuple(components),
        buffer_distributions=tuple(distributions),
        existing_deductions=tuple(sorted(deductions.items())),
        preserved_existing=tuple(preserved),
        added_counterions=tuple(added_counterions),
        total_charge_e=total_charge,
        ionic_strength_M=ionic_strength,
        warnings=tuple(dict.fromkeys(warnings)),
        risks=tuple(dict.fromkeys(risks)),
        errors=tuple(errors),
        overrideable_ids=tuple(dict.fromkeys(overrideable)),
        overrides=tuple(overrides[key] for key in sorted(overrides)),
    )


def plan_solution_recipe(recipe: SolutionRecipe, context: PlanningContext) -> SolutionPlan:
    """Produce a deterministic, side-effect-free solution plan."""

    return _plan_solution_recipe(recipe, context, {})


def _parse_overrides(overrides: Mapping[str, Mapping[str, Any]]) -> dict[str, _CountOverride]:
    parsed: dict[str, _CountOverride] = {}
    for identifier, raw in overrides.items():
        if not isinstance(raw, Mapping):
            raise ConfigurationError(f"Override {identifier!r} must be a mapping")
        if raw.get("confirmed") is not True:
            raise ConfigurationError(f"Override {identifier!r} must set confirmed: true")
        reason = str(raw.get("reason") or "").strip()
        if not reason:
            raise ConfigurationError(f"Override {identifier!r} requires a non-empty reason")
        count = raw.get("count")
        if isinstance(count, bool):
            raise ConfigurationError(f"Override {identifier!r} count must be a non-negative integer")
        try:
            numeric = float(count)
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(f"Override {identifier!r} count must be a non-negative integer") from exc
        if not math.isfinite(numeric) or numeric < 0 or not numeric.is_integer():
            raise ConfigurationError(f"Override {identifier!r} count must be a non-negative integer")
        parsed[str(identifier)] = _CountOverride(str(identifier), int(numeric), reason, True)
    return parsed


def apply_solution_overrides(
    plan: SolutionPlan,
    overrides: Mapping[str, Mapping[str, Any]],
) -> SolutionPlan:
    """Re-plan from source inputs after applying confirmed count overrides."""

    parsed = {item.identifier: item for item in plan.overrides}
    parsed.update(_parse_overrides(overrides))
    unknown = sorted(set(parsed) - set(plan.overrideable_ids))
    if unknown:
        raise ConfigurationError(f"Override references unknown component ids: {unknown}")
    return _plan_solution_recipe(plan.recipe, plan.context, parsed)


def require_finalized_solution_plan(plan: SolutionPlan) -> None:
    """Block build/finalization while review or mathematical issues remain."""

    if plan.status != "ready":
        details = "; ".join((*plan.errors, *plan.warnings)) or plan.status
        raise ConfigurationError(f"Solution plan is not finalizable ({plan.status}): {details}")


__all__ = [
    "AVOGADRO",
    "BufferDistribution",
    "CalculationEvidence",
    "ComponentPlan",
    "ExistingSpecies",
    "MOLECULES_PER_MOLAR_NM3",
    "PlanningContext",
    "SolutionPlan",
    "SpeciesPlan",
    "apply_solution_overrides",
    "plan_solution_recipe",
    "require_finalized_solution_plan",
]
