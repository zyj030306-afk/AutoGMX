"""Real pipeline/registry/report integration; only MD commands are simulated."""

import json
import hashlib
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis import energy_landscape, pipeline, standalone
from analysis.ensemble import _write_ensemble_report
from analysis.multimer import MultimerAtomGroup, MultimerTopology
from analysis.trajectory import MULTIMER_PBC_PIPELINE
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from workflow.checkpoint import CheckpointStore
from workflow.errors import ValidationError
from workflow.resume import RecoveryReport
from workflow.simulation import production_files
from test_analysis_trust_standalone_v0614 import _synthetic_gro, _TrustRunner
from test_analysis_trust_standalone_v0614 import _bundle_bytes, _patch_coordinator
from test_ensemble_analysis_v0593 import _plan
from test_resume_recovery_v0571 import _completed_analysis_fixture
from transaction_sampling import patch_unavailable_transaction_sampling


def _resolved_test_capabilities(version="2026.2"):
    return {
        "schema_version": 3,
        "version_command_ok": True,
        "gromacs_version": version,
        "help_commands": {
            "hbond": True, "hbond-legacy": True, "gyrate": True,
            "gyrate-legacy": True, "dssp": True, "do_dssp": True,
            "covar": True, "anaeig": True,
        },
        "features": {
            "gromacs_version": version,
            "hbond_backend": "modern-selection",
            "hbond_geometry": {
                "distance_cutoff_nm": 0.35, "angle_cutoff_degrees": 30.0,
                "donor_elements": ["N", "O"], "acceptor_elements": ["N", "O"],
                "resolved": True,
            },
            "gyrate_backend": "modern",
            "dssp_command": True, "do_dssp_command": False,
            "pca_fit_flag": ["-nofit"],
            "covar_boolean_options": {
                "fit": {"toggle_supported": True, "default": True},
                "pbc": {"toggle_supported": True, "default": True},
            },
            "anaeig_boolean_options": {
                "fit": {"toggle_supported": False},
                "pbc": {"toggle_supported": True, "default": True},
            },
            "pbc_disable_flags": {"rms": "-nopbc", "covar": "-nopbc"},
        },
    }


def _setup(tmp_path, monkeypatch, replicas=1):
    patch_unavailable_transaction_sampling(monkeypatch, pipeline)
    config = {
        "simulation": {"replicas": replicas},
        "analysis": {**{key: False for key in standalone.ALL_ANALYSES},
                     "rmsd": True, "pca": True, "clustering": True,
                     "free_energy_landscape": True, "free_energy_basins": True,
                     "combine_replicates": False, "max_analysis_frames": 0,
                     # These integration tests only simulate MD commands and
                     # assert the simulated ``gmx rms`` output; first-frame RMSD
                     # is a real numpy/MDAnalysis computation covered separately
                     # by tests/test_first_frame_rmsd*.py, so pin the TPR route
                     # here instead of feeding MDAnalysis a synthetic .tpr.
                     "rmsd_reference_mode": "tpr"},
    }
    for replica in range(1, replicas + 1):
        tpr, xtc, edr = production_files(tmp_path, config, replica)
        tpr.parent.mkdir(parents=True, exist_ok=True)
        for path in (tpr, xtc, edr):
            path.write_bytes(f"synthetic-{replica}-{path.suffix}".encode())
        tpr.with_suffix(".gro").write_text(_synthetic_gro(), encoding="utf-8")
    index = tmp_path / "config" / "index.ndx"
    index.parent.mkdir()
    index.write_text("\n".join(f"[ {group} ]\n1 2 3 4 5 6" for group in
                             ("System", "Protein", "Backbone", "C-alpha", "Complex", "Solute")))

    def preprocess(_gmx, tpr, xtc, _index, output, *_args, **_kwargs):
        output.mkdir(parents=True, exist_ok=True)
        geometry = output / "geometry.xtc"
        geometry.write_bytes(xtc.read_bytes())
        fitted = output / "fit.xtc"
        fitted.write_bytes(xtc.read_bytes())
        reference = output / "reference.gro"
        reference.write_bytes(tpr.with_suffix(".gro").read_bytes())
        geometry_reference = output / "geometry_reference.gro"
        geometry_reference.write_bytes(reference.read_bytes())
        boundary = getattr(_args[1], "boundary", None)
        if boundary is not None:
            for path, parents in ((geometry, [xtc]), (fitted, [geometry]),
                                  (reference, [fitted]), (geometry_reference, [geometry])):
                boundary.register_generated(path, parents=parents, role="synthetic_preprocess")
        source_hash = hashlib.sha256(xtc.read_bytes()).hexdigest()
        geometry_hash = hashlib.sha256(geometry.read_bytes()).hexdigest()
        aligned_hash = hashlib.sha256(fitted.read_bytes()).hexdigest()
        return {
            "geometry": geometry, "centered": geometry,
            "aligned": fitted, "fitted": fitted,
            "reference": reference, "geometry_reference": geometry_reference,
            "trajectory_roles": {
                "geometry": {"role": "geometry", "path": str(geometry),
                             "sha256": geometry_hash, "source_sha256": source_hash},
                "aligned": {"role": "aligned", "path": str(fitted),
                            "sha256": aligned_hash, "source_sha256": source_hash,
                            "parent_role": "geometry", "parent_sha256": geometry_hash},
            },
        }

    monkeypatch.setattr(pipeline, "preprocess_trajectory", preprocess)
    monkeypatch.setattr(pipeline, "prepare_heavy_analysis_trajectory", lambda _g, _t, fit, *_a, **_k:
                        {"trajectory": fit, "frame_stride": 1})
    monkeypatch.setattr(
        pipeline, "probe_analysis_features",
        lambda *_a, **_k: _resolved_test_capabilities(),
    )
    def simulated_planned_sampling(*_args, **_kwargs):
        return {"frame_stride": 1, "estimated_analyzed_frames": 200,
                "selected_interval_frames": 200}

    # Explicit marker preserves this existing planned-only record if a combined
    # transaction fixture subsequently invokes standalone's _patch_coordinator.
    simulated_planned_sampling.transaction_simulated_plan = True
    monkeypatch.setattr(standalone, "choose_analysis_sampling", simulated_planned_sampling)
    monkeypatch.setattr(pipeline, "append_analysis_quality", lambda *_a, **_k: {})
    # Rendering actual report text/PDF/trace is part of this test. Individual
    # decorative plots are omitted to keep the integration fixture inexpensive.
    for name in ("plot_xvg", "plot_pca_projection", "plot_distribution"):
        monkeypatch.setattr(pipeline, name, lambda *_a, **_k: [])
    return config, CheckpointStore(tmp_path, config)


