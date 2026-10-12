"""Target-side discovery and fail-closed runtime checks."""

from __future__ import annotations

import importlib.util
import hashlib
import json
import os
import py_compile
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from server.execution import (
    CancelResult, DuplicateSubmissionError, SchedulerStatus, SubmissionResult,
    execution_submission_lock, read_authoritative_execution,
    record_authoritative_execution,
)
from server.portable_bundle import (
    build_execution_plan, build_job_spec, default_server_profile,
    prepare_effective_execution_snapshot, prepare_execution_override,
    write_effective_execution_snapshot,
)


ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = _load("portable_bundle_verify_runtime", "server/bundle_templates/bundle_verify.py")
runner = _load("portable_bundle_runner_runtime", "server/bundle_templates/bundle_runner.py")


def test_runner_authenticates_sibling_verifier_before_any_top_level_code(tmp_path: Path) -> None:
    launcher = tmp_path / "bundle" / "launcher"
    outside = tmp_path / "outside"
    launcher.mkdir(parents=True)
    outside.mkdir()
    shutil.copy2(ROOT / "server/bundle_templates/bundle_runner.py", launcher / "bundle_runner.py")
    shutil.copy2(ROOT / "server/bundle_templates/bundle_verify.py", launcher / "bundle_verify.py")
    sentinel = tmp_path / "sentinel.txt"
    malicious = (
        "import os\nfrom pathlib import Path\n"
        "Path(os.environ['AUTOGMX_TEST_SENTINEL']).write_text('executed', encoding='utf-8')\n"
    )
    (outside / "bundle_verify.py").write_text(malicious, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(outside)
    env["AUTOGMX_TEST_SENTINEL"] = str(sentinel)

    # Plant timestamp-based bytecode that is valid for the authentic source's
    # timestamp and size but whose code writes the sentinel. A cache-aware
    # SourceFileLoader would execute this even though the source hash is sound.
    verifier_path = launcher / "bundle_verify.py"
    authentic_source = verifier_path.read_bytes()
    malicious_prefix = (
        b"import os\nfrom pathlib import Path\n"
        b"Path(os.environ['AUTOGMX_TEST_SENTINEL']).write_text('pyc', encoding='utf-8')\n"
    )
    assert len(malicious_prefix) < len(authentic_source)
    malicious_source = malicious_prefix + b"#" * (len(authentic_source) - len(malicious_prefix))
    malicious_path = tmp_path / "malicious_bundle_verify.py"
    malicious_path.write_bytes(malicious_source)
    cache_timestamp = int(time.time()) - 10
    os.utime(malicious_path, (cache_timestamp, cache_timestamp))
    pyc_path = Path(importlib.util.cache_from_source(str(verifier_path)))
    # The D: test wrapper routes PYTHONPYCACHEPREFIX to an isolated cache;
    # create the complete parent chain without touching the source tree.
    pyc_path.parent.mkdir(parents=True, exist_ok=True)
    py_compile.compile(
        str(malicious_path), cfile=str(pyc_path), dfile=str(verifier_path),
        doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP,
    )
    os.utime(verifier_path, (cache_timestamp, cache_timestamp))

    source_run = subprocess.run(
        [sys.executable, str(launcher / "bundle_runner.py"), "--help"],
        cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30, check=False,
    )
    assert source_run.returncode == 0
    assert "usage:" in source_run.stdout.lower()
    assert not sentinel.exists(), "external bundle_verify top-level code executed"

    (launcher / "bundle_verify.py").write_text(malicious, encoding="utf-8")
    modified_run = subprocess.run(
        [sys.executable, str(launcher / "bundle_runner.py"), "check"],
        cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30, check=False,
    )
    assert modified_run.returncode == 2
    assert "bundle verifier integrity mismatch" in modified_run.stderr
    assert not sentinel.exists(), "modified bundle_verify top-level code executed"


def test_bootstrap_handoff_is_bound_to_all_export_hashes(monkeypatch: pytest.MonkeyPatch) -> None:
    profile = default_server_profile()
    profile["bootstrap"]["steps"] = [{"type": "module", "value": "gromacs"}]
    hashes = {
        "manifest_file_sha256": "a" * 64,
        "profile_file_sha256": "b" * 64,
        "bootstrap_script_sha256": "c" * 64,
        "bootstrap_digest": "d" * 64,
    }
    marker = ":".join(hashes.values())
    monkeypatch.setenv("AUTOGMX_BOOTSTRAP_HANDOFF", marker)
    for operation in ("run", "resume", "status", "cancel"):
        runner._require_bootstrap_handoff(operation, profile, **hashes)
    monkeypatch.setenv("AUTOGMX_BOOTSTRAP_HANDOFF", "stale:" + marker)
    with pytest.raises(RuntimeError, match="completed trusted launcher bootstrap handoff"):
        runner._require_bootstrap_handoff("run", profile, **hashes)
    monkeypatch.delenv("AUTOGMX_BOOTSTRAP_HANDOFF", raising=False)
    runner._require_bootstrap_handoff("check", profile, **hashes)
    runner._require_bootstrap_handoff("dry-run", profile, **hashes)
    runner._require_bootstrap_handoff("run", default_server_profile(), **hashes)


def _submission_context(scheduler: str) -> dict:
    profile = default_server_profile()
    profile["scheduler"] = scheduler
    return {
        "manifest": {
            "deployment_profile_digest": runner._profile_digest(profile),
            "deployment_profile": profile,
        },
        "profile": profile,
        "project": {"project": {"name": "runtime-test"}},
        "python_executable": "/usr/bin/python3",
        "python_info": {"version": "3.14"},
        "gromacs_executable": "/opt/gmx",
        "gromacs_info": {"version_output": "GROMACS 2026.1"},
        "scheduler": scheduler,
        "scheduler_info": {"status": "PASS"},
        "autogmx_command": ["autogmx-server"],
        "dependency_rows": [],
        "capability_rows": [],
    }


@contextmanager
def _unlocked(_root):
    yield


def _submission_api(backend, *, read=lambda _root: None, records=None, snapshot_writer=None):
    records = records if records is not None else []

    def record(_root, **payload):
        records.append(payload)
        return payload

    return {
        "LocalBackend": lambda: backend,
        "SlurmBackend": lambda: backend,
        "execution_submission_lock": _unlocked,
        "read_authoritative_execution": read,
        "record_authoritative_execution": record,
        "write_effective_execution_snapshot": snapshot_writer or (lambda *_args, **_kwargs: {}),
        "record_execution_override": lambda *_args, **_kwargs: None,
        "prepare_effective_execution_snapshot": prepare_effective_execution_snapshot,
        "prepare_execution_override": prepare_execution_override,
        "build_execution_plan": build_execution_plan,
        "build_job_spec": build_job_spec,
    }


def _real_submission_api(backend, *, record=record_authoritative_execution, snapshot_writer=None):
    return {
        "LocalBackend": lambda: backend,
        "SlurmBackend": lambda: backend,
        "execution_submission_lock": execution_submission_lock,
        "read_authoritative_execution": read_authoritative_execution,
        "record_authoritative_execution": record,
        "write_effective_execution_snapshot": snapshot_writer or (lambda *_args, **_kwargs: {}),
        "record_execution_override": lambda *_args, **_kwargs: None,
        "prepare_effective_execution_snapshot": prepare_effective_execution_snapshot,
        "prepare_execution_override": prepare_execution_override,
        "build_execution_plan": build_execution_plan,
        "build_job_spec": build_job_spec,
    }


def test_scheduler_auto_slurm_and_local_are_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify.shutil, "which", lambda name: f"/bin/{name}" if name in {"sbatch", "squeue", "scancel"} else None)
    assert verify.detect_scheduler({"scheduler": "auto"}) == ("slurm", {"status": "REQUIRED/PASS"})
    monkeypatch.setattr(verify.shutil, "which", lambda _name: None)
    assert verify.detect_scheduler({"scheduler": "auto"}) == ("local", {"status": "REQUIRED/PASS"})
    kind, info = verify.detect_scheduler({"scheduler": "slurm"})
    assert kind == "slurm" and info["status"] == "REQUIRED/MISSING"


