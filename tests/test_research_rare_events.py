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
    rmst = sum((float(y["time_ps"]) - float(x["time_ps"])) * float(x["survival_weight"])
               for x, y in zip(rows, rows[1:]))
    assert estimate["metadata"]["restricted_mean_passage_ps"] == pytest.approx(rmst)
    assert sum(float(row["absorbed_weight"]) for row in _table(report["transient_flux"])) == pytest.approx(
        info["metadata"]["final_absorbed_weight"],
    )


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


@pytest.mark.integration
def test_native_endpoint_recycling_we_and_rate(tmp_path):
    gmx, inputs, native = _native_inputs(tmp_path)
    params = {**native, "target_bounds_nm": [.4001, 1.], "bin_edges_nm": [.25],
              "initial_walkers": 1, "walkers_per_bin": 1, "iterations": 5}
    tasks = [
        {"id": task, "method": "weighted_ensemble_recycle", "inputs": inputs,
         "parameters": {**params, "seed": seed}}
        for task, seed in (("a", 1729), ("b", 367))
    ]
    tasks.append({"id": "flux", "method": "we_flux", "inputs": {"sampling": {"task": "a"}, "repeat_2": {"task": "b"}},
                  "parameters": {"first_iteration": 2, "stationarity_reviewed": True}})
    definition = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "recycling"
    sampling = run_plan(definition, ["a", "b"], root, gmx=gmx, emit=lambda _: None)
    recycled = 0
    fluxes = []
    for result in sampling.values():
        meta, files = read_bundle(result, DataType.WE_RECYCLE_RUN)
        segments = {row["segment"]: row for row in _table(files["segments"])}
        rounds = _table(files["weights"])
        assert len(rounds) == 5
        assert all(float(row["population_weight"]) == 1. for row in rounds)
        fluxes.append(sum(float(row["arriving_weight"]) for row in rounds[1:]) / (4 * meta["metadata"]["segment_duration_ps"]))
        for row in _table(files["events"]):
            if not row["recycled_from"]:
                continue
            recycled += 1
            source = segments[row["segment"]]
            assert not source["parent_segment"] and source["gen_seed"]
            assert float(source["initial_distance_nm"]) == pytest.approx(.4, abs=1e-6)
            assert float(segments[row["recycled_from"]]["end_distance_nm"]) >= .4001
    assert recycled > 0
    outcomes = run_plan(definition, ["flux"], root, gmx="", emit=lambda _: None)
    report, artifacts = read_bundle(outcomes["flux"], DataType.WE_FLUX)
    meta = report["metadata"]
    assert meta["independent_runs"] == 2
    assert meta["mean_flux_per_ps"] == pytest.approx(np.mean(fluxes))
    low, high = meta["flux_interval_95_per_ps"]
    assert 0 <= low <= meta["mean_flux_per_ps"] <= high
    assert meta["mfpt_estimate_ps"] * meta["rate_estimate_per_ps"] == pytest.approx(1)
    assert len(_table(artifacts["iteration_flux"])) == 8


