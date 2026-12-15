"""Command checkpoints are scoped to the effective child environment."""

import json
import os
from pathlib import Path
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from workflow.file_identity import exact_analysis_command_scope
from workflow.runner import CommandRunner
import workflow.runner as runner_module


@pytest.mark.parametrize("exact_scope", [False, True])
def test_changed_explicit_environment_reexecutes_command(tmp_path, exact_scope):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c",
               "import os,pathlib; pathlib.Path('observable.txt').write_text(os.environ['AUTOGMX_REVIEW_DEFINITION'])"]
    source = tmp_path / "frozen-source.dat"
    source.write_bytes(b"unchanged scientific source")

    def scope():
        return (exact_analysis_command_scope(tmp_path, {}, {"topology": source})
                if exact_scope else nullcontext())

    with scope():
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output],
                   env={"AUTOGMX_REVIEW_DEFINITION": "definition-A"})
    with scope():
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output],
                   env={"AUTOGMX_REVIEW_DEFINITION": "definition-B"})

    assert output.read_text() == "definition-B"
    assert runner.external_command_launches == 2
    assert runner.command_checkpoint_hits == 0


@pytest.mark.parametrize("exact_scope", [False, True])
def test_same_effective_environment_reuses_regardless_of_override_order(tmp_path, exact_scope):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c", "import pathlib; pathlib.Path('observable.txt').write_text('ok')"]
    with exact_analysis_command_scope(tmp_path, {}, {}) if exact_scope else nullcontext():
        runner.run(command, cwd=tmp_path, expected_outputs=[output],
                   env={"AUTOGMX_ENV_A": "a", "AUTOGMX_ENV_B": "b"})
        runner.run(command, cwd=tmp_path, expected_outputs=[output],
                   env={"AUTOGMX_ENV_B": "b", "AUTOGMX_ENV_A": "a"})
    assert runner.external_command_launches == 1
    assert runner.command_checkpoint_hits == 1


@pytest.mark.parametrize("exact_scope", [False, True])
def test_changed_inherited_environment_reexecutes_command(tmp_path, monkeypatch, exact_scope):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c",
               "import os,pathlib; pathlib.Path('observable.txt').write_text(os.environ['AUTOGMX_INHERITED_REVIEW'])"]
    with exact_analysis_command_scope(tmp_path, {}, {}) if exact_scope else nullcontext():
        monkeypatch.setenv("AUTOGMX_INHERITED_REVIEW", "inherited-A")
        runner.run(command, cwd=tmp_path, expected_outputs=[output])
        monkeypatch.setenv("AUTOGMX_INHERITED_REVIEW", "inherited-B")
        runner.run(command, cwd=tmp_path, expected_outputs=[output])
    assert output.read_text() == "inherited-B"
    assert runner.external_command_launches == 2
    assert runner.command_checkpoint_hits == 0


@pytest.mark.parametrize("exact_scope", [False, True])
def test_identity_is_digest_only_and_public_apis_agree(tmp_path, exact_scope):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c", "import pathlib; pathlib.Path('observable.txt').write_text('ok')"]
    env = {"AUTOGMX_SECRET_REVIEW_VALUE": "do-not-persist", "GMX_CUDA_GRAPH": "0"}
    with exact_analysis_command_scope(tmp_path, {}, {}) if exact_scope else nullcontext():
        runner.run(command, cwd=tmp_path, expected_outputs=[output], env=env)
        assert runner.can_resume(command, cwd=tmp_path, expected_outputs=[output], env=env)
        assert runner.inspect_resume_checkpoint(command, cwd=tmp_path, expected_outputs=[output], env=env).reusable
        assert not runner.can_resume(command, cwd=tmp_path, expected_outputs=[output],
                                     env={**env, "AUTOGMX_SECRET_REVIEW_VALUE": "changed"})
        runner.run(command, cwd=tmp_path, expected_outputs=[output], env=env)
    assert runner.command_log.is_file()
    text = runner.command_log.read_text(encoding="utf-8")
    records = [json.loads(line) for line in text.splitlines()]
    assert len(records) == 2
    assert all(record["environment_overrides"] == {"GMX_CUDA_GRAPH": "0"} for record in records)
    markers = list(runner.command_checkpoints.glob("*.json"))
    assert markers
    persisted = [text, *(path.read_text(encoding="utf-8") for path in markers)]
    for serialized in persisted:
        assert "do-not-persist" not in serialized
        assert "AUTOGMX_SECRET_REVIEW_VALUE" not in serialized


