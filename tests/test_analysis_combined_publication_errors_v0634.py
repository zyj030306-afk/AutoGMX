"""Real combined-publication failures preserve trust or retain a reader fence."""

from copy import deepcopy
import json
from pathlib import Path
import stat

import pytest

from analysis import artifact_manifest as am, combined_publication as cp
from analysis import publication_transaction as pt
from analysis.legacy_result_adapter import load_snapshot_or_legacy
from combined_publication_helpers import publication_case
from workflow.errors import WorkflowCancelled


def _generated_files(root):
    """Inventory only the two generated trees, rejecting links before descent."""
    def visit(folder):
        am._no_links(folder)
        if not folder.exists():
            return set()
        files = set()
        for child in folder.iterdir():
            am._no_links(child)
            if stat.S_ISDIR(child.lstat().st_mode):
                files.update(visit(child))
            else:
                files.add(child)
        return files

    return {name: visit(root / name) for name in ("report", "tables")}


def _state(root):
    trees = _generated_files(root)
    controls = {root / path for path in (*pt.DEFAULT_CONTROL_PATHS, pt.MARKER_PATH)}
    paths = controls | set().union(*trees.values())
    return ({path: path.read_bytes() for path in paths if path.is_file()},
            {path for path in controls if not path.exists()}, trees)


def _assert_restored(root, baseline, before):
    content, absent, trees = before
    assert {path: path.read_bytes() for path in content} == content
    assert all(not path.exists() for path in absent)
    assert _generated_files(root) == trees
    assert not (root / pt.OWNER_PATH).exists()
    loaded = load_snapshot_or_legacy(root)
    assert loaded.status.value == "SUCCESS"
    assert loaded.snapshot == baseline.snapshot
    assert cp.capture_combined_publication(root) == baseline


def _changed(summary):
    result = deepcopy(summary)
    result["selected_residues"] = {"status": "complete", "plot_paths": [], "warnings": []}
    return result


def _render_candidate(monkeypatch, root, *, primary=None, after=None):
    real = cp.generate_scientific_report

    def render(*args, **kwargs):
        result = real(*args, **kwargs)
        # Exercise both replacement of an old report and removal of new files.
        report = root / "report/MD_analysis_report.md"
        report.write_bytes(report.read_bytes() + b"\ncandidate report\n")
        (root / "report/combined-candidate.txt").write_bytes(b"new report")
        (root / "tables").mkdir(exist_ok=True)
        (root / "tables/combined-candidate.csv").write_bytes(b"candidate,1\n")
        if after is not None:
            after()
        if primary is not None:
            raise primary
        return result

    monkeypatch.setattr(cp, "generate_scientific_report", render)


@pytest.mark.parametrize("stage", [
    "report", "summary", "cache", "manifest", "candidate", "commit", "owner_release",
])
def test_candidate_failure_restores_exact_publication(tmp_path, monkeypatch, stage):
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    before = _state(root)
    primary = OSError("injected " + stage)
    cause = RuntimeError("original cause")
    primary.__cause__ = cause
    _render_candidate(monkeypatch, root, primary=primary if stage == "report" else None)

    if stage == "summary":
        real = cp.atomic_write_json

        def write(path, value):
            assert Path(path) == root / "analysis_summary.json"
            real(path, value)
            raise primary

        monkeypatch.setattr(cp, "atomic_write_json", write)
    elif stage == "manifest":
        real = cp.publish_manifest_revision

        def revision(*args, **kwargs):
            real(*args, **kwargs)
            raise primary

        monkeypatch.setattr(cp, "publish_manifest_revision", revision)
    elif stage == "candidate":
        real = cp.verify_publication_candidate

        def verify(*args, **kwargs):
            real(*args, **kwargs)
            raise primary

        monkeypatch.setattr(cp, "verify_publication_candidate", verify)
    elif stage == "commit":
        real = pt.atomic_write_json

        def marker(path, value):
            real(path, value)
            if Path(path) == root / pt.MARKER_PATH and value["phase"] == "committed":
                raise primary

        monkeypatch.setattr(pt, "atomic_write_json", marker)
    elif stage in ("cache", "owner_release"):
        real = Path.unlink
        target = root / (".analysis_cache/analysis_manifest.json"
                         if stage == "cache" else pt.OWNER_PATH)
        calls = []

        def unlink(path, *args, **kwargs):
            if path == target and not calls:
                calls.append(path)
                raise primary
            return real(path, *args, **kwargs)

        monkeypatch.setattr(Path, "unlink", unlink)

    with pytest.raises(OSError) as caught:
        cp.publish_combined_analysis(root, _changed(summary), baseline=baseline, rebuild_report=True)
    assert caught.value is primary and caught.value.__cause__ is cause
    _assert_restored(root, baseline, before)
    if stage in ("cache", "owner_release"):
        assert calls == [target]


