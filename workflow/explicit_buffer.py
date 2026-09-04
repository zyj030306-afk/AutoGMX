"""Reviewed multi-form explicit buffer preparation and integer packing plans."""

from __future__ import annotations

import math
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from .components import MONATOMIC_IONS, WATERS
from .config import PROTEIN_FORCEFIELD_FAMILIES
from .errors import ConfigurationError, ValidationError
from .ligand import (
    LigandFiles,
    copy_flattened_parameter_package,
    generate_gaff2_topology_from_smiles,
    parse_gro_residue_instances,
    rename_ligand_moleculetype,
    validate_ligand_files,
)


AVOGADRO_PER_MOLAR_NM3 = 0.602214076
MAX_BUFFER_FORMS = 4


@dataclass(frozen=True)
class PreparedBufferForm:
    form_id: str
    label: str
    fraction: float
    formal_charge: int
    files: LigandFiles


def _finite_float(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"{label} must be numeric") from exc
    if not math.isfinite(number):
        raise ConfigurationError(f"{label} must be finite")
    return number


def _integer(value: Any, label: str) -> int:
    number = _finite_float(value, label)
    if not number.is_integer():
        raise ConfigurationError(f"{label} must be an integer")
    return int(number)


def explicit_buffer_definition(config: Mapping[str, Any]) -> dict[str, Any]:
    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    raw_buffer = environment.get("buffer", {})
    raw_buffer = raw_buffer if isinstance(raw_buffer, Mapping) else {}
    name = str(raw_buffer.get("name") or "none").strip()
    model = raw_buffer.get("explicit_model", {})
    model = model if isinstance(model, Mapping) else {}
    raw_forms = model.get("forms", [])
    raw_forms = raw_forms if isinstance(raw_forms, Sequence) and not isinstance(raw_forms, (str, bytes)) else []
    ratio_mode = str(model.get("ratio_mode") or "target-ph").lower()
    target_ph = _finite_float(environment.get("ph", 7.4), "environment.ph")
    pka = _finite_float(model.get("pka", 7.0), "buffer.explicit_model.pka")
    forms: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_forms, 1):
        if not isinstance(raw, Mapping) or not bool(raw.get("enabled", True)):
            continue
        forms.append({
            "form_id": str(raw.get("form_id") or f"form_{index}"),
            "label": str(raw.get("label") or f"Form {index}"),
            "fraction": _finite_float(raw.get("fraction", 0), f"buffer form {index} fraction"),
            "formal_charge": _integer(raw.get("formal_charge", 0), f"buffer form {index} charge"),
            "smiles": str(raw.get("smiles") or "").strip(),
            "itp": str(raw.get("itp") or ""),
            "gro": str(raw.get("gro") or ""),
            "prm": str(raw.get("prm") or ""),
        })
    if ratio_mode == "target-ph" and len(forms) == 2:
        exponent = max(-300.0, min(300.0, target_ph - pka))
        ratio = 10.0 ** exponent
        base_fraction = ratio / (1.0 + ratio)
        forms[0]["fraction"] = 1.0 - base_fraction
        forms[1]["fraction"] = base_fraction
    configured_method = str(model.get("parameterization") or "").strip().lower()
    # Old projects did not store a method.  Preserve their imported files while
    # making file-free, newly created projects use the automatic route.
    parameterization = configured_method or (
        "import" if any(item["itp"] or item["gro"] for item in forms) else "acpype"
    )
    return {
        "enabled": bool(raw_buffer.get("explicit", False))
        and name.lower() not in {"none", "phosphate", "potassium-phosphate", "k2hpo4/kh2po4"},
        "name": name,
        "total_mM": _finite_float(raw_buffer.get("concentration_mM", 0) or 0, "buffer concentration"),
        "target_ph": target_ph,
        "ratio_mode": ratio_mode,
        "pka": pka,
        "parameterization": parameterization,
        "forcefield_family": str(model.get("forcefield_family") or "").lower(),
        "counter_cation": str(model.get("counter_cation") or "NA").upper(),
        "counter_anion": str(model.get("counter_anion") or "CL").upper(),
        "confirmed": bool(model.get("confirmed", False)),
        "forms": forms,
    }


