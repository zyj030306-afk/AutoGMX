import pytest
from workflow.chemical_state import ChemicalAtom, SelectedMolecularState
from workflow.ligand import generate_gaff2_topology_from_smiles
from workflow.errors import ConfigurationError
from workflow.acpype_command import build_acpype_command

AMMONIUM_ITP = """[ moleculetype ]
L01 3

[ atoms ]
1 N1 1 L01 N1 1 1.0000 14.007
2 H1 1 L01 H1 1 0.0000 1.008
3 H2 1 L01 H2 1 0.0000 1.008
4 H3 1 L01 H3 1 0.0000 1.008
5 H4 1 L01 H4 1 0.0000 1.008
"""

AMMONIUM_GRO = """ammonium
5
    1L01     N1    1   0.000   0.000   0.000
    1L01     H1    1   0.100   0.000   0.000
    1L01     H2    1  -0.100   0.000   0.000
    1L01     H3    1   0.000   0.100   0.000
    1L01     H4    1   0.000  -0.100   0.000
   0.00000   0.00000   0.00000
"""


def _write_itp_gro(directory, itp=AMMONIUM_ITP, gro=AMMONIUM_GRO):
    from pathlib import Path
    directory = Path(directory)
    itp_path = directory / "x.itp"
    gro_path = directory / "x.gro"
    itp_path.write_text(itp, encoding="utf-8")
    gro_path.write_text(gro, encoding="utf-8")
    return itp_path, gro_path


def test_parity_compatible_open_shell_is_not_approved():
    state = SelectedMolecularState("radical", (ChemicalAtom(1),), multiplicity=2)
    with pytest.raises(ConfigurationError, match="OPEN_SHELL_REQUIRES_EXPERT_REVIEW"):
        build_acpype_command("acpype", "RAD", state)

def test_multiplicity_override_cannot_change_selected_state():
    state = SelectedMolecularState("closed", (ChemicalAtom(8),))
    with pytest.raises(ConfigurationError, match="MULTIPLICITY_STATE_MISMATCH"):
        build_acpype_command("acpype", "LIG", state, multiplicity=3)

@pytest.mark.parametrize("backend", ["native", "wsl"])
@pytest.mark.parametrize("hydrogens", [4, 2])
def test_explicit_state_reaches_actual_smiles_command(tmp_path, monkeypatch, backend, hydrogens):
    from types import SimpleNamespace
    from workflow import ligand
    state = SelectedMolecularState("ammonium", (ChemicalAtom(7, 1),) + (ChemicalAtom(1),) * 4)
    monkeypatch.setattr(ligand, "missing_acpype_commands", lambda: [])
    monkeypatch.setattr(ligand.shutil, "which", lambda name: name)
    monkeypatch.setattr(ligand.wsl_backend, "should_use_wsl_for_ligand", lambda config: backend == "wsl")
    monkeypatch.setattr(ligand.wsl_backend, "ligand_backend_mode", lambda config: backend)
    monkeypatch.setattr(ligand, "_resolve_wsl_ligand_settings", lambda config: SimpleNamespace(distribution="test"))
    monkeypatch.setattr(ligand.wsl_backend, "windows_to_wsl_path", lambda path, **kwargs: str(path))
    monkeypatch.setattr(ligand.wsl_backend, "build_wsl_command", lambda argv, *args, **kwargs: ["wsl-test", *argv])
    monkeypatch.setattr(ligand, "normalize_mol2_for_acpype", lambda *args: None)
    gates = []
    real_gate = ligand._validate_mol2_electronic_parity
    def checked_gate(path, q, m=1, **kwargs):
        gates.append((q, m, kwargs.get("selected_state")))
        return real_gate(path, q, m, **kwargs)
    monkeypatch.setattr(ligand, "_validate_mol2_electronic_parity", checked_gate)
    sent = []
    monkeypatch.setattr(ligand, "_run_acpype_with_encoding_retry", lambda command, **kwargs: sent.append(command))
    monkeypatch.setattr(ligand, "_collect_acpype_outputs", lambda *args, **kwargs: _write_itp_gro(tmp_path))
    def convert(*args, **kwargs):
        elements = ["N"] + ["H"] * hydrogens
        kwargs["expected_outputs"][0].write_text(
            f"@<TRIPOS>MOLECULE\nX\n{len(elements)} 0 1\n@<TRIPOS>ATOM\n" +
            "\n".join(f"{i} A{i} 0 0 0 {element} 1 X 0" for i, element in enumerate(elements, 1)))
    runner = SimpleNamespace(run=convert)
    if hydrogens != 4:
        with pytest.raises(ConfigurationError, match="POST_NORMALIZATION_CHEMICAL_STATE_MISMATCH"):
            ligand.generate_gaff2_topology_from_smiles("[NH4+]", tmp_path, runner, file_stem="x", molecule_basename="X", config={}, net_charge=0, selected_state=state)
        assert sent == []
        return
    ligand.generate_gaff2_topology_from_smiles("[NH4+]", tmp_path, runner, file_stem="x", molecule_basename="X", config={}, net_charge=0, selected_state=state)
    assert len(sent) == 1
    command = sent[0]
    assert command[command.index("-n") + 1] == "1"
    assert command[command.index("-m") + 1] == "1"
    assert "-i" in command
    assert gates == [(1, 1, state)]