def test_old_marker_without_environment_identity_is_rejected(tmp_path):
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c", "import pathlib; pathlib.Path('observable.txt').write_text('ok')"]
    runner.run(command, cwd=tmp_path, expected_outputs=[output])
    checkpoint = next(runner.command_checkpoints.glob("*.json"))
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    payload["identity"].pop("environment_identity", None)
    checkpoint.write_text(json.dumps(payload), encoding="utf-8")
    assert not runner.can_resume(command, cwd=tmp_path, expected_outputs=[output])


@pytest.mark.parametrize("exact_scope", [False, True])
def test_run_uses_one_environment_snapshot_for_identity_and_child(tmp_path, monkeypatch, exact_scope):
    runner = CommandRunner(tmp_path / "logs", resume=True)
    output = tmp_path / "observable.txt"
    command = [sys.executable, "-B", "-c",
               "import os; from pathlib import Path; Path('observable.txt').write_text(os.environ['AUTOGMX_SNAPSHOT'])"]
    monkeypatch.setenv("AUTOGMX_SNAPSHOT", "before-checkpoint")
    original = runner._command_checkpoint

    def changing_host_environment(*args, **kwargs):
        result = original(*args, **kwargs)
        monkeypatch.setenv("AUTOGMX_SNAPSHOT", "after-checkpoint")
        return result

    with exact_analysis_command_scope(tmp_path, {}, {}) if exact_scope else nullcontext():
        monkeypatch.setattr(runner, "_command_checkpoint", changing_host_environment)
        runner.run(command, cwd=tmp_path, expected_outputs=[output])
        assert output.read_text() == "before-checkpoint"
        monkeypatch.setattr(runner, "_command_checkpoint", original)
        assert not runner.can_resume(command, cwd=tmp_path, expected_outputs=[output])
        monkeypatch.setenv("AUTOGMX_SNAPSHOT", "before-checkpoint")
        assert runner.can_resume(command, cwd=tmp_path, expected_outputs=[output])


@pytest.mark.parametrize("mode", ["ordinary", "exact", "legacy-full"])
def test_supported_environment_evidence_retains_version_migration(tmp_path, mode):
    runner = CommandRunner(tmp_path / "logs", resume=True)
    source = tmp_path / "source.dat"
    source.write_bytes(b"full required input")
    output = tmp_path / "observable.txt"
    command = [sys.executable, "-B", "-c", "from pathlib import Path; Path('observable.txt').write_text('ok')"]
    with exact_analysis_command_scope(tmp_path, {}, {"topology": source}) if mode == "exact" else nullcontext():
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])
    marker = next(runner.command_checkpoints.glob("*.json"))
    payload = json.loads(marker.read_text(encoding="utf-8"))
    payload["identity"]["autogmx_version"] = "0.0.legacy"
    marker.write_text(json.dumps(payload), encoding="utf-8")
    before = marker.read_bytes()
    with exact_analysis_command_scope(tmp_path, {}, {"topology": source}) if mode != "ordinary" else nullcontext():
        assert runner.inspect_resume_checkpoint(command, cwd=tmp_path, required_inputs=[source],
                                                expected_outputs=[output]).reusable
        assert marker.read_bytes() == before
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])
    assert runner.command_checkpoint_hits == 1
    assert runner.external_command_launches == 1


@pytest.mark.parametrize("exact_scope", [False, True])
def test_absolute_backend_content_change_invalidates_preflight(tmp_path, exact_scope):
    # Use a controlled executable file for identity-only inspection, without launching it.
    backend = tmp_path / "backend.exe"
    backend.write_bytes(b"backend-A")
    backend.chmod(0o755)
    output = tmp_path / "observable.txt"
    output.write_text("ok")
    runner = CommandRunner(tmp_path / "logs", resume=True)
    with exact_analysis_command_scope(tmp_path, {}, {}) if exact_scope else nullcontext():
        marker, identity = runner._command_checkpoint([str(backend)], tmp_path, None, [], [output])
        runner._write_json_atomic(marker, {"identity": identity, "output_fingerprints": runner._output_identity([output])})
        assert runner.can_resume([str(backend)], cwd=tmp_path, expected_outputs=[output])
        backend.write_bytes(b"backend-B")
        assert not runner.inspect_resume_checkpoint([str(backend)], cwd=tmp_path, expected_outputs=[output]).reusable
        assert not runner.can_resume([str(backend)], cwd=tmp_path, expected_outputs=[output])


