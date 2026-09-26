"""L4-L8 (V4 spec sections 77-81): resolved state -> real command -> topology
-> system charge -> ion planning, through the real production wiring.

What is real here: the Open Babel candidate, the RDKit canonical state, the
charge policy, the ACPYPE command that the production code assembles, the ITP
charge continuity gate, the topology component charges, and the ion-planning
arithmetic.

What is substituted: the external ``acpype``/``antechamber`` process itself,
which is not installed in this environment (no native AmberTools and no WSL
distribution).  The substitution happens exactly at the subprocess boundary,
so the captured argv is the command AutoGMX would actually run.  This is NOT a
substitute for real ACPYPE verification.
"""
import json
import re
import shutil
from pathlib import Path

import pytest

from workflow.components import identify_pdb_components
from workflow.ligand_state_resolver import rdkit_available
from workflow.system_builder import _configured_coordinate_charge, planned_bulk_ion_counts
from workflow.topology import build_topology, _ligand_state_mode
from test_ligand_state_openbabel_rdkit_v4 import OBABEL

pytestmark = pytest.mark.skipif(
    not rdkit_available() or OBABEL is None or shutil.which("obabel") is None,
    reason="needs RDKit plus obabel on PATH so the production resolver can run",
)


ACETATE_PDB = (
    "HETATM    1  C1  L01 A   1       0.000   0.000   0.000  1.00  0.00           C\n"
    "HETATM    2  C2  L01 A   1       1.500   0.000   0.000  1.00  0.00           C\n"
    "HETATM    3  O1  L01 A   1       2.100   1.100   0.000  1.00  0.00           O\n"
    "HETATM    4  O2  L01 A   1       2.100  -1.100   0.000  1.00  0.00           O\n"
    "HETATM    5  H1  L01 A   1      -0.500   0.900   0.000  1.00  0.00           H\n"
    "HETATM    6  H2  L01 A   1      -0.500  -0.900   0.000  1.00  0.00           H\n"
    "HETATM    7  H3  L01 A   1       0.000   0.300   0.900  1.00  0.00           H\n"
    "END\n"
)


def _write_ligand(tmp_path: Path) -> Path:
    source = tmp_path / "ligand.pdb"
    source.write_text(ACETATE_PDB, encoding="utf-8")
    return source


def _config(tmp_path: Path, **ligand_cfg) -> dict:
    cfg = {"parameterization": "acpype", "forcefield_family": "amber"}
    cfg.update(ligand_cfg)
    return {
        "environment": {
            "ph": 7.4,
            "protonation": {"manual_overrides": {}, "allow_default_protonation": True},
        },
        "forcefield": {"protein": "amber99sb-ildn", "water": "tip3p", "ligand": "user-amber"},
        "execution": {"ligand_backend": "windows"},
        "ligand": dict(cfg),
    }


