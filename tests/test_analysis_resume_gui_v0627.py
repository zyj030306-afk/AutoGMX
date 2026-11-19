"""Task 7: inspection is evidence-based, cancellable and byte-for-byte read-only."""
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys
import threading
import time

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

import analysis.resume as resume
from analysis.resume import ResumeStatus
from app.gui.analysis_resume_dialog import AnalysisResumeDialog, STATUS_LABELS
from app.gui.analysis_resume_worker import AnalysisResumeIOWorker
from workflow.runner import CommandRunner


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def frozen(tmp_path):
    root = tmp_path / "output"
    root.mkdir()
    topology, trajectory = tmp_path / "a.tpr", tmp_path / "a.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    request = {
        "schema_version": 1, "mode": "single", "created_at": "2026-09-29T00:00:00Z",
        "software": {"name": "AutoGMX", "version": "0.6.27"},
        "analysis_generation": resume.ANALYSIS_IMPLEMENTATION_GENERATION,
        "output_dir": str(root.resolve()),
        "inputs": [asdict(item) for item in resume.freeze_input_records({"topology": [topology], "trajectory": [trajectory]})],
        "request": {"inputs_snapshot": {"topology": str(topology), "trajectory": str(trajectory)},
                    "selection": ["rmsd"], "start_ns": 0.0, "end_ns": None},
    }
    request["request_digest"] = resume.canonical_request_digest(request)
    resume.write_frozen_request(root, request)
    (root / "state.json").write_text(json.dumps(resume.initial_resume_state(request)), encoding="utf-8")
    (root / "analysis.stop").write_bytes(b"keep stop")
    return root, request, topology, trajectory


def snapshot(root):
    return {str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
            for path in root.rglob("*")}


def drain(app, dialog):
    deadline = time.monotonic() + 10
    while dialog._thread is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert dialog._thread is None


def test_readonly_inspection_and_dismissal(app, tmp_path, monkeypatch):
    root, request, _, _ = frozen(tmp_path)
    before = snapshot(root)
    monkeypatch.setattr(resume, "acquire_output_lease", lambda *a, **k: pytest.fail("lease during preview"))
    monkeypatch.setattr(CommandRunner, "run", lambda *a, **k: pytest.fail("scientific command during preview"))
    dialog = AnalysisResumeDialog(root)
    dialog.start_inspection()
    drain(app, dialog)
    assert dialog.inspection.status is ResumeStatus.RESUMABLE_EXACT
    assert "single" in dialog.details.toPlainText()
    assert request["request_digest"] in dialog.details.toPlainText()
    assert "SHA-256" in dialog.details.toPlainText()
    assert dialog.inspection.pending_work
    assert dialog.confirm_button.isEnabled()
    dialog.reject()
    assert snapshot(root) == before


def test_transient_relink_and_changed_original(app, tmp_path):
    root, _, topology, _ = frozen(tmp_path)
    original = topology.read_bytes()
    topology.unlink()
    before = snapshot(root)
    assert resume.inspect_resume(root).status is ResumeStatus.INPUT_MISSING
    candidate = tmp_path / "moved.tpr"
    candidate.write_bytes(original)
    dialog = AnalysisResumeDialog(root)
    dialog.propose_relocation("topology", candidate)
    drain(app, dialog)
    assert dialog.inspection.status is ResumeStatus.RESUMABLE_RELOCATED_INPUTS
    assert snapshot(root) == before
    topology.write_bytes(b"bad")
    dialog.start_inspection()
    drain(app, dialog)
    assert dialog.inspection.status is ResumeStatus.INPUT_CHANGED
    assert not dialog.confirm_button.isEnabled()


@pytest.mark.parametrize("same_name", [False, True])
def test_wrong_content_relink_disabled(app, tmp_path, same_name):
    root, _, topology, _ = frozen(tmp_path)
    topology.unlink()
    candidate_dir = tmp_path / "elsewhere"
    candidate_dir.mkdir()
    candidate = candidate_dir / (topology.name if same_name else "different.tpr")
    candidate.write_bytes(b"BAD")
    dialog = AnalysisResumeDialog(root)
    dialog.propose_relocation("topology", candidate)
    drain(app, dialog)
    assert dialog.inspection.status is ResumeStatus.INPUT_CHANGED
    assert not dialog.confirm_button.isEnabled()
    assert "SHA-256" in dialog.status_label.text()