def test_matching_acpype_charge_passes_state_continuity(tmp_path):
    from workflow import ligand
    state = SelectedMolecularState("ammonium", (ChemicalAtom(7, 1),) + (ChemicalAtom(1),) * 4)
    itp, gro = _write_itp_gro(tmp_path)
    ligand._verify_itp_state_continuity(itp, gro, state)


def test_acpype_charge_drift_breaks_state_continuity(tmp_path):
    from workflow import ligand
    state = SelectedMolecularState("ammonium", (ChemicalAtom(7, 1),) + (ChemicalAtom(1),) * 4)
    itp, gro = _write_itp_gro(tmp_path, itp=AMMONIUM_ITP.replace("1.0000", "0.0000"))
    with pytest.raises(ConfigurationError, match="STATE_CONTINUITY_FAIL"):
        ligand._verify_itp_state_continuity(itp, gro, state)


def test_state_continuity_is_skipped_without_resolved_state(tmp_path):
    from workflow import ligand
    # Legacy callers keep working: no state means no canonical charge to defend.
    ligand._verify_itp_state_continuity(tmp_path / "absent.itp", tmp_path / "absent.gro", None)

def test_smiles_generation_rejects_state_charge_multiplicity_mismatch(tmp_path, monkeypatch):
    state = SelectedMolecularState("odd-anion", (ChemicalAtom(6), ChemicalAtom(8, -1)))
    monkeypatch.setattr("workflow.ligand.shutil.which", lambda name: f"/bin/{name}")
    with pytest.raises(ConfigurationError, match="ELECTRON_MULTIPLICITY_PARITY_MISMATCH"):
        generate_gaff2_topology_from_smiles("CO", tmp_path, object(), file_stem="x", molecule_basename="X", selected_state=state)


def _wire_acpype(monkeypatch, ligand, backend, tmp_path, elements):
    """Route both backends to a fake runner and capture the ACPYPE command."""
    from types import SimpleNamespace
    monkeypatch.setattr(ligand, "missing_acpype_commands", lambda: [])
    monkeypatch.setattr(ligand.shutil, "which", lambda name: name)
    monkeypatch.setattr(ligand.wsl_backend, "should_use_wsl_for_ligand", lambda config: backend == "wsl")
    monkeypatch.setattr(ligand.wsl_backend, "ligand_backend_mode", lambda config: backend)
    monkeypatch.setattr(ligand, "_resolve_wsl_ligand_settings", lambda config: SimpleNamespace(distribution="test"))
    monkeypatch.setattr(ligand.wsl_backend, "windows_to_wsl_path", lambda path, **kwargs: str(path))
    monkeypatch.setattr(ligand.wsl_backend, "build_wsl_command", lambda argv, *a, **k: ["wsl-test", *argv])
    monkeypatch.setattr(ligand, "normalize_mol2_for_acpype", lambda *a: None)
    monkeypatch.setattr(ligand, "_write_obabel_descriptor_record", lambda *a, **k: None)
    monkeypatch.setattr(ligand, "validate_ligand_files", lambda *a, **k: SimpleNamespace(
        itp=tmp_path / "x.itp", gro=tmp_path / "x.gro", prm=None,
        molecule_name="L01", residue_name="L01", atom_count=len(elements), net_charge=1.0))
    monkeypatch.setattr(ligand, "_collect_acpype_outputs", lambda *a, **k: (tmp_path / "x.itp", tmp_path / "x.gro"))
    sent = []
    monkeypatch.setattr(ligand, "_run_acpype_with_encoding_retry", lambda command, **k: sent.append(command))

    def run(*args, **kwargs):
        kwargs["expected_outputs"][0].write_text(
            f"@<TRIPOS>MOLECULE\nX\n{len(elements)} 0 1\n@<TRIPOS>ATOM\n" +
            "\n".join(f"{i} A{i} 0 0 0 {e} 1 X 0" for i, e in enumerate(elements, 1)))

    return SimpleNamespace(run=run), sent


