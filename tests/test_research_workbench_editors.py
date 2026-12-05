"""Verify catalog bindings, CV editing and typed drag-to-connect behavior."""

from pathlib import Path

import pytest

from test_research_plumed_paths import _make_structure
from workflow.errors import ValidationError
from workflow.research_catalog import scan_conformations
from workflow.research_methods import DataType
from workflow.research_tasks import compile_plan, read_bundle, run_plan, write_bundle


def test_catalog_imports_multiple_projects_and_verifies_the_selected_coordinates(tmp_path):
    available = []
    for index, (kind, energy_unit) in enumerate((("fel_conformation", "kJ/mol"), ("fes_conformation", "kJ/mol")), 1):
        root = tmp_path / f"project-{index}"
        folder = root / "tasks" / "selected" / "attempt-sample"
        folder.mkdir(parents=True)
        files = _make_structure(folder)
        target = Path(files["structure"])
        payload = {"method": kind, "frame_number": 7, "time_ps": index * 100, "relative_energy": index,
                   "energy_unit": energy_unit}
        manifest = write_bundle(folder / "result.json", DataType.STRUCTURE, {"structure": target}, payload)
        available.append((root, manifest, target))
    entries = scan_conformations([item[0] for item in available], (".gro",))
    assert [row.time for row in entries] == [100, 200]
    assert [row.energy for row in entries] == [1, 2]
    assert scan_conformations([available[0][0]], (".pdb",)) == []

    selected = available[1][1]
    job = {"id": "view", "method": "structure_view", "inputs": {"structure": str(selected)}}
    definition = compile_plan({"schema_version": 1, "tasks": [job]}, tmp_path)
    result = run_plan(definition, ["view"], tmp_path / "workbench", gmx="", emit=lambda _: None)
    data, files = read_bundle(result["view"], DataType.SPATIAL_VIEW)
    assert data["metadata"]["atoms"] == 4
    assert files["vmd_coordinates"].read_bytes() == available[1][2].read_bytes()
    with available[1][2].open("a", encoding="ascii") as stream:
        stream.write("\n")
    with pytest.raises(ValidationError, match="签名"):
        run_plan(definition, ["view"], tmp_path / "workbench", gmx="", emit=lambda _: None)


def test_cv_editor_serializes_native_actions_and_rejects_invalid_walls(keep_qapplication_alive):
    from app.gui.research_cv_editor import ResearchCvEditor
    from workflow.research_plumed import build_metadynamics

    dialog = ResearchCvEditor("wt_metad", [{"kind": "com_distance", "groups": ["Receptor", [3, 4]], "sigma": .03}])
    try:
        for column, value in ((4, ".25"), (5, ".8"), (6, "500")):
            dialog.table.cellWidget(0, column).setText(value)
        dialog._apply()
        assert dialog.values[0] == {"kind": "com_distance", "groups": ["Receptor", [3, 4]], "sigma": .03,
                                    "lower": .25, "upper": .8, "wall_kappa": 500.}
        deck, units = build_metadynamics(dialog.values, {"Receptor": [1, 2]}, 4,
            {"steps": 100, "pace": 10, "height_kj_mol": 1, "temperature_K": 300, "bias_factor": 8, "colvar_stride": 10},
            well_tempered=True)
        assert units == ["nm"]
        assert "cv1a: COM ATOMS=1,2" in deck and "cv1b: COM ATOMS=3,4" in deck
        assert "LOWER_WALLS ARG=cv1 AT=0.25 KAPPA=500.0" in deck
        assert "UPPER_WALLS ARG=cv1 AT=0.8 KAPPA=500.0" in deck
        dialog.table.cellWidget(0, 4).setText(".95")
        dialog._apply()
        assert "下壁小于上壁" in dialog.status.text()
    finally:
        dialog.deleteLater()


def test_workbench_drag_connects_compatible_ports_and_rejects_cycle(monkeypatch, keep_qapplication_alive):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QInputDialog

    from app.gui.research_page import ResearchPage

    page = ResearchPage()
    external = {"structure": "start.gro", "poses": "poses.pdbqt", "atom_map": "map.csv", "index": "index.ndx"}
    page.drafts = {key: {"id": key, "method": "vina_conformation", "inputs": external.copy()}
                   for key in ("source", "target")}
    page._refresh_table({"target"})
    page.resize(1050, 550)
    page.show()
    page.workspaces.open_workspace("dependencies")
    keep_qapplication_alive.processEvents()
    monkeypatch.setattr(QInputDialog, "getItem", lambda _parent, _title, _text, choices, *_args: (choices[0], True))
    graph = page.dependency_graph

    def drag(source, target):
        item = graph.canvas.node_items[source]
        begin = graph.mapFromScene(item.sceneBoundingRect().right() - .75, item.sceneBoundingRect().center().y())
        end = graph.mapFromScene(graph.canvas.node_items[target].sceneBoundingRect().center())
        assert graph.viewport().rect().contains(begin) and graph.viewport().rect().contains(end)
        QTest.mousePress(graph.viewport(), Qt.LeftButton, pos=begin)
        QTest.mouseMove(graph.viewport(), end)
        QTest.mouseRelease(graph.viewport(), Qt.LeftButton, pos=end)

    try:
        drag("source", "target")
        assert page._definition().node("target").depends_on == ("source",)
        assert page._selected() == {"target"}
        drag("target", "source")
        assert page._definition().node("source").depends_on == ()
        assert page.drafts["source"]["inputs"]["structure"] == "start.gro"
    finally:
        page.close()
        page.deleteLater()


