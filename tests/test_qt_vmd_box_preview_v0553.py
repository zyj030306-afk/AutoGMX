"""Qt lifecycle for one persistent VMD simulation-box preview."""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from analysis.vmd_integration import VmdInstallation
from app.gui.vmd_box_preview import (
    BoxPreviewSnapshot,
    VmdBoxPreviewController,
)
from app.gui.main_window import ProjectPage, project_output_has_blocking_content
from workflow.box_preview import BoxPreviewState
from workflow.components import AtomRecord, Component


def _wait_until(predicate, timeout_ms: int = 3000) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        QTest.qWait(10)
    return bool(predicate())


def _state(*, source: str = "planned", distance: float = 1.0) -> BoxPreviewState:
    return BoxPreviewState(
        schema_version=1,
        revision=0,
        structure_revision=0,
        source=source,
        box_type="cubic",
        origin_nm=(0.0, 0.0, 0.0),
        vectors_nm=((4.0, 0.0, 0.0), (0.0, 4.0, 0.0), (0.0, 0.0, 4.0)),
        atom_count=2,
        outside_atom_count=0,
        minimum_face_distance_nm=distance,
        volume_nm3=64.0,
    )


def _snapshot(root: Path, *, state: BoxPreviewState | None = None, pdb: str = "ATOM\nEND\n") -> BoxPreviewSnapshot:
    return BoxPreviewSnapshot(
        project_root=root,
        pdb_text=pdb,
        ligand_resnames=("LIG",),
        state=state or _state(),
        structure_fingerprint=hashlib.sha256(pdb.encode("utf-8")).hexdigest(),
    )


class FakeProcess:
    pid = 81

    def __init__(self) -> None:
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        raise AssertionError("AutoGMX must not terminate the user's VMD preview")


class ClosableFakeProcess(FakeProcess):
    def __init__(self) -> None:
        super().__init__()
        self.terminate_calls = 0

    def terminate(self):
        self.terminate_calls += 1
        self.returncode = 0