def validate_explicit_buffer_config(config: Mapping[str, Any]) -> dict[str, Any] | None:
    definition = explicit_buffer_definition(config)
    if not definition["enabled"]:
        return None
    if not 0 < definition["total_mM"] <= 1000:
        raise ConfigurationError("Explicit buffer concentration must be between 0 and 1000 mM")
    forms = definition["forms"]
    if not 1 <= len(forms) <= MAX_BUFFER_FORMS:
        raise ConfigurationError("Explicit buffer requires between one and four enabled forms")
    if definition["ratio_mode"] not in {"target-ph", "manual"}:
        raise ConfigurationError("Explicit buffer ratio_mode must be target-ph or manual")
    if definition["ratio_mode"] == "target-ph":
        if len(forms) != 2:
            raise ConfigurationError("Target-pH buffer ratios require exactly two forms")
        if not 0 < definition["pka"] < 14:
            raise ConfigurationError("Explicit buffer pKa must be between 0 and 14")
        if forms[1]["formal_charge"] != forms[0]["formal_charge"] - 1:
            raise ConfigurationError(
                "For target-pH mode, form 2 must be the one-proton-deprotonated form "
                "and have charge form1-1"
            )
    fractions = [float(item["fraction"]) for item in forms]
    if any(value <= 0 or value > 1 for value in fractions):
        raise ConfigurationError("Every enabled explicit-buffer form must have a fraction in (0, 1]")
    fraction_total = sum(fractions)
    if not math.isclose(fraction_total, 1.0, abs_tol=1e-4):
        raise ConfigurationError("Explicit-buffer form fractions must sum to 1.0")
    for form in forms:
        form["fraction"] = float(form["fraction"]) / fraction_total
    if definition["counter_cation"] not in {"NA", "K"}:
        raise ConfigurationError("Explicit-buffer counter cation must be NA or K")
    if definition["counter_anion"] != "CL":
        raise ConfigurationError("Explicit-buffer counter anion must currently be CL")
    if not definition["confirmed"]:
        raise ConfigurationError(
            "Explicit buffer requires confirmation of pH, form fractions, charges and parameter sources"
        )
    protein_forcefield = str(config.get("forcefield", {}).get("protein") or "").lower()
    required_family = PROTEIN_FORCEFIELD_FAMILIES.get(protein_forcefield)
    method = definition["parameterization"]
    if method not in {"acpype", "import"}:
        raise ConfigurationError("Explicit-buffer parameterization must be acpype or import")
    if method == "acpype" and required_family != "amber":
        raise ConfigurationError(
            "Automatic ACPYPE/GAFF2 buffer parameterization requires an AMBER protein force field"
        )
    if method == "import" and definition["forcefield_family"] != required_family:
        raise ConfigurationError(
            "Explicit-buffer parameters must match the protein force-field family: "
            f"declared={definition['forcefield_family'] or 'missing'}, "
            f"required={required_family or 'unsupported'}"
        )
    residue_names: set[str] = set()
    form_ids: set[str] = set()
    for index, form in enumerate(forms, 1):
        if not form["form_id"] or form["form_id"] in form_ids:
            raise ConfigurationError("Explicit-buffer form IDs must be non-empty and unique")
        form_ids.add(form["form_id"])
        if method == "acpype":
            if not form["smiles"]:
                raise ConfigurationError(
                    f"Explicit buffer form {index} requires a built-in or user-reviewed SMILES"
                )
            continue
        itp, gro = Path(form["itp"]), Path(form["gro"])
        prm = Path(form["prm"]) if form["prm"] else None
        if not itp.is_file() or not gro.is_file():
            raise ConfigurationError(f"Explicit buffer form {index} requires a reviewed ITP and GRO")
        if prm is not None and not prm.is_file():
            raise ConfigurationError(f"Explicit buffer form {index} PRM file not found: {prm}")
        validated = validate_ligand_files(itp, gro, int(form["formal_charge"]))
        if len(parse_gro_residue_instances(gro)) != 1:
            raise ValidationError(f"Explicit buffer form {index} GRO must contain exactly one residue")
        residue = validated.residue_name.upper()
        if residue in {name.upper() for name in WATERS | MONATOMIC_IONS}:
            raise ValidationError(f"Explicit buffer residue conflicts with water/ion name: {residue}")
        if residue in residue_names:
            raise ValidationError("Every explicit-buffer form must use a distinct residue name")
        residue_names.add(residue)
    return definition


def explicit_buffer_input_files(config: Mapping[str, Any]) -> list[Path]:
    definition = explicit_buffer_definition(config)
    if not definition["enabled"] or definition["parameterization"] != "import":
        return []
    return [
        Path(form[key])
        for form in definition["forms"]
        for key in ("itp", "gro", "prm")
        if form.get(key)
    ]


