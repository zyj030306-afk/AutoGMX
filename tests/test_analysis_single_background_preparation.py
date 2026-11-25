"""First-run preparation stays on the owned native producer until ready."""

import threading
import json

import pytest
from PySide6.QtCore import QThread, QTimer

from analysis import resume, standalone
from app.gui import analysis_resume_worker as io
from app.gui import main_window as gui
from test_analysis_single_startup_ownership import admission_page, wait_until
from test_analysis_persistent_resume_v0627 import _ScientificProbe
from test_analysis_single_startup_ownership import assert_close_refused
from selected_residue_v0601_helpers import make_analysis_page, make_catalog
from test_selected_residue_analysis_gui_v0601 import _configure_page_residue_request


@pytest.mark.parametrize('phase', ['preview', 'decode'])
def test_preparation_keeps_gui_heartbeat(tmp_path, monkeypatch, keep_qapplication_alive, phase):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    beats, observed, launched = [], [], []
    timer = QTimer(page)
    timer.setInterval(10)
    timer.timeout.connect(lambda: beats.append(1))
    original = io.decode_verified_execution_request

    def held(*args, **kwargs):
        before = len(beats)
        release = threading.Event()
        threading.Timer(.15, release.set).start()
        thread = QThread.currentThread()
        assert release.wait(2)
        observed.append((thread, len(beats) - before))
        return {'selected_interval_frames': 100} if phase == 'preview' else original(*args, **kwargs)

    if phase == 'preview':
        monkeypatch.setattr(standalone, 'choose_analysis_sampling', held)
    else:
        monkeypatch.setattr(io, 'decode_verified_execution_request', held)
        monkeypatch.setattr(gui, 'decode_verified_execution_request', held)
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker',
                        lambda *a, **k: _ScientificProbe(lambda: launched.append(1)))
    timer.start()
    try:
        page._run()
        wait_until(app, lambda: bool(launched) and not page.has_active_work())
        assert len(observed) == 1
        assert observed[0][0] is not app.thread()
        assert observed[0][1] >= 5
    finally:
        timer.stop()
        page.deleteLater()
        app.processEvents()


def residue_page(tmp_path, monkeypatch):
    page = make_analysis_page(monkeypatch)
    topology, trajectory = _configure_page_residue_request(page, tmp_path)
    page._inputs = standalone.AnalysisInputs(topology=topology, trajectory=trajectory)
    page.output.setText(str(tmp_path / 'analysis'))
    page._analysis_env_ready = True
    monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
    page._apply_preset(None)
    page._checks['selected_residue_rmsd'].setChecked(True)
    monkeypatch.setattr(gui.QMessageBox, 'critical', lambda *a: None)
    monkeypatch.setattr(gui.QMessageBox, 'warning', lambda *a: None)
    monkeypatch.setattr('analysis.residue_selection.build_residue_catalog', lambda path: make_catalog())
    return page


@pytest.mark.parametrize('phase', ['fingerprint', 'catalog'])
def test_residue_preparation_keeps_gui_heartbeat(tmp_path, monkeypatch, keep_qapplication_alive, phase):
    app = keep_qapplication_alive
    page = residue_page(tmp_path, monkeypatch)
    beats, observed, launched = [], [], []
    timer = QTimer(page)
    timer.setInterval(10)
    timer.timeout.connect(lambda: beats.append(1))
    original = io.hash_input

    def held(*args, **kwargs):
        before = len(beats)
        release = threading.Event()
        threading.Timer(.15, release.set).start()
        thread = QThread.currentThread()
        assert release.wait(2)
        observed.append((thread, len(beats) - before))
        return original(*args, **kwargs) if phase == 'fingerprint' else make_catalog()

    if phase == 'fingerprint':
        monkeypatch.setattr(io, 'hash_input', held)
        monkeypatch.setattr(gui, '_topology_content_fingerprint',
                            lambda *a: pytest.fail('GUI hashed the topology'))
    else:
        monkeypatch.setattr('analysis.residue_selection.build_residue_catalog', held)
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker',
                        lambda *a, **k: _ScientificProbe(lambda: launched.append(k['residue_request'])))
    timer.start()
    try:
        page._run()
        wait_until(app, lambda: bool(launched) and not page.has_active_work())
        assert len(observed) == 1
        assert observed[0][0] is not app.thread() and observed[0][1] >= 5
        assert launched[0].selected_keys == ('residue:1',)
        assert launched[0].catalog == make_catalog()
    finally:
        timer.stop()
        page.deleteLater()
        app.processEvents()