def test_rapid_changes_publish_once_and_keep_one_process(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    publishes: list[BoxPreviewSnapshot] = []
    launches: list[dict[str, object]] = []
    process = FakeProcess()

    def publish(snapshot: BoxPreviewSnapshot):
        publishes.append(snapshot)
        return {"session_dir": str(tmp_path), "script": "script"}

    def launcher(_installation, session):
        launches.append(dict(session))
        return type("Launch", (), {"process": process, "pid": process.pid, "log_path": tmp_path / "vmd.log"})()

    controller = VmdBoxPreviewController(
        lambda: _snapshot(tmp_path),
        publish=publish,
        launcher=launcher,
        debounce_ms=30,
        process_poll_ms=20,
    )
    controller.schedule_update()
    controller.schedule_update()
    controller.schedule_update()
    assert _wait_until(lambda: len(publishes) == 1)
    assert len(publishes) == 1
    assert publishes[0].state.revision == 1
    assert publishes[0].state.structure_revision == 1

    installation = VmdInstallation(tmp_path / "vmd.exe", "1.9.4", "test", True, "ok")
    controller.open_preview(installation)
    controller.open_preview(installation)
    assert len(launches) == 1
    assert controller.connected
    controller.shutdown()
    app.processEvents()


def test_exit_preserves_state_and_reconnects_once(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    processes = [FakeProcess(), FakeProcess()]
    launches: list[FakeProcess] = []
    statuses = []

    def launcher(_installation, _session):
        process = processes[len(launches)]
        launches.append(process)
        return type("Launch", (), {"process": process, "pid": process.pid, "log_path": tmp_path / "vmd.log"})()

    controller = VmdBoxPreviewController(
        lambda: _snapshot(tmp_path),
        publish=lambda snapshot: {"session_dir": str(tmp_path), "revision": snapshot.state.revision},
        launcher=launcher,
        debounce_ms=10,
        process_poll_ms=15,
    )
    controller.status_changed.connect(statuses.append)
    installation = VmdInstallation(tmp_path / "vmd.exe", "1.9.4", "test", True, "ok")
    controller.open_preview(installation)
    assert len(launches) == 1
    first_revision = controller.last_published_revision
    processes[0].returncode = 9
    assert _wait_until(lambda: bool(statuses and statuses[-1].can_reconnect))
    assert not controller.connected
    assert statuses[-1].can_reconnect
    assert "9" in statuses[-1].details
    assert controller.last_published_revision == first_revision

    controller.reconnect()
    controller.reconnect()
    assert len(launches) == 2
    assert controller.connected
    controller.shutdown()
    app.processEvents()


def test_explicit_close_button_terminates_only_controller_vmd(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    process = ClosableFakeProcess()
    statuses = []
    controller = VmdBoxPreviewController(
        lambda: _snapshot(tmp_path),
        publish=lambda snapshot: {"session_dir": str(tmp_path)},
        launcher=lambda installation, session: type(
            "Launch", (), {
                "process": process,
                "pid": process.pid,
                "log_path": tmp_path / "vmd.log",
            },
        )(),
        debounce_ms=10,
    )
    controller.status_changed.connect(statuses.append)
    installation = VmdInstallation(tmp_path / "vmd.exe", "1.9.4", "test", True, "ok")
    controller.open_preview(installation)
    assert controller.connected
    controller.close_preview()
    assert process.terminate_calls == 1
    assert not controller.connected
    assert statuses[-1].text == "VMD 预览已关闭"
    assert statuses[-1].can_open and not statuses[-1].can_reconnect
    controller.shutdown()
    app.processEvents()


def test_measured_state_wins_until_user_parameters_change(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    published: list[BoxPreviewSnapshot] = []
    controller = VmdBoxPreviewController(
        lambda: _snapshot(tmp_path, state=_state(source="planned", distance=1.2)),
        publish=lambda snapshot: published.append(snapshot) or {"session_dir": str(tmp_path)},
        launcher=lambda installation, session: None,
        debounce_ms=10,
    )
    measured_pdb = "ATOM      1  CA  ALA A   1       1.000   1.000   1.000\nEND\n"
    controller.set_measured_state(
        _state(source="actual", distance=1.1),
        pdb_text=measured_pdb,
    )
    QTest.qWait(35)
    assert published[-1].state.source == "actual"
    assert published[-1].pdb_text == measured_pdb

    controller.invalidate_measured()
    controller.schedule_update()
    QTest.qWait(35)
    assert published[-1].state.source == "planned"
    controller.shutdown()
    app.processEvents()


def test_invalid_snapshot_keeps_previous_revision(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    current = {"valid": True}
    statuses = []

    def provider():
        if not current["valid"]:
            raise ValueError("broken geometry")
        return _snapshot(tmp_path)

    controller = VmdBoxPreviewController(
        provider,
        publish=lambda snapshot: {"session_dir": str(tmp_path)},
        launcher=lambda installation, session: None,
        debounce_ms=10,
    )
    controller.status_changed.connect(statuses.append)
    controller.refresh_now()
    revision = controller.last_published_revision
    current["valid"] = False
    controller.refresh_now()
    assert controller.last_published_revision == revision
    assert statuses[-1].level == "error"
    assert "broken geometry" in statuses[-1].details
    controller.shutdown()
    app.processEvents()


def test_project_page_exposes_preview_row_and_builds_planned_snapshot(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    assert page.vmd_box_open_button.text() == "打开实时预览"
    assert page.vmd_box_reconnect_button.text() == "重新连接"
    assert page.vmd_box_close_button.text() == "关闭 VMD 预览"
    assert page.vmd_box_choose_button.text() == "选择 VMD…"
    assert not page.vmd_box_open_button.isEnabled()
    assert not page.vmd_box_close_button.isEnabled()
    assert "尚未导入结构" in page.vmd_box_status.text()

    atoms = [
        AtomRecord(0, "ATOM", 1, "CA", "", "ALA", "A", "1", -4.0, 0.0, 0.0, "C"),
        AtomRecord(1, "ATOM", 2, "CB", "", "ALA", "A", "1", 4.0, 0.0, 0.0, "C"),
    ]
    protein = Component(
        "protein", "Protein A", "protein", "A", ["ALA"], ["1"], [0, 1], 2, 1,
    )
    page._structure_atoms = atoms
    page.all_components = [protein]
    page.components = [protein]
    page.receptor_components = [protein]
    page.output.setText(str(tmp_path / "md_project"))
    page._update_box_recommendation()
    snapshot = page._box_preview_snapshot()
    assert snapshot.state.source == "planned"
    assert snapshot.state.inside
    assert snapshot.state.atom_count == 2
    assert snapshot.project_root == (tmp_path / "md_project").resolve()
    assert page.vmd_box_open_button.isEnabled()
    assert page._parameterization_base_dir() == (
        tmp_path / "md_project" / "parameterization"
    ).resolve()
    page.shutdown_network_lookup()
    page.deleteLater()
    app.processEvents()


def test_new_project_accepts_only_legacy_preview_debris(tmp_path: Path) -> None:
    project = tmp_path / "md_project"
    legacy = project / ".autogmx_preview" / "vmd_box"
    legacy.mkdir(parents=True)
    (legacy / "box_state.dat").write_text("preview\n", encoding="utf-8")
    assert not project_output_has_blocking_content(project)
    (project / "trajectory.xtc").write_text("user data\n", encoding="utf-8")
    assert project_output_has_blocking_content(project)


def test_advanced_selection_keeps_box_preview_and_expert_editor_available() -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    page.show()
    app.processEvents()
    graph_tab = page.workflow_tabs.indexOf(page.workflow_graph)
    try:
        assert page.input.isVisible() and page.temperature.isVisible()
        assert page.preflight_button.isVisible()
        assert not page.ligand_settings.isVisible()
        assert not page.vmd_box_open_button.isVisible()
        assert not page.workflow_tabs.isTabVisible(graph_tab)

        page.advanced_toggle.click()
        for _row, key, section in page._advanced_sections:
            if key in {"box", "export"}:
                section.setChecked(True)
        assert page.box_summary.isVisible() and page.vmd_box_open_button.isVisible()
        assert page.linux_export_button.isVisible()
        page.workflow_mode.setCurrentIndex(page.workflow_mode.findData("expert"))
        assert page.workflow_tabs.isTabVisible(graph_tab)
        assert page.workflow_tabs.currentWidget() is page.workflow_graph
    finally:
        page.close()


def test_project_page_applies_measured_preflight_box(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    project = tmp_path / "project"
    boxed = project / ".preflight" / "box_preview" / "fixture" / "cubic_boxed.gro"
    boxed.parent.mkdir(parents=True)
    boxed.write_text(
        "boxed\n1\n"
        "    1ALA     CA    1   1.000   1.000   1.000\n"
        "3.0 3.0 3.0\n",
        encoding="utf-8",
    )
    report = project / "reports" / "box_comparison.json"
    report.parent.mkdir(parents=True)
    import json
    report.write_text(json.dumps({
        "candidates": [{
            "type": "cubic",
            "measurement_status": "measured",
            "preview_boxed_coordinates": str(boxed),
        }],
    }), encoding="utf-8")
    page.project_root = project
    page.active_config = {"box": {"type": "cubic"}}
    captured: dict[str, object] = {}

    def capture(state, *, pdb_text):
        captured["state"] = state
        captured["pdb_text"] = pdb_text

    monkeypatch.setattr(page._box_preview_controller, "set_measured_state", capture)
    page._apply_measured_box_preview()
    assert captured["state"].source == "actual"
    assert " CA " in captured["pdb_text"]
    page.shutdown_network_lookup()
    page.deleteLater()
    app.processEvents()


def test_active_vmd_session_keeps_receiving_updates_if_output_field_changes(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    current_root = {"path": tmp_path / "first project"}
    published: list[Path] = []
    process = FakeProcess()

    def provider():
        return _snapshot(current_root["path"])

    def publish(snapshot):
        published.append(snapshot.project_root)
        return {"session_dir": str(snapshot.project_root)}

    controller = VmdBoxPreviewController(
        provider,
        publish=publish,
        launcher=lambda installation, session: type(
            "Launch", (), {"process": process, "pid": 81, "log_path": tmp_path / "vmd.log"},
        )(),
        debounce_ms=10,
    )
    installation = VmdInstallation(tmp_path / "vmd.exe", "1.9.4", "test", True, "ok")
    controller.open_preview(installation)
    current_root["path"] = tmp_path / "second project"
    changed = _state(distance=0.9)
    original_provider = controller._snapshot_provider
    controller._snapshot_provider = lambda: _snapshot(current_root["path"], state=changed)
    controller.refresh_now()
    controller._snapshot_provider = original_provider
    assert published[-1] == (tmp_path / "first project")
    controller.shutdown()
    app.processEvents()
