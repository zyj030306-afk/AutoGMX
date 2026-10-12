"""Standalone publication with scientific inputs in sibling dataset trees."""

import json
from pathlib import Path
import sys

import pytest

from analysis import standalone as sa
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from workflow.runner import CommandRunner

# Reuse the established production-coordinator fixture: only external file
# placement differs from the in-tree transaction tests.
sys.path.insert(0, str(Path(__file__).parent))
from test_analysis_trust_standalone_v0614 import (  # noqa: E402
    _TrustRunner,
    _patch_coordinator,
    _synthetic_gro,
)


def _sibling_inputs(project: Path):
    source = project / "wt" / "06_em"
    source.mkdir(parents=True)
    gro = source / "em.gro"
    gro.write_text(_synthetic_gro(), encoding="utf-8")
    tpr = source / "em.tpr"
    tpr.write_bytes(b"synthetic topology")
    xtc = source / "em.xtc"
    xtc.write_bytes(b"synthetic trajectory")
    return sa.discover_inputs([gro, tpr, xtc])


def test_standalone_publishes_trusted_results_from_sibling_input_tree(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch)
    project = tmp_path / "project"
    inputs = _sibling_inputs(project)
    output = project / "any" / "13_em-603b397b"
    summary = sa.run_standalone_analysis(
        inputs, output, ["pca"], runner=_TrustRunner(), max_analysis_frames=0,
    )

    run_path = output / "manifest" / "run_manifest.json"
    artifact_path = output / "manifest" / "artifact_manifest.json"
    results_path = output / "results" / "analysis_results.json"
    assert all(path.is_file() for path in (run_path, artifact_path, results_path))
    run = json.loads(run_path.read_text(encoding="utf-8"))
    assert run["schema_version"] == 3
    for role in ("input_structure", "tpr", "source_trajectory"):
        assert run[role]["path_scope"] == "external_input"
    assert run["analysis_trajectory"] == {
        "path_scope": "root", "relative_path": "processed/md_fit.xtc",
        "sha256": run["analysis_trajectory"]["sha256"],
        "size": run["analysis_trajectory"]["size"],
    }
    encoded = json.dumps(run)
    assert str(tmp_path) not in encoded
    assert load_snapshot_or_legacy(output).status.value == "SUCCESS"
    assert summary["trust_snapshot"]["run_id"] == run["run_id"]


class _NumericalRunner(CommandRunner):
    """Fake GROMACS output while preserving real command checkpoint logic."""

    def run(self, command, **kwargs):
        paths = [str(Path(path)) for path in kwargs.get("expected_outputs", ())]
        script = (
            "from pathlib import Path; import sys; "
            "[(p.parent.mkdir(parents=True, exist_ok=True), "
            "p.write_text('@ xaxis label \\\"Time (ps)\\\"\\n0 0.1\\n10 0.2\\n20 0.3\\n' "
            "if p.suffix == '.xvg' else 'generated')) for p in map(Path, sys.argv[1:])]"
        )
        return super().run([sys.executable, "-c", script, *paths], **kwargs)


def test_standalone_first_publication_failure_refuses_pending_retry(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch)
    project = tmp_path / "project"
    inputs = _sibling_inputs(project)
    output = project / "any" / "13_em-603b397b"
    original_publish = sa.publish_manifest_revision
    monkeypatch.setattr(
        sa, "publish_manifest_revision",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("simulated publication failure")),
    )
    first = _NumericalRunner(output / "logs", resume=True)
    with pytest.raises(RuntimeError, match="simulated publication failure"):
        sa.run_standalone_analysis(
            inputs, output, ["rmsf"], runner=first, max_analysis_frames=0,
        )
    assert first.external_command_launches > 0
    assert not (output / "manifest" / "artifact_manifest.json").exists()

    monkeypatch.setattr(sa, "publish_manifest_revision", original_publish)
    second = _NumericalRunner(output / "logs", resume=True)
    with pytest.raises(ValueError, match="pending"):
        sa.run_standalone_analysis(
            inputs, output, ["rmsf"], runner=second, max_analysis_frames=0,
        )
    assert second.external_command_launches == 0
    assert second.command_checkpoint_hits == 0