def test_single_replica_publishes_real_trusted_report_and_numerical_results(tmp_path, monkeypatch):
    config, store = _setup(tmp_path, monkeypatch)
    runner = _TrustRunner()
    result = pipeline.analyze_project(tmp_path, config, runner, "gmx", store)
    root = tmp_path / "analysis"
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS", loaded.failure
    snapshot = loaded.snapshot
    assert result["trust_snapshot"] == {key: getattr(snapshot, key) for key in
                                         ("run_id", "execution_id", "result_set_digest")}
    for filename in ("MD_analysis_report_trace.json", "report_manifest.json"):
        report = json.loads((root / "report" / filename).read_text(encoding="utf-8"))
        assert all(report[key] == value for key, value in result["trust_snapshot"].items())
    assert (root / "report" / "MD_analysis_report.pdf").read_bytes().startswith(b"%PDF")
    provenance = json.loads((root / "manifest" / "run_manifest.json").read_text())
    assert provenance["system_atom_count"] == 10
    assert provenance["source_trajectory"]["path_scope"] == "external_input"
    assert provenance["source_trajectory"]["logical_path"] == "md.xtc"
    assert snapshot.get("clustering::backbone-gromos").status.value == "SUCCESS"
    cluster_command = next(command for command in runner.calls if command[1] == "cluster")
    assert cluster_command[cluster_command.index("-method") + 1] == "gromos"
    assert (root / "clustering" / "cluster_sizes.xvg").read_text() == (
        '@    xaxis  label "Time (ps)"\n0 0.10\n10 0.20\n20 0.25\n')
    reused = pipeline.analyze_project(tmp_path, config, runner, "gmx", store)
    assert reused["trust_snapshot"] == result["trust_snapshot"]
    progress = json.loads((root / "ensemble_progress.json").read_text())
    assert progress["status"] == "complete" and progress["replicas_completed"] == 1


