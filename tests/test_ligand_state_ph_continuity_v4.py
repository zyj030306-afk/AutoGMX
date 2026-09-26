from dataclasses import replace
from types import SimpleNamespace

import pytest

from workflow import ligand, topology
from workflow.chemical_state import ChemicalAtom, SelectedMolecularState


@pytest.mark.parametrize("requested,environment,expected", [(0, 7.4, "0"), (2.0, 7.4, "2.0"), (None, 0, "0"), (None, None, "7.4")])
def test_resolver_ph_priority_preserves_zero(tmp_path, monkeypatch, requested, environment, expected):
    observed = []
    monkeypatch.setattr(ligand, "resolve_ligand_candidate_state", lambda *a, **kw: observed.append(kw["ph"]))
    topology._resolve_ligand_state_for_build(
        tmp_path / "ligand.pdb", tmp_path,
        {"ligand_preparation_ph": requested}, {"environment": {"ph": environment}},
        object(), molecule_basename="L01", number=1,
    )
    assert observed == [expected]


@pytest.mark.parametrize("target_ph", [0.0, 2.0])
def test_preparation_uses_resolved_ph_not_environment(tmp_path, monkeypatch, target_ph):
    state = SelectedMolecularState("oxygen", (ChemicalAtom(8),), target_ph=target_ph)
    observed = []
    monkeypatch.setattr(ligand.wsl_backend, "should_use_wsl_for_ligand", lambda config: True)
    monkeypatch.setattr(ligand.wsl_backend, "ligand_backend_mode", lambda config: "wsl")
    monkeypatch.setattr(ligand, "_resolve_wsl_ligand_settings", lambda config: object())
    monkeypatch.setattr(ligand, "_run_acpype_via_wsl", lambda *a, **kw: observed.append(kw))
    monkeypatch.setattr(ligand, "_collect_acpype_outputs", lambda *a, **kw: (tmp_path / "x.itp", tmp_path / "x.gro"))
    monkeypatch.setattr(ligand, "validate_ligand_files", lambda *a: SimpleNamespace(net_charge=0.0))
    ligand.prepare_ligand(tmp_path / "x.pdb",
        {"forcefield": {"protein": "amber99sb-ildn"}, "environment": {"ph": 7.4}},
        tmp_path, object(), ligand_config={"parameterization": "acpype"}, selected_state=state)
    assert observed[0]["ph"] == str(target_ph)
    assert observed[0]["selected_state"] is state