def test_confined_loader_rejects_profile_symlink_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "bundle"
    outside = tmp_path / "outside.yaml"
    (root / "config").mkdir(parents=True)
    outside.write_text("schema_version: 2\n", encoding="utf-8")
    link = root / "config/server_profile.yaml"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    monkeypatch.setattr(verify, "ROOT", root)
    with pytest.raises(RuntimeError, match="escapes root"):
        verify.load_confined_yaml("config/server_profile.yaml")


def test_preflight_profile_tamper_blocks_before_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    profile = default_server_profile()
    project = {"project": {"name": "tamper"}}
    (tmp_path / "config").mkdir()
    (tmp_path / "launcher").mkdir()
    profile_path = tmp_path / "config/server_profile.yaml"
    project_path = tmp_path / "config/project.yaml"
    bootstrap_path = tmp_path / "server_bootstrap.sh"
    import yaml
    profile_path.write_text(yaml.safe_dump(profile), encoding="utf-8", newline="\n")
    project_path.write_text(yaml.safe_dump(project), encoding="utf-8", newline="\n")
    bootstrap_path.write_text("#!/usr/bin/env bash\n", encoding="utf-8", newline="\n")
    profile_sha = hashlib.sha256(profile_path.read_bytes()).hexdigest()
    bootstrap_sha = hashlib.sha256(bootstrap_path.read_bytes()).hexdigest()
    manifest = {
        "server_profile": "config/server_profile.yaml",
        "project_config": "config/project.yaml",
        "deployment_profile_file_sha256": profile_sha,
        "bootstrap_script_sha256": bootstrap_sha,
        "bootstrap_digest": runner._bootstrap_digest(profile),
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    manifest_sha = hashlib.sha256((tmp_path / "manifest.json").read_bytes()).hexdigest()
    (tmp_path / "SHA256SUMS").write_text("", encoding="utf-8")
    profile["bootstrap"]["steps"] = [{"type": "activation", "value": "conda activate injected"}]
    profile_path.write_text(yaml.safe_dump(profile), encoding="utf-8", newline="\n")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "EXPECTED_PROFILE_FILE_SHA256", profile_sha)
    monkeypatch.setattr(runner, "EXPECTED_BOOTSTRAP_SCRIPT_SHA256", bootstrap_sha)
    monkeypatch.setattr(runner, "EXPECTED_BOOTSTRAP_DIGEST", manifest["bootstrap_digest"])
    monkeypatch.setattr(runner, "EXPECTED_MANIFEST_FILE_SHA256", manifest_sha)
    monkeypatch.setattr(runner, "verify_checksums", lambda: [])
    monkeypatch.setattr(runner, "detect_python", lambda _profile: (_ for _ in ()).throw(AssertionError("discovery ran")))
    code, context = runner._preflight()
    assert code == 2 and context is None
    assert "re-export is required" in capsys.readouterr().err


