"""GUI contract tests for the independent big-thesis plot feature."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from types import MappingProxyType

import pytest

from app.gui.main_window import (
    ANALYSIS_LABELS,
    BIG_THESIS_FLAG,
    BIG_THESIS_SUBPROJECTS,
    SELECTED_RESIDUE_ANALYSIS_FLAGS,
    _topology_content_fingerprint,
)
from selected_residue_v0601_helpers import make_analysis_page, make_catalog


PRESET_NAMES = (
    "quick",
    "standard_paper",
    "enzyme",
    "protein_ligand",
    "protein_stability",
    "all",
)


def _configure_residues(
    page, tmp_path: Path, *, selected_keys=("residue:1",)
) -> None:
    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    catalog = make_catalog()
    page._inputs = SimpleNamespace(
        topology=topology,
        trajectory=trajectory,
        coordinates=None,
        ligand_resnames=(),
    )
    page._residue_catalog = catalog
    page._residue_catalog_fingerprint = _topology_content_fingerprint(topology)
    page._residue_catalog_topology = topology.resolve()
    page.residue_focus_panel.set_catalog(catalog)
    page.residue_focus_panel.set_checked_keys(selected_keys)
    page._vmd_protein_chain_detection = SimpleNamespace(count=2, source="test")


def test_big_thesis_controls_are_gui_only_independent_and_default_off(
    monkeypatch,
) -> None:
    from analysis.standalone import ALL_ANALYSES, PRESETS

    page = make_analysis_page(monkeypatch)
    assert ANALYSIS_LABELS[BIG_THESIS_FLAG] == "大论文图"
    assert BIG_THESIS_FLAG in page._checks
    assert BIG_THESIS_FLAG not in ALL_ANALYSES
    assert all(BIG_THESIS_FLAG not in flags for flags in PRESETS.values())
    assert not page._checks[BIG_THESIS_FLAG].isChecked()
    assert tuple(page.big_thesis_checks) == tuple(BIG_THESIS_SUBPROJECTS)
    assert all(not check.isChecked() for check in page.big_thesis_checks.values())
    assert not page.big_thesis_settings_group.isEnabled()
    assert page.big_thesis_unit.currentData() == "angstrom"
    assert [page.big_thesis_unit.itemData(i) for i in range(3)] == [
        "angstrom",
        "nm",
        "both",
    ]
    assert not page.open_big_thesis_plots_button.isEnabled()
    page.deleteLater()


@pytest.mark.parametrize("preset", PRESET_NAMES)
def test_presets_explicitly_disable_big_thesis(monkeypatch, preset: str) -> None:
    page = make_analysis_page(monkeypatch)
    page._checks[BIG_THESIS_FLAG].setChecked(True)
    page.big_thesis_checks["standard_rmsd"].setChecked(True)

    page._apply_preset(preset)

    assert not page._checks[BIG_THESIS_FLAG].isChecked()
    # Presets disable the parent without destroying the user's child choices.
    assert page.big_thesis_checks["standard_rmsd"].isChecked()
    page.deleteLater()


def test_disabling_parent_retains_child_state(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    main = page._checks[BIG_THESIS_FLAG]
    main.setChecked(True)
    page.big_thesis_checks["selected_rmsf"].setChecked(True)
    assert page.big_thesis_settings_group.isEnabled()

    main.setChecked(False)

    assert not page.big_thesis_settings_group.isEnabled()
    assert page.big_thesis_checks["selected_rmsf"].isChecked()
    main.setChecked(True)
    assert page.big_thesis_checks["selected_rmsf"].isChecked()
    page.deleteLater()


def test_big_thesis_request_validates_before_dataclass_and_freezes_unit(
    monkeypatch, tmp_path: Path,
) -> None:
    page = make_analysis_page(monkeypatch)
    page._checks[BIG_THESIS_FLAG].setChecked(True)
    with pytest.raises(ValueError, match="请至少选择一种大论文"):
        page._big_thesis_request({BIG_THESIS_FLAG}, tmp_path)

    page.big_thesis_checks["standard_rmsd"].setChecked(True)
    page.big_thesis_checks["selected_rmsf"].setChecked(True)
    page.big_thesis_unit.setCurrentIndex(page.big_thesis_unit.findData("both"))
    request = page._big_thesis_request({BIG_THESIS_FLAG}, tmp_path)

    assert request.output_dir == tmp_path.resolve()
    assert request.standard_root == (tmp_path / "analysis").resolve()
    assert request.selected_residue_root == (tmp_path / "selected_residues").resolve()
    assert request.plot_standard_rmsd
    assert not request.plot_standard_rmsf
    assert not request.plot_selected_rmsd
    assert request.plot_selected_rmsf
    assert request.unit_mode == "both"
    assert page._big_thesis_request(set(), tmp_path) is None
    page.deleteLater()


def test_dependencies_are_canonical_deduplicated_and_do_not_change_checks(
    monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    page._apply_preset(None)
    page._checks[BIG_THESIS_FLAG].setChecked(True)
    page._checks["rmsf"].setChecked(True)
    page.big_thesis_checks["standard_rmsf"].setChecked(True)
    page.big_thesis_checks["selected_rmsd"].setChecked(True)

    standard = page._big_thesis_standard_dependencies()
    residue = page._big_thesis_residue_metrics()
    ordinary = [
        flag
        for flag in page._selected_flags()
        if flag not in SELECTED_RESIDUE_ANALYSIS_FLAGS
        and flag != BIG_THESIS_FLAG
    ]
    selection = list(dict.fromkeys([*ordinary, *standard]))

    assert standard == ("rmsf",)
    assert residue == ("rmsd",)
    assert selection == ["rmsf"]
    assert page._checks["rmsd"].isChecked() is False
    assert page._checks["rmsf"].isChecked() is True
    assert BIG_THESIS_FLAG not in selection
    page.deleteLater()


def test_extra_residue_metrics_use_canonical_order_and_require_1_to_50(
    monkeypatch, tmp_path: Path,
) -> None:
    page = make_analysis_page(monkeypatch)
    with pytest.raises(ValueError, match="1–50"):
        page._selected_residue_workflow_request(
            [], tmp_path, extra_metrics=("rmsf", "rmsd", "unknown")
        )

    page.residue_focus_panel.snapshot = lambda: SimpleNamespace(
        entries=tuple(range(51)), errors=(), reference=None
    )
    with pytest.raises(ValueError, match="1–50"):
        page._selected_residue_workflow_request(
            [], tmp_path, extra_metrics=("rmsd",)
        )
    page.deleteLater()


class _FakeSignal:
    def __init__(self) -> None:
        self.callbacks = []

    def connect(self, callback) -> None:
        self.callbacks.append(callback)


class _FakeThread:
    def __init__(self, _parent=None) -> None:
        self.started = _FakeSignal()
        self.finished = _FakeSignal()
        self.was_started = False

    def start(self) -> None:
        self.was_started = True

    def quit(self) -> None:
        pass

    def deleteLater(self) -> None:
        pass


def _capture_run(monkeypatch, page) -> dict[str, object]:
    captured: dict[str, object] = {}

    class FakeWorker:
        def __init__(self, *args, **kwargs) -> None:
            captured["args"] = args
            captured["kwargs"] = kwargs
            for name in (
                "started", "progress", "timing", "finished", "failed", "cancelled"
            ):
                setattr(self, name, _FakeSignal())

        def moveToThread(self, thread) -> None:
            captured["thread"] = thread

        def run(self) -> None:
            pass

        def deleteLater(self) -> None:
            pass

    monkeypatch.setattr("app.gui.main_window.QThread", _FakeThread)
    monkeypatch.setattr("app.gui.main_window.StandaloneAnalysisWorker", FakeWorker)
    monkeypatch.setattr("app.gui.main_window.QTimer.singleShot", lambda *_args: None)
    page._run()
    return captured


def _prepare_run(page, tmp_path: Path) -> None:
    page._analysis_env_ready = True
    page._inputs.runnable = lambda: (True, [])
    page.output.setText(str(tmp_path / "analysis_standalone"))
    page._apply_preset(None)


def test_big_only_standard_run_filters_flag_and_adds_dependency(
    monkeypatch, tmp_path: Path,
) -> None:
    page = make_analysis_page(monkeypatch)
    _configure_residues(page, tmp_path)
    _prepare_run(page, tmp_path)
    page._checks[BIG_THESIS_FLAG].setChecked(True)
    page.big_thesis_checks["standard_rmsd"].setChecked(True)

    captured = _capture_run(monkeypatch, page)

    assert captured["args"][2] == ["rmsd"]
    kwargs = captured["kwargs"]
    assert kwargs["residue_request"] is None
    assert kwargs["big_thesis_request"].plot_standard_rmsd
    assert kwargs["big_thesis_only"] is True
    assert page._checks["rmsd"].isChecked() is False
    assert captured["thread"].was_started
    page._analysis_log_timer.stop()
    page._analysis_eta_timer.stop()
    page.deleteLater()


def test_big_only_selected_run_builds_only_requested_residue_metric(
    monkeypatch, tmp_path: Path,
) -> None:
    page = make_analysis_page(monkeypatch)
    _configure_residues(page, tmp_path)
    _prepare_run(page, tmp_path)
    page._checks[BIG_THESIS_FLAG].setChecked(True)
    page.big_thesis_checks["selected_rmsf"].setChecked(True)

    captured = _capture_run(monkeypatch, page)

    assert captured["args"][2] == []
    kwargs = captured["kwargs"]
    assert kwargs["residue_request"].metrics == ("rmsf",)
    assert kwargs["big_thesis_request"].plot_selected_rmsf
    assert kwargs["big_thesis_only"] is True
    assert page._checks["selected_residue_rmsf"].isChecked() is False
    page._analysis_log_timer.stop()
    page._analysis_eta_timer.stop()
    page.deleteLater()


def _summary(plot_paths, *, status="complete", failed_outputs=()):
    return {
        "plots": [],
        "csv_files": [],
        "warnings": [],
        "big_thesis_plots": {
            "status": status,
            "plot_paths": list(plot_paths),
            "failed_outputs": list(failed_outputs),
            "warnings": [],
        },
    }


@pytest.mark.parametrize("case", ("traversal", "unlisted", "nonexistent"))
def test_open_button_rejects_nonmanifest_or_invalid_paths(
    monkeypatch, tmp_path: Path, case: str,
) -> None:
    page = make_analysis_page(monkeypatch)
    output = tmp_path / "analysis_standalone"
    root = output / "big_thesis_plots"
    root.mkdir(parents=True)
    old = root / "old.png"
    old.write_bytes(b"old")
    page._output_dir = output
    outside = output / "outside.png"
    outside.write_bytes(b"outside")
    listed = {
        "traversal": ["big_thesis_plots/../outside.png"],
        "unlisted": [],
        "nonexistent": ["big_thesis_plots/missing.svg"],
    }[case]

    page._on_done(_summary(listed))

    assert not page.open_big_thesis_plots_button.isEnabled()
    assert page._existing_big_thesis_plots(
        page._big_thesis_summary
    ) == ()
    page.deleteLater()


def test_valid_nested_manifest_enables_and_opens_only_fixed_root(
    monkeypatch, tmp_path: Path,
) -> None:
    page = make_analysis_page(monkeypatch)
    output = tmp_path / "analysis_standalone"
    root = output / "big_thesis_plots"
    plot = root / "standard" / "rmsd" / "angstrom" / "rmsd.png"
    plot.parent.mkdir(parents=True)
    plot.write_bytes(b"png")
    page._output_dir = output
    opened = []
    monkeypatch.setattr(
        "app.gui.main_window.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )

    page._on_done(_summary([str(plot.relative_to(output))]))
    page._open_big_thesis_plots()

    assert page.open_big_thesis_plots_button.isEnabled()
    assert len(opened) == 1
    assert Path(opened[0]).resolve() == root.resolve()
    page.deleteLater()


def test_partial_result_is_visible_and_logs_counts(
    monkeypatch, tmp_path: Path,
) -> None:
    page = make_analysis_page(monkeypatch)
    output = tmp_path / "analysis_standalone"
    plot = output / "big_thesis_plots" / "selected" / "rmsf.tiff"
    plot.parent.mkdir(parents=True)
    plot.write_bytes(b"tiff")
    page._output_dir = output

    page._on_done(
        _summary(
            [str(plot.relative_to(output))],
            status="partial",
            failed_outputs=({"path": "missing.pdf", "error": "forced"},),
        )
    )

    assert "大论文图部分失败" in page.stage_label.text()
    log = page.log.toPlainText()
    assert "成功文件 1 个" in log
    assert "失败输出 1 个" in log
    assert str((output / "big_thesis_plots").resolve()) in log
    assert page.open_big_thesis_plots_button.isEnabled()
    page.deleteLater()


def test_completed_batch_big_thesis_follows_selected_combination(
    monkeypatch, tmp_path: Path,
) -> None:
    page = make_analysis_page(monkeypatch)
    total_root = tmp_path / "batch"
    output_one = total_root / "01_one"
    plot_root = output_one / "big_thesis_plots"
    plot = plot_root / "standard" / "rmsd" / "angstrom" / "trace.png"
    plot.parent.mkdir(parents=True)
    plot.write_bytes(b"png")
    manifest = plot_root / "big_thesis_plot_manifest.json"
    manifest.write_text(
        '{"status":"complete","plot_paths":["standard/rmsd/angstrom/trace.png"]}',
        encoding="utf-8",
    )
    output_two = total_root / "02_two"
    output_two.mkdir(parents=True)
    page._completed_batch_jobs_by_id = MappingProxyType({
        "one": SimpleNamespace(output_dir=output_one, big_thesis_request=object()),
        "two": SimpleNamespace(output_dir=output_two, big_thesis_request=None),
    })
    page._completed_dataset_big_thesis_results = MappingProxyType({
        "one": {
            "status": "complete",
            "manifest": str(manifest),
            "plot_paths": [str(plot.relative_to(output_one))],
        },
    })
    page._completed_batch_root = total_root
    page._output_dir = total_root
    selected = {"id": "one"}
    monkeypatch.setattr(
        page.dataset_panel,
        "current_dataset_id",
        lambda: selected["id"],
    )
    opened: list[str] = []
    monkeypatch.setattr(
        "app.gui.main_window.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )

    page._update_batch_report_buttons()
    assert page.open_big_thesis_plots_button.isEnabled()
    assert "已验证 1 个文件" in page.big_thesis_result_status.text()
    page._open_big_thesis_plots()
    assert Path(opened[-1]).resolve() == plot_root.resolve()

    selected["id"] = "two"
    page._update_batch_report_buttons()
    assert not page.open_big_thesis_plots_button.isEnabled()
    assert page.big_thesis_result_status.text() == "未请求大论文图。"
    page.deleteLater()
