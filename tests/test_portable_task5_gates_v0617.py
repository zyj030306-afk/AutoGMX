"""Focused Task 5 contracts for read-only probes and truthful dry-runs."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest

from server.execution import JobSpec, LocalBackend, SlurmBackend
from server.portable_bundle import (
    build_execution_plan,
    build_job_spec,
    default_server_profile,
)


ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = _load("portable_task5_bundle_verify", "server/bundle_templates/bundle_verify.py")
runner = _load("portable_task5_bundle_runner", "server/bundle_templates/bundle_runner.py")


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_probe_subprocess_cannot_emit_bytecode_or_secret_output(tmp_path: Path) -> None:
    (tmp_path / "probe_module.py").write_text("VALUE = 17\n", encoding="utf-8")
    code, output = verify.run_probe(
        [sys.executable, "-c", "import probe_module; print(probe_module.VALUE)"],
        cwd=tmp_path,
    )
    assert (code, output) == (0, "17")
    assert not (tmp_path / "__pycache__").exists()

    code, output = verify.run_probe(
        [sys.executable, "-c", "print('token=do-not-retain')"],
        cwd=tmp_path,
    )
    assert code == 126
    assert output == "[REDACTED: secret-bearing probe output]"
    assert "do-not-retain" not in output


@pytest.mark.parametrize(
    ("return_code", "output"),
    [
        (0, "not a version"),
        (0, "GROMACS release unknown"),
        (17, "missing shared library"),
        (124, "[probe timed out]"),
        (126, "[REDACTED: secret-bearing probe output]"),
    ],
)
def test_gromacs_version_probe_fails_closed_on_unusable_output(
    return_code: int, output: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[list[str]] = []
    monkeypatch.setattr(verify.shutil, "which", lambda name: "/opt/gmx" if name == "gmx" else None)

    def probe(command, timeout=20):
        commands.append(command)
        return return_code, output

    monkeypatch.setattr(verify, "_run", probe)
    executable, info = verify.detect_gromacs({"gromacs": {"executable": "auto"}})
    assert executable is None and info["errors"]
    assert commands and all(command[-1] == "--version" for command in commands)
    assert "do-not-retain" not in json.dumps(info)


def test_mcpb_help_is_conditional_and_semantically_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(verify.shutil, "which", lambda name: "/opt/MCPB.py" if name == "MCPB.py" else None)

    def probe(command, timeout=20):
        calls.append(command)
        return 0, "usage: MCPB.py [-h] -i INPUT\nMCPB.py metal-center builder"

    monkeypatch.setattr(verify, "_run", probe)
    assert verify.dependency_status({
        "dependency_plan": [{"name": "MCPB.py", "status": "NOT_APPLICABLE"}],
    }) == [{"name": "MCPB.py", "status": "NOT_APPLICABLE"}]
    assert calls == []

    assert verify.dependency_status({
        "dependency_plan": [{"name": "MCPB.py", "status": "REQUIRED"}],
    }) == [{"name": "MCPB.py", "status": "REQUIRED/PASS"}]
    assert calls == [["/opt/MCPB.py", "-h"]]

    monkeypatch.setattr(verify, "_run", lambda command, timeout=20: (0, "MCPB.py ready"))
    assert verify.dependency_status({
        "dependency_plan": [{"name": "MCPB.py", "status": "REQUIRED"}],
    }) == [{"name": "MCPB.py", "status": "REQUIRED/MISSING"}]


def test_probe_timeout_is_bounded_and_redacted(tmp_path: Path) -> None:
    code, output = verify.run_probe(
        [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(5)"],
        cwd=tmp_path, timeout=1,
    )
    assert code == 124
    assert "probe timed out" in output
    assert not (tmp_path / "__pycache__").exists()


def test_probe_overflow_is_latched_and_bounded(tmp_path: Path) -> None:
    code, output = verify.run_probe(
        [sys.executable, "-c", "print('x' * 200000)"], cwd=tmp_path,
    )
    assert code == 125
    assert "output limit exceeded" in output
    assert len(output.encode("utf-8")) < 70 * 1024


@pytest.mark.skipif(os.name != "nt", reason="Windows process-tree evidence only")
def test_windows_probe_timeout_kills_child_before_marker(tmp_path: Path) -> None:
    marker = tmp_path / "child-leaked.txt"
    child_code = (
        "import pathlib,time; time.sleep(2); "
        f"pathlib.Path({str(marker)!r}).write_text('leaked', encoding='utf-8')"
    )
    parent_code = (
        "import subprocess,sys,time; "
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}]); time.sleep(30)"
    )
    code, _ = verify.run_probe([sys.executable, "-c", parent_code], cwd=tmp_path, timeout=1)
    assert code in {124, 125}
    time.sleep(2.5)
    assert not marker.exists(), "probe descendant survived Windows tree cleanup"


@pytest.mark.skipif(os.name != "nt", reason="Windows suspended containment evidence only")
def test_windows_failed_job_assignment_never_runs_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = tmp_path / "uncontained-probe-ran.txt"
    monkeypatch.setattr(verify, "_assign_windows_kill_job", lambda _process: None)
    code, output = verify.run_probe([
        sys.executable, "-c",
        f"from pathlib import Path; Path({str(marker)!r}).write_text('ran')",
    ], cwd=tmp_path)
    assert code == 125
    assert "containment unavailable" in output
    assert not marker.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group evidence unavailable on Windows")
def test_probe_parent_exits_first_but_descendant_is_cleaned(tmp_path: Path) -> None:
    child_pid = tmp_path / "child.pid"
    script = (
        "import pathlib, subprocess, sys, time; "
        f"p=subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"pathlib.Path(r'{child_pid}').write_text(str(p.pid)); raise SystemExit(0)"
    )
    code, _ = verify.run_probe([sys.executable, "-c", script], cwd=tmp_path, timeout=1)
    assert code in {124, 125}
    deadline = time.time() + 3
    while not child_pid.exists() and time.time() < deadline:
        time.sleep(0.05)
    if not child_pid.exists():
        pytest.skip("child did not start before bounded probe timeout")
    child = int(child_pid.read_text(encoding="utf-8"))
    for _ in range(30):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        time.sleep(0.1)
    pytest.fail("probe descendant survived process-group termination")


def test_capability_query_rejects_malformed_and_semantically_accepts_newer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "_run", lambda command, timeout=20: (0, "usage: autogmx capabilities"))
    result = verify.query_autogmx_capabilities(["autogmx"], sys.executable)
    assert result["status"] == "REQUIRED/MISSING"
    assert result["capabilities"] == []

    rows = verify.capability_status(
        ["heme_coordination_v0617", "python>=3.10"],
        {"capabilities": ["heme_coordination_v0619", "python>=3.14"]},
    )
    assert [row["status"] for row in rows] == ["REQUIRED/PASS", "REQUIRED/PASS"]
    assert verify.capability_status(
        ["python>=3.10"], {"capabilities": ["python>=unknown"]},
    )[0]["status"] == "REQUIRED/MISSING"


@pytest.mark.parametrize("bad", [
    "python>=3.14..", "python>=3..14", "python>=+3.14", "python>=-3.14",
    "capability>=v1..2", "capability>=1.2beta", "capability>=1.",
])
def test_capability_numeric_floor_rejects_malformed_versions(bad: str) -> None:
    assert verify.capability_status([bad], {"capabilities": [bad]}) == [
        {"name": bad, "status": "REQUIRED/MISSING"},
    ]


def test_capability_query_passes_confined_project_config_to_production_entrypoint(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    import md_workflow

    parsed = md_workflow.parser().parse_args([
        "capabilities", "--json", "--config", str(tmp_path / "config/project.yaml"),
    ])
    assert parsed.command == "capabilities"
    assert parsed.json is True
    assert parsed.config == str(tmp_path / "config/project.yaml")
    calls: list[list[str]] = []

    def probe(command, timeout=20):
        calls.append(command)
        if command[2:] == ["capabilities", "--json", "--config", str(tmp_path / "config/project.yaml")]:
            return 0, json.dumps({
                "schema_version": 1,
                "autogmx_version": "9.9.9",
                "capabilities": ["portable_bundle_v2", "heme_coordination_v0617", "mcpb_route"],
            })
        return 2, "unsupported"

    monkeypatch.setattr(verify, "_run", probe)
    result = verify.query_autogmx_capabilities(
        [sys.executable, "md_workflow.py"], sys.executable,
        project_config=tmp_path / "config/project.yaml",
    )
    assert result["status"] == "REQUIRED/PASS"
    assert calls == [[
        sys.executable, "md_workflow.py", "capabilities", "--json", "--config",
        str(tmp_path / "config/project.yaml"),
    ]]


@pytest.mark.parametrize("return_code", [2, 124, 125])
def test_scientific_preflight_rejects_pass_json_on_nonzero_probe(
    return_code: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_path = tmp_path / "project.yaml"
    project_path.write_text("project: {}\n", encoding="utf-8")
    monkeypatch.setattr(runner, "_target_source_root", lambda _command: tmp_path)
    monkeypatch.setattr(runner, "run_probe", lambda *args, **kwargs: (
        return_code, '{"status":"PASS","mode":"workflow.config"}',
    ))
    result = runner._scientific_preflight(
        project_path, [sys.executable, "md_workflow.py"], sys.executable, {"project": {}},
    )
    assert result["status"] == "FAIL"
    assert result["mode"] == "workflow.config"


@pytest.mark.parametrize("payload", [
    '{"capabilities":["portable_bundle_v2"],"token":"secret-value"}',
    '{"capabilities":["portable_bundle_v2"],"api-key":"secret-value"}',
    '{"capabilities":["portable_bundle_v2"],"nested":{"credentials":{"value":"x"}}}',
])
def test_capability_json_secret_keys_and_values_block_without_leak(
    payload: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "_run", lambda command, timeout=20: (0, payload))
    result = verify.query_autogmx_capabilities(["autogmx"], sys.executable)
    assert result["status"] == "REQUIRED/MISSING"
    assert "secret-value" not in json.dumps(result)
    assert "credentials" not in json.dumps(result)


@pytest.mark.parametrize("key", [
    "pwd", "pass-code", "accessToken", "clientSecret", "private_key", "session",
    "session_id", "\\u0070wd", "\\u0061ccess\\u0054oken", "\\u0073ession",
])
def test_capability_json_decoded_secret_keys_are_rejected(
    key: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = '{"capabilities":["portable_bundle_v2"],"' + key + '":"value"}'
    monkeypatch.setattr(verify, "_run", lambda command, timeout=20: (0, payload))
    result = verify.query_autogmx_capabilities(["autogmx"], sys.executable)
    assert result["status"] == "REQUIRED/MISSING"
    assert "value" not in json.dumps(result)


def test_capability_json_allowed_fields_remain_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps({
        "schema_version": 1,
        "autogmx_version": "9.9.9",
        "capabilities": ["portable_bundle_v2", "heme_coordination_v0617"],
    })
    monkeypatch.setattr(verify, "_run", lambda command, timeout=20: (0, payload))
    result = verify.query_autogmx_capabilities(["autogmx"], sys.executable)
    assert result["status"] == "REQUIRED/PASS"


@pytest.mark.parametrize("payload", [
    'warning before JSON\n{"capabilities":["portable_bundle_v2"],"password":"abc123"}',
    '{"capabilities":["portable_bundle_v2"],"client\\u0053ecret":"abc123',
    'prefix {"nested":{"\\u0073ession":"abc123"',
])
def test_prefixed_or_truncated_secret_json_is_redacted(
    payload: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "_run", lambda command, timeout=20: (0, payload))
    result = verify.query_autogmx_capabilities(["autogmx"], sys.executable)
    assert result == {
        "status": "REQUIRED/MISSING", "capabilities": [], "diagnostic": "[REDACTED]",
    }
    assert "abc123" not in json.dumps(result)


def test_malformed_json_key_scan_budget_exhaustion_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prefix = "warning\n{" + ",".join(f'"field_{index}":0' for index in range(4097))
    payload = prefix + ',"password":"must-not-leak"}'
    monkeypatch.setattr(verify, "_run", lambda command, timeout=20: (0, payload))
    result = verify.query_autogmx_capabilities(["autogmx"], sys.executable)
    assert result == {
        "status": "REQUIRED/MISSING", "capabilities": [], "diagnostic": "[REDACTED]",
    }
    assert "must-not-leak" not in json.dumps(result)


@pytest.mark.parametrize("scheduler", ["local", "slurm"])
def test_dry_run_prints_real_plan_and_job_without_writes_or_submit(
    scheduler: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    profile = default_server_profile()
    profile["scheduler"] = scheduler
    project = {"project": {"name": "dry preview"}}
    calls = {"submit": 0}

    class GuardedLocal(LocalBackend):
        def submit(self, job_spec):
            calls["submit"] += 1
            raise AssertionError("dry-run submitted Local work")

    class GuardedSlurm(SlurmBackend):
        def submit(self, job_spec):
            calls["submit"] += 1
            raise AssertionError("dry-run submitted Slurm work")

    def portable_job_builder(*args, **kwargs):
        spec = build_job_spec(*args, **kwargs)
        if scheduler != "slurm":
            return spec
        payload = spec.to_dict()
        payload.update({
            "working_directory": "/bundle",
            "project_config": "/bundle/config/project.yaml",
            "stdout": "/bundle/logs/autogmx-worker.out",
            "stderr": "/bundle/logs/autogmx-worker.err",
        })
        command = list(payload["command"])
        command[command.index("--config") + 1] = "/bundle/config/project.yaml"
        payload["command"] = command
        return JobSpec.from_mapping(payload)

    api = {
        "LocalBackend": GuardedLocal,
        "SlurmBackend": GuardedSlurm,
        "build_execution_plan": build_execution_plan,
        "build_job_spec": portable_job_builder,
    }
    context = {
        "manifest": {"bundle_id": "task5"},
        "profile": profile,
        "project": project,
        "python_executable": sys.executable,
        "scheduler": scheduler,
    }
    bundle_root = Path("/bundle") if scheduler == "slurm" else tmp_path
    monkeypatch.setattr(runner, "ROOT", bundle_root)
    monkeypatch.setattr(runner, "_execution_api", lambda _context: api)
    monkeypatch.setattr(runner, "_worker_command", lambda *_args: ["autogmx-server"])
    before = _tree(tmp_path)
    monkeypatch.setattr(runner, "_preflight", lambda operation: (0, context))
    assert runner.check(dry_run=True) == 0
    assert _tree(tmp_path) == before
    assert calls == {"submit": 0}

    output = capsys.readouterr().out
    payload = json.loads(output[output.index("{"):])
    assert payload["scheduler_selection"] == {
        "requested": scheduler, "selected": scheduler, "backend": scheduler,
    }
    assert payload["execution_plan_digest"] == payload["job_spec"]["metadata"]["execution_plan_digest"]
    assert payload["working_directory"] == str(bundle_root)
    assert payload["resolved_resources"] == payload["job_spec"]["resources"]
    assert payload["autogmx_worker_command"] == payload["job_spec"]["command"]
    if scheduler == "slurm":
        assert payload["slurm_preview"]["submit_argv"] == ["sbatch", "--parsable"]
        assert payload["slurm_preview"]["script"].startswith("#!/usr/bin/env bash")
        assert payload["local_argv_preview"] is None
    else:
        assert payload["slurm_preview"] is None
        assert payload["local_argv_preview"] == payload["job_spec"]["command"]


def test_successful_check_does_not_mutate_bundle_or_execution_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import yaml

    (tmp_path / "config").mkdir()
    profile = default_server_profile()
    project = {
        "project": {"name": "read-only"}, "components": {},
        "forcefield": {}, "simulation": {},
    }
    profile_path = tmp_path / "config" / "server_profile.yaml"
    project_path = tmp_path / "config" / "project.yaml"
    bootstrap_path = tmp_path / "server_bootstrap.sh"
    profile_path.write_text(yaml.safe_dump(profile), encoding="utf-8")
    project_path.write_text(yaml.safe_dump(project), encoding="utf-8")
    bootstrap_path.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    profile_sha = hashlib.sha256(profile_path.read_bytes()).hexdigest()
    bootstrap_sha = hashlib.sha256(bootstrap_path.read_bytes()).hexdigest()
    manifest = {
        "bundle_id": "check", "server_profile": "config/server_profile.yaml",
        "project_config": "config/project.yaml",
        "deployment_profile_file_sha256": profile_sha,
        "bootstrap_script_sha256": bootstrap_sha,
        "bootstrap_digest": runner._bootstrap_digest(profile),
        "required_capabilities": ["portable_bundle_v2"],
        "dependency_plan": [{"name": "GROMACS", "status": "REQUIRED"}],
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "SHA256SUMS").write_text("", encoding="utf-8")

    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "EXPECTED_PROFILE_FILE_SHA256", profile_sha)
    monkeypatch.setattr(runner, "EXPECTED_BOOTSTRAP_SCRIPT_SHA256", bootstrap_sha)
    monkeypatch.setattr(runner, "EXPECTED_BOOTSTRAP_DIGEST", manifest["bootstrap_digest"])
    monkeypatch.setattr(runner, "EXPECTED_MANIFEST_FILE_SHA256", hashlib.sha256(manifest_path.read_bytes()).hexdigest())
    monkeypatch.setattr(runner, "verify_checksums", lambda: [])
    monkeypatch.setattr(runner, "detect_python", lambda _profile: (sys.executable, {"version": "3.14"}))
    monkeypatch.setattr(runner, "detect_gromacs", lambda _profile: ("gmx", {"version_output": "GROMACS version: 2026.1"}))
    monkeypatch.setattr(runner, "detect_scheduler", lambda _profile: ("local", {"status": "REQUIRED/PASS"}))
    monkeypatch.setattr(runner, "_autogmx_command", lambda *_args: ["autogmx-server"])
    monkeypatch.setattr(runner, "_scientific_preflight", lambda *_args: {"status": "PASS", "mode": "test"})
    monkeypatch.setattr(runner, "dependency_status", lambda *_args, **_kwargs: [{"name": "GROMACS", "status": "REQUIRED/PASS"}])
    monkeypatch.setattr(runner, "_required_capability_rows", lambda *_args, **_kwargs: [{"name": "portable_bundle_v2", "status": "REQUIRED/PASS"}])

    before = _tree(tmp_path)
    assert runner.check() == 0
    assert _tree(tmp_path) == before
    assert not (tmp_path / ".autogmx-control").exists()
    assert not (tmp_path / "reports").exists()
    assert not list(tmp_path.rglob("__pycache__"))
