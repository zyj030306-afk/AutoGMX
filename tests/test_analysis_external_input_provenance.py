"""Role-scoped run provenance for scientific inputs outside publication roots."""

from dataclasses import asdict
import hashlib
import json
from pathlib import Path

import pytest

import analysis.provenance as provenance_module
from analysis.provenance import FileProvenance, RunProvenance, build_run_provenance


def _run(root: Path, external: Path, *, initialize=True):
    root.mkdir(parents=True, exist_ok=True)
    external.mkdir(parents=True, exist_ok=True)
    if initialize:
        (root / "fitted.xtc").write_bytes(b"fitted trajectory")
        (external / "input.gro").write_bytes(b"coordinates")
        (external / "topol.tpr").write_bytes(b"topology")
        (external / "source.xtc").write_bytes(b"source trajectory")
    return build_run_provenance(
        root=root, project_id="project", workflow_version="0.6.14", analysis_version="1",
        input_structure=external / "input.gro", tpr=external / "topol.tpr",
        source_trajectory=external / "source.xtc", analysis_trajectory=root / "fitted.xtc",
        system_atom_count=4, object_registry={"objects": ["protein"]},
        start_ps=0.0, end_ps=1.0, execution_id="test-execution",
        generated_at="2026-09-30T00:00:00+00:00",
    )


def test_external_scientific_inputs_are_hashed_without_serializing_their_paths(tmp_path):
    run = _run(tmp_path / "project" / "wt" / "06_em", tmp_path / "project" / "any" / "13_em-603b397b")
    assert run.schema_version == 3
    for record, expected in (
        (run.input_structure, b"coordinates"), (run.tpr, b"topology"),
        (run.source_trajectory, b"source trajectory"),
    ):
        assert record.path_scope == "external_input"
        assert record.relative_path is None
        assert record.logical_path in {"input.gro", "topol.tpr", "source.xtc"}
        assert record.size == len(expected)
        assert record.sha256 == hashlib.sha256(expected).hexdigest()
    assert run.analysis_trajectory.path_scope == "root"
    assert run.analysis_trajectory.relative_path == "fitted.xtc"
    payload = json.dumps(asdict(run))
    assert str(tmp_path).replace("\\", "/") not in payload.replace("\\", "/")
    assert ".." not in payload


def test_generated_analysis_trajectory_may_not_escape_the_publication_root(tmp_path):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir(parents=True, exist_ok=True)
    outside.mkdir(parents=True, exist_ok=True)
    for name in ("input.gro", "topol.tpr", "source.xtc", "fitted.xtc"):
        (outside / name).write_bytes(name.encode())
    with pytest.raises(ValueError, match="outside"):
        build_run_provenance(root=root, project_id="p", workflow_version="v", analysis_version="a",
            input_structure=outside / "input.gro", tpr=outside / "topol.tpr",
            source_trajectory=outside / "source.xtc", analysis_trajectory=outside / "fitted.xtc",
            system_atom_count=1, object_registry={})
    run = _run(root, outside)
    with pytest.raises(ValueError, match="analysis_trajectory"):
        RunProvenance.from_dict({
            **run.to_dict(),
            "analysis_trajectory": {"path_scope": "external_input", "logical_path": "fitted.xtc",
                                    "sha256": "a" * 64, "size": 1},
        })


def test_external_input_identity_is_content_based_and_legacy_records_default_to_root(tmp_path):
    first = _run(tmp_path / "one" / "wt" / "06_em", tmp_path / "one" / "any" / "13_em-603b397b")
    second = _run(tmp_path / "two" / "wt" / "06_em", tmp_path / "two" / "other" / "copied-inputs")
    assert first.run_id == second.run_id
    (tmp_path / "two" / "other" / "copied-inputs" / "topol.tpr").write_bytes(b"changed topology")
    third_root = tmp_path / "three" / "wt" / "06_em"
    third_root.mkdir(parents=True)
    (third_root / "fitted.xtc").write_bytes(b"fitted trajectory")
    changed = _run(third_root, tmp_path / "two" / "other" / "copied-inputs", initialize=False)
    assert changed.run_id != first.run_id

    legacy = FileProvenance.from_dict({"relative_path": "data/topol.tpr", "sha256": "a" * 64, "size": 7})
    assert legacy.path_scope == "root"
    assert legacy.logical_path is None
    with pytest.raises(ValueError, match="scope"):
        FileProvenance.from_dict({"relative_path": "data/topol.tpr", "sha256": "a" * 64, "size": 7, "path_scope": "other"})
    legacy_run = RunProvenance.from_dict({
        **asdict(first), "schema_version": 1,
        "tpr": {"relative_path": "data/topol.tpr", "sha256": "a" * 64, "size": 7},
        "source_trajectory": {"relative_path": "data/source.xtc", "sha256": "b" * 64, "size": 8},
        "analysis_trajectory": {"relative_path": "data/fitted.xtc", "sha256": "c" * 64, "size": 9},
        "input_structure": None,
    })
    assert legacy_run.schema_version == 1
    assert legacy_run.tpr.path_scope == "root"
    with pytest.raises(ValueError, match="Schema-1.*external input scope"):
        RunProvenance.from_dict({**first.to_dict(), "schema_version": 1})


def test_external_inputs_fail_closed_when_missing_or_changed_while_hashing(tmp_path, monkeypatch):
    root = tmp_path / "root"
    external = tmp_path / "outside"
    _run(root, external)
    (external / "topol.tpr").unlink()
    with pytest.raises(FileNotFoundError):
        _run(root, external, initialize=False)
    (external / "topol.tpr").write_bytes(b"topology")
    real_hash = provenance_module.hash_file_sha256

    def mutate_after_hash(path):
        digest = real_hash(path)
        if Path(path).name == "topol.tpr":
            Path(path).write_bytes(b"changed during hash")
        return digest

    monkeypatch.setattr(provenance_module, "hash_file_sha256", mutate_after_hash)
    with pytest.raises(OSError, match="changed during provenance hashing"):
        _run(root, external, initialize=False)


def test_v2_schema_validates_root_and_external_input_records(tmp_path):
    jsonschema = pytest.importorskip("jsonschema")
    run = _run(tmp_path / "project" / "wt" / "06_em", tmp_path / "project" / "any" / "13_em-603b397b")
    schema = json.loads((Path(__file__).parents[1] / "docs/schemas/run-provenance-v2.schema.json").read_text())
    payload = run.to_dict()
    # v2 remains readable/valid; new writers emit v3 with optional roles.
    payload["schema_version"] = 2
    payload.pop("energy")
    payload.pop("user_index")
    assert RunProvenance.from_dict(payload).schema_version == 2
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(payload, schema)
    payload["tpr"]["relative_path"] = "C:/leak.tpr"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(payload, schema)
