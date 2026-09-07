from __future__ import annotations

import json
from pathlib import Path

import pytest

from workflow.stage_status import mark_stages_stale
from workflow.state_machine import NodeDefinition, NodeStatus, WorkflowDefinition, WorkflowStore
from workflow.state_machine.artifacts import ArtifactError, ArtifactManifest
from workflow.state_machine.store import WorkflowStateError


def _definition() -> WorkflowDefinition:
    return WorkflowDefinition(
        id="restart_state",
        template_id="custom",
        template_version=1,
        nodes=(
            NodeDefinition("npt:r001", "stage", "NPT"),
            NodeDefinition("md:r001", "stage", "MD", depends_on=("npt:r001",)),
            NodeDefinition("analysis", "stage", "Analysis", depends_on=("md:r001",)),
        ),
    )


def _passed(store: WorkflowStore, node_id: str) -> None:
    store.transition(node_id, NodeStatus.PASSED, force=True, detail="done")


def test_mark_stages_stale_is_selective_and_clears_legacy_files(tmp_path: Path) -> None:
    status = {
        "schema_version": 1,
        "stages": {
            "npt:replica_001": {"stage": "npt", "replica": 1, "status": "passed", "files": ["npt.tpr"]},
            "md:replica_001": {
                "stage": "md", "replica": 1, "status": "passed", "files": ["md.xtc"],
                "finished_at_utc": "old", "progress": {"completed": 1},
                "attempts": 2, "history": [{"status": "failed"}],
            },
            "md:replica_002": {"stage": "md", "replica": 2, "status": "passed", "files": ["md2.xtc"]},
        },
    }
    path = tmp_path / "stage_status.json"
    path.write_text(json.dumps(status), encoding="utf-8")

    assert mark_stages_stale(tmp_path, ["md"], [1], detail="superseded") == path
    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["stages"]["md:replica_001"]["status"] == "stale"
    assert "files" not in result["stages"]["md:replica_001"]
    assert "finished_at_utc" not in result["stages"]["md:replica_001"]
    assert "progress" not in result["stages"]["md:replica_001"]
    assert result["stages"]["md:replica_001"]["attempts"] == 2
    assert result["stages"]["md:replica_001"]["history"] == [{"status": "failed"}]
    assert result["stages"]["npt:replica_001"] == status["stages"]["npt:replica_001"]
    assert result["stages"]["md:replica_002"] == status["stages"]["md:replica_002"]

    before = (path.read_bytes(), path.stat().st_mtime_ns)
    mark_stages_stale(tmp_path, ["md"], [1], detail="superseded")
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_mark_stages_stale_surfaces_corrupt_state(tmp_path: Path) -> None:
    path = tmp_path / "stage_status.json"
    path.write_text("not-json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        mark_stages_stale(tmp_path, ["md"], [1], detail="restart")


def test_workflow_store_mark_stale_preserves_attempt_and_invalidates_evidence(tmp_path: Path) -> None:
    store = WorkflowStore(tmp_path)
    store.initialize(_definition())
    for node_id in ("npt:r001", "md:r001", "analysis"):
        _passed(store, node_id)
    state = store.read_state()
    state["nodes"]["md:r001"]["attempts"] = 4
    state["nodes"]["md:r001"]["progress"] = {"completed": 1.0, "total": 1.0, "unit": "node"}
    state["nodes"]["md:r001"]["files"] = ["md.xtc"]
    state["nodes"]["md:r001"]["input_fingerprint"] = "old"
    store._write_state_unlocked(state)

    output = tmp_path / "md.xtc"
    output.write_text("trajectory", encoding="utf-8")
    ArtifactManifest(tmp_path).register("md:r001", [output])

    assert store.mark_stale(["md:r001", "analysis", "missing"], detail="superseded") == ["md:r001", "analysis"]
    updated = store.read_state()["nodes"]
    assert updated["npt:r001"]["status"] == "passed"
    assert updated["md:r001"]["status"] == "stale"
    assert updated["analysis"]["status"] == "stale"
    assert updated["md:r001"]["attempts"] == 4
    assert updated["md:r001"]["progress"]["completed"] == 0.0
    assert "input_fingerprint" not in updated["md:r001"]
    assert "md:r001" not in ArtifactManifest(tmp_path).read()["nodes"]
    events = [json.loads(line) for line in store.events_path.read_text(encoding="utf-8").splitlines()]
    stale_events = [event for event in events if event["to"] == "stale"]
    assert [event["node"] for event in stale_events] == ["md:r001", "analysis"]
    assert stale_events[0]["previous"] == state["nodes"]["md:r001"]
    assert stale_events[0]["from"] == "passed"


def test_workflow_store_mark_stale_is_idempotent(tmp_path: Path) -> None:
    store = WorkflowStore(tmp_path)
    store.initialize(_definition())
    _passed(store, "md:r001")
    assert store.mark_stale(["md:r001"], detail="restart") == ["md:r001"]
    before = {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in (store.state_path, store.events_path)
    }
    assert store.mark_stale(["md:r001"], detail="restart") == []
    assert {
        path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before
    } == before


def test_mark_stages_stale_missing_file_does_not_create_state(tmp_path: Path) -> None:
    assert mark_stages_stale(tmp_path, ["md"], [1], detail="restart") is None
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("payload", [
    [], {"schema_version": 2, "stages": {}}, {"stages": []}, {},
    {"stages": {"md:replica_001": None}},
    {"stages": {"md:replica_001": {"stage": "md", "replica": "bad", "status": "passed"}}},
    {"stages": {"md:replica_001": {"stage": "md", "replica": 1, "status": "bad"}}},
])
def test_legacy_invalid_schema_never_rewrites_original(tmp_path: Path, payload: object) -> None:
    path = tmp_path / "stage_status.json"
    original = json.dumps(payload)
    path.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError):
        mark_stages_stale(tmp_path, ["md"], [1], detail="restart")
    assert path.read_text(encoding="utf-8") == original


