import hashlib
import pytest
from workflow.chemical_source import SourceChemicalRecord
from workflow.route_decision import classify_route
from workflow.runtime_capabilities import RuntimeCapabilityRegistry, CapabilityStatus, can_start_task
from workflow.topology_compatibility import validate_topology_integration


def test_source_hash_is_file_content_not_state_confirmation(tmp_path):
    path = tmp_path / "source.sdf"
    path.write_bytes(b"raw source only")
    record = SourceChemicalRecord.from_path("sdf", path)
    assert record.source_hash == hashlib.sha256(b"raw source only").hexdigest()


def test_unknown_task_and_malformed_requirements_are_denied():
    registry = RuntimeCapabilityRegistry()
    assert not can_start_task(registry, "unknown")
    assert not can_start_task(registry, "unknown", {"other": ()})
    assert not can_start_task(registry, "parameterize", {"parameterize": None})


def test_only_required_capability_controls_start():
    registry = RuntimeCapabilityRegistry()
    requirements = {"parameterize": ("ACPYPE_GAFF2",), "save": ()}
    assert can_start_task(registry, "save", requirements)
    assert not can_start_task(registry, "parameterize", requirements)
    registry.capabilities["ACPYPE_GAFF2"] = CapabilityStatus.READY
    assert can_start_task(registry, "parameterize", requirements)
    assert registry.status("GROMACS") == CapabilityStatus.UNKNOWN


@pytest.mark.parametrize("flag", ["metal", "covalent", "modified_residue", "open_shell"])
def test_special_route_blocks_ordinary_parameters(flag):
    assert classify_route(**{flag: True}).status == "BLOCKED"


@pytest.mark.parametrize("text,expected", [
    ("[ defaults ]\n1 2 yes 0.5 0.8333\n", []),
    ("[ defaults ]\n[defaults]\n", ["TOPOLOGY_DEFAULTS_CONFLICT"]),
    ('#include "amber.ff/forcefield.itp"\n', ["TOPOLOGY_PREPROCESSING_REQUIRED"]),
])
def test_preprocessed_topology_contract(tmp_path, text, expected):
    path = tmp_path / "system.top"
    path.write_text(text)
    assert validate_topology_integration(path) == expected


def test_structure_generator_passes_charge_to_parity_guard(tmp_path, monkeypatch):
    from workflow import ligand
    from test_solvent_autoparam_v055 import MockRunner
    source = tmp_path / "source.sdf"
    source.write_text("input fixture")
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    observed = []
    monkeypatch.setattr(ligand, "_validate_mol2_electronic_parity",
                        lambda path, charge, *args, **kwargs: observed.append((path.name, charge)))
    ligand.generate_gaff2_topology_from_structure(
        source, tmp_path, MockRunner(), file_stem="ligand",
        molecule_basename="L01", net_charge=-1,
        config={"execution": {"ligand_backend": "windows"}})
    assert observed == [("ligand_from_structure.mol2", -1)]