@pytest.mark.parametrize("validated_preprocess", [True, False])
def test_pipeline_passes_only_verified_multimer_geometry_anchor_evidence(
    tmp_path, monkeypatch, validated_preprocess,
):
    config, _store = _setup(tmp_path, monkeypatch)
    config["analysis"]["multimer_mode"] = True
    store = CheckpointStore(tmp_path, config)
    index = tmp_path / "config" / "index.ndx"
    index.write_text(
        "\n".join(
            f"[ {name} ]\n{members}"
            for name, members in (
                ("System", "1 2 3 4 5 6"), ("Protein", "1 2 3 4 5 6"),
                ("Receptor", "1 2 3 4 5 6"), ("Backbone", "1 2 3 4 5 6"),
                ("C-alpha", "1 2 3 4 5 6"), ("Complex", "1 2 3 4 5 6"),
                ("Solute", "1 2 3 4 5 6"),
                ("Multimer_Aggregate", "1 2 3 4 5 6"),
                ("Protein_Chain_1", "1 2 3"), ("Protein_Chain_2", "4 5 6"),
                ("Protein_Chain_1_Backbone", "1 2 3"),
                ("Protein_Chain_2_Backbone", "4 5 6"),
            )
        ),
        encoding="ascii",
    )
    contract = MultimerTopology(
        protein_groups=(
            MultimerAtomGroup("Protein_Chain_1", "A", (1, 2, 3), "protein"),
            MultimerAtomGroup("Protein_Chain_2", "B", (4, 5, 6), "protein"),
        ),
        protein_backbone_groups=(), ligand_groups=(), source="tpr-auto",
    )
    monkeypatch.setattr(pipeline, "inspect_tpr_multimer", lambda *_a, **_k: contract)

    def preprocess(_gmx, tpr, xtc, _index, output, *_args, **_kwargs):
        output.mkdir(parents=True, exist_ok=True)
        geometry = output / "geometry.xtc"
        geometry.write_bytes(xtc.read_bytes())
        fitted = output / "fit.xtc"
        fitted.write_bytes(xtc.read_bytes())
        clustered = output / "clustered.xtc"
        clustered.write_bytes(xtc.read_bytes())
        reference = output / "reference.gro"
        reference.write_bytes(tpr.with_suffix(".gro").read_bytes())
        geometry_reference = output / "geometry_reference.gro"
        geometry_reference.write_bytes(reference.read_bytes())
        boundary = getattr(_args[1], "boundary", None)
        if boundary is not None:
            for path, parents in ((clustered, [xtc]), (geometry, [clustered]),
                                  (fitted, [geometry]), (reference, [fitted]),
                                  (geometry_reference, [geometry])):
                boundary.register_generated(path, parents=parents, role="synthetic_preprocess")
        source_hash = hashlib.sha256(xtc.read_bytes()).hexdigest()
        geometry_hash = hashlib.sha256(geometry.read_bytes()).hexdigest()
        result = {
            "geometry": geometry, "centered": geometry,
            "aligned": fitted, "fitted": fitted,
            "reference": reference, "geometry_reference": geometry_reference,
            "trajectory_roles": {
                "geometry": {"role": "geometry", "path": str(geometry),
                             "sha256": geometry_hash, "source_sha256": source_hash},
                "aligned": {"role": "aligned", "path": str(fitted),
                            "sha256": hashlib.sha256(fitted.read_bytes()).hexdigest(),
                            "source_sha256": source_hash,
                            "parent_role": "geometry", "parent_sha256": geometry_hash},
            },
        }
        if validated_preprocess:
            result.update({
                "clustered": clustered,
                "trajectory_policy": MULTIMER_PBC_PIPELINE,
                "aggregate_group": "Multimer_Aggregate",
            })
        return result

    monkeypatch.setattr(pipeline, "preprocess_trajectory", preprocess)
    captured = {}

    def stop_at_spatial(*_args, **kwargs):
        captured["evidence"] = kwargs.get("multichain_geometry_evidence")
        raise RuntimeError("stop after spatial evidence capture")

    monkeypatch.setattr(pipeline, "prepare_v10_spatial_analysis_trajectories", stop_at_spatial)
    with pytest.raises(RuntimeError, match="spatial evidence capture"):
        pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    if validated_preprocess:
        assert captured["evidence"]["status"] == "VALID"
        assert captured["evidence"]["receptor_coherent"] is True
        assert captured["evidence"]["pbc_pipeline"] == MULTIMER_PBC_PIPELINE
    else:
        assert captured["evidence"] is None


