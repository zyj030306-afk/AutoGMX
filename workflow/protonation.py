"""Fixed-protonation policy checks and reporting."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .components import AtomRecord
from .errors import ConfigurationError


def assess_protonation(config: Mapping[str, Any], atoms: list[AtomRecord]) -> dict[str, Any]:
    """Assess whether the requested fixed-state protocol is safe to automate."""
    environment = config.get("environment", {})
    ph = float(environment.get("ph", 7.4))
    policy = environment.get("protonation", {})
    method = str(policy.get("method", "gromacs-default-fixed"))
    allow_default = bool(policy.get("allow_default_protonation", False))
    overrides = dict(policy.get("manual_overrides", {}) or {})
    titratable = sorted(
        {
            f"{atom.chain}:{atom.resname}{atom.resid}"
            for atom in atoms
            if atom.resname in {"HIS", "HID", "HIE", "HIP", "ASP", "GLU", "LYS", "ARG", "TYR", "CYS"}
        }
    )
    warnings: list[str] = []
    if method not in {"gromacs-default-fixed", "manual-fixed"}:
        raise ConfigurationError(
            f"Unsupported protonation method {method!r}. Use gromacs-default-fixed or manual-fixed; "
            "PROPKA/PDB2PQR results must be reviewed and converted to explicit manual_overrides."
        )
    if method == "manual-fixed" and not overrides:
        raise ConfigurationError("manual-fixed protonation requires at least one CHAIN:RESID residue-name override")
    if method == "gromacs-default-fixed":
        warnings.append(
            "pdb2gmx standard fixed states are used; the target pH is metadata and a review target, not a constant-pH algorithm."
        )
        warnings.append(
            "GROMACS may assign histidine tautomer/protonation from its hydrogen-bond heuristic; inspect the pdb2gmx log."
        )
    if not 6.0 <= ph <= 8.0 and not overrides and allow_default:
        warnings.append("Target pH is outside 6-8 but no titratable-residue overrides were supplied.")
    if not allow_default and method == "gromacs-default-fixed" and not overrides:
        raise ConfigurationError(
            "Default fixed protonation has not been accepted. Supply reviewed manual_overrides "
            "or set allow_default_protonation: true after reviewing the target pH."
        )
    return {
        "target_ph": ph,
        "method": method,
        "constant_ph_md": False,
        "manual_overrides": overrides,
        "titratable_residues": titratable,
        "warnings": warnings,
    }


def write_protonation_report(data: Mapping[str, Any], path: Path) -> None:
    """Write the fixed-protonation assumptions as Markdown."""
    lines = [
        "# Protonation model",
        "",
        f"- Target pH: {data['target_ph']}",
        f"- Method: `{data['method']}`",
        "- Constant-pH MD: **No**",
        "- This workflow uses fixed protonation states selected before simulation.",
        "",
        "## Review items",
        "",
    ]
    lines.extend(f"- {warning}" for warning in data.get("warnings", []))
    if data.get("titratable_residues"):
        lines.append("- Titratable residues: " + ", ".join(data["titratable_residues"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def apply_manual_overrides(source: Path, output: Path, overrides: Mapping[str, str]) -> Path:
    """Apply explicit ``CHAIN:RESID -> RESNAME`` overrides to PDB residue names."""
    lines = source.read_text(encoding="utf-8", errors="replace").splitlines()
    normalized = {str(key).strip(): str(value).strip().upper() for key, value in overrides.items()}
    for key, value in normalized.items():
        if len(value) > 3 or not value.isalnum():
            raise ConfigurationError(f"Invalid PDB residue name override {key} -> {value!r}")
    found: set[str] = set()
    result: list[str] = []
    for line in lines:
        if line[0:6].strip().upper() in {"ATOM", "HETATM"}:
            padded = line.ljust(80)
            chain = padded[21:22].strip() or "_"
            resid = padded[22:26].strip() + padded[26:27].strip()
            key = f"{chain}:{resid}"
            if key in normalized:
                padded = padded[:17] + f"{normalized[key]:>3}" + padded[20:]
                line = padded.rstrip()
                found.add(key)
        result.append(line)
    missing = sorted(set(normalized) - found)
    if missing:
        raise ConfigurationError("Manual protonation override residue(s) not found: " + ", ".join(missing))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(result) + "\n", encoding="utf-8")
    return output
