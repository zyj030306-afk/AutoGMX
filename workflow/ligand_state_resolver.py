"""Canonical ligand chemical state from an Open Babel candidate graph.

Responsibility split (V4 spec sections 6-13):

``Open Babel``
    target-pH candidate structure, normalized MOL2, canonical SMILES, InChIKey.
    It is a *candidate generator*, never an experimentally proven oracle.

``RDKit``
    canonical graph parsing, sanitization, formal charge, encoded radical
    electrons, atomic numbers, hydrogen-complete electron count.
    It does **not** predict pKa and must not be advertised as a second,
    independent prediction that merely agrees with Open Babel.

``this module``
    turns one validated candidate graph into the single authoritative
    ``SelectedMolecularState`` plus the AutoGMX route policy decision.

Why canonical SMILES and not the MOL2 directly (spec section 11): RDKit's MOL2
parser makes assumptions about SYBYL atom typing. Going through the canonical
SMILES that Open Babel already produces keeps one graph source instead of two.
"""

from __future__ import annotations

from typing import Any, Mapping

from .chemical_state import (
    STATE_SCHEMA_VERSION, ChemicalAtom, SelectedMolecularState,
)
from .errors import ConfigurationError, DependencyError
from .route_decision import RouteDecision, evaluate_standard_ligand_policy

# Elements that cannot use the standard closed-shell GAFF2/AM1-BCC route.
_METAL_ATOMIC_NUMBERS = frozenset(
    list(range(21, 31)) + list(range(39, 49)) + list(range(57, 81))
    + [82, 83] + list(range(89, 113))
)


def rdkit_available() -> bool:
    """Return True when the official RDKit distribution can be imported."""
    try:
        import rdkit  # noqa: F401
    except ImportError:
        return False
    return True


def _rdkit_chem():
    try:
        from rdkit import Chem
    except ImportError as exc:  # pragma: no cover - exercised via monkeypatch
        raise DependencyError(
            "LIGAND_STATE_RDKIT_UNAVAILABLE: automatic ligand chemical-state "
            "resolution needs RDKit. Install the AutoGMX Python environment "
            "(conda-forge `rdkit`) instead of substituting a partial-charge sum."
        ) from exc
    return Chem


def resolve_state_from_canonical_smiles(
    canonical_smiles: str,
    *,
    state_id: str,
    target_ph: float | None,
    resolution_mode: str,
    source_identity: str | None = None,
    candidate_source: str = "openbabel-canonical-smiles",
) -> tuple[SelectedMolecularState, RouteDecision]:
    """Validate one Open Babel candidate and return the canonical state.

    Raises ConfigurationError (never a silent fallback) when the candidate
    graph cannot be parsed, sanitized, or resolved into a state.
    """
    Chem = _rdkit_chem()
    text = str(canonical_smiles or "").strip()
    if not text:
        raise ConfigurationError(
            "LIGAND_STATE_CANDIDATE_MISSING: Open Babel produced no canonical "
            "SMILES, so no chemical state can be resolved."
        )
    mol = Chem.MolFromSmiles(text)
    if mol is None:
        raise ConfigurationError(
            f"CANONICAL_GRAPH_PARSE_FAILED: RDKit could not parse candidate SMILES {text!r}"
        )
    try:
        Chem.SanitizeMol(mol)
    except Exception as exc:
        raise ConfigurationError(
            f"CANONICAL_GRAPH_SANITIZATION_FAILED: {type(exc).__name__}: {exc}"
        ) from exc

    # Formal charge comes from the encoded graph, never from MOL2 partial
    # charges (spec section 13-14).
    formal_charge = int(sum(atom.GetFormalCharge() for atom in mol.GetAtoms()))
    radical_electrons = int(sum(atom.GetNumRadicalElectrons() for atom in mol.GetAtoms()))

    # Electron count needs a hydrogen-complete representation (spec 16).
    mol_h = Chem.AddHs(mol)
    atoms = tuple(
        ChemicalAtom(atomic_number=int(atom.GetAtomicNum()),
                     formal_charge=int(atom.GetFormalCharge()))
        for atom in mol_h.GetAtoms()
    )
    bonds = tuple(
        (int(bond.GetBeginAtomIdx()), int(bond.GetEndAtomIdx()),
         int(round(bond.GetBondTypeAsDouble())))
        for bond in mol_h.GetBonds()
    )
    if sum(atom.formal_charge for atom in atoms) != formal_charge:
        raise ConfigurationError(
            "CANONICAL_GRAPH_SANITIZATION_FAILED: hydrogen expansion changed the "
            "formal charge; the candidate graph is not self-consistent."
        )
    metal = any(atom.atomic_number in _METAL_ATOMIC_NUMBERS for atom in atoms)

    multiplicity = 1
    reason_codes: list[str] = []
    electron_count = sum(atom.atomic_number for atom in atoms) - formal_charge
    if electron_count < 0:
        raise ConfigurationError(
            f"ELECTRON_COUNT_UNRESOLVED: candidate implies {electron_count} electrons"
        )
    if radical_electrons:
        # An encoded radical is open shell; never silently assign multiplicity.
        reason_codes.append("EXPLICIT_RADICAL_ELECTRONS")
    elif electron_count % 2 != 0:
        # Odd electron count only proves M=1 is impossible (spec 26-27).
        reason_codes.append("ODD_ELECTRON_COUNT")

    state = SelectedMolecularState(
        state_id=str(state_id),
        atoms=atoms,
        bonds=bonds,
        provenance=str(candidate_source),
        confidence="rdkit_validated",
        multiplicity=multiplicity,
        canonical_smiles=text,
        isomeric_smiles=Chem.MolToSmiles(mol),
        target_ph=float(target_ph) if target_ph is not None else None,
        resolution_mode=str(resolution_mode),
        source_identity=source_identity,
        radical_electrons=radical_electrons,
        metal=metal,
        reason_codes=tuple(reason_codes),
        schema_version=STATE_SCHEMA_VERSION,
    )
    decision = evaluate_standard_ligand_policy(state)
    return state, decision


def require_standard_ligand_route(state: SelectedMolecularState) -> RouteDecision:
    """Return the route decision or block before any external tool runs."""
    decision = evaluate_standard_ligand_policy(state)
    if decision.status != "READY":
        raise ConfigurationError(
            f"{decision.reason_code}: {decision.detail or 'standard automatic route blocked'}"
        )
    return decision


def state_provenance(state: SelectedMolecularState) -> dict[str, Any]:
    """Serializable provenance record for reports, cache keys and resume."""
    return {
        "schema_version": state.schema_version,
        "state_id": state.state_id,
        "state_fingerprint": state.fingerprint(),
        "resolution_mode": state.resolution_mode,
        "confidence": state.confidence,
        "candidate_source": state.provenance,
        "source_identity": state.source_identity,
        "canonical_smiles": state.canonical_smiles,
        "isomeric_smiles": state.isomeric_smiles,
        "formal_net_charge": state.net_formal_charge,
        "multiplicity": state.multiplicity,
        "electron_count": state.electron_count,
        "electron_parity": "even" if state.electron_count % 2 == 0 else "odd",
        "radical_electrons": state.radical_electrons,
        "metal": state.metal,
        "target_ph": state.target_ph,
        "route": state.route,
        "reason_codes": list(state.reason_codes),
    }
