"""Crash recovery and data-preservation contract for production restarts."""

from __future__ import annotations

import copy
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from workflow import md_restart as restart
from workflow.checkpoint import CheckpointStore
from workflow.config import load_yaml, save_yaml


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _fixture(root: Path, retention: str = "archive") -> restart.RestartPlan:
    config = {"simulation": {"replicas": 1, "production_time_ns": 100,
                             "temperature_K": 300}, "project": {"input_structure": "input.pdb"}}
    cfg = root / "config/project.yaml"
    save_yaml(config, cfg)
    for stage in ("em", "nvt", "npt"):
        contract = restart._stage_contract(root, config, stage, 1)
        _write(contract.tpr, b"tpr")
        for output in contract.outputs:
            _write(output, output.name.encode())
        CheckpointStore(root, config).complete(contract.marker_name, contract.outputs, inputs=[contract.tpr])
    for name in ("md.xtc", "md.edr", "md.log", "md.tpr"):
        _write(root / "09_md" / name, b"old-" + name.encode())
    # The real reported failure: zero physical time and NO md.cpt.
    _write(root / "09_md/md.log", b"Step 0 Time 0.000 ps\r\n")
    _write(root / ".checkpoints/md_r001.json", b'{"legacy":"stale"}\r\n')
    _write(root / ".checkpoints/analysis_r001.json", b'{"analysis":"old"}')
    _write(root / "analysis/thesis/curve.png", b"old-figure")
    _write(root / "reports/final_report.html", b"old-report")
    _write(root / "stage_status.json", b'{"stages":{}}\r\n')
    _write(root / "workflow_state.json", b'{"schema_version":1,"nodes":{}}\r\n')
    _write(root / ".workflow_state.lock", b"0")
    new = copy.deepcopy(config)
    new["simulation"]["production_time_ns"] = 200
    rid = restart.begin_restart_record(root, cfg, "already-stopped")
    restart.record_restart_stopped(root, rid, actual_stop_mode="already-stopped", checkpoint_written=False)
    return restart.build_restart_plan(root, cfg, config, new, retention, restart_id=rid)


def _journal(plan: restart.RestartPlan) -> Path:
    return plan.project_root / ".autogmx-control/restarts" / f"{plan.restart_id}.json"


def _baseline(plan: restart.RestartPlan) -> dict[str, bytes]:
    root = plan.project_root
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".autogmx-control" not in p.relative_to(root).parts}


def _assert_baseline(plan: restart.RestartPlan, baseline: dict[str, bytes]) -> None:
    assert _baseline(plan) == baseline
    restart.assert_restart_ready(plan.project_root)


def test_manifest_is_only_affected_outputs_and_preview_is_read_only(tmp_path: Path) -> None:
    plan = _fixture(tmp_path)
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file()}
    again = restart.build_restart_plan(tmp_path, plan.config_path, restart._json_safe_copy(plan.old_config),
                                       restart._json_safe_copy(plan.new_config), "archive", restart_id=plan.restart_id)
    assert {x.relative_path.as_posix() for x in again.artifacts} == {"09_md", "analysis", "reports/final_report.html"}
    assert plan.earliest_stage == "md"
    assert not (tmp_path / "09_md/md.cpt").exists()
    assert all(p.read_bytes() == data and p.stat().st_mtime_ns == mtime for p, (data, mtime) in before.items())


def test_archive_commit_keeps_bytes_and_new_config_and_npt(tmp_path: Path) -> None:
    plan = _fixture(tmp_path)
    npt = (tmp_path / "08_npt/npt.cpt").read_bytes()
    result = restart.commit_restart(plan)
    assert result.status == "cleaned" and result.attempt == 2 and not result.pending_cleanup
    assert (result.archive_path / "09_md/md.xtc").read_bytes() == b"old-md.xtc"
    assert (result.archive_path / ".checkpoints/md_r001.json").read_bytes() == b'{"legacy":"stale"}\r\n'
    for name in ("project.before.yaml", "project.after.yaml", "restart-plan.json", "file-manifest.json"):
        assert (result.archive_path / name).is_file()
    assert load_yaml(plan.config_path)["simulation"]["production_time_ns"] == 200
    assert not (tmp_path / "09_md").exists()
    assert not (tmp_path / ".checkpoints/md_r001.json").exists()
    assert (tmp_path / "08_npt/npt.cpt").read_bytes() == npt
    restart.assert_restart_ready(tmp_path)


