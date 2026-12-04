"""Exercise restrained-to-unbiased releases and path updates with native PLUMED."""

import csv
import os
from pathlib import Path

import numpy as np
import pytest

from test_research_plumed_paths import _make_structure
from workflow.research_methods import DataType
from workflow.research_neb import _initial_band
from workflow.research_tasks import compile_plan, read_bundle, run_plan


@pytest.mark.integration
def test_native_swarm_string_updates_fixed_endpoint_cv_path(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    if not gmx or not kernel:
        pytest.skip("Requires GROMACS with a loadable PLUMED kernel")
    inputs = _make_structure(tmp_path)
    end = tmp_path / "target.gro"
    lines = end.read_text().splitlines()
    lines[5] = lines[5][:20] + f"{1.2:8.3f}{1.05:8.3f}{1.4:8.3f}"
    end.write_text("\n".join(lines) + "\n", encoding="ascii")
    task = {"id": "string", "method": "swarm_string", "inputs": {**inputs, "target": str(end), "plumed_kernel": kernel},
            "parameters": {"geometry_reviewed": True, "temperature_K": 300, "distance_pairs": [[1, 4], [2, 4]],
                           "images": 3, "iterations": 2, "swarm_size": 2, "equilibration_steps": 60,
                           "swarm_steps": 20, "force_constant": 200, "release_tolerance_nm": .4}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    result = run_plan(plan, ["string"], tmp_path / "native", gmx=gmx, emit=lambda _: None)
    info, files = read_bundle(result["string"], DataType.SWARM_STRING)
    assert info["metadata"]["stop_reason"] == "iteration_limit"
    assert info["metadata"]["iterations_run"] == 2
    points = list(csv.DictReader(files["path"].read_text().splitlines()))
    initial = np.asarray([[float(row[f"initial_d{i}_nm"]) for i in (1, 2)] for row in points])
    final = np.asarray([[float(row[f"final_d{i}_nm"]) for i in (1, 2)] for row in points])
    np.testing.assert_allclose(final[[0, -1]], initial[[0, -1]])
    assert np.linalg.norm(final[1:-1]-initial[1:-1]) > 1e-5
    rows = list(csv.DictReader(files["drifts"].read_text().splitlines()))
    assert len(rows) == 4
    expected = initial.copy()
    for iteration in (1, 2):
        members = [row for row in rows if int(row["iteration"]) == iteration]
        np.testing.assert_allclose([[float(row[f"target_d{i}_nm"]) for i in (1, 2)] for row in members],
                                   np.tile(expected[1], (2, 1)))
        expected[1] += .5 * np.mean([[float(row[f"end_d{i}_nm"])-float(row[f"start_d{i}_nm"]) for i in (1, 2)]
                                     for row in members], axis=0)
        expected = _initial_band(expected, slice(None), 3)
    np.testing.assert_allclose(final, expected)
    assert "RESTRAINT" not in Path(next(path for role, path in files.items() if role.endswith("unbiased/plumed_input"))).read_text()
