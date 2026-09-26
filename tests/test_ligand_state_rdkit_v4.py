"""L1/L2 (V4 spec sections 74-75): RDKit canonical state and electron policy.

These run against the real RDKit distribution.  If RDKit is unavailable the
suite skips loudly instead of pretending the chemistry was verified.
"""
import pytest

from workflow.errors import ConfigurationError, DependencyError
from workflow.ligand_state_resolver import (
    rdkit_available, resolve_state_from_canonical_smiles, state_provenance,
)
from workflow.route_decision import evaluate_standard_route

pytestmark = pytest.mark.skipif(
    not rdkit_available(),
    reason="RDKit is not installed in this interpreter; chemical state cannot be verified",
)


def _resolve(smiles, **kwargs):
    kwargs.setdefault("state_id", "test")
    kwargs.setdefault("target_ph", 7.4)
    kwargs.setdefault("resolution_mode", "auto")
    return resolve_state_from_canonical_smiles(smiles, **kwargs)


def test_rdkit_imports_and_parses_a_charged_graph():
    from rdkit import Chem
    mol = Chem.MolFromSmiles("CC(=O)[O-]")
    assert mol is not None
    Chem.SanitizeMol(mol)
    assert Chem.AddHs(mol).GetNumAtoms() == 7


@pytest.mark.parametrize("smiles,charge,electrons,hydrogen_count", [
    # hydrogen-complete electron count == sum(Z) - q  (spec section 16)
    ("CO", 0, 18, 4),                  # methanol CH4O
    ("CC(=O)O", 0, 32, 4),             # acetic acid C2H4O2
    ("CC(=O)[O-]", -1, 32, 3),         # acetate C2H3O2-
    ("CN", 0, 18, 5),                  # methylamine CH5N
    ("C[NH3+]", 1, 18, 6),             # methylammonium CH6N+
    ("[NH3+]CC(=O)[O-]", 0, 40, 5),    # glycine zwitterion C2H5NO2
])
def test_hydrogen_complete_state_matches_hand_computed_values(
    smiles, charge, electrons, hydrogen_count,
):
    state, decision = _resolve(smiles)
    hydrogens = sum(1 for atom in state.atoms if atom.atomic_number == 1)
    assert state.net_formal_charge == charge
    assert state.electron_count == electrons
    assert hydrogens == hydrogen_count
    assert sum(atom.atomic_number for atom in state.atoms) - charge == electrons
    assert state.radical_electrons == 0
    assert decision.status == "READY"


def test_formal_charge_is_not_a_rounded_partial_charge_sum():
    # Acetate encodes -1 in the graph.  Nothing here reads MOL2/Gasteiger
    # partial charges, so a charge of exactly -1 proves graph authority.
    state, _ = _resolve("CC(=O)[O-]")
    assert state.net_formal_charge == -1
    assert isinstance(state.net_formal_charge, int)


def test_protonation_changes_hydrogen_state_not_only_charge():
    acid, _ = _resolve("CC(=O)O")
    anion, _ = _resolve("CC(=O)[O-]")
    acid_h = sum(1 for atom in acid.atoms if atom.atomic_number == 1)
    anion_h = sum(1 for atom in anion.atoms if atom.atomic_number == 1)
    assert acid_h == anion_h + 1, "deprotonation must remove a hydrogen atom"
    assert acid.net_formal_charge != anion.net_formal_charge
    assert acid.fingerprint() != anion.fingerprint()


def test_fingerprint_tracks_target_ph_and_schema():
    neutral, _ = _resolve("CC(=O)O", target_ph=7.4)
    other_ph, _ = _resolve("CC(=O)O", target_ph=2.0)
    assert neutral.fingerprint() != other_ph.fingerprint()
    assert neutral.schema_version == other_ph.schema_version


@pytest.mark.parametrize("smiles", ["", "   ", "not-a-smiles", "C1CC", "[Xx]"])
def test_unparseable_candidate_blocks_instead_of_falling_back(smiles):
    with pytest.raises(ConfigurationError, match="LIGAND_STATE_CANDIDATE_MISSING|CANONICAL_GRAPH"):
        _resolve(smiles)


