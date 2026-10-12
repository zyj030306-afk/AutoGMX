"""Coordinator publication boundary regressions for v0.6.33.

The first three tests cover the helper contract. The remaining tests invoke
run_standalone_analysis, analyze_project, and workflow.pipeline.report using
real admission/publication/registry checks and simulated scientific commands.
Native Windows tests hold read handles without FILE_SHARE_DELETE, then check
that releasing those handles cannot promote a failed execution.
"""

from pathlib import Path
import json
import os

import pytest

from analysis.legacy_result_adapter import load_snapshot_or_legacy
from analysis.pipeline import _publication_transaction
from analysis.publication_transaction import PublicationTransaction, read_publication_marker
from analysis.result_model import AnalysisStatus
from analysis import standalone as sa, pipeline as ap
from analysis import publication_transaction as pt
from analysis.legacy_result_adapter import resolve_com_source
from analysis.comparison import ComparisonDatasetResult, discover_metric_sources
from workflow import pipeline as wp
from workflow.simulation import production_files
from test_analysis_trust_standalone_v0614 import _patch_coordinator, _project, _TrustRunner, _run
from test_analysis_trust_pipeline_v0614 import _setup
from test_final_report_trust_v0614 import trusted_project


RUN_ID = "0" * 64
EXECUTION_ID = "publication-task2"


def test_standalone_pending_marker_blocks_public_loader(tmp_path):
    root = tmp_path / "analysis"
    root.mkdir()
    (root / "distance").mkdir()
    (root / "distance" / "receptor_ligand_com.xvg").write_text(
        "0 1\n1 2\n", encoding="utf-8",
    )
    transaction = PublicationTransaction(
        root, run_id=RUN_ID, execution_id=EXECUTION_ID,
    )
    transaction.__enter__()
    try:
        marker = read_publication_marker(root)
        assert marker is not None and marker["phase"] == "pending"
        loaded = load_snapshot_or_legacy(root)
        assert loaded.status is AnalysisStatus.INVALID
        assert loaded.snapshot is None
    finally:
        transaction.__exit__(RuntimeError, RuntimeError("test rollback"), None)


def test_integrated_helper_captures_external_final_report_controls(tmp_path):
    root = tmp_path / "analysis"
    root.mkdir()
    external = tmp_path / "reports" / "final_report.html"
    external.parent.mkdir()
    external.write_text("prior", encoding="utf-8")
    provenance = type("Provenance", (), {
        "run_id": RUN_ID,
        "execution_id": EXECUTION_ID,
    })()
    with pytest.raises(RuntimeError, match="callback"):
        with _publication_transaction(root, provenance, control_paths=(external,)) as transaction:
            external.write_text("candidate", encoding="utf-8")
            assert read_publication_marker(root)["phase"] == "pending"
            assert load_snapshot_or_legacy(root).status is AnalysisStatus.INVALID
            raise RuntimeError("callback failed")
    assert external.read_text(encoding="utf-8") == "prior"


def test_final_report_pending_marker_is_fail_closed_after_callback_error(tmp_path):
    root = tmp_path / "analysis"
    root.mkdir()
    external = tmp_path / "reports" / "final_report.md"
    external.parent.mkdir()
    external.write_text("prior", encoding="utf-8")
    transaction = PublicationTransaction(
        root, run_id=RUN_ID, execution_id=EXECUTION_ID,
        control_paths=(external,),
    )
    with pytest.raises(RuntimeError, match="INPUT_CHANGED_DURING_RUN"):
        with transaction:
            external.write_text("callback-mutated", encoding="utf-8")
            raise RuntimeError("INPUT_CHANGED_DURING_RUN")
    assert external.read_text(encoding="utf-8") == "prior"
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.INVALID


def _standalone(tmp_path, monkeypatch):
    _patch_coordinator(monkeypatch)
    inputs, tpr, trajectory, _ = _project(tmp_path)
    root = tmp_path / "out"
    def run(**kwargs):
        return sa.run_standalone_analysis(inputs, root, ["rmsf"],
                                         runner=_TrustRunner(), max_analysis_frames=0, **kwargs)
    return run, root, tpr, trajectory


