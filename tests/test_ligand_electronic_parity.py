import pytest
from workflow.errors import ConfigurationError
from workflow.ligand import _validate_mol2_electronic_parity
from workflow.chemical_state import ChemicalAtom, SelectedMolecularState

@pytest.mark.parametrize("elements", [["N", "H", "H"], ["C", "H", "H", "H", "H", "H"], ["N", "H", "H", "H", "H", "H", "H"]])
def test_even_parity_cannot_hide_changed_nuclei(tmp_path, elements):
    state = SelectedMolecularState("ammonium", (ChemicalAtom(7, 1),) + (ChemicalAtom(1),) * 4)
    path = tmp_path / "changed.mol2"
    path.write_text(f"@<TRIPOS>MOLECULE\nX\n{len(elements)} 0 1\n@<TRIPOS>ATOM\n" +
                    "\n".join(f"{i} A{i} 0 0 0 {element} 1 X 0" for i, element in enumerate(elements, 1)))
    # All three changes still pass the old electron-parity gate.
    _validate_mol2_electronic_parity(path, 1)
    with pytest.raises(ConfigurationError, match="POST_NORMALIZATION_CHEMICAL_STATE_MISMATCH"):
        _validate_mol2_electronic_parity(path, 1, selected_state=state)

def test_reordered_nuclei_are_not_a_composition_mismatch(tmp_path):
    state = SelectedMolecularState("ammonium", (ChemicalAtom(7, 1),) + (ChemicalAtom(1),) * 4)
    path = tmp_path / "reordered.mol2"
    elements = ["H", "H", "N", "H", "H"]
    path.write_text("@<TRIPOS>MOLECULE\nX\n5 0 1\n@<TRIPOS>ATOM\n" +
                    "\n".join(f"{i} A{i} 0 0 0 {element} 1 X 0" for i, element in enumerate(elements, 1)))
    _validate_mol2_electronic_parity(path, 1, selected_state=state)
    with pytest.raises(ConfigurationError, match="POST_NORMALIZATION_CHEMICAL_STATE_MISMATCH"):
        _validate_mol2_electronic_parity(path, -1, selected_state=state)

def test_odd_electron_singlet_is_blocked_before_acpype(tmp_path):
    mol2 = tmp_path / "l01.mol2"
    mol2.write_text("@<TRIPOS>MOLECULE\nL01\n2 1 0 0 0\n\n@<TRIPOS>ATOM\n1 C1 0 0 0 C 1 L01 0\n2 O1 1 0 0 O 1 L01 0\n@<TRIPOS>BOND\n1 1 2 1\n")
    with pytest.raises(ConfigurationError, match="ELECTRON_MULTIPLICITY_PARITY_MISMATCH"):
        _validate_mol2_electronic_parity(mol2, -1, 1)

def test_even_electron_singlet_is_allowed(tmp_path):
    mol2 = tmp_path / "neutral.mol2"
    mol2.write_text("@<TRIPOS>MOLECULE\nN\n2 1 0 0 0\n\n@<TRIPOS>ATOM\n1 C1 0 0 0 C 1 N 0\n2 O1 1 0 0 O 1 N 0\n@<TRIPOS>BOND\n1 1 2 1\n")
    _validate_mol2_electronic_parity(mol2, 0, 1)


@pytest.mark.parametrize("atom_type,name,charge,pattern", [
    ("N.3", "carbon_named", 0, "PARITY_MISMATCH"),
    ("Fe", "C1", 0, "ELECTRON_COUNT_UNRESOLVED"),
    ("Du", "O1", 0, "ELECTRON_COUNT_UNRESOLVED"),
])
def test_no_name_guess_or_single_atom_bypass(tmp_path, atom_type, name, charge, pattern):
    path = tmp_path / "one.mol2"
    path.write_text(f"@<TRIPOS>MOLECULE\none\n1 0 1\n@<TRIPOS>ATOM\n1 {name} 0 0 0 {atom_type} 1 ONE 0\n")
    with pytest.raises(ConfigurationError, match=pattern):
        _validate_mol2_electronic_parity(path, charge)


def test_exact_127_electron_regression(tmp_path):
    path = tmp_path / "l01.mol2"
    atoms = ["C"] * 20 + ["H"] * 6
    path.write_text("@<TRIPOS>MOLECULE\nL01\n26 0 1\n@<TRIPOS>ATOM\n" +
                    "\n".join(f"{i} atom{i} 0 0 0 {element} 1 L01 0"
                              for i, element in enumerate(atoms, 1)))
    with pytest.raises(ConfigurationError, match="127 electrons"):
        _validate_mol2_electronic_parity(path, -1)
    with pytest.raises(ConfigurationError, match="OPEN_SHELL_REQUIRES_EXPERT_REVIEW"):
        _validate_mol2_electronic_parity(path, -1, 2)