@pytest.mark.parametrize("mode", ["ordinary", "exact", "exact-outer", "legacy-full"])
@pytest.mark.parametrize("corruption", ["missing", "not-object", "missing-sha", "bad-sha", "wrong-sha",
                                         "missing-schema", "bad-schema", "bool-schema"])
def test_invalid_environment_evidence_preserves_marker_until_recompute(tmp_path, mode, corruption):
    output = tmp_path / "observable.txt"
    source = tmp_path / "source.dat"
    source.write_bytes(b"full source evidence")
    command = [sys.executable, "-B", "-c",
               "from pathlib import Path; p=Path('observable.txt'); p.write_text(str(int(p.read_text())+1) if p.exists() else '1')"]
    runner = CommandRunner(tmp_path / "logs", resume=True)
    with exact_analysis_command_scope(tmp_path, {}, {"topology": source}) if mode.startswith("exact") else nullcontext():
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])
    current = next(runner.command_checkpoints.glob("*.json"))
    payload = json.loads(current.read_text(encoding="utf-8"))
    evidence = (payload["identity"] if mode == "exact-outer"
                else payload["identity"].get("scientific_identity", payload["identity"]))
    if corruption == "missing":
        evidence.pop("environment_identity")
    elif corruption == "not-object":
        evidence["environment_identity"] = []
    elif corruption == "missing-sha":
        evidence["environment_identity"].pop("sha256")
    elif corruption == "bad-sha":
        evidence["environment_identity"]["sha256"] = "not-a-sha256"
    elif corruption == "wrong-sha":
        evidence["environment_identity"]["sha256"] = "0" * 64
    elif corruption == "missing-schema":
        evidence["environment_identity"].pop("schema_version")
    elif corruption == "bad-schema":
        evidence["environment_identity"]["schema_version"] = 99
    else:
        evidence["environment_identity"]["schema_version"] = True
    # History scanning/version migration must not upgrade invalid evidence.
    payload["identity"]["autogmx_version"] = "0.0.legacy"
    marker = current.with_name("legacy-evidence.json")
    marker.write_text(json.dumps(payload), encoding="utf-8")
    current.unlink()
    before = marker.read_bytes()
    with exact_analysis_command_scope(tmp_path, {}, {"topology": source}) if mode != "ordinary" else nullcontext():
        inspector = CommandRunner(tmp_path / "logs")
        assert not inspector.inspect_resume_checkpoint(command, cwd=tmp_path, required_inputs=[source],
                                                       expected_outputs=[output]).reusable
        assert not runner.can_resume(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])
        assert marker.read_bytes() == before
        assert list(runner.command_checkpoints.glob("*.json")) == [marker]
        assert output.read_text() == "1"
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])
        assert output.read_text() == "2"
        assert runner.external_command_launches == 2
        assert runner.command_checkpoint_hits == 0
        assert marker.read_bytes() == before
        assert runner.can_resume(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])


@pytest.mark.skipif(os.name != "nt", reason="Windows CreateProcess launch semantics")
@pytest.mark.parametrize("exact_scope", [False, True])
@pytest.mark.parametrize("relative", [False, True])
def test_windows_ambiguous_launch_executes_unchanged_without_reusable_marker(
    tmp_path, exact_scope, relative, monkeypatch,
):
    # Windows cannot express an executable on another drive as a relative path.
    if relative and Path(sys.executable).drive != Path.cwd().drive:
        monkeypatch.chdir(Path(sys.executable).parent.parent)
    output = tmp_path / "observable.txt"
    argv0 = os.path.relpath(sys.executable, Path.cwd()) if relative else Path(sys.executable).name
    command = [argv0, "-B", "-c",
               "import ctypes; from pathlib import Path; b=ctypes.create_unicode_buffer(32768); "
               "ctypes.windll.kernel32.GetModuleFileNameW(None,b,len(b)); Path('observable.txt').write_text(b.value)"]
    runner = CommandRunner(tmp_path / "logs", resume=True)
    child_path = tmp_path / "child-path"
    child_path.mkdir()
    env = {"PATH": str(child_path)}
    with exact_analysis_command_scope(tmp_path, {}, {}) if exact_scope else nullcontext():
        first = runner.run(command, cwd=tmp_path, expected_outputs=[output], env=env)
        assert Path(output.read_text()).samefile(sys.executable)
        assert first.command == tuple(command)
        assert not list(runner.command_checkpoints.glob("*.json"))
        assert not runner.inspect_resume_checkpoint(command, cwd=tmp_path, expected_outputs=[output], env=env).reusable
        assert not runner.can_resume(command, cwd=tmp_path, expected_outputs=[output], env=env)
        runner.run(command, cwd=tmp_path, expected_outputs=[output], env=env)
    assert runner.external_command_launches == 2
    assert runner.command_checkpoint_hits == 0


