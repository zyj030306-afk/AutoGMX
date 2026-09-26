from workflow.p450.models import P450ElectronDonorModel, P450OxidantSourceModel, P450RedoxInputModel
from workflow.p450.validators import MechanismRedoxConsistencyValidator

def redox(donor, oxidant, *, shunt=False):
    return P450RedoxInputModel(P450ElectronDonorModel(donor, confirmed=True), P450OxidantSourceModel(oxidant, confirmed=True), peroxide_shunt=shunt)

def test_classical_monooxygenase_is_compatible():
    assert MechanismRedoxConsistencyValidator.validate("CONVENTIONAL_MONOOXYGENASE", redox("CPR", "MOLECULAR_OXYGEN"), "FIXED_STATE") == []

def test_peroxygenase_uses_peroxide_without_donor():
    assert MechanismRedoxConsistencyValidator.validate("PEROXYGENASE", redox("NONE", "HYDROGEN_PEROXIDE"), "FIXED_STATE") == []

def test_peroxide_shunt_is_explicit_override():
    assert MechanismRedoxConsistencyValidator.validate("CONVENTIONAL_MONOOXYGENASE", redox("CPR", "HYDROGEN_PEROXIDE", shunt=True), "FIXED_STATE") == []

def test_unconfirmed_inputs_are_blocked():
    value = P450RedoxInputModel(P450ElectronDonorModel("CPR"), P450OxidantSourceModel("MOLECULAR_OXYGEN"))
    assert MechanismRedoxConsistencyValidator.validate("CONVENTIONAL_MONOOXYGENASE", value, "FIXED_STATE")[0].code == "REDOX_INPUT_UNRESOLVED"

def test_incompatible_classical_combination_is_blocked():
    issues = MechanismRedoxConsistencyValidator.validate("PEROXYGENASE", redox("CPR", "MOLECULAR_OXYGEN"), "FIXED_STATE")
    assert issues[0].code in {"MECHANISM_REDOX_INCONSISTENT", "ATYPICAL_REQUIRES_CONFIRMATION"}
