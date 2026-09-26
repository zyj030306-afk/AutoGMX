"""V4 spec sections 49-51: ordinary ligand errors must not get Fe/MCPB advice,
while genuine P450/MCPB/QM errors must still get it.
"""
import pytest

from workflow.diagnostics import diagnose

_MCPB_MARKERS = ("Fe 氧化态", "轴向配体", "QM 区", "MCPB")


def _causes(message):
    return [item["cause"] for item in diagnose(message)]


def _suggestions(message):
    return " ".join(item["suggestion"] for item in diagnose(message))


ORDINARY_LIGAND_ERRORS = {
    "parity": (
        "Traceback (most recent call last):\n"
        '  File "workflow/ligand.py", line 897, in _run_acpype_via_wsl\n'
        "    _validate_mol2_electronic_parity(mol2, int(net_charge), multiplicity)\n"
        "ConfigurationError: ELECTRON_MULTIPLICITY_PARITY_MISMATCH: MOL2 contains 127 "
        "electrons at charge -1; multiplicity 1 is incompatible. Select a valid "
        "molecular state before ACPYPE."
    ),
    "open_shell": (
        "ConfigurationError: OPEN_SHELL_CANDIDATE: candidate encodes 1 radical "
        "electron(s); the standard automatic route does not approve open-shell "
        "parameterization"
    ),
    "odd_electrons": "ConfigurationError: ODD_ELECTRON_COUNT: candidate has 127 electrons",
    "manual_mismatch": (
        "ConfigurationError: MANUAL_CHARGE_DISAGREES_WITH_CANDIDATE_GRAPH: requested "
        "+2 e but the Open Babel/RDKit candidate is -1 e."
    ),
    "continuity": (
        "ConfigurationError: STATE_CONTINUITY_FAIL: ACPYPE ITP charge 0.000 != "
        "resolved state charge -1"
    ),
    "post_normalization": (
        "ConfigurationError: POST_NORMALIZATION_CHEMICAL_STATE_MISMATCH: normalized "
        "MOL2 nuclear composition differs from selected state"
    ),
    "unresolved_state": "ConfigurationError: MOLECULAR_STATE_UNRESOLVED",
    "rdkit_missing": (
        "DependencyError: LIGAND_STATE_RDKIT_UNAVAILABLE: automatic ligand "
        "chemical-state resolution needs RDKit."
    ),
}


@pytest.mark.parametrize("name", sorted(ORDINARY_LIGAND_ERRORS))
def test_ordinary_ligand_errors_never_suggest_mcpb(name):
    message = ORDINARY_LIGAND_ERRORS[name]
    text = _suggestions(message)
    for marker in _MCPB_MARKERS:
        assert marker not in text, f"{name} leaked MCPB advice: {marker!r}"
    assert "QM 电荷或自旋多重度与已确认化学状态冲突" not in _causes(message)


def test_ordinary_ligand_errors_have_a_specific_rule_not_the_generic_fallback():
    for name, message in ORDINARY_LIGAND_ERRORS.items():
        causes = _causes(message)
        assert causes, name
        assert causes[0] != "未匹配到已知模式的错误", name


def test_parity_rule_points_at_protonation_and_hydrogens():
    text = _suggestions(ORDINARY_LIGAND_ERRORS["parity"])
    assert "质子化" in text
    assert "显式氢" in text
    assert "净电荷" in text


QM_ERRORS = [
    "MCPB.py charge/multiplicity mismatch in small_fc",
    "QM 区总电荷与多重度不一致",
    "heme QM/MM charge multiplicity conflict",
    "qm_charge 与 qm_multiplicity 组合不合法",
]


@pytest.mark.parametrize("message", QM_ERRORS)
def test_genuine_qm_context_still_gets_mcpb_advice(message):
    text = _suggestions(message)
    assert "Fe 氧化态" in text
    assert "QM" in text


def test_qm_rule_requires_real_qm_context():
    # Same words, ordinary ligand context: the QM rule must not fire.
    plain = "charge multiplicity mismatch while running acpype for ligand L01"
    assert "QM 电荷或自旋多重度与已确认化学状态冲突" not in _causes(plain)