def test_valid_prior_publication_update_failure_rolls_back_then_reuses_checkpoints(tmp_path, monkeypatch):
    from analysis import publication_transaction as pt
    _patch_coordinator(monkeypatch)
    inputs = _sibling_inputs(tmp_path / 'project')
    output = tmp_path / 'project/any/13_em-603b397b'
    first = _NumericalRunner(output / 'logs', resume=True)
    summary = sa.run_standalone_analysis(inputs, output, ['rmsf'], runner=first, max_analysis_frames=0)
    assert first.external_command_launches > 0
    numerical = {Path(path): Path(path).read_bytes() for path in summary['produced']
                 if str(path).endswith('.xvg')}
    checkpoint_bytes = {path: path.read_bytes() for path in first.command_checkpoints.glob('*.json')}
    before = {output / relative: (output / relative).read_bytes()
              for relative in (*pt.DEFAULT_CONTROL_PATHS, pt.MARKER_PATH)
              if (output / relative).is_file()}
    old = load_snapshot_or_legacy(output)
    assert old.status.value == 'SUCCESS' and numerical and checkpoint_bytes
    # Force a real update while leaving every committed control intact.
    monkeypatch.setattr(sa, '_load_complete_analysis_cache', lambda *a, **k: None)
    failed = _NumericalRunner(output / 'logs', resume=True)
    primary = RuntimeError('injected update publication failure')
    with monkeypatch.context() as fault:
        def fail(*args, **kwargs):
            assert pt.read_publication_marker(output)['phase'] == 'pending'
            raise primary
        fault.setattr(sa, 'publish_manifest_revision', fail)
        with pytest.raises(RuntimeError) as caught:
            sa.run_standalone_analysis(inputs, output, ['rmsf'], runner=failed, max_analysis_frames=0)
    assert caught.value is primary
    assert failed.external_command_launches == 0
    assert failed.command_checkpoint_hits == first.external_command_launches
    assert all(path.read_bytes() == payload for path, payload in before.items())
    assert load_snapshot_or_legacy(output).snapshot == old.snapshot
    assert load_snapshot_or_legacy(output).status.value == 'SUCCESS'
    retry = _NumericalRunner(output / 'logs', resume=True)
    rebuilt = sa.run_standalone_analysis(inputs, output, ['rmsf'], runner=retry, max_analysis_frames=0)
    assert retry.external_command_launches == 0
    assert retry.command_checkpoint_hits == first.external_command_launches
    current = load_snapshot_or_legacy(output)
    assert current.status.value == 'SUCCESS'
    assert rebuilt['trust_snapshot']['result_set_digest'] == current.snapshot.result_set_digest
    assert current.snapshot.run_id == old.snapshot.run_id
    assert current.snapshot.execution_id != old.snapshot.execution_id
    assert [(result.key, result.status) for result in current.snapshot.results] == [
        (result.key, result.status) for result in old.snapshot.results]
    assert all(path.read_bytes() == payload for path, payload in numerical.items())
    assert all(path.read_bytes() == payload for path, payload in checkpoint_bytes.items())
    assert (output / pt.MARKER_PATH).read_bytes() != before[output / pt.MARKER_PATH]
    assert pt.read_publication_marker(output)['phase'] == 'committed'
    assert load_snapshot_or_legacy(output).status.value == 'SUCCESS'


@pytest.mark.parametrize('failure', ['render', 'incomplete'])
def test_report_only_checkpoint_rebuild_failure_stays_pending(tmp_path, monkeypatch, failure):
    from analysis import publication_transaction as pt
    _patch_coordinator(monkeypatch)
    inputs = _sibling_inputs(tmp_path / 'project')
    output = tmp_path / 'project/any/13_em-603b397b'
    first = _NumericalRunner(output / 'logs', resume=True)
    summary = sa.run_standalone_analysis(inputs, output, ['rmsf'], runner=first, max_analysis_frames=0)
    numerical = {Path(path): Path(path).read_bytes() for path in summary['produced']
                 if str(path).endswith('.xvg')}
    checkpoints = {path: path.read_bytes() for path in first.command_checkpoints.glob('*.json')}
    history = {path: path.read_bytes() for path in (output / 'manifest/history').rglob('*.json')}
    old_digest = summary['trust_snapshot']['result_set_digest']
    missing = Path(summary['report']['html'])
    missing.unlink()
    render = sa.generate_scientific_report
    def fail(*args, **kwargs):
        assert pt.read_publication_marker(output)['phase'] == 'pending'
        assert kwargs['result_snapshot'].run_id == summary['trust_snapshot']['run_id']
        if failure == 'render':
            raise RuntimeError('report rebuild failed')
        report = render(*args, **kwargs)
        Path(report['html']).unlink()
        return report
    monkeypatch.setattr(sa, 'generate_scientific_report', fail)
    second = _NumericalRunner(output / 'logs', resume=True)
    with pytest.raises((RuntimeError, ValueError), match='report rebuild failed|incomplete'):
        sa.run_standalone_analysis(inputs, output, ['rmsf'], runner=second, max_analysis_frames=0)
    assert second.external_command_launches == 0
    assert second.command_checkpoint_hits == first.external_command_launches
    assert pt.read_publication_marker(output)['phase'] == 'pending'
    assert load_snapshot_or_legacy(output).status.value == 'INVALID'
    assert not (output / pt.OWNER_PATH).exists()
    assert not missing.exists()
    assert json.loads((output / 'manifest/artifact_manifest.json').read_text(
        encoding='utf-8'))['result_set_digest'] == old_digest
    assert all(path.read_bytes() == payload for path, payload in numerical.items())
    assert all(path.read_bytes() == payload for path, payload in checkpoints.items())
    assert all(path.read_bytes() == payload for path, payload in history.items())