def test_second_restart_reuses_migrated_upstream_evidence(tmp_path: Path) -> None:
    plan = _fixture(tmp_path)
    marker = tmp_path / ".checkpoints/npt_r001.json"
    before = json.loads(marker.read_text())
    restart.commit_restart(plan)
    config = load_yaml(plan.config_path)
    migrated = json.loads(marker.read_text())
    assert migrated["config_hash"] == restart.fingerprint(config)
    assert migrated["inputs"] == before["inputs"]
    assert migrated["output_fingerprints"] == before["output_fingerprints"]
    assert len(migrated["metadata"]["config_hash_migrations"]) == 1
    again = restart.build_restart_plan(tmp_path, plan.config_path, config, config, "archive")
    assert again.earliest_stage == "md"
    (tmp_path / "08_npt/npt.cpt").write_bytes(b"corrupt")
    assert restart.build_restart_plan(tmp_path, plan.config_path, config, config, "archive").earliest_stage == "npt"


def test_preparation_marker_migration_authenticates_mutated_topology(tmp_path: Path) -> None:
    from test_md_restart_planning_v0609 import _complete_preparation

    plan = _fixture(tmp_path)
    old = restart._json_safe_copy(plan.old_config)
    paths = _complete_preparation(tmp_path, old)
    paths["topology"].write_bytes(b"topology\nSOL 300\nNA 2\n")
    paths["postion"].write_bytes(paths["topology"].read_bytes())
    CheckpointStore(tmp_path, old).complete(
        "ions", [paths["ionized"], paths["ions_tpr"], paths["postion"]],
        inputs=[paths["preion"], paths["solvent"]],
    )
    restart.commit_restart(plan)
    config = load_yaml(plan.config_path)
    assert restart._preparation_is_reusable(tmp_path, config)
    (tmp_path / "06_em/em.gro").write_bytes(b"corrupt")
    assert restart.build_restart_plan(tmp_path, plan.config_path, config, config, "archive").earliest_stage == "em"


def test_delete_moves_before_config_commit_and_keeps_unrelated_trash(tmp_path: Path, monkeypatch) -> None:
    plan = _fixture(tmp_path, "delete")
    unrelated = _write(tmp_path / ".autogmx-trash/another/keep.txt", b"keep")
    original = restart._invalidate_restart_state
    def inspect_staged(current):
        assert (tmp_path / ".autogmx-trash" / plan.restart_id / "09_md/md.xtc").read_bytes() == b"old-md.xtc"
        assert load_yaml(plan.config_path)["simulation"]["production_time_ns"] == 200
        original(current)
    monkeypatch.setattr(restart, "_invalidate_restart_state", inspect_staged)
    result = restart.commit_restart(plan)
    assert result.status == "cleaned" and result.archive_path is None
    assert unrelated.read_bytes() == b"keep"
    assert not (tmp_path / ".autogmx-trash" / plan.restart_id).exists()


def test_stop_audit_and_cancel_never_touch_results(tmp_path: Path) -> None:
    plan = _fixture(tmp_path)
    before = _baseline(plan)
    restart.cancel_restart_record(tmp_path, plan.restart_id, reason="preview cancelled")
    _assert_baseline(plan, before)
    rid = restart.begin_restart_record(tmp_path, plan.config_path, "safe")
    restart.record_restart_stopped(tmp_path, rid, actual_stop_mode="force-after-timeout", checkpoint_written=False)
    payload = json.loads((tmp_path / ".autogmx-control/restarts" / f"{rid}.json").read_text())
    assert (payload["status"], payload["requested_stop_mode"], payload["actual_stop_mode"], payload["checkpoint_written"]) == (
        "stopped", "safe", "force-after-timeout", False)
    assert payload["autogmx_version"]


