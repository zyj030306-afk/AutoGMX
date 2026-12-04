"""Exercise ranked poses and native cluster representatives through the task registry."""

import os
from pathlib import Path

import pytest

from test_research_hybrid_topology import _native
from test_research_plumed_paths import _make_structure
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan
from workflow.system_builder import parse_gro


def test_vina_rank_picks_mapped_ligand_and_keeps_full_template(tmp_path):
    inputs = _make_structure(tmp_path)
    index = Path(inputs["index"])
    index.write_text(index.read_text() + "[ Ligand ]\n4\n")
    poses = tmp_path / "poses.pdbqt"
    poses.write_text("".join(f"MODEL {i:8d}\nREMARK VINA RESULT: {score} 0.0 0.0\n"
                             f"ATOM  {17:5d}  C1  LIG A   1    {x:8.3f}{10:8.3f}{14:8.3f}  0.00  0.00    0.000 C\nENDMDL\n"
                             for i, (score, x) in enumerate(((-7, 10), (-6, 11.5)), 1)), encoding="ascii")
    atom_map = tmp_path / "map.csv"
    atom_map.write_text("pose_atom,system_atom\n17,4\n", encoding="ascii")
    task = {"id": "pose", "method": "vina_conformation", "inputs": {
        "poses": str(poses), "structure": inputs["structure"], "index": inputs["index"], "atom_map": str(atom_map),
    }, "parameters": {"pose_rank": 2, "mapping_reviewed": True}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    result = run_plan(plan, ["pose"], tmp_path / "valid", gmx="", emit=lambda _: None)
    info, files = read_bundle(result["pose"], DataType.STRUCTURE)
    assert info["metadata"]["affinity_kcal_mol"] == -6
    draft, box = parse_gro(Path(inputs["structure"]))
    chosen, new_box = parse_gro(files["structure"])
    assert new_box == box and chosen[:3] == draft[:3]
    assert chosen[-1]["x"] == pytest.approx(1.15)
    atom_map.write_text("pose_atom,system_atom\n17,1\n", encoding="ascii")
    with pytest.raises(ValidationError, match="覆盖"):
        run_plan(plan, ["pose"], tmp_path / "invalid", gmx="", emit=lambda _: None)


@pytest.mark.integration
def test_native_cluster_representative_uses_full_trajectory(tmp_path):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires native GROMACS")
    native = _make_structure(tmp_path)
    mdp = Path(native["mdp"])
    mdp.write_text(mdp.read_text() + "nsteps = 100\nnstxout-compressed = 10\n")
    _native(gmx, tmp_path, "grompp", "-f", mdp, "-c", native["structure"], "-p", native["topology"], "-o", "sample.tpr")
    _native(gmx, tmp_path, "mdrun", "-s", "sample.tpr", "-deffnm", "sample", "-nb", "cpu", "-ntomp", 1)
    _native(gmx, tmp_path, "cluster", "-s", "sample.tpr", "-f", "sample.xtc", "-n", native["index"],
            "-method", "gromos", "-cutoff", ".025", "-g", "cluster.log", "-cl", "rep.pdb", stdin="1\n1\n")
    task = {"id": "representative", "method": "cluster_conformation", "inputs": {
        "tpr": "sample.tpr", "trajectory": "sample.xtc", "cluster_log": "cluster.log",
    }, "parameters": {"mapping_reviewed": True}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    result = run_plan(plan, ["representative"], tmp_path / "selected", gmx=gmx, emit=lambda _: None)
    info, files = read_bundle(result["representative"], DataType.STRUCTURE)
    assert info["metadata"]["atom_count"] == 4
    assert info["metadata"]["members"] > 0
    assert parse_gro(files["structure"])[0][-1]["name"] == "A4"
