"""Exact analysis checkpoint inputs; runtime paths are not scientific identity."""

import os
import json
import shutil
from pathlib import Path
import sys

from workflow.file_identity import exact_analysis_command_scope, strong_file_identity_scope
from workflow.runner import CommandRunner
import pytest


def _identity(runner, root, source, *, flags=()):
    with exact_analysis_command_scope(root, {}, {"trajectory": source}):
        return runner._command_checkpoint(
            [sys.executable, "-f", str(source), "-o", str(root / "result.xvg"), *flags],
            root, None, [source], [root / "result.xvg"],
        )[1]


def test_unsampled_interior_edit_invalidates_analysis_identity(tmp_path):
    source = tmp_path / "md.xtc"
    with source.open("wb") as stream:
        stream.truncate(65 * 1024 * 1024)
    root = tmp_path / "out"
    root.mkdir()
    runner = CommandRunner(root / "logs")
    with strong_file_identity_scope() as registry:
        first = _identity(runner, root, source)
        before = registry.actual_full_reads
        stamp = source.stat()
        with source.open("r+b") as stream:
            stream.seek(4 * 1024 * 1024)
            stream.write(b"changed bytes")
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        second = _identity(runner, root, source)
        assert first["scientific_identity"] != second["scientific_identity"]
        assert second["inputs"][0]["strategy"] == "full"
        assert registry.actual_full_reads == before + 1


def test_relocation_invariant_duplicate_basename_and_settings(tmp_path):
    runner = CommandRunner(tmp_path / "logs")
    records = []
    for name, content in (("WT", b"WT"), ("copied", b"WT"), ("M5", b"M5")):
        parent = tmp_path / name
        parent.mkdir()
        source = parent / "md.xtc"
        source.write_bytes(content)
        root = parent / "out"
        root.mkdir()
        records.append(_identity(runner, root, source))
    assert records[0]["scientific_identity"] == records[1]["scientific_identity"]
    assert records[0]["scientific_identity"] != records[2]["scientific_identity"]
    changed = _identity(runner, tmp_path / "WT/out", tmp_path / "WT/md.xtc", flags=["-skip", "3"])
    assert changed["scientific_identity"] != records[0]["scientific_identity"]


def test_analysis_only_scope_keeps_global_md_fingerprints_bounded(tmp_path):
    source = tmp_path / "md.xtc"
    with source.open("wb") as stream:
        stream.truncate(65 * 1024 * 1024)
    runner = CommandRunner(tmp_path / "logs")
    assert runner._input_identity([source])[0]["strategy"] == "sampled"
    _identity(runner, tmp_path, source)
    assert runner._input_identity([source])[0]["strategy"] == "sampled"


@pytest.mark.parametrize("sampled", [False, True])
def test_only_exact_legacy_checkpoint_can_be_reused(tmp_path, sampled):
    source = tmp_path / "md.xtc"
    source.write_bytes(b"source")
    output = tmp_path / "result.txt"
    command = [sys.executable, "-c", "from pathlib import Path; Path('result.txt').write_text('result')"]
    runner = CommandRunner(tmp_path / "logs", resume=True)
    runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])
    marker, = runner.command_checkpoints.glob("*.json")
    payload = json.loads(marker.read_text())
    if sampled:
        payload["identity"]["inputs"][0]["strategy"] = "sampled"
        marker.write_text(json.dumps(payload))
    before = marker.read_bytes()
    with exact_analysis_command_scope(tmp_path, {}, {"trajectory": source}):
        inspection = runner.inspect_resume_checkpoint(command, cwd=tmp_path,
            required_inputs=[source], expected_outputs=[output])
    assert inspection.reusable is not sampled
    assert marker.read_bytes() == before


def test_relocated_materialized_output_can_reuse_exact_analysis_checkpoint(tmp_path):
    source = tmp_path / "source/md.xtc"
    source.parent.mkdir()
    source.write_bytes(b"same scientific input")
    root = tmp_path / "original"
    runner = CommandRunner(root / "logs", resume=True, checkpoint_dir=root / ".analysis_cache/commands")
    command = [sys.executable, "-c", "from pathlib import Path; Path('result.txt').write_text('result')"]
    with exact_analysis_command_scope(root, {}, {"trajectory": source}):
        runner.run(command, cwd=root, required_inputs=[source], expected_outputs=[root / "result.txt"])
    relocated = tmp_path / "relocated"
    shutil.copytree(root, relocated)
    source_copy = tmp_path / "source_copy/md.xtc"
    source_copy.parent.mkdir()
    shutil.copyfile(source, source_copy)
    resumed = CommandRunner(relocated / "logs", resume=True,
                            checkpoint_dir=relocated / ".analysis_cache/commands")
    with exact_analysis_command_scope(relocated, {}, {"trajectory": source_copy}):
        result = resumed.run(command, cwd=relocated, required_inputs=[source_copy],
                             expected_outputs=[relocated / "result.txt"])
    assert result.returncode == 0
    assert (resumed.external_command_launches, resumed.command_checkpoint_hits) == (0, 1)


