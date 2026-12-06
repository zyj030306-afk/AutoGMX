"""Run AutoGMX's QM/MM path on a synthetic water-only periodic fixture."""
import math
import os
import subprocess
from itertools import product
from pathlib import Path

import pytest

from analysis.provenance import hash_file_sha256
from analysis.research_exchange_trajectories import read_xtc_timestamps
from workflow import research_reaction_qmmm
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_pulling import numeric_xvg
from workflow.research_tasks import compile_plan, read_bundle, run_plan, write_bundle
from workflow.state_machine.capabilities import GromacsCapabilities


@pytest.mark.parametrize(("field", "expected"), [
    ("CP2K support:        enabled (version CP2K version 2026.2)", True),
    ("CP2K QM/MM support:  enabled", True),
    ("CP2K support:        disabled", False),
    ("CP2K support:        unknown", None),
    ("", None),
])
def test_cp2k_support_banner(field, expected):
    assert GromacsCapabilities.parse(f"GROMACS version: 2026.3\n{field}\n").qmmm_cp2k is expected


@pytest.mark.parametrize(("fault", "message"), [
    ("none", None),
    ("all_truncated", "轨迹时间轴不完整"),
    ("trajectory_wrong_origin", "轨迹时间轴不完整"),
    ("wrong_start_atom_count", "原子数不一致"),
    ("invalid_duration", "模拟时长不一致"),
    ("energy_shifted", "quantum-energy.xvg.*未逐帧对应"),
    ("distance_nonfinite", "reaction-pullx.xvg.*非有限"),
    ("force_truncated", "reaction-pullf.xvg.*未逐帧对应"),
    ("force_missing_coordinate", "reaction-pullf.xvg.*数值列"),
])
def test_qmmm_publication_requires_complete_aligned_sampling(tmp_path, monkeypatch, fault, message):
    start = tmp_path / "reaction-start.gro"
    outputs = {kind: tmp_path / name for kind, name in (
        ("structure", "reaction.gro"), ("trajectory", "reaction.xtc"),
        ("pullx", "reaction-pullx.xvg"), ("pullf", "reaction-pullf.xvg"),
    )}
    energy = tmp_path / "quantum-energy.xvg"
    times = [0.0, 0.001, 0.002]
    if fault == "all_truncated":
        times = [times[0], times[-1]]
    elif fault == "trajectory_wrong_origin":
        times[0] = 0.0005
    monkeypatch.setattr(research_reaction_qmmm, "read_xtc_timestamps", lambda *_: (times, 3))
    for path, atom_count in ((start, 2 if fault == "wrong_start_atom_count" else 3),
                             (outputs["structure"], 3)):
        atoms = "".join(f"{1:5d}{'SOL':<5s}{'H':>5s}{i:5d}{.1 * i:8.3f}{.1:8.3f}{.1:8.3f}\n"
                        for i in range(1, atom_count + 1))
        path.write_text(f"fixture\n{atom_count}\n{atoms}2 2 2\n", encoding="utf-8")

    samples = list(times)
    energy_times = [0.0, 0.0015, 0.002] if fault == "energy_shifted" else samples
    force_times = samples[:-1] if fault == "force_truncated" else samples
    distance_values = "0.1 nan" if fault == "distance_nonfinite" else "0.1 0.2"
    force_values = "1" if fault == "force_missing_coordinate" else "1 -2"
    for path, grid, values in ((energy, energy_times, "-24"),
                              (outputs["pullx"], samples, distance_values),
                              (outputs["pullf"], force_times, force_values)):
        path.write_text("".join(f"{time} {values}\n" for time in grid), encoding="utf-8")

    settings = {"nsteps": "4", "nstxout-compressed": "2", "dt": "0.0005"}
    meta = {"duration_ps": .004 if fault == "invalid_duration" else .002,
            "distance_schedule": [{}, {}]}
    if message:
        with pytest.raises(ValidationError, match=message):
            research_reaction_qmmm._validate_qmmm_sampling(
                outputs, energy, start, settings, meta, None,
            )
    else:
        counts = research_reaction_qmmm._validate_qmmm_sampling(
            outputs, energy, start, settings, meta, None,
        )
        assert counts == {"trajectory_samples": 3, "quantum_energy_samples": 3,
                          "pull_distance_samples": 3, "pull_force_samples": 3}


