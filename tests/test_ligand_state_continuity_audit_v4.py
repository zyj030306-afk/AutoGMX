"""The state-continuity audit must report FAIL when any link disagrees."""
from workflow.chemical_state import ChemicalAtom, SelectedMolecularState
from workflow.topology import _build_state_continuity_audit


def _state(charge: int, state_id: str = "anion") -> SelectedMolecularState:
    atoms = (ChemicalAtom(6, charge),) + (ChemicalAtom(1),) * (6 - charge)
    return SelectedMolecularState(state_id, atoms)


def test_all_links_match_reports_pass():
    state = _state(-1)
    audit = _build_state_continuity_audit(
        [{
            "component_id": "L01", "component_label": "ligand",
            "net_charge": -1.0, "chemical_state_fingerprint": state.fingerprint(),
        }],
        [{"component_id": "L01", "net_charge_e": -1.0}],
        {"L01": state},
    )
    assert audit["status"] == "PASS"
    assert audit["ligands"][0]["fingerprint_matches"] is True


def test_fingerprint_mismatch_reports_fail():
    state = _state(-1)
    audit = _build_state_continuity_audit(
        [{
            "component_id": "L01", "component_label": "ligand",
            "net_charge": -1.0, "chemical_state_fingerprint": "stale",
        }],
        [{"component_id": "L01", "net_charge_e": -1.0}],
        {"L01": state},
    )
    assert audit["status"] == "FAIL"
    assert audit["ligands"][0]["fingerprint_matches"] is False


def test_charge_drift_to_topology_reports_fail():
    state = _state(-1)
    audit = _build_state_continuity_audit(
        [{
            "component_id": "L01", "component_label": "ligand",
            "net_charge": -1.0, "chemical_state_fingerprint": state.fingerprint(),
        }],
        [{"component_id": "L01", "net_charge_e": 0.0}],
        {"L01": state},
    )
    assert audit["status"] == "FAIL"


def test_imported_ligand_without_state_is_not_applicable():
    audit = _build_state_continuity_audit(
        [{"component_id": "L01", "net_charge": -1.0, "chemical_state_fingerprint": None}],
        [{"component_id": "L01", "net_charge_e": -1.0}],
        {},
    )
    assert audit["status"] == "PASS"
    assert audit["ligands"][0]["status"] == "NOT_APPLICABLE"