def _pending_consumers(root):
    assert load_snapshot_or_legacy(root).status is AnalysisStatus.INVALID
    assert resolve_com_source(root).status is AnalysisStatus.INVALID
    # Full-result cache cannot turn pending controls into a hit.
    cache_path = root / ".analysis_cache/analysis_manifest.json"
    cached = json.loads(cache_path.read_text()) if cache_path.is_file() else {}
    assert sa._load_complete_analysis_cache(root, cached.get("signature", "uncommitted"),
                                           cached.get("signature_payload", {})) is None
    with pytest.raises(ValueError):
        ap._load_resumable_replica_summary(root.parent, {}, None, replica=1,
                                           summary_path=root / "analysis_summary.json",
                                           analysis_inputs=[], recovery=None)
    dataset = ComparisonDatasetResult("pending", "pending", root, "SUCCESS", root / "analysis_summary.json")
    for source in discover_metric_sources(dataset, ["rmsf", "rmsd"]).values():
        assert source.provenance["status"] == "invalid"
        assert not source.series.y
    if root.name == "analysis":
        report_config = {"project": {"output_directory": str(root.parent)}}
        resolved_root = wp.project_root(report_config)
        assert resolved_root == root.parent.resolve()
        if os.name == "nt":
            assert resolved_root.drive.casefold() == "d:"
        with pytest.raises(Exception, match="Invalid analysis trust publication"):
            wp.report(report_config)


def test_actual_complete_cache_rechecks_generation_after_verified_load(tmp_path, monkeypatch):
    summary = _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    cache = json.loads((root / ".analysis_cache/analysis_manifest.json").read_text(encoding="utf-8"))
    assert sa._load_complete_analysis_cache(root, cache["signature"], cache["signature_payload"]) is not None
    before = (root / pt.MARKER_PATH).read_bytes()
    transaction = PublicationTransaction(
        root, run_id=summary["trust_snapshot"]["run_id"], execution_id="cache-interleave",
    )
    load = sa.load_snapshot_or_legacy

    def interleaved_load(*args, **kwargs):
        loaded = load(*args, **kwargs)
        assert loaded.status is AnalysisStatus.SUCCESS
        transaction.__enter__()
        return loaded

    monkeypatch.setattr(sa, "load_snapshot_or_legacy", interleaved_load)
    try:
        assert sa._load_complete_analysis_cache(
            root, cache["signature"], cache["signature_payload"],
        ) is None
        assert read_publication_marker(root)["phase"] == "pending"
    finally:
        transaction.__exit__(RuntimeError, RuntimeError("test interleaving complete"), None)
    assert (root / pt.MARKER_PATH).read_bytes() == before
    assert load(root).status is AnalysisStatus.SUCCESS


@pytest.mark.parametrize("prior", [False, True])
def test_actual_empty_selection_preserves_preparation_and_prior_controls(tmp_path, monkeypatch, prior):
    run, root, _, _ = _standalone(tmp_path, monkeypatch)
    if prior:
        run()
    checkpoint = root / ".analysis_cache/commands/preparation.json"
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_bytes(b'{"preprocessing_checkpoint": "preserve"}')
    before = {root / relative: (root / relative).read_bytes()
              for relative in (*pt.DEFAULT_CONTROL_PATHS, pt.MARKER_PATH)
              if (root / relative).is_file()}
    inputs, *_ = _project(tmp_path)
    monkeypatch.setattr(sa, "generate_scientific_report", lambda *_a, **_k: {})
    summary = sa.run_standalone_analysis(inputs, root, [], runner=_TrustRunner(), max_analysis_frames=0)
    plan_path = Path(summary["analysis_plan"])
    assert plan_path.is_relative_to(root / "evidence")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["status"] == "preparation_only"
    assert plan["trust_status"] == summary["trust_status"] == "LEGACY_UNVERIFIED"
    assert plan["object_registry"]["receptor_group"] == "Receptor"
    assert plan["preprocessing_tasks"]
    for role in ("geometry", "aligned"):
        assert Path(plan["trajectory_roles"][role]["path"]).is_file()
    assert (root / "index.ndx").is_file()
    assert Path(summary["sampling_record"]).is_file()
    assert checkpoint.read_bytes() == b'{"preprocessing_checkpoint": "preserve"}'
    assert not summary["cache_hit"] and not summary["report"]
    assert not (root / pt.OWNER_PATH).exists()
    assert all(path.read_bytes() == payload for path, payload in before.items())
    if prior:
        assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS
    else:
        assert not (root / "analysis_plan.json").exists()
        assert not (root / ".analysis_cache/analysis_manifest.json").exists()
        _pending_consumers(root)