@pytest.mark.integration
def test_native_qmmm_water_distance_guidance(tmp_path: Path):
    configured = os.environ.get("AUTOGMX_RESEARCH_TEST_CP2K_GMX")
    if not configured:
        pytest.skip("Set AUTOGMX_RESEARCH_TEST_CP2K_GMX to a CP2K-enabled GROMACS")
    binary = Path(configured).expanduser().resolve(strict=True)
    version = subprocess.run(
        [str(binary), "--version"], capture_output=True, check=True, text=True, timeout=30,
    )
    version_text = version.stdout + version.stderr
    assert GromacsCapabilities.parse(version_text).qmmm_cp2k is True, version_text
    root = tmp_path

    gro, top, ndx, mdp = (root / name for name in ("water.gro", "water.top", "water.ndx", "water.mdp"))
    # One whole water in the QM group and seven whole waters in the MM group.
    specs = [("OW", 0.0, 0.0), ("HW1", 0.09572, 0.0), ("HW2", -0.0239987, 0.0926627)]
    coords = ["Synthetic water-only QM/MM integration smoke test", "24"]
    for residue, (x, y, z) in enumerate(product((0.9, 1.25), repeat=3), 1):
        for offset, (atom, dx, dy) in enumerate(specs, 1):
            coords.append(f"{residue:5d}{'SOL':<5s}{atom:>5s}{(residue - 1) * 3 + offset:5d}"
                          f"{x + dx:8.3f}{y + dy:8.3f}{z:8.3f}")
    gro.write_text("\n".join([*coords, "   2.40000   2.40000   2.40000"]) + "\n")
    top.write_text("""[ defaults ]
1 2 no 1.0 1.0

[ atomtypes ]
OW 8 15.9994 0.0 A 0.315061 0.636386
HW 1 1.0080 0.0 A 0.0 0.0

[ moleculetype ]
SOL 2

[ atoms ]
1 OW 1 SOL OW 1 -0.834 15.9994
2 HW 1 SOL HW1 1 0.417 1.0080
3 HW 1 SOL HW2 1 0.417 1.0080

[ bonds ]
1 2 1 0.09572 502416.0
1 3 1 0.09572 502416.0

[ angles ]
2 1 3 1 104.52 628.02

[ system ]
Synthetic water-only QM/MM smoke

[ molecules ]
SOL 8
""")
    ndx.write_text("[ System ]\n" + " ".join(map(str, range(1, 25))) + "\n[ QM ]\n1 2 3\n")
    mdp.write_text("""integrator = md
dt = 0.0005
cutoff-scheme = Verlet
coulombtype = PME
pme-order = 4
fourierspacing = 0.12
rcoulomb = 0.9
rvdw = 0.9
constraints = none
pbc = xyz
pcoupl = no
tcoupl = no
gen-temp = 50
nstlist = 10
""")
    # Synthetic upstream manifest, not a claim that docking ran on water.
    entry = write_bundle(root / "entry.json", DataType.SUBSTRATE_ENTRY, {"bound_substrate": gro}, {
        "method": "substrate_entry", "entry_confirmed": True,
        "entry_frame": 0, "entry_time_ps": 0.0, "entry_fit_atoms": [4, 5, 6],
        "topology_sha256": hash_file_sha256(top), "fixture": "synthetic-water-only",
    })
    tasks = [
        {"id": "prepare", "method": "reaction_qmmm_input",
         "inputs": {"entry": str(entry), "index": str(ndx), "topology": str(top), "mdp": str(mdp)},
         "parameters": {"steps": 4, "stride": 1, "seed": 1729, "qm_group": "QM", "qm_charge": 0,
                        "qm_multiplicity": 1, "qm_method": "PBE", "qm_region_reviewed": True,
                        "reaction_restraints": [
                            {"atoms": [1, 2], "target_nm": 0.097, "force_constant": 300},
                            {"atoms": [1, 3], "target_nm": 0.097, "force_constant": 300},
                        ]}},
        {"id": "calculate", "method": "reaction_qmmm", "inputs": {"prepared": {"task": "prepare"}},
         "parameters": {"threads": 1}},
    ]
    raw = {"schema_version": 1, "tasks": tasks}
    plan = compile_plan(raw, root)
    work = root / "workflow"
    results = run_plan(plan, ["prepare", "calculate"], work, gmx=str(binary), emit=print)
    manifest, assets = read_bundle(results["calculate"], DataType.REACTION_QMMM)
    times, atom_count = read_xtc_timestamps(assets["trajectory"])
    energy = numeric_xvg(assets["quantum_energy"], columns=2)
    distance = numeric_xvg(assets["pullx"], columns=3)
    force = numeric_xvg(assets["pullf"], columns=3)
    for name, table in (("quantum energy", energy), ("distance", distance), ("force", force)):
        assert len(table) == len(times) == 5, (name, table, times)
        assert all(math.isfinite(v) for row in table for v in row), (name, table)
        assert all(math.isclose(row[0], time, abs_tol=1e-7) for row, time in zip(table, times)), (name, table, times)
    assert atom_count == 24 and math.isclose(times[-1], .002, abs_tol=1e-7)
    assert manifest["metadata"]["chemistry_status"] == "driven_qmmm_completed"
    assert all(manifest["metadata"][key] == 5 for key in (
        "trajectory_samples", "quantum_energy_samples", "pull_distance_samples", "pull_force_samples",
    ))
    assert any(abs(value) > 1e-12 for _, value in energy)
    assert "SCF run converged" in assets["reaction_log"].read_text(encoding="utf-8")