@pytest.mark.parametrize("fault", ["race", "corrupt", "unknown", "missing_state"])
def test_invalid_evidence_disables_confirmation(app, tmp_path, monkeypatch, fault):
    root, request, topology, _ = frozen(tmp_path)
    if fault == "race":
        def race(*args, **kwargs):
            raise resume.ResumeInputRaceError(topology)
        monkeypatch.setattr(resume, "inspect_input_records", race)
    elif fault == "corrupt":
        (root / "request.json").write_text("{bad", encoding="utf-8")
    elif fault == "unknown":
        request["schema_version"] = 7
        request["request_digest"] = resume.canonical_request_digest(request)
        (root / "request.json").write_text(json.dumps(request), encoding="utf-8")
    else:
        (root / "state.json").unlink()
    before = snapshot(root)
    dialog = AnalysisResumeDialog(root)
    dialog.start_inspection()
    drain(app, dialog)
    assert not dialog.confirm_button.isEnabled()
    assert dialog.inspection.message
    assert snapshot(root) == before


def test_saved_completed_is_not_authority(tmp_path):
    root, request, _, _ = frozen(tmp_path)
    state = resume.initial_resume_state(request)
    state["state"] = "completed"
    state["history"] += [{"state": name, "at": "now"} for name in ("preparing_environment", "running", "completed")]
    (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
    assert resume.inspect_resume(root).status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY


def test_stale_owner_does_not_prove_a_live_lock(tmp_path):
    root, _, _, _ = frozen(tmp_path)
    owner_dir = root / ".analysis_cache/resume"
    owner_dir.mkdir(parents=True)
    (owner_dir / "owner.json").write_text('{"state":"running","pid":1}', encoding="utf-8")
    before = snapshot(root)
    assert resume.inspect_resume(root).status is ResumeStatus.RESUMABLE_EXACT
    assert snapshot(root) == before


def test_verified_checkpoint_evidence_not_saved_percent(tmp_path):
    root, _, _, _ = frozen(tmp_path)
    runner = CommandRunner(root / "logs", resume=True, checkpoint_dir=root / ".analysis_cache" / "commands")
    output = root / "result.txt"
    runner.run([sys.executable, "-c", "from pathlib import Path; Path('result.txt').write_text('valid')"],
               cwd=root, expected_outputs=[output])
    before = snapshot(root)
    result = resume.inspect_resume(root)
    assert result.status is ResumeStatus.RESUMABLE_EXACT
    assert len(result.checkpoint_evidence) == 1
    assert not result.verified_checkpoint_ids  # no speculative argv-plan matching
    assert result.pending_work
    assert snapshot(root) == before
    output.write_bytes(b"BAD")
    assert resume.inspect_resume(root).status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY


def test_inspection_worker_off_gui_thread_and_cancellable(app, tmp_path, monkeypatch):
    seen = []
    entered = threading.Event()
    def inspect(*args, cancel_event, **kwargs):
        seen.append(QThread.currentThread() == app.thread())
        entered.set()
        assert cancel_event.wait(5)
        raise resume.ResumeCancelled("cancelled")
    monkeypatch.setattr("app.gui.analysis_resume_worker.inspect_resume", inspect)
    dialog = AnalysisResumeDialog(tmp_path)
    dialog.start_inspection()
    assert entered.wait(5)
    dialog.reject()
    drain(app, dialog)
    assert seen == [False]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fault", ["thread", "worker", "before_start", "no_start", "no_outcome"])
def test_preview_failure_can_close_and_retry(app, tmp_path, monkeypatch, fault):
    from app.gui import analysis_resume_dialog as gui

    root, request, topology, trajectory = frozen(tmp_path)
    before = snapshot(tmp_path)
    dialog = AnalysisResumeDialog(root)
    dialog.show()
    dialog.render_inspection(resume.inspect_resume(root))

    def fail(*args, **kwargs):
        raise RuntimeError(f"injected {fault}")

    with monkeypatch.context() as patch:
        if fault == "thread":
            patch.setattr(QThread, "__init__", fail)
        elif fault == "worker":
            patch.setattr(gui, "AnalysisResumeIOWorker", fail)
        elif fault == "no_outcome":
            patch.setattr(AnalysisResumeIOWorker, "run", lambda worker: worker.finished.emit())
        else:
            patch.setattr(QThread, "start", fail if fault == "before_start" else lambda thread: None)
        dialog.start_inspection()
        drain(app, dialog)

    assert dialog.inspection is None
    assert "检查未通过" in dialog.status_label.text()
    assert dialog.progress.maximum() > 0
    assert not dialog.confirm_button.isEnabled()
    assert dialog.details.toPlainText() == ""
    assert dialog.retry_button.isVisible() and dialog.retry_button.isEnabled()
    if fault == "no_start":
        dialog.cancel_button.click()
        assert not dialog.isVisible()
        dialog = AnalysisResumeDialog(root)
        dialog.start_inspection()
    else:
        dialog.retry_button.click()
    drain(app, dialog)
    assert dialog.inspection.request["request_digest"] == request["request_digest"]
    assert dialog.confirm_button.isEnabled()
    assert not dialog.retry_button.isVisible()
    dialog.reject()
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("start_raises,dismiss", [(False, False), (True, False), (True, True)])
def test_preview_waits_for_native_exit(app, tmp_path, monkeypatch, start_raises, dismiss):
    root, request, _, _ = frozen(tmp_path)
    before = snapshot(tmp_path)
    dialog = AnalysisResumeDialog(root)
    dialog.show()
    produced, release = threading.Event(), threading.Event()
    run, start = AnalysisResumeIOWorker.run, QThread.start

    def hold_after_result(worker):
        run(worker)
        produced.set()
        release.wait(10)
        worker.progress.emit("late preview progress", 99)

    def start_then_raise(thread):
        start(thread)
        assert produced.wait(5)
        raise RuntimeError("injected after native start")

    with monkeypatch.context() as patch:
        patch.setattr(AnalysisResumeIOWorker, "run", hold_after_result)
        if start_raises:
            patch.setattr(QThread, "start", start_then_raise)
        try:
            dialog.start_inspection()
            assert produced.wait(5)
            app.processEvents()
            thread = dialog._thread
            assert thread is not None and thread.isRunning()
            assert not thread.wait(0)
            assert dialog.inspection is None
            assert not dialog.confirm_button.isEnabled()
            assert not dialog.retry_button.isVisible()
            if dismiss:
                dialog.close()
                assert dialog.isVisible()
            dialog.start_inspection()
            assert dialog._thread is thread
        finally:
            release.set()
            drain(app, dialog)

    if start_raises:
        assert dialog.inspection is None
        if dismiss:
            assert not dialog.isVisible()
        else:
            assert "injected after native start" in dialog.status_label.text()
            assert "late preview progress" not in dialog.progress.format()
            dialog.retry_button.click()
            drain(app, dialog)
    if not dismiss:
        assert dialog.inspection.request["request_digest"] == request["request_digest"]
        assert dialog.confirm_button.isEnabled()
        dialog.close()
    assert snapshot(tmp_path) == before


def test_completed_actions_are_proposals_and_copy_needs_empty_distinct(app, tmp_path, monkeypatch):
    root, _, _, _ = frozen(tmp_path)
    result = replace(resume.inspect_resume(root), status=ResumeStatus.COMPLETED)
    dialog = AnalysisResumeDialog(root)
    dialog.render_inspection(result)
    assert not dialog.confirm_button.isEnabled()
    assert dialog.open_results_button.isEnabled()
    assert dialog.rerun_button.isEnabled()
    actions = []
    dialog.actionRequested.connect(lambda *args: actions.append(args))
    dialog.rerun_button.click()
    assert actions[0][0] == "rerun"
    before = snapshot(root)
    with pytest.raises(ValueError, match="空输出目录"):
        resume.copy_resume_request_as_new(result, root)
    target = tmp_path / "new"
    target.mkdir()
    copied = resume.copy_resume_request_as_new(result, target)
    assert copied["request_digest"] != result.request["request_digest"]
    assert resume.read_frozen_request(target) == copied
    assert snapshot(root) == before
    with pytest.raises(ValueError, match="空输出目录"):
        resume.copy_resume_request_as_new(result, target)


def test_directory_picker_contract_and_labels():
    source = (Path(__file__).parents[1] / "app/gui/main_window.py").read_text(encoding="utf-8")
    assert 'QPushButton("续分析…")' in source
    section = source.split("def _preview_existing_analysis(self)")[1].split("def _run(self)")[0]
    assert "getExistingDirectory" in section
    assert "getOpenFileName" not in section
    assert "dialog.start_inspection()" in section
    for label in ("可以安全续分析", "需要重新定位输入", "输入已改变，不能续分析",
                  "旧版本分析可迁移恢复", "旧版本信息不足，无法安全恢复", "分析已经完成"):
        assert label in STATUS_LABELS.values()


def test_page_directory_picker_does_not_change_scientific_controls(app, tmp_path, monkeypatch):
    from selected_residue_v0601_helpers import make_analysis_page
    from app.gui import main_window
    page = make_analysis_page(monkeypatch)
    original = page.run_button.text(), page.start_ns.value(), page.start_ns.isEnabled()
    picked = []
    monkeypatch.setattr(main_window.QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    monkeypatch.setattr(AnalysisResumeDialog, "start_inspection", lambda self: picked.append(self.output_dir))
    monkeypatch.setattr(AnalysisResumeDialog, "exec", lambda self: 0)
    page.resume_analysis_button.click()
    assert picked == [tmp_path]
    assert (page.run_button.text(), page.start_ns.value(), page.start_ns.isEnabled()) == original
    assert page._analysis_worker is None
    page.close()


def trusted_frozen(tmp_path, monkeypatch):
    from test_analysis_trust_standalone_v0614 import _run, _project
    from app.gui.main_window import _analysis_request_json
    _run(tmp_path, monkeypatch)
    root = tmp_path / "out"
    inputs, _, _, _ = _project(tmp_path)
    manifest = json.loads((root / ".analysis_cache/analysis_manifest.json").read_text(encoding="utf-8"))
    payload = manifest["signature_payload"]
    values = {key: payload[key] for key in (
        "start_ns", "end_ns", "max_analysis_frames", "rmsd_reference_mode", "multimer_mode",
        "generate_complex_only", "animation_max_frames", "animation_fps",
    )}
    values.update(selection=payload["selected_analyses"], report_language=payload["language"],
                  inputs_snapshot=_analysis_request_json(inputs))
    paths = {key: [getattr(inputs, key)] for key in ("topology", "trajectory", "coordinates", "energy", "index")
             if getattr(inputs, key) is not None}
    for role, items in inputs.support_files.items():
        paths[f"support:{role}"] = items
    request = {
        "schema_version": 1, "mode": "single", "created_at": "now",
        "software": {"name": "AutoGMX", "version": "0.6.27"},
        "analysis_generation": resume.ANALYSIS_IMPLEMENTATION_GENERATION,
        "output_dir": str(root.resolve()), "request": values,
        "inputs": [asdict(item) for item in resume.freeze_input_records(paths)],
    }
    request["request_digest"] = resume.canonical_request_digest(request)
    resume.write_frozen_request(root, request)
    (root / "state.json").write_text(json.dumps(resume.initial_resume_state(request)), encoding="utf-8")
    return root


def test_only_real_trusted_complete_cache_classifies_completed(tmp_path, monkeypatch):
    root = trusted_frozen(tmp_path, monkeypatch)
    before = snapshot(root)
    assert resume.inspect_resume(root).status is ResumeStatus.COMPLETED
    assert snapshot(root) == before
    (root / "results/analysis_results.json").write_text("{}", encoding="utf-8")
    assert resume.inspect_resume(root).status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY


def test_cache_readonly_mode_never_rebases_or_writes(tmp_path, monkeypatch):
    from analysis.standalone import _load_complete_analysis_cache
    cache = tmp_path / ".analysis_cache"
    cache.mkdir()
    from analysis.standalone import ANALYSIS_CACHE_SCHEMA
    payload = {"analysis_definition_digest": "d", "scientific_backend_fingerprint": {}}
    (cache / "analysis_manifest.json").write_text(json.dumps({
        "schema_version": ANALYSIS_CACHE_SCHEMA, "signature": "s", "signature_payload": payload,
    }), encoding="utf-8")
    (tmp_path / "analysis_summary.json").write_text(json.dumps({
        "cache_signature": "s", "output_root": str(tmp_path / "old"),
    }), encoding="utf-8")
    before = snapshot(tmp_path)
    monkeypatch.setattr("analysis.standalone.atomic_write_json", lambda *args: pytest.fail("cache write"))
    assert _load_complete_analysis_cache(tmp_path, "s", payload, read_only=True) is None
    assert snapshot(tmp_path) == before


def test_genuine_checkpoint_with_exact_relocated_input_remains_pending(tmp_path):
    root, request, topology, _ = frozen(tmp_path)
    output = root / "result.txt"
    runner = CommandRunner(root, resume=True, checkpoint_dir=root / ".analysis_cache/commands")
    runner.run([sys.executable, "-c", "from pathlib import Path; Path('result.txt').write_text('valid')"],
               cwd=root, required_inputs=[topology], expected_outputs=[output])
    moved = tmp_path / "relocated.tpr"
    topology.rename(moved)
    before = snapshot(root)
    key = resume.input_relocation_key(resume.InputIdentity(**request["inputs"][0]))
    result = resume.inspect_resume(root, proposed_relocations={key: moved})
    assert result.status is ResumeStatus.RESUMABLE_RELOCATED_INPUTS
    assert not result.checkpoint_evidence
    assert result.pending_work
    assert snapshot(root) == before
    output.write_bytes(b"tampered")
    assert resume.inspect_resume(root, proposed_relocations={key: moved}).status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY


def test_two_missing_support_files_have_independent_proposals(app, tmp_path):
    root, request, _, _ = frozen(tmp_path)
    support = [tmp_path / "one.itp", tmp_path / "two.itp"]
    for index, path in enumerate(support):
        path.write_bytes(f"support-{index}".encode())
    records = resume.freeze_input_records({"support:include": support})
    request["inputs"].extend(asdict(item) for item in records)
    request["request"]["inputs_snapshot"]["support_files"] = {"include": list(map(str, support))}
    request["request_digest"] = resume.canonical_request_digest(request)
    # Fixture publication: production requests remain immutable.
    (root / "request.json").write_text(json.dumps(request), encoding="utf-8")
    (root / "state.json").write_text(json.dumps(resume.initial_resume_state(request)), encoding="utf-8")
    moved = []
    for path in support:
        destination = path.with_suffix(".moved")
        path.rename(destination)
        moved.append(destination)
    before = snapshot(root)
    dialog = AnalysisResumeDialog(root)
    dialog.start_inspection()
    drain(app, dialog)
    assert dialog.input_role.count() == 2
    keys = [dialog.input_role.itemData(index) for index in range(2)]
    assert keys[0] != keys[1]
    assert str(support[0]) in dialog.input_role.itemText(0)
    dialog.propose_relocation(keys[0], moved[0])
    drain(app, dialog)
    assert dialog.inspection.status is ResumeStatus.INPUT_MISSING
    dialog.propose_relocation(keys[1], moved[1])
    drain(app, dialog)
    assert dialog.inspection.status is ResumeStatus.RESUMABLE_RELOCATED_INPUTS
    assert len(dialog.proposed_relocations) == 2
    assert snapshot(root) == before
    ambiguous = resume.inspect_resume(root, proposed_relocations={"support:include": moved[0]})
    assert ambiguous.status is ResumeStatus.INPUT_MISSING


@pytest.mark.parametrize("ancestor", [False, True])
def test_worker_and_dialog_reject_linked_output_paths(app, tmp_path, ancestor):
    root, _, _, _ = frozen(tmp_path)
    link = tmp_path / "linked"
    target = tmp_path if ancestor else root
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        # Directory junction creation needs no symlink privilege on Windows.
        if sys.platform != "win32":
            pytest.skip("directory links unavailable")
        import subprocess
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"New-Item -ItemType Junction -Path '{str(link).replace(chr(39), chr(39)*2)}' -Target '{str(target).replace(chr(39), chr(39)*2)}'"],
                       check=True, capture_output=True)
    selected = link / "output" if ancestor else link
    before = snapshot(root)
    worker = AnalysisResumeIOWorker("inspect", None, selected)
    results = []
    worker.succeeded.connect(results.append)
    worker.run()
    assert results[0].status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY
    dialog = AnalysisResumeDialog(selected)
    dialog.start_inspection()
    drain(app, dialog)
    assert dialog.inspection.status is ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY
    assert not dialog.confirm_button.isEnabled()
    assert snapshot(root) == before