def test_we_flux_tracks_independent_sources_and_conditions_rate_reporting(tmp_path):
    from workflow.errors import ValidationError
    from workflow.research_tasks import write_bundle

    def record(name, hits, run_seed, stream_base):
        root = tmp_path / name
        root.mkdir()
        files = {role: root / f"{role}.csv" for role in ("events", "weights", "segments")}
        rows = {role: [] for role in files}
        for i, hit in enumerate(hits, 1):
            parent = i - 1 if i > 1 and not hits[i - 2] else None
            recycled = i - 1 if i > 1 and hits[i - 2] else None
            rows["events"].append((i, i, parent, 1, i - 1, i if hit else None, .45 if hit else .4, recycled))
            rows["weights"].append((i, 1, hit, 1, hit, sum(hits[:i]), 1))
            rows["segments"].append((i, parent, stream_base + i, None if parent else stream_base + 10 + i))
        fields = {
            "events": ("iteration", "segment", "parent_segment", "weight", "start_ps", "observed_hit_ps",
                       "end_distance_nm", "recycled_from"),
            "weights": ("iteration", "incoming_walkers", "target_walkers", "population_weight",
                        "arriving_weight", "cumulative_arriving_weight", "weight_after_resampling"),
            "segments": ("segment", "parent_segment", "ld_seed", "gen_seed"),
        }
        for role, values in rows.items():
            with files[role].open("w", newline="", encoding="ascii") as stream:
                writer = csv.writer(stream)
                writer.writerow(fields[role])
                writer.writerows(values)
        return write_bundle(root / "result.json", DataType.WE_RECYCLE_RUN, files, {
            "method": "weighted_ensemble_recycle", "iterations_run": len(hits), "branches": len(hits),
            "ensemble": "endpoint_recycling_fixed_coordinates_maxwell_velocities",
            "time_semantics": "target_checked_at_segment_endpoints", "segment_duration_ps": 1,
            "target_bounds_nm": [.41, .6], "source_distance_nm": .4,
            "parameters": {"seed": run_seed}, "cumulative_arriving_weight": sum(hits),
            "input_sha256": dict.fromkeys(("structure", "mdp", "topology", "index"), "1" * 64),
            "backend_sha256": "2" * 64, "plumed_kernel_sha256": "3" * 64,
        })

    a = record("a", [0, 1, 0, 1], 13, 100)
    b = record("b", [0, 0, 0, 1], 31, 200)
    sources = {"sampling": str(a), "repeat_2": str(b)}

    def execute(inputs, **parameters):
        task = {"id": "flux", "method": "we_flux", "inputs": inputs, "parameters": parameters}
        plan = compile_plan({"schema_version": 1, "tasks": [task]}, tmp_path)
        result = run_plan(plan, ["flux"], tmp_path / "analysis", gmx="", emit=lambda _: None)
        return read_bundle(result["flux"], DataType.WE_FLUX)[0]["metadata"]

    measured = execute(sources)
    assert measured["mean_flux_per_ps"] == pytest.approx(.375)
    assert measured["rate_estimate_per_ps"] is None
    assert measured["flux_interval_95_per_ps"] == pytest.approx([.25625, .49375], abs=.005)
    reviewed = execute(sources, stationarity_reviewed=True)
    assert reviewed["mfpt_estimate_ps"] == pytest.approx(1 / .375)
    with pytest.raises(ValidationError, match="独立采样"):
        execute({"sampling": str(a), "repeat_2": str(a)})


