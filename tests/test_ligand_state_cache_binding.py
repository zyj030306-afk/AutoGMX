"""The resolved chemical state must drive the parameter cache and audit."""
import json
from pathlib import Path

from workflow.chemical_state import ChemicalAtom, SelectedMolecularState
from workflow.components import identify_pdb_components
from workflow.topology import _ligand_parameter_cache_key, build_topology

from test_topology_nonpolymer_v051 import _gro, _itp


def _state(charge: int, state_id: str) -> SelectedMolecularState:
    atoms = (ChemicalAtom(6, charge),) + (ChemicalAtom(1),) * (6 - charge)
    return SelectedMolecularState(state_id, atoms)


def _fixture(tmp_path: Path):
    source = tmp_path / "lig.pdb"
    source.write_text(
        "HETATM    1  C1  L01 A   1       0.000   0.000   0.000  1.00  0.00           C  \n"
        "HETATM    2  C2  L01 A   1       1.000   0.000   0.000  1.00  0.00           C  \nEND\n",
        encoding="utf-8",
    )
    _atoms, selected = identify_pdb_components(source)
    itp, gro = tmp_path / "source.itp", tmp_path / "source.gro"
    _itp(itp, "L01", "L01", -1)
    _gro(gro, "L01")
    ligand_config = {
        "parameterization": "import", "itp": str(itp), "gro": str(gro),
        "prm": None, "net_charge": -1,
    }
    config = {
        "environment": {"ph": 7.4, "protonation": {"manual_overrides": {}, "allow_default_protonation": True}},
        "forcefield": {"protein": "amber99sb-ildn", "water": "tip3p", "ligand": "user-amber"},
        "ligand": ligand_config,
        "ligands": {selected[0].id: ligand_config},
    }
    return source, selected, config


def test_cache_key_changes_with_resolved_state(tmp_path):
    source, _selected, config = _fixture(tmp_path)
    cfg = config["ligand"]
    neutral = _ligand_parameter_cache_key(source, cfg, config, "L01", _state(0, "neutral"))
    anion = _ligand_parameter_cache_key(source, cfg, config, "L01", _state(-1, "anion"))
    same = _ligand_parameter_cache_key(source, cfg, config, "L01", _state(-1, "anion"))
    assert neutral != anion
    assert anion == same
    # Legacy callers without a state keep the previous key shape.
    assert _ligand_parameter_cache_key(source, cfg, config, "L01") == \
        _ligand_parameter_cache_key(source, cfg, config, "L01", None)


def test_cache_key_ignores_state_when_config_charge_already_changes(tmp_path):
    source, _selected, config = _fixture(tmp_path)
    cfg = dict(config["ligand"])
    assert _ligand_parameter_cache_key(source, cfg, config, "L01", _state(0, "neutral")) != \
        _ligand_parameter_cache_key(source, {**cfg, "net_charge": 0}, config, "L01", _state(0, "neutral"))


def test_build_topology_forwards_state_and_records_fingerprint(tmp_path, monkeypatch):
    from workflow import topology

    source, selected, config = _fixture(tmp_path)
    state = _state(-1, "anion")
    captured = []
    real_prepare = topology.prepare_ligand

    def spy(*args, **kwargs):
        captured.append(kwargs.get("selected_state"))
        return real_prepare(*args, **kwargs)

    monkeypatch.setattr(topology, "prepare_ligand", spy)
    result = build_topology(
        source, selected, config, tmp_path / "topology", tmp_path / "reports",
        object(), "unused", resolved_states={selected[0].id: state},
    )
    assert captured == [state]
    audit = json.loads(
        (tmp_path / "reports" / "ligand_parameterization.json").read_text(encoding="utf-8")
    )
    assert audit["ligands"][0]["chemical_state"] == state.fingerprint()
    assert result["component_charges"][0]["net_charge_e"] == -1.0


def test_build_topology_without_state_keeps_config_charge(tmp_path, monkeypatch):
    from workflow import topology

    source, selected, config = _fixture(tmp_path)
    captured = []
    real_prepare = topology.prepare_ligand

    def spy(*args, **kwargs):
        captured.append(kwargs.get("selected_state"))
        return real_prepare(*args, **kwargs)

    monkeypatch.setattr(topology, "prepare_ligand", spy)
    build_topology(
        source, selected, config, tmp_path / "topology", tmp_path / "reports",
        object(), "unused",
    )
    assert captured == [None]
    audit = json.loads(
        (tmp_path / "reports" / "ligand_parameterization.json").read_text(encoding="utf-8")
    )
    assert audit["ligands"][0]["chemical_state"] is None


def _run(tmp_path, source, selected, config, state):
    result = build_topology(
        source, selected, config, tmp_path / "topology", tmp_path / "reports",
        object(), "unused", resolved_states={selected[0].id: state},
    )
    audit = json.loads(
        (tmp_path / "reports" / "ligand_parameterization.json").read_text(encoding="utf-8")
    )
    return audit["ligands"][0]["reused"], result


def test_same_state_reuses_cache_and_new_state_regenerates(tmp_path):
    source, selected, config = _fixture(tmp_path)
    # Same charge, different resolved state identity: only the state
    # fingerprint can distinguish these, so this is a true cache-key test.
    first, _ = _run(tmp_path, source, selected, config, _state(-1, "anion-a"))
    again, _ = _run(tmp_path, source, selected, config, _state(-1, "anion-a"))
    changed, _ = _run(tmp_path, source, selected, config, _state(-1, "anion-b"))
    assert first is False
    assert again is True
    assert changed is False