@pytest.mark.parametrize("evidence", ["checkpoint", "artifact"])
def test_cancel_during_real_output_hash_joins_readonly_worker(app, tmp_path, monkeypatch, evidence):
    if evidence == "artifact":
        root = trusted_frozen(tmp_path, monkeypatch)
    else:
        root, _, _, _ = frozen(tmp_path)
        runner = CommandRunner(root, resume=True, checkpoint_dir=root / ".analysis_cache/commands")
        runner.run([sys.executable, "-c", "from pathlib import Path; Path('result.txt').write_bytes(b'a'*3000000)"],
                   cwd=root, expected_outputs=[root / "result.txt"])
    before = snapshot(root)
    hashing = threading.Event()
    real_progress = AnalysisResumeIOWorker.report_progress
    def progress(worker, message, percent):
        if message.startswith("校验输出证据：") and percent > 0:
            hashing.set()  # Existing validator has actually read file bytes.
            assert worker.cancel_event.wait(5)
        real_progress(worker, message, percent)
    monkeypatch.setattr(AnalysisResumeIOWorker, "report_progress", progress)
    monkeypatch.setattr(CommandRunner, "run", lambda *a, **k: pytest.fail("inspection ran a command"))
    dialog = AnalysisResumeDialog(root)
    dialog.start_inspection()
    assert hashing.wait(5)
    dialog.reject()
    drain(app, dialog)
    assert dialog.inspection is None
    assert dialog._cancel_event is None
    assert snapshot(root) == before
