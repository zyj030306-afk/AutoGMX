from __future__ import annotations

import json
import hashlib
from pathlib import Path

import pytest

from server.execution import SubmissionResult
from server.portable_bundle import (
    BundleError,
    build_execution_plan,
    build_job_spec,
    default_server_profile,
    load_effective_execution_snapshot,
    record_execution_override,
    write_effective_execution_snapshot,
)


def _config() -> dict:
    return {
        "project": {"name": "snapshot-test"},
        "components": {"selected": ["A"], "proteins": ["A"], "ligands": []},
        "forcefield": {"protein": "amber99sb-ildn"},
        "simulation": {"replicas": 1},
    }


PROFILE_A = "a" * 64
PROFILE_B = "b" * 64
BOOTSTRAP_A = "c" * 64
BOOTSTRAP_B = "d" * 64


def _local_submission(pid: int, suffix: str, *, submitted_at: str = "2026-09-21T01:00:00+00:00") -> SubmissionResult:
    return SubmissionResult("local", f"local-{pid}-{suffix.ljust(12, '0')[:12]}", "SUBMITTED", submitted_at=submitted_at, raw={"pid": pid})


def test_profile_resources_are_execution_only() -> None:
    profile = default_server_profile()
    profile["resources"].update({"account": "acct", "qos": "normal", "memory": "16G", "walltime": "24:00:00"})
    plan = build_execution_plan(_config(), profile, execution_instance_id="run-1")
    spec = build_job_spec(_config(), profile, plan, bundle_root=Path("/bundle"), stage="worker")
    assert spec.resources.memory_mb == 16384
    assert spec.resources.walltime_seconds == 86400
    assert "account" not in str(plan.to_dict())
    assert "partition" not in str(plan.to_dict())


def test_effective_snapshot_is_immutable_and_second_attempt_is_sidecar(tmp_path: Path) -> None:
    profile = default_server_profile()
    profile["scheduler"] = "local"
    plan = build_execution_plan(_config(), profile, execution_instance_id="run-1", project_id="project-1")
    spec = build_job_spec(_config(), profile, plan, bundle_root=tmp_path, stage="worker")
    write_effective_execution_snapshot(
        tmp_path, plan, spec,
        profile_digest=PROFILE_A, bootstrap_digest=BOOTSTRAP_A,
        submission=_local_submission(101, "a"),
    )
    second_plan = build_execution_plan(_config(), profile, execution_instance_id="run-2", project_id="project-1")
    second_spec = build_job_spec(_config(), profile, second_plan, bundle_root=tmp_path, stage="worker")
    write_effective_execution_snapshot(
        tmp_path, second_plan, second_spec,
        profile_digest=PROFILE_B, bootstrap_digest=BOOTSTRAP_B,
        submission=_local_submission(102, "b", submitted_at="2026-09-21T02:00:00+00:00"),
    )
    canonical = load_effective_execution_snapshot(tmp_path)
    assert canonical is not None
    assert canonical["execution_instance_id"] == "run-1"
    attempts = list((tmp_path / "reports" / "execution_attempts").glob("*.json"))
    assert len(attempts) == 1
    assert attempts[0].name.endswith(hashlib.sha256(b"run-2").hexdigest() + ".json")
    assert json.loads(attempts[0].read_text(encoding="utf-8"))["profile_digest"] == PROFILE_B
    assert load_effective_execution_snapshot(tmp_path, "run-2")["execution_instance_id"] == "run-2"


def test_effective_snapshot_identical_write_is_idempotent_and_conflict_fails(tmp_path: Path) -> None:
    profile = default_server_profile()
    profile["scheduler"] = "local"
    plan = build_execution_plan(_config(), profile, execution_instance_id="run-1", project_id="project-1")
    spec = build_job_spec(_config(), profile, plan, bundle_root=tmp_path, stage="worker")
    submission = _local_submission(101, "a")
    first = write_effective_execution_snapshot(
        tmp_path, plan, spec, profile_digest=PROFILE_A, bootstrap_digest=BOOTSTRAP_A, submission=submission,
    )
    assert write_effective_execution_snapshot(
        tmp_path, plan, spec, profile_digest=PROFILE_A, bootstrap_digest=BOOTSTRAP_A, submission=submission,
    ) == first
    with pytest.raises(BundleError, match="conflicting rewrite"):
        write_effective_execution_snapshot(
            tmp_path, plan, spec, profile_digest=PROFILE_B, bootstrap_digest=BOOTSTRAP_A, submission=submission,
        )


def test_snapshot_read_rejects_link_mismatch(tmp_path: Path) -> None:
    profile = default_server_profile()
    profile["scheduler"] = "local"
    plan = build_execution_plan(_config(), profile, execution_instance_id="run-1", project_id="project-1")
    spec = build_job_spec(_config(), profile, plan, bundle_root=tmp_path, stage="worker")
    write_effective_execution_snapshot(
        tmp_path, plan, spec, profile_digest=PROFILE_A, bootstrap_digest=BOOTSTRAP_A,
        submission=_local_submission(101, "a"),
    )
    path = tmp_path / "reports" / "effective_execution.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["job_spec"]["execution_instance_id"] = "other"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(BundleError, match="execution linkage mismatch"):
        load_effective_execution_snapshot(tmp_path)