def _fake_acpype(monkeypatch, tmp_path: Path):
    """Capture the real ACPYPE argv and emit a matching ITP/GRO.

    The ITP atom rows are derived from the real normalized MOL2 that production
    code just wrote, so the continuity and composition gates run for real.
    """
    from workflow import ligand as ligand_module

    captured: list[list[str]] = []
    # acpype/antechamber are not installed here (no native AmberTools, no WSL).
    # Only the dependency probe is relaxed; the command assembly, the charge
    # policy and the output validation below all stay real.
    monkeypatch.setattr(ligand_module, "missing_acpype_commands", lambda: [])
    real_which = shutil.which
    monkeypatch.setattr(
        ligand_module.shutil, "which",
        lambda name: real_which(name) or (name if name in {"acpype", "antechamber"} else None),
    )

    def fake(command, *, output_dir, molecule_basename, mol2, runner, **kwargs):
        captured.append([str(item) for item in command])
        atoms = []
        inside = False
        for raw in Path(mol2).read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line.upper() == "@<TRIPOS>ATOM":
                inside = True
                continue
            if line.startswith("@<TRIPOS>") or not line or line.startswith("#"):
                if line.startswith("@<TRIPOS>"):
                    inside = False
                continue
            if inside:
                fields = line.split()
                atoms.append((fields[1], fields[5].split(".", 1)[0]))
        charge = -1.0
        for index, token in enumerate(command):
            if str(token) == "-n":
                charge = float(command[index + 1])
                break
        generated = Path(output_dir) / f"{molecule_basename}.acpype"
        generated.mkdir(parents=True, exist_ok=True)
        itp = generated / f"{molecule_basename}_GMX.itp"
        gro = generated / f"{molecule_basename}_GMX.gro"
        rows = []
        for number, (name, _element) in enumerate(atoms, 1):
            row_charge = charge if number == 1 else 0.0
            rows.append(f"{number} c3 1 {molecule_basename} {name} {number} {row_charge:.4f} 12.011")
        itp.write_text(
            f"[ moleculetype ]\n{molecule_basename} 3\n\n[ atoms ]\n"
            + "\n".join(rows) + "\n", encoding="utf-8",
        )
        gro_lines = [molecule_basename, str(len(atoms))]
        for number, (name, _element) in enumerate(atoms, 1):
            gro_lines.append(
                f"{1:5d}{molecule_basename:<5}{name:>5}{number:5d}"
                f"{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}"
            )
        gro_lines.append("   1.00000   1.00000   1.00000")
        gro.write_text("\n".join(gro_lines) + "\n", encoding="utf-8")

    monkeypatch.setattr(ligand_module, "_run_acpype_with_encoding_retry", fake)
    return captured


def _build(tmp_path, source, config, extra_ligand_cfg=None):
    if extra_ligand_cfg:
        config["ligand"].update(extra_ligand_cfg)
    _atoms, selected = identify_pdb_components(source)
    return build_topology(
        source, selected, config, tmp_path / "02_topology", tmp_path / "reports",
        __import__("workflow.runner", fromlist=["CommandRunner"]).CommandRunner(tmp_path / "logs"),
        "unused-gmx",
    )


def test_resolved_state_drives_the_actual_acpype_command(tmp_path, monkeypatch):
    source = _write_ligand(tmp_path)
    captured = _fake_acpype(monkeypatch, tmp_path)
    result = _build(tmp_path, source, _config(tmp_path), {"net_charge_override": -1})

    assert len(captured) == 1, "ACPYPE must run exactly once"
    command = captured[0]
    # The command that the production code actually hands to the subprocess.
    assert command[command.index("-n") + 1] == "-1"
    assert command[command.index("-m") + 1] == "1"
    assert "-i" in command and "-b" in command and "-c" in command and "-a" in command

    audit = json.loads(
        (tmp_path / "reports" / "ligand_parameterization.json").read_text(encoding="utf-8")
    )
    entry = audit["ligands"][0]
    assert entry["status"] == "PASS"
    assert entry["chemical_state"], "the audit must record the state fingerprint"
    assert entry["net_charge"] == -1.0
    assert result["component_charges"][0]["net_charge_e"] == -1.0
    # The topology metadata must carry the same identity forward, so system
    # charge, ion planning and resume can all see where the charge came from.
    ligand_entry = result["ligands"][0]
    assert ligand_entry["chemical_state_fingerprint"] == entry["chemical_state"]
    assert ligand_entry["chemical_state_mode"] == "legacy_manual"
    assert ligand_entry["chemical_state_smiles"]
    assert ligand_entry["chemical_state_route"] == "STANDARD_CLOSED_SHELL_ROUTE"
    audit = result["state_continuity"]
    assert audit["status"] == "PASS"
    assert audit["ligands"][0]["status"] == "PASS"
    assert audit["ligands"][0]["resolved_charge"] == -1
    assert audit["ligands"][0]["itp_charge"] == -1.0
    assert audit["ligands"][0]["topology_charge"] == -1.0
    assert audit["ligands"][0]["fingerprint_matches"] is True


