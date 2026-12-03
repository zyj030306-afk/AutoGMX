"""Deterministic first-passage checks and an opt-in native GROMACS/PLUMED run."""

import csv
import os
from pathlib import Path

import numpy as np
import pytest

from workflow.errors import ValidationError
from workflow.research_infrequent import EVENT_FIELDS, first_passage
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan, write_bundle


def test_first_entry_uses_acceleration_at_event_and_detects_depositions(tmp_path):
    colvar, hills = tmp_path / "COLVAR", tmp_path / "HILLS"
    colvar.write_text("#! FIELDS time cv1 meta.acc\n0 .25 0\n1 .30 1\n2 .4 1.2\n3 .60 1.6\n4 .70 2\n")
    hills.write_text("#! FIELDS time\n2\n4\n")
    source, target = [(0.2, 0.3)], [(0.6, 0.8)]
    event = first_passage(colvar, hills, source, target, dt=1, steps=4, pace=2, check_stop=lambda: None)
    assert event["observed"] == 1 and event["stop_step"] == 3 and event["last_source_step"] == 1
    assert event["rescaled_time_ps"] == pytest.approx(4.8)
    assert event["hills_after_source_exit"] == 1
    right_censored = first_passage(colvar, hills, source, [(1, 2)], dt=1, steps=4, pace=2, check_stop=lambda: None)
    assert right_censored["observed"] == 0 and right_censored["stop_step"] == 4
    assert right_censored["rescaled_time_ps"] == pytest.approx(8)
    hills.write_text("#! FIELDS time\n2\n")
    with pytest.raises(ValidationError, match="缺少预期沉积"):
        first_passage(colvar, hills, source, target, dt=1, steps=4, pace=2, check_stop=lambda: None)


@pytest.mark.parametrize("censored", [False, True])
def test_statistics_refits_exponential_null_and_preserves_censoring(tmp_path, censored):
    events = tmp_path / "first-passages.csv"
    values = -4 * np.log1p(-(np.arange(40) + 0.5) / 40)
    with events.open("w", newline="") as handle:
        rows = csv.writer(handle)
        rows.writerow(EVENT_FIELDS)
        for i, value in enumerate(values):
            observed = int(i > 0 or not censored)
            rows.writerow([i, 2*i+1, 2*i+2, observed, 0, 1, value / 2, 2, value, 0 if observed else ""])
    manifest = write_bundle(tmp_path / "sampling.json", DataType.INFREQUENT_RUN, {"events": events},
                            {"method": "infrequent_metad", "replicates": 40, "observed_events": 40 - int(censored)})
    plan = compile_plan({"schema_version": 1, "tasks": [{"id": "stats", "method": "infrequent_statistics",
        "inputs": {"sampling": str(manifest)}, "parameters": {"kinetic_assumptions_reviewed": True}}]}, tmp_path)
    result = run_plan(plan, ["stats"], tmp_path / "analysis", gmx="", emit=lambda _: None)
    summary = read_bundle(result["stats"], DataType.INFREQUENT_STATS)[0]["metadata"]
    if censored:
        assert summary["right_censored"] == 1
        assert summary["mean_first_passage_time_ps"] is None
        assert summary["reasons"] == ["right_censored_replicates_present"]
    else:
        assert summary["mean_first_passage_time_ps"] == pytest.approx(values.mean())
        assert summary["exponential_test"]["p_value"] > 0.05
        assert summary["mean_ci_ps"][0] < 4 < summary["mean_ci_ps"][1]


@pytest.mark.integration
def test_native_infrequent_metad_records_acceleration_and_first_passages(tmp_path):
    gmx = os.environ.get("AUTOGMX_TEST_PLUMED_GMX")
    kernel = os.environ.get("AUTOGMX_TEST_PLUMED_KERNEL")
    if not all((gmx, kernel)):
        pytest.skip("Requires GROMACS with a loadable PLUMED kernel")
    example = Path(__file__).resolve().parents[1] / "examples" / "research"
    top = tmp_path / "stretched.top"
    top.write_text((example / "system.top").read_text().replace("1 2 1 0.5 100", "1 2 1 0.7 1500"))
    inputs = {"structure": str(example / "system.gro"), "topology": str(top),
              "index": str(example / "index.ndx"), "mdp": str(example / "base.mdp"), "plumed_kernel": kernel}
    samples = {"id": "samples", "method": "infrequent_metad", "inputs": inputs,
               "parameters": {"replicates": 2, "temperature_K": 300, "bias_factor": 8, "steps": 503,
                              "pace": 100, "stride": 10, "height_kj_mol": .05,
                              "cvs": [{"kind": "distance", "atoms": [1, 2], "sigma": .03}],
                              "source_bounds": [[.46, .52]], "target_bounds": [[.58, 1.5]]}}
    stats = {"id": "stats", "method": "infrequent_statistics", "inputs": {"sampling": {"task": "samples"}}}
    plan = compile_plan({"schema_version": 1, "tasks": [samples, stats]}, tmp_path)
    root = tmp_path / "workflow"
    result = run_plan(plan, ["samples"], root, gmx=gmx, emit=lambda _: None)
    info, files = read_bundle(result["samples"], DataType.INFREQUENT_RUN)
    assert info["metadata"]["observed_events"] == 2
    rows = list(csv.DictReader(files["events"].read_text().splitlines()))
    assert all(0 < int(row["stop_step"]) < 503 for row in rows)
    for i in range(2):
        colvar = files[f"replicate-{i:03d}/colvar"].read_text().splitlines()
        assert "meta.acc" in colvar[0]
        assert float(colvar[-1].split()[-1]) > 1
    result = run_plan(plan, ["stats"], root, gmx="", emit=lambda _: None)
    info, _ = read_bundle(result["stats"], DataType.INFREQUENT_STATS)
    assert info["metadata"]["kinetics_status"] == "insufficient_evidence"