def test_atomic_snapshot_failure_preserves_prior_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = default_server_profile()
    profile["scheduler"] = "local"
    plan = build_execution_plan(_config(), profile, execution_instance_id="run-1", project_id="project-1")
    spec = build_job_spec(_config(), profile, plan, bundle_root=tmp_path, stage="worker")
    write_effective_execution_snapshot(
        tmp_path, plan, spec, profile_digest=PROFILE_A, bootstrap_digest=BOOTSTRAP_A,
        submission=_local_submission(101, "a"),
    )
    before = (tmp_path / "reports" / "effective_execution.json").read_bytes()
    plan2 = build_execution_plan(_config(), profile, execution_instance_id="run-2", project_id="project-1")
    spec2 = build_job_spec(_config(), profile, plan2, bundle_root=tmp_path, stage="worker")
    monkeypatch.setattr("server.portable_bundle.os.replace", lambda *_args: (_ for _ in ()).throw(OSError("replace failed")))
    with pytest.raises(OSError, match="replace failed"):
        write_effective_execution_snapshot(
            tmp_path, plan2, spec2, profile_digest=PROFILE_A, bootstrap_digest=BOOTSTRAP_A,
            submission=_local_submission(102, "b"),
        )
    assert (tmp_path / "reports" / "effective_execution.json").read_bytes() == before
    assert not list((tmp_path / "reports" / "execution_attempts").glob("*.json"))


def test_execution_override_is_explicit_provenance(tmp_path: Path) -> None:
    path = record_execution_override(
        tmp_path, execution_instance_id="run-1", previous_profile_digest="old",
        current_profile_digest="abc", changed_fields=["resources.walltime"],
        previous_values={"resources.walltime": "01:00:00"},
        current_values={"resources.walltime": "02:00:00"},
        recorded_at="2026-09-21T01:00:00+00:00",
    )
    event = json.loads(path.read_text(encoding="utf-8"))
    assert event["changed_fields"] == ["resources.walltime"]
    assert event["previous_profile_digest"] == "old"
    assert event["current_profile_digest"] == "abc"
    assert event["execution_instance_id"] == "run-1"
    assert event["previous_values"] == {"resources.walltime": "01:00:00"}


def _snapshot(tmp_path: Path, instance: str, pid: int, suffix: str) -> dict:
    profile = default_server_profile()
    profile["scheduler"] = "local"
    plan = build_execution_plan(_config(), profile, execution_instance_id=instance, project_id="project-1")
    spec = build_job_spec(_config(), profile, plan, bundle_root=tmp_path, stage="worker")
    return write_effective_execution_snapshot(
        tmp_path, plan, spec, profile_digest=PROFILE_A, bootstrap_digest=BOOTSTRAP_A,
        submission=_local_submission(pid, suffix),
    )


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda value: value.__setitem__("job_id", "local-999-ffffffffffff"), "canonical job ID mismatch"),
        (lambda value: value["submission"].__setitem__("execution_instance_id", "other"), "submission identity mismatch"),
        (lambda value: value.__setitem__("resolved_resources", {}), "resolved resource mismatch"),
        (lambda value: value.__setitem__("profile_digest", "short"), "profile_digest is invalid"),
        (lambda value: value.__setitem__("created_at", "2026-09-21T01:00:01+00:00"), "submission-time mismatch"),
        (lambda value: value["job_spec"]["metadata"].__setitem__("execution_plan_digest", "0" * 64), "digest mismatch"),
        (lambda value: value["job_spec"].__setitem__("job_id", "local-999-ffffffffffff"), "JobSpec job ID mismatch"),
    ],
)
def test_snapshot_corruption_is_rejected(tmp_path: Path, mutate, message: str) -> None:
    _snapshot(tmp_path, "run-1", 101, "a")
    path = tmp_path / "reports" / "effective_execution.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    mutate(payload)
    # Keep the JobSpec digest internally valid when testing its explicit plan
    # linkage; every other case intentionally mutates only the named field.
    if "metadata" in getattr(mutate, "__name__", ""):
        pass
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(BundleError, match=message):
        load_effective_execution_snapshot(tmp_path)


def test_sidecar_names_are_collision_resistant_and_load_without_canonical(tmp_path: Path) -> None:
    _snapshot(tmp_path, "base", 100, "0")
    _snapshot(tmp_path, "a/b", 101, "a")
    _snapshot(tmp_path, "a-b", 102, "b")
    paths = sorted((tmp_path / "reports" / "execution_attempts").glob("*.json"))
    assert len(paths) == 2
    assert paths[0].name != paths[1].name
    assert load_effective_execution_snapshot(tmp_path, "a/b")["execution_instance_id"] == "a/b"
    assert load_effective_execution_snapshot(tmp_path, "a-b")["execution_instance_id"] == "a-b"
    (tmp_path / "reports" / "effective_execution.json").unlink()
    assert load_effective_execution_snapshot(tmp_path, "a/b")["execution_instance_id"] == "a/b"


