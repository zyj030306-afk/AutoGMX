"""Restart integration: state descendants, rollback and runtime guard."""

import copy
import json

import pytest

from workflow import md_restart as restart
from workflow.state_machine import NodeDefinition, WorkflowDefinition, WorkflowStore
from workflow.state_machine.artifacts import ArtifactManifest
from workflow.stage_status import update_stage_status
from test_md_restart_transaction_v0609 import _fixture, _journal


def _state(root):
    nodes = [NodeDefinition("nvt:r001", "nvt", "NVT")]
    for name, parent in [
        ("npt:r001", "nvt:r001"), ("equilibration_gate:r001", "npt:r001"),
        ("md:r001", "equilibration_gate:r001"), ("custom_result", "md:r001"),
        ("analysis", "custom_result"), ("report", "analysis"),
    ]:
        nodes.append(NodeDefinition(name, "stage", name, depends_on=(parent,)))
    store = WorkflowStore(root)
    store.initialize(WorkflowDefinition("restart_integration", "custom", 1, tuple(nodes)))
    for node in nodes:
        store.transition(node.id, "passed", force=True)
    for stage in ("nvt", "npt", "md"):
        update_stage_status(root, stage, 1, "passed", files=["old"])
    ArtifactManifest(root).register("md:r001", [root / "09_md/md.xtc"])
    ArtifactManifest(root).register("npt:r001", [root / "08_npt/npt.cpt"])
    return store


@pytest.mark.parametrize("start", ["md", "npt"])
def test_commit_invalidates_only_affected_nodes_and_custom_descendants(tmp_path, start):
    plan = _fixture(tmp_path)
    store = _state(tmp_path)
    if start == "npt":
        new = restart._json_safe_copy(plan.new_config)
        new["simulation"]["pressure_bar"] = 2
        plan = restart.build_restart_plan(tmp_path, plan.config_path,
            restart._json_safe_copy(plan.old_config), new, "archive", restart_id=plan.restart_id)
    restart.commit_restart(plan)
    nodes = store.read_state()["nodes"]
    assert nodes["nvt:r001"]["status"] == "passed"
    assert nodes["npt:r001"]["status"] == ("stale" if start == "npt" else "passed")
    assert nodes["equilibration_gate:r001"]["status"] == ("stale" if start == "npt" else "passed")
    assert all(nodes[node]["status"] == "stale" for node in ("md:r001", "custom_result", "analysis", "report"))
    manifest = ArtifactManifest(tmp_path).read()["nodes"]
    assert "md:r001" not in manifest
    assert ("npt:r001" in manifest) == (start == "md")
    legacy = json.loads((tmp_path / "stage_status.json").read_text())["stages"]
    assert legacy["md:replica_001"]["status"] == "stale"
    assert legacy["nvt:replica_001"]["status"] == "passed"


def test_rollback_restores_state_artifacts_and_events_byte_for_byte(tmp_path, monkeypatch):
    plan = _fixture(tmp_path)
    _state(tmp_path)
    paths = [tmp_path / path for path in (
        "stage_status.json", "workflow_state.json", "artifacts.json", "logs/workflow_events.jsonl",
    )]
    before = {path: path.read_bytes() for path in paths}
    def fail(*args):
        raise OSError("attempt failure")
    monkeypatch.setattr(restart, "_record_attempt", fail)
    with pytest.raises(OSError, match="attempt failure"):
        restart.commit_restart(plan)
    assert {path: path.read_bytes() for path in paths} == before
    restart.assert_restart_ready(tmp_path)


def test_unfinished_restart_blocks_runtime_before_environment_writes(tmp_path, monkeypatch):
    from workflow import pipeline
    plan = _fixture(tmp_path)
    config = copy.deepcopy(restart._json_safe_copy(plan.old_config))
    config["project"]["output_directory"] = str(tmp_path)
    def must_not_run(*args, **kwargs):
        pytest.fail("runtime wrote before restart guard")
    monkeypatch.setattr(pipeline, "initialize_directories", must_not_run)
    with pytest.raises(restart.RestartTransactionError, match="恢复"):
        pipeline.create_runtime(config, require_gmx=False)
    restart.cancel_restart_record(tmp_path, plan.restart_id, reason="cancelled")
    assert json.loads(_journal(plan).read_text())["status"] == "cleaned"
    restart.assert_restart_ready(tmp_path)


@pytest.mark.parametrize("target", [".workflow_state.lock", "stage_status.json.tmp", "artifacts.json.tmp"])
def test_restart_preflight_rejects_linked_store_write_targets(tmp_path, monkeypatch, target):
    plan = _fixture(tmp_path)
    original = restart._is_link_or_reparse
    monkeypatch.setattr(restart, "_is_link_or_reparse",
                        lambda path: path == tmp_path / target or original(path))
    with pytest.raises(ValueError, match="reparse"):
        restart.commit_restart(plan)
    assert (tmp_path / "09_md/md.xtc").read_bytes() == b"old-md.xtc"
    assert not (tmp_path / "restart_archive").exists()
