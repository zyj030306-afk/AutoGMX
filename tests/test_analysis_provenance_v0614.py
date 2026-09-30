import hashlib
import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from uuid import UUID

import pytest

from analysis.provenance import (
    build_run_id, build_run_provenance, canonical_json, digest_json,
    hash_file_sha256, normalize_relative_path,
)


IDENTITY = {
    "identity_schema_version": 1,
    "tpr_sha256": "1" * 64,
    "source_trajectory_sha256": "2" * 64,
    "analysis_trajectory_sha256": "3" * 64,
    "start_ps": 0.0,
    "end_ps": 100000.0,
    "system_atom_count": 12034,
    "object_registry_digest": "4" * 64,
}


def test_canonical_json_is_sorted_compact_unicode_and_strict():
    assert canonical_json({"z": [1, None], "a": "蜂"}) == '{"a":"蜂","z":[1,null]}'
    assert digest_json({"b": 2, "a": 1}) == hashlib.sha256(b'{"a":1,"b":2}').hexdigest()
    for invalid in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            canonical_json(invalid)


def test_canonical_json_accepts_mappings_without_lossy_keys():
    assert canonical_json(MappingProxyType({"a": (1, 2)})) == '{"a":[1,2]}'
    with pytest.raises(TypeError, match="keys"):
        canonical_json({1: "not a JSON string key"})


def test_run_id_hashes_exact_identity():
    expected = hashlib.sha256(json.dumps(IDENTITY, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert build_run_id(**IDENTITY) == expected
    assert build_run_id(**dict(reversed(list(IDENTITY.items())))) == expected


@pytest.mark.parametrize("key,value", [
    ("identity_schema_version", 2), ("tpr_sha256", "a" * 64),
    ("source_trajectory_sha256", "b" * 64), ("analysis_trajectory_sha256", "c" * 64),
    ("start_ps", 1.0), ("end_ps", 90000.0), ("system_atom_count", 12035),
    ("object_registry_digest", "d" * 64),
])
def test_every_identity_mutation_changes_run_id(key, value):
    assert build_run_id(**IDENTITY) != build_run_id(**dict(IDENTITY, **{key: value}))


def test_full_file_hash_including_middle_and_tail(tmp_path):
    path = tmp_path / "large.xtc"
    content = bytearray(b"a" * (3 * 1024 * 1024 + 17))
    path.write_bytes(content)
    original = hash_file_sha256(path)
    assert original == hashlib.sha256(content).hexdigest()
    content[1024 * 1024 + 5] = ord("b")
    path.write_bytes(content)
    middle = hash_file_sha256(path)
    assert middle != original
    content[-1] = ord("c")
    path.write_bytes(content)
    assert hash_file_sha256(path) == hashlib.sha256(content).hexdigest()
    assert hash_file_sha256(path) != middle


def test_hash_reads_one_mib_chunks(tmp_path, monkeypatch):
    import io
    sizes = []
    payload = b"x" * (1024 * 1024 + 1)
    path = tmp_path / "file"
    path.write_bytes(payload)

    class RecordingFile(io.BytesIO):
        def read(self, size=-1):
            sizes.append(size)
            return super().read(size)

    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: RecordingFile(payload))
    assert hash_file_sha256(path) == hashlib.sha256(payload).hexdigest()
    assert sizes == [1024 * 1024] * 3


def test_normalized_paths_are_relative_posix_and_contained(tmp_path):
    assert normalize_relative_path(tmp_path, tmp_path / "data" / "md.xtc") == "data/md.xtc"
    assert normalize_relative_path(tmp_path, Path("data") / "md.xtc") == "data/md.xtc"
    for outside in (tmp_path.parent / "other.xtc", Path("..") / "other.xtc"):
        with pytest.raises(ValueError, match="outside"):
            normalize_relative_path(tmp_path, outside)


def test_symlink_cannot_escape_root(tmp_path):
    link = tmp_path / "escape"
    try:
        link.symlink_to(tmp_path.parent, target_is_directory=True)
    except OSError:
        pytest.skip("OS does not permit creating symlinks")
    with pytest.raises(ValueError, match="outside"):
        normalize_relative_path(tmp_path, link / "other.xtc")


def make_run(root, folder="data", **overrides):
    directory = root / folder
    directory.mkdir(parents=True, exist_ok=True)
    for name in ("topol.tpr", "source.xtc", "analysis.xtc", "input.gro"):
        (directory / name).write_bytes(name.encode())
    values = dict(root=root, project_id="project", workflow_version="0.6.14", analysis_version="1",
                  tpr=directory / "topol.tpr", source_trajectory=directory / "source.xtc",
                  analysis_trajectory=directory / "analysis.xtc", system_atom_count=12034,
                  object_registry={"objects": [{"id": "protein"}]}, start_ps=0.0, end_ps=100000.0)
    values.update(overrides)
    return build_run_provenance(**values)


def test_run_id_excludes_paths_timestamps_execution_and_metadata(tmp_path):
    first = make_run(tmp_path / "windows-copy", "windows/data", execution_id="first", generated_at="2026-01-01T00:00:00+00:00")
    second = make_run(tmp_path / "linux-copy", "linux/data", execution_id="second", generated_at="2026-02-01T00:00:00+00:00",
                      project_id="different", workflow_version="different", analysis_version="different", trajectory_frames=30)
    assert first.run_id == second.run_id
    assert first.execution_id != second.execution_id
    assert first.generation_timestamp != second.generation_timestamp
    assert first.tpr.relative_path != second.tpr.relative_path
    assert first.schema_version == 3
    assert first.input_structure is None
    assert first.object_registry_digest == digest_json({"objects": [{"id": "protein"}]})
    assert first.tpr.size == len(b"topol.tpr")
    assert "\\" not in first.tpr.relative_path


def test_defaults_optional_structure_and_registry_changes(tmp_path):
    first = make_run(tmp_path, input_structure=tmp_path / "data/input.gro")
    assert UUID(first.execution_id).version == 4
    assert datetime.fromisoformat(first.generation_timestamp).utcoffset() == timezone.utc.utcoffset(None)
    assert first.input_structure.relative_path == "data/input.gro"
    assert first.input_structure.sha256 == hashlib.sha256(b"input.gro").hexdigest()
    second = make_run(tmp_path, object_registry={"objects": []})
    assert first.run_id != second.run_id
    assert json.loads(canonical_json(asdict(first)))["run_id"] == first.run_id
    with pytest.raises(AttributeError):
        first.run_id = "changed"


def test_unbounded_time_range_is_preserved(tmp_path):
    run = make_run(tmp_path, start_ps=None, end_ps=None)
    assert run.start_ps is None and run.end_ps is None
    assert run.trajectory_frames is None
