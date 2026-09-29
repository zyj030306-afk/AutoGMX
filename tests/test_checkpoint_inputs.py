from pathlib import Path
import json
import os

from workflow.checkpoint import CheckpointStore


def test_checkpoint_detects_input_replaced_at_same_path(tmp_path: Path) -> None:
    source, output = tmp_path / "input.pdb", tmp_path / "output.pdb"
    source.write_text("first\n", encoding="utf-8")
    output.write_text("result\n", encoding="utf-8")
    store = CheckpointStore(tmp_path / "project", {"stable": True})
    store.complete("convert", [output], inputs=[source])
    assert store.is_complete("convert", [output], inputs=[source])
    source.write_text("second\n", encoding="utf-8")
    assert not store.is_complete("convert", [output], inputs=[source])


def test_checkpoint_detects_output_modified_at_same_path(tmp_path: Path) -> None:
    output = tmp_path / "trajectory.xtc"
    output.write_bytes(b"original")
    store = CheckpointStore(tmp_path / "project", {"stable": True})
    store.complete("md", [output])
    assert store.is_complete("md", [output])
    output.write_bytes(b"modified")
    assert not store.is_complete("md", [output])


def test_checkpoint_refreshes_timestamp_when_output_content_is_unchanged(tmp_path: Path) -> None:
    output = tmp_path / "component.pdb"
    output.write_text("same bytes\n", encoding="utf-8")
    store = CheckpointStore(tmp_path / "project", {"stable": True})
    store.complete("structure", [output])
    marker = store.marker("structure")
    before = json.loads(marker.read_text(encoding="utf-8"))["output_fingerprints"]

    stat = output.stat()
    os.utime(output, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

    assert store.is_complete("structure", [output])
    after = json.loads(marker.read_text(encoding="utf-8"))["output_fingerprints"]
    assert before[0]["sha256"] == after[0]["sha256"]
    assert before[0]["mtime_ns"] != after[0]["mtime_ns"]


def test_checkpoint_rejects_different_requested_output_list(tmp_path: Path) -> None:
    first, second = tmp_path / "first.dat", tmp_path / "second.dat"
    first.write_text("one", encoding="utf-8")
    second.write_text("two", encoding="utf-8")
    store = CheckpointStore(tmp_path / "project", {"stable": True})
    store.complete("step", [first])
    assert not store.is_complete("step", [second])


def test_legacy_checkpoint_is_upgraded_with_output_fingerprints(tmp_path: Path) -> None:
    output = tmp_path / "result.dat"
    output.write_text("result", encoding="utf-8")
    store = CheckpointStore(tmp_path / "project", {"stable": True})
    store.complete("step", [output])
    marker = store.marker("step")
    payload = json.loads(marker.read_text(encoding="utf-8"))
    payload.pop("output_fingerprints")
    marker.write_text(json.dumps(payload), encoding="utf-8")
    assert store.is_complete("step", [output])
    upgraded = json.loads(marker.read_text(encoding="utf-8"))
    assert upgraded["output_fingerprints"][0]["sha256"]


def test_config_hash_migrates_only_with_exact_stage_inputs_and_outputs(
    tmp_path: Path,
) -> None:
    source, output = tmp_path / "input.gro", tmp_path / "result.gro"
    source.write_text("input\n", encoding="utf-8")
    output.write_text("result\n", encoding="utf-8")
    root = tmp_path / "project"
    old_store = CheckpointStore(root, {"old_defaults": True})
    old_store.complete("restrained_em", [output], inputs=[source])
    old_hash = old_store.config_hash

    new_store = CheckpointStore(root, {"new_defaults": True})
    assert new_store.is_complete("restrained_em", [output], inputs=[source])

    marker = json.loads(new_store.marker("restrained_em").read_text(encoding="utf-8"))
    assert marker["config_hash"] == new_store.config_hash
    migration = marker["metadata"]["config_hash_migrations"][-1]
    assert migration["previous_config_hash"] == old_hash
    assert migration["current_config_hash"] == new_store.config_hash
    assert "stage-input" in migration["basis"]
    assert new_store.is_complete("restrained_em", [output], inputs=[source])
    repeated = json.loads(new_store.marker("restrained_em").read_text(encoding="utf-8"))
    assert len(repeated["metadata"]["config_hash_migrations"]) == 1


def test_config_hash_migration_rejects_changed_or_unrecorded_stage_inputs(
    tmp_path: Path,
) -> None:
    source, output = tmp_path / "input.gro", tmp_path / "result.gro"
    source.write_text("original\n", encoding="utf-8")
    output.write_text("result\n", encoding="utf-8")
    root = tmp_path / "project"
    old_store = CheckpointStore(root, {"old_defaults": True})
    old_store.complete("with_inputs", [output], inputs=[source])
    old_store.complete("without_inputs", [output])

    source.write_text("changed\n", encoding="utf-8")
    new_store = CheckpointStore(root, {"new_defaults": True})
    assert not new_store.is_complete("with_inputs", [output], inputs=[source])
    assert not new_store.is_complete("without_inputs", [output])


def test_config_hash_migration_rejects_changed_output_content(tmp_path: Path) -> None:
    source, output = tmp_path / "input.gro", tmp_path / "result.gro"
    source.write_text("input\n", encoding="utf-8")
    output.write_text("original\n", encoding="utf-8")
    root = tmp_path / "project"
    CheckpointStore(root, {"old_defaults": True}).complete(
        "restrained_em", [output], inputs=[source],
    )

    output.write_text("changed\n", encoding="utf-8")
    new_store = CheckpointStore(root, {"new_defaults": True})
    assert not new_store.is_complete("restrained_em", [output], inputs=[source])
