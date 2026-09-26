from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QSettings
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from analysis.comparison import ComparisonRequest
from analysis.input_datasets import AnalysisDataset, AnalysisInputs, DatasetStatus
from app.gui.analysis_comparison_panel import AnalysisComparisonPanel
from app.gui import comparison_worker


app = QApplication.instance() or QApplication([])


def ds(dataset_id: str) -> AnalysisDataset:
    return AnalysisDataset(
        dataset_id, dataset_id, Path("."), Path("."), ".", dataset_id,
        AnalysisInputs(), DatasetStatus.READY, (), dataset_id,
    )


@pytest.fixture(autouse=True)
def isolated_colors():
    settings = QSettings("AutoGMX", "AutoGMX")
    previous = settings.value(AnalysisComparisonPanel.COLORS_SETTINGS_KEY, None)
    settings.remove(AnalysisComparisonPanel.COLORS_SETTINGS_KEY)
    yield
    if previous is None:
        settings.remove(AnalysisComparisonPanel.COLORS_SETTINGS_KEY)
    else:
        settings.setValue(AnalysisComparisonPanel.COLORS_SETTINGS_KEY, previous)


def test_colors_follow_stable_dataset_ids_across_reference_switch_and_rescan():
    panel = AnalysisComparisonPanel()
    panel.set_datasets([ds("WT"), ds("M1")])
    panel.set_checked_dataset_ids(["WT", "M1"])
    panel.set_system_color("WT", "#123456")
    panel.set_system_color("M1", "#ABCDEF")

    panel.set_reference_dataset_id("M1")
    assert panel.system_colors()["WT"] == "#123456"
    assert panel.system_colors()["M1"] == "#ABCDEF"
    panel.set_reference_dataset_id("WT")
    panel.set_datasets([ds("WT")])
    panel.set_datasets([ds("WT"), ds("M1")])
    assert panel.system_colors()["M1"] == "#ABCDEF"
    panel.deleteLater()


def test_colors_are_persisted_and_signal_only_emits_for_actual_change():
    panel = AnalysisComparisonPanel()
    panel.set_datasets([ds("WT"), ds("M1")])
    panel.set_checked_dataset_ids(["WT", "M1"])
    spy = QSignalSpy(panel.colorsChanged)
    panel.set_system_color("WT", "#123456")
    panel.set_system_color("WT", "#123456")
    assert spy.count() == 1
    panel.deleteLater()

    restored = AnalysisComparisonPanel()
    restored.set_datasets([ds("WT"), ds("M1")])
    restored.set_checked_dataset_ids(["WT", "M1"])
    assert restored.system_colors()["WT"] == "#123456"
    restored.deleteLater()


def test_invalid_programmatic_color_keeps_previous_value():
    panel = AnalysisComparisonPanel()
    panel.set_datasets([ds("WT"), ds("M1")])
    panel.set_checked_dataset_ids(["WT", "M1"])
    panel.set_system_color("WT", "#123456")
    with pytest.raises(ValueError, match="#RRGGBB"):
        panel.set_system_color("WT", "red")
    assert panel.system_colors()["WT"] == "#123456"
    panel.deleteLater()


def test_build_request_freezes_colors_in_reference_then_comparator_order(tmp_path):
    from app.gui.main_window import AnalysisPage

    page = AnalysisPage()
    page.comparison_panel.set_datasets([ds("WT"), ds("M1")])
    page.comparison_panel.set_checked_dataset_ids(["WT", "M1"])
    page.comparison_panel.set_system_color("WT", "#123456")
    page.comparison_panel.set_system_color("M1", "#ABCDEF")
    jobs = tuple(SimpleNamespace(dataset=ds(dataset_id), output_dir=tmp_path / dataset_id)
                 for dataset_id in ("WT", "M1"))
    request = page._build_comparison_request(jobs)
    assert request is not None
    assert request.system_colors == (("WT", "#123456"), ("M1", "#ABCDEF"))
    page.deleteLater()


def test_color_rerender_worker_has_no_comparison_engine_or_md_runner(monkeypatch, tmp_path):
    calls = []

    def rerender(results, output_root, colors, **kwargs):
        calls.append((tuple(results), output_root, dict(colors)))
        return {"plots": {}}

    monkeypatch.setattr(
        "analysis.comparison_plotting.rerender_pairwise_plots", rerender,
    )
    monkeypatch.setattr(
        "analysis.comparison_reporting.write_comparison_report",
        lambda *args, **kwargs: tmp_path / "report.html",
    )
    monkeypatch.setattr(comparison_worker, "ComparisonEngine", lambda *a, **k: pytest.fail("must not run"))
    monkeypatch.setattr(comparison_worker, "StandaloneAnalysisWorker", lambda *a, **k: pytest.fail("must not run"), raising=False)
    monkeypatch.setattr(comparison_worker, "AnalysisProgressRunner", lambda *a, **k: pytest.fail("must not run"), raising=False)
    monkeypatch.setattr(comparison_worker, "CommandRunner", lambda *a, **k: pytest.fail("must not run"), raising=False)
    worker = comparison_worker.ComparisonColorRerenderWorker(
        (object(),), tmp_path, {"WT": "#123456"}, SimpleNamespace(is_set=lambda: False),
    )
    finished = []
    worker.finished.connect(finished.append)
    worker.run()
    assert calls == [((worker.results[0],), tmp_path, {"WT": "#123456"})]
    assert finished and finished[0]["status"] == "succeeded"