@pytest.mark.parametrize("prior", [False, True])
@pytest.mark.parametrize("interrupt", [False, True])
def test_actual_standalone_first_report_callback_always_exits(tmp_path, monkeypatch, prior, interrupt):
    run, root, _, trajectory = _standalone(tmp_path, monkeypatch)
    before = None
    if prior:
        run()
        before = (root / "manifest/artifact_manifest.json").read_bytes()
        trajectory.write_bytes(b"new execution")
    primary = KeyboardInterrupt("callback interrupt") if interrupt else RuntimeError("callback failure")
    def callback(message):
        if message.startswith("生成逐图"):
            _pending_consumers(root)
            raise primary
    with pytest.raises(type(primary)) as caught:
        run(progress=callback)
    assert caught.value is primary
    assert not (root / pt.OWNER_PATH).exists()
    if prior:
        assert (root / "manifest/artifact_manifest.json").read_bytes() == before
        assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS
    else:
        _pending_consumers(root)


@pytest.mark.parametrize("prior", [False, True])
@pytest.mark.parametrize("stage", ["report", "plan", "summary", "manifest", "mirror", "cache", "candidate", "commit"])
def test_actual_standalone_boundary_failure_rolls_back(tmp_path, monkeypatch, prior, stage):
    run, root, _, trajectory = _standalone(tmp_path, monkeypatch)
    before = None
    if prior:
        run()
        before = (root / "manifest/artifact_manifest.json").read_bytes()
        trajectory.write_bytes(b"new execution")
    primary = RuntimeError("injected " + stage)
    def fail(*args, **kwargs):
        _pending_consumers(root)
        raise primary
    if stage == "summary":
        original = sa.atomic_write_json
        def write(path, payload):
            if Path(path).name == "analysis_summary.json":
                fail()
            return original(path, payload)
        monkeypatch.setattr(sa, "atomic_write_json", write)
    elif stage == "commit":
        monkeypatch.setattr(pt.PublicationTransaction, "commit", fail)
    else:
        name = {"report": "generate_scientific_report", "plan": "write_analysis_plan",
                "manifest": "publish_manifest_revision", "mirror": "write_frozen_registry",
                "cache": "_write_analysis_cache", "candidate": "verify_publication_candidate"}[stage]
        monkeypatch.setattr(sa, name, fail)
    with pytest.raises(RuntimeError) as caught:
        run()
    assert caught.value is primary
    assert not (root / pt.OWNER_PATH).exists()
    if prior:
        assert (root / "manifest/artifact_manifest.json").read_bytes() == before
    else:
        _pending_consumers(root)


@pytest.mark.parametrize("marker", ["pending", "malformed"])
def test_actual_standalone_marker_only_legacy_cache_is_rejected(tmp_path, monkeypatch, marker):
    run, root, _, _ = _standalone(tmp_path, monkeypatch)
    root.mkdir()
    monkeypatch.setattr(sa, "_analysis_cache_signature", lambda *a, **k: ("matching", {}))
    (root / "analysis_summary.json").write_text(json.dumps({"cache_signature": "matching"}))
    (root / "manifest").mkdir()
    if marker == "pending":
        with pytest.raises(RuntimeError):
            with pt.PublicationTransaction(root, run_id=RUN_ID, execution_id=EXECUTION_ID):
                raise RuntimeError("failed first publication")
    else:
        (root / pt.MARKER_PATH).write_text("malformed")
    with pytest.raises(ValueError):
        run()
    _pending_consumers(root)