@pytest.mark.parametrize("argv0", ["backend", "./bin/backend", "bin/backend"])
def test_posix_identity_uses_effective_path_and_command_cwd(tmp_path, monkeypatch, argv0):
    # Exercise POSIX resolution on every host; native subprocess coverage is below.
    command_cwd = tmp_path / "command"
    backend = command_cwd / "bin" / "backend"
    backend.parent.mkdir(parents=True)
    backend.write_bytes(b"command-cwd backend")
    backend.chmod(0o755)
    host_bin = tmp_path / "host"
    host_bin.mkdir()
    (host_bin / "backend").write_bytes(b"wrong host backend")
    monkeypatch.setenv("PATH", str(host_bin))
    posix_os = SimpleNamespace(**{**vars(os), "name": "posix"})
    # Windows does not implement execute-bit access; keep the POSIX path-search check explicit.
    if os.name == "nt":
        posix_os.access = lambda path, mode: Path(path).is_file()
    monkeypatch.setattr(runner_module, "os", posix_os)
    runner = CommandRunner(tmp_path / "logs", resume=True)
    _, command_identity = runner._command_checkpoint([argv0], command_cwd, None, [], [],
                                                     effective_environment={"PATH": "bin"})
    identity = command_identity["executable"]
    assert Path(identity["path"]).resolve() == backend.resolve()
    import hashlib
    assert identity["sha256"] == hashlib.sha256(backend.read_bytes()).hexdigest()


@pytest.mark.skipif(os.name == "nt", reason="Native POSIX subprocess PATH/cwd semantics")
@pytest.mark.parametrize("exact_scope", [False, True])
@pytest.mark.parametrize("relative", [False, True])
def test_posix_actual_backend_and_preflight_agree(tmp_path, exact_scope, relative):
    backend = tmp_path / "bin" / "backend"
    backend.parent.mkdir()
    backend.write_text("#!/bin/sh\nprintf backend-A > observable.txt\n", encoding="utf-8")
    backend.chmod(0o755)
    command = ["./bin/backend" if relative else "backend"]
    output = tmp_path / "observable.txt"
    runner = CommandRunner(tmp_path / "logs", resume=True)
    env = {"PATH": "bin"}
    with exact_analysis_command_scope(tmp_path, {}, {}) if exact_scope else nullcontext():
        runner.run(command, cwd=tmp_path, expected_outputs=[output], env=env)
        assert output.read_text() == "backend-A"
        assert runner.inspect_resume_checkpoint(command, cwd=tmp_path, expected_outputs=[output], env=env).reusable
        assert runner.can_resume(command, cwd=tmp_path, expected_outputs=[output], env=env)
        runner.run(command, cwd=tmp_path, expected_outputs=[output], env=env)
        backend.write_text("#!/bin/sh\nprintf backend-B > observable.txt\n", encoding="utf-8")
        assert not runner.can_resume(command, cwd=tmp_path, expected_outputs=[output], env=env)
        runner.run(command, cwd=tmp_path, expected_outputs=[output], env=env)
    assert output.read_text() == "backend-B"
    assert runner.external_command_launches == 2
    assert runner.command_checkpoint_hits == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows GROMACS runtime default")
def test_gromacs_blas_default_preserves_inherited_and_explicit_threads(monkeypatch):
    command = [r"D:\tools\gmx.exe", "trjconv"]
    monkeypatch.delenv("OPENBLAS_NUM_THREADS", raising=False)
    assert CommandRunner._effective_environment(None, command)["OPENBLAS_NUM_THREADS"] == "1"
    assert "OPENBLAS_NUM_THREADS" not in CommandRunner._effective_environment(None, ["python"])
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "4")
    assert CommandRunner._effective_environment(None, command)["OPENBLAS_NUM_THREADS"] == "4"
    effective = CommandRunner._effective_environment({"openblas_num_threads": "3"}, command)
    assert effective["openblas_num_threads"] == "3"
    assert "OPENBLAS_NUM_THREADS" not in effective