def test_python_directory_is_rejected_without_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify, "_run", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("probe ran")))
    executable, info = verify.detect_python({"python": {"executable": str(tmp_path)}})
    assert executable is None
    assert "not an executable file" in info["errors"][0]


def test_gromacs_probe_requires_real_version_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify.shutil, "which", lambda name: "/opt/gmx" if name == "gmx" else None)
    monkeypatch.setattr(verify, "_run", lambda command, timeout=20: (0, "GROMACS version: 2026.1"))
    executable, info = verify.detect_gromacs({"gromacs": {"executable": "auto"}})
    assert executable == "/opt/gmx"
    assert "version" in info["version_output"]
    monkeypatch.setattr(verify, "_run", lambda command, timeout=20: (127, "missing shared library"))
    executable, info = verify.detect_gromacs({"gromacs": {"executable": "auto"}})
    assert executable is None and info["errors"]


def test_autogmx_discovery_prefers_workflow_command(tmp_path: Path) -> None:
    (tmp_path / "bin").mkdir()
    workflow = tmp_path / "bin" / "autogmx-workflow"
    server = tmp_path / "bin" / "autogmx-server"
    workflow.write_text("", encoding="utf-8")
    server.write_text("", encoding="utf-8")
    command = runner._autogmx_command({"autogmx": {"root": str(tmp_path)}}, "python3")
    assert command == [str(workflow)]
    assert runner._target_args(command, "resume")[-3:] == ["resume", "--config", str(runner.ROOT / "config" / "project.yaml")]