def test_legacy_absent_selected_record_does_not_write(tmp_path: Path) -> None:
    path = tmp_path / "stage_status.json"
    path.write_text('{"schema_version":1,"stages":{}}', encoding="utf-8")
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    assert mark_stages_stale(tmp_path, ["md"], [1], detail="restart") == path
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


@pytest.mark.parametrize("contents", ["{", "[]", '{"schema_version":2,"nodes":{}}', '{"schema_version":1,"nodes":[]}'])
def test_corrupt_artifacts_fail_before_state_write(tmp_path: Path, contents: str) -> None:
    store = WorkflowStore(tmp_path)
    store.initialize(_definition())
    _passed(store, "md:r001")
    path = tmp_path / "artifacts.json"
    path.write_text(contents, encoding="utf-8")
    before = (store.state_path.read_bytes(), store.events_path.read_bytes())
    with pytest.raises((ArtifactError, WorkflowStateError)):
        store.mark_stale(["md:r001"], detail="restart")
    assert (store.state_path.read_bytes(), store.events_path.read_bytes()) == before
    assert path.read_text(encoding="utf-8") == contents


def test_already_stale_node_still_clears_artifact_evidence(tmp_path: Path) -> None:
    store = WorkflowStore(tmp_path)
    store.initialize(_definition())
    store.mark_stale(["md:r001"], detail="restart")
    output = tmp_path / "md.xtc"
    output.write_text("trajectory", encoding="utf-8")
    artifacts = ArtifactManifest(tmp_path)
    artifacts.register("md:r001", [output])
    artifacts.register("npt:r001", [output])
    npt_before = artifacts.read()["nodes"]["npt:r001"]
    state_before = store.state_path.read_bytes()

    assert store.mark_stale(["md:r001"], detail="restart") == []

    assert store.state_path.read_bytes() == state_before
    assert "md:r001" not in artifacts.read()["nodes"]
    assert artifacts.read()["nodes"]["npt:r001"] == npt_before


@pytest.mark.parametrize("record", [None, [], {"status": "not-a-state"}])
def test_invalid_selected_workflow_record_is_not_silently_overwritten(tmp_path: Path, record: object) -> None:
    store = WorkflowStore(tmp_path)
    store.initialize(_definition())
    state = store.read_state()
    state["nodes"]["md:r001"] = record
    store._write_state_unlocked(state)
    before = store.state_path.read_bytes()
    with pytest.raises(WorkflowStateError):
        store.mark_stale(["npt:r001", "md:r001"], detail="restart")
    assert store.state_path.read_bytes() == before
    assert not store.events_path.exists()