def test_integrated_resume_rejects_tampered_geometry_trajectory(tmp_path, monkeypatch):
    config, store = _setup(tmp_path, monkeypatch)
    pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    summary_path = tmp_path / "analysis" / "analysis_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    geometry = Path(summary["trajectory_roles"]["geometry"]["path"])
    geometry.write_bytes(geometry.read_bytes() + b"tampered")
    tpr, xtc, edr = production_files(tmp_path, config, replica=1)
    loaded, reason = pipeline._validate_analysis_summary(
        summary_path, replica=1,
        analysis_inputs=[tpr, xtc, edr, tmp_path / "config" / "index.ndx"],
        multimer_mode=False,
        planned_definition_digest=summary["planned_analysis_definition_digest"],
        backend_fingerprint=summary["scientific_backend_fingerprint"],
    )
    assert loaded is None
    assert reason.startswith("SCIENTIFIC_CACHE_MISS: geometry trajectory content hash differs")


def test_backend_fingerprint_is_probed_before_resume_and_changes_force_reanalysis(
    tmp_path, monkeypatch,
):
    config, store = _setup(tmp_path, monkeypatch)
    events = []
    backend_version = ["2026.2"]
    original_load = pipeline._load_resumable_replica_summary

    def probe(*args, **kwargs):
        events.append("probe")
        return _resolved_test_capabilities(backend_version[0])

    def load(*args, **kwargs):
        events.append("resume")
        return original_load(*args, **kwargs)

    monkeypatch.setattr(pipeline, "probe_analysis_features", probe)
    monkeypatch.setattr(pipeline, "_load_resumable_replica_summary", load)
    first = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert events[:2] == ["probe", "resume"]

    root = tmp_path / "analysis"
    original_outputs = {Path(p): Path(p).read_bytes() for p in first["standard"]["produced"]}
    events.clear()
    backend_version[0] = "2026.3"
    second = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert events[:2] == ["probe", "resume"]
    assert second["trust_snapshot"]["execution_id"] != first["trust_snapshot"]["execution_id"]
    assert original_outputs and original_outputs.keys().isdisjoint(map(Path, second["standard"]["produced"]))
    assert all(p.read_bytes() == data for p, data in original_outputs.items())
    assert pipeline._replica_scalar_metrics(second, root) == pipeline._replica_scalar_metrics(first, root)
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
    reused = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert reused["trust_snapshot"] == second["trust_snapshot"]


def test_relocated_schema2_project_rejects_adoption_and_preserves_identity(
    tmp_path, monkeypatch,
):
    config, store = _setup(tmp_path, monkeypatch)
    first = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    moved = tmp_path.parent / f"{tmp_path.name}-relocated"
    shutil.copytree(tmp_path, moved)
    moved_store = CheckpointStore(moved, config)

    root = moved / "analysis"
    preserved = {path: path.read_bytes() for path in (
        *root.glob("manifest/history/**/*.json"),
        root / "analysis_plan.json", root / "results/analysis_results.json",
    )}
    with pytest.raises(ValueError, match="root mismatch"):
        pipeline.analyze_project(moved, config, _TrustRunner(), "gmx", moved_store)
    assert load_snapshot_or_legacy(root).status.value == "INVALID"
    assert all(path.read_bytes() == payload for path, payload in preserved.items())
    assert json.loads((root / "results/analysis_results.json").read_text(encoding="utf-8"))["result_set_digest"] == first["trust_snapshot"]["result_set_digest"]


def test_multi_replica_independent_snapshots_ordered_and_aggregate_legacy(tmp_path, monkeypatch):
    config, store = _setup(tmp_path, monkeypatch, replicas=2)
    result = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    stored = json.loads((tmp_path / "analysis" / "analysis_summary.json").read_text())
    references = stored["analysis_result_snapshots"]
    assert [item["replica"] for item in references] == [1, 2]
    for item in references:
        assert item["path"] == f"replica_{item['replica']:03d}/results/analysis_results.json"
        root = tmp_path / "analysis" / Path(item["path"]).parent.parent
        loaded = load_snapshot_or_legacy(root)
        assert loaded.status.value == "SUCCESS", loaded.failure
        assert all(getattr(loaded.snapshot, key) == item[key] for key in
                   ("run_id", "execution_id", "result_set_digest"))
    for key in ("run_id", "execution_id", "result_set_digest"):
        assert len({item[key] for item in references}) == 2
        assert key not in stored
    assert result["trust_status"] == "LEGACY_UNVERIFIED"
    assert stored["automatic_scientific_interpretation"] is False
    assert stored["aggregate_scalar_metrics"]["rmsd/receptor_backbone"]["mean"] == pytest.approx(0.55 / 3)
    assert "LEGACY_UNVERIFIED" in (tmp_path / "analysis" / "ensemble_summary.md").read_text()
    reused = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert reused["analysis_result_snapshots"] == references


