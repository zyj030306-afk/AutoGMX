"""Real trusted publications for combined-analysis coordinator tests."""

import json

from analysis.artifact_manifest import ArtifactManifest
from test_analysis_trust_standalone_v0614 import _run


def publication_case(tmp_path, monkeypatch):
    with monkeypatch.context() as stage:
        _run(tmp_path, stage, selection=["rmsf"])
    root = tmp_path / "out"
    summary = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    return root, summary


def read_manifest(root):
    value = json.loads((root / "manifest/artifact_manifest.json").read_text(encoding="utf-8"))
    return ArtifactManifest.from_dict(value)


def numerical_records(manifest):
    return tuple(record for record in manifest.artifacts if record.analysis_id != "publication_control")
