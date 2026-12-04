import csv
import json

import numpy as np
import pytest

from analysis.research_spatial import structure_universe
from analysis.research_vmd import checked_scene_script
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _write_structure(path, coordinates, ligand_name="C1"):
    identities = [(1, "ALA", "C"), (1, "ALA", "CA"), (2, "GLY", "N"),
                  (2, "GLY", "CA"), (3, "LIG", ligand_name)]
    with path.open("w", encoding="ascii") as handle:
        handle.write("Conformation comparison fixture\n5\n")
        for i, ((resid, resname, atom), (x, y, z)) in enumerate(zip(identities, coordinates), 1):
            handle.write(f"{resid:5d}{resname:<5}{atom:>5}{i:5d}{x:8.3f}{y:8.3f}{z:8.3f}\n")
        handle.write("   5.00000   5.00000   5.00000\n")


def test_structure_comparison_preserves_receptor_frame_and_measures_ligand_move(tmp_path):
    reference = np.array([[1., 1., 1.], [1., 1.2, 1.], [2., 1., 1.], [2., 1.1, 1.2], [1.2, 1., 1.]])
    moved = reference.copy()
    moved[-1, 0] += .6
    rotated = moved @ np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]]) + [0.3, 3.5, .2]
    _write_structure(tmp_path / "reference.gro", reference)
    _write_structure(tmp_path / "target.gro", rotated)
    (tmp_path / "pairs.ndx").write_text("[ Backbone ]\n1 2 3 4\n[ Protein ]\n1 2 3 4\n[ Ligand ]\n5\n", encoding="ascii")
    task = {"id": "check", "method": "structure_compare", "inputs": {
        "reference": "reference.gro", "target": "target.gro", "index": "pairs.ndx",
    }, "parameters": {"ligand_group": "Ligand", "mapping_reviewed": True, "contact_cutoff_nm": .3}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    output = run_plan(plan, ["check"], tmp_path / "valid", gmx="", emit=lambda _: None)["check"]
    bundle, files = read_bundle(output, DataType.SPATIAL_VIEW)
    assert bundle["metadata"]["measure_rmsd_nm"] < 1e-6
    assert bundle["metadata"]["ligand_rmsd_nm"] == pytest.approx(.6, abs=1e-6)
    assert bundle["metadata"]["ligand_contacts"] == {"lost": 1, "gained": 1, "retained": 0}
    with files["residue_contacts"].open(newline="", encoding="utf-8") as handle:
        assert [row["contact"] for row in csv.DictReader(handle)] == ["lost", "gained"]
    assert checked_scene_script(output) == files["vmd_script"]
    np.testing.assert_allclose(structure_universe(files["vmd_aligned"]).atoms.positions / 10, moved, atol=1e-6)
    assert json.dumps("目标构象 · 已叠合") in files["html"].read_text(encoding="utf-8")

    _write_structure(tmp_path / "target.gro", rotated, ligand_name="O1")
    with pytest.raises(ValidationError, match="原子顺序"):
        run_plan(plan, ["check"], tmp_path / "invalid", gmx="", emit=lambda _: None)
