import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from app.gui.heme_panel import HemeWorkflowPanel


def test_panel_persists_separate_redox_fields():
    app = QApplication.instance() or QApplication([])
    panel = HemeWorkflowPanel()
    panel.set_centers([{"id": "c1", "iron": {"label": "A:HEM1:FE"}, "heme_type_suggestion": "b"}])
    panel.mechanistic_class.setCurrentIndex(panel.mechanistic_class.findData("PEROXYGENASE"))
    panel.electron_donor.setCurrentIndex(panel.electron_donor.findData("NONE"))
    panel.oxidant_source.setCurrentIndex(panel.oxidant_source.findData("HYDROGEN_PEROXIDE"))
    panel.catalytic_state.setCurrentIndex(panel.catalytic_state.findData("FERRIC_RESTING"))
    panel._store()
    p450 = panel.configs["c1"]["p450"]
    assert p450["mechanistic_class"] == "PEROXYGENASE"
    assert p450["redox"]["electron_donor"]["kind"] == "NONE"
    assert p450["redox"]["oxidant_source"]["kind"] == "HYDROGEN_PEROXIDE"
