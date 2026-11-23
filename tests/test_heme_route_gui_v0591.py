"""Visible heme route-card and configuration regressions."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.gui.heme_panel import HemeWorkflowPanel


def _panel() -> tuple[QApplication, HemeWorkflowPanel]:
    app = QApplication.instance() or QApplication([])
    panel = HemeWorkflowPanel()
    panel.set_centers([{
        "id": "component_2",
        "component_id": "component_2",
        "iron": {"label": "A:HEM500:FE"},
        "heme_type_suggestion": "b",
        "porphyrin_nitrogens": [{}, {}, {}, {}],
        "axial_candidates": [{"label": "A:HIS1:NE2", "distance_A": 2.1}],
        "suggested_axial_ligands": ["A:HIS1:NE2"],
    }])
    return app, panel


def test_three_route_cards_show_tradeoffs_status_and_eta() -> None:
    app, panel = _panel()
    assert set(panel.route_cards) == {"forcefield-template", "mcpb", "qmmm"}
    assert "优点" in panel.route_cards["mcpb"].details.text()
    assert "预计" in panel.route_cards["qmmm"].eta.text()

    panel.set_route_capabilities("component_2", {
        "forcefield-template": {"status": "available", "detail": "exact match"},
        "mcpb": {"status": "missing", "detail": "MCPB.py missing"},
        "qmmm": {"status": "unknown", "detail": "smoke test required"},
    })
    assert "MCPB.py missing" in panel.route_cards["mcpb"].status.text()
    panel.close()
    app.processEvents()


def test_route_specific_configuration_round_trips() -> None:
    app, panel = _panel()
    panel.route_cards["mcpb"].button.click()
    assert not panel.mcpb_executable.isEnabled()
    assert not panel.mcpb_gaussian.isEnabled()
    panel.mcpb_engine.setCurrentIndex(panel.mcpb_engine.findData("gaussian"))
    assert panel.mcpb_executable.isEnabled()
    assert panel.mcpb_gaussian.isEnabled()
    panel.mcpb_gaussian.method.setText("PBE0")
    panel.mcpb_gaussian.basis.setText("def2SVP")
    panel.mcpb_gaussian.resources["cores"].setValue(4)
    panel.confirmed_ph.setValue(7.4)
    panel.multiplicity.setValue(2)
    center = panel.configuration("amber", 7.4)["centers"]["component_2"]
    assert center["route"] == "mcpb"
    assert center["confirmed_ph"] == 7.4
    assert center["multiplicity"] == 2
    assert center["mcpb"]["qm_engine"] == "gaussian"
    assert center["mcpb"]["method"] == "PBE0"
    assert center["mcpb"]["basis"] == "def2SVP"
    assert center["mcpb"]["cores"] == 4
    panel.close()
    app.processEvents()


def test_qmmm_fields_are_isolated_from_mcpb_fields() -> None:
    app, panel = _panel()
    panel.route_cards["qmmm"].button.click()
    panel.qmmm_base_mode.setCurrentIndex(panel.qmmm_base_mode.findData("import"))
    panel.qmmm_topology.setText("D:/params/system.top")
    panel.qmmm_coordinates.setText("D:/params/system.gro")
    panel.qmmm_mcpb_bundle.setText("D:/params/mcpb_bundle.json")
    center = panel.configuration("amber", 7.4)["centers"]["component_2"]
    assert center["route"] == "qmmm"
    assert center["qmmm"]["base_topology_mode"] == "import"
    assert center["qmmm"]["imported_topology"].endswith("system.top")
    assert center["qmmm"]["mcpb_bundle"].endswith("mcpb_bundle.json")
    assert center["mcpb"]["qm_engine"] == "manual"
    panel.close()
    app.processEvents()
