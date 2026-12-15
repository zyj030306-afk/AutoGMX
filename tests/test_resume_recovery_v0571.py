"""Cross-version recovery evidence and safe checkpoint adoption."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import pytest

from workflow.checkpoint import CheckpointStore
from workflow.config import default_config_path, load_yaml
from workflow.resume import RecoveryReport
from workflow.runner import CommandRunner
from workflow import pipeline
from workflow import simulation
from workflow import system_builder
from analysis import pipeline as analysis_pipeline
from workflow.errors import ValidationError


def test_adopt_existing_requires_named_validation_and_nonempty_outputs(
    tmp_path: Path,
) -> None:
    output = tmp_path / "result.dat"
    output.write_text("verified\n", encoding="utf-8")
    store = CheckpointStore(tmp_path / "project", {"stable": True})

    with pytest.raises(ValueError, match="validated_by"):
        store.adopt_existing("step", [output], validated_by="")

    empty = tmp_path / "empty.dat"
    empty.touch()
    with pytest.raises(FileNotFoundError, match="missing/empty"):
        store.adopt_existing("step", [empty], validated_by="unit-test")

    store.adopt_existing(
        "step", [output], validated_by="byte-identical regeneration",
        evidence={"comparison": "sha256"},
    )
    marker = json.loads(store.marker("step").read_text(encoding="utf-8"))
    assert marker["metadata"]["recovered_from_existing_outputs"] is True
    assert marker["metadata"]["validated_by"] == "byte-identical regeneration"
    assert marker["metadata"]["evidence"] == {"comparison": "sha256"}


def test_recovery_report_is_atomic_and_preserves_events(tmp_path: Path) -> None:
    report = RecoveryReport(tmp_path)
    report.record(
        "input_conversion", "recovered", "byte-identical staged conversion",
        files=[tmp_path / "input" / "complex_input.pdb"],
    )
    report.record("md_r001", "continued", "usable local CPT")

    payload = json.loads(
        (tmp_path / "reports" / "resume_recovery.json").read_text(encoding="utf-8")
    )
    assert payload["schema_version"] == 1
    assert [item["step"] for item in payload["events"][-2:]] == [
        "input_conversion", "md_r001",
    ]
    assert payload["events"][-2]["files"][0].endswith("complex_input.pdb")
    assert not (tmp_path / "reports" / "resume_recovery.json.tmp").exists()


def test_recovery_report_retries_brief_file_lock(tmp_path, monkeypatch):
    from analysis import artifact_manifest

    report = RecoveryReport(tmp_path)
    report.record("prepare", "started", "first event")
    replace = artifact_manifest.os.replace
    attempts = []

    def locked_once(source, target):
        attempts.append(target)
        if len(attempts) == 1:
            raise PermissionError("brief file lock")
        return replace(source, target)

    monkeypatch.setattr(artifact_manifest.os, "replace", locked_once)
    report.record("prepare", "continued", "second event")
    events = json.loads(report.path.read_text(encoding="utf-8"))["events"]
    assert [event["action"] for event in events] == ["started", "continued"]
    assert len(attempts) == 2
    assert not list(report.path.parent.glob("*.tmp"))


def test_existing_converted_input_is_adopted_only_after_identical_regeneration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "project"
    source = tmp_path / "source.sdf"
    prepared = root / "input" / "complex_input.pdb"
    prepared.parent.mkdir(parents=True)
    source.write_text("source\n", encoding="utf-8")
    prepared.write_text("converted\n", encoding="utf-8")
    store = CheckpointStore(root, {"stable": True})

    def convert(_source, output, _runner, _gmx):
        output.write_text("converted\n", encoding="utf-8")

    monkeypatch.setattr(pipeline, "ensure_pdb", convert)
    pipeline._ensure_resumable_input_conversion(
        root, source, prepared, object(), "gmx", store, RecoveryReport(root),
    )
    assert store.is_complete("input_conversion", [prepared], inputs=[source])
    assert prepared.read_text(encoding="utf-8") == "converted\n"

    store.marker("input_conversion").unlink()

    def changed(_source, output, _runner, _gmx):
        output.write_text("different\n", encoding="utf-8")

    monkeypatch.setattr(pipeline, "ensure_pdb", changed)
    with pytest.raises(ValidationError, match="does not match"):
        pipeline._ensure_resumable_input_conversion(
            root, source, prepared, object(), "gmx", store, RecoveryReport(root),
        )
    assert prepared.read_text(encoding="utf-8") == "converted\n"


def _fake_topology(directory: Path, *, atom="CA") -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "topol.top").write_text(
        '#include "protein.itp"\n[ system ]\nTest\n', encoding="utf-8",
    )
    (directory / "protein.itp").write_text(
        "[ moleculetype ]\nProtein 3\n", encoding="utf-8",
    )
    (directory / "complex.gro").write_text(
        f"Test\n1\n    1ALA  {atom:>5}    1   0.000   0.000   0.000\n1 1 1\n",
        encoding="utf-8",
    )
    (directory / "topology_components.json").write_text(
        json.dumps({
            "schema_version": 4,
            "topology_dependencies": ["protein.itp", "topol.top"],
            "buffer_parameterization_report": str(directory.parent / "reports" / "buffer.json"),
        }),
        encoding="utf-8",
    )


def test_topology_tree_recovery_requires_full_staged_match(tmp_path: Path) -> None:
    actual = tmp_path / "project" / "02_topology"
    staged = tmp_path / "project" / ".staging" / "candidate"
    _fake_topology(actual)
    _fake_topology(staged)
    source = actual.parent / "input" / "structure.pdb"
    for directory in (actual, staged):
        path = directory / "topology_components.json"
        metadata = json.loads(path.read_text(encoding="utf-8"))
        metadata["scientific_identity"] = {"payload": {"input_structure": [{"path": str(source)}]}}
        path.write_text(json.dumps(metadata), encoding="utf-8")

    outputs, mismatches = pipeline._compare_topology_trees(actual, staged)
    assert not mismatches
    assert {path.name for path in outputs} == {
        "topol.top", "complex.gro", "protein.itp", "topology_components.json",
    }

    (staged / "protein.itp").write_text("tampered\n", encoding="utf-8")
    _outputs, mismatches = pipeline._compare_topology_trees(actual, staged)
    assert "protein.itp" in mismatches


def test_topology_recovery_preserves_validated_pre_solvation_snapshot(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    actual = root / "02_topology"
    staged = root / ".staging" / "candidate"
    _fake_topology(actual)
    _fake_topology(staged)
    (actual / "topol.top").write_text(
        '#include "protein.itp"\n[ system ]\nProtein in water\n'
        "[ molecules ]\nProtein 1\nSOL 100\nNA 2\nCL 2\n",
        encoding="utf-8",
    )
    (staged / "topol.top").write_text(
        '#include "protein.itp"\n[ system ]\nProtein\n'
        "[ molecules ]\nProtein 1\n",
        encoding="utf-8",
    )
    store = CheckpointStore(root, {"stable": True})
    recovery = RecoveryReport(root)

    base = pipeline._adopt_staged_base_topology(actual, staged, store, recovery)

    assert base.read_bytes() == (staged / "topol.top").read_bytes()
    assert store.is_complete(
        "topology_before_solvation",
        [base],
        inputs=[actual / "complex.gro", actual / "topology_components.json"],
    )
    report = json.loads((root / "reports" / "resume_recovery.json").read_text(encoding="utf-8"))
    assert report["events"][-1]["step"] == "topology_before_solvation"


def test_topology_semantic_comparison_ignores_comments_whitespace_and_number_format(
    tmp_path: Path,
) -> None:
    actual = tmp_path / "actual.itp"
    staged = tmp_path / "staged.itp"
    actual.write_text(
        "; generated by older GROMACS\n[ atoms ]\n"
        "1   CT  1 MOL C1 1 -0.100000 12.0100 ; old comment\n",
        encoding="utf-8",
    )
    staged.write_text(
        "; generated by current GROMACS at another time\n[atoms]\n"
        "1 CT 1 MOL C1 1 -1e-1 12.01 ; current comment\n",
        encoding="utf-8",
    )
    assert pipeline._topology_artifacts_match(actual, staged)

    staged.write_text(
        "[ atoms ]\n1 CT 1 MOL C1 1 -0.2 12.01\n", encoding="utf-8",
    )
    assert not pipeline._topology_artifacts_match(actual, staged)


def test_topology_metadata_ignores_labels_but_not_molecule_identity(tmp_path: Path) -> None:
    old = {
        "schema_version": 3,
        "ligands": [{
            "component_id": "component_3", "component_label": "old label",
            "molecule_name": "L01", "net_charge": -4.0,
        }],
        "warnings": ["old wording"],
    }
    current = {
        "schema_version": 4,
        "ligands": [{
            "component_id": "component_3", "component_label": "new label",
            "molecule_name": "L01", "net_charge": -4,
        }],
        "warnings": ["new wording"],
    }
    assert pipeline._scientific_topology_metadata(
        old, topology_root=tmp_path / "old", project_root=tmp_path,
    ) == pipeline._scientific_topology_metadata(
        current, topology_root=tmp_path / "new", project_root=tmp_path,
    )

    current["ligands"][0]["molecule_name"] = "L02"
    assert pipeline._scientific_topology_metadata(
        old, topology_root=tmp_path / "old", project_root=tmp_path,
    ) != pipeline._scientific_topology_metadata(
        current, topology_root=tmp_path / "new", project_root=tmp_path,
    )


def test_topology_recovery_diff_reports_first_scientific_parameter_change(
    tmp_path: Path,
) -> None:
    actual, staged = tmp_path / "actual", tmp_path / "staged"
    actual.mkdir()
    staged.mkdir()
    (actual / "ligand.itp").write_text(
        "[ atoms ]\n1 CT 1 LIG C1 1 -0.1 12.01\n", encoding="utf-8",
    )
    (staged / "ligand.itp").write_text(
        "[ atoms ]\n1 CT 1 LIG C1 1 -0.2 12.01\n", encoding="utf-8",
    )
    output = pipeline._write_topology_recovery_diff(
        actual, staged, ["ligand.itp"], tmp_path / "diff.json",
    )
    payload = json.loads(output.read_text(encoding="utf-8"))
    difference = payload["mismatches"][0]["first_scientific_difference"]
    assert difference["actual"] == "-0.1"
    assert difference["rebuilt"] == "-0.2"


def test_root_topology_allows_only_post_solvation_dynamic_molecule_rows(
    tmp_path: Path,
) -> None:
    actual = tmp_path / "actual.top"
    staged = tmp_path / "staged.top"
    actual.write_text(
        '#include "protein.itp"\n[ system ]\nProtein in water\n[ molecules ]\n'
        "Protein 2\nL01 3\nNH4 10\nSOL 5000\nNA 20\nCL 12\n",
        encoding="utf-8",
    )
    staged.write_text(
        '#include "protein.itp"\n[ system ]\nProtein\n[ molecules ]\n'
        "Protein 2\nL01 3\nNH4 0\n",
        encoding="utf-8",
    )
    dynamic = {"NH4", *pipeline._DYNAMIC_SYSTEM_MOLECULES}
    assert pipeline._canonical_root_topology(
        actual, dynamic_molecules=dynamic,
    ) == pipeline._canonical_root_topology(
        staged, dynamic_molecules=dynamic,
    )

    actual.write_text(
        actual.read_text(encoding="utf-8").replace("Protein 2", "Protein 1"),
        encoding="utf-8",
    )
    assert pipeline._canonical_root_topology(
        actual, dynamic_molecules=dynamic,
    ) != pipeline._canonical_root_topology(
        staged, dynamic_molecules=dynamic,
    )

    actual.write_text(
        actual.read_text(encoding="utf-8")
        .replace("Protein 1", "Protein 2")
        .replace('#include "protein.itp"', '#include "different.itp"'),
        encoding="utf-8",
    )
    assert pipeline._canonical_root_topology(
        actual, dynamic_molecules=dynamic,
    ) != pipeline._canonical_root_topology(
        staged, dynamic_molecules=dynamic,
    )


def test_command_checkpoint_migrates_across_autogmx_version_and_mtime(
    tmp_path: Path,
) -> None:
    output = tmp_path / "count.txt"
    command = [
        sys.executable, "-c",
        "from pathlib import Path; p=Path('count.txt'); "
        "p.write_text(str(int(p.read_text())+1) if p.exists() else '1')",
    ]
    runner = CommandRunner(tmp_path / "logs", resume=True)
    runner.run(command, cwd=tmp_path, expected_outputs=[output])
    original = next(runner.command_checkpoints.glob("*.json"))
    payload = json.loads(original.read_text(encoding="utf-8"))
    payload["identity"]["autogmx_version"] = "0.5.68"
    legacy = original.with_name("legacy-v0568.json")
    legacy.write_text(json.dumps(payload), encoding="utf-8")
    original.unlink()
    stat = output.stat()
    os.utime(output, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

    runner.run(command, cwd=tmp_path, expected_outputs=[output])

    assert output.read_text(encoding="utf-8") == "1"
    record = json.loads(
        runner.command_log.read_text(encoding="utf-8").splitlines()[-1]
    )
    assert record["resumed"] is True


def test_complete_unmarked_md_stage_is_adopted_after_log_and_qc(
    tmp_path: Path,
) -> None:
    stage_dir = tmp_path / "09_md"
    stage_dir.mkdir()
    tpr = stage_dir / "md.tpr"
    tpr.write_text("tpr\n", encoding="utf-8")
    suffixes = ["gro", "edr", "log", "cpt", "xtc"]
    outputs = []
    for suffix in suffixes:
        path = stage_dir / f"md.{suffix}"
        path.write_text(
            "Finished mdrun\nPerformance: 1.0 1.0\n" if suffix == "log" else suffix,
            encoding="utf-8",
        )
        outputs.append(path)
    energy = stage_dir / "md_summary.xvg"
    energy.write_text("0 1\n", encoding="utf-8")
    outputs.append(energy)
    store = CheckpointStore(tmp_path, {"simulation": {}})

    result = simulation._adopt_completed_stage_if_valid(
        tmp_path, {"simulation": {}}, store, RecoveryReport(tmp_path),
        marker_name="md_r001", stage="md", replica=1,
        stage_dir=stage_dir, stem="md", tpr=tpr,
        expected_suffixes=suffixes, checkpoint_expected=outputs,
    )

    assert result and result["status"] == "PASS"
    assert store.is_complete("md_r001", outputs, inputs=[tpr])


def test_complete_unmarked_restrained_em_is_adopted_without_gromacs(
    tmp_path: Path,
) -> None:
    class NoCommandRunner:
        dry_run = False

        @staticmethod
        def raise_if_cancelled() -> None:
            return None

        @staticmethod
        def run(*_args, **_kwargs):
            raise AssertionError("complete restrained EM recovery must not rerun GROMACS")

    config = {
        "workflow": {
            "protocol": {"restraint_schedule_kj_mol_nm2": [1000.0, 0.0]},
        },
        "simulation": {},
        "hardware": {},
    }
    topology = tmp_path / "02_topology" / "topol.top"
    index = tmp_path / "config" / "index.ndx"
    mdp = tmp_path / "config" / "mdp" / "em_restrained_01.mdp"
    coordinates = tmp_path / "05_ions" / "ionized.gro"
    for path in (topology, index, mdp, coordinates):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{path.name}\n", encoding="utf-8")
    stage_dir = tmp_path / "06_em" / "restrained_01"
    stage_dir.mkdir(parents=True)
    stem = "em_restrained_01"
    expected = []
    for suffix in ("tpr", "gro", "edr", "log"):
        path = stage_dir / f"{stem}.{suffix}"
        path.write_text(
            "Finished mdrun\nPerformance: 1.0 1.0\n" if suffix == "log" else suffix,
            encoding="utf-8",
        )
        expected.append(path)
    summary = stage_dir / f"{stem}_summary.xvg"
    summary.write_text("0 -1\n", encoding="utf-8")
    expected.append(summary)
    store = CheckpointStore(tmp_path, config)

    recovered_coordinates, results = simulation._run_restrained_em_schedule(
        tmp_path, config, NoCommandRunner(), "gmx", store, topology, index,
    )

    assert recovered_coordinates == stage_dir / f"{stem}.gro"
    assert results and results[0]["status"] == "PASS"
    assert store.is_complete(
        stem,
        expected,
        inputs=[mdp, coordinates, topology, index],
    )


def test_restrained_em_marker_survives_nonstage_default_changes(
    tmp_path: Path,
) -> None:
    class NoCommandRunner:
        dry_run = False

        @staticmethod
        def raise_if_cancelled() -> None:
            return None

        @staticmethod
        def run(*_args, **_kwargs):
            raise AssertionError("a valid cross-version marker must not rerun GROMACS")

    shared = {
        "workflow": {
            "protocol": {"restraint_schedule_kj_mol_nm2": [1000.0, 0.0]},
        },
        "simulation": {},
        "hardware": {},
    }
    old_config = {**shared, "new_packaged_default": False}
    new_config = {**shared, "new_packaged_default": True}
    topology = tmp_path / "02_topology" / "topol.top"
    index = tmp_path / "config" / "index.ndx"
    mdp = tmp_path / "config" / "mdp" / "em_restrained_01.mdp"
    coordinates = tmp_path / "05_ions" / "ionized.gro"
    for path in (topology, index, mdp, coordinates):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{path.name}\n", encoding="utf-8")
    stage_dir = tmp_path / "06_em" / "restrained_01"
    stage_dir.mkdir(parents=True)
    stem = "em_restrained_01"
    expected = []
    for suffix in ("tpr", "gro", "edr", "log"):
        path = stage_dir / f"{stem}.{suffix}"
        path.write_text(
            "Finished mdrun\nPerformance: 1.0 1.0\n" if suffix == "log" else suffix,
            encoding="utf-8",
        )
        expected.append(path)
    summary = stage_dir / f"{stem}_summary.xvg"
    summary.write_text("0 -1\n", encoding="utf-8")
    expected.append(summary)
    inputs = [mdp, coordinates, topology, index]
    CheckpointStore(tmp_path, old_config).complete(stem, expected, inputs=inputs)
    new_store = CheckpointStore(tmp_path, new_config)

    recovered_coordinates, results = simulation._run_restrained_em_schedule(
        tmp_path, new_config, NoCommandRunner(), "gmx", new_store, topology, index,
    )

    assert recovered_coordinates == stage_dir / f"{stem}.gro"
    assert results and results[0]["status"] == "PASS"
    assert new_store.is_complete(stem, expected, inputs=inputs)
    marker = json.loads(new_store.marker(stem).read_text(encoding="utf-8"))
    assert marker["metadata"]["config_hash_migrations"]


def test_complete_unmarked_plain_em_is_adopted_before_tpr_conflict_check(
    tmp_path: Path,
) -> None:
    class NoCommandRunner:
        dry_run = False

        @staticmethod
        def raise_if_cancelled() -> None:
            return None

        @staticmethod
        def run(*_args, **_kwargs):
            raise AssertionError("complete EM recovery must not rerun GROMACS")

    config = load_yaml(default_config_path())
    config["project"]["output_directory"] = str(tmp_path)
    config["simulation"]["replicas"] = 1
    config["workflow"] = {
        "mode": "template",
        "template_id": "standard_md",
        "protocol": {"restraint_schedule_kj_mol_nm2": [0.0]},
    }
    topology = tmp_path / "02_topology" / "topol.top"
    index = tmp_path / "config" / "index.ndx"
    ionized = tmp_path / "05_ions" / "ionized.gro"
    for path in (topology, index, ionized):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{path.name}\n", encoding="utf-8")
    ionized.write_text(
        "ionized\n1\n    1ALA     CA    1   0.100   0.100   0.100\n"
        "1.00000 1.00000 1.00000\n",
        encoding="utf-8",
    )
    stage_dir = tmp_path / "06_em"
    stage_dir.mkdir(parents=True)
    expected = []
    tpr = stage_dir / "em.tpr"
    tpr.write_text("tpr\n", encoding="utf-8")
    for suffix in ("gro", "edr", "log"):
        path = stage_dir / f"em.{suffix}"
        path.write_text(
            "Finished mdrun\nPerformance: 1.0 1.0\n" if suffix == "log" else suffix,
            encoding="utf-8",
        )
        expected.append(path)
    (stage_dir / "em.gro").write_text(
        "em\n1\n    1ALA     CA    1   0.100   0.100   0.100\n"
        "1.00000 1.00000 1.00000\n",
        encoding="utf-8",
    )
    summary = stage_dir / "em_summary.xvg"
    summary.write_text("0 -1\n", encoding="utf-8")
    expected.append(summary)
    store = CheckpointStore(tmp_path, config)

    results = simulation.run_simulations(
        tmp_path, config, NoCommandRunner(), "gmx", store,
        from_stage="em", to_stage="em",
    )

    assert results and results[0]["status"] == "PASS"
    assert store.is_complete("em", expected, inputs=[tpr])


def test_partial_stage_without_cpt_cannot_be_adopted(tmp_path: Path) -> None:
    stage_dir = tmp_path / "08_npt"
    stage_dir.mkdir()
    tpr = stage_dir / "npt.tpr"
    tpr.write_text("tpr", encoding="utf-8")
    (stage_dir / "npt.log").write_text("interrupted\n", encoding="utf-8")
    result = simulation._adopt_completed_stage_if_valid(
        tmp_path, {"simulation": {}}, CheckpointStore(tmp_path, {}),
        RecoveryReport(tmp_path), marker_name="npt_r001", stage="npt",
        replica=1, stage_dir=stage_dir, stem="npt", tpr=tpr,
        expected_suffixes=["gro", "edr", "log", "cpt", "xtc"],
        checkpoint_expected=[stage_dir / "npt.log"],
    )
    assert result is None


def test_runtime_mdp_is_never_overwritten_when_configuration_changed(
    tmp_path: Path,
) -> None:
    path = tmp_path / "md_runtime.mdp"
    path.write_text("nsteps = 100\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="differs"):
        simulation._write_runtime_mdp_safely(path, "nsteps = 200\n")
    assert path.read_text(encoding="utf-8") == "nsteps = 100\n"


def _completed_analysis_fixture(tmp_path: Path):
    project = tmp_path / "project"
    md = project / "09_md"
    analysis = project / "analysis"
    config_dir = project / "config"
    for directory in (md, analysis, config_dir):
        directory.mkdir(parents=True, exist_ok=True)
    tpr, xtc, edr, index = (
        md / "md.tpr", md / "md.xtc", md / "md.edr", config_dir / "index.ndx",
    )
    for path in (tpr, xtc, edr, index):
        path.write_text(path.suffix, encoding="utf-8")
    production_outputs = []
    for suffix in ("gro", "edr", "log", "cpt", "xtc"):
        path = md / f"md.{suffix}"
        if not path.exists():
            path.write_text(suffix, encoding="utf-8")
        production_outputs.append(path)
    energy = md / "md_summary.xvg"
    energy.write_text("0 1\n", encoding="utf-8")
    production_outputs.append(energy)
    produced = analysis / "rmsd.xvg"
    processed = analysis / "processed.xtc"
    produced.write_text("0 0.1\n", encoding="utf-8")
    processed.write_text("trajectory", encoding="utf-8")
    plan = analysis / "analysis_plan.json"
    plan.write_text(json.dumps({"inputs": {
        "topology": str(tpr), "trajectory": str(xtc),
        "energy": str(edr), "index": str(index),
    }}), encoding="utf-8")
    summary = analysis / "analysis_summary.json"
    summary.write_text(json.dumps({
        "replica_analyzed": 1,
        "analysis_plan": str(plan),
        "processed": {"fitted": str(processed)},
        "standard": {"produced": [str(produced)]},
    }), encoding="utf-8")
    store = CheckpointStore(project, {})
    store.complete("md_r001", production_outputs, inputs=[tpr])
    return project, store, summary, [tpr, xtc, edr, index]


def test_legacy_replica_analysis_marker_is_upgraded_without_rerun(
    tmp_path: Path,
) -> None:
    project, store, summary, inputs = _completed_analysis_fixture(tmp_path)
    store.complete("analysis_r001", [summary])  # pre-0.5.71 marker had no inputs

    loaded = analysis_pipeline._load_resumable_replica_summary(
        project, {}, store, replica=1, summary_path=summary,
        analysis_inputs=inputs, recovery=RecoveryReport(project),
    )

    assert loaded and loaded["replica_analyzed"] == 1
    marker = json.loads(store.marker("analysis_r001").read_text(encoding="utf-8"))
    assert len(marker["inputs"]) == 4


def test_changed_production_input_blocks_stale_analysis_reuse(
    tmp_path: Path,
) -> None:
    project, store, summary, inputs = _completed_analysis_fixture(tmp_path)
    store.complete("analysis_r001", [summary], inputs=inputs)
    inputs[1].write_text("changed trajectory", encoding="utf-8")

    with pytest.raises(ValidationError, match="cannot safely adopt"):
        analysis_pipeline._load_resumable_replica_summary(
            project, {}, store, replica=1, summary_path=summary,
            analysis_inputs=inputs, recovery=RecoveryReport(project),
        )


def _write_gro(path: Path, atoms: list[tuple[int, str, str]]) -> None:
    lines = ["test", str(len(atoms))]
    for number, (resid, residue, atom) in enumerate(atoms, 1):
        lines.append(
            f"{resid:5d}{residue:<5}{atom:>5}{number:5d}"
            f"{number / 100:8.3f}{0.0:8.3f}{0.0:8.3f}"
        )
    lines.append("   3.00000   3.00000   3.00000")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_existing_ion_stage_validates_water_replacement_and_topology_counts(
    tmp_path: Path,
) -> None:
    preion = tmp_path / "solvated.gro"
    ionized = tmp_path / "ionized.gro"
    topology = tmp_path / "topol_postion.top"
    _write_gro(preion, [
        (1, "ALA", "CA"),
        (2, "SOL", "OW"), (2, "SOL", "HW1"), (2, "SOL", "HW2"),
        (3, "SOL", "OW"), (3, "SOL", "HW1"), (3, "SOL", "HW2"),
    ])
    _write_gro(ionized, [
        (1, "ALA", "CA"),
        (2, "SOL", "OW"), (2, "SOL", "HW1"), (2, "SOL", "HW2"),
        (3, "NA", "NA"),
    ])
    topology.write_text(
        "[ molecules ]\nProtein 1\nSOL 1\nNA 1\n", encoding="utf-8",
    )

    evidence = system_builder._validate_existing_ion_stage(
        preion, ionized, topology,
    )

    assert evidence["water_molecules"] == 1
    assert evidence["ion_counts"] == {"NA": 1}

    topology.write_text(
        "[ molecules ]\nProtein 1\nSOL 2\nNA 1\n", encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="do not match"):
        system_builder._validate_existing_ion_stage(preion, ionized, topology)
