"""Independent kinetics workflows on hand-solvable trajectories."""

import csv

import pytest

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan


def _run(tasks, selected, tmp_path):
    definition = compile_plan({"schema_version": 1, "tasks": tasks}, tmp_path)
    return run_plan(definition, selected, tmp_path / "output", gmx="", emit=lambda _: None)


def test_vamp_signed_linear_projection_and_training_score(tmp_path):
    source = tmp_path / "features.csv"
    source.write_text("segment,time_ps,x\n" + "".join(f"segment,{i},{(-1)**i}\n" for i in range(16)), encoding="ascii")
    task = {"id": "vamp", "method": "vamp", "inputs": {"features": source.name},
            "parameters": {"lag_frames": 1, "frame_interval_ps": 1, "time_semantics": "unbiased_continuous",
                           "stationarity_reviewed": True, "components": 1}}
    result = _run([task], ["vamp"], tmp_path)
    data, files = read_bundle(result["vamp"], DataType.KINETIC_MODEL)
    assert data["metadata"]["centered_training_vamp2"] == pytest.approx(1.0)
    with files["left"].open(newline="") as left, files["right"].open(newline="") as right:
        lweight = float(list(csv.reader(left))[1][2])
        rweight = float(list(csv.reader(right))[1][2])
    assert lweight * rweight < 0


def test_tpt_on_symmetric_three_state_chain(tmp_path):
    # Each listed segment contributes exactly one independent transition.
    counts = {(0, 1): 2, (1, 0): 2, (1, 2): 2, (2, 1): 2, (0, 0): 2, (2, 2): 2}
    transitions = [edge for edge in counts for _ in range(counts[edge])]
    source = tmp_path / "states.csv"
    source.write_text("segment,time_ps,state\n" + "".join(
        f"s{i},0,{a}\ns{i},2,{b}\n" for i, (a, b) in enumerate(transitions)
    ), encoding="ascii")
    tasks = [
        {"id": "msm", "method": "msm", "inputs": {"assignments": source.name}, "parameters": {
            "lag_frames": 1, "frame_interval_ps": 2, "time_semantics": "unbiased_continuous", "stationarity_reviewed": True}},
        {"id": "tpt", "method": "tpt", "inputs": {"msm": {"task": "msm"}},
         "parameters": {"source_states": [0], "target_states": [2], "msm_reviewed": True}},
    ]
    _run(tasks, ["msm"], tmp_path)
    result = _run(tasks, ["tpt"], tmp_path)
    data, files = read_bundle(result["tpt"], DataType.TRANSITION_FLUX)
    with files["committors"].open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [float(row["forward_committor"]) for row in rows] == pytest.approx([0, 0.5, 1])
    assert [float(row["backward_committor"]) for row in rows] == pytest.approx([1, 0.5, 0])
    assert data["metadata"]["reactive_flux_per_lag"] == pytest.approx(1/12)
    assert data["metadata"]["reactive_flux_per_ps"] == pytest.approx(1/24)
    assert len(list((tmp_path / "output" / "tasks" / "msm").glob("attempt-*"))) == 1
    tasks[-1]["parameters"]["target_states"] = [0]
    with pytest.raises(ValidationError, match="互斥"):
        _run(tasks, ["tpt"], tmp_path)
