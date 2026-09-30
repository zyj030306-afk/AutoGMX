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


def test_standalone_reuses_verified_command_checkpoints_after_failed_publication(tmp_path, monkeypatch):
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
    summary = sa.run_standalone_analysis(
        inputs, output, ["rmsf"], runner=second, max_analysis_frames=0,
    )
    assert second.external_command_launches == 0
    assert second.command_checkpoint_hits == first.external_command_launches
    assert load_snapshot_or_legacy(output).status.value == "SUCCESS"
    assert summary["trust_snapshot"]["run_id"]
