from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis.resume import (
    ResumeStatus,
    canonical_request_digest,
    initial_resume_state,
    inspect_resume,
    read_frozen_request,
    write_frozen_request,
    write_resume_state,
)
from analysis.scientific_identity import ANALYSIS_IMPLEMENTATION_GENERATION


def request_fixture(output_dir: Path) -> dict[str, object]:
    request = {
        "schema_version": 1,
        "mode": "single",
        "created_at": "2026-09-29T00:00:00+00:00",
        "software": {"name": "AutoGMX", "version": "0.6.27"},
        "analysis_generation": ANALYSIS_IMPLEMENTATION_GENERATION,
        "output_dir": str(output_dir.resolve()),
        "inputs": [],
        "request": {"max_analysis_frames": 5000},
    }
    request["request_digest"] = canonical_request_digest(request)
    return request


def test_digest_is_canonical_and_excludes_its_own_field():
    payload = {"schema_version": 1, "mode": "single", "request": {"max_analysis_frames": 5000}}
    reordered = {"request": {"max_analysis_frames": 5000}, "mode": "single", "schema_version": 1}
    assert canonical_request_digest(payload) == canonical_request_digest(reordered)
    assert canonical_request_digest(payload) != canonical_request_digest(
        {**payload, "request": {"max_analysis_frames": 2500}}
    )
    assert canonical_request_digest({**payload, "request_digest": "not used"}) == canonical_request_digest(payload)


def test_digest_rejects_non_json_values():
    with pytest.raises(TypeError):
        canonical_request_digest({"request": {"bad": Path("input.xtc")}})
    with pytest.raises(ValueError):
        canonical_request_digest({"request": {"bad": float("nan")}})


def test_frozen_request_is_immutable_and_state_is_atomic(tmp_path):
    request = request_fixture(tmp_path)
    write_frozen_request(tmp_path, request)
    write_frozen_request(tmp_path, request)
    assert read_frozen_request(tmp_path) == request
    write_resume_state(tmp_path, initial_resume_state(request))
    assert json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["request_digest"] == request["request_digest"]
    changed = request_fixture(tmp_path)
    changed["request"] = {"max_analysis_frames": 2500}
    changed["request_digest"] = canonical_request_digest(changed)
    with pytest.raises(ValueError, match="conflicts"):
        write_frozen_request(tmp_path, changed)


def test_state_digest_must_match_the_frozen_request(tmp_path):
    request = request_fixture(tmp_path)
    write_frozen_request(tmp_path, request)
    state = initial_resume_state(request)
    state["request_digest"] = "0" * 64
    with pytest.raises(ValueError, match="does not match"):
        write_resume_state(tmp_path, state)
    assert not (tmp_path / "state.json").exists()


def test_corrupt_digest_is_reported_without_modifying_files(tmp_path):
    request = request_fixture(tmp_path)
    write_frozen_request(tmp_path, request)
    path = tmp_path / "request.json"
    corrupt = json.loads(path.read_text(encoding="utf-8"))
    corrupt["request_digest"] = "0" * 64
    path.write_text(json.dumps(corrupt), encoding="utf-8")
    before = path.read_bytes()
    inspection = inspect_resume(tmp_path)
    assert inspection.status is ResumeStatus.CORRUPT_RESUME_MANIFEST
    assert path.read_bytes() == before


def test_unknown_schema_is_rejected_without_file_modification(tmp_path):
    request = request_fixture(tmp_path)
    request["schema_version"] = 2
    request["request_digest"] = canonical_request_digest(request)
    path = tmp_path / "request.json"
    before = b'{"existing":"metadata"}'
    path.write_bytes(before)
    with pytest.raises(ValueError, match="schema"):
        write_frozen_request(tmp_path, request)
    assert path.read_bytes() == before


def test_generation_mismatch_is_scientific_mismatch(tmp_path):
    request = request_fixture(tmp_path)
    request["analysis_generation"] = "obsolete"
    request["request_digest"] = canonical_request_digest(request)
    write_frozen_request(tmp_path, request)
    assert inspect_resume(tmp_path).status is ResumeStatus.SCIENTIFIC_MISMATCH
