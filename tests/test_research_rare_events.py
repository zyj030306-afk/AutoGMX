"""Probability invariants and real phase-space branching for TPS and WE."""

import csv
import os
import re
import subprocess
from collections import Counter
from random import Random

import numpy as np
import pytest

from test_research_plumed_paths import _make_structure
from workflow.research_methods import DataType
from workflow.research_rare_events import resample_weighted_bin
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _table(path):
    with path.open(newline="", encoding="ascii") as handle:
        return list(csv.DictReader(handle))


def test_stratified_we_conserves_weights_and_recovers_parent_means():
    original = [("a", .1), ("b", .3), ("c", .6)]
    expected = dict(original)
    random = Random(93)
    observed = dict.fromkeys(expected, 0.)
    repeats = 8000
    for _ in range(repeats):
        samples = resample_weighted_bin(original, 4, random)
        assert len(samples) == 4 and sum(weight for _, weight in samples) == 1
        for parent, weight in samples:
            observed[parent] += weight / repeats
    assert observed == pytest.approx(expected, abs=.006)


def _native_inputs(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    if not gmx or not kernel:
        pytest.skip("Requires native GROMACS with PLUMED")
    inputs = {**_make_structure(tmp_path), "plumed_kernel": kernel}
    params = {"ensemble_reviewed": True, "temperature_K": 300, "distance_atoms": [1, 4],
              "segment_steps": 25, "observation_stride": 5}
    return gmx, inputs, params


def _phase_space(gmx, checkpoint, run_input):
    def native(option, path):
        result = subprocess.run([gmx, "dump", option, str(path)], check=True,
                                capture_output=True, text=True, timeout=30)
        return result.stdout.splitlines()

    def extract(rows):
        state = {}
        for key, size in (("box", 9), ("x", 12), ("v", 12)):
            start = next(i for i, row in enumerate(rows) if row.startswith(f"{key} (")) + 1
            values = []
            for row in rows[start:]:
                match = re.match(rf"\s+{key}\[\s*\d+\s*\]\s*=\s*(.*)", row)
                if not match:
                    break
                values.extend(float(token) for token in re.findall(r"[-+]?\d+\.\d+(?:[eE][-+]?\d+)?", match[1]))
            assert len(values) == size
            state[key] = values
        return state

    return extract(native("-cp", checkpoint)), extract(native("-s", run_input))


@pytest.mark.integration
def test_native_we_resamples_and_estimates_first_passage(tmp_path):
    gmx, inputs, params = _native_inputs(tmp_path)
    tasks = [{"id": "we", "method": "weighted_ensemble", "inputs": inputs,
              "parameters": {**params, "target_bounds_nm": [.412, 1.], "bin_edges_nm": [.25],
                             "initial_walkers": 3, "walkers_per_bin": 3, "iterations": 3}},
             {"id": "cdf", "method": "we_first_passage", "inputs": {"sampling": {"task": "we"}}}]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "we"
    result = run_plan(plan, ["we"], root, gmx=gmx, emit=lambda _: None)
    info, files = read_bundle(result["we"], DataType.WE_RUN)
    rounds = _table(files["weights"])
    assert len(rounds) >= 2
    for row in rounds:
        assert float(row["surviving_weight"]) + float(row["cumulative_absorbed"]) == pytest.approx(1.)
        assert float(row["surviving_weight"]) == pytest.approx(float(row["weight_after_resampling"]))
    assert float(rounds[-1]["cumulative_absorbed"]) > 0
    assert any(int(row["copies"]) > 1 for row in _table(files["resampling"]))
    segments = _table(files["segments"])
    assert len({row["ld_seed"] for row in segments}) == len(segments)
    parent_counts = Counter(row["parent_segment"] for row in segments if row["parent_segment"])
    ancestor = next(parent for parent, count in parent_counts.items() if count > 1)
    children = [row["segment"] for row in segments if row["parent_segment"] == ancestor]
    for child in children[:2]:
        saved, inherited = _phase_space(gmx, files[f"segments/{ancestor}/checkpoint"], files[f"segments/{child}/tpr"])
        for key in saved:
            np.testing.assert_allclose(inherited[key], saved[key], atol=5e-6, rtol=5e-6)
    assert len({files[f"segments/{child}/colvar"].read_bytes() for child in children}) > 1
    result = run_plan(plan, ["cdf"], root, gmx="", emit=lambda _: None)
    estimate, report = read_bundle(result["cdf"], DataType.WE_ARRIVALS)
    assert estimate["metadata"]["cumulative_absorbed_weight"] == pytest.approx(info["metadata"]["final_absorbed_weight"])
    rows = _table(report["first_passage"])
    assert float(rows[0]["survival_weight"]) == 1.
    assert all(float(x["survival_weight"]) >= float(y["survival_weight"]) for x, y in zip(rows, rows[1:]))


@pytest.mark.integration
def test_native_tps_keeps_rejected_paths_and_uses_exact_parent_checkpoints(tmp_path):
    gmx, inputs, params = _native_inputs(tmp_path)
    task = {"id": "tps", "method": "tps", "inputs": inputs,
            "parameters": {**params, "source_bounds_nm": [.39, .4001], "target_bounds_nm": [.435, 1.],
                           "path_segments": 2, "seed_attempts": 5, "shooting_moves": 5}}
    plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
    result = run_plan(plan, ["tps"], tmp_path / "tps", gmx=gmx, emit=lambda _: None)
    info, files = read_bundle(result["tps"], DataType.TPS_RUN)
    assert 0 < info["metadata"]["accepted_moves"] < 5
    moves = _table(files["shooting_moves"])
    chain, provenance = _table(files["chain"]), {row["segment"]: row for row in _table(files["segments"])}
    paths = [[row["segment"] for row in chain if int(row["move"]) == i] for i in range(6)]
    assert len(paths) == 6
    for i, move in enumerate(moves, 1):
        assert float(move["retained_end_distance_nm"]) >= .435
        prior, current = paths[i-1:i+1]
        if move["accepted"] == "0":
            assert prior == current
        else:
            cut = int(move["shooting_cut"])
            assert prior[:cut] == current[:cut] and prior[cut] != current[cut]
        assert provenance[current[1]]["parent_segment"] == current[0]