def test_runtime_provenance_has_bounded_fields_and_no_environment_dump(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOKEN", "should-not-appear")
    payload = verify.runtime_provenance(
        "/usr/bin/python3", {"version": "3.14"}, "/opt/gmx", {"version_output": "GROMACS 2026.1"},
        "local", {"status": "REQUIRED/PASS", "password": "scheduler-secret"},
        [{"name": "GROMACS", "status": "REQUIRED/PASS", "authorization": "Bearer nope"}],
        autogmx={"version": "0.6.17", "status": "PASS", "diagnostic": "token=hidden"},
    )
    assert payload["python"]["version"] == "3.14"
    assert payload["autogmx"]["version"] == "0.6.17"
    assert "environment" not in payload
    assert "TOKEN" not in str(payload)
    assert "scheduler-secret" not in str(payload)
    assert "Bearer nope" not in str(payload)
    assert len(payload["required_dependency_status"]) == 1


def test_runtime_provenance_strict_allowlists_redact_adversarial_values() -> None:
    payload = verify.runtime_provenance(
        "/usr/bin/python3", {"version": "3.14", "api-key": "hidden"},
        "/opt/gmx", {"version_output": "GROMACS"}, "slurm",
        {"status": "PASS", "accessToken": "hidden", "diagnostic": "Basic dXNlcjpwYXNz"},
        [{"name": "GROMACS", "status": "PASS", "credentials": "hidden"}],
        autogmx={
            "version": "0.6.17", "status": "PASS", "clientSecret": "hidden",
            "error": "postgres://user:pass@example/db",
            "probe_output": "-----BEGIN PRIVATE KEY-----\nsecret",
        },
    )
    text = json.dumps(payload)
    assert "hidden" not in text and "user:pass" not in text and "PRIVATE KEY" not in text
    assert payload["scheduler"]["diagnostic"] == "[REDACTED]"
    assert payload["autogmx"]["error"] == "[REDACTED]"
    with pytest.raises(RuntimeError, match="unsupported type"):
        verify.runtime_provenance(
            "/usr/bin/python3", {"version": object()}, "/opt/gmx", {"version_output": "GROMACS"},
            "local", {"status": "PASS"}, [],
        )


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
def test_runtime_provenance_secret_value_forms_are_redacted(secret: str) -> None:
    payload = verify.runtime_provenance(
        "/usr/bin/python3", {"version": "3.14"}, "/opt/gmx", {"version_output": "GROMACS"},
        "slurm", {"status": "PASS", "diagnostic": secret}, [],
        autogmx={"version": "0.6.17", "status": "PASS"},
    )
    assert secret not in json.dumps(payload)
    assert payload["scheduler"]["diagnostic"] == "[REDACTED]"


def test_runtime_provenance_bounds_lists_and_strings() -> None:
    with pytest.raises(RuntimeError, match="string limit"):
        verify.runtime_provenance(
            "/" + "p" * 5000, {"version": "3.14"}, "/opt/gmx", {"version_output": "GROMACS"},
            "local", {"status": "PASS"}, [],
            autogmx={"version": "0.6.17", "status": "PASS"},
        )
    payload = verify.runtime_provenance(
        "/usr/bin/python3", {"version": "3.14"}, "/opt/gmx", {"version_output": "GROMACS"},
        "local", {"status": "PASS"}, [{"name": str(index), "status": "PASS"} for index in range(500)],
        autogmx={"version": "0.6.17", "status": "PASS"},
    )
    assert len(payload["required_dependency_status"]) == 128


def test_runtime_provenance_consumes_generator_with_fixed_budget() -> None:
    consumed = {"count": 0}

    def rows():
        while True:
            consumed["count"] += 1
            yield {"name": str(consumed["count"]), "status": "PASS"}

    payload = verify.runtime_provenance(
        "/usr/bin/python3", {"version": "3.14"}, "/opt/gmx", {"version_output": "GROMACS"},
        "local", {"status": "PASS"}, rows(),
    )
    assert len(payload["required_dependency_status"]) == 128
    assert consumed["count"] == 128


def test_probe_output_is_killed_at_hard_capture_limit() -> None:
    code, output = verify.run_probe([sys.executable, "-c", "print('x' * 200000)"])
    assert code == 125
    assert "output limit exceeded" in output
    assert len(output.encode("utf-8")) < 70 * 1024


def test_runtime_provenance_write_requires_execution_snapshot_job_linkage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    with pytest.raises(RuntimeError, match="linkage"):
        verify.write_runtime_provenance({"execution_instance_id": "run-1", "job_id": "local-1"})
    profile = default_server_profile()
    profile["scheduler"] = "slurm"
    project = {"project": {"name": "provenance"}}
    plan = build_execution_plan(project, profile, execution_instance_id="run-1", project_id="project-1")
    spec = build_job_spec(project, profile, plan, bundle_root=tmp_path)
    result = SubmissionResult("slurm", "9001", "SUBMITTED")
    accepted_evidence = prepare_effective_execution_snapshot(
        plan, spec, resolved_environment={}, profile_digest="a" * 64, bootstrap_digest="b" * 64,
    )
    snapshot = write_effective_execution_snapshot(
        tmp_path, plan, spec, profile_digest="a" * 64, bootstrap_digest="b" * 64,
        submission=result,
    )
    record_authoritative_execution(
        tmp_path, execution_instance_id="run-1", project_id="project-1",
        scheduler="slurm", backend="slurm", job_id=None, state="SUBMITTING",
        submission={}, execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )
    record_authoritative_execution(
        tmp_path, execution_instance_id="run-1", project_id="project-1",
        scheduler="slurm", backend="slurm", job_id=result.job_id, state="SUBMITTED",
        submission={**result.to_dict(), "accepted_evidence": accepted_evidence}, execution_plan_digest=plan.digest,
        job_spec_digest=spec.digest,
    )
    payload = verify.runtime_provenance(
        "/usr/bin/python3", {"version": "3.14"}, "/opt/gmx", {"version_output": "GROMACS"},
        "slurm", {"status": "PASS"}, [], autogmx={"version": "0.6.17", "status": "PASS"},
    )
    payload.update({
        "execution_instance_id": "run-1", "job_id": result.job_id,
        "snapshot": {
            "schema_version": 1, "execution_instance_id": "run-1", "project_id": "project-1",
            "scheduler": "slurm", "backend": "slurm", "job_id": result.job_id,
            "resolved_resources": snapshot["resolved_resources"],
            "execution_plan_digest": snapshot["execution_plan_digest"],
            "job_spec_digest": snapshot["job_spec_digest"], "created_at": snapshot["created_at"],
        },
    })
    path = verify.write_runtime_provenance(payload)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["snapshot"]["execution_plan_digest"] == plan.digest
    assert "authorization" not in payload
    assert verify.write_runtime_provenance(payload) == path
    conflicting = dict(payload)
    conflicting["os"] = "different"
    with pytest.raises(RuntimeError, match="conflicting runtime provenance"):
        verify.write_runtime_provenance(conflicting)
    mismatched = dict(payload)
    mismatched["job_id"] = "9002"
    with pytest.raises(RuntimeError, match="linkage mismatch"):
        verify.write_runtime_provenance(mismatched)


@pytest.mark.parametrize("corruption", ["command", "project", "schema", "job", "unsuccessful"])
def test_runtime_provenance_reuses_authoritative_snapshot_validation(
    corruption: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    profile = default_server_profile()
    profile["scheduler"] = "slurm"
    project = {"project": {"name": "provenance"}}
    plan = build_execution_plan(project, profile, execution_instance_id="run-corrupt", project_id="project-corrupt")
    spec = build_job_spec(project, profile, plan, bundle_root=tmp_path)
    result = SubmissionResult("slurm", "9100", "SUBMITTED")
    accepted = prepare_effective_execution_snapshot(
        plan, spec, resolved_environment={}, profile_digest="a" * 64, bootstrap_digest="b" * 64,
    )
    snapshot = write_effective_execution_snapshot(
        tmp_path, plan, spec, profile_digest="a" * 64, bootstrap_digest="b" * 64,
        submission=result,
    )
    record_authoritative_execution(
        tmp_path, execution_instance_id=plan.execution_instance_id, project_id=plan.project_id,
        scheduler="slurm", backend="slurm", job_id=None, state="SUBMITTING", submission={},
        execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )
    record_authoritative_execution(
        tmp_path, execution_instance_id=plan.execution_instance_id, project_id=plan.project_id,
        scheduler="slurm", backend="slurm", job_id=result.job_id, state="SUBMITTED",
        submission={**result.to_dict(), "accepted_evidence": accepted},
        execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )
    path = tmp_path / "reports" / "effective_execution.json"
    persisted = json.loads(path.read_text(encoding="utf-8"))
    if corruption == "command":
        persisted["job_spec"]["command"].append("--tampered")
    elif corruption == "project":
        persisted["project_id"] = "other-project"
    elif corruption == "schema":
        persisted["schema_version"] = 99
    elif corruption == "job":
        persisted["job_id"] = "not-a-slurm-job"
        persisted["submission"]["job_id"] = "not-a-slurm-job"
    else:
        persisted["submission"]["status"] = "FAILED"
    path.write_text(json.dumps(persisted), encoding="utf-8")
    payload = verify.runtime_provenance(
        "/usr/bin/python3", {"version": "3.14"}, "/opt/gmx", {"version_output": "GROMACS"},
        "slurm", {"status": "PASS"}, [], autogmx={"version": "0.6.17", "status": "PASS"},
    )
    payload.update({
        "execution_instance_id": plan.execution_instance_id, "job_id": result.job_id,
        "snapshot": {"schema_version": 1, "execution_plan_digest": snapshot["execution_plan_digest"], "job_spec_digest": snapshot["job_spec_digest"]},
    })
    with pytest.raises(Exception):
        verify.write_runtime_provenance(payload)


def test_runtime_provenance_delayed_writer_cannot_replace_newer_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    destination = tmp_path / "reports" / "runtime_environment.json"
    destination.parent.mkdir(parents=True)
    newer = b'{"execution_instance_id":"newer"}\n'
    destination.write_bytes(newer)
    snapshot = {
        "schema_version": 1, "execution_instance_id": "old", "project_id": "project",
        "scheduler": "slurm", "backend": "slurm", "job_id": "9",
        "resolved_resources": {}, "execution_plan_digest": "a" * 64,
        "job_spec_digest": "b" * 64, "created_at": "2026-09-21T00:00:00+00:00",
    }
    accepted = dict(snapshot)
    authority = {
        "execution_instance_id": "old", "project_id": "project", "scheduler": "slurm",
        "backend": "slurm", "job_id": "9", "execution_plan_digest": "a" * 64,
        "job_spec_digest": "b" * 64,
        "submission": {"submitted_at": snapshot["created_at"], "accepted_evidence": accepted},
    }
    newer_authority = {**authority, "execution_instance_id": "newer"}
    calls = {"count": 0}

    def records(_root, _instance):
        calls["count"] += 1
        return (snapshot, authority) if calls["count"] == 1 else (snapshot, newer_authority)

    monkeypatch.setattr(verify, "_validated_execution_records", records)
    payload = {
        "execution_instance_id": "old", "job_id": "9",
        "scheduler": {"kind": "slurm", "status": "PASS"},
        "snapshot": {
            "schema_version": 1, "execution_instance_id": "old", "project_id": "project",
            "scheduler": "slurm", "backend": "slurm", "job_id": "9", "resolved_resources": {},
            "execution_plan_digest": "a" * 64, "job_spec_digest": "b" * 64, "created_at": "2026-09-21T00:00:00+00:00",
        },
        "required_dependency_status": [], "modules": [],
    }
    with pytest.raises(RuntimeError, match="changed during|linkage mismatch"):
        verify.write_runtime_provenance(payload)
    assert destination.read_bytes() == newer


def test_standalone_provenance_uses_shared_admission_lock_and_allows_fast_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    profile = default_server_profile()
    profile["scheduler"] = "local"
    project = {"project": {"name": "fast-exit"}}
    plan = build_execution_plan(project, profile, execution_instance_id="fast-exit", project_id="fast-project")
    spec = build_job_spec(project, profile, plan, bundle_root=tmp_path)
    result = SubmissionResult("local", "local-999-aaaaaaaaaaaa", "SUBMITTED", raw={"pid": 999})
    snapshot = write_effective_execution_snapshot(
        tmp_path, plan, spec, profile_digest="a" * 64, bootstrap_digest="b" * 64,
        submission=result,
    )
    accepted = prepare_effective_execution_snapshot(
        plan, spec, resolved_environment={}, profile_digest="a" * 64, bootstrap_digest="b" * 64,
    )
    record_authoritative_execution(
        tmp_path, execution_instance_id=plan.execution_instance_id, project_id=plan.project_id,
        scheduler="local", backend="local", job_id=None, state="SUBMITTING", submission={},
        execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )
    record_authoritative_execution(
        tmp_path, execution_instance_id=plan.execution_instance_id, project_id=plan.project_id,
        scheduler="local", backend="local", job_id=result.job_id, state="SUBMITTED",
        submission={**result.to_dict(), "accepted_evidence": accepted},
        execution_plan_digest=plan.digest, job_spec_digest=spec.digest,
    )
    # PID 999 is intentionally dead; historical publication must still work.
    monkeypatch.setattr("server.execution._owner_alive", lambda _pid: False)
    payload = verify.runtime_provenance(
        "/usr/bin/python3", {"version": "3.14"}, "/opt/gmx", {"version_output": "GROMACS"},
        "local", {"status": "PASS"}, [], autogmx={"version": "0.6.17", "status": "PASS"},
    )
    payload.update({
        "execution_instance_id": plan.execution_instance_id, "job_id": result.job_id,
        "snapshot": {
            "schema_version": 1, "execution_instance_id": plan.execution_instance_id,
            "project_id": plan.project_id, "scheduler": "local", "backend": "local",
            "job_id": result.job_id, "resolved_resources": snapshot["resolved_resources"],
            "execution_plan_digest": snapshot["execution_plan_digest"],
            "job_spec_digest": snapshot["job_spec_digest"], "created_at": snapshot["created_at"],
        },
    })
    assert verify.write_runtime_provenance(payload).is_file()


@pytest.fixture
def publication_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Real admission/authority/snapshot/provenance; only backend probes are fake."""
    calls = {"submit": 0, "status": 0, "cancel": 0}

    class Backend:
        def submit(self, _spec):
            calls["submit"] += 1
            return SubmissionResult("slurm", str(9300 + calls["submit"]), "SUBMITTED")

        def status(self, job_id):
            calls["status"] += 1
            return SchedulerStatus(backend="slurm", job_id=job_id, state="FAILED")

        def cancel(self, job_id):
            calls["cancel"] += 1
            return CancelResult("slurm", job_id, True)

    context = _submission_context("slurm")
    api = _real_submission_api(Backend(), snapshot_writer=write_effective_execution_snapshot)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: api)
    monkeypatch.setattr(runner, "_preflight", lambda *_args: (0, context))
    monkeypatch.setattr(runner, "_worker_command", lambda *_args: ["autogmx-server"])
    monkeypatch.setattr(runner, "_autogmx_version", lambda *_args: {"version": "0.6.17", "status": "PASS"})
    monkeypatch.setattr(runner, "write_runtime_provenance", verify.write_runtime_provenance)
    assert runner._run_submission(context) == 0
    return context, calls


@pytest.mark.parametrize("operation", ["status", "cancel"])
def test_delayed_provenance_rejected_after_authority_transition_and_new_submit(
    operation: str, publication_runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    context, calls = publication_runner
    destination = tmp_path / "reports" / "runtime_environment.json"
    old_payload = json.loads(destination.read_text(encoding="utf-8"))
    delayed = threading.Event()
    resume = threading.Event()
    errors = []

    @contextmanager
    def delayed_lock(root, **kwargs):
        if threading.current_thread() is writer:
            delayed.set()
            assert resume.wait(5), "test did not resume delayed publisher"
        with execution_submission_lock(root, **kwargs):
            yield

    def publish():
        try:
            verify.write_runtime_provenance(old_payload)
        except Exception as exc:
            errors.append(exc)

    writer = threading.Thread(target=publish, daemon=True)
    monkeypatch.setattr("server.execution.execution_submission_lock", delayed_lock)
    writer.start()
    try:
        assert delayed.wait(5), "publisher did not reach admission"
        assert getattr(runner, "_" + operation)() == 0
        assert calls[operation] == 1
        assert read_authoritative_execution(tmp_path)["state"] == (
            "FAILED" if operation == "status" else "CANCELLED"
        )
        # A new real runner attempt publishes newer provenance without nesting
        # the shared lock in either the authority or provenance writer.
        assert runner._run_submission(context) == 0
        newer = destination.read_bytes()
        assert json.loads(newer)["execution_instance_id"] != old_payload["execution_instance_id"]
    finally:
        resume.set()
        writer.join(5)
    assert not writer.is_alive(), "provenance writer deadlocked"
    assert len(errors) == 1 and isinstance(errors[0], RuntimeError)
    assert "linkage mismatch" in str(errors[0])
    assert destination.read_bytes() == newer
    assert calls["submit"] == 2
    assert not (tmp_path / ".autogmx-control" / "execution-submit.lock").exists()


@pytest.mark.parametrize("operation", ["status", "cancel"])
def test_authority_transition_cannot_enter_provenance_final_compare_replace_window(
    operation: str, publication_runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _context, calls = publication_runner
    destination = tmp_path / "reports" / "runtime_environment.json"
    payload = json.loads(destination.read_text(encoding="utf-8"))
    destination.unlink()  # Force publication rather than the idempotent fast path.
    authority = read_authoritative_execution(tmp_path)
    replace = os.replace
    attempted = []

    def interleaved_replace(source, target):
        if Path(target) == destination:
            # This callback runs AFTER provenance's final comparison. The
            # transition must fail before contacting the scheduler at all.
            attempted.append(getattr(runner, "_" + operation)())
            assert read_authoritative_execution(tmp_path) == authority
        return replace(source, target)

    monkeypatch.setattr(os, "replace", interleaved_replace)
    assert verify.write_runtime_provenance(payload) == destination
    assert attempted == [2]
    assert calls[operation] == 0
    assert json.loads(destination.read_text(encoding="utf-8")) == payload
    # Contention is immediate/fail-closed, not a nested wait; normal status and
    # cancel still work once standalone provenance releases ownership.
    assert getattr(runner, "_" + operation)() == 0
    assert calls[operation] == 1


def test_authority_writer_defaults_to_admission_lock_with_explicit_held_path(tmp_path: Path) -> None:
    kwargs = {
        "execution_instance_id": "lock-test", "project_id": "project",
        "scheduler": "slurm", "job_id": None, "state": "SUBMITTING",
        "execution_plan_digest": "a" * 64, "job_spec_digest": "b" * 64,
    }
    with execution_submission_lock(tmp_path):
        with pytest.raises(DuplicateSubmissionError, match="being admitted"):
            record_authoritative_execution(tmp_path, **kwargs)
        assert read_authoritative_execution(tmp_path) is None
        assert record_authoritative_execution(tmp_path, lock_held=True, **kwargs)["state"] == "SUBMITTING"
    assert record_authoritative_execution(tmp_path, **kwargs)["state"] == "SUBMITTING"


def test_submission_rechecks_authoritative_state_inside_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Backend:
        def submit(self, _spec):
            raise AssertionError("duplicate submit reached backend")

    active = {"state": "SUBMITTED", "job_id": "77", "execution_instance_id": "first"}
    api = _submission_api(Backend(), read=lambda _root: active)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: api)
    monkeypatch.setattr(runner, "_worker_command", lambda *_args: ["autogmx-server"])
    assert runner._run_submission(_submission_context("slurm")) == 0


@pytest.mark.parametrize("failure_point", ["backend_exception", "active_record", "snapshot"])
def test_post_fence_failures_block_retry_and_submit_once(
    failure_point: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"submit": 0}

    class Backend:
        def submit(self, _spec):
            calls["submit"] += 1
            if failure_point == "backend_exception":
                raise RuntimeError("interrupted submit")
            return SubmissionResult("slurm", "9001", "SUBMITTED")

    def record(root, **kwargs):
        if failure_point == "active_record" and kwargs.get("state") == "SUBMITTED":
            raise OSError("post-acceptance authority failure")
        return record_authoritative_execution(root, **kwargs)

    def snapshot(*_args, **_kwargs):
        if failure_point == "snapshot":
            raise OSError("post-acceptance snapshot failure")
        return {}

    api = _real_submission_api(Backend(), record=record, snapshot_writer=snapshot)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: api)
    monkeypatch.setattr(runner, "_worker_command", lambda *_args: ["autogmx-server"])
    monkeypatch.setattr(runner, "_write_run_provenance", lambda *_args, **_kwargs: None)
    assert runner._run_submission(_submission_context("slurm")) == 2
    authority = read_authoritative_execution(tmp_path)
    assert authority["state"] in {"SUBMITTING", "SUBMITTED"}
    if failure_point in {"active_record", "snapshot"} and authority["state"] == "SUBMITTED":
        evidence = authority["submission"]["accepted_evidence"]
        assert evidence["execution_instance_id"] == authority["execution_instance_id"]
        assert evidence["job_spec_digest"] == authority["job_spec_digest"]
        assert authority["job_id"] == "9001"
    assert runner._run_submission(_submission_context("slurm")) in {0, 2}
    assert calls["submit"] == 1


@pytest.mark.parametrize("case", ["oversized_gromacs", "deep_profile"])
def test_predictable_publication_failures_block_before_submit(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"submit": 0}

    class Backend:
        def submit(self, _spec):
            calls["submit"] += 1
            return SubmissionResult("slurm", "9200", "SUBMITTED")

    context = _submission_context("slurm")
    if case == "oversized_gromacs":
        context["gromacs_info"] = {"version_output": "G" * 5000}
    else:
        deep: object = "leaf"
        for _ in range(20):
            deep = {"nested": deep}
        context["manifest"]["deployment_profile"] = {"deep": deep}
        context["manifest"]["deployment_profile_digest"] = "f" * 64
    api = _real_submission_api(Backend())
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: api)
    monkeypatch.setattr(runner, "_worker_command", lambda *_args: ["autogmx-server"])
    assert runner._run_submission(context) == 2
    assert calls["submit"] == 0
    assert read_authoritative_execution(tmp_path) is None


def test_resume_after_retryable_terminal_state_gets_fresh_execution_uuid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = default_server_profile()
    profile["scheduler"] = "slurm"
    project = {"project": {"name": "runtime-test"}}
    old_plan = build_execution_plan(project, profile, execution_instance_id="old-attempt", project_id="project-old")
    old_spec = build_job_spec(project, profile, old_plan, bundle_root=tmp_path)
    record_authoritative_execution(
        tmp_path, execution_instance_id="old-attempt", project_id=old_plan.project_id,
        scheduler="slurm", backend="slurm", job_id=None, state="SUBMITTING",
        submission={}, execution_plan_digest=old_plan.digest, job_spec_digest=old_spec.digest,
    )
    record_authoritative_execution(
        tmp_path, execution_instance_id="old-attempt", project_id=old_plan.project_id,
        scheduler="slurm", backend="slurm", job_id=None, state="FAILED",
        submission=SubmissionResult("slurm", status="FAILED", ambiguous=False).to_dict(),
        execution_plan_digest=old_plan.digest, job_spec_digest=old_spec.digest,
    )
    captured = {}

    class Backend:
        def submit(self, spec):
            captured["instance"] = spec.execution_instance_id
            return SubmissionResult("slurm", "9002", "SUBMITTED")

    api = _real_submission_api(Backend(), snapshot_writer=lambda *_args, **_kwargs: {
        "schema_version": 1, "execution_plan_digest": captured.get("plan", "x"), "job_spec_digest": "x",
    })
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: api)
    monkeypatch.setattr(runner, "_worker_command", lambda *_args: ["autogmx-server"])
    monkeypatch.setattr(runner, "_write_run_provenance", lambda *_args, **_kwargs: None)
    assert runner._run_submission(_submission_context("slurm"), resume=True) == 0
    assert captured["instance"] != "old-attempt"
    __import__("uuid").UUID(captured["instance"])


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"schema_version": 2},
        {
            "schema_version": 2, "execution_instance_id": "run", "project_id": "project",
            "scheduler": "slurm", "backend": "local", "state": "SUBMITTED", "job_id": "9",
            "execution_plan_digest": "a" * 64, "job_spec_digest": "b" * 64,
            "submission_started_at": "2026-09-21T00:00:00+00:00", "updated_at": "2026-09-21T00:00:00+00:00",
            "submission": {},
        },
        {
            "schema_version": 2, "execution_instance_id": "run", "project_id": "project",
            "scheduler": "slurm", "backend": "slurm", "state": "ALIEN", "job_id": None,
            "execution_plan_digest": "a" * 64, "job_spec_digest": "b" * 64,
            "submission_started_at": "2026-09-21T00:00:00+00:00", "updated_at": "2026-09-21T00:00:00+00:00",
            "submission": {},
        },
    ],
)
def test_malformed_or_inconsistent_authority_blocks_submission(
    payload: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / ".autogmx-control" / "execution.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(payload), encoding="utf-8")

    class Backend:
        def submit(self, _spec):
            raise AssertionError("invalid ownership reached backend")

    api = _real_submission_api(Backend())
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: api)
    assert runner._run_submission(_submission_context("slurm")) == 2


@pytest.mark.parametrize("kind", ["failed", "ambiguous"])
def test_unsuccessful_submission_records_identity_but_not_snapshot(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = SubmissionResult(
        "slurm", status="AMBIGUOUS" if kind == "ambiguous" else "FAILED",
        ambiguous=kind == "ambiguous", diagnostic=kind,
    )

    class Backend:
        def submit(self, _spec):
            return result

    records: list[dict] = []

    def forbidden_snapshot(*_args, **_kwargs):
        raise AssertionError("snapshot written before an unambiguous successful submit")

    def record(root, **kwargs):
        payload = record_authoritative_execution(root, **kwargs)
        records.append(payload)
        return payload

    api = _real_submission_api(Backend(), record=record, snapshot_writer=forbidden_snapshot)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: api)
    monkeypatch.setattr(runner, "_worker_command", lambda *_args: ["autogmx-server"])
    assert runner._run_submission(_submission_context("slurm")) == 2
    assert records[-1]["state"] == ("UNKNOWN_OUTCOME" if kind == "ambiguous" else "FAILED")
    assert records[-1]["execution_instance_id"]
    assert read_authoritative_execution(tmp_path) == records[-1]
    assert not (tmp_path / ".autogmx-control" / "execution-submit.lock").exists()


@pytest.mark.parametrize(
    ("scheduler", "result"),
    [
        ("local", SubmissionResult("local", "local-101-aaaaaaaaaaaa", "SUBMITTED", raw={"pid": 101})),
        ("slurm", SubmissionResult("slurm", "9001", "SUBMITTED")),
    ],
)
def test_snapshot_is_written_only_after_backend_success(
    scheduler: str, result: SubmissionResult, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = {"started": False, "snapshotted": False}

    class Backend:
        def submit(self, _spec):
            state["started"] = True
            return result

    def write_snapshot(_root, plan, spec, **_kwargs):
        assert state["started"]
        assert plan.execution_instance_id == spec.execution_instance_id
        state["snapshotted"] = True
        return {"schema_version": 1, "execution_plan_digest": plan.digest, "job_spec_digest": spec.digest}

    api = _submission_api(Backend(), snapshot_writer=write_snapshot)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: api)
    monkeypatch.setattr(runner, "_worker_command", lambda *_args: ["autogmx-server"])
    monkeypatch.setattr(runner, "_write_run_provenance", lambda *_args, **_kwargs: None)
    assert runner._run_submission(_submission_context(scheduler)) == 0
    assert state["snapshotted"]


def test_bundle_templates_never_directly_run_gmx_mdrun() -> None:
    template_root = ROOT / "server" / "bundle_templates"
    text = "\n".join(path.read_text(encoding="utf-8") for path in template_root.glob("*") if path.is_file())
    assert "gmx mdrun" not in text
    assert "pip install" not in text
    assert "conda install" not in text


def test_capability_gate_is_semantic_and_version_independent() -> None:
    rows = verify.capability_status(
        ["portable_bundle_v2", "heme_coordination_v0617"],
        {"capabilities": ["portable_bundle_v2", "heme_coordination_v0617"], "version": "0.9.99"},
    )
    assert all(row["status"] == "REQUIRED/PASS" for row in rows)
    missing = verify.capability_status(["mcpb_route"], {"capabilities": []})
    assert missing == [{"name": "mcpb_route", "status": "REQUIRED/MISSING"}]
