from workflow.p450.models import P450RedoxInputModel, P450CatalyticState
from workflow.p450.state_registry import P450StateRegistry


def test_legacy_h2o2_source_migrates_to_oxidant():
    model = P450RedoxInputModel.from_dict({"electron_source_model": "H2O2_PTYPE_PEROXYGENASE"})
    assert model.electron_donor.kind == "NONE"
    assert model.oxidant_source.kind == "HYDROGEN_PEROXIDE"


def test_redox_models_round_trip():
    model = P450RedoxInputModel.from_dict({
        "electron_donor": {"kind": "CPR", "confirmed": True},
        "oxidant_source": {"kind": "MOLECULAR_OXYGEN", "confirmed": True},
    })
    assert P450RedoxInputModel.from_dict(model.to_dict()) == model


def test_compound_i_requires_explicit_oxygen_electronic_state():
    issues = P450StateRegistry.validate(P450StateRegistry.get("COMPOUND_I"))
    assert any(item["code"] == "P450_STATE_UNCONFIRMED" for item in issues)


def test_validated_ferric_state_has_no_missing_fields():
    state = P450CatalyticState(
        "FERRIC_RESTING", "Fe3+", "high", 6, 6, "cysteinate", "water", None,
        None, "validated-template", True,
    )
    assert P450StateRegistry.validate(state) == []
