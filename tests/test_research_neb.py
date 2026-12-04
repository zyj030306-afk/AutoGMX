"""Projected force algebra and a GROMACS-verified fixed-endpoint band."""

import csv
import os
from pathlib import Path

import numpy as np
import pytest

from workflow.research_methods import DataType
from workflow.research_neb import band_forces
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def test_neb_removes_parallel_force_and_inverts_it_for_climbing_image():
    images = np.array([[[0., 0, 0]], [[1., 0, 0]], [[3., 0, 0]]])
    real = np.array([[[7., 0, 0]], [[3., 4, 0]], [[5., 0, 0]]])
    energy = [0., 5., 1.]
    projected, climbing = band_forces(images, energy, real, 2)
    assert climbing is None
    np.testing.assert_allclose(projected[:, 0], [[0., 0, 0], [2., 4, 0], [0., 0, 0]])
    projected, climbing = band_forces(images, energy, real, 2, climb=True)
    assert climbing == 1
    np.testing.assert_allclose(projected[1, 0], [-3., 4, 0])


@pytest.mark.integration
@pytest.mark.parametrize("method", ["neb", "potential_string"])
def test_native_potential_path_optimizes_selected_atoms_and_keeps_endpoints(tmp_path, method):
    gmx = os.environ.get("AUTOGMX_RESEARCH_TEST_GMX")
    if not gmx:
        pytest.skip("Requires native GROMACS")
    examples = Path(__file__).resolve().parents[1] / "examples" / "research"
    source = (examples / "pose-funnel.gro").read_text()
    for name, x, z in (("first", 1., 1.30), ("waypoint", .94, 1.405), ("last", 1., 1.50)):
        rows = source.splitlines()
        rows[-2] = rows[-2][:20] + f"{x:8.3f}{1:8.3f}{z:8.3f}"
        (tmp_path / f"{name}.gro").write_text("\n".join(rows) + "\n")
    task = {"id": "neb", "method": method,
            "inputs": {"topology": str(examples / "pose-funnel.top"), "index": str(examples / "pose-funnel.ndx"),
                       "mdp": str(examples / "base.mdp"), "structure": "first.gro", "waypoint": "waypoint.gro",
                       "target": "last.gro"},
            "parameters": {"images": 5, "iterations": 8, "geometry_reviewed": True, "moving_group": "Ligand",
                           "force_tolerance": .5, "step_scale": .0006, "max_displacement_nm": .02}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    outputs = run_plan(plan, ["neb"], tmp_path / "out", gmx=gmx, emit=lambda _: None)
    data, files = read_bundle(outputs["neb"], DataType.POTENTIAL_PATH)
    iterations = list(csv.DictReader(files["iterations"].read_text().splitlines()))
    assert len(iterations) > 1
    assert data["metadata"]["max_atomic_residual_kj_mol_nm"] < float(iterations[0]["max_atomic_residual_kj_mol_nm"])
    frames = [np.array([list(map(float, row.split())) for row in block.split("END", 1)[0].splitlines()])
              for block in files["trajectory"].read_text().split("POSITIONRED\n")[1:]]
    assert len(frames) == 5
    np.testing.assert_allclose(frames[0][-1], [1., 1., 1.3])
    np.testing.assert_allclose(frames[-1][-1], [1., 1., 1.5])
    for frame in frames[1:]:
        np.testing.assert_allclose(frame[:-1], frames[0][:-1])