@pytest.mark.parametrize("failure", ["write", "replace"])
def test_summary_writer_failure_cleans_only_its_unique_temporary(tmp_path, monkeypatch, failure):
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    before = _state(root)
    unrelated = root / ".analysis_summary.json.unrelated.tmp"
    unrelated.write_bytes(b"prior unrelated evidence")
    temporaries = set(root.glob(".analysis_summary.json.*.tmp"))
    primary = OSError("injected summary " + failure)
    real_write = cp.atomic_write_json
    real_fdopen = am.os.fdopen
    real_replace = am._replace_with_retry

    class FailedWrite:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            self.stream.__enter__()
            return self

        def write(self, payload):
            raise primary

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

    def write(path, value):
        assert Path(path) == root / "analysis_summary.json"
        # os is shared: keep fdopen injection inside this one summary call.
        with monkeypatch.context() as local:
            if failure == "write":
                local.setattr(am.os, "fdopen", lambda *a, **k: FailedWrite(real_fdopen(*a, **k)))
            else:
                def replace(source, target, **kwargs):
                    if Path(target) == root / "analysis_summary.json":
                        raise primary
                    return real_replace(source, target, **kwargs)

                local.setattr(am, "_replace_with_retry", replace)
            return real_write(path, value)

    monkeypatch.setattr(cp, "atomic_write_json", write)
    with pytest.raises(OSError) as caught:
        cp.publish_combined_analysis(root, _changed(summary), baseline=baseline)
    assert caught.value is primary
    _assert_restored(root, baseline, before)
    assert not (root / "analysis_summary.json.tmp").exists()
    assert set(root.glob(".analysis_summary.json.*.tmp")) == temporaries
    assert unrelated.read_bytes() == b"prior unrelated evidence"


def test_report_rollback_denial_preserves_primary_and_pending(tmp_path, monkeypatch):
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    report = root / "report/MD_analysis_report.md"
    original = report.read_bytes()
    primary = OSError("injected report")
    _render_candidate(monkeypatch, root, primary=primary)
    real = pt.atomic_write_bytes
    attempted = []

    def restore(path, payload):
        if Path(path) == report and payload == original:
            attempted.append(path)
            raise PermissionError("rollback denied")
        return real(path, payload)

    monkeypatch.setattr(pt, "atomic_write_bytes", restore)
    with pytest.raises(OSError) as caught:
        cp.publish_combined_analysis(root, _changed(summary), baseline=baseline, rebuild_report=True)
    assert caught.value is primary
    assert attempted == [report]
    assert any("rollback" in note.lower() for note in primary.__notes__)
    assert pt.read_publication_marker(root)["phase"] == "pending"
    assert load_snapshot_or_legacy(root).status.value == "INVALID"


def test_persistent_owner_release_denial_retains_fence(tmp_path, monkeypatch):
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    before = _state(root)
    primary = PermissionError("owner release denied")
    real = Path.unlink
    attempts = []

    def unlink(path, *args, **kwargs):
        if path == root / pt.OWNER_PATH:
            attempts.append(path)
            raise primary
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(PermissionError) as caught:
        cp.publish_combined_analysis(root, _changed(summary), baseline=baseline, rebuild_report=True)
    assert caught.value is primary
    assert len(attempts) == 2  # Commit release and rollback cleanup both denied.
    assert (root / pt.OWNER_PATH).is_file()
    assert {path: path.read_bytes() for path in before[0]} == before[0]
    assert _generated_files(root) == before[2]
    assert load_snapshot_or_legacy(root).status.value == "INVALID"
    with pytest.raises(FileExistsError):
        cp.publish_combined_analysis(root, summary, baseline=baseline)


def test_foreign_owner_is_preserved_after_candidate_failure(tmp_path, monkeypatch):
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    foreign = json.dumps({"transaction_id": "e" * 64, "root": str(root),
                          "token": "d" * 64}).encode("utf-8")
    primary = OSError("injected report owner changed")
    _render_candidate(monkeypatch, root, primary=primary,
                      after=lambda: (root / pt.OWNER_PATH).write_bytes(foreign))
    with pytest.raises(OSError) as caught:
        cp.publish_combined_analysis(root, _changed(summary), baseline=baseline, rebuild_report=True)
    assert caught.value is primary
    assert (root / pt.OWNER_PATH).read_bytes() == foreign
    assert pt.read_publication_marker(root)["phase"] == "pending"
    assert any("ownership" in note.lower() for note in primary.__notes__)
    assert load_snapshot_or_legacy(root).status.value == "INVALID"
    with pytest.raises(FileExistsError):
        cp.publish_combined_analysis(root, summary, baseline=baseline)
    assert (root / pt.OWNER_PATH).read_bytes() == foreign