@pytest.mark.integration
def test_native_weighted_source_recycling_and_flux(tmp_path):
    from bisect import bisect_right
    from pathlib import Path

    gmx, inputs, native = _native_inputs(tmp_path)
    original = Path(inputs.pop("structure"))
    second = tmp_path / "source-two.gro"
    lines = original.read_text(encoding="ascii").splitlines()
    lines[5] = lines[5][:36] + f"{1.396:8.3f}"
    second.write_text("\n".join(lines) + "\n", encoding="ascii")
    params = {**native, "source_bounds_nm": [.39, .40005], "target_bounds_nm": [.4001, 1.],
              "bin_edges_nm": [.398], "initial_walkers": 3, "walkers_per_bin": 1, "iterations": 5}
    tasks = [
        {"id": "source-a", "method": "we_source_ensemble",
         "inputs": {"source_1": str(original), "source_2": str(second)}, "parameters": {"source_weights": [1, 2]}},
        {"id": "source-b", "method": "we_source_ensemble",
         "inputs": {"source_1": str(second), "source_2": str(original)}, "parameters": {"source_weights": [2, 1]}},
        *({"id": key, "method": "weighted_ensemble_recycle", "inputs": {**inputs, "source_ensemble": {"task": f"source-{key}"}},
           "parameters": {**params, "seed": seed}} for key, seed in (("a", 1729), ("b", 367))),
        {"id": "flux", "method": "we_flux", "inputs": {"sampling": {"task": "a"}, "repeat_2": {"task": "b"}}},
    ]
    plan = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "weighted-source"
    run_plan(plan, ["source-a", "source-b"], root, gmx="", emit=lambda _: None)
    outcomes = run_plan(plan, ["a", "b"], root, gmx=gmx, emit=lambda _: None)
    starts, restarted = set(), set()
    for run in ("a", "b"):
        manifest, artifacts = read_bundle(outcomes[run], DataType.WE_RECYCLE_RUN)
        model = manifest["metadata"]["source_distribution"]
        assert [entry["probability"] for entry in model] == pytest.approx([1/3, 2/3] if run == "a" else [2/3, 1/3])
        expected = [original, second] if run == "a" else [second, original]
        assert [artifacts[entry["role"]].read_bytes() for entry in model] == [path.read_bytes() for path in expected]
        tracks = {row["segment"]: row for row in _table(artifacts["events"])}
        for segment in _table(artifacts["segments"]):
            track = tracks[segment["segment"]]
            if track["source_configuration"]:
                entry = model[int(track["source_configuration"]) - 1]
                assert float(segment["initial_distance_nm"]) == pytest.approx(entry["distance_nm"], abs=2e-6)
                starts.add(round(entry["distance_nm"], 3))
                if track["recycled_from"]:
                    assert track["source_configuration"] == tracks[track["recycled_from"]]["recycle_to_configuration"]
                    restarted.add(round(entry["distance_nm"], 3))
        for row in _table(artifacts["resampling"]):
            ending = tracks[row["parent_segment"]]
            if ending["recycle_to_configuration"]:
                center = model[int(ending["recycle_to_configuration"]) - 1]["distance_nm"]
                assert int(row["bin"]) == bisect_right(params["bin_edges_nm"], center)
        assert all(float(row["population_weight"]) == pytest.approx(1) for row in _table(artifacts["weights"]))
    assert starts == {.396, .400}
    assert restarted
    results = run_plan(plan, ["flux"], root, gmx="", emit=lambda _: None)
    report, _ = read_bundle(results["flux"], DataType.WE_FLUX)
    assert report["metadata"]["independent_runs"] == 2
    assert report["metadata"]["source_protocol"] == "weighted_coordinate_mixture_fresh_maxwell_velocities"


def test_we_source_ensemble_builder_binds_gro_and_checks_geometry(tmp_path):
    from pathlib import Path

    from workflow.errors import ValidationError
    from workflow.research_tasks import write_bundle

    inputs = _make_structure(tmp_path)
    target = tmp_path / "target.gro"
    conformation = write_bundle(tmp_path / "selected.json", DataType.STRUCTURE, {"structure": target}, {})
    base = {"id": "sources", "method": "we_source_ensemble",
            "inputs": {"source_1": inputs["structure"], "source_3": str(conformation)},
            "parameters": {"source_weights": [1, 3]}}
    plan = compile_plan({"schema_version": 1, "tasks": [base]}, tmp_path)
    results = run_plan(plan, ["sources"], tmp_path / "valid", gmx="", emit=lambda _: None)
    data, files = read_bundle(results["sources"], DataType.WE_SOURCE_ENSEMBLE)
    assert [row["probability"] for row in data["metadata"]["sources"]] == [.25, .75]
    assert [row["input_role"] for row in data["metadata"]["sources"]] == ["source_1", "source_3"]
    assert files["source_2"].read_bytes() == target.read_bytes()

    changed = tmp_path / "other-box.gro"
    lines = Path(inputs["structure"]).read_text().splitlines()
    changed.write_text("\n".join([*lines[:-1], "4 4 5"]) + "\n")
    base["inputs"]["source_3"] = str(changed)
    bad = compile_plan({"schema_version": 1, "tasks": [base]}, tmp_path)
    with pytest.raises(ValidationError, match="正交周期盒"):
        run_plan(bad, ["sources"], tmp_path / "invalid", gmx="", emit=lambda _: None)