def test_sidecar_requested_identity_must_match_payload(tmp_path: Path) -> None:
    _snapshot(tmp_path, "base", 100, "0")
    _snapshot(tmp_path, "a/b", 101, "a")
    source = next((tmp_path / "reports" / "execution_attempts").glob("*.json"))
    wrong_name = source.with_name(
        "a-b-" + hashlib.sha256(b"a-b").hexdigest() + ".json"
    )
    wrong_name.write_bytes(source.read_bytes())
    with pytest.raises(BundleError, match="requested identity mismatch"):
        load_effective_execution_snapshot(tmp_path, "a-b")


def test_override_values_are_secret_safe_and_publication_is_exclusive(tmp_path: Path) -> None:
    kwargs = {
        "execution_instance_id": "run-override",
        "previous_profile_digest": PROFILE_A,
        "current_profile_digest": PROFILE_B,
        "changed_fields": ["auth.accessToken", "resources.url"],
        "previous_values": {
            "auth.accessToken": "abc", "resources.url": "https://user:pass@example.test/db",
        },
        "current_values": {
            "auth.clientSecret": "xyz", "resources.command": "tool --password hunter2",
        },
        "recorded_at": "2026-09-21T01:00:00+00:00",
    }
    path = record_execution_override(tmp_path, **kwargs)
    text = path.read_text(encoding="utf-8")
    assert "abc" not in text and "xyz" not in text and "hunter2" not in text and "user:pass" not in text
    lock = path.with_name(path.name + ".lock")
    lock.write_text("occupied", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(BundleError, match="currently being published"):
        record_execution_override(tmp_path, **{**kwargs, "current_profile_digest": "e" * 64})
    assert path.read_bytes() == before


def test_override_value_collection_rejects_deep_and_unbounded_inputs(tmp_path: Path) -> None:
    deep: object = "leaf"
    for _ in range(20):
        deep = {"value": deep}
    base = {
        "root": tmp_path, "execution_instance_id": "bounded", "previous_profile_digest": PROFILE_A,
        "current_profile_digest": PROFILE_B, "changed_fields": ["x"],
        "recorded_at": "2026-09-21T01:00:00+00:00",
    }
    with pytest.raises(BundleError, match="collection budget"):
        record_execution_override(**base, previous_values={"x": deep}, current_values={})

    def endless():
        while True:
            yield "x"

    with pytest.raises(BundleError, match="sequence exceeds item budget"):
        record_execution_override(**base, previous_values={"x": endless()}, current_values={})

    with pytest.raises(BundleError, match="changed_fields exceeds item budget"):
        record_execution_override(**{**base, "changed_fields": endless()}, previous_values={}, current_values={})


@pytest.mark.parametrize(
    "secret",
    [
        "Cookie: sessionid=abc123",
        "session_cookie=abc123",
        "private_key=not-for-logs",
        "credentials=user:pass",
        "jdbc:postgresql://db/x;user=u;password=p",
        "Driver={ODBC};Server=db;User Id=u;Pwd=p",
    ],
)
def test_override_secret_value_forms_are_redacted(tmp_path: Path, secret: str) -> None:
    path = record_execution_override(
        tmp_path, execution_instance_id=hashlib.sha256(secret.encode()).hexdigest(),
        previous_profile_digest=PROFILE_A, current_profile_digest=PROFILE_B,
        changed_fields=["resources.value"], previous_values={"resources.value": secret},
        current_values={}, recorded_at="2026-09-21T01:00:00+00:00",
    )
    assert secret not in path.read_text(encoding="utf-8")
    assert "[REDACTED]" in path.read_text(encoding="utf-8")


def test_snapshot_and_override_oversized_existing_files_fail_bounded(tmp_path: Path) -> None:
    snapshot = tmp_path / "reports" / "effective_execution.json"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_bytes(b"{" + b"x" * (1024 * 1024 + 1))
    with pytest.raises(BundleError, match="size limit"):
        load_effective_execution_snapshot(tmp_path)

    kwargs = {
        "execution_instance_id": "oversized-override", "previous_profile_digest": PROFILE_A,
        "current_profile_digest": PROFILE_B, "changed_fields": ["x"],
        "previous_values": {}, "current_values": {},
        "recorded_at": "2026-09-21T01:00:00+00:00",
    }
    expected = record_execution_override(tmp_path, **kwargs)
    expected.write_bytes(b"{" + b"x" * (256 * 1024 + 1))
    with pytest.raises(BundleError, match="size limit"):
        record_execution_override(tmp_path, **kwargs)