@pytest.mark.parametrize("mode", ["persistent", "native"])
@pytest.mark.parametrize("prior", [False, True])
def test_actual_standalone_input_change_with_locked_rollback(tmp_path, monkeypatch, mode, prior):
    if mode == "native" and os.name != "nt":
        pytest.skip("Native Windows FILE_SHARE_DELETE regression")
    run, root, _, trajectory = _standalone(tmp_path, monkeypatch)
    if prior:
        run()
        trajectory.write_bytes(b"new execution")
    handles = []
    attempted = []
    real_unlink = Path.unlink
    kernel = None
    if mode == "native":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
    def callback(message):
        if message != "完成。":
            return
        _pending_consumers(root)
        trajectory.write_bytes(b"changed during callback")
        targets = {root / "manifest/artifact_manifest.json", root / "report/MD_analysis_report.md",
                   root / ".analysis_cache/analysis_manifest.json"}
        if mode == "persistent":
            real_restore = pt.atomic_write_bytes
            def restore(path, payload):
                attempted.append(Path(path))
                if Path(path) in targets:
                    raise PermissionError("persistent rollback denial")
                return real_restore(path, payload)
            monkeypatch.setattr(pt, "atomic_write_bytes", restore)
            def unlink(path, *args, **kwargs):
                attempted.append(path)
                if path in targets:
                    raise PermissionError("persistent rollback denial")
                return real_unlink(path, *args, **kwargs)
            monkeypatch.setattr(Path, "unlink", unlink)
        else:
            import ctypes
            from ctypes import wintypes
            for path in targets:
                handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0, None)
                if handle == wintypes.HANDLE(-1).value:
                    raise ctypes.WinError(ctypes.get_last_error())
                handles.append(handle)
    try:
        with pytest.raises(Exception, match="INPUT_CHANGED_DURING_RUN") as caught:
            run(progress=callback)
        assert not isinstance(caught.value, PermissionError)
        assert any("rollback" in n.lower() for n in getattr(caught.value, "__notes__", ()))
    finally:
        for handle in handles:
            assert kernel.CloseHandle(handle)
    _pending_consumers(root)
    assert (root / "manifest/history").is_dir()
    assert not (root / pt.OWNER_PATH).exists()
    if mode == "persistent":
        assert root / "analysis_summary.json" in attempted
        assert root / "analysis_plan.json" in attempted


@pytest.mark.parametrize("prior", [False, True])
def test_actual_integrated_last_source_check_precedes_commit(tmp_path, monkeypatch, prior):
    config, store = _setup(tmp_path, monkeypatch)
    root = tmp_path / "analysis"
    if prior:
        ap.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    manifest_before = (root / "manifest/artifact_manifest.json").read_bytes() if prior else None
    marker_before = read_publication_marker(root) if prior else None
    tpr, _, _ = production_files(tmp_path, config, 1)
    if prior:
        tpr.write_bytes(b"force new execution")
    progress_path = root / "ensemble_progress.json"
    original = ap.verify_publication_candidate
    def candidate(*args, **kwargs):
        value = original(*args, **kwargs)
        _pending_consumers(root)
        tpr.write_bytes(b"changed after candidate verification")
        return value
    monkeypatch.setattr(ap, "verify_publication_candidate", candidate)
    with pytest.raises(Exception, match="INPUT_CHANGED_DURING_RUN"):
        ap.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    assert not (root / pt.OWNER_PATH).exists()
    if prior:
        assert (root / "manifest/artifact_manifest.json").read_bytes() == manifest_before
        assert read_publication_marker(root) == marker_before
        assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS
    else:
        assert read_publication_marker(root)["phase"] == "pending"
        assert load_snapshot_or_legacy(root).status is AnalysisStatus.INVALID
    assert progress_path.is_file()
    assert json.loads(progress_path.read_text(encoding="utf-8"))["status"] != "complete"


