"""Source-level component identity/publication regressions (not GROMACS)."""
import json
from pathlib import Path

import pytest

from test_parameter_manifest import _config
from test_solvent_autoparam_v055 import MockRunner
from workflow.cosolvent import prepare_organic_solvent
from workflow.errors import ValidationError
from workflow.solution_package import verify_solution_manifest
from workflow.topology import _prepare_solution_components, install_molecules_in_topology
from workflow.molecular_ions import prepare_molecular_ion
from workflow.ligand import LigandFiles
from test_methanol_nh4cl_combined_v5 import combined_config


def test_component_specific_stem_has_neutral_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    config = _config()
    files = prepare_organic_solvent(config, tmp_path, MockRunner(), file_stem="dmso_001")
    manifest = verify_solution_manifest(tmp_path / "parameter_manifest.json",
                                        config["environment"]["solution"],
                                        itp=files.itp, gro=files.gro)
    assert manifest["formal_charge"] == 0
    assert manifest["molecule_type_name"] == files.molecule_name
    assert manifest["residue_name"] == files.residue_name
    assert manifest["component_id"]


def test_manifest_identity_tamper_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    config = _config()
    files = prepare_organic_solvent(config, tmp_path, MockRunner())
    path = tmp_path / "parameter_manifest.json"
    manifest = json.loads(path.read_text())
    manifest["formal_charge"] = 1
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValidationError, match="IDENTITY_MISMATCH"):
        verify_solution_manifest(path, config["environment"]["solution"],
                                 itp=files.itp, gro=files.gro)


