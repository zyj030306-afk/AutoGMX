"""Strict canonical JSON bytes and atomic streaming publication."""

import hashlib
import json
import os
from types import MappingProxyType

import pytest

from analysis.artifact_manifest import atomic_write_json
import analysis.artifact_manifest as artifact_manifest
from analysis.provenance import canonical_json, digest_json, iter_canonical_json
from analysis.result_model import freeze_json, thaw_json
from analysis.plan import write_analysis_plan
import analysis.plan as analysis_plan


@pytest.mark.parametrize("value", [
    {"中文": [-0.0, 1e-20, "\\n", True, None], "a": (1, 2)},
    MappingProxyType({"z": (1, 2), "a": {"é": "𝄞"}}),
    {"small": 1},
])
def test_digest_preserves_legacy_canonical_bytes(value):
    expected = json.dumps(thaw_json(freeze_json(value)), sort_keys=True,
                          separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    assert canonical_json(value) == expected
    assert "".join(iter_canonical_json(value)) == expected
    assert digest_json(value) == hashlib.sha256(expected.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("bad", [{1: "bad"}, {"x": float("nan")},
                                      {"x": float("inf")}, {"x": object()}])
def test_strict_boundaries_reject_bad_values(tmp_path, bad):
    with pytest.raises((TypeError, ValueError)):
        canonical_json(bad)
    with pytest.raises((TypeError, ValueError)):
        digest_json(bad)
    with pytest.raises((TypeError, ValueError)):
        atomic_write_json(tmp_path / "bad.json", bad)


def test_atomic_writer_keeps_old_file_on_encoding_failure(tmp_path):
    path = tmp_path / "report.json"
    path.write_bytes(b"old")
    with pytest.raises(UnicodeEncodeError):
        atomic_write_json(path, {"bad": "\ud800"})
    assert path.read_bytes() == b"old"


def test_large_stream_has_bounded_chunks_and_matching_file(tmp_path):
    value = {"frames": list(range(100000)), "label": "中文"}
    chunks = list(iter_canonical_json(value))
    expected = canonical_json(value).encode("utf-8")
    assert max(map(len, chunks)) <= 65536
    assert len(chunks) > 1
    path = tmp_path / "large.json"
    atomic_write_json(path, value)
    assert path.read_bytes() == expected
    assert json.loads(path.read_text(encoding="utf-8")) == value


def test_atomic_writer_keeps_old_file_on_replace_failure(tmp_path, monkeypatch):
    path = tmp_path / "report.json"
    path.write_bytes(b"old")

    def deny_replace(source, target):
        raise PermissionError("replace denied")

    monkeypatch.setattr(artifact_manifest, "_replace_with_retry", deny_replace)
    with pytest.raises(PermissionError, match="replace denied"):
        atomic_write_json(path, {"valid": 1})
    assert path.read_bytes() == b"old"
    assert sorted(item.name for item in tmp_path.iterdir()) == ["report.json"]


def test_cyclic_json_is_rejected_without_replacing_file(tmp_path):
    value = {}
    value["cycle"] = value
    path = tmp_path / "report.json"
    path.write_bytes(b"old")
    with pytest.raises(ValueError, match="Cyclic JSON"):
        atomic_write_json(path, value)
    assert path.read_bytes() == b"old"


def test_plan_writer_keeps_pretty_bytes_and_prior_file_on_failure(tmp_path, monkeypatch):
    path = tmp_path / "analysis_plan.json"
    plan = {"中文": [1, 2], "status": "planned"}
    write_analysis_plan(path, plan)
    expected = json.dumps(plan, ensure_ascii=False, indent=2).replace("\n", os.linesep).encode("utf-8")
    assert path.read_bytes() == expected

    def deny_replace(source, target):
        raise PermissionError("replace denied")

    monkeypatch.setattr(analysis_plan, "_replace_with_retry", deny_replace)
    with pytest.raises(PermissionError, match="replace denied"):
        write_analysis_plan(path, {"changed": True})
    assert path.read_bytes() == expected