@pytest.mark.parametrize("failure", ["entry", "owner", "render", "candidate", "checkpoint", "commit"])
@pytest.mark.parametrize("prior", [False, True])
def test_actual_final_report_failure_has_one_owned_cleanup(tmp_path, monkeypatch, failure, prior):
    root, snapshot, config = trusted_project(tmp_path, monkeypatch)
    if prior:
        wp.report(config)
        (tmp_path / "config/environment.yaml").write_text("python: changed host\n")
    manifest_before = (root / "manifest/artifact_manifest.json").read_bytes()
    external = tmp_path / "reports/final_report.md"
    before = external.read_bytes() if external.exists() else None
    workflow_state = tmp_path / "workflow_state.json"
    workflow_before = workflow_state.read_bytes() if workflow_state.exists() else None
    primary = RuntimeError("report " + failure)
    if failure == "entry":
        (root / pt.OWNER_PATH).write_text(json.dumps({"transaction_id": "f" * 64,
            "root": str(root.resolve()), "token": "another owner"}))
    elif failure in ("owner", "render"):
        original = wp.generate_report
        def render(*args, **kwargs):
            value = original(*args, **kwargs)
            _pending_consumers(root)
            if failure == "owner":
                (root / pt.OWNER_PATH).write_text("another owner")
                external.write_text("other writer control")
                workflow_state.write_text("other workflow control")
            raise primary
        monkeypatch.setattr(wp, "generate_report", render)
    elif failure in ("commit", "checkpoint"):
        def fail(*args, **kwargs):
            raise primary
        if failure == "commit":
            monkeypatch.setattr(pt.PublicationTransaction, "commit", fail)
        else:
            monkeypatch.setattr(wp.CheckpointStore, "complete", fail)
    else:
        def fail(*args, **kwargs):
            raise primary
        monkeypatch.setattr(pt, "verify_publication_candidate", fail)
    with pytest.raises(Exception) as caught:
        wp.report(config)
    if failure != "entry":
        assert caught.value.__cause__ is primary
    if failure == "owner":
        assert external.read_text() == "other writer control"
        assert workflow_state.read_text() == "other workflow control"
        _pending_consumers(root)
    else:
        assert (external.read_bytes() if external.exists() else None) == before
        assert (workflow_state.read_bytes() if workflow_state.exists() else None) == workflow_before
        assert (root / "manifest/artifact_manifest.json").read_bytes() == manifest_before
    assert snapshot.result_set_digest == json.loads(manifest_before)["result_set_digest"]


@pytest.mark.parametrize("prior", [False, True])
@pytest.mark.parametrize("failure", ["entry", "owner", "source_after_candidate"])
def test_actual_standalone_ownership_and_final_source_boundary(tmp_path, monkeypatch, prior, failure):
    run, root, _, trajectory = _standalone(tmp_path, monkeypatch)
    if prior:
        run()
        trajectory.write_bytes(b"new execution")
    else:
        (root / "manifest").mkdir(parents=True)
    report_path = root / "report/MD_analysis_report.md"
    manifest_before = (root / "manifest/artifact_manifest.json").read_bytes() if prior else None
    before = report_path.read_bytes() if report_path.exists() else None
    if failure == "entry":
        other_owner = json.dumps({"transaction_id": "f" * 64,
                                  "root": str(root.resolve()), "token": "another owner"})
        (root / pt.OWNER_PATH).write_text(other_owner)
        with pytest.raises((FileExistsError, ValueError), match="owner|fence|active"):
            run()
        assert (report_path.read_bytes() if report_path.exists() else None) == before
        assert (root / pt.OWNER_PATH).read_text() == other_owner
    elif failure == "owner":
        primary = RuntimeError("owner callback")
        def callback(message):
            if message.startswith("生成逐图"):
                (root / pt.OWNER_PATH).write_text("another owner")
                report_path.parent.mkdir(exist_ok=True)
                report_path.write_text("other writer control")
                raise primary
        with pytest.raises(RuntimeError) as caught:
            run(progress=callback)
        assert caught.value is primary
        assert report_path.read_text() == "other writer control"
        assert (root / pt.OWNER_PATH).read_text() == "another owner"
        _pending_consumers(root)
    else:
        original = sa.verify_publication_candidate
        def candidate(*a, **k):
            result = original(*a, **k)
            trajectory.write_bytes(b"mutated after candidate check")
            return result
        monkeypatch.setattr(sa, "verify_publication_candidate", candidate)
        with pytest.raises(Exception, match="INPUT_CHANGED_DURING_RUN"):
            run()
        assert not (root / pt.OWNER_PATH).exists()
        if not prior:
            _pending_consumers(root)
        else:
            assert (root / "manifest/artifact_manifest.json").read_bytes() == manifest_before
            assert load_snapshot_or_legacy(root).status is AnalysisStatus.SUCCESS