@pytest.mark.parametrize("with_inputs", [False, True])
def test_adopted_old_checkpoint_stays_readable_unverified_and_preserved(tmp_path, with_inputs):
    project, store, path, inputs = _completed_analysis_fixture(tmp_path)
    before = path.read_bytes()
    store.complete("analysis_r001", [path], **({"inputs": inputs} if with_inputs else {}))
    loaded = pipeline._load_resumable_replica_summary(
        project, {}, store, replica=1, summary_path=path, analysis_inputs=inputs,
        recovery=RecoveryReport(project))
    assert loaded["trust_status"] == "LEGACY_UNVERIFIED"
    assert loaded["requires_reanalysis"] is True
    assert path.read_bytes() == before
    assert not (path.parent / "manifest").exists()


def test_current_failed_pca_never_consumes_stale_projection_fel_or_basins(tmp_path, monkeypatch):
    config, store = _setup(tmp_path, monkeypatch)
    root = tmp_path / "analysis"
    stale = [root / "pca" / "pc1_pc2.xvg", root / "free_energy_landscape" / "old.png"]
    for path in stale:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("0 1 2\n1 2 3\n")
    called = []
    def forbidden(*_a, **_k):
        called.append(True)
        raise AssertionError("stale PCA must not trigger derived analysis")
    monkeypatch.setattr(pipeline, "free_energy_landscape", forbidden)
    monkeypatch.setattr(energy_landscape, "analyze_energy_landscape", forbidden)
    result = pipeline.analyze_project(tmp_path, config, _TrustRunner(fail_projection=True), "gmx", store)
    assert not called
    assert all(path.read_text() == "0 1 2\n1 2 3\n" for path in stale)
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS", loaded.failure
    assert loaded.snapshot.get("pca_projection::pc1-pc2-projection").status.value == "FAILED"
    for analysis in ("free_energy_landscape", "free_energy_basins"):
        assert loaded.snapshot.get(f"{analysis}::pc1-pc2-projection").status.value == "BLOCKED"
        assert not result[analysis]
    manifest = json.loads((root / "manifest" / "artifact_manifest.json").read_text())
    assert {path.relative_to(root).as_posix() for path in stale}.isdisjoint(
        item["relative_path"] for item in manifest["artifacts"])


def test_checkpoint_marker_cannot_bypass_tampered_trusted_snapshot(tmp_path, monkeypatch):
    config, store = _setup(tmp_path, monkeypatch)
    pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    path = tmp_path / "analysis" / "results" / "analysis_results.json"
    path.write_text("{}")
    with pytest.raises(ValidationError, match="trust|snapshot"):
        pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert path.read_text() == "{}"


def test_joint_report_keeps_numbers_but_suppresses_untrusted_interpretation(tmp_path):
    report = _write_ensemble_report(
        _plan(tmp_path), {"rmsd": {"n_replicas": 3, "mean": 2.0,
                                 "sample_standard_deviation": 1.0}},
        {}, {}, {}, {}, {}, tmp_path / "ensemble.json", tmp_path / "ensemble.md")
    assert report["trust_status"] == "LEGACY_UNVERIFIED"
    assert report["automatic_scientific_interpretation"] is False
    assert report["aggregate_scalar_metrics"]["rmsd"]["mean"] == 2.0
    text = (tmp_path / "ensemble.md").read_text(encoding="utf-8")
    assert "LEGACY_UNVERIFIED" in text
    assert "Large between-replica variation" not in text


