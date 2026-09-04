"""Offscreen GUI regressions for selected-residue focus in AutoGMX 0.5.99."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from analysis.residue_selection import ResidueCatalog, ResidueCatalogEntry
from analysis.residue_dynamics import ReferenceFrameRequest


ROOT = Path(__file__).resolve().parents[1]


def _entry(index: int, chain: str, resid: int, resname: str = "TYR") -> ResidueCatalogEntry:
    return ResidueCatalogEntry(
        key=f"residue:{index}",
        chain_label=chain,
        segid=chain,
        chain_id=chain,
        resid=resid,
        insertion_code="",
        resname=resname,
        residue_index=index,
        atom_indices=(index * 3, index * 3 + 1, index * 3 + 2),
        heavy_atom_indices=(index * 3, index * 3 + 1),
        atom_names=("N", "CA", "H"),
        atom_masses=(14.0, 12.0, 1.0),
        dihedrals=(),
    )


def _catalog(*entries: ResidueCatalogEntry) -> ResidueCatalog:
    atom_count = max(
        (atom for entry in entries for atom in entry.atom_indices),
        default=-1,
    ) + 1
    return ResidueCatalog(tuple(entries), atom_count, "segid", None)


def _small_catalog() -> ResidueCatalog:
    return _catalog(
        _entry(0, "A", 45, "TYR"),
        _entry(1, "A", 46, "ALA"),
        _entry(2, "B", 45, "GLY"),
    )


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def panel(app):
    from app.gui.residue_focus import ResidueFocusPanel

    widget = ResidueFocusPanel()
    yield widget
    widget.deleteLater()
    app.processEvents()


def test_table_and_manual_expression_form_a_deduplicated_union(panel, app) -> None:
    panel.set_catalog(_small_catalog())
    panel.set_checked_keys(("residue:0",))
    panel.manual_input.setText("A:46,A:45".replace(",A:", ","))
    app.processEvents()

    snapshot = panel.snapshot()

    assert [entry.key for entry in snapshot.entries] == ["residue:0", "residue:1"]
    assert snapshot.errors == ()
    assert snapshot.focus is not None
    assert [group.key for group in snapshot.focus.groups] == ["residue:0", "residue:1"]


def test_ambiguous_input_blocks_snapshot_without_owning_actions(panel, app) -> None:
    panel.set_catalog(_small_catalog())
    panel.manual_input.setText("45")
    app.processEvents()

    assert "必须指定链" in panel.validation_label.text()
    assert panel.snapshot().focus is None
    assert not hasattr(panel, "apply_button")
    assert not hasattr(panel, "open_button")
    assert not hasattr(panel, "analyze_button")


def test_search_hides_rows_without_losing_checked_keys(panel, app) -> None:
    panel.set_catalog(_small_catalog())
    panel.set_checked_keys(("residue:2",))
    panel.search_input.setText("ALA")
    app.processEvents()
    assert panel.residue_table.topLevelItem(2).isHidden()
    panel.search_input.clear()
    app.processEvents()

    assert not panel.residue_table.topLevelItem(2).isHidden()
    assert [entry.key for entry in panel.snapshot().entries] == ["residue:2"]


def test_snapshot_accepts_vmd_mode_and_freezes_three_reference_modes(panel, app) -> None:
    panel.set_catalog(_small_catalog())
    panel.set_checked_keys(("residue:0",))

    panel.reference_mode.setCurrentIndex(panel.reference_mode.findData("frame"))
    panel.reference_frame.setValue(7)
    frame_snapshot = panel.snapshot("selected_only")
    assert frame_snapshot.focus is not None
    assert frame_snapshot.focus.mode == "selected_only"
    assert frame_snapshot.reference == ReferenceFrameRequest("frame", 7.0)

    panel.reference_mode.setCurrentIndex(panel.reference_mode.findData("time_ns"))
    panel.reference_time.setValue(12.5)
    app.processEvents()
    assert panel.snapshot().reference == ReferenceFrameRequest("time_ns", 12.5)

    panel.reference_mode.setCurrentIndex(panel.reference_mode.findData("first"))
    app.processEvents()
    assert panel.snapshot().reference == ReferenceFrameRequest("first", None)


def test_more_than_fifty_union_entries_is_blocking(panel, app) -> None:
    entries = tuple(_entry(index, "A", index + 1) for index in range(51))
    panel.set_catalog(_catalog(*entries))
    panel.set_checked_keys(tuple(entry.key for entry in entries))
    app.processEvents()

    snapshot = panel.snapshot()
    assert len(snapshot.entries) == 51
    assert snapshot.focus is None
    assert "最多选择 50 个残基" in "\n".join(snapshot.errors)
    assert not hasattr(panel, "analyze_button")


def test_clear_and_busy_state_keep_selector_widget_free_of_actions(panel, app) -> None:
    panel.set_catalog(_small_catalog())
    panel.set_checked_keys(("residue:0",))
    assert not hasattr(panel, "applyRequested")
    assert not hasattr(panel, "openRequested")
    assert not hasattr(panel, "analyzeRequested")
    assert not hasattr(panel.snapshot(), "findChild")

    panel.set_busy(True)
    assert not panel.residue_table.isEnabled()
    panel.set_busy(False)
    assert panel.residue_table.isEnabled()

    panel.clear_catalog()
    assert panel.residue_table.topLevelItemCount() == 0
    assert panel.manual_input.text() == ""
    assert panel.snapshot().focus is None
    assert "拓扑" in panel.validation_label.text()


def test_focus_panel_is_collapsible_without_losing_selection(panel, app) -> None:
    panel.set_catalog(_small_catalog())
    panel.set_checked_keys(("residue:1",))
    panel.focus_group.setChecked(False)
    app.processEvents()
    assert not panel.focus_content.isVisible()
    panel.focus_group.setChecked(True)
    app.processEvents()
    assert [entry.key for entry in panel.snapshot().entries] == ["residue:1"]


def test_vmd_and_dynamics_workers_receive_only_frozen_data() -> None:
    source = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    begin = source.index("class VmdSessionWorker(QObject):")
    finish = source.index("class AnalysisPage(QWidget):", begin)
    worker_source = source[begin:finish]

    assert "viewer_residue_focus" in worker_source
    assert "ResidueFocusPanel" not in worker_source
    assert ".snapshot()" not in worker_source
    assert "class ResidueCatalogWorker(QObject):" in source
    assert "class ResidueDynamicsWorker(QObject):" in source


def test_raw_mode_contains_explicit_chain_safety_refusal() -> None:
    source = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    begin = source.index("    def _start_vmd_session(")
    finish = source.index("    @Slot(str, float)\n    def _on_vmd_progress", begin)
    startup = source[begin:finish]

    assert "重点氨基酸的链特异显示仅支持处理后的 VMD 会话" in startup
    assert "原始结构可能不保留与 TPR 一致的链和原子顺序" in startup
    assert "return" in startup


def test_panel_import_is_independent_from_analysis_page() -> None:
    source = (ROOT / "app" / "gui" / "residue_focus.py").read_text(encoding="utf-8")
    assert "AnalysisPage" not in source
    assert "QThread" not in source


@pytest.fixture
def analysis_page(app, monkeypatch: pytest.MonkeyPatch):
    from app.gui.main_window import AnalysisPage

    monkeypatch.setattr(AnalysisPage, "_check_analysis_environment", lambda _self: None)
    monkeypatch.setattr(AnalysisPage, "_scan_vmd", lambda _self: None)
    page = AnalysisPage()
    yield page
    page._clear_focus_ack_wait()
    page.deleteLater()
    app.processEvents()


def test_catalog_result_requires_generation_and_content_fingerprint(
    analysis_page, tmp_path: Path,
) -> None:
    from app.gui.main_window import _topology_content_fingerprint

    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"first topology")
    analysis_page._inputs = SimpleNamespace(topology=topology)
    analysis_page._residue_catalog_generation = 3
    catalog = _small_catalog()
    fingerprint = _topology_content_fingerprint(topology)

    analysis_page._on_residue_catalog_ready(2, fingerprint, catalog)
    assert analysis_page._residue_catalog is None

    topology.write_bytes(b"replacement at same path")
    analysis_page._on_residue_catalog_ready(3, fingerprint, catalog)
    assert analysis_page._residue_catalog is None
    assert "变化" in analysis_page.residue_focus_panel.catalog_status.text()

    current = _topology_content_fingerprint(topology)
    analysis_page._on_residue_catalog_ready(3, current, catalog)
    assert analysis_page._residue_catalog is catalog
    assert analysis_page._residue_catalog_fingerprint == current


def test_live_apply_waits_for_exact_token_and_revision_without_blocking(
    analysis_page,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.gui.main_window import _topology_content_fingerprint
    from analysis.vmd_residue_focus import initialize_focus_session

    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr content")
    catalog = _small_catalog()
    fingerprint = _topology_content_fingerprint(topology)
    analysis_page._inputs = SimpleNamespace(topology=topology)
    analysis_page._residue_catalog = catalog
    analysis_page._residue_catalog_fingerprint = fingerprint
    analysis_page.residue_focus_panel.set_catalog(catalog)
    analysis_page.residue_focus_panel.set_checked_keys(("residue:0",))
    snapshot = analysis_page._selected_residue_snapshot_for_vmd()
    metadata = initialize_focus_session(tmp_path, snapshot.focus)
    analysis_page._vmd_session_dir = tmp_path
    analysis_page._current_vmd_pid = 12345
    analysis_page._current_vmd_mode = "processed"
    analysis_page._current_vmd_focus_controller = True
    analysis_page._current_vmd_focus_token = str(metadata["focus_token"])
    analysis_page._current_vmd_topology_fingerprint = fingerprint
    analysis_page._current_vmd_atom_count = catalog.topology_atom_count
    monkeypatch.setattr("app.gui.main_window._process_is_alive", lambda _pid: True)

    analysis_page._apply_residue_focus_to_current_vmd(snapshot)

    assert analysis_page._focus_ack_timer.isActive()
    assert analysis_page._focus_ack_revision == 2
    assert "等待" in analysis_page.vmd_residue_status.text()
    (tmp_path / "selected_residues.ack").write_text(
        "AUTOGMX_RESIDUE_FOCUS_ACK 1\n"
        f"token {metadata['focus_token']}\n"
        "revision 2\n"
        "frame 7\n"
        "representations 2\n",
        encoding="ascii",
        newline="\n",
    )
    analysis_page._poll_focus_ack()
    assert analysis_page._focus_ack_timer.isActive()

    (tmp_path / "selected_residues.ack").write_text(
        "AUTOGMX_RESIDUE_FOCUS_ACK 1\n"
        f"token {metadata['focus_token']}\n"
        "revision 2\n"
        "frame 7\n"
        "representations 1\n",
        encoding="ascii",
        newline="\n",
    )
    analysis_page._poll_focus_ack()

    assert not analysis_page._focus_ack_timer.isActive()
    assert "第 7 帧" in analysis_page.vmd_residue_status.text()
    assert "revision 2" in analysis_page.vmd_residue_status.text()


def test_clear_forgets_live_controller_without_killing_external_vmd(
    analysis_page, monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis_page._current_vmd_pid = 999
    analysis_page._current_vmd_focus_controller = True
    analysis_page._paths = [Path("example")]
    called = []
    monkeypatch.setattr("app.gui.main_window._process_is_alive", called.append)

    analysis_page._clear_files()

    assert analysis_page._current_vmd_pid is None
    assert analysis_page._paths == []
    assert called == []


def _dynamics_worker(tmp_path: Path, *, active_signature: str | None = None):
    from app.gui.main_window import ResidueDynamicsWorker, _topology_content_fingerprint

    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    return ResidueDynamicsWorker(
        topology=topology,
        trajectory=trajectory,
        coordinates=None,
        ligand_resnames=(),
        catalog=_small_catalog(),
        selected_keys=("residue:0",),
        reference=ReferenceFrameRequest("first", None),
        topology_fingerprint=_topology_content_fingerprint(topology),
        active_vmd_pid=123 if active_signature is not None else None,
        active_vmd_mode="processed" if active_signature is not None else None,
        active_vmd_signature=active_signature,
        active_vmd_manifest=(tmp_path / "viewer_session.json") if active_signature else None,
        active_vmd_topology_fingerprint=(
            _topology_content_fingerprint(topology) if active_signature else None
        ),
        analysis_output_dir=tmp_path / "analysis",
        gmx="gmx",
        multimer_mode=False,
        detected_protein_chain_count=1,
        multimer_detection_source="test",
        analyze_interactions=False,
    )


def test_dynamics_worker_readonly_reuses_exact_active_vmd_signature(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from analysis.residue_dynamics import ResolvedReference

    worker = _dynamics_worker(tmp_path, active_signature="same-signature")
    viewer_trajectory = tmp_path / "viewer_full.xtc"
    viewer_trajectory.write_bytes(b"viewer")
    monkeypatch.setattr("app.gui.main_window._process_is_alive", lambda _pid: True)
    monkeypatch.setattr(
        "analysis.vmd_integration._session_signature",
        lambda *_args, **_kwargs: ("same-signature", {"schema_version": 1}),
    )
    monkeypatch.setattr(
        "analysis.vmd_integration._valid_cached_session",
        lambda *_args, **_kwargs: {
            "trajectory": str(viewer_trajectory),
            "continuous_dynamics": True,
        },
    )
    monkeypatch.setattr(
        "analysis.vmd_integration.prepare_vmd_session",
        lambda *_args, **_kwargs: pytest.fail("must not rewrite an active VMD session"),
    )
    resolved = ResolvedReference(0, 1, 0.0, "first", None, 0.0)
    monkeypatch.setattr(worker, "_scan_reference", lambda _path: resolved)
    monkeypatch.setattr(
        "analysis.residue_dynamics.run_residue_dynamics",
        lambda *_args, **_kwargs: {"plot_paths": [], "cache_reused": True},
    )
    completed = []
    failed = []
    worker.finished.connect(completed.append)
    worker.failed.connect(failed.append)

    worker.run()

    assert not failed
    assert completed and completed[0]["resolved_reference"] == resolved


def test_dynamics_worker_blocks_signature_mismatch_before_prepare(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    worker = _dynamics_worker(tmp_path, active_signature="old-signature")
    monkeypatch.setattr("app.gui.main_window._process_is_alive", lambda _pid: True)
    monkeypatch.setattr(
        "analysis.vmd_integration._session_signature",
        lambda *_args, **_kwargs: ("new-signature", {"schema_version": 1}),
    )
    monkeypatch.setattr(
        "analysis.vmd_integration.prepare_vmd_session",
        lambda *_args, **_kwargs: pytest.fail("signature mismatch must block first"),
    )
    failures = []
    worker.failed.connect(failures.append)

    worker.run()

    assert failures
    assert "处理签名不同" in failures[0]


def test_dynamics_worker_rejects_independent_replica_boundaries_before_prepare(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    worker = _dynamics_worker(tmp_path)
    (tmp_path / "replica_boundaries.json").write_text(
        '{"schema_version": 1, "continuous_dynamics": false}',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "analysis.vmd_integration.prepare_vmd_session",
        lambda *_args, **_kwargs: pytest.fail("replica ensemble must be rejected first"),
    )
    failures = []
    worker.failed.connect(failures.append)

    worker.run()

    assert failures
    assert "重复边界不是连续动力学" in failures[0]