def test_stale_baseline_rejects_before_summary_or_renderer(tmp_path, monkeypatch):
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    cp.publish_combined_analysis(root, _changed(summary), baseline=baseline)
    current = cp.capture_combined_publication(root)
    before = _state(root)
    monkeypatch.setattr(cp, "atomic_write_json", lambda *a, **k: pytest.fail("summary written"))
    monkeypatch.setattr(cp, "generate_scientific_report", lambda *a, **k: pytest.fail("renderer called"))
    with pytest.raises(ValueError, match="baseline is stale"):
        cp.publish_combined_analysis(root, summary, baseline=baseline, rebuild_report=True)
    _assert_restored(root, current, before)


def test_second_writer_rejects_while_owner_can_verify_candidate(tmp_path, monkeypatch):
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    before = _state(root)
    with pt.PublicationTransaction(root, baseline.provenance) as transaction:
        pending = (root / pt.MARKER_PATH).read_bytes()
        owner = (root / pt.OWNER_PATH).read_bytes()
        assert load_snapshot_or_legacy(root).status.value == "INVALID"
        with pytest.raises(FileExistsError):
            cp.publish_combined_analysis(root, summary, baseline=baseline)
        assert (root / pt.MARKER_PATH).read_bytes() == pending
        assert (root / pt.OWNER_PATH).read_bytes() == owner
        am.publish_manifest_revision(
            root, baseline.provenance, baseline.manifest.artifacts,
            results=baseline.snapshot.results,
            publication_state=baseline.manifest.publication_state, transaction=transaction,
        )
        candidate, frozen = pt.verify_publication_candidate(root, transaction)
        assert candidate.publication_transaction_id == transaction.transaction_id
        assert frozen == baseline.snapshot
        assert load_snapshot_or_legacy(root).status.value == "INVALID"
        with pytest.raises(ValueError):
            pt.verify_publication_candidate(root, object())
        transaction.commit()
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
    assert load_snapshot_or_legacy(root).snapshot == baseline.snapshot
    assert (root / "analysis_summary.json").read_bytes() == before[0][root / "analysis_summary.json"]


@pytest.mark.parametrize("damage", ["summary", "snapshot", "pending"])
def test_bad_prior_publication_cannot_be_resigned_or_downgraded(tmp_path, monkeypatch, damage):
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    if damage == "summary":
        (root / "analysis_summary.json").write_bytes(b'{"tampered":true}')
    elif damage == "snapshot":
        (root / "results/analysis_results.json").unlink()
    else:
        marker = pt.read_publication_marker(root)
        marker.update(phase="pending", candidate=None)
        am.atomic_write_json(root / pt.MARKER_PATH, marker)
    before = _state(root)
    monkeypatch.setattr(cp, "atomic_write_json", lambda *a, **k: pytest.fail("summary resigned"))
    monkeypatch.setattr(cp, "generate_scientific_report", lambda *a, **k: pytest.fail("renderer called"))
    with pytest.raises(ValueError):
        cp.capture_combined_publication(root)
    with pytest.raises(ValueError):
        cp.publish_combined_analysis(root, summary, baseline=baseline, rebuild_report=True)
    assert _state(root) == before
    assert not (root / pt.OWNER_PATH).exists()
    assert load_snapshot_or_legacy(root).status.value == "INVALID"


@pytest.mark.parametrize("when", ["entry", "rendered", "returned"])
def test_cancellation_at_real_publication_boundaries(tmp_path, monkeypatch, when):
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    before = _state(root)
    stop = {"requested": when == "entry"}
    renders = []
    real = cp.generate_scientific_report

    def render(*args, **kwargs):
        result = real(*args, **kwargs)
        renders.append(result)
        if when == "rendered":
            stop["requested"] = True
        return result

    monkeypatch.setattr(cp, "generate_scientific_report", render)
    if when == "returned":
        result = cp.publish_combined_analysis(
            root, _changed(summary), baseline=baseline, rebuild_report=True,
            cancelled=lambda: stop["requested"],
        )
        committed = _state(root)
        stop["requested"] = True
        assert _state(root) == committed
        assert result["selected_residues"]["status"] == "complete"
        assert cp.capture_combined_publication(root).manifest.revision == baseline.manifest.revision + 1
        assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
        assert load_snapshot_or_legacy(root).snapshot == baseline.snapshot
    else:
        with pytest.raises(WorkflowCancelled):
            cp.publish_combined_analysis(
                root, _changed(summary), baseline=baseline, rebuild_report=True,
                cancelled=lambda: stop["requested"],
            )
        assert bool(renders) == (when == "rendered")
        _assert_restored(root, baseline, before)
