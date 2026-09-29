from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

import analysis.resume as resume
from analysis.resume import (
    InputIdentity,
    OutputLeaseError,
    ResumeCancelled,
    ResumeInputRaceError,
    ResumeStatus,
    acquire_output_lease,
    canonical_request_digest,
    freeze_input_records,
    hash_input,
    initial_resume_state,
    inspect_input_records,
    inspect_resume,
    read_frozen_request,
    transition_resume_state,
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
    with acquire_output_lease(tmp_path, request["request_digest"]) as lease:
        write_resume_state(tmp_path, initial_resume_state(request), lease=lease)
    assert json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["request_digest"] == request["request_digest"]
    changed = request_fixture(tmp_path)
    changed["request"] = {"max_analysis_frames": 2500}
    changed["request_digest"] = canonical_request_digest(changed)
    with pytest.raises(ValueError, match="conflicts"):
        write_frozen_request(tmp_path, changed)


def test_conflicting_writer_cannot_overwrite_a_racing_frozen_request(tmp_path, monkeypatch):
    request = request_fixture(tmp_path)
    conflicting = request_fixture(tmp_path)
    conflicting["request"] = {"max_analysis_frames": 2500}
    conflicting["request_digest"] = canonical_request_digest(conflicting)
    existing_bytes = json.dumps(
        conflicting, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    real_link = os.link

    def create_competing_request(source, destination, *args, **kwargs):
        Path(destination).write_bytes(existing_bytes)
        return real_link(source, destination, *args, **kwargs)

    monkeypatch.setattr("analysis.resume.os.link", create_competing_request)
    with pytest.raises(ValueError, match="conflicts"):
        write_frozen_request(tmp_path, request)
    assert (tmp_path / "request.json").read_bytes() == existing_bytes


def test_identical_writer_recovers_after_an_exclusive_create_race(tmp_path, monkeypatch):
    request = request_fixture(tmp_path)
    expected = json.dumps(
        request, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    real_link = os.link

    def create_identical_request(source, destination, *args, **kwargs):
        Path(destination).write_bytes(expected)
        return real_link(source, destination, *args, **kwargs)

    monkeypatch.setattr("analysis.resume.os.link", create_identical_request)
    write_frozen_request(tmp_path, request)
    assert (tmp_path / "request.json").read_bytes() == expected


def test_state_digest_must_match_the_frozen_request(tmp_path):
    request = request_fixture(tmp_path)
    write_frozen_request(tmp_path, request)
    state = initial_resume_state(request)
    state["request_digest"] = "0" * 64
    with acquire_output_lease(tmp_path, request["request_digest"]) as lease:
        with pytest.raises(OutputLeaseError, match="does not match"):
            write_resume_state(tmp_path, state, lease=lease)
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


def test_fresh_lease_binds_final_digest_before_freezing_request(tmp_path):
    request = request_fixture(tmp_path)
    digest = request["request_digest"]
    with acquire_output_lease(tmp_path, None) as lease:
        assert lease.request_digest is None
        lease.bind_request_digest(digest)
        lease.bind_request_digest(digest)  # same-digest retry is idempotent
        with pytest.raises(OutputLeaseError) as mismatch:
            lease.bind_request_digest("0" * 64)
        assert mismatch.value.status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY
        owner_path = tmp_path / ".analysis_cache" / "resume" / "owner.json"
        assert json.loads(owner_path.read_text(encoding="utf-8"))["request_digest"] == digest
        write_frozen_request(tmp_path, request)
        write_resume_state(tmp_path, initial_resume_state(request), lease=lease)
    owner = json.loads(owner_path.read_text(encoding="utf-8"))
    assert owner["state"] == "released"
    assert owner["request_digest"] == digest
    with acquire_output_lease(tmp_path, digest) as resumed:
        assert resumed.stale is False


def test_unbound_fresh_lease_release_leaves_output_non_resumable(tmp_path):
    acquire_output_lease(tmp_path, None).close()
    owner_path = tmp_path / ".analysis_cache" / "resume" / "owner.json"
    assert json.loads(owner_path.read_text(encoding="utf-8"))["state"] == "abandoned_unbound"
    with pytest.raises(OutputLeaseError) as ambiguous:
        acquire_output_lease(tmp_path, "1" * 64)
    assert ambiguous.value.status is ResumeStatus.AMBIGUOUS_OUTPUT_OWNER


def test_process_lock_reports_active_then_stale_owner_after_crash(tmp_path):
    request = request_fixture(tmp_path)
    digest = request["request_digest"]
    write_frozen_request(tmp_path, request)
    script = """
import sys
from analysis.resume import acquire_output_lease
lease = acquire_output_lease(sys.argv[1], sys.argv[2])
print('READY', flush=True)
sys.stdin.read()
"""
    child = subprocess.Popen(
        [sys.executable, "-c", script, str(tmp_path), digest],
        cwd=Path(__file__).parents[1],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "READY"
        with pytest.raises(OutputLeaseError) as active:
            acquire_output_lease(tmp_path, digest)
        assert active.value.status is ResumeStatus.ACTIVE_OUTPUT_LOCK
        child.kill()
        child.wait(timeout=10)
        with acquire_output_lease(tmp_path, digest) as adopted:
            assert adopted.stale is True
            assert adopted.owner["pid"] == os.getpid()
            assert adopted.owner["process_created_at"] is not None
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)


@pytest.mark.parametrize("owner_payload", [
    {"pid": os.getpid()},
    {
        "pid": 123,
        "process_created_at": 1.0,
        "hostname": "foreign.invalid",
        "request_digest": "3" * 64,
        "state": "released",
        "acquired_at": "2026-09-29T00:00:00+00:00",
        "released_at": "2026-09-29T00:01:00+00:00",
    },
])
def test_malformed_or_foreign_owner_is_ambiguous(tmp_path, owner_payload):
    owner_dir = tmp_path / ".analysis_cache" / "resume"
    owner_dir.mkdir(parents=True)
    (owner_dir / "owner.json").write_text(json.dumps(owner_payload), encoding="utf-8")
    with pytest.raises(OutputLeaseError) as ambiguous:
        acquire_output_lease(tmp_path, "3" * 64)
    assert ambiguous.value.status is ResumeStatus.AMBIGUOUS_OUTPUT_OWNER


def test_lease_rejects_a_different_frozen_request_digest(tmp_path):
    request = request_fixture(tmp_path)
    write_frozen_request(tmp_path, request)
    before = (tmp_path / "request.json").read_bytes()
    with pytest.raises(OutputLeaseError) as conflict:
        acquire_output_lease(tmp_path, "4" * 64)
    assert conflict.value.status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY
    assert (tmp_path / "request.json").read_bytes() == before


def test_concrete_digest_lease_requires_an_existing_frozen_request(tmp_path):
    with pytest.raises(OutputLeaseError, match="requires a frozen request") as missing:
        acquire_output_lease(tmp_path, "6" * 64)
    assert missing.value.status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY


def test_crash_after_fresh_binding_cannot_be_resumed_without_request(tmp_path):
    lease = acquire_output_lease(tmp_path, None)
    digest = "7" * 64
    lease.bind_request_digest(digest)
    # Simulate an interrupted freeze by releasing the OS handle without
    # publishing request.json while retaining the bound owner metadata.
    lease.close()
    with pytest.raises(OutputLeaseError, match="requires a frozen request") as missing:
        acquire_output_lease(tmp_path, digest)
    assert missing.value.status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY


def test_owner_metadata_is_immutable_and_cannot_rebind_close(tmp_path):
    request = request_fixture(tmp_path)
    digest = request["request_digest"]
    write_frozen_request(tmp_path, request)
    lease = acquire_output_lease(tmp_path, digest)
    with pytest.raises(TypeError):
        lease.owner["request_digest"] = "8" * 64
    assert lease.request_digest == digest
    lease.close()
    owner_path = tmp_path / ".analysis_cache" / "resume" / "owner.json"
    assert json.loads(owner_path.read_text(encoding="utf-8"))["request_digest"] == digest


def test_unsupported_lock_error_is_ambiguous_not_active(tmp_path, monkeypatch):
    if os.name == "nt":
        import msvcrt

        monkeypatch.setattr(
            msvcrt, "locking",
            lambda *args: (_ for _ in ()).throw(OSError(errno.ENOTSUP, "unsupported lock")),
        )
    else:
        import fcntl

        monkeypatch.setattr(
            fcntl, "flock",
            lambda *args: (_ for _ in ()).throw(OSError(errno.ENOTSUP, "unsupported lock")),
        )
    with pytest.raises(OutputLeaseError) as ambiguous:
        acquire_output_lease(tmp_path, None)
    assert ambiguous.value.status is ResumeStatus.AMBIGUOUS_OUTPUT_OWNER


@pytest.mark.parametrize("terminal", ["completed", "failed", "cancelled"])
def test_state_transitions_preserve_digest_and_history_atomically(tmp_path, terminal):
    request = request_fixture(tmp_path)
    digest = request["request_digest"]
    write_frozen_request(tmp_path, request)
    with acquire_output_lease(tmp_path, digest) as lease:
        write_resume_state(tmp_path, initial_resume_state(request), lease=lease)
        transition_resume_state(
            tmp_path, "preparing_environment", request_digest=digest, lease=lease,
        )
        transition_resume_state(tmp_path, "running", request_digest=digest, lease=lease)
        final = transition_resume_state(tmp_path, terminal, request_digest=digest, lease=lease)
        assert final["request_digest"] == digest
        assert [entry["state"] for entry in final["history"]] == [
            "created", "preparing_environment", "running", terminal,
        ]
        state_path = tmp_path / "state.json"
        before = state_path.read_bytes()
        with pytest.raises(OutputLeaseError, match="does not match"):
            transition_resume_state(
                tmp_path, "completed", request_digest="5" * 64, lease=lease,
            )
        assert state_path.read_bytes() == before


def test_state_writes_require_a_live_matching_output_lease(tmp_path):
    request = request_fixture(tmp_path)
    digest = request["request_digest"]
    state = initial_resume_state(request)
    write_frozen_request(tmp_path, request)
    with pytest.raises(TypeError, match="lease"):
        write_resume_state(tmp_path, state)

    closed = acquire_output_lease(tmp_path, digest)
    closed.close()
    with pytest.raises(OutputLeaseError, match="closed"):
        write_resume_state(tmp_path, state, lease=closed)

    other = tmp_path / "other"
    other.mkdir()
    foreign = acquire_output_lease(other, None)
    foreign.bind_request_digest(digest)
    try:
        with pytest.raises(OutputLeaseError, match="does not match"):
            write_resume_state(tmp_path, state, lease=foreign)
    finally:
        foreign.close()

    with acquire_output_lease(tmp_path, digest) as lease:
        write_resume_state(tmp_path, state, lease=lease)


def test_same_lease_serializes_competing_state_transitions(tmp_path, monkeypatch):
    request = request_fixture(tmp_path)
    digest = request["request_digest"]
    write_frozen_request(tmp_path, request)
    entered_write = threading.Event()
    release_write = threading.Event()
    second_done = threading.Event()
    results: list[tuple[str, object]] = []
    real_atomic_write_json = resume.atomic_write_json

    def block_first_terminal_write(path, payload):
        if Path(path).name == "state.json" and payload.get("state") == "completed":
            entered_write.set()
            assert release_write.wait(timeout=5)
        return real_atomic_write_json(path, payload)

    monkeypatch.setattr("analysis.resume.atomic_write_json", block_first_terminal_write)
    with acquire_output_lease(tmp_path, digest) as lease:
        write_resume_state(tmp_path, initial_resume_state(request), lease=lease)
        transition_resume_state(
            tmp_path, "preparing_environment", request_digest=digest, lease=lease,
        )
        transition_resume_state(tmp_path, "running", request_digest=digest, lease=lease)

        def transition(target):
            try:
                value = transition_resume_state(
                    tmp_path, target, request_digest=digest, lease=lease,
                )
            except Exception as exc:  # result is asserted below
                results.append((target, exc))
            else:
                results.append((target, value))
            if target == "failed":
                second_done.set()

        first = threading.Thread(target=transition, args=("completed",))
        second = threading.Thread(target=transition, args=("failed",))
        first.start()
        assert entered_write.wait(timeout=5)
        second.start()
        assert not second_done.wait(timeout=0.2)
        release_write.set()
        first.join(timeout=5)
        second.join(timeout=5)

    by_target = dict(results)
    assert by_target["completed"]["state"] == "completed"
    assert isinstance(by_target["failed"], ValueError)
    persisted = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert persisted["state"] == "completed"
    assert [entry["state"] for entry in persisted["history"]] == [
        "created", "preparing_environment", "running", "completed",
    ]


def test_inspection_never_creates_output_ownership_metadata(tmp_path):
    request = request_fixture(tmp_path)
    write_frozen_request(tmp_path, request)
    before = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    inspect_resume(tmp_path)
    after = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    assert after == before
    assert not (tmp_path / ".analysis_cache").exists()


def test_freeze_input_records_hashes_shared_file_once_and_records_exact_identity(tmp_path, monkeypatch):
    source = tmp_path / "trajectory.xtc"
    source.write_bytes(b"exact input bytes")
    calls = 0
    real_hash_input = hash_input

    def count_hashes(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_hash_input(*args, **kwargs)

    monkeypatch.setattr("analysis.resume.hash_input", count_hashes)
    records = freeze_input_records({"trajectory": [source], "backup": [source]})
    expected = hashlib.sha256(source.read_bytes()).hexdigest()
    assert calls == 1
    assert records == (
        InputIdentity("trajectory", str(source), str(source.resolve()), source.stat().st_size, expected),
        InputIdentity("backup", str(source), str(source.resolve()), source.stat().st_size, expected),
    )
    calls = 0
    checks = inspect_input_records(records)
    assert calls == 1
    assert [check.status for check in checks] == ["exact", "exact"]


def test_inspect_input_records_reports_missing_changed_and_relocation_without_writes(tmp_path):
    source = tmp_path / "original" / "system.tpr"
    source.parent.mkdir()
    source.write_bytes(b"frozen bytes")
    record = freeze_input_records({"topology": [source]})[0]
    source.unlink()
    before = sorted(tmp_path.rglob("*"))
    missing = inspect_input_records((record,))
    assert missing[0].status == "missing"
    assert missing[0].actual_sha256 is None and missing[0].matched_path is None
    assert sorted(tmp_path.rglob("*")) == before

    source.write_bytes(b"wrong replacement")
    changed = inspect_input_records((record,))
    assert changed[0].status == "changed"
    assert changed[0].matched_path == source.resolve()

    source.unlink()
    wrong_same_name = tmp_path / "relocated" / "system.tpr"
    wrong_same_name.parent.mkdir()
    wrong_same_name.write_bytes(b"wrong replacement")
    wrong = inspect_input_records((record,), proposed_relocations={"topology": wrong_same_name})
    assert wrong[0].status == "changed"

    replacement = tmp_path / "elsewhere" / "renamed.tpr"
    replacement.parent.mkdir()
    replacement.write_bytes(b"frozen bytes")
    relocated = inspect_input_records((record,), proposed_relocations={"topology": replacement})
    assert relocated[0].status == "relocated"
    assert relocated[0].matched_path == replacement.resolve()
    assert record.original_path == str(source)
    assert not (tmp_path / "state.json").exists()


def test_hash_input_reports_progress_and_honors_chunk_boundary_cancellation(tmp_path):
    source = tmp_path / "large.xtc"
    source.write_bytes(b"a" * (1024 * 1024) + b"b" * 23)
    progress: list[tuple[Path, int, int]] = []
    identity = hash_input("trajectory", source, progress=lambda *args: progress.append(args))
    assert [item[1:] for item in progress] == [(1024 * 1024, source.stat().st_size), (source.stat().st_size, source.stat().st_size)]
    assert identity.size_bytes == source.stat().st_size

    cancelled = threading.Event()

    def stop_after_first_chunk(path, bytes_read, total):
        if bytes_read == 1024 * 1024:
            cancelled.set()

    with pytest.raises(ResumeCancelled, match="hashing cancelled"):
        hash_input("trajectory", source, cancel_event=cancelled, progress=stop_after_first_chunk)


def test_hash_input_rejects_racing_input_content(tmp_path):
    source = tmp_path / "race.xtc"
    source.write_bytes(b"a" * 16)

    def replace_after_read(path, bytes_read, total):
        source.write_bytes(b"b" * 16)

    with pytest.raises(ResumeInputRaceError):
        hash_input("trajectory", source, progress=replace_after_read)


def _inject_symlink_cache_race(monkeypatch, unsafe_path: Path, target: Path) -> None:
    """Make resolve follow a newly unsafe path after its first link check."""
    real_no_links = resume._no_links
    real_resolve = Path.resolve
    unsafe_checks = 0

    def recheck_as_unsafe(path):
        nonlocal unsafe_checks
        if Path(path) == unsafe_path:
            unsafe_checks += 1
            if unsafe_checks > 1:
                raise ValueError(f"Symlink or reparse point is not allowed: {unsafe_path}")
        return real_no_links(path)

    def resolve_to_target(path, *args, **kwargs):
        if path == unsafe_path:
            return real_resolve(target, *args, **kwargs)
        return real_resolve(path, *args, **kwargs)

    monkeypatch.setattr("analysis.resume._no_links", recheck_as_unsafe)
    monkeypatch.setattr(Path, "resolve", resolve_to_target)


def test_inspect_input_cache_rejects_original_path_replaced_by_symlink(tmp_path, monkeypatch):
    target = tmp_path / "target.xtc"
    original = tmp_path / "original.xtc"
    target.write_bytes(b"exact bytes")
    original.write_bytes(b"exact bytes")
    records = freeze_input_records({"cached": [target], "trajectory": [original]})
    _inject_symlink_cache_race(monkeypatch, original, target)

    with pytest.raises(ValueError, match="Symlink or reparse"):
        inspect_input_records(records)


def test_inspect_input_cache_rejects_symlink_proposed_relocation(tmp_path, monkeypatch):
    target = tmp_path / "target.xtc"
    original = tmp_path / "original.xtc"
    proposed = tmp_path / "proposed.xtc"
    target.write_bytes(b"exact bytes")
    original.write_bytes(b"exact bytes")
    proposed.write_bytes(b"exact bytes")
    records = freeze_input_records({"cached": [target], "trajectory": [original]})
    original.unlink()
    _inject_symlink_cache_race(monkeypatch, proposed, target)

    with pytest.raises(ValueError, match="Symlink or reparse"):
        inspect_input_records(records, proposed_relocations={"trajectory": proposed})


def test_freeze_input_cache_rejects_path_swapped_to_symlink_before_cache_reuse(tmp_path, monkeypatch):
    target = tmp_path / "target.xtc"
    alias = tmp_path / "alias.xtc"
    target.write_bytes(b"exact bytes")
    alias.write_bytes(b"exact bytes")
    _inject_symlink_cache_race(monkeypatch, alias, target)
    with pytest.raises(ValueError, match="Symlink or reparse"):
        freeze_input_records({"cached": [target], "trajectory": [alias]})