@pytest.mark.parametrize("has_old_bundle", [False, True])
@pytest.mark.parametrize("phase", ["render", "summary", "control", "publish", "mirror", "verify"])
def test_replica_publication_rollback_and_safe_retry(tmp_path, monkeypatch, phase, has_old_bundle):
    from analysis.artifact_manifest import ArtifactManifestWriter

    config, store = _setup(tmp_path, monkeypatch)
    config["analysis"].update(free_energy_landscape=False, free_energy_basins=False)
    _patch_coordinator(monkeypatch)
    monkeypatch.setattr(pipeline, "generate_scientific_report", standalone.generate_scientific_report)
    # Explicitly exercise a new execution over an old bundle; normal checkpoint
    # reuse remains covered independently above and must not short-circuit here.
    monkeypatch.setattr(pipeline, "_load_resumable_replica_summary", lambda *_a, **_k: None)
    root = tmp_path / "analysis"
    if has_old_bundle:
        pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
        for folder in ("report", "tables"):
            (root / folder / "keep.txt").write_bytes(b"old auxiliary control bytes")
    before = _bundle_bytes(root)
    marker = store.marker("analysis_r001")
    old_marker = marker.read_bytes() if marker.exists() else None
    protected = {path: path.read_bytes() for path in tmp_path.rglob("*")
                 if path.is_file() and path.suffix in {".tpr", ".xtc", ".edr", ".gro"}}
    original_report = pipeline.generate_scientific_report
    completed = []
    original_complete = store.complete

    def track_complete(step, *args, **kwargs):
        completed.append(step)
        return original_complete(step, *args, **kwargs)

    def fail():
        raise RuntimeError(f"injected {phase} failure")

    with monkeypatch.context() as fault:
        fault.setattr(store, "complete", track_complete)

        def report(*args, **kwargs):
            value = original_report(*args, **kwargs)
            for folder in ("report", "tables"):
                directory = root / folder / "new-nested"
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "new.txt").write_bytes(b"uncommitted")
                (root / folder / "keep.txt").write_bytes(b"new auxiliary control bytes")
            if phase == "render":
                fail()
            return value

        fault.setattr(pipeline, "generate_scientific_report", report)
        if phase == "control":
            original = ArtifactManifestWriter.register_file
            def register(self, *args, **kwargs):
                value = original(self, *args, **kwargs)
                if kwargs.get("analysis_id") == "publication_control":
                    fail()
                return value
            fault.setattr(ArtifactManifestWriter, "register_file", register)
        elif phase != "render":
            name = {"summary": "atomic_write_json", "publish": "publish_manifest_revision",
                    "mirror": "write_frozen_registry", "verify": "verify_publication_candidate"}[phase]
            original = getattr(pipeline, name, None)
            def after_write(*args, **kwargs):
                value = original(*args, **kwargs) if original else None
                fail()
                return value
            fault.setattr(pipeline, name, after_write, raising=False)
        with pytest.raises(RuntimeError, match=f"injected {phase}"):
            pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert "analysis_r001" not in completed
    assert _bundle_bytes(root) == before
    assert (marker.read_bytes() if marker.exists() else None) == old_marker
    assert all(path.read_bytes() == data for path, data in protected.items())
    if has_old_bundle:
        assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
    else:
        # A fully removed first candidate still retains pending evidence;
        # same-root retry cannot silently clear this failed generation.
        assert load_snapshot_or_legacy(root).status.value == "INVALID"
        with pytest.raises(ValueError, match="pending"):
            pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
        return
    result = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert result["trust_status"] == "SUCCESS"
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
    assert marker.exists()


def _interrupt_presentation_migration(monkeypatch, store, step, before, phase, run):
    """Fail after a real replacement, then leave retry to the unpatched cache gate."""
    from analysis import ensemble as en

    marker = store.marker(step)
    boundary_marker = []
    fired = []
    original_write = en.atomic_write_bytes
    original_marker = store._write_marker
    with monkeypatch.context() as fault:
        def write(path, data):
            if path in before and not boundary_marker:
                boundary_marker.append(marker.read_bytes() if marker.exists() else None)
            result = original_write(path, data)
            if path in before and path.name == phase and not fired:
                fired.append(phase)
                raise OSError("injected presentation replacement")
            return result

        def write_marker(path, data):
            result = original_marker(path, data)
            # Legacy/unmarked cache adoption may refresh the marker before
            # migration. Inject only after the actual presentation changes.
            if path == marker and boundary_marker and phase == "checkpoint" and not fired:
                fired.append(phase)
                raise OSError("injected presentation checkpoint")
            return result

        fault.setattr(en, "atomic_write_bytes", write)
        fault.setattr(store, "_write_marker", write_marker)
        with pytest.raises(OSError, match="injected presentation"):
            run()
    assert fired == [phase]
    assert all(path.read_bytes() == data for path, data in before.items())
    assert (marker.read_bytes() if marker.exists() else None) == boundary_marker[0]
    backups = {path: path.read_bytes() for path in store.root.rglob("*.bak")}
    assert backups
    assert all(data in before.values() for data in backups.values())
    return backups


