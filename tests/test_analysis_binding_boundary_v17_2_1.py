"""V17.2.1 admission, frozen sources and generated-trajectory boundaries."""

import json
from pathlib import Path

import pytest

from analysis import standalone as sa
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from test_analysis_trust_standalone_v0614 import _TrustRunner, _patch_coordinator, _synthetic_gro


def _inputs(root, name="WT"):
    source = root / name / "09_md"
    source.mkdir(parents=True)
    for filename, value in (("md.tpr", b"topology"), ("md.xtc", b"trajectory"),
                            ("md.edr", b"energy")):
        (source / filename).write_bytes(value + name.encode())
    (source / "md.gro").write_text(_synthetic_gro(), encoding="utf-8")
    return sa.discover_inputs([source / filename for filename in ("md.tpr", "md.xtc", "md.gro", "md.edr")])


@pytest.mark.parametrize("role", ["topology", "trajectory", "coordinates", "energy", "index"])
def test_changed_source_during_analysis_never_publishes(tmp_path, monkeypatch, role):
    _patch_coordinator(monkeypatch)
    inputs = _inputs(tmp_path)
    if role == "index":
        inputs.index = inputs.topology.with_suffix(".ndx")
        inputs.index.write_text("[ custom ]\n1 2\n", encoding="utf-8")
    output = tmp_path / "analysis" / "WT-run"
    def mutate(message):
        if message == "运行所选分析…":
            with getattr(inputs, role).open("ab") as stream:
                stream.write(b"changed during run")
    with pytest.raises(RuntimeError, match="INPUT_CHANGED_DURING_RUN"):
        sa.run_standalone_analysis(inputs, output, ["rmsf"], runner=_TrustRunner(),
                                   max_analysis_frames=0, progress=mutate)
    assert not (output / "manifest/artifact_manifest.json").exists()


def test_foreign_heavy_trajectory_rejected_before_numerical_consumer(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch)
    inputs = _inputs(tmp_path)
    output = tmp_path / "analysis/WT-run"
    foreign = tmp_path / "analysis/M5-run/processed/heavy/heavy_uniform.xtc"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"foreign generated trajectory")
    original = sa.prepare_heavy_analysis_trajectory
    def wrong_heavy(*args, **kwargs):
        return {**original(*args, **kwargs), "trajectory": foreign}
    monkeypatch.setattr(sa, "prepare_heavy_analysis_trajectory", wrong_heavy)
    runner = _TrustRunner()
    with pytest.raises(RuntimeError, match="TRAJECTORY_LINEAGE_MISMATCH"):
        sa.run_standalone_analysis(inputs, output, ["pca"], runner=runner, max_analysis_frames=0)
    assert not any("-f" in cmd and cmd[cmd.index("-f") + 1] == str(foreign) for cmd in runner.calls)


def test_missing_selected_source_fails_before_any_command(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch)
    inputs = _inputs(tmp_path)
    inputs.trajectory.unlink()
    runner = _TrustRunner()
    with pytest.raises(RuntimeError, match="SELECTED_SOURCE_INPUT_MISSING"):
        sa.run_standalone_analysis(inputs, tmp_path / "analysis/run", ["rmsf"], runner=runner, max_analysis_frames=0)
    assert runner.calls == []


def test_preflight_does_not_hash(tmp_path, monkeypatch):
    from analysis import input_binding as binding
    source = tmp_path / "md.xtc"
    source.write_bytes(b"source")
    monkeypatch.setattr(binding, "exact_sha256", lambda _p: pytest.fail("preflight must not hash"))
    boundary = binding.AnalysisExecutionBoundary(tmp_path / "analysis/run", {"trajectory": source})
    boundary.verify_sources()


def test_generated_traversal_is_not_external_input(tmp_path):
    from analysis.input_binding import AnalysisExecutionBoundary
    source = tmp_path / "md.xtc"
    source.write_bytes(b"source")
    boundary = AnalysisExecutionBoundary(tmp_path / "out", {"trajectory": source})
    with pytest.raises(RuntimeError, match="ARTIFACT_OUTSIDE_PUBLICATION_ROOT"):
        boundary.register_generated(tmp_path / "out/../escape.xtc", parents=[source], role="aligned")


