"""Explicit source roles, schema versions and path-independent identity."""

import json
from pathlib import Path
import sys

import pytest

from analysis.provenance import RunProvenance, build_run_provenance
from workflow.file_identity import strong_file_identity_scope


def _run(root, source):
    root.mkdir(parents=True, exist_ok=True)
    source.mkdir(parents=True, exist_ok=True)
    for name in ("md.tpr", "md.xtc", "md.gro", "md.edr", "user.ndx"):
        (source / name).write_bytes(name.encode())
    (root / "fitted.xtc").write_bytes(b"aligned")
    return build_run_provenance(root=root, project_id="p", workflow_version="v", analysis_version="v",
        tpr=source / "md.tpr", source_trajectory=source / "md.xtc", input_structure=source / "md.gro",
        energy=source / "md.edr", user_index=source / "user.ndx", analysis_trajectory=root / "fitted.xtc",
        system_atom_count=2, object_registry={}, execution_id="test-execution")


@pytest.mark.parametrize("nested", [False, True])
def test_every_source_role_has_external_provenance(tmp_path, nested):
    source = tmp_path / "project/WT/09_md"
    root = tmp_path / ("project/WT/analysis/run" if nested else "project/analysis/run")
    run = _run(root, source)
    assert run.schema_version == 3
    for role in ("tpr", "source_trajectory", "input_structure", "energy", "user_index"):
        assert getattr(run, role).path_scope == "external_input"
    assert run.analysis_trajectory.path_scope == "root"
    assert RunProvenance.from_dict(run.to_dict()) == run
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((Path(__file__).parents[1] / "docs/schemas/run-provenance-v3.schema.json").read_text())
    jsonschema.validate(run.to_dict(), schema)


def test_relocation_does_not_change_run_id(tmp_path):
    assert _run(tmp_path / "one/out", tmp_path / "one/input").run_id == _run(tmp_path / "two/out", tmp_path / "two/input").run_id


def test_source_sha_reused_across_multiple_publication_records(tmp_path):
    with strong_file_identity_scope() as registry:
        _run(tmp_path / "out", tmp_path / "source")
        before = registry.actual_full_reads
        # No writes between repeated provenance snapshots.
        run = build_run_provenance(root=tmp_path / "out", project_id="p", workflow_version="v", analysis_version="v",
            tpr=tmp_path / "source/md.tpr", source_trajectory=tmp_path / "source/md.xtc",
            energy=tmp_path / "source/md.edr", user_index=tmp_path / "source/user.ndx",
            input_structure=tmp_path / "source/md.gro", analysis_trajectory=tmp_path / "out/fitted.xtc",
            system_atom_count=2, object_registry={})
        assert run.schema_version == 3
        assert registry.actual_full_reads == before


def test_windows_cross_volume_source_policy_without_claiming_real_io(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows path-policy unit test; real multi-volume IO remains unvalidated")
    import analysis.provenance as provenance
    import workflow.file_identity as identity
    root = Path("E:/AutoGMX/results/run")
    source = Path("D:/simulation/md.xtc")
    monkeypatch.setattr(identity, "_stamp", lambda path: (str(path), 1, 2, 10, 4, 5, 6))
    monkeypatch.setattr(provenance, "hash_file_sha256", lambda _path: "a" * 64)
    record = provenance.build_external_scientific_input_provenance(root, source)
    assert record.path_scope == "external_input"
    assert record.logical_path == "md.xtc"
    assert record.relative_path is None
