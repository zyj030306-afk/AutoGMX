import pytest

from workflow import ligand
from workflow.errors import ConfigurationError
from workflow.topology import _ligand_state_mode


@pytest.mark.parametrize("charge", [-1, 0, 1])
def test_legacy_charge_keeps_manual_intent(charge):
    assert _ligand_state_mode({"net_charge": charge}) == ("legacy_manual", charge)


def test_explicit_auto_is_not_changed_by_old_charge():
    assert _ligand_state_mode({"ligand_state_mode": "auto", "net_charge": -1}) == ("auto", -1)


@pytest.mark.parametrize("charge", [None, True, 1.5, "-1", [], {}])
@pytest.mark.parametrize("mode", ["manual", "legacy_manual"])
def test_invalid_manual_request_blocks_before_external_tools(tmp_path, monkeypatch, charge, mode):
    def forbidden(*args, **kwargs):
        pytest.fail("conversion must not run before request validation")
    monkeypatch.setattr(ligand, "_obabel_candidate_smiles", forbidden)
    with pytest.raises(ConfigurationError, match="MANUAL_FORMAL_CHARGE_REQUIRED"):
        ligand.resolve_ligand_candidate_state(tmp_path / "x.pdb", tmp_path, object(),
            molecule_basename="L01", requested_mode=mode, requested_charge=charge)
    with pytest.raises(ConfigurationError, match="MANUAL_FORMAL_CHARGE_REQUIRED"):
        _ligand_state_mode({"ligand_state_mode": mode, "net_charge": charge})


def test_explicit_override_has_priority_over_legacy_charge():
    assert _ligand_state_mode({"net_charge_override": 0, "net_charge": -1}) == ("legacy_manual", 0)