def test_changed_catalog_fingerprint_refuses_before_publication(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = residue_page(tmp_path, monkeypatch)
    page._inputs.topology.write_bytes(b'changed topology')
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker', lambda *a, **k: pytest.fail('science assembled'))
    try:
        page._run()
        wait_until(app, lambda: not page.has_active_work())
        assert page._analysis_output_lease is None
        assert not (tmp_path / 'analysis' / 'request.json').exists()
        assert not (tmp_path / 'analysis' / 'state.json').exists()
    finally:
        page.deleteLater()
        app.processEvents()


@pytest.mark.parametrize('action', ['stop', 'close'])
def test_cancel_while_confirmation_waits_never_publishes(tmp_path, monkeypatch, keep_qapplication_alive, action):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    monkeypatch.setattr(standalone, 'choose_analysis_sampling', lambda *a, **k: {'selected_interval_frames': 1})
    root = tmp_path / 'analysis'
    from workflow.control import request_stop
    request_stop(root, scope='analysis', reason='old stop')
    stop_files = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}

    def answer(*args):
        task = page._single_freeze_task
        assert task.thread.isRunning() and not task.native_exit.is_set()
        if action == 'stop':
            page._stop_analysis()
        else:
            assert_close_refused(page, monkeypatch)
        return gui.QMessageBox.Yes

    monkeypatch.setattr(gui.QMessageBox, 'question', answer)
    try:
        page._run()
        wait_until(app, lambda: not page.has_active_work())
        assert page._analysis_output_lease is None
        assert not (root / 'request.json').exists() and not (root / 'state.json').exists()
        assert all(p.read_bytes() == content for p, content in stop_files.items())
    finally:
        page.deleteLater()
        app.processEvents()


def test_strict_decode_failure_preserves_frozen_evidence(tmp_path, monkeypatch, keep_qapplication_alive):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)

    def fail(*args):
        raise ValueError('strict decode sentinel')

    monkeypatch.setattr(io, 'decode_verified_execution_request', fail)
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker', lambda *a, **k: pytest.fail('science assembled'))
    try:
        page._run()
        wait_until(app, lambda: not page.has_active_work())
        assert resume.read_frozen_request(tmp_path / 'analysis')['inputs']
        assert json.loads((tmp_path / 'analysis' / 'state.json').read_text())['state'] == 'failed'
        assert page._analysis_output_lease is None
    finally:
        page.deleteLater()
        app.processEvents()


@pytest.mark.parametrize('change', ['controls', 'request', 'input'])
def test_environment_handoff_uses_exact_prepared_identity(tmp_path, monkeypatch, keep_qapplication_alive, change):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    page.start_ns.setValue(1.25)
    root = tmp_path / 'analysis'
    captured, errors = [], []
    monkeypatch.setattr(gui.QMessageBox, 'critical', lambda *a: errors.append(str(a[-1])))
    if change != 'input':
        monkeypatch.setattr(gui, 'StandaloneAnalysisWorker',
                            lambda *a, **k: _ScientificProbe(lambda: captured.append(a)))
    else:
        monkeypatch.setattr('workflow.runner.CommandRunner.run',
                            lambda *a, **k: pytest.fail('scientific command after input drift'))

    def environment(**kwargs):
        assert page._prepared_single_execution is not None
        if change == 'controls':
            page.start_ns.setValue(99)
            page.output.setText(str(tmp_path / 'different'))
        elif change == 'request':
            request = resume.read_frozen_request(root)
            request['request']['start_ns'] = 88
            request['request_digest'] = resume.canonical_request_digest(request)
            (root / 'request.json').write_text(json.dumps(request), encoding='utf-8')
        else:
            page._inputs.topology.write_bytes(b'changed after decode')
        page._analysis_env_ready = True
        monkeypatch.setattr(page, "_current_analysis_environment", lambda: True)
        page._start_frozen_single_analysis()

    admit = page._initialize_single_freeze

    def initialize(*args):
        # Model a dependency becoming stale after the request was admitted.
        page._analysis_env_ready = False
        admit(*args)

    monkeypatch.setattr(page, '_initialize_single_freeze', initialize)
    monkeypatch.setattr(page, '_start_analysis_environment_process', environment)
    monkeypatch.setattr(page, '_prepare_frozen_single_analysis', lambda *a: pytest.fail('GUI strict fallback'))
    try:
        page._run()
        wait_until(app, lambda: not page.has_active_work())
        if change == 'controls':
            assert captured[0][1] == root and captured[0][3] == 1.25
        else:
            assert not captured and errors
            if change == 'input':
                assert any('INPUT_CHANGED_DURING_RUN' in error for error in errors)
        assert page._analysis_output_lease is None
    finally:
        page.deleteLater()
        app.processEvents()


@pytest.mark.parametrize('approve', [True, False])
def test_single_frame_confirmation_is_gui_owned_before_publication(
    tmp_path, monkeypatch, keep_qapplication_alive, approve,
):
    app = keep_qapplication_alive
    page = admission_page(tmp_path, monkeypatch)
    launched, questions = [], []
    root = tmp_path / 'analysis'
    monkeypatch.setattr(standalone, 'choose_analysis_sampling',
                        lambda *a, **k: {'selected_interval_frames': 1})

    def answer(*args):
        questions.append(QThread.currentThread())
        assert page._analysis_output_lease is not None
        with pytest.raises(FileNotFoundError):
            resume.read_frozen_request(root)
        return gui.QMessageBox.Yes if approve else gui.QMessageBox.No

    monkeypatch.setattr(gui.QMessageBox, 'question', answer)
    monkeypatch.setattr(gui, 'StandaloneAnalysisWorker',
                        lambda *a, **k: _ScientificProbe(lambda: launched.append(1)))
    try:
        page._run()
        wait_until(app, lambda: not page.has_active_work())
        assert questions == [app.thread()]
        assert launched == ([1] if approve else [])
        assert page._analysis_output_lease is None
        if not approve:
            with pytest.raises(FileNotFoundError):
                resume.read_frozen_request(root)
    finally:
        page.deleteLater()
        app.processEvents()