@pytest.mark.integration
@pytest.mark.parametrize("native_stop", [False, True], ids=["full-trace", "committor"])
def test_native_we_recycles_within_round_and_audits_flux(tmp_path, native_stop):
    gmx, inputs, native = _native_inputs(tmp_path)
    params = {**native, "segment_steps": 60, "target_bounds_nm": [0., .3999],
              "bin_edges_nm": [.25], "initial_walkers": 1, "walkers_per_bin": 1, "iterations": 3,
              "recycling_detection": "observed", "native_target_stop": native_stop}
    tasks = [
        {"id": "run", "method": "weighted_ensemble_recycle", "inputs": inputs, "parameters": params},
        {"id": "flux", "method": "we_flux", "inputs": {"sampling": {"task": "run"}}},
    ]
    definition = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    root = tmp_path / "observed"
    sampling = run_plan(definition, ["run"], root, gmx=gmx, emit=lambda _: None)
    manifest, files = read_bundle(sampling["run"], DataType.WE_RECYCLE_RUN)
    meta = manifest["metadata"]
    events = _table(files["events"])
    segments = {row["segment"]: row for row in _table(files["segments"])}
    assert meta["segment_duration_ps"] == pytest.approx(.12)
    assert meta["target_observation_interval_ps"] == pytest.approx(.01)
    assert meta["time_semantics"] == "target_checked_at_each_observation"
    assert int(events[0]["accepted_steps"]) == 5
    assert int(events[1]["start_offset_steps"]) == 5
    if native_stop:
        first = segments[events[0]["segment"]]
        assert 5 <= int(first["executed_steps"]) < int(first["requested_steps"]) == 60
        assert meta["native_early_stops"] > 0
        assert meta["native_executed_steps"] < meta["native_requested_steps"]
        evidence = files[f"segments/{events[0]['segment']}/trial_target_events"]
        assert "COMMITTED TO BASIN 1" in evidence.read_text()
    else:
        assert meta["native_early_stops"] == 0
        assert meta["native_executed_steps"] == meta["native_requested_steps"]
    assert all(float(row["population_weight"]) == pytest.approx(1.) for row in _table(files["weights"]))
    for i in range(1, params["iterations"] + 1):
        pieces = [row for row in events if int(row["iteration"]) == i]
        offset = 0
        for row in pieces:
            assert int(row["start_offset_steps"]) == offset
            if offset:
                assert row["recycled_from"] == previous["segment"]
                assert not row["parent_segment"]
                assert float(segments[row["segment"]]["initial_distance_nm"]) == pytest.approx(.4, abs=1e-6)
            offset += int(row["accepted_steps"])
            if offset < params["segment_steps"]:
                prefix = f"segments/{row['segment']}/"
                assert prefix + "checkpoint" not in files
                assert files[prefix + "trial_checkpoint"].is_file()
                assert len(files[prefix + "colvar"].read_text().splitlines()) == (int(row["accepted_steps"]) // 5 + 1)
            previous = row
        assert offset == params["segment_steps"]
    results = run_plan(definition, ["flux"], root, gmx="", emit=lambda _: None)
    summary, artifacts = read_bundle(results["flux"], DataType.WE_FLUX)
    assert summary["metadata"]["quantity"] == "observation_recycling_probability_flux"
    assert summary["metadata"]["mean_flux_per_ps"] == pytest.approx(
        sum(bool(row["observed_hit_ps"]) for row in events) / (.12 * params["iterations"]),
    )
    assert len(_table(artifacts["iteration_flux"])) == params["iterations"]


def test_we_can_recycle_twice_inside_one_round_and_preserve_the_time_grid():
    from types import SimpleNamespace

    from workflow.research_rare_events import _propagate_we_walker

    class Runner:
        steps = 20

        def __init__(self):
            self.calls = []
            self.hits = iter([5, 5, None])

        def propagate(self, parent, *, absorbing, source_index, steps, discard_after_hit):
            assert parent is None and absorbing == (1, 2) and discard_after_hit
            self.calls.append((source_index, steps))
            return SimpleNamespace(id=f"segment-{len(self.calls)}", first_hit_step=next(self.hits))

    runner = Runner()
    choices = iter([1, 0])
    records = list(_propagate_we_walker(runner, None, 0, (1, 2), lambda: next(choices), recycle=True, observed=True))
    assert runner.calls == [(0, 20), (1, 15), (0, 10)]
    assert [piece[1:] for piece in records] == [
        (0, 5, 5, None, 0, 1),
        (5, 5, 5, "segment-1", 1, 0),
        (10, 10, None, "segment-2", 0, None),
    ]