def test_binding_evidence_five_stage_wt(tmp_path, monkeypatch):
    from analysis.input_datasets import discover_analysis_datasets
    from PySide6.QtCore import Qt
    from selected_residue_v0601_helpers import make_analysis_page
    for name in ("M5", "WT", "MUT"):
        _inputs(tmp_path, name)
    discovery = discover_analysis_datasets([tmp_path])
    assert discovery.ready_count == 3
    assert len({ds.dataset_id for ds in discovery.datasets}) == 3
    page = make_analysis_page(monkeypatch)
    monkeypatch.setattr(page, "_refresh_residue_catalog", lambda: None)
    monkeypatch.setattr(page, "_refresh_multimer_detection", lambda: None)
    page._install_dataset_discovery(discovery)
    wt = next(ds for ds in discovery.datasets if ds.directory == (tmp_path / "WT/09_md").resolve())
    try:
        page.dataset_panel.item_for_dataset(wt.dataset_id).setCheckState(0, Qt.CheckState.Checked)
        assert page.dataset_panel.current_dataset_id() == wt.dataset_id
        assert page._datasets_by_id[page._current_dataset_id] is wt
        assert page._inputs.topology == wt.inputs.topology
        for check in page._checks.values():
            check.setChecked(False)
        page._checks["rmsf"].setChecked(True)
        page.output.setText(str(tmp_path / "analysis"))
        job, = page._build_batch_plan()
        assert job.inputs.topology == wt.inputs.topology
        _patch_coordinator(monkeypatch)
        runner = _TrustRunner()
        sa.run_standalone_analysis(job.inputs, job.output_dir, job.standard_selection, runner=runner, max_analysis_frames=0)
        plan = json.loads((job.output_dir / "analysis_plan.json").read_text(encoding="utf-8"))
        assert plan["inputs"]["topology"] == str(wt.inputs.topology)
        assert plan["inputs"]["dataset_id"] == wt.dataset_id
        command = next(cmd for cmd in runner.calls if cmd[1] == "trjconv" and "-f" in cmd)
        assert command[command.index("-s") + 1] == str(wt.inputs.topology)
        assert command[command.index("-f") + 1] == str(wt.inputs.trajectory)
        assert load_snapshot_or_legacy(job.output_dir).status.value == "SUCCESS"
    finally:
        page._analysis_eta_timer.stop()
        page.deleteLater()


def test_binding_mismatch_fails_before_expensive_command(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch)
    inputs = _inputs(tmp_path)
    inputs.binding_paths = {"trajectory": str(tmp_path / "M5/09_md/md.xtc")}
    runner = _TrustRunner()
    with pytest.raises(RuntimeError, match="DATASET_BINDING_MISMATCH"):
        sa.run_standalone_analysis(inputs, tmp_path / "analysis/run", ["rmsf"], runner=runner, max_analysis_frames=0)
    assert not runner.calls


def test_cli_resolution_is_explicit_and_ambiguous_directory_rejected(tmp_path):
    inputs = _inputs(tmp_path)
    _inputs(tmp_path, "M5")
    selected = sa.resolve_execution_inputs([inputs.topology, inputs.trajectory])
    assert selected.topology == inputs.topology
    assert selected.trajectory == inputs.trajectory
    with pytest.raises(RuntimeError, match="AMBIGUOUS_TOPOLOGY"):
        sa.resolve_execution_inputs([tmp_path])
    selected.trajectory.unlink()
    with pytest.raises(RuntimeError, match="SELECTED_SOURCE_INPUT_MISSING"):
        sa.resolve_execution_inputs([selected.topology, selected.trajectory])


def test_same_root_unregistered_trajectory_not_admitted_by_basename(tmp_path):
    from analysis.input_binding import AnalysisExecutionBoundary
    source = tmp_path / "md.xtc"
    source.write_bytes(b"source")
    boundary = AnalysisExecutionBoundary(tmp_path / "out", {"trajectory": source})
    stale = boundary.root / "processed/md_fit.xtc"
    stale.parent.mkdir()
    stale.write_bytes(b"stale other dataset")
    with pytest.raises(RuntimeError, match="TRAJECTORY_LINEAGE_MISMATCH"):
        boundary.verify_generated(stale)


