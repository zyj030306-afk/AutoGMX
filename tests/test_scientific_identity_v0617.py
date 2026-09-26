from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from workflow.checkpoint import CheckpointStore
from workflow.scientific_identity import (
    IDENTITY_DIFFERENT,
    IDENTITY_MATCH,
    IDENTITY_UNKNOWN,
    IDENTITY_UNRESOLVED,
    compare_scientific_identities,
    md_input_scientific_identity,
    system_scientific_identity,
    topology_scientific_identity,
)


def _config(tmp_path: Path) -> dict:
    structure = tmp_path / "input.pdb"
    ligand_itp = tmp_path / "ligand.itp"
    ligand_gro = tmp_path / "ligand.gro"
    methanol_itp = tmp_path / "methanol.itp"
    structure.write_text("ATOM\n", encoding="utf-8")
    ligand_itp.write_text("[ moleculetype ]\nL01 3\n", encoding="utf-8")
    ligand_gro.write_text("ligand\n", encoding="utf-8")
    methanol_itp.write_text("[ moleculetype ]\nMETHANOL 3\n", encoding="utf-8")
    return {
        "project": {"input_structure": str(structure), "output_directory": str(tmp_path)},
        "components": {
            "selected": ["protein_1", "ligand_1"],
            "proteins": ["protein_1"], "ligands": ["ligand_1"],
            "primary_ligand": "ligand_1", "mode": "protein-ligand",
        },
        "forcefield": {
            "protein": "amber14sb", "water": "tip3p", "ligand": "gaff2",
            "ligand_charge_method": "am1-bcc",
        },
        "ligand": {
            "parameterization": "import", "forcefield_family": "amber",
            "residue_name": "L01", "net_charge": 0,
            "ligand_state_mode": "manual", "state_fingerprint": "state-a",
            "itp": str(ligand_itp), "gro": str(ligand_gro),
        },
        "environment": {
            "ph": 7.4,
            "protonation": {"method": "fixed"},
            "solvents": {
                "schema_version": 1,
                "base": {"species": "water", "model": "tip3p"},
                "composition_basis": "percent_vv",
                "cosolvents": [{
                    "id": "methanol", "species": "Methanol",
                    "target": {"value": 5.0, "unit": "percent_vv"},
                    "parameter_status": "reviewed",
                    "topology_reference": str(methanol_itp),
                }],
            },
            "buffers": {"schema_version": 1, "items": []},
            "salts": {"schema_version": 1, "items": [{
                "id": "bulk-salt", "salt": "NH4Cl",
                "target": {"value": 150.0, "unit": "mM"},
            }]},
            "ions": {
                "schema_version": 1, "mode": "salts", "direct": [],
                "target_ionic_strength_M": None, "mixture_ratios": {},
                "neutralize": True, "neutralization_strategy": "add_counterions",
                "preferred_positive_counterion": "Na+",
                "preferred_negative_counterion": "Cl-",
            },
        },
        "box": {"type": "dodecahedron", "distance_nm": 1.2},
        "simulation": {"temperature_K": 300, "nvt_time_ps": 1000},
        "workflow": {"template_id": "standard_md", "protocol": {}},
    }


def _digests(config: dict, *, mdp: dict | None = None) -> tuple[str, str, str]:
    topology = topology_scientific_identity(config)
    system = system_scientific_identity(config, topology_identity=topology)
    md = md_input_scientific_identity(
        config, topology_identity=topology, system_identity=system,
        mdp_settings=mdp or {"integrator": "md", "dt": 0.002},
    )
    return topology["digest"], system["digest"], md["digest"]


@pytest.mark.parametrize(
    ("mutation", "changed"),
    [
        (lambda c: c["forcefield"].update(protein="amber99sb-ildn"), (True, True, True)),
        (lambda c: c["forcefield"].update(water="spce"), (True, True, True)),
        (lambda c: c["ligand"].update(state_fingerprint="state-b"), (True, True, True)),
        (lambda c: c["ligand"].update(net_charge=-1), (True, True, True)),
        (
            lambda c: c["environment"]["solvents"]["cosolvents"][0]["target"].update(value=8.0),
            (True, True, True),
        ),
        (lambda c: c["environment"]["salts"]["items"][0].update(salt="Tris-HCl"), (True, True, True)),
        (
            lambda c: c["environment"]["salts"]["items"][0]["target"].update(value=50.0),
            (True, True, True),
        ),
        (lambda c: c["box"].update(distance_nm=1.5), (False, True, True)),
    ],
)
def test_scientific_identity_matrix(tmp_path: Path, mutation, changed) -> None:
    config = _config(tmp_path)
    before = _digests(config)
    updated = deepcopy(config)
    mutation(updated)
    after = _digests(updated)
    assert tuple(left != right for left, right in zip(before, after)) == changed


def test_parameter_file_and_mdp_content_are_scientific_identity(tmp_path: Path) -> None:
    config = _config(tmp_path)
    before = _digests(config)
    Path(config["ligand"]["itp"]).write_text("[ moleculetype ]\nL01 9\n", encoding="utf-8")
    after_parameter_change = _digests(config)
    assert all(left != right for left, right in zip(before, after_parameter_change))

    config = _config(tmp_path)
    base = _digests(config, mdp={"integrator": "md", "dt": 0.002})
    changed = _digests(config, mdp={"integrator": "md", "dt": 0.004})
    assert base[:2] == changed[:2]
    assert base[2] != changed[2]


def test_identity_comparison_is_fail_closed(tmp_path: Path) -> None:
    identity = topology_scientific_identity(_config(tmp_path))
    assert compare_scientific_identities(identity, identity) == IDENTITY_MATCH
    assert compare_scientific_identities(identity, None) == IDENTITY_UNKNOWN
    tampered = deepcopy(identity)
    tampered["payload"]["forcefield"]["protein"] = "tampered"
    assert compare_scientific_identities(identity, tampered) == IDENTITY_UNRESOLVED
    other = topology_scientific_identity({**_config(tmp_path), "forcefield": {"protein": "oplsaa"}})
    assert compare_scientific_identities(identity, other) == IDENTITY_DIFFERENT


def test_forcefield_mismatch_archives_topology_system_tpr_md_and_report_markers(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    store = CheckpointStore(tmp_path, config)
    outputs: dict[str, Path] = {}
    for step in ("structure", "topology", "box", "em_grompp", "em", "nvt_r001", "final_report"):
        output = tmp_path / f"{step}.out"
        output.write_text(step, encoding="utf-8")
        outputs[step] = output
        store.complete(step, [output])

    changed = deepcopy(config)
    changed["forcefield"]["protein"] = "amber99sb-ildn"
    changed_store = CheckpointStore(tmp_path, changed)
    assert not changed_store.is_complete("topology", [outputs["topology"]])

    assert changed_store.marker("structure").is_file()
    for step in ("topology", "box", "em_grompp", "em", "nvt_r001", "final_report"):
        assert not changed_store.marker(step).exists()
        assert outputs[step].is_file(), "scientific outputs must be preserved"
    archives = list((tmp_path / ".checkpoints" / "invalidated").glob("*/invalidation.json"))
    assert len(archives) == 1
    audit = json.loads(archives[0].read_text(encoding="utf-8"))
    assert audit["comparison"] == IDENTITY_DIFFERENT
    assert set(audit["markers"]) == {
        "topology.json", "box.json", "em_grompp.json", "em.json",
        "nvt_r001.json", "final_report.json",
    }
