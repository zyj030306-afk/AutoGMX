"""Live evidence may cross threads; persisted digests cannot seed the cache."""

from dataclasses import replace
from pathlib import Path
import threading

import pytest

from analysis.resume import freeze_input_records, inspect_input_records, ResumeInputRaceError
from workflow.file_identity import StrongFileIdentityRegistry, exact_sha256, strong_file_identity_scope


def test_freeze_then_new_thread_reuses_live_registry_without_rereading(tmp_path):
    source = tmp_path / "md.xtc"
    source.write_bytes(b"source" * 256)
    registry = StrongFileIdentityRegistry()
    with strong_file_identity_scope(registry):
        frozen = freeze_input_records({"trajectory": [source]})
    result = []
    def execute():
        with strong_file_identity_scope(registry):
            result.append(exact_sha256(source))
            result.extend(check.status for check in inspect_input_records(frozen))
    thread = threading.Thread(target=execute)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert result == [frozen[0].sha256, "exact"]
    assert (registry.actual_full_reads, registry.cache_hits) == (1, 2)


def test_persisted_forged_digest_is_not_a_live_registry_entry(tmp_path):
    source = tmp_path / "md.xtc"
    source.write_bytes(b"source")
    frozen = freeze_input_records({"trajectory": [source]})
    forged = (replace(frozen[0], sha256="a" * 64),)
    with strong_file_identity_scope() as registry:
        assert inspect_input_records(forged)[0].status == "changed"
        assert registry.actual_full_reads == 1
        assert exact_sha256(source) == frozen[0].sha256
        assert registry.actual_full_reads == 1


def test_changed_bytes_between_freeze_and_execute_invalidate_live_evidence(tmp_path):
    source = tmp_path / "md.xtc"
    source.write_bytes(b"original")
    registry = StrongFileIdentityRegistry()
    with strong_file_identity_scope(registry):
        frozen = freeze_input_records({"trajectory": [source]})
    source.write_bytes(b"modified")
    with strong_file_identity_scope(registry):
        assert inspect_input_records(frozen)[0].status == "changed"
        assert registry.actual_full_reads == 2


def test_source_boundary_counters_reuse_stable_hash(tmp_path):
    from analysis.input_binding import AnalysisExecutionBoundary
    source = tmp_path / "md.xtc"
    source.write_bytes(b"stable")
    with strong_file_identity_scope() as registry:
        boundary = AnalysisExecutionBoundary(tmp_path / "out", {"trajectory": source})
        assert registry.actual_full_reads == 0
        for _ in range(4):
            assert boundary.source_identity()["trajectory"]["sha256"] == exact_sha256(source)
        assert (registry.actual_full_reads, registry.cache_hits) == (1, 7)


def test_native_freeze_to_prepared_worker_uses_same_registry(tmp_path, monkeypatch):
    from app.gui.analysis_resume_worker import AnalysisResumeIOWorker
    from app.gui.main_window import StandaloneAnalysisWorker, build_single_analysis_request
    from analysis.resume import acquire_output_lease, read_frozen_request
    from selected_residue_v0601_helpers import make_analysis_page
    from test_analysis_persistent_resume_v0627 import _page
    from workflow.file_identity import current_strong_file_identity
    source_page = _page(tmp_path)
    snapshot = build_single_analysis_request(source_page)
    output = Path(snapshot["output_dir"])
    output.mkdir()
    with acquire_output_lease(output, None) as lease:
        io = AnalysisResumeIOWorker("freeze", snapshot, output, lease=lease)
        failed = []
        io.failed.connect(failed.append)
        io.run()
        assert not failed
        request = read_frozen_request(output)
        assert io.identity_registry.actual_full_reads == 2
        page = make_analysis_page(monkeypatch)
        page._begin_analysis_log_run(output)
        page._analysis_identity_registry = io.identity_registry
        seen = []
        def inspect_scope(worker):
            seen.append(current_strong_file_identity())
            assert exact_sha256(worker.inputs.trajectory) == request["inputs"][1]["sha256"]
        monkeypatch.setattr(StandaloneAnalysisWorker, "_run_with_identity", inspect_scope)
        prepared = None
        try:
            prepared = page._prepare_frozen_single_analysis(request, {})
            worker, _thread = prepared
            assert worker.identity_registry is io.identity_registry
            assert worker.frozen_input_records == request["inputs"]
            worker.started.disconnect()
            worker.run()
            assert seen == [io.identity_registry]
            assert io.identity_registry.actual_full_reads == 2
            assert io.identity_registry.cache_hits == 1
        finally:
            if prepared is not None:
                page._discard_prepared_single_analysis(prepared)
            page._analysis_eta_timer.stop()
            page.deleteLater()


def test_new_request_explicit_alias_resolves_detached_snapshot_policy(tmp_path, monkeypatch):
    # Simulated alias-resolution policy; not a claim of real Windows symlink IO.
    from app.gui.analysis_resume_worker import AnalysisResumeIOWorker
    from app.gui.main_window import build_single_analysis_request
    from analysis.resume import acquire_output_lease, read_frozen_request
    from test_analysis_persistent_resume_v0627 import _page
    snapshot = build_single_analysis_request(_page(tmp_path))
    source = Path(snapshot["input_paths"]["trajectory"][0])
    alias = tmp_path / "selected-alias.xtc"
    snapshot["input_paths"]["trajectory"] = [str(alias)]
    snapshot["request"]["inputs_snapshot"]["trajectory"] = str(alias)
    snapshot["request"]["inputs_snapshot"]["binding_paths"] = {"trajectory": str(alias)}
    original_resolve = Path.resolve
    def resolve(path, *args, **kwargs):
        return source if path == alias else original_resolve(path, *args, **kwargs)
    monkeypatch.setattr(Path, "resolve", resolve)
    output = Path(snapshot["output_dir"])
    output.mkdir()
    with acquire_output_lease(output, None) as lease:
        io = AnalysisResumeIOWorker("freeze", snapshot, output, lease=lease)
        failures = []
        io.failed.connect(failures.append)
        io.run()
        assert not failures
        request = read_frozen_request(output)
        decoded = request["request"]["inputs_snapshot"]
        assert decoded["trajectory"] == str(source)
        assert decoded["binding_paths"]["trajectory"] == str(source)
        assert snapshot["request"]["inputs_snapshot"]["trajectory"] == str(alias)
        assert all(item["resolved_path"] != str(alias) for item in request["inputs"])