@pytest.mark.parametrize("boundary", ["partial_move", "after_staging", "after_config", "after_attempt"])
def test_precommit_fault_rolls_back_every_byte(tmp_path: Path, monkeypatch, boundary: str) -> None:
    plan = _fixture(tmp_path)
    _write(tmp_path / ".autogmx-control/md_attempt.json", b'{"attempt":4}\r\n')
    before = _baseline(plan)
    if boundary == "partial_move":
        original_stage = restart._stage_artifacts
        def partial(root, moved):
            original_stage(root, moved[:1])
            raise OSError("injected move failure")
        monkeypatch.setattr(restart, "_stage_artifacts", partial)
    elif boundary == "after_staging":
        original_stage = restart._stage_artifacts
        def stage_then_fail(root, moved):
            original_stage(root, moved)
            raise OSError("injected staged failure")
        monkeypatch.setattr(restart, "_stage_artifacts", stage_then_fail)
    elif boundary == "after_config":
        def invalidate_then_fail(current):
            _write(tmp_path / "stage_status.json", b"changed")
            _write(tmp_path / "workflow_state.json", b"changed")
            raise OSError("injected invalidation failure")
        monkeypatch.setattr(restart, "_invalidate_restart_state", invalidate_then_fail)
    else:
        original_record = restart._record_attempt
        def attempt_then_fail(root, current):
            original_record(root, current)
            raise OSError("injected attempt failure")
        monkeypatch.setattr(restart, "_record_attempt", attempt_then_fail)
    with pytest.raises(OSError, match="injected"):
        restart.commit_restart(plan)
    _assert_baseline(plan, before)
    assert (tmp_path / ".autogmx-control/md_attempt.json").read_bytes() == b'{"attempt":4}\r\n'


class AbruptExit(BaseException):
    pass


@pytest.mark.parametrize("boundary", ["partial_move", "after_config", "after_attempt"])
def test_crash_recovery_rolls_back_and_is_idempotent(tmp_path: Path, monkeypatch, boundary: str) -> None:
    plan = _fixture(tmp_path)
    before = _baseline(plan)
    with monkeypatch.context() as patch:
        if boundary == "partial_move":
            original = restart._stage_artifacts
            def crash(root, moved):
                original(root, moved[:1])
                raise AbruptExit()
            patch.setattr(restart, "_stage_artifacts", crash)
        elif boundary == "after_config":
            patch.setattr(restart, "_invalidate_restart_state", lambda plan: (_ for _ in ()).throw(AbruptExit()))
        else:
            original = restart._record_attempt
            def crash(root, current):
                original(root, current)
                raise AbruptExit()
            patch.setattr(restart, "_record_attempt", crash)
        with pytest.raises(AbruptExit):
            restart.commit_restart(plan)
    with pytest.raises(restart.RestartTransactionError, match="恢复"):
        restart.assert_restart_ready(tmp_path)
    assert restart.recover_restart_transaction(tmp_path).status == "cleaned"
    assert restart.recover_restart_transaction(tmp_path) is None
    _assert_baseline(plan, before)
    assert not (tmp_path / ".autogmx-control/md_attempt.json").exists()


def test_cleanup_failure_only_retries_current_trash(tmp_path: Path, monkeypatch) -> None:
    plan = _fixture(tmp_path, "delete")
    other = _write(tmp_path / ".autogmx-trash/other/keep", b"keep")
    with monkeypatch.context() as patch:
        patch.setattr(restart, "_remove_restart_directory", lambda *args: (_ for _ in ()).throw(PermissionError("open file")))
        result = restart.commit_restart(plan)
    assert result.status == "committed" and result.pending_cleanup
    assert not (tmp_path / "09_md").exists()
    assert restart.recover_restart_transaction(tmp_path).status == "cleaned"
    assert restart.recover_restart_transaction(tmp_path) is None
    assert load_yaml(plan.config_path)["simulation"]["production_time_ns"] == 200
    assert other.read_bytes() == b"keep"


