"""Selected molecular/electronic state: the single chemistry truth source."""
from __future__ import annotations
import hashlib, json
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

# Bumped whenever the resolved-state schema or fingerprint inputs change, so a
# stale cache/checkpoint cannot masquerade as the new identity.
STATE_SCHEMA_VERSION = 2

# Confidence values accepted by the pre-execution gate.  "confirmed" is a
# human-confirmed manual/legacy state; "rdkit_validated" is a state that a
# canonical graph sanitization actually validated.
_ACCEPTED_CONFIDENCE = frozenset({"confirmed", "rdkit_validated"})

@dataclass(frozen=True)
class ChemicalAtom:
    atomic_number: int
    formal_charge: int = 0
    isotope: int | None = None
    hydrogen_count: int | None = None

@dataclass(frozen=True)
class SelectedMolecularState:
    state_id: str
    atoms: tuple[ChemicalAtom, ...]
    bonds: tuple[tuple[int, int, int], ...] = ()
    provenance: str = "user_confirmed"
    confidence: str = "confirmed"
    annotations: Mapping[str, Any] = field(default_factory=dict)
    multiplicity: int = 1
    # --- canonical identity / resolution provenance (V4 spec section 19) ---
    canonical_smiles: str | None = None
    isomeric_smiles: str | None = None
    target_ph: float | None = None
    # auto | manual | legacy_manual
    resolution_mode: str = "manual"
    source_identity: str | None = None
    radical_electrons: int = 0
    metal: bool = False
    route: str | None = None
    reason_codes: tuple[str, ...] = ()
    schema_version: int = STATE_SCHEMA_VERSION
    @property
    def net_formal_charge(self) -> int: return sum(atom.formal_charge for atom in self.atoms)
    @property
    def electron_count(self) -> int: return sum(atom.atomic_number for atom in self.atoms) - self.net_formal_charge
    def validate_multiplicity(self, multiplicity: int) -> str | None:
        if type(multiplicity) is not int or multiplicity < 1: return "MULTIPLICITY_UNRESOLVED"
        return "ELECTRON_MULTIPLICITY_PARITY_MISMATCH" if self.electron_count % 2 != (multiplicity + 1) % 2 else None
    def fingerprint(self) -> str:
        """Identity of the resolved chemistry, not of one execution.

        Binds the canonical/isomeric graph, formal charge, multiplicity, the
        target-pH policy and the resolution schema.  Source paths and
        timestamps are deliberately excluded so a moved project still matches.
        """
        payload = {
            "schema_version": self.schema_version,
            "state_id": self.state_id,
            "canonical_smiles": self.canonical_smiles,
            "isomeric_smiles": self.isomeric_smiles,
            "atoms": [atom.__dict__ for atom in self.atoms],
            "bonds": self.bonds,
            "net_formal_charge": self.net_formal_charge,
            "multiplicity": self.multiplicity,
            "radical_electrons": self.radical_electrons,
            "target_ph": self.target_ph,
            "resolution_mode": self.resolution_mode,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def with_route(self, route: str, reason_codes: tuple[str, ...]) -> "SelectedMolecularState":
        """Record the policy outcome on the state without changing identity."""
        return replace(self, route=route, reason_codes=tuple(reason_codes))

def validate_selected_state(state: SelectedMolecularState) -> list[str]:
    """Validate representation, not protonation plausibility or graph chemistry.

    Electron counting currently requires explicit hydrogen atoms. A nonzero
    hydrogen_count has no established implicit/total-H convention here, so it
    cannot safely be ignored or added to the nuclear sum.
    """
    invalid = ["MOLECULAR_STATE_UNRESOLVED"]
    if not isinstance(state, SelectedMolecularState):
        return invalid
    if (not isinstance(state.state_id, str) or not state.state_id.strip()
            or state.confidence not in _ACCEPTED_CONFIDENCE
            or not isinstance(state.atoms, tuple) or not state.atoms):
        return invalid
    for atom in state.atoms:
        if not isinstance(atom, ChemicalAtom):
            return invalid
        if (type(atom.atomic_number) is not int or not 1 <= atom.atomic_number <= 118
                or type(atom.formal_charge) is not int):
            return invalid
        if atom.isotope is not None and (type(atom.isotope) is not int or atom.isotope < atom.atomic_number):
            return invalid
        if atom.hydrogen_count is not None:
            if type(atom.hydrogen_count) is not int or atom.hydrogen_count < 0:
                return invalid
            if atom.hydrogen_count:
                return ["EXPLICIT_HYDROGEN_STATE_REQUIRED"]
    if not isinstance(state.bonds, tuple):
        return invalid
    seen = set()
    for bond in state.bonds:
        if not isinstance(bond, tuple) or len(bond) != 3 or any(type(value) is not int for value in bond):
            return invalid
        first, second, order = bond
        if not (0 <= first < len(state.atoms) and 0 <= second < len(state.atoms)) or first == second or order < 1:
            return invalid
        pair = tuple(sorted((first, second)))
        if pair in seen:
            return invalid
        seen.add(pair)
    if state.electron_count < 0:
        return ["ELECTRON_COUNT_UNRESOLVED"]
    if type(state.multiplicity) is not int or state.multiplicity < 1:
        return ["MULTIPLICITY_UNRESOLVED"]
    if type(state.radical_electrons) is not int or state.radical_electrons < 0:
        return ["MOLECULAR_STATE_UNRESOLVED"]
    return []