@pytest.mark.parametrize("prior", [False, True])
@pytest.mark.parametrize("stage", ["report", "plan", "summary", "manifest", "mirror", "candidate", "checkpoint", "progress", "commit"])
def test_actual_integrated_control_boundaries(tmp_path, monkeypatch, prior, stage):
    config, store = _setup(tmp_path, monkeypatch)
    config["analysis"].update({key: False for key in sa.ALL_ANALYSES})
    config["analysis"]["rmsf"] = True
    _patch_coordinator(monkeypatch)
    monkeypatch.setattr(ap, "generate_scientific_report", sa.generate_scientific_report)
    root = tmp_path / "analysis"
    run = lambda: ap.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    before = None
    if prior:
        run()
        before = (root / "manifest/artifact_manifest.json").read_bytes()
        production_files(tmp_path, config, 1)[0].write_bytes(b"new execution")
    progress_path = root / "ensemble_progress.json"
    primary = RuntimeError("integrated " + stage)
    def fail(*a, **k):
        _pending_consumers(root)
        raise primary
    if stage == "checkpoint":
        monkeypatch.setattr(store, "complete", fail)
    elif stage == "progress":
        original = ap._replace_with_retry
        def replace(source, target, *a, **k):
            if Path(target).name == "ensemble_progress.json":
                if json.loads(Path(source).read_text())["status"] == "complete":
                    fail()
            return original(source, target, *a, **k)
        monkeypatch.setattr(ap, "_replace_with_retry", replace)
    elif stage == "summary":
        original = ap.atomic_write_json
        def write(path, payload):
            if Path(path).name == "analysis_summary.json":
                fail()
            return original(path, payload)
        monkeypatch.setattr(ap, "atomic_write_json", write)
    elif stage == "commit":
        monkeypatch.setattr(pt.PublicationTransaction, "commit", fail)
    else:
        monkeypatch.setattr(ap, {"report": "generate_scientific_report", "plan": "write_analysis_plan",
                                "manifest": "publish_manifest_revision", "mirror": "write_frozen_registry",
                                "candidate": "verify_publication_candidate"}[stage], fail)
    with pytest.raises(RuntimeError) as caught:
        run()
    assert caught.value is primary
    assert not (root / pt.OWNER_PATH).exists()
    if prior:
        assert (root / "manifest/artifact_manifest.json").read_bytes() == before
    else:
        _pending_consumers(root)
    assert progress_path.is_file()
    assert json.loads(progress_path.read_text(encoding="utf-8"))["status"] != "complete"


@pytest.mark.parametrize("coordinator", ["standalone", "integrated", "report"])
def test_actual_candidate_is_private_and_numerical_snapshot_is_stable(tmp_path, monkeypatch, coordinator):
    observations = []
    def observe(root, transaction, *a, **k):
        candidate, snapshot = original(root, transaction, *a, **k)
        _pending_consumers(root)
        observations.append((candidate.result_set_digest, snapshot))
        return candidate, snapshot
    if coordinator == "standalone":
        run, root, _, _ = _standalone(tmp_path, monkeypatch)
        original = sa.verify_publication_candidate
        monkeypatch.setattr(sa, "verify_publication_candidate", observe)
    elif coordinator == "integrated":
        config, store = _setup(tmp_path, monkeypatch)
        config["analysis"].update({key: False for key in sa.ALL_ANALYSES})
        config["analysis"]["rmsf"] = True
        _patch_coordinator(monkeypatch)
        monkeypatch.setattr(ap, "generate_scientific_report", sa.generate_scientific_report)
        root = tmp_path / "analysis"
        original = ap.verify_publication_candidate
        monkeypatch.setattr(ap, "verify_publication_candidate", observe)
        run = lambda: ap.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
    else:
        root, before, config = trusted_project(tmp_path, monkeypatch)
        original = pt.verify_publication_candidate
        monkeypatch.setattr(pt, "verify_publication_candidate", observe)
        run = lambda: wp.report(config)
    run()
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status is AnalysisStatus.SUCCESS
    assert observations and all(snapshot == loaded.snapshot and digest == loaded.snapshot.result_set_digest
                                for digest, snapshot in observations)
    if coordinator == "report":
        assert loaded.snapshot == before


