import json
from pathlib import Path

from workflow.config import default_config_path, load_yaml
from workflow.mdp import render_mdp
from workflow.simulation import _mdrun_command
from workflow.system_builder import system_summary


def _gro_atom(resid: int, resname: str, atom: str, index: int) -> str:
    return f"{resid:5d}{resname:<5}{atom:>5}{index:5d}{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}"


def test_ions_cutoff_npt_scaling_and_gpu_em_flags() -> None:
    config = load_yaml(default_config_path())
    assert "coulombtype              = Cut-off" in render_mdp("ions", config)
    assert "coulombtype              = PME" in render_mdp("em", config)
    assert "refcoord_scaling          = com" in render_mdp("npt", config)
    gpu = {"hardware": {
        "use_gpu": True, "gpu_priority": True, "gpu_id": 0,
        "mpi_ranks": 1, "openmp_threads": 2,
    }}
    em, md = _mdrun_command("gmx", "em", gpu, None), _mdrun_command("gmx", "md", gpu, None)
    assert "-pme" not in em and "-update" not in em
    assert "-pme" in md and "-update" in md
    assert md[md.index("-nb") + 1] == "gpu"
    assert md[md.index("-pme") + 1] == "gpu"
    assert md[md.index("-bonded") + 1] == "gpu"
    assert md[md.index("-update") + 1] == "gpu"
    assert md[md.index("-gpu_id") + 1] == "0"
    assert md[md.index("-pin") + 1] == "on"


def test_system_summary_combines_preionization_and_ion_charge(tmp_path: Path) -> None:
    topology = tmp_path / "02_topology" / "topol.top"
    topology.parent.mkdir()
    topology.write_text("[ system ]\ntest\n", encoding="utf-8")
    coordinates = tmp_path / "05_ions" / "ionized.gro"
    coordinates.parent.mkdir()
    coordinates.write_text(
        "test\n2\n" + _gro_atom(1, "ALA", "CA", 1) + "\n"
        + _gro_atom(2, "K", "K", 2) + "\n   2.0 2.0 2.0\n", encoding="utf-8",
    )
    (tmp_path / "logs").mkdir()
    record = {"command": ["gmx", "grompp", "-o", str(tmp_path / "05_ions" / "ions.tpr")],
              "returncode": 0, "stdout": "", "stderr": "total charge: -1.0"}
    (tmp_path / "logs" / "commands.log").write_text(json.dumps(record) + "\n", encoding="utf-8")
    summary = system_summary(coordinates, topology)
    assert summary["pre_ionization_net_charge_e"] == -1
    assert summary["ion_charge_e"] == 1
    assert summary["final_net_charge_e"] == 0
