from workflow.p450.architecture_lint import CoreArchitectureLint
from workflow.p450.routing import ParameterRoutingValidator, PresetMergeValidator

def test_preset_cannot_override_confirmed_state():
    merged, issues = PresetMergeValidator.merge({"catalytic_state": "FERRIC_RESTING"}, {"catalytic_state": "COMPOUND_I", "family": "CYP152"})
    assert merged["catalytic_state"] == "FERRIC_RESTING"
    assert issues[0].code == "PRESET_OVERRIDE_CONFLICT"

def test_parameter_routing_uses_state_not_family():
    route, issues = ParameterRoutingValidator.route({"catalytic_state": "FERRIC_RESTING", "coordination_number": 5, "proximal_ligand": "cysteinate", "parameter_source": "validated"}, {"shared": {"state": "FERRIC_RESTING", "coordination_number": 5, "proximal_ligand": "cysteinate"}})
    assert route == "shared" and not issues

def test_core_lint_rejects_family_literal():
    assert CoreArchitectureLint.scan_text('family = "CYP153"')[0]["code"] == "CORE_FAMILY_LEAKAGE"

def test_core_lint_allows_generic_core():
    assert CoreArchitectureLint.scan_text('mechanism = "PEROXYGENASE"') == []
