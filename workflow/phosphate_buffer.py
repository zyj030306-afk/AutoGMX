"""Reviewed explicit K2HPO4/KH2PO4 buffer preparation and count planning."""

from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Any, Mapping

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


PHOSPHATE_BUFFER_NAMES = {"phosphate", "potassium-phosphate", "k2hpo4/kh2po4"}
PHOSPHATE_FORMS = (
    ("KH2PO4", "H2PO4-", -1, "PB1", "phosphate_h2po4"),
    ("K2HPO4", "HPO4^2-", -2, "PB2", "phosphate_hpo4"),
)
PHOSPHATE_SMILES = {
    "KH2PO4": "O=P(O)(O)[O-]",
    "K2HPO4": "O=P(O)([O-])[O-]",
}
AVOGADRO_PER_MOLAR_NM3 = 0.602214076


def phosphate_buffer_definition(config: Mapping[str, Any]) -> dict[str, Any]:
    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    raw = environment.get("buffer", {})
    raw = raw if isinstance(raw, Mapping) else {}
    name = str(raw.get("name") or "none")
    ratio_mode = str(raw.get("ratio_mode") or "target-ph")
    target_ph = float(environment.get("ph", 7.4))
    pka2 = float(raw.get("pka2", 7.20))
    manual_base_fraction = float(raw.get("manual_k2hpo4_fraction", 0.5))
    exponent = max(-300.0, min(300.0, target_ph - pka2))
    ratio = 10.0 ** exponent
    auto_base_fraction = ratio / (1.0 + ratio)
    base_fraction = manual_base_fraction if ratio_mode == "manual" else auto_base_fraction
    forms = raw.get("forms", {})
    forms = forms if isinstance(forms, Mapping) else {}
    normalized_forms = {
        formula: dict(forms.get(formula, {}))
        if isinstance(forms.get(formula), Mapping) else {}
        for formula, *_rest in PHOSPHATE_FORMS
    }
    for formula, *_rest in PHOSPHATE_FORMS:
        normalized_forms[formula].setdefault("smiles", PHOSPHATE_SMILES[formula])
    configured_method = str(raw.get("parameterization") or "").strip().lower()
    parameterization = configured_method or (
        "import" if any(
            form.get("itp") or form.get("gro") for form in normalized_forms.values()
        ) else "acpype"
    )
    return {
        "enabled": bool(raw.get("explicit", False)) and name.lower() in PHOSPHATE_BUFFER_NAMES,
        "name": name,
        "total_mM": float(raw.get("concentration_mM", 0) or 0),
        "target_ph": target_ph,
        "pka2": pka2,
        "ratio_mode": ratio_mode,
        "k2hpo4_fraction": base_fraction,
        "kh2po4_fraction": 1.0 - base_fraction,
        "confirmed": bool(raw.get("confirmed", False)),
        "forcefield_family": str(raw.get("forcefield_family") or "").lower(),
        "parameterization": parameterization,
        "forms": normalized_forms,
    }


def validate_phosphate_buffer_config(config: Mapping[str, Any]) -> dict[str, Any] | None:
    definition = phosphate_buffer_definition(config)
    if not definition["enabled"]:
        return None
    if not math.isfinite(definition["total_mM"]) or not 0 < definition["total_mM"] <= 1000:
        raise ConfigurationError(
            "Explicit K2HPO4/KH2PO4 buffer concentration must be finite and between 0 and 1000 mM"
        )
    if definition["ratio_mode"] not in {"target-ph", "manual"}:
        raise ConfigurationError("Phosphate-buffer ratio_mode must be target-ph or manual")
    if not math.isfinite(definition["pka2"]) or not 5.0 <= definition["pka2"] <= 9.5:
        raise ConfigurationError("Phosphate-buffer pKa2 must be a finite value between 5.0 and 9.5")
    if not 0.0 <= float(definition["k2hpo4_fraction"]) <= 1.0:
        raise ConfigurationError("Manual K2HPO4 fraction must be between 0 and 1")
    if definition["ratio_mode"] == "target-ph" and not 5.5 <= definition["target_ph"] <= 9.5:
        raise ConfigurationError(
            "The K2HPO4/KH2PO4 two-form approximation is supported only from pH 5.5 to 9.5; "
            "outside this range include H3PO4/PO4^3- in a manually reviewed system"
        )
    if not definition["confirmed"]:
        raise ConfigurationError(
            "Explicit K2HPO4/KH2PO4 buffer requires confirmation of pH, form ratio and parameters"
        )
    protein_forcefield = str(config.get("forcefield", {}).get("protein") or "").lower()
    required_family = PROTEIN_FORCEFIELD_FAMILIES.get(protein_forcefield)
    method = definition["parameterization"]
    if method not in {"acpype", "import"}:
        raise ConfigurationError("Phosphate parameterization must be acpype or import")
    if method == "acpype" and required_family != "amber":
        raise ConfigurationError(
            "Automatic ACPYPE/GAFF2 phosphate parameterization requires an AMBER protein force field"
        )
    if method == "import" and definition["forcefield_family"] != required_family:
        raise ConfigurationError(
            "Phosphate parameters must explicitly match the protein force-field family: "
            f"declared={definition['forcefield_family'] or 'missing'}, required={required_family or 'unsupported'}"
        )
    residue_names: set[str] = set()
    for formula, species, charge, _molecule_name, _stem in PHOSPHATE_FORMS:
        form = definition["forms"][formula]
        if method == "acpype":
            if not str(form.get("smiles") or "").strip():
                raise ConfigurationError(f"{formula} requires a phosphate-form SMILES")
            continue
        itp = Path(str(form.get("itp") or ""))
        gro = Path(str(form.get("gro") or ""))
        prm_value = str(form.get("prm") or "")
        prm = Path(prm_value) if prm_value else None
        if not itp.is_file() or not gro.is_file():
            raise ConfigurationError(
                f"{formula} requires a reviewed single-anion ITP/GRO for {species}"
            )
        if prm is not None and not prm.is_file():
            raise ConfigurationError(f"{formula} PRM file not found: {prm}")
        validated = validate_ligand_files(itp, gro, charge)
        if len(parse_gro_residue_instances(gro)) != 1:
            raise ValidationError(f"{formula} GRO must contain exactly one single-residue {species} ion")
        residue = validated.residue_name.upper()
        if residue in {name.upper() for name in WATERS | MONATOMIC_IONS}:
            raise ValidationError(f"{formula} residue name conflicts with water/monatomic ion: {residue}")
        if residue in residue_names:
            raise ValidationError("H2PO4- and HPO4^2- must use different residue names")
        residue_names.add(residue)
    return definition