def test_generated_link_rejected_and_explicit_source_alias_binds_target(tmp_path):
    from analysis.input_binding import AnalysisExecutionBoundary
    source = tmp_path / "md.xtc"
    source.write_bytes(b"source")
    alias = tmp_path / "selected.xtc"
    try:
        alias.symlink_to(source)
    except OSError:
        pytest.skip("OS does not permit creating symlinks")
    boundary = AnalysisExecutionBoundary(tmp_path / "out", {"trajectory": alias})
    assert boundary.sources["trajectory"] == source.resolve()
    generated = boundary.root / "md_fit.xtc"
    generated.symlink_to(source)
    with pytest.raises(RuntimeError, match="ARTIFACT_OUTSIDE_PUBLICATION_ROOT"):
        boundary.register_generated(generated, parents=[source], role="aligned")


def test_final_progress_input_change_rolls_back_publication_and_cache(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch)
    inputs = _inputs(tmp_path)
    output = tmp_path / "analysis/WT-run"
    def mutate(message):
        if message == "完成。":
            inputs.trajectory.write_bytes(b"changed after manifest but before return")
    with pytest.raises(RuntimeError, match="INPUT_CHANGED_DURING_RUN"):
        sa.run_standalone_analysis(inputs, output, ["rmsf"], runner=_TrustRunner(),
                                   max_analysis_frames=0, progress=mutate)
    assert not (output / "manifest/artifact_manifest.json").exists()
    assert not (output / ".analysis_cache/analysis_manifest.json").exists()


@pytest.mark.parametrize("role", ["topology", "trajectory", "coordinates", "energy", "index"])
def test_integrated_replica_source_change_cannot_publish(tmp_path, monkeypatch, role):
    from analysis import pipeline
    from test_analysis_trust_pipeline_v0614 import _setup
    from workflow.simulation import production_files
    config, store = _setup(tmp_path, monkeypatch)
    tpr, xtc, edr = production_files(tmp_path, config, 1)
    sources = {"topology": tpr, "trajectory": xtc, "energy": edr,
               "coordinates": tpr.with_suffix(".gro"), "index": tmp_path / "config/index.ndx"}
    class MutatingRunner(_TrustRunner):
        def run(self, command, **kwargs):
            result = super().run(command, **kwargs)
            if "rms" in command:
                with sources[role].open("ab") as stream:
                    stream.write(b"changed during numerical command")
            return result
    with pytest.raises(RuntimeError, match="INPUT_CHANGED_DURING_RUN"):
        pipeline.analyze_project(tmp_path, config, MutatingRunner(), "gmx", store)
    assert not (tmp_path / "analysis/manifest/artifact_manifest.json").exists()


def test_integrated_changed_source_gro_is_not_adopted_as_cached_result(tmp_path, monkeypatch):
    from analysis import pipeline
    from test_analysis_trust_pipeline_v0614 import _setup
    from workflow.simulation import production_files
    config, store = _setup(tmp_path, monkeypatch)
    first = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    gro = production_files(tmp_path, config, 1)[0].with_suffix(".gro")
    # The fixture's title can vary; always make a harmless, valid byte change.
    gro.write_text("changed source title\n" + gro.read_text().split("\n", 1)[1], encoding="utf-8")
    second = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert second["planned_analysis_definition_digest"] != first["planned_analysis_definition_digest"]
    assert second["trust_snapshot"]["execution_id"] != first["trust_snapshot"]["execution_id"]


def test_publication_rechecks_content_when_reliable_change_stamp_is_unavailable(tmp_path, monkeypatch):
    from analysis import input_binding
    import workflow.file_identity as identity
    _patch_coordinator(monkeypatch)
    inputs = _inputs(tmp_path)
    output = tmp_path / "analysis/WT-run"
    original_stamp = identity._stamp
    source = inputs.trajectory.resolve()
    initial = original_stamp(source)
    def stamp(path):
        if Path(path).resolve() == source:
            return (*initial[:-1], None)
        return original_stamp(path)
    monkeypatch.setattr(identity, "_stamp", stamp)
    monkeypatch.setattr(input_binding, "_stamp", stamp)
    def mutate(message):
        if message == "运行所选分析…":
            inputs.trajectory.write_bytes(b"x" * initial[3])
    with pytest.raises(RuntimeError, match="INPUT_CHANGED_DURING_RUN"):
        sa.run_standalone_analysis(inputs, output, ["rmsf"], runner=_TrustRunner(),
                                   max_analysis_frames=0, progress=mutate)
    assert not (output / "manifest/artifact_manifest.json").exists()
