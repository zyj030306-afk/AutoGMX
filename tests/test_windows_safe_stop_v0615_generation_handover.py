import json

import pytest

from workflow.project_lock import project_run_lock
from workflow.runtime_state import (
    RuntimeStateStore,
    project_id_for_root,
    read_runtime_state,
)


def test_terminal_generation_can_handover_to_active_new_run(tmp_path):
    project_id = project_id_for_root(tmp_path)
    old = RuntimeStateStore(tmp_path, "run-old", project_id)

    old.transition("STOPPED_SAFE", marker="old")
    with project_run_lock(tmp_path, check_processes=False):
        active = json.loads(
            (tmp_path / ".autogmx-control" / "active.json").read_text(
                encoding="utf-8",
            )
        )
        new = RuntimeStateStore(tmp_path, active["run_id"], project_id)
        published = new.transition("RUNNING", marker="new")

    assert published["run_id"] == active["run_id"]
    assert published["state"] == "RUNNING"
    assert published.get("stale_generation") is not True
    assert read_runtime_state(tmp_path)["marker"] == "new"


def test_old_writer_is_rejected_while_new_generation_is_active(tmp_path):
    project_id = project_id_for_root(tmp_path)
    old = RuntimeStateStore(tmp_path, "run-old", project_id)

    old.transition("FAILED", marker="old")
    with project_run_lock(tmp_path, check_processes=False):
        active = json.loads(
            (tmp_path / ".autogmx-control" / "active.json").read_text(
                encoding="utf-8",
            )
        )
        new = RuntimeStateStore(tmp_path, active["run_id"], project_id)
        new.transition("RUNNING", marker="new")
        rejected = old.transition("FAILED", marker="late-old")

        assert rejected["stale_generation"] is True
        assert read_runtime_state(tmp_path)["run_id"] == active["run_id"]
        assert read_runtime_state(tmp_path)["marker"] == "new"


@pytest.mark.parametrize("alive", [False, True])
def test_preflight_commands_handover_only_after_they_exit(tmp_path, alive):
    project_id = project_id_for_root(tmp_path)
    with project_run_lock(tmp_path, check_processes=False):
        active_path = tmp_path / ".autogmx-control" / "active.json"
        preflight = json.loads(active_path.read_text(encoding="utf-8"))
        RuntimeStateStore(tmp_path, preflight["run_id"], project_id).transition(
            "PROCESS_EXITED", processes=[{"pid": 1, "state": "PROCESS_EXITED", "alive": alive}],
        )

    with project_run_lock(tmp_path, check_processes=False):
        simulation = json.loads(active_path.read_text(encoding="utf-8"))
        result = RuntimeStateStore(tmp_path, simulation["run_id"], project_id).transition("RUNNING")
        assert bool(result.get("stale_generation")) is alive
        assert result["run_id"] == (preflight if alive else simulation)["run_id"]


def test_different_project_generation_cannot_handover(tmp_path):
    project_id = project_id_for_root(tmp_path)
    old = RuntimeStateStore(tmp_path, "run-old", project_id)
    old.transition("STOPPED_SAFE", marker="old")

    # A project-root runtime must never be adopted by a generation claiming a
    # different project identity, even if its active metadata is forged.
    active = tmp_path / ".autogmx-control" / "active.json"
    active.write_text(
        json.dumps({
            "run_id": "run-other-project",
            "project_id": "project-other",
            "root": str(tmp_path),
        }),
        encoding="utf-8",
    )
    result = RuntimeStateStore(
        tmp_path, "run-other-project", "project-other",
    ).transition("RUNNING", marker="other")

    assert result["stale_generation"] is True
    assert read_runtime_state(tmp_path)["run_id"] == "run-old"
