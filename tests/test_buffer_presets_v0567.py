"""Common experimental-buffer presets introduced in AutoGMX 0.5.67."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from app.gui.main_window import ProjectPage
from workflow.config import default_config_path, load_yaml
from workflow.reporting import generate_report
from workflow.solvent_selection import (
    BUFFER_NAMES,
    BUFFER_PRESETS,
    buffer_preset,
    recommend_solvent_plan,
)


def test_common_buffer_catalog_is_unique_and_has_scientific_metadata() -> None:
    expected = {
        "phosphate", "PBS", "Tris", "HEPES", "MOPS", "MES", "PIPES",
        "BES", "TES", "TAPS", "CHES", "CAPS", "acetate", "citrate",
        "citrate-phosphate", "glycine", "histidine", "succinate",
        "bicarbonate", "borate",
    }
    assert expected <= set(BUFFER_NAMES)
    assert len(BUFFER_NAMES) == len(set(BUFFER_NAMES)) == len(BUFFER_PRESETS)
    for name in expected:
        preset = buffer_preset(name)
        assert preset["known"]
        assert preset["label"]
        assert preset["recommended_pH_ranges"]
        assert len(preset["typical_mM_range"]) == 2


def test_legacy_names_and_custom_buffer_remain_loadable() -> None:
    assert buffer_preset("tris-hcl")["id"] == "Tris"
    assert buffer_preset("K2HPO4/KH2PO4")["id"] == "phosphate"
    assert buffer_preset("phosphate-buffered-saline")["id"] == "PBS"
    custom = buffer_preset("laboratory-buffer-X")
    assert custom["id"] == "laboratory-buffer-X"
    assert not custom["known"]
    assert not custom["explicit_supported"]


def test_recorded_buffer_reports_preset_and_warns_outside_recommended_ph() -> None:
    config = load_yaml(default_config_path())
    config["environment"]["ph"] = 8.5
    config["environment"]["buffer"].update({
        "name": "MES", "concentration_mM": 50, "explicit": False,
    })
    plan = recommend_solvent_plan(config)
    assert plan["buffer"]["preset"]["id"] == "MES"
    assert any("超出" in item and "MES" in item for item in plan["warnings"])
    assert any("pKa" in item for item in plan["recommendations"])
    assert not plan["blocking"]


def test_final_report_uses_readable_buffer_name_and_metadata(tmp_path) -> None:
    config = load_yaml(default_config_path())
    config["environment"]["buffer"].update({
        "name": "PIPES", "concentration_mM": 25, "explicit": False,
    })
    markdown, html = generate_report(tmp_path, config)
    text = markdown.read_text(encoding="utf-8")
    assert "Experimental buffer: PIPES (`PIPES`) at 25 mM" in text
    assert "pKa=≈6.76" in text
    assert html.is_file()


def test_gui_lists_presets_and_routes_each_explicit_buffer_to_the_right_panel() -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    choices = {
        str(page.buffer_name.itemData(index))
        for index in range(page.buffer_name.count())
    }
    assert {"PBS", "PIPES", "TAPS", "borate", "histidine"} <= choices

    page.buffer_name.setCurrentIndex(page.buffer_name.findData("HEPES"))
    app.processEvents()
    assert page.buffer_explicit.isEnabled()
    assert "pH 6.8–8.2" in page.buffer_info.text()
    page.buffer_explicit.setChecked(True)
    app.processEvents()
    assert page.explicit_buffer_panel.isEnabled()
    assert not page.phosphate_buffer_panel.isEnabled()

    page.buffer_name.setCurrentIndex(page.buffer_name.findData("phosphate"))
    app.processEvents()
    assert page.buffer_explicit.isEnabled()
    page.buffer_explicit.setChecked(True)
    app.processEvents()
    assert page.phosphate_buffer_panel.isEnabled()

    page.buffer_name.setCurrentIndex(page.buffer_name.findData("Tris"))
    app.processEvents()
    assert page.buffer_explicit.isChecked()
    assert page.buffer_explicit.isEnabled()
    assert page.explicit_buffer_panel.isEnabled()
    assert not page.phosphate_buffer_panel.isEnabled()
    page.deleteLater()
    app.processEvents()