def _deny_rollback(paths, mode, monkeypatch):
    """Return a release callback for actual Windows shares or persistent denial."""
    if mode == "persistent":
        write = pt.atomic_write_bytes
        unlink = Path.unlink
        def deny_write(path, payload):
            if Path(path) in paths:
                raise PermissionError("persistent restore denial")
            return write(path, payload)
        def deny_unlink(path, *a, **k):
            if path in paths:
                raise PermissionError("persistent unlink denial")
            return unlink(path, *a, **k)
        monkeypatch.setattr(pt, "atomic_write_bytes", deny_write)
        monkeypatch.setattr(Path, "unlink", deny_unlink)
        return lambda: None
    if os.name != "nt":
        pytest.skip("Native Windows sharing semantics")
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handles = []
    for path in paths:
        handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            for opened in handles:
                kernel.CloseHandle(opened)
            raise ctypes.WinError(ctypes.get_last_error())
        handles.append(handle)
    def release():
        for handle in handles:
            assert kernel.CloseHandle(handle)
    return release


@pytest.mark.parametrize("mode", ["persistent", "native"])
@pytest.mark.parametrize("prior", [False, True])
@pytest.mark.parametrize("coordinator", ["integrated", "report"])
def test_actual_other_coordinators_locked_rollback(tmp_path, monkeypatch, mode, prior, coordinator):
    releases = []
    if coordinator == "report":
        root, _, config = trusted_project(tmp_path, monkeypatch)
        if prior:
            wp.report(config)
            (tmp_path / "config/environment.yaml").write_text("python: changed host\n")
        original = wp.generate_report
        primary = RuntimeError("INPUT_CHANGED_DURING_RUN: report callback")
        def render(*a, **k):
            result = original(*a, **k)
            _pending_consumers(root)
            destination = tmp_path / "reports/final_report.md"
            destination.write_bytes(destination.read_bytes() + b"changed")
            releases.append(_deny_rollback({destination}, mode, monkeypatch))
            raise primary
        monkeypatch.setattr(wp, "generate_report", render)
        run = lambda: wp.report(config)
    else:
        config, store = _setup(tmp_path, monkeypatch)
        config["analysis"].update({key: False for key in sa.ALL_ANALYSES})
        config["analysis"]["rmsf"] = True
        _patch_coordinator(monkeypatch)
        monkeypatch.setattr(ap, "generate_scientific_report", sa.generate_scientific_report)
        root = tmp_path / "analysis"
        run = lambda: ap.analyze_project(tmp_path, config, _TrustRunner(), "gmx", store)
        if prior:
            run()
            production_files(tmp_path, config, 1)[0].write_bytes(b"new execution")
        original = ap.verify_publication_candidate
        def verify(*a, **k):
            result = original(*a, **k)
            _pending_consumers(root)
            releases.append(_deny_rollback({root / "manifest/artifact_manifest.json"}, mode, monkeypatch))
            production_files(tmp_path, config, 1)[0].write_bytes(b"mutated final source")
            return result
        monkeypatch.setattr(ap, "verify_publication_candidate", verify)
    try:
        with pytest.raises(Exception, match="INPUT_CHANGED_DURING_RUN") as caught:
            run()
        if coordinator == "report":
            assert caught.value.__cause__ is primary
        assert not isinstance(caught.value, PermissionError)
    finally:
        for release in releases:
            release()
    _pending_consumers(root)
    assert not (root / pt.OWNER_PATH).exists()