def test_workbench_coordinate_drop_fills_input_path(tmp_path, keep_qapplication_alive):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    from app.gui.research_page import ResearchPage

    source = Path(_make_structure(tmp_path)["structure"])
    page = ResearchPage()
    page.search.setText("structure_view")
    try:
        field = page.input_fields["structure"]
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(source))])
        drop = QDropEvent(QPointF(1, 1), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        field.dropEvent(drop)
        assert drop.isAccepted() and Path(field.text()) == source
    finally:
        page.deleteLater()


def test_catalog_dialog_filters_and_binds_a_portable_result(tmp_path, keep_qapplication_alive):
    from PySide6.QtCore import QEventLoop, QSettings, QTimer

    from app.gui.research_catalog import ResearchCatalogDialog

    root = tmp_path / "from other project"
    folder = root / "tasks" / "state" / "attempt-example"
    folder.mkdir(parents=True)
    source = Path(_make_structure(folder)["structure"])
    bundle = write_bundle(folder / "result.json", DataType.STRUCTURE, {"structure": source},
                          {"method": "state_conformation", "state_id": 3, "time_ps": 50})
    md = root / "08_npt" / "replica_001"
    md.mkdir(parents=True)
    (md / "npt.gro").write_bytes(source.read_bytes())
    settings = QSettings(str(tmp_path / "gui.ini"), QSettings.IniFormat)
    settings.setValue("conformation_project_roots", [str(root)])
    dialog = ResearchCatalogDialog(settings, (".gro",), [], "")
    loop, deadline = QEventLoop(), QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    try:
        if dialog.worker is not None:
            dialog.worker.finished.connect(loop.quit)
            deadline.start(5000)
            loop.exec()
        assert dialog.worker is None and len(dialog.entries) == 2
        dialog.filter_metric.setCurrentIndex(dialog.filter_metric.findData("state"))
        dialog.low.setText("4")
        assert not dialog.entries
        dialog.low.setText("3")
        assert len(dialog.entries) == 1
        dialog.table.selectRow(0)
        dialog.choose()
        assert dialog.binding == str(bundle)
    finally:
        deadline.stop()
        dialog.deleteLater()


def test_blank_graph_can_bind_and_unbind_without_blocking_separate_tasks(monkeypatch, keep_qapplication_alive):
    from PySide6.QtWidgets import QInputDialog

    from app.gui.research_page import ResearchPage
    from workflow.research_methods import METHODS
    from workflow.research_wsl import transport_definition

    page = ResearchPage()
    labels = iter([METHODS["umbrella"].label, METHODS["trajectory_frame"].label, METHODS["structure_view"].label])
    monkeypatch.setattr(QInputDialog, "getItem", lambda *_args: (next(labels), True))
    try:
        page._add_graph_task()
        page._add_graph_task()
        page._add_graph_task()
        page._set_graph_binding("structure_view-1", "structure", "trajectory_frame-1")
        assert page.dependency_graph.canvas.definition.node("structure_view-1").depends_on == ("trajectory_frame-1",)
        page._set_graph_binding("structure_view-1", "structure")
        assert page.dependency_graph.canvas.definition.node("structure_view-1").depends_on == ()
        with pytest.raises(ValidationError, match="缺少"):
            page._definition(selected={"structure_view-1"})
        page.drafts["structure_view-1"]["inputs"]["structure"] = "ready.gro"
        checked = page._definition(selected={"structure_view-1"})
        assert checked.node("trajectory_frame-1").metadata["research_incomplete"]
        assert checked.node("structure_view-1").params["inputs"]["structure"].endswith("ready.gro")
        assert checked.node("umbrella-1").metadata["research_incomplete"]
        if Path.cwd().drive:
            forwarded = transport_definition(checked, "Ubuntu")
            assert forwarded["tasks"][0]["parameters"] == {}
            remote = compile_plan(forwarded, Path.cwd(), required_tasks={"structure_view-1"})
            assert remote.node("umbrella-1").metadata["research_incomplete"]
    finally:
        page.deleteLater()


def test_target_observation_reports_sampled_duration_and_window():
    from workflow.research_target_state import summarize_target_trace

    states = [0, 1, 1, 0, 1, 1, 1]
    params = {"target_duration_ps": 2., "target_samples": 2, "target_fraction": 2/3}
    for rule, expected in (("first", 1), ("hold", 6), ("consecutive", 2), ("occupancy", 2), ("entries", 4)):
        outcome = summarize_target_trace(enumerate(states), {**params, "target_rule": rule}, 1., lambda: None)
        assert outcome["target_first_hit_ps"] == 1
        assert outcome["target_rule_satisfied_ps"] == expected
