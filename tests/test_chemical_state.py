import pytest
from workflow.chemical_state import ChemicalAtom, SelectedMolecularState
from workflow.acpype_command import build_acpype_command
from workflow.errors import ConfigurationError

@pytest.mark.parametrize("atom", [
    ChemicalAtom(True), ChemicalAtom(6.0), ChemicalAtom(119),
    ChemicalAtom(6, formal_charge=0.5), ChemicalAtom(6, formal_charge=True),
    ChemicalAtom(6, isotope=-1), ChemicalAtom(6, hydrogen_count=-1),
    "C", None,
])
def test_invalid_atom_is_rejected_before_command(atom):
    state = SelectedMolecularState("invalid", (atom,))
    with pytest.raises(ConfigurationError, match="MOLECULAR_STATE_UNRESOLVED"):
        build_acpype_command("acpype", "LIG", state)

def test_non_state_input_is_configuration_error():
    with pytest.raises(ConfigurationError, match="MOLECULAR_STATE_UNRESOLVED"):
        build_acpype_command("acpype", "LIG", None)

@pytest.mark.parametrize("multiplicity", [True, 1.0, "1", None, 0, -1])
def test_invalid_state_multiplicity_is_rejected(multiplicity):
    state = SelectedMolecularState("invalid", (ChemicalAtom(8),), multiplicity=multiplicity)
    with pytest.raises(ConfigurationError, match="MULTIPLICITY_UNRESOLVED"):
        build_acpype_command("acpype", "LIG", state)

def test_unexpanded_hydrogens_cannot_silently_change_electron_count():
    state = SelectedMolecularState("methane", (ChemicalAtom(6, hydrogen_count=4),))
    with pytest.raises(ConfigurationError, match="EXPLICIT_HYDROGEN_STATE_REQUIRED"):
        build_acpype_command("acpype", "LIG", state)

@pytest.mark.parametrize("bonds", [((0, 2, 1),), ((0, 0, 1),), ((0, 1, 0),), ((0, 1, 1), (1, 0, 1)), ((0, 1),)])
def test_malformed_bond_graph_is_rejected(bonds):
    state = SelectedMolecularState("bad-graph", (ChemicalAtom(6), ChemicalAtom(8)), bonds=bonds)
    with pytest.raises(ConfigurationError, match="MOLECULAR_STATE_UNRESOLVED"):
        build_acpype_command("acpype", "LIG", state)

def test_charge_and_electron_count_derive_from_state():
    state = SelectedMolecularState("anion", (ChemicalAtom(6), ChemicalAtom(8, -1)))
    assert state.net_formal_charge == -1 and state.electron_count == 15

def test_l01_odd_electron_singlet_blocked_before_acpype():
    state = SelectedMolecularState("l01", (ChemicalAtom(6), ChemicalAtom(8, -1)))
    with pytest.raises(ConfigurationError, match="ELECTRON_MULTIPLICITY_PARITY_MISMATCH"):
        build_acpype_command("acpype", "L01", state, multiplicity=1)

def test_valid_cation_command_uses_state_charge():
    state = SelectedMolecularState("cation", (ChemicalAtom(7, 1), ChemicalAtom(1), ChemicalAtom(1), ChemicalAtom(1), ChemicalAtom(1)))
    assert build_acpype_command("acpype", "NH4", state, multiplicity=1)[-4:] == ["-n", "1", "-m", "1"]