@pytest.mark.parametrize("phase", [None, "ensemble_summary.json", "analysis_summary.json", "ensemble_summary.md", "checkpoint"])
@pytest.mark.parametrize("marker_kind", ["current", "legacy", "absent"])
def test_old_scalar_ensemble_cache_migrates_disk_without_recalculation(tmp_path, monkeypatch, marker_kind, phase):
    config = {"simulation": {"replicas": 2}, "analysis": {"combine_replicates": False}}
    store = CheckpointStore(tmp_path, config)
    root = tmp_path / "analysis"
    summaries = []
    for replica in (1, 2):
        path = root / f"replica_{replica:03d}" / "analysis_summary.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"replica_analyzed": replica, "standard": {"produced": []}}))
        summaries.append(path)
    scalar = {"replicas_requested": 2, "replicas_analyzed": 2,
              "replica_summaries": list(map(str, summaries)),
              "aggregate_scalar_metrics": {"rmsd": {"mean": 4.0, "sample_standard_deviation": 2.0,
                  "minimum": 2.0, "maximum": 6.0, "replicas": 2}},
              "interpretation": "OLD AUTOMATIC SCIENTIFIC CONCLUSION"}
    for name in ("analysis_summary.json", "ensemble_summary.json"):
        (root / name).write_text(json.dumps(scalar), encoding="utf-8")
    (root / "ensemble_summary.md").write_text("# Old report\nOLD AUTOMATIC SCIENTIFIC CONCLUSION", encoding="utf-8")
    before = {path: path.read_bytes() for path in root.glob("*") if path.is_file()}
    if marker_kind != "absent":
        store.complete("analysis_ensemble", [root / "ensemble_summary.json", root / "analysis_summary.json"],
                       **({"inputs": summaries} if marker_kind == "current" else {}))
    monkeypatch.setattr(pipeline, "_analyze_replica", lambda *_a, replica, **_k:
                        json.loads(summaries[replica - 1].read_text()))
    monkeypatch.setattr(pipeline, "_replica_scalar_metrics", lambda *_a, **_k:
                        pytest.fail("presentation migration must not recalculate scalars"))
    failed_backups = {}
    if phase:
        failed_backups = _interrupt_presentation_migration(
            monkeypatch, store, "analysis_ensemble", before, phase,
            lambda: pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store))
    result = pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert all(path.read_bytes() == data for path, data in failed_backups.items())
    assert store.is_complete("analysis_ensemble", [root / "ensemble_summary.json", root / "analysis_summary.json"],
                             inputs=summaries)
    for name in ("analysis_summary.json", "ensemble_summary.json"):
        stored = json.loads((root / name).read_text(encoding="utf-8"))
        assert stored["trust_status"] == "LEGACY_UNVERIFIED"
        assert stored["automatic_scientific_interpretation"] is False
        assert stored["aggregate_scalar_metrics"] == scalar["aggregate_scalar_metrics"]
        assert "OLD AUTOMATIC" not in stored["interpretation"]
    text = (root / "ensemble_summary.md").read_text(encoding="utf-8")
    assert "LEGACY_UNVERIFIED" in text and "OLD AUTOMATIC" not in text
    assert result["trust_status"] == "LEGACY_UNVERIFIED"
    backups = [path.read_bytes() for path in root.rglob("*.bak")]
    assert all(data in backups for data in before.values())
    migrated = {path: path.read_bytes() for path in before}
    pipeline.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert all(path.read_bytes() == data for path, data in migrated.items())