def test_error_after_durable_commit_never_restores_old_results(tmp_path: Path, monkeypatch) -> None:
    plan = _fixture(tmp_path, "delete")
    with monkeypatch.context() as patch:
        original = restart._write_json_atomic
        def committed_error(path, data):
            original(path, data)
            if path == _journal(plan) and data.get("status") == "committed":
                raise OSError("response lost after commit")
        patch.setattr(restart, "_write_json_atomic", committed_error)
        with pytest.raises(restart.RestartTransactionError, match="已提交"):
            restart.commit_restart(plan)
    assert not (tmp_path / "09_md").exists()
    assert restart.recover_restart_transaction(tmp_path).status == "cleaned"
    assert load_yaml(plan.config_path)["simulation"]["production_time_ns"] == 200


def test_unfinished_journal_blocks_new_transaction_and_commit_requires_stopped(tmp_path: Path) -> None:
    plan = _fixture(tmp_path)
    with pytest.raises(restart.RestartTransactionError):
        restart.begin_restart_record(tmp_path, plan.config_path, "safe")
    restart.cancel_restart_record(tmp_path, plan.restart_id, reason="cancelled")
    with pytest.raises(restart.RestartTransactionError, match="尚未安全停止"):
        restart.commit_restart(plan)


@pytest.mark.parametrize("change", ["config", "npt", "new_artifact"])
def test_preview_changes_require_new_plan(tmp_path: Path, change: str) -> None:
    plan = _fixture(tmp_path)
    if change == "config":
        plan.config_path.write_bytes(plan.config_path.read_bytes() + b"# manual edit\n")
    elif change == "npt":
        (tmp_path / "08_npt/npt.cpt").write_bytes(b"corrupt")
    else:
        _write(tmp_path / "reports/quality_control.md", b"new-report")
    with pytest.raises(restart.RestartTransactionError, match="计划|配置"):
        restart.commit_restart(plan)
    assert (tmp_path / "09_md/md.xtc").read_bytes() == b"old-md.xtc"


@pytest.mark.parametrize("rid", ["../escape", "..", "a/b", "a\\b", "x:y", "."])
def test_bad_restart_id_rejected(tmp_path: Path, rid: str) -> None:
    with pytest.raises(restart.RestartTransactionError):
        restart._journal_path(tmp_path, rid)


def test_forged_plan_cannot_archive_project_root(tmp_path: Path) -> None:
    plan = _fixture(tmp_path)
    forged = replace(plan, artifacts=(restart.RestartArtifact(Path("."), 1, "stage"),))
    with pytest.raises(restart.RestartTransactionError):
        restart.commit_restart(forged)
    assert plan.config_path.exists() and (tmp_path / "09_md/md.xtc").exists()


def test_corrupt_journal_refuses_cleanup_of_other_trash(tmp_path: Path, monkeypatch) -> None:
    plan = _fixture(tmp_path, "delete")
    keep = _write(tmp_path / ".autogmx-trash/other/keep", b"keep")
    with monkeypatch.context() as patch:
        patch.setattr(restart, "_remove_restart_directory", lambda *args: (_ for _ in ()).throw(PermissionError("locked")))
        restart.commit_restart(plan)
    payload = json.loads(_journal(plan).read_text(encoding="utf-8"))
    payload["destination"] = ".autogmx-trash/other"
    _journal(plan).write_text(json.dumps(payload))
    with pytest.raises(restart.RestartTransactionError, match="专属目录"):
        restart.recover_restart_transaction(tmp_path)
    assert keep.read_bytes() == b"keep"


def test_cancel_refuses_staged_crash(tmp_path: Path, monkeypatch) -> None:
    plan = _fixture(tmp_path)
    monkeypatch.setattr(restart, "_stage_artifacts", lambda *args: (_ for _ in ()).throw(AbruptExit()))
    with pytest.raises(AbruptExit):
        restart.commit_restart(plan)
    with pytest.raises(restart.RestartTransactionError, match="不能取消"):
        restart.cancel_restart_record(tmp_path, plan.restart_id, reason="unsafe cancel")


def test_symlink_in_archive_tree_cannot_be_followed(tmp_path: Path) -> None:
    plan = _fixture(tmp_path)
    outside = tmp_path.parent / f"outside-{tmp_path.name}"
    outside.mkdir()
    link = tmp_path / "restart_archive"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Creating symlinks is unavailable")
    with pytest.raises((ValueError, restart.RestartTransactionError), match="project root"):
        restart.commit_restart(plan)
    assert not list(outside.iterdir())
    assert (tmp_path / "09_md/md.xtc").exists()