def test_missing_rdkit_is_an_explicit_dependency_error(monkeypatch):
    from workflow import ligand_state_resolver as module
    import builtins
    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "rdkit" or name.startswith("rdkit."):
            raise ImportError("simulated missing rdkit")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    assert module.rdkit_available() is False
    with pytest.raises(DependencyError, match="LIGAND_STATE_RDKIT_UNAVAILABLE"):
        module.resolve_state_from_canonical_smiles(
            "CO", state_id="x", target_ph=7.4, resolution_mode="auto",
        )


# --- electron policy (V4 spec sections 24-27, 59-61) -----------------------

def test_auto_approved_requires_even_electrons_and_no_radical():
    decision = evaluate_standard_route(electron_count=128, multiplicity=1)
    assert decision.route == "STANDARD_CLOSED_SHELL_ROUTE"
    assert decision.status == "READY"
    assert decision.detail == "AUTO_APPROVED_STANDARD_LIGAND"


def test_odd_electron_candidate_is_blocked_and_never_gets_m2():
    decision = evaluate_standard_route(electron_count=127, multiplicity=1)
    assert decision.status == "BLOCKED"
    assert decision.reason_code == "ODD_ELECTRON_COUNT"
    assert decision.route == "OPEN_SHELL_ROUTE"


def test_manual_m2_parity_is_valid_but_route_is_not_approved():
    # 127 electrons with M=2 is mathematically consistent ...
    from workflow.chemical_state import ChemicalAtom, SelectedMolecularState
    # C20H6 with one formal -1: 20*6 + 6 = 126 nuclear electrons, minus q = 127.
    atoms = (ChemicalAtom(6, -1),) + (ChemicalAtom(6),) * 19 + (ChemicalAtom(1),) * 6
    state = SelectedMolecularState("l01", atoms, multiplicity=2)
    assert state.electron_count == 127
    assert state.validate_multiplicity(2) is None          # parity valid
    decision = evaluate_standard_route(electron_count=state.electron_count, multiplicity=2)
    assert decision.reason_code == "OPEN_SHELL_REQUIRES_EXPERT_REVIEW"
    assert decision.status == "BLOCKED"                    # ... route still blocked


def test_explicit_radical_is_blocked():
    decision = evaluate_standard_route(electron_count=9, multiplicity=1, radical_electrons=1)
    assert decision.reason_code == "OPEN_SHELL_CANDIDATE"
    assert decision.status == "BLOCKED"


def test_metal_candidate_goes_to_the_specialized_route():
    decision = evaluate_standard_route(electron_count=28, multiplicity=1, metal=True)
    assert decision.route == "SPECIAL_METAL_ROUTE"
    assert decision.reason_code == "METAL_SPECIES_REQUIRES_SPECIAL_ROUTE"


def test_metal_containing_ligand_is_routed_away_from_standard_acpype():
    state, decision = _resolve("[Fe]", state_id="iron", target_ph=7.4, resolution_mode="auto")
    assert state.metal is True
    assert decision.route == "SPECIAL_METAL_ROUTE"
    assert decision.status == "BLOCKED"


def test_odd_electron_candidate_records_reason_code():
    state, decision = _resolve("[O-][O]", state_id="superoxide")
    assert state.electron_count == 17
    assert state.reason_codes == ("EXPLICIT_RADICAL_ELECTRONS",)
    assert decision.status == "BLOCKED"


def test_state_provenance_is_serializable_and_binds_identity():
    state, _ = _resolve("CC(=O)[O-]", source_identity="ligand_001.pdb")
    record = state_provenance(state)
    assert record["formal_net_charge"] == -1
    assert record["electron_count"] == 32
    assert record["electron_parity"] == "even"
    assert record["resolution_mode"] == "auto"
    assert record["state_fingerprint"] == state.fingerprint()
    assert record["source_identity"] == "ligand_001.pdb"