def test_first_publication_failure_preserves_checkpoints_but_refuses_pending_retry(tmp_path, monkeypatch):
    from analysis import standalone as sa
    from analysis.legacy_result_adapter import load_snapshot_or_legacy
    from workflow.runner import CommandResult
    from test_analysis_binding_boundary_v17_2_1 import _inputs
    from test_analysis_trust_standalone_v0614 import _patch_coordinator, _TrustRunner
    _patch_coordinator(monkeypatch)
    inputs = _inputs(tmp_path)
    output = tmp_path / "analysis/WT-run"
    runner = CommandRunner(output / "logs", resume=True,
                           checkpoint_dir=output / ".analysis_cache/commands")
    fake = _TrustRunner()
    def execute(argv, *, cwd, **_kwargs):
        outputs = [Path(argv[i + 1]) for i, token in enumerate(argv[:-1]) if token in {"-o", "-oq"}]
        result = fake.run(argv, cwd=cwd, expected_outputs=outputs)
        return CommandResult(tuple(argv), result.returncode, result.stdout, result.stderr, cwd), False, False, None
    monkeypatch.setattr(runner, "_run_interruptible", execute)
    with monkeypatch.context() as fault:
        fault.setattr(sa, "publish_manifest_revision", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("publication failure")))
        with pytest.raises(RuntimeError, match="publication failure"):
            sa.run_standalone_analysis(inputs, output, ["rmsf"], runner=runner, gmx=sys.executable, max_analysis_frames=0)
    first_launches = runner.external_command_launches
    assert first_launches > 0
    assert list(runner.command_checkpoints.glob("*.json"))
    # A failed first publication leaves a durable pending marker.  A plain
    # retry must not adopt that directory or fall back to its legacy summary;
    # explicit recovery/adoption is required before another writer publishes.
    with pytest.raises(ValueError, match="pending"):
        sa.run_standalone_analysis(inputs, output, ["rmsf"], runner=runner,
                                   gmx=sys.executable, max_analysis_frames=0)
    assert runner.external_command_launches == first_launches
    assert runner.command_checkpoint_hits == 0
    assert load_snapshot_or_legacy(output).status.value != "SUCCESS"


def test_persistent_inspection_reuses_relocated_source_with_large_exact_output_readonly(tmp_path):
    from analysis.resume import _inspect_checkpoint_evidence
    source = tmp_path / "md.xtc"
    source.write_bytes(b"source")
    root = tmp_path / "analysis"
    runner = CommandRunner(root / "logs", resume=True,
                           checkpoint_dir=root / ".analysis_cache/commands")
    output = root / "heavy.xtc"
    command = [sys.executable, "-c", "from pathlib import Path; f=Path('heavy.xtc').open('wb'); f.truncate(65*1024*1024); f.close()"]
    with strong_file_identity_scope(), exact_analysis_command_scope(root, {}, {"trajectory": source}):
        runner.run(command, cwd=root, required_inputs=[source], expected_outputs=[output])
    marker, = runner.command_checkpoints.glob("*.json")
    before = marker.read_bytes()
    relocated = tmp_path / "relocated.xtc"
    source.rename(relocated)
    with strong_file_identity_scope():
        evidence = _inspect_checkpoint_evidence(root, lambda: None, None, {source: relocated})
    assert evidence == (marker.stem,)
    assert marker.read_bytes() == before


def test_generated_only_command_checkpoint_keeps_frozen_source_lineage(tmp_path):
    root = tmp_path / "analysis"
    root.mkdir()
    derived = root / "md_fit.xtc"
    derived.write_bytes(b"same derived bytes")
    output = root / "result.xvg"
    command = [sys.executable, "-f", str(derived), "-o", str(output)]
    runner = CommandRunner(root / "logs")
    identities = []
    for name, data in (("WT", b"wt source"), ("M5", b"m5 source")):
        source = tmp_path / name / "md.xtc"
        source.parent.mkdir()
        source.write_bytes(data)
        with strong_file_identity_scope(), exact_analysis_command_scope(root, {}, {"trajectory": source}):
            identities.append(runner._command_checkpoint(command, root, None, [derived], [output])[1])
    assert identities[0]["scientific_identity"] != identities[1]["scientific_identity"]


def test_input_change_inside_command_never_leaves_reusable_checkpoint(tmp_path):
    source = tmp_path / "md.xtc"
    source.write_bytes(b"source")
    root = tmp_path / "analysis"
    runner = CommandRunner(root / "logs", resume=True)
    command = [sys.executable, "-c", "from pathlib import Path; import sys; Path(sys.argv[1]).write_bytes(b'mutated'); Path('result.txt').write_text('wrong result')", str(source)]
    with strong_file_identity_scope(), exact_analysis_command_scope(root, {}, {"trajectory": source}):
        with pytest.raises(RuntimeError, match="INPUT_CHANGED_DURING_RUN"):
            runner.run(command, cwd=root, required_inputs=[source], expected_outputs=[root / "result.txt"])
    assert not list(runner.command_checkpoints.glob("*.json"))
