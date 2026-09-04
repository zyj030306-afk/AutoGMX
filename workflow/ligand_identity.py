"""Conservative identity hints for selected non-polymer components.

PDB coordinates identify a component and its elemental composition, but a
generic residue name such as ``UNL`` does not identify the chemical graph.
This module keeps those facts separate so the workflow can choose a safe
parameterization route without pretending that a name was inferred.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping

from .components import AtomRecord, Component
from .errors import ValidationError


PDB_RECORD_WORDS = frozenset({"ATOM", "HETATM"})
UNKNOWN_LIGAND_CODES = frozenset({"UNL", "UNK", "LIG", "MOL", "DRG"})
_CODE_RE = re.compile(r"^[A-Z0-9]{1,5}$")
_CODE_SPLIT_RE = re.compile(r"[\s,;|+/\u3001\uff0c\uff1b]+")


@dataclass(frozen=True)
class LigandCodeInput:
    """Parsed user text containing zero, one, or several CCD-like tokens."""

    tokens: tuple[str, ...]
    candidates: tuple[str, ...]
    placeholders: tuple[str, ...]
    record_words: tuple[str, ...]
    invalid: tuple[str, ...]


@dataclass(frozen=True)
class LigandIdentity:
    """Facts that can be established from the selected coordinate component."""

    component_id: str
    component_label: str
    component_kind: str
    residue_names: tuple[str, ...]
    residue_ids: tuple[str, ...]
    atom_count: int
    heavy_atom_count: int
    element_counts: dict[str, int]
    heavy_element_counts: dict[str, int]
    formula: str
    ccd_candidates: tuple[str, ...]
    placeholder_codes: tuple[str, ...]
    exact_name_known: bool
    recommended_route: str
    warnings: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class SdfSignature:
    """Element-level signature parsed from an RCSB SDF candidate."""

    atom_count: int
    heavy_atom_count: int
    element_counts: dict[str, int]
    heavy_element_counts: dict[str, int]
    formula: str


def parse_ligand_code_input(value: str) -> LigandCodeInput:
    """Split common list separators and classify each supplied token."""
    raw_tokens = [item.strip().upper() for item in _CODE_SPLIT_RE.split(str(value or ""))]
    tokens = tuple(dict.fromkeys(item for item in raw_tokens if item))
    candidates: list[str] = []
    placeholders: list[str] = []
    record_words: list[str] = []
    invalid: list[str] = []
    for token in tokens:
        if token in PDB_RECORD_WORDS:
            record_words.append(token)
        elif token in UNKNOWN_LIGAND_CODES:
            placeholders.append(token)
        elif _CODE_RE.fullmatch(token):
            candidates.append(token)
        else:
            invalid.append(token)
    return LigandCodeInput(
        tokens=tokens,
        candidates=tuple(candidates),
        placeholders=tuple(placeholders),
        record_words=tuple(record_words),
        invalid=tuple(invalid),
    )


def _element(value: str) -> str:
    text = re.sub(r"[^A-Za-z]", "", str(value or ""))
    if not text:
        return "X"
    return text[0].upper() + text[1:2].lower()


def _formula(counts: Mapping[str, int]) -> str:
    ordered: list[str] = []
    for symbol in ("C", "H"):
        if symbol in counts:
            ordered.append(symbol)
    ordered.extend(sorted(symbol for symbol in counts if symbol not in {"C", "H"}))
    return "".join(
        symbol + (str(int(counts[symbol])) if int(counts[symbol]) != 1 else "")
        for symbol in ordered
    )


def identify_ligand_component(
    atoms: Iterable[AtomRecord], component: Component,
) -> LigandIdentity:
    """Describe one selected ligand without claiming an unsupported identity."""
    if component.kind in {"protein", "nucleic acid", "water", "ion"}:
        raise ValidationError(
            f"Component {component.id} is {component.kind}, not a parameterizable small molecule"
        )
    selected_indices = set(component.atom_indices)
    members = [atom for atom in atoms if atom.source_index in selected_indices]
    if len(members) != component.atom_count or not members:
        raise ValidationError(
            f"Cannot build a stable atom signature for {component.id}: "
            f"expected {component.atom_count}, found {len(members)}"
        )
    counts = Counter(_element(atom.element or atom.name) for atom in members)
    heavy = Counter({symbol: count for symbol, count in counts.items() if symbol != "H"})
    code_input = parse_ligand_code_input(" ".join(component.residue_names))
    warnings: list[str] = []
    if code_input.placeholders:
        warnings.append(
            "Generic residue code(s) do not identify a Chemical Component Dictionary entry: "
            + ", ".join(code_input.placeholders)
        )
    if code_input.record_words:
        warnings.append(
            "ATOM/HETATM are PDB record words, not evidence of ligand identity"
        )
    if len(code_input.candidates) > 1:
        warnings.append("Several CCD candidates were observed and require structural verification")
    exact_name_known = len(code_input.candidates) == 1 and not code_input.placeholders
    route = "verified-ccd-or-selected-coordinates" if code_input.candidates else "selected-coordinates"
    return LigandIdentity(
        component_id=component.id,
        component_label=component.label,
        component_kind=component.kind,
        residue_names=tuple(component.residue_names),
        residue_ids=tuple(component.residue_ids),
        atom_count=len(members),
        heavy_atom_count=sum(heavy.values()),
        element_counts=dict(sorted(counts.items())),
        heavy_element_counts=dict(sorted(heavy.items())),
        formula=_formula(counts),
        ccd_candidates=code_input.candidates,
        placeholder_codes=code_input.placeholders,
        exact_name_known=exact_name_known,
        recommended_route=route,
        warnings=tuple(warnings),
    )


def sdf_signature(path: Path) -> SdfSignature:
    """Read actual V2000/V3000 atom elements from an SDF file."""
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    elements: list[str] = []
    if len(lines) >= 4 and "V2000" in lines[3]:
        try:
            count = int(lines[3][0:3])
        except ValueError as exc:
            raise ValidationError(f"Invalid V2000 SDF counts line: {path}") from exc
        for raw in lines[4:4 + count]:
            symbol = raw[31:34].strip() if len(raw) >= 34 else ""
            if not symbol:
                fields = raw.split()
                symbol = fields[3] if len(fields) >= 4 else ""
            if symbol:
                elements.append(_element(symbol))
    elif any("V3000" in line for line in lines[:10]):
        in_atoms = False
        for raw in lines:
            stripped = raw.strip()
            if stripped == "M  V30 BEGIN ATOM":
                in_atoms = True
                continue
            if stripped == "M  V30 END ATOM":
                break
            if in_atoms:
                fields = stripped.split()
                if len(fields) >= 4 and fields[:2] == ["M", "V30"]:
                    elements.append(_element(fields[3]))
    if not elements:
        raise ValidationError(f"SDF contains no readable atoms: {path}")
    counts = Counter(elements)
    heavy = Counter({symbol: count for symbol, count in counts.items() if symbol != "H"})
    return SdfSignature(
        atom_count=sum(counts.values()),
        heavy_atom_count=sum(heavy.values()),
        element_counts=dict(sorted(counts.items())),
        heavy_element_counts=dict(sorted(heavy.items())),
        formula=_formula(counts),
    )


def verify_rcsb_candidate(identity: LigandIdentity, sdf_path: Path, code: str) -> SdfSignature:
    """Require an exact heavy-element match before using an RCSB candidate."""
    signature = sdf_signature(sdf_path)
    if identity.heavy_element_counts != signature.heavy_element_counts:
        raise ValidationError(
            f"RCSB code {code} does not match selected {identity.component_id}: "
            f"selected heavy elements={identity.heavy_element_counts}, "
            f"RCSB heavy elements={signature.heavy_element_counts}. "
            "HETATM is a PDB record type and must not be shortened to HET as a guessed ligand code. "
            "Use the selected-coordinate ACPYPE route or provide the real CCD code/SMILES/SDF."
        )
    return signature


__all__ = [
    "LigandCodeInput",
    "LigandIdentity",
    "SdfSignature",
    "UNKNOWN_LIGAND_CODES",
    "identify_ligand_component",
    "parse_ligand_code_input",
    "sdf_signature",
    "verify_rcsb_candidate",
]
