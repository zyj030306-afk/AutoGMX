"""Integration smoke for the linked GROMACS–CP2K reaction stage."""

import os

import pytest

from analysis.provenance import hash_file_sha256
from analysis.research_exchange_trajectories import read_xtc_timestamps
from workflow.research_catalog import scan_conformations, verify_sampling_entry
from workflow.research_methods import DataType
from workflow.research_pulling import numeric_xvg
from workflow.research_tasks import compile_plan, read_bundle, run_plan, write_bundle


@pytest.mark.integration
def test_qmmm_hydrogen_in_water_has_matched_quantum_energy_and_coordinates(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_CP2K_GMX")
    if not gmx:
        pytest.skip("Requires a local GROMACS linked with CP2K and its basis files")

    gro = tmp_path / "bound.gro"
    atoms = [
        (1, "H2", "H1", 1.0, 1.0, 1.0), (1, "H2", "H2", 1.074, 1.0, 1.0),
        (2, "SOL", "OW", 1.0, 1.0, 1.42), (2, "SOL", "HW1", 1.096, 1.0, 1.42),
        (2, "SOL", "HW2", .976, 1.093, 1.42), (3, "SOL", "OW", 1.0, 1.0, .58),
        (3, "SOL", "HW1", 1.096, 1.0, .58), (3, "SOL", "HW2", .976, 1.093, .58),
    ]
    rows = [f"{r:5d}{res:<5s}{name:>5s}{i:5d}{x:8.3f}{y:8.3f}{z:8.3f}"
            for i, (r, res, name, x, y, z) in enumerate(atoms, 1)]
    gro.write_text("\n".join(["H2 and two MM waters", "8", *rows, "   3.00000   3.00000   3.00000"]) + "\n")
    top = tmp_path / "system.top"
    top.write_text("""[ defaults ]
1 2 no 1 1
[ atomtypes ]
H2  1  1.008  0.000 A 0.2500 0.1
OW  8 15.999 -0.834 A 0.315061 0.636386
HW  1  1.008  0.417 A 0 0
[ moleculetype ]
H2 1
[ atoms ]
1 H2 1 H2 H1 1 0.0 1.008
2 H2 1 H2 H2 1 0.0 1.008
[ bonds ]
1 2 1 0.074 300000
[ moleculetype ]
SOL 2
[ atoms ]
1 OW 1 SOL OW  1 -0.834 15.999
2 HW 1 SOL HW1 1  0.417 1.008
3 HW 1 SOL HW2 1  0.417 1.008
[ settles ]
1 1 0.09572 0.15139
[ exclusions ]
1 2 3
2 1 3
3 1 2
[ system ]
H2 and two MM waters
[ molecules ]
H2  1
SOL 2
""", encoding="ascii")
    ndx = tmp_path / "system.ndx"
    ndx.write_text("[ System ]\n1 2 3 4 5 6 7 8\n[ QM ]\n1 2\n[ Fit ]\n3 4 5\n")
    mdp = tmp_path / "base.mdp"
    mdp.write_text("""integrator = md
dt = 0.00025
constraints = none
cutoff-scheme = Verlet
coulombtype = PME
vdwtype = Cut-off
rcoulomb = 1.0
rvdw = 1.0
tcoupl = no
pcoupl = no
pbc = xyz
gen-temp = 50
""", encoding="ascii")
    entry = write_bundle(tmp_path / "entry.json", DataType.SUBSTRATE_ENTRY, {"bound_substrate": gro}, {
        "method": "substrate_entry", "entry_confirmed": True, "entry_frame": 1, "entry_time_ps": 0.0,
        "entry_fit_atoms": [3, 4, 5], "topology_sha256": hash_file_sha256(top),
    })
    plan = compile_plan({"schema_version": 1, "tasks": [
        {"id": "prepare", "method": "reaction_qmmm_input", "inputs": {
            "entry": str(entry), "topology": str(top), "index": str(ndx), "mdp": str(mdp),
        }, "parameters": {"qm_group": "QM", "qm_charge": 0, "qm_multiplicity": 1,
                          "qm_region_reviewed": True, "steps": 8, "stride": 2,
                          "reaction_restraints": [{"atoms": [1, 2], "target_nm": .077, "force_constant": 2000}]}},
        {"id": "calculate", "method": "reaction_qmmm", "inputs": {"prepared": {"task": "prepare"}}},
        {"id": "frame", "method": "sampling_conformation", "inputs": {"reaction_qmmm": {"task": "calculate"}},
         "parameters": {"selection": "frame", "frame_number": 3}},
    ]}, tmp_path)
    root = tmp_path / "workflow"
    results = run_plan(plan, ["prepare", "calculate", "frame"], root, gmx=gmx, emit=lambda _: None)
    report, files = read_bundle(results["calculate"], DataType.REACTION_QMMM)
    assert report["metadata"]["chemistry_status"] == "driven_qmmm_completed"
    assert report["metadata"]["quantum_energy_samples"] == 5
    assert files["reaction_start"].read_bytes() == gro.read_bytes()
    frames, atom_count = read_xtc_timestamps(files["trajectory"])
    assert atom_count == 8
    energy = numeric_xvg(files["quantum_energy"], columns=2)
    assert [t for t, _ in energy] == pytest.approx(frames, abs=1e-6)
    assert [t for t, _ in energy] == pytest.approx([0, .0005, .001, .0015, .002])
    assert max(value for _, value in energy) - min(value for _, value in energy) > 1e-8
    assert "SCF run converged" in files["reaction_log"].read_text(encoding="utf-8", errors="replace")
    selected, selected_files = read_bundle(results["frame"], DataType.STRUCTURE)
    assert selected_files["structure"].is_file()
    assert selected["metadata"]["frame_number"] == 3
    assert selected["metadata"]["time_ps"] == pytest.approx(.001)
    assert selected["metadata"]["quantum_energy_kj_mol"] == energy[2][1]
    catalog = scan_conformations([root], (".gro",))
    endpoint = next(row for row in catalog if row.source_manifest == results["calculate"])
    verify_sampling_entry(endpoint, (".gro",))
    frame = next(row for row in catalog if row.binding == str(results["frame"]))
    assert frame.energy == energy[2][1] and frame.energy_unit == "kJ/mol" and frame.energy_kind == "quantum"