def phosphate_buffer_input_files(config: Mapping[str, Any]) -> list[Path]:
    definition = phosphate_buffer_definition(config)
    if not definition["enabled"] or definition["parameterization"] != "import":
        return []
    files: list[Path] = []
    for formula, *_rest in PHOSPHATE_FORMS:
        form = definition["forms"][formula]
        for key in ("itp", "gro", "prm"):
            value = str(form.get(key) or "")
            if value:
                files.append(Path(value))
    return files


def prepare_phosphate_buffer(
    config: Mapping[str, Any], output_dir: Path, runner=None,
) -> list[LigandFiles]:
    definition = validate_phosphate_buffer_config(config)
    if definition is None:
        return []
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    prepared: list[LigandFiles] = []
    residue_names: set[str] = set()
    for formula, _species, charge, molecule_name, stem in PHOSPHATE_FORMS:
        form = definition["forms"][formula]
        if definition["parameterization"] == "acpype":
            if runner is None:
                raise ConfigurationError(
                    "Automatic phosphate parameterization requires a command runner"
                )
            itp, gro = generate_gaff2_topology_from_smiles(
                str(form["smiles"]), output_dir, runner,
                file_stem=stem, molecule_basename=molecule_name,
                net_charge=charge, config=config,
            )
            copied_prm = None
        else:
            source_itp = Path(str(form["itp"]))
            source_gro = Path(str(form["gro"]))
            source_prm = Path(str(form["prm"])) if form.get("prm") else None
            itp = output_dir / f"{stem}.itp"
            gro = output_dir / f"{stem}.gro"
            prm = output_dir / f"{stem}.prm" if source_prm is not None else None
            shutil.copy2(source_gro, gro)
            copied_prm = copy_flattened_parameter_package(
                source_itp, itp, source_prm, prm,
            )
        validated = validate_ligand_files(itp, gro, charge)
        if len(parse_gro_residue_instances(gro)) != 1:
            raise ValidationError(f"{formula} generated GRO must contain exactly one residue")
        residue = validated.residue_name.upper()
        if residue in {name.upper() for name in WATERS | MONATOMIC_IONS}:
            raise ValidationError(f"{formula} residue name conflicts with water/monatomic ion: {residue}")
        if residue in residue_names:
            raise ValidationError("Generated H2PO4- and HPO4^2- must use different residue names")
        residue_names.add(residue)
        prepared.append(rename_ligand_moleculetype(
            LigandFiles(
                validated.itp, validated.gro, copied_prm,
                validated.molecule_name, validated.residue_name,
                validated.atom_count, validated.net_charge,
            ),
            molecule_name,
        ))
    return prepared


def phosphate_buffer_counts(
    volume_nm3: float, total_mM: float, k2hpo4_fraction: float,
) -> dict[str, Any]:
    if volume_nm3 <= 0:
        raise ValidationError("Cannot add phosphate buffer because the box volume is invalid")
    raw_total = float(total_mM) / 1000.0 * float(volume_nm3) * AVOGADRO_PER_MOLAR_NM3
    total = int(round(raw_total))
    if total < 1:
        raise ValidationError(
            "Requested phosphate concentration rounds to zero molecules; increase the box or concentration"
        )
    k2hpo4 = int(round(total * float(k2hpo4_fraction)))
    kh2po4 = total - k2hpo4
    achieved = total / (AVOGADRO_PER_MOLAR_NM3 * volume_nm3) * 1000.0
    return {
        "raw_total": raw_total,
        "total": total,
        "KH2PO4": kh2po4,
        "K2HPO4": k2hpo4,
        "potassium_counterions": kh2po4 + 2 * k2hpo4,
        "achieved_total_mM": achieved,
    }


__all__ = [
    "PHOSPHATE_FORMS",
    "phosphate_buffer_counts",
    "phosphate_buffer_definition",
    "phosphate_buffer_input_files",
    "prepare_phosphate_buffer",
    "validate_phosphate_buffer_config",
]
