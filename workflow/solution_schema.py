"""Immutable multi-component solution recipe schema and shared composition math.

The count math below is the single authority for turning a requested
concentration into an integer molecule/formula-unit count. Both the legacy
routes (`cosolvent.py`, `molecular_ions.py`) and the planner must use it, so a
given target and volume can never round two different ways.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Sequence

from .errors import ConfigurationError

#: Avogadro's number expressed as molecules per molar per nm^3.
AVOGADRO_PER_MOLAR_NM3 = 0.602214076

#: The only rounding policy for molecule/formula-unit counts. Python's built-in
#: ``round()`` uses banker's rounding, where ``round(0.5) == 0`` and
#: ``round(2.5) == 2``; that is not what a chemistry target expects.
ROUND_HALF_UP = "ROUND_HALF_UP"


def round_half_up(value: float) -> int:
    """Round to the nearest integer, ties away from zero, per ROUND_HALF_UP."""
    number = float(value)
    if not math.isfinite(number):
        raise ConfigurationError("Molecule count must be a finite number")
    return int(math.floor(number + 0.5)) if number >= 0 else -int(math.floor(-number + 0.5))


def concentration_to_formula_units(
    concentration_mM: float, volume_nm3: float,
) -> tuple[float, int]:
    """Convert a molar concentration and a cell volume into formula units.

    Returns ``(raw, rounded)``. The raw value is kept so provenance can record
    what was actually requested next to what was planned.
    """
    concentration = float(concentration_mM)
    volume = float(volume_nm3)
    if not math.isfinite(concentration) or concentration < 0:
        raise ConfigurationError("Concentration must be finite and non-negative")
    if not math.isfinite(volume) or volume <= 0:
        raise ConfigurationError("Concentration basis volume must be finite and positive")
    raw = (concentration / 1000.0) * volume * AVOGADRO_PER_MOLAR_NM3
    return raw, round_half_up(raw)


TargetUnit = Literal[
    "M", "mM", "percent_vv", "percent_ww", "percent_wv", "mole_fraction", "count",
]
IonMode = Literal["salts", "direct", "ionic_strength"]

_UNIT_ALIASES = {
    "% v/v": "percent_vv",
    "% w/w": "percent_ww",
    "% w/v": "percent_wv",
    "mol%": "mole_fraction",
}
_UNITS = {"M", "mM", "percent_vv", "percent_ww", "percent_wv", "mole_fraction", "count"}
_COMPOSITION_UNITS = {"percent_vv", "percent_ww", "percent_wv", "mole_fraction"}
_ADDITIVE_UNITS = {"M", "mM", "count"}
_PARAMETER_STATUSES = {"missing", "imported", "generated", "reviewed"}


@dataclass(frozen=True, slots=True)
class CompositionTarget:
    value: float
    unit: TargetUnit


@dataclass(frozen=True, slots=True)
class CosolventRequest:
    identifier: str
    species: str
    target: CompositionTarget
    parameter_status: str = "missing"
    topology_reference: str | None = None
    replaces_legacy: bool = False
    provenance: str = "explicit"


@dataclass(frozen=True, slots=True)
class BufferRequest:
    identifier: str
    system: str
    total: CompositionTarget
    target_ph: float | None
    ratio_mode: str
    confirmed: bool
    manual_form_counts: tuple[tuple[str, int], ...] = ()
    record_only: bool = False
    replaces_legacy: bool = False
    provenance: str = "explicit"


@dataclass(frozen=True, slots=True)
class SaltRequest:
    identifier: str
    salt: str
    target: CompositionTarget | None
    replaces_legacy: bool = False
    provenance: str = "explicit"


@dataclass(frozen=True, slots=True)
class DirectIonRequest:
    identifier: str
    species: str
    target: CompositionTarget
    replaces_legacy: bool = False
    provenance: str = "explicit"


@dataclass(frozen=True, slots=True)
class SolventRecipe:
    base_species: str
    model: str
    composition_basis: str
    cosolvents: tuple[CosolventRequest, ...] = ()


@dataclass(frozen=True, slots=True)
class IonRecipe:
    mode: IonMode
    direct: tuple[DirectIonRequest, ...]
    target_ionic_strength_M: float | None
    mixture_ratios: tuple[tuple[str, float], ...]
    neutralize: bool
    neutralization_strategy: str
    preferred_positive_counterion: str
    preferred_negative_counterion: str


@dataclass(frozen=True, slots=True)
class SolutionRecipe:
    schema_version: int
    solvents: SolventRecipe
    buffers: tuple[BufferRequest, ...]
    salts: tuple[SaltRequest, ...]
    ions: IonRecipe
    provenance: str
    warnings: tuple[str, ...] = ()


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ConfigurationError(f"{path} must be a mapping")
    return value


def _sequence(value: Any, path: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ConfigurationError(f"{path} must be a list")
    return value


def _finite_number(value: Any, path: str, *, non_negative: bool = False) -> float:
    if isinstance(value, bool):
        raise ConfigurationError(f"{path} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"{path} must be a finite number") from exc
    if not math.isfinite(number):
        raise ConfigurationError(f"{path} must be finite")
    if non_negative and number < 0:
        raise ConfigurationError(f"{path} must be non-negative")
    return number


def _identifier(value: Any, path: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ConfigurationError(f"{path} cannot be empty")
    return text


def _target(value: Any, path: str, *, allowed_units: set[str]) -> CompositionTarget:
    target = _mapping(value, path)
    raw_unit = str(target.get("unit") or "").strip()
    unit = _UNIT_ALIASES.get(raw_unit, raw_unit)
    if unit not in _UNITS or unit not in allowed_units:
        allowed = ", ".join(sorted(allowed_units))
        raise ConfigurationError(f"{path}.unit has unsupported unit {raw_unit!r}; allowed: {allowed}")
    number = _finite_number(target.get("value"), f"{path}.value", non_negative=True)
    if raw_unit == "mol%":
        number /= 100.0
    if unit == "count" and not number.is_integer():
        raise ConfigurationError(f"{path}.value must be an integer when unit is count")
    if unit.startswith("percent_") and number >= 100.0:
        raise ConfigurationError(f"{path}.value must be below 100 for percentage units")
    if unit == "mole_fraction" and number >= 1.0:
        raise ConfigurationError(f"{path}.value must be below 1 for mole_fraction")
    return CompositionTarget(number, unit)  # type: ignore[arg-type]


def _unique(items: Sequence[Any], path: str) -> None:
    seen: set[str] = set()
    for index, item in enumerate(items):
        identifier = item.identifier
        if identifier in seen:
            raise ConfigurationError(f"{path}[{index}].id is duplicate: {identifier!r}")
        seen.add(identifier)


def _schema_version(section: Mapping[str, Any], path: str) -> None:
    if section.get("schema_version") != 1:
        raise ConfigurationError(f"{path}.schema_version must be 1")


def _new_schema_present(environment: Mapping[str, Any]) -> bool:
    for name in ("solvents", "buffers", "salts"):
        section = environment.get(name)
        if isinstance(section, Mapping) and "schema_version" in section:
            return True
    ions = environment.get("ions")
    return isinstance(ions, Mapping) and "schema_version" in ions


def _legacy_fields_present(environment: Mapping[str, Any]) -> bool:
    if any(name in environment for name in ("solution", "salt", "buffer")):
        return True
    ions = environment.get("ions")
    return isinstance(ions, Mapping) and any(
        name in ions for name in ("NaCl_mM", "KCl_mM", "MgCl2_mM", "CaCl2_mM")
    )


def _declares_legacy_replacement(environment: Mapping[str, Any]) -> bool:
    if environment.get("replaces_legacy") is True:
        return True
    solvents = environment.get("solvents")
    if isinstance(solvents, Mapping):
        if any(isinstance(item, Mapping) and item.get("replaces_legacy") is True for item in solvents.get("cosolvents", ())):
            return True
    for section_name in ("buffers", "salts"):
        section = environment.get(section_name)
        if isinstance(section, Mapping):
            if any(isinstance(item, Mapping) and item.get("replaces_legacy") is True for item in section.get("items", ())):
                return True
    ions = environment.get("ions")
    return isinstance(ions, Mapping) and any(
        isinstance(item, Mapping) and item.get("replaces_legacy") is True
        for item in ions.get("direct", ())
    )


def _parse_new_recipe(config: Mapping[str, Any]) -> SolutionRecipe:
    environment = _mapping(config.get("environment", {}), "environment")
    if _legacy_fields_present(environment) and not _declares_legacy_replacement(environment):
        raise ConfigurationError(
            "New solution schema conflicts with legacy environment fields; add replaces_legacy: true to the replacing entry"
        )

    solvent_section = _mapping(environment.get("solvents"), "environment.solvents")
    buffer_section = _mapping(environment.get("buffers"), "environment.buffers")
    salt_section = _mapping(environment.get("salts"), "environment.salts")
    ion_section = _mapping(environment.get("ions"), "environment.ions")
    for path, section in (
        ("environment.solvents", solvent_section),
        ("environment.buffers", buffer_section),
        ("environment.salts", salt_section),
        ("environment.ions", ion_section),
    ):
        _schema_version(section, path)

    base = _mapping(solvent_section.get("base", {}), "environment.solvents.base")
    base_species = _identifier(base.get("species", "water"), "environment.solvents.base.species")
    model = _identifier(base.get("model", "tip3p"), "environment.solvents.base.model")
    composition_basis = str(solvent_section.get("composition_basis") or "percent_vv")
    if composition_basis not in _COMPOSITION_UNITS:
        raise ConfigurationError("environment.solvents.composition_basis has unsupported composition basis")

    cosolvents: list[CosolventRequest] = []
    for index, raw in enumerate(_sequence(solvent_section.get("cosolvents", ()), "environment.solvents.cosolvents")):
        item = _mapping(raw, f"environment.solvents.cosolvents[{index}]")
        target = _target(item.get("target"), f"environment.solvents.cosolvents[{index}].target", allowed_units=_COMPOSITION_UNITS)
        if target.unit != composition_basis:
            raise ConfigurationError(
                f"environment.solvents.cosolvents[{index}].target uses a different composition basis"
            )
        parameter_status = str(item.get("parameter_status") or "missing")
        if parameter_status not in _PARAMETER_STATUSES:
            raise ConfigurationError(
                f"environment.solvents.cosolvents[{index}].parameter_status must be missing, imported, generated or reviewed"
            )
        topology_reference = str(item.get("topology_reference") or "").strip() or None
        cosolvents.append(CosolventRequest(
            identifier=_identifier(item.get("id"), f"environment.solvents.cosolvents[{index}].id"),
            species=_identifier(item.get("species"), f"environment.solvents.cosolvents[{index}].species"),
            target=target,
            parameter_status=parameter_status,
            topology_reference=topology_reference,
            replaces_legacy=bool(item.get("replaces_legacy", False)),
            provenance=str(item.get("provenance") or "explicit"),
        ))
    _unique(cosolvents, "environment.solvents.cosolvents")
    composition_total = sum(item.target.value for item in cosolvents)
    limit = 1.0 if composition_basis == "mole_fraction" else 100.0
    if composition_total >= limit:
        raise ConfigurationError("environment.solvents.cosolvents total composition must be below the full mixture")

    buffers: list[BufferRequest] = []
    for index, raw in enumerate(_sequence(buffer_section.get("items", ()), "environment.buffers.items")):
        item = _mapping(raw, f"environment.buffers.items[{index}]")
        target_ph = item.get("target_ph", environment.get("ph"))
        target_ph_value = None if target_ph is None else _finite_number(target_ph, f"environment.buffers.items[{index}].target_ph")
        ratio_mode = str(item.get("ratio_mode") or "auto")
        if ratio_mode not in {"auto", "manual"}:
            raise ConfigurationError(f"environment.buffers.items[{index}].ratio_mode must be auto or manual")
        manual_raw = _mapping(item.get("manual_form_counts", {}), f"environment.buffers.items[{index}].manual_form_counts")
        manual: list[tuple[str, int]] = []
        for form, count in sorted(manual_raw.items(), key=lambda pair: str(pair[0])):
            number = _finite_number(count, f"environment.buffers.items[{index}].manual_form_counts.{form}", non_negative=True)
            if not number.is_integer():
                raise ConfigurationError(f"environment.buffers.items[{index}].manual_form_counts.{form} must be an integer")
            manual.append((_identifier(form, f"environment.buffers.items[{index}].manual_form_counts key"), int(number)))
        buffers.append(BufferRequest(
            identifier=_identifier(item.get("id"), f"environment.buffers.items[{index}].id"),
            system=_identifier(item.get("system"), f"environment.buffers.items[{index}].system"),
            total=_target(item.get("total"), f"environment.buffers.items[{index}].total", allowed_units=_ADDITIVE_UNITS),
            target_ph=target_ph_value,
            ratio_mode=ratio_mode,
            confirmed=bool(item.get("confirmed", False)),
            manual_form_counts=tuple(manual),
            record_only=bool(item.get("record_only", False)),
            replaces_legacy=bool(item.get("replaces_legacy", False)),
            provenance=str(item.get("provenance") or "explicit"),
        ))
    _unique(buffers, "environment.buffers.items")

    mode = str(ion_section.get("mode") or "salts")
    if mode not in {"salts", "direct", "ionic_strength"}:
        raise ConfigurationError("environment.ions.mode must be salts, direct or ionic_strength")

    salts: list[SaltRequest] = []
    for index, raw in enumerate(_sequence(salt_section.get("items", ()), "environment.salts.items")):
        item = _mapping(raw, f"environment.salts.items[{index}]")
        target = None
        if "target" in item and item.get("target") is not None:
            target = _target(item.get("target"), f"environment.salts.items[{index}].target", allowed_units=_ADDITIVE_UNITS)
        if mode == "salts" and target is None:
            raise ConfigurationError(f"environment.salts.items[{index}].target is required in salts mode")
        if mode != "salts" and target is not None:
            raise ConfigurationError(f"environment.salts.items[{index}].target is inactive in {mode} mode")
        salts.append(SaltRequest(
            identifier=_identifier(item.get("id"), f"environment.salts.items[{index}].id"),
            salt=_identifier(item.get("salt"), f"environment.salts.items[{index}].salt"),
            target=target,
            replaces_legacy=bool(item.get("replaces_legacy", False)),
            provenance=str(item.get("provenance") or "explicit"),
        ))
    _unique(salts, "environment.salts.items")

    direct: list[DirectIonRequest] = []
    for index, raw in enumerate(_sequence(ion_section.get("direct", ()), "environment.ions.direct")):
        item = _mapping(raw, f"environment.ions.direct[{index}]")
        direct.append(DirectIonRequest(
            identifier=_identifier(item.get("id"), f"environment.ions.direct[{index}].id"),
            species=_identifier(item.get("species"), f"environment.ions.direct[{index}].species"),
            target=_target(item.get("target"), f"environment.ions.direct[{index}].target", allowed_units=_ADDITIVE_UNITS),
            replaces_legacy=bool(item.get("replaces_legacy", False)),
            provenance=str(item.get("provenance") or "explicit"),
        ))
    _unique(direct, "environment.ions.direct")

    target_strength_raw = ion_section.get("target_ionic_strength_M")
    target_strength = None if target_strength_raw is None else _finite_number(
        target_strength_raw, "environment.ions.target_ionic_strength_M", non_negative=True,
    )
    ratios_raw = _mapping(ion_section.get("mixture_ratios", {}), "environment.ions.mixture_ratios")
    ratios = tuple(sorted((
        _identifier(key, "environment.ions.mixture_ratios key"),
        _finite_number(value, f"environment.ions.mixture_ratios.{key}", non_negative=True),
    ) for key, value in ratios_raw.items()))

    if mode != "direct" and direct:
        raise ConfigurationError(f"environment.ions.direct is inactive in {mode} mode")
    if mode == "direct" and salts:
        raise ConfigurationError("environment.salts.items is inactive in direct mode")
    if mode != "ionic_strength" and (target_strength is not None or ratios):
        raise ConfigurationError(f"ionic-strength fields are inactive in {mode} mode")
    if mode == "ionic_strength":
        if target_strength is None or target_strength <= 0:
            raise ConfigurationError("environment.ions.target_ionic_strength_M must be positive")
        salt_ids = {item.identifier for item in salts}
        if not ratios or not any(value > 0 for _, value in ratios):
            raise ConfigurationError("environment.ions.mixture_ratios requires at least one positive ratio")
        unknown_ratios = [key for key, _ in ratios if key not in salt_ids]
        if unknown_ratios:
            raise ConfigurationError(f"environment.ions.mixture_ratios references unknown salt ids: {unknown_ratios}")

    strategy = str(ion_section.get("neutralization_strategy") or "add_counterions")
    if strategy not in {"add_counterions", "adjust_target_ions"}:
        raise ConfigurationError("environment.ions.neutralization_strategy is unsupported")

    return SolutionRecipe(
        schema_version=1,
        solvents=SolventRecipe(base_species, model, composition_basis, tuple(cosolvents)),
        buffers=tuple(buffers),
        salts=tuple(salts),
        ions=IonRecipe(
            mode=mode,  # type: ignore[arg-type]
            direct=tuple(direct),
            target_ionic_strength_M=target_strength,
            mixture_ratios=ratios,
            neutralize=bool(ion_section.get("neutralize", True)),
            neutralization_strategy=strategy,
            preferred_positive_counterion=_identifier(
                ion_section.get("preferred_positive_counterion", "Na+"),
                "environment.ions.preferred_positive_counterion",
            ),
            preferred_negative_counterion=_identifier(
                ion_section.get("preferred_negative_counterion", "Cl-"),
                "environment.ions.preferred_negative_counterion",
            ),
        ),
        provenance=str(environment.get("recipe_provenance") or "explicit"),
    )


def migrate_legacy_solution_recipe(config: Mapping[str, Any]) -> SolutionRecipe:
    """Convert pre-0.5.45 solution fields without mutating ``config``."""

    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    forcefield = config.get("forcefield", {})
    forcefield = forcefield if isinstance(forcefield, Mapping) else {}
    model = str(forcefield.get("water") or "tip3p")
    ph = environment.get("ph")

    cosolvents: list[CosolventRequest] = []
    salts: list[SaltRequest] = []
    buffers: list[BufferRequest] = []
    direct: list[DirectIonRequest] = []

    solution = environment.get("solution", {})
    if isinstance(solution, Mapping):
        amount = _finite_number(solution.get("amount", 0) or 0, "environment.solution.amount", non_negative=True)
        component = str(solution.get("component") or "").strip()
        category = str(solution.get("category") or "ion")
        if component and amount > 0 and category == "organic-solvent":
            target = _target(
                {"value": amount, "unit": solution.get("unit", "% v/v")},
                "environment.solution", allowed_units=_COMPOSITION_UNITS,
            )
            imported = bool(solution.get("itp")) and bool(solution.get("gro"))
            cosolvents.append(CosolventRequest(
                "legacy_solution", component, target,
                parameter_status="imported" if imported else "missing",
                topology_reference=str(solution.get("itp") or "").strip() or None,
                provenance="legacy_migration",
            ))
        elif component and amount > 0 and category == "ion":
            target = _target(
                {"value": amount, "unit": solution.get("unit", "mM")},
                "environment.solution", allowed_units=_ADDITIVE_UNITS,
            )
            known_salts = {"NaCl", "KCl", "MgCl2", "CaCl2", "NH4Cl", "NaH2PO4", "Na2HPO4", "KH2PO4", "K2HPO4"}
            if component in known_salts:
                salts.append(SaltRequest("legacy_solution_salt", component, target, provenance="legacy_migration"))
            else:
                direct.append(DirectIonRequest("legacy_solution_ion", component, target, provenance="legacy_migration"))

    salt = environment.get("salt", {})
    if isinstance(salt, Mapping):
        amount = _finite_number(salt.get("amount_mM", 0) or 0, "environment.salt.amount_mM", non_negative=True)
        component = str(salt.get("component") or "").strip()
        if component and amount > 0:
            salts.append(SaltRequest(
                "legacy_bulk_salt", component, CompositionTarget(amount, "mM"), provenance="legacy_migration",
            ))

    legacy_ions = environment.get("ions", {})
    if isinstance(legacy_ions, Mapping) and "schema_version" not in legacy_ions:
        for key in ("NaCl", "KCl", "MgCl2", "CaCl2"):
            field = f"{key}_mM"
            amount = _finite_number(legacy_ions.get(field, 0) or 0, f"environment.ions.{field}", non_negative=True)
            if amount > 0 and not any(item.salt == key for item in salts):
                salts.append(SaltRequest(
                    f"legacy_{key.lower()}", key, CompositionTarget(amount, "mM"), provenance="legacy_migration",
                ))

    buffer = environment.get("buffer", {})
    if isinstance(buffer, Mapping):
        name = str(buffer.get("name") or "none").strip()
        concentration = _finite_number(
            buffer.get("concentration_mM", 0) or 0,
            "environment.buffer.concentration_mM", non_negative=True,
        )
        if name.lower() != "none" and concentration > 0:
            target_ph = None if ph is None else _finite_number(ph, "environment.ph")
            buffers.append(BufferRequest(
                "legacy_buffer", name, CompositionTarget(concentration, "mM"), target_ph,
                "auto", bool(buffer.get("confirmed", False)), record_only=not bool(buffer.get("explicit", False)),
                provenance="legacy_migration",
            ))

    composition_basis = cosolvents[0].target.unit if cosolvents else "percent_vv"
    neutralize = True
    if isinstance(salt, Mapping):
        neutralize = bool(salt.get("neutralize", True))
    elif isinstance(legacy_ions, Mapping):
        neutralize = bool(legacy_ions.get("neutralize", True))
    warnings: tuple[str, ...] = ()
    if direct and salts:
        # The new schema deliberately has one active ionic-composition mode.
        # Preserve an old custom molecular-ion target as an unresolved salt-like
        # request instead of silently ignoring either it or the bulk salt.
        salts.extend(
            SaltRequest(item.identifier, item.species, item.target, provenance=item.provenance)
            for item in direct
        )
        direct.clear()
        warnings = (
            "Legacy custom molecular-ion and bulk-salt targets were both preserved; the custom component requires reviewed stoichiometry before planning.",
        )
    mode: IonMode = "direct" if direct and not salts else "salts"

    return SolutionRecipe(
        schema_version=1,
        solvents=SolventRecipe("water", model, composition_basis, tuple(cosolvents)),
        buffers=tuple(buffers),
        salts=tuple(salts),
        ions=IonRecipe(mode, tuple(direct), None, (), neutralize, "add_counterions", "Na+", "Cl-"),
        provenance="legacy_migration",
        warnings=warnings,
    )


def normalize_solution_recipe(config: Mapping[str, Any]) -> SolutionRecipe:
    """Return a validated immutable recipe from new or legacy configuration."""

    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    if _new_schema_present(environment):
        return _parse_new_recipe(config)
    return migrate_legacy_solution_recipe(config)


def _target_dict(target: CompositionTarget) -> dict[str, Any]:
    return {"value": int(target.value) if target.unit == "count" else target.value, "unit": target.unit}


def solution_recipe_to_dict(recipe: SolutionRecipe) -> dict[str, Any]:
    """Serialize a recipe to the canonical mapping stored below ``environment``."""

    salts: list[dict[str, Any]] = []
    for item in recipe.salts:
        payload: dict[str, Any] = {
            "id": item.identifier,
            "salt": item.salt,
            "replaces_legacy": item.replaces_legacy,
            "provenance": item.provenance,
        }
        if item.target is not None:
            payload["target"] = _target_dict(item.target)
        salts.append(payload)
    return {
        "recipe_provenance": recipe.provenance,
        "solvents": {
            "schema_version": 1,
            "base": {"species": recipe.solvents.base_species, "model": recipe.solvents.model},
            "composition_basis": recipe.solvents.composition_basis,
            "cosolvents": [
                {
                    "id": item.identifier,
                    "species": item.species,
                    "target": _target_dict(item.target),
                    "parameter_status": item.parameter_status,
                    "topology_reference": item.topology_reference,
                    "replaces_legacy": item.replaces_legacy,
                    "provenance": item.provenance,
                }
                for item in recipe.solvents.cosolvents
            ],
        },
        "buffers": {
            "schema_version": 1,
            "items": [
                {
                    "id": item.identifier,
                    "system": item.system,
                    "total": _target_dict(item.total),
                    "target_ph": item.target_ph,
                    "ratio_mode": item.ratio_mode,
                    "confirmed": item.confirmed,
                    "manual_form_counts": dict(item.manual_form_counts),
                    "record_only": item.record_only,
                    "replaces_legacy": item.replaces_legacy,
                    "provenance": item.provenance,
                }
                for item in recipe.buffers
            ],
        },
        "salts": {"schema_version": 1, "items": salts},
        "ions": {
            "schema_version": 1,
            "mode": recipe.ions.mode,
            "direct": [
                {
                    "id": item.identifier,
                    "species": item.species,
                    "target": _target_dict(item.target),
                    "replaces_legacy": item.replaces_legacy,
                    "provenance": item.provenance,
                }
                for item in recipe.ions.direct
            ],
            "target_ionic_strength_M": recipe.ions.target_ionic_strength_M,
            "mixture_ratios": dict(recipe.ions.mixture_ratios),
            "neutralize": recipe.ions.neutralize,
            "neutralization_strategy": recipe.ions.neutralization_strategy,
            "preferred_positive_counterion": recipe.ions.preferred_positive_counterion,
            "preferred_negative_counterion": recipe.ions.preferred_negative_counterion,
        },
    }


__all__ = [
    "AVOGADRO_PER_MOLAR_NM3",
    "BufferRequest",
    "CompositionTarget",
    "CosolventRequest",
    "DirectIonRequest",
    "IonRecipe",
    "ROUND_HALF_UP",
    "SaltRequest",
    "SolutionRecipe",
    "SolventRecipe",
    "concentration_to_formula_units",
    "migrate_legacy_solution_recipe",
    "normalize_solution_recipe",
    "round_half_up",
    "solution_recipe_to_dict",
]