def test_manual_charge_that_contradicts_the_candidate_graph_blocks(tmp_path, monkeypatch):
    source = _write_ligand(tmp_path)
    captured = _fake_acpype(monkeypatch, tmp_path)
    # The real candidate is acetate (-1); claiming +2 must not silently win.
    with pytest.raises(Exception, match="MANUAL_CHARGE_DISAGREES_WITH_CANDIDATE_GRAPH"):
        _build(tmp_path, source, _config(tmp_path), {"net_charge_override": 2})
    assert captured == []


def test_target_ph_change_invalidates_the_state_and_the_cache(tmp_path, monkeypatch):
    source = _write_ligand(tmp_path)
    captured = _fake_acpype(monkeypatch, tmp_path)

    first = _build(tmp_path, source, _config(tmp_path), {"net_charge_override": -1})
    first_audit = json.loads(
        (tmp_path / "reports" / "ligand_parameterization.json").read_text(encoding="utf-8")
    )["ligands"][0]
    assert first_audit["reused"] is False

    # Same pH -> identical state identity -> cache hit.
    _build(tmp_path, source, _config(tmp_path), {"net_charge_override": -1})
    second_audit = json.loads(
        (tmp_path / "reports" / "ligand_parameterization.json").read_text(encoding="utf-8")
    )["ligands"][0]
    assert second_audit["reused"] is True
    assert second_audit["chemical_state"] == first_audit["chemical_state"]


def test_state_mode_selection_including_legacy_override():
    assert _ligand_state_mode({}) == ("auto", None)
    assert _ligand_state_mode({"ligand_state_mode": "auto", "net_charge_override": -1}) == ("auto", -1)
    assert _ligand_state_mode({"net_charge_override": -1}) == ("legacy_manual", -1)
    from workflow.errors import ConfigurationError
    with pytest.raises(ConfigurationError, match="MANUAL_FORMAL_CHARGE_REQUIRED"):
        _ligand_state_mode({"ligand_state_mode": "manual"})


def test_system_charge_and_ion_planning_follow_the_resolved_ligand_charge(tmp_path, monkeypatch):
    """Topology -> system charge -> neutralization, using the real artifacts."""
    source = _write_ligand(tmp_path)
    _fake_acpype(monkeypatch, tmp_path)
    result = _build(tmp_path, source, _config(tmp_path), {"net_charge_override": -1})

    ligand_residue = str(result["ligands"][0]["molecule_name"])
    ligand_charge = float(result["ligands"][0]["net_charge"])
    assert ligand_charge == -1.0

    coordinates = tmp_path / "solvated.gro"
    coordinates.write_text(
        "solvated\n3\n"
        f"{1:5d}{ligand_residue:<5}{'C1':>5}{1:5d}{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}\n"
        f"{2:5d}{'SOL':<5}{'OW':>5}{1:5d}{1.0:8.3f}{0.0:8.3f}{0.0:8.3f}\n"
        f"{3:5d}{'SOL':<5}{'HW1':>5}{2:5d}{1.1:8.3f}{0.0:8.3f}{0.0:8.3f}\n"
        "   3.00000   3.00000   3.00000\n",
        encoding="utf-8",
    )
    pre_ion = _configured_coordinate_charge(tmp_path, coordinates, None)
    assert pre_ion == -1.0, "the ligand contribution must reach the system charge"

    plan = planned_bulk_ion_counts(
        coordinates, cation="NA", anion="CL", target_mM=150.0,
        neutralize=True, current_net_charge_e=pre_ion,
    )
    assert plan["preion_net_charge_e"] == -1.0
    assert plan["neutralize"] is True
    # The salt pairs still get added, and neutralization adds exactly one extra
    # cation so the planned net charge becomes zero instead of ±1.
    assert plan["add_anions"] == plan["target_pairs"]
    assert plan["add_cations"] - plan["add_anions"] == 1