@pytest.mark.parametrize("phase", [None, "ensemble_analysis.json", "ensemble_analysis.md", "report_step.json", "checkpoint"])
@pytest.mark.parametrize("with_marker", [False, True])
def test_old_joint_report_cache_migrates_without_numerical_stage_reruns(tmp_path, monkeypatch, with_marker, phase):
    from analysis import ensemble as en

    # Rapid Windows progress-file replacements are unrelated to presentation
    # migration. Keep real report/cache writes and checkpoint verification.
    original_atomic_json = en._atomic_json
    monkeypatch.setattr(en, "_atomic_json", lambda path, payload:
                        path if path.name == "ensemble_progress.json"
                        else original_atomic_json(path, payload))
    config = {"simulation": {"replicas": 3}, "analysis": {"combine_replicates": True}}
    store = CheckpointStore(tmp_path, config)
    plan = _plan(tmp_path)
    for item in plan.replicas:
        for path in (item.topology, item.trajectory, item.summary):
            path.write_bytes(b"unchanged synthetic input")
    root = tmp_path / "analysis" / "ensemble"
    root.mkdir(parents=True)
    manifest, frame_map, combined = [root / name for name in
                                     ("ensemble_manifest.json", "frame_replica_map.csv", "combined.xtc")]
    for path in (manifest, frame_map, combined):
        path.write_text("synthetic cache")
    inputs = [path for item in plan.replicas for path in (item.topology, item.trajectory, item.summary)]
    scalar = {"rmsd": {"n_replicas": 3, "mean": 4.0, "sample_standard_deviation": 2.0}}
    steps = [
        ("ensemble_manifest", "manifest_step.json", {"manifest": str(manifest), "frame_map": str(frame_map)}, inputs),
        ("ensemble_raw_curves", "raw_curves_step.json", {"raw_curves": {}, "scalar_metrics": scalar}, [i.summary for i in plan.replicas]),
        ("ensemble_trajectory", "trajectory_step.json", {"trajectory": str(combined)}, [manifest, frame_map, *[i.trajectory for i in plan.replicas]]),
        ("ensemble_conformations", "conformations_step.json", {"clusters": {"k": 2}}, [manifest, combined]),
        ("ensemble_matrices", "matrices_step.json", {"warnings": []}, [manifest, *[i.summary for i in plan.replicas]]),
    ]
    for key, name, payload, required in steps:
        en._complete_step(store, key, root / name, payload, required)
    reports = tmp_path / "reports"
    report_json, report_md = reports / "ensemble_analysis.json", reports / "ensemble_analysis.md"
    old_report = en._write_ensemble_report(plan, scalar, {}, {}, {}, {}, {}, report_json, report_md)
    for key in ("trust_status", "automatic_scientific_interpretation", "report_trust_format_version"):
        old_report.pop(key, None)
    old_report["warnings"] = ["Large between-replica variation (SD/|mean| >= 0.25) was detected for: rmsd"]
    report_json.write_text(json.dumps(old_report), encoding="utf-8")
    report_md.write_text("# Legacy report\n" + old_report["warnings"][0], encoding="utf-8")
    payload = {"report_json": str(report_json), "report_markdown": str(report_md), "report": old_report}
    report_inputs = [manifest, *[root / name for name in
        ("raw_curves_step.json", "trajectory_step.json", "conformations_step.json", "matrices_step.json")]]
    cache = root / "report_step.json"
    en._complete_step(store, "ensemble_report", cache, payload, report_inputs)
    if not with_marker:
        store.marker("ensemble_report").unlink()
    before = {path: path.read_bytes() for path in (report_json, report_md, cache)}
    numeric_before = {path: path.read_bytes() for path in [*inputs, combined, manifest, frame_map,
                      *[root / name for _, name, _, _ in steps]]}
    monkeypatch.setattr(en, "build_ensemble_plan", lambda *_a, **_k: plan)
    for name in ("write_ensemble_manifest", "write_frame_map", "write_raw_rmsd_rmsf", "aggregate_replica_metrics",
                 "write_equal_weight_trajectory", "run_unified_conformational_analysis", "aggregate_replica_matrices",
                 "aggregate_endpoint_free_energy"):
        monkeypatch.setattr(en, name, lambda *_a, **_k: pytest.fail("numeric stage must remain cached"))
    failed_backups = {}
    if phase:
        failed_backups = _interrupt_presentation_migration(
            monkeypatch, store, "ensemble_report", before, phase,
            lambda: en.run_ensemble_analysis(tmp_path, config, [{}, {}, {}], _TrustRunner(), store))
        assert all(path.read_bytes() == value for path, value in numeric_before.items())
    result = en.run_ensemble_analysis(tmp_path, config, [{}, {}, {}], _TrustRunner(), store)
    assert all(path.read_bytes() == data for path, data in failed_backups.items())
    assert en._load_step_result(store, "ensemble_report", cache, report_inputs) == result["report"]
    assert result["report"]["report"]["trust_status"] == "LEGACY_UNVERIFIED"
    for value in (json.loads(report_json.read_text(encoding="utf-8")),
                  json.loads(cache.read_text(encoding="utf-8"))["report"]):
        assert value["trust_status"] == "LEGACY_UNVERIFIED"
        assert value["automatic_scientific_interpretation"] is False
        assert value["aggregate_scalar_metrics"] == scalar
        assert not any("Large between-replica variation" in item for item in value["warnings"])
    text = report_md.read_text(encoding="utf-8")
    assert "LEGACY_UNVERIFIED" in text and "Large between-replica variation" not in text
    backups = [path.read_bytes() for path in tmp_path.rglob("*.bak")]
    assert all(value in backups for value in before.values())
    assert all(path.read_bytes() == value for path, value in numeric_before.items())
    migrated = {path: path.read_bytes() for path in before}
    en.run_ensemble_analysis(tmp_path, config, [{}, {}, {}], _TrustRunner(), store)
    assert all(path.read_bytes() == value for path, value in migrated.items())