@pytest.mark.parametrize("backend", ["native", "wsl"])
def test_structure_state_overrides_config_charge(tmp_path, monkeypatch, backend):
    from workflow import ligand
    state = SelectedMolecularState("ammonium", (ChemicalAtom(7, 1),) + (ChemicalAtom(1),) * 4)
    structure = tmp_path / "lig.pdb"
    structure.write_text("HETATM    1  N   L01 A   1       0.000   0.000   0.000  1.00  0.00           N\nEND\n")
    runner, sent = _wire_acpype(monkeypatch, ligand, backend, tmp_path, ["N", "H", "H", "H", "H"])
    ligand.generate_gaff2_topology_from_structure(
        structure, tmp_path, runner, file_stem="x", molecule_basename="L01",
        net_charge=0, config={}, selected_state=state)
    assert len(sent) == 1
    command = sent[0]
    assert command[command.index("-n") + 1] == "1"
    assert command[command.index("-m") + 1] == "1"


@pytest.mark.parametrize("backend", ["native", "wsl"])
def test_structure_composition_mismatch_blocks_acpype(tmp_path, monkeypatch, backend):
    from workflow import ligand
    state = SelectedMolecularState("ammonium", (ChemicalAtom(7, 1),) + (ChemicalAtom(1),) * 4)
    structure = tmp_path / "lig.pdb"
    structure.write_text("HETATM    1  N   L01 A   1       0.000   0.000   0.000  1.00  0.00           N\nEND\n")
    runner, sent = _wire_acpype(monkeypatch, ligand, backend, tmp_path, ["N", "H", "H"])
    with pytest.raises(ConfigurationError, match="POST_NORMALIZATION_CHEMICAL_STATE_MISMATCH"):
        ligand.generate_gaff2_topology_from_structure(
            structure, tmp_path, runner, file_stem="x", molecule_basename="L01",
            net_charge=1, config={}, selected_state=state)
    assert sent == []


@pytest.mark.parametrize("backend", ["native", "wsl"])
def test_prepare_ligand_state_overrides_config_charge(tmp_path, monkeypatch, backend):
    from workflow import ligand
    state = SelectedMolecularState("ammonium", (ChemicalAtom(7, 1),) + (ChemicalAtom(1),) * 4)
    ligand_pdb = tmp_path / "ligand.pdb"
    ligand_pdb.write_text("HETATM    1  N   L01 A   1       0.000   0.000   0.000  1.00  0.00           N\nEND\n")
    runner, sent = _wire_acpype(monkeypatch, ligand, backend, tmp_path, ["N", "H", "H", "H", "H"])
    config = {"forcefield": {"protein": "amber99sb-ildn"}, "environment": {"ph": "7.4"}}
    ligand.prepare_ligand(
        ligand_pdb, config, tmp_path, runner,
        ligand_config={"parameterization": "acpype", "net_charge": 0},
        file_stem="x", molecule_basename="L01", selected_state=state)
    assert len(sent) == 1
    command = sent[0]
    assert command[command.index("-n") + 1] == "1"
    assert command[command.index("-m") + 1] == "1"


def test_prepare_ligand_without_state_keeps_legacy_charge_only(tmp_path, monkeypatch):
    from workflow import ligand
    ligand_pdb = tmp_path / "ligand.pdb"
    ligand_pdb.write_text("HETATM    1  N   L01 A   1       0.000   0.000   0.000  1.00  0.00           N\nEND\n")
    runner, sent = _wire_acpype(monkeypatch, ligand, "native", tmp_path, ["N", "H", "H", "H", "H"])
    config = {"forcefield": {"protein": "amber99sb-ildn"}, "environment": {"ph": "7.4"}}
    ligand.prepare_ligand(
        ligand_pdb, config, tmp_path, runner,
        ligand_config={"parameterization": "acpype", "net_charge": 1},
        file_stem="x", molecule_basename="L01")
    assert len(sent) == 1
    assert sent[0][sent[0].index("-n") + 1] == "1"
    assert "-m" not in sent[0]