def prepare_explicit_buffer(
    config: Mapping[str, Any], output_dir: Path, runner=None,
) -> list[PreparedBufferForm]:
    definition = validate_explicit_buffer_config(config)
    if definition is None:
        return []
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    prepared: list[PreparedBufferForm] = []
    residue_names: set[str] = set()
    for index, form in enumerate(definition["forms"], 1):
        stem = f"explicit_buffer_form_{index}"
        if definition["parameterization"] == "acpype":
            if runner is None:
                raise ConfigurationError(
                    "Automatic explicit-buffer parameterization requires a command runner"
                )
            itp, gro = generate_gaff2_topology_from_smiles(
                str(form["smiles"]), output_dir, runner,
                file_stem=stem, molecule_basename=f"BF{index}",
                net_charge=int(form["formal_charge"]), config=config,
            )
            copied_prm = None
        else:
            source_itp, source_gro = Path(form["itp"]), Path(form["gro"])
            source_prm = Path(form["prm"]) if form["prm"] else None
            itp, gro = output_dir / f"{stem}.itp", output_dir / f"{stem}.gro"
            prm = output_dir / f"{stem}.prm" if source_prm is not None else None
            shutil.copy2(source_gro, gro)
            copied_prm = copy_flattened_parameter_package(source_itp, itp, source_prm, prm)
        validated = validate_ligand_files(itp, gro, int(form["formal_charge"]))
        if len(parse_gro_residue_instances(gro)) != 1:
            raise ValidationError(f"Explicit buffer form {index} GRO must contain exactly one residue")
        residue = validated.residue_name.upper()
        if residue in {name.upper() for name in WATERS | MONATOMIC_IONS}:
            raise ValidationError(f"Explicit buffer residue conflicts with water/ion name: {residue}")
        if residue in residue_names:
            raise ValidationError("Every generated explicit-buffer form must use a distinct residue name")
        residue_names.add(residue)
        files = rename_ligand_moleculetype(
            LigandFiles(
                validated.itp, validated.gro, copied_prm, validated.molecule_name,
                validated.residue_name, validated.atom_count, validated.net_charge,
            ),
            f"BF{index}",
        )
        prepared.append(PreparedBufferForm(
            form_id=str(form["form_id"]), label=str(form["label"]),
            fraction=float(form["fraction"]), formal_charge=int(form["formal_charge"]),
            files=files,
        ))
    return prepared


def explicit_buffer_counts(volume_nm3: float, definition: Mapping[str, Any]) -> dict[str, Any]:
    if volume_nm3 <= 0:
        raise ValidationError("Cannot add explicit buffer because the box volume is invalid")
    raw_total = float(definition["total_mM"]) / 1000.0 * volume_nm3 * AVOGADRO_PER_MOLAR_NM3
    total = int(round(raw_total))
    if total < 1:
        raise ValidationError(
            "Requested explicit-buffer concentration rounds to zero molecules; increase box or concentration"
        )
    forms = list(definition["forms"])
    raw_counts = [total * float(item["fraction"]) for item in forms]
    counts = [int(math.floor(value)) for value in raw_counts]
    for index in sorted(
        range(len(forms)), key=lambda item: (raw_counts[item] - counts[item], -item), reverse=True,
    )[:total - sum(counts)]:
        counts[index] += 1
    rows = [
        {
            "form_id": str(form["form_id"]), "label": str(form["label"]),
            "fraction": float(form["fraction"]), "formal_charge": int(form["formal_charge"]),
            "count": count,
        }
        for form, count in zip(forms, counts)
    ]
    buffer_charge = sum(row["formal_charge"] * row["count"] for row in rows)
    counterion = (
        str(definition["counter_cation"]) if buffer_charge < 0
        else str(definition["counter_anion"]) if buffer_charge > 0 else None
    )
    return {
        "raw_total": raw_total,
        "total": total,
        "forms": rows,
        "buffer_charge_e": buffer_charge,
        "counterion": counterion,
        "counterion_count": abs(buffer_charge),
        "achieved_total_mM": total / (AVOGADRO_PER_MOLAR_NM3 * volume_nm3) * 1000.0,
    }


__all__ = [
    "PreparedBufferForm", "explicit_buffer_counts", "explicit_buffer_definition",
    "explicit_buffer_input_files", "prepare_explicit_buffer", "validate_explicit_buffer_config",
]