def test_other_component_cannot_overwrite_package(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    config = _config()
    files = prepare_organic_solvent(config, tmp_path, MockRunner())
    before = {p: p.read_bytes() for p in (files.itp, files.gro, tmp_path / "parameter_manifest.json")}
    config["environment"]["solution"].update(component="methanol", smiles="CO")
    with pytest.raises(ValidationError, match="COLLISION"):
        prepare_organic_solvent(config, tmp_path, MockRunner())
    assert all(p.read_bytes() == contents for p, contents in before.items())


def test_methanol_moh_leaves_protein_met_untouched(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    protein = tmp_path / "protein.gro"
    protein.write_text("protein Methionine MET must remain MET\n")
    config = _config()
    config["environment"]["solution"].update(component="methanol", smiles="CO")
    files = prepare_organic_solvent(config, tmp_path / "methanol", MockRunner(), file_stem="methanol")
    manifest = json.loads((files.itp.parent / "parameter_manifest.json").read_text())
    assert (files.molecule_name, files.residue_name) == ("METHANOL", "MOH")
    assert manifest["component_id"] == "methanol"
    assert protein.read_text() == "protein Methionine MET must remain MET\n"


@pytest.mark.parametrize("salt,species,component", [
    ("NH4Cl", "NH4+", "ammonium"), ("Tris-HCl", "HTris+", "tris_protonated"),
])
def test_multiple_components_have_independent_identity(tmp_path, monkeypatch, salt, species, component):
    config = combined_config()
    config["forcefield"]["protein"] = "amber14sb"
    config["environment"]["salts"]["items"][0]["salt"] = salt
    config["environment"]["ions"]["preferred_positive_counterion"] = species
    # Mock the external generator only; exercise private staging, validation,
    # publication, canonical naming and topology metadata production.
    def generate(smiles, output_dir, runner, *, file_stem, molecule_basename, net_charge, config):
        basename = "MET" if net_charge == 0 else "ION"
        itp, gro = output_dir / f"{file_stem}.itp", output_dir / f"{file_stem}.gro"
        itp.write_text(f"[ moleculetype ]\n{basename} 3\n[ atoms ]\n1 c3 1 {basename} C1 1 {net_charge} 12\n")
        gro.write_text(f"fixture\n1\n{1:5}{basename:<5}{'C1':>5}{1:5}{0:8.3f}{0:8.3f}{0:8.3f}\n1 1 1\n")
    monkeypatch.setattr("workflow.cosolvent.generate_gaff2_topology_from_smiles", generate)
    monkeypatch.setattr("workflow.molecular_ions.generate_gaff2_topology_from_smiles", generate)
    files, records = _prepare_solution_components(config, tmp_path / "02_topology", object())
    assert len({file.itp.parent for file in files}) == 2
    assert len({record["parameter_manifest"] for record in records}) == 2
    assert {record["component_id"] for record in records} == {"methanol", component}
    assert records[0]["residue_name"] == "MOH"
    if salt == "Tris-HCl":
        assert (records[1]["molecule_name"], records[1]["residue_name"]) == ("TRIS_H", "TRH")
    for file in files:
        manifest = json.loads((file.itp.parent / "parameter_manifest.json").read_text())
        assert manifest["files"]["itp_sha256"]
        assert manifest["molecular_species"] in {"methanol", species}


def test_consolidated_atomtypes_keep_manifest_verifiable(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    config = _config()
    files = prepare_organic_solvent(config, tmp_path / "dmso", MockRunner())
    # Add a valid generated atomtype before installation and update the
    # source-package hash, as the real ACPYPE publication does.
    import hashlib
    files.itp.write_text("[ atomtypes ]\nc3 12.0 0.0 A 0.3 0.2\n" + files.itp.read_text())
    manifest_path = files.itp.parent / "parameter_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["files"]["itp_sha256"] = hashlib.sha256(files.itp.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    topol = tmp_path / "topol.top"
    topol.write_text('#include "amber14sb.ff/forcefield.itp"\n[ system ]\ntest\n[ molecules ]\n')
    install_molecules_in_topology(topol, [(files, 0)])
    installed = verify_solution_manifest(manifest_path, config["environment"]["solution"],
                                         itp=files.itp, gro=files.gro)
    assert installed["source_files"]["itp_sha256"] != installed["files"]["itp_sha256"]
    (tmp_path / "ligand_atomtypes.itp").write_text("changed parameters")
    with pytest.raises(ValidationError, match="relocated"):
        verify_solution_manifest(manifest_path, config["environment"]["solution"],
                                 itp=files.itp, gro=files.gro)


@pytest.mark.parametrize("stage", ["topology", "system"])
def test_build_transaction_exists_before_output_and_records_failure(tmp_path, monkeypatch, stage):
    import workflow.topology as topology
    import workflow.system_builder as system
    def fail(*args, **kwargs):
        records = list((tmp_path / ".autogmx" / "transactions").glob("*.json"))
        assert len(records) == 1
        assert json.loads(records[0].read_text())["state"] == "RUNNING"
        raise RuntimeError("injected pre-output failure")
    if stage == "topology":
        monkeypatch.setattr(topology, "_build_topology_impl", fail)
        call = lambda: topology.build_topology(tmp_path / "clean.pdb", [], {}, tmp_path / "02_topology",
                                               tmp_path / "reports", object(), "gmx")
    else:
        monkeypatch.setattr(system, "_build_system_impl", fail)
        call = lambda: system.build_system(tmp_path, {}, object(), "gmx", object())
    with pytest.raises(RuntimeError, match="injected"):
        call()
    records = list((tmp_path / ".autogmx" / "transactions").glob("*.json"))
    assert json.loads(records[0].read_text())["state"] == "FAILED"


def test_system_summary_has_identity_execution_and_separate_ledgers(tmp_path):
    from test_solution_multi_component_builder_v5 import _setup, _FakeGmx
    from workflow.checkpoint import CheckpointStore
    from workflow.system_builder import build_system
    from workflow.scientific_identity import validate_scientific_identity
    config = combined_config()
    config["simulation"] = {"temperature_K": 300}
    config["box"] = {"distance_nm": 1.0, "type": "cubic"}
    root = _setup(tmp_path)
    summary = build_system(root, config, _FakeGmx(root), "gmx", CheckpointStore(root, config))["summary"]
    assert validate_scientific_identity(summary["scientific_identity"])[0]
    assert validate_scientific_identity(summary["artifact_scientific_identity"])[0]
    assert summary["ion_categories"]["bulk_salt"]["formula_units"]["NH4Cl"] > 0
    assert "neutralization" in summary["ion_categories"]
    assert summary["solution_recipe"]["salts"]["items"][0]["salt"] == "NH4Cl"
    journals = list((root / ".autogmx" / "transactions").glob("*.json"))
    assert json.loads(journals[0].read_text())["state"] == "COMMITTED"


def test_solution_normalization_error_is_never_a_matching_identity(monkeypatch):
    from workflow.scientific_identity import topology_scientific_identity, compare_scientific_identities
    def fail(config):
        raise ValidationError("injected unresolved recipe")
    monkeypatch.setattr("workflow.solution_schema.normalize_solution_recipe", fail)
    identity = topology_scientific_identity({})
    assert compare_scientific_identities(identity, identity) == "UNRESOLVED_DIFFERENCE"