@pytest.mark.parametrize("status,durable", [("staged", False), ("staged", True), ("committed", False)])
def test_journal_write_failure_before_commit_is_recoverable(tmp_path: Path, monkeypatch, status: str, durable: bool) -> None:
    plan = _fixture(tmp_path)
    before = _baseline(plan)
    with monkeypatch.context() as patch:
        original = restart._write_json_atomic
        failed = False
        def fail_once(path, data):
            nonlocal failed
            if path == _journal(plan) and data.get("status") == status and not failed:
                failed = True
                if durable:
                    original(path, data)
                raise OSError("journal unavailable")
            original(path, data)
        patch.setattr(restart, "_write_json_atomic", fail_once)
        with pytest.raises(OSError, match="journal unavailable"):
            restart.commit_restart(plan)
    restart.recover_restart_transaction(tmp_path)
    _assert_baseline(plan, before)


def test_recovery_cleaned_write_failure_can_be_retried(tmp_path: Path, monkeypatch) -> None:
    plan = _fixture(tmp_path)
    before = _baseline(plan)
    with monkeypatch.context() as patch:
        patch.setattr(restart, "_invalidate_restart_state", lambda *args: (_ for _ in ()).throw(AbruptExit()))
        with pytest.raises(AbruptExit):
            restart.commit_restart(plan)
    with monkeypatch.context() as patch:
        original = restart._write_json_atomic
        def fail_cleaned(path, data):
            if path == _journal(plan) and data.get("status") == "cleaned":
                raise OSError("journal cleaned write unavailable")
            original(path, data)
        patch.setattr(restart, "_write_json_atomic", fail_cleaned)
        with pytest.raises(OSError, match="cleaned write unavailable"):
            restart.recover_restart_transaction(tmp_path)
    assert restart.recover_restart_transaction(tmp_path).status == "cleaned"
    _assert_baseline(plan, before)


@pytest.mark.parametrize("failed_index", range(5))
def test_each_rename_failure_preserves_old_results(tmp_path: Path, monkeypatch, failed_index: int) -> None:
    plan = _fixture(tmp_path)
    before = _baseline(plan)
    original = restart._stage_artifacts
    def fail_after_moves(root, moved):
        assert len(moved) == 5
        original(root, moved[:failed_index])
        raise OSError("rename failed")
    monkeypatch.setattr(restart, "_stage_artifacts", fail_after_moves)
    with pytest.raises(OSError, match="rename failed"):
        restart.commit_restart(plan)
    _assert_baseline(plan, before)


@pytest.mark.skipif(os.name != "nt", reason="Windows replace locks only")
def test_atomic_journal_write_retries_transient_windows_lock(tmp_path: Path, monkeypatch) -> None:
    target = _write(tmp_path / "journal.json", b"old")
    original_replace = restart.os.replace
    calls = 0
    delays: list[float] = []

    def replace_once(source: Path, destination: Path) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PermissionError(5, "sharing violation")
        original_replace(source, destination)

    monkeypatch.setattr(restart.os, "replace", replace_once)
    monkeypatch.setattr(restart.time, "sleep", delays.append)
    restart._write_bytes_atomic(target, b"new")

    assert target.read_bytes() == b"new"
    assert calls == 2
    assert delays == [restart._ATOMIC_REPLACE_RETRY_DELAYS[0]]


@pytest.mark.skipif(os.name != "nt", reason="Windows replace locks only")
def test_atomic_journal_write_preserves_old_file_after_lock_exhaustion(
    tmp_path: Path, monkeypatch,
) -> None:
    target = _write(tmp_path / "journal.json", b"old")

    monkeypatch.setattr(restart.os, "replace", lambda *_args: (_ for _ in ()).throw(
        PermissionError(5, "persistent lock"),
    ))
    monkeypatch.setattr(restart.time, "sleep", lambda _delay: None)
    with pytest.raises(PermissionError, match="persistent lock"):
        restart._write_bytes_atomic(target, b"new")

    assert target.read_bytes() == b"old"
    assert not list(tmp_path.glob(".journal.json.*.tmp"))
