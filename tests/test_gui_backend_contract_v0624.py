"""Output-directory mode contract regression tests for AutoGMX v0.6.24."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from selected_residue_v0601_helpers import make_analysis_page
from test_selected_residue_analysis_gui_v0601 import _two_dataset_discovery


def _install_batch_discovery(page, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(page, "_refresh_multimer_detection", lambda: None)
    monkeypatch.setattr(page, "_refresh_residue_catalog", lambda: None)
    page._install_dataset_discovery(_two_dataset_discovery(tmp_path))
    page.dataset_panel.item_for_dataset("one").setCheckState(
        0, Qt.CheckState.Checked,
    )
    page._checks["rmsd"].setChecked(True)


def test_output_copy_tracks_single_and_batch_modes(tmp_path: Path, monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    try:
        page._paths = [tmp_path]

        assert page.output_label.text() == "输出目录（可选）"
        assert page.output.placeholderText() == (
            "留空则在第一个输入文件同级创建 analysis_standalone/"
        )
        assert page._resolved_analysis_output_dir() == (
            tmp_path / "analysis_standalone"
        )

        _install_batch_discovery(page, monkeypatch, tmp_path)
        assert page.output_label.text() == "批量分析总输出目录（必选）"
        assert page.output.placeholderText() == "请选择批量分析的总输出目录"

        page._clear_dataset_state()
        assert page.output_label.text() == "输出目录（可选）"
        assert page.output.placeholderText() == (
            "留空则在第一个输入文件同级创建 analysis_standalone/"
        )
    finally:
        page.deleteLater()


def test_batch_empty_output_is_blocked_before_worker_creation(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    warnings = []
    started = []
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page._analysis_env_ready = True
        monkeypatch.setattr(
            QMessageBox,
            "warning",
            lambda *_args: warnings.append(_args[2]),
        )
        monkeypatch.setattr(
            page, "_start_batch", lambda *_args: started.append(True),
        )

        page._run()

        assert started == []
        assert warnings == ["请选择批量分析的总输出目录。"]
    finally:
        page.deleteLater()


def test_batch_explicit_output_reaches_batch_start(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    started = []
    try:
        _install_batch_discovery(page, monkeypatch, tmp_path)
        page._analysis_env_ready = True
        page.output.setText(str(tmp_path / "batch_output"))
        monkeypatch.setattr(
            page,
            "_start_batch",
            lambda plan, comparison_request: started.append(
                (plan, comparison_request)
            ),
        )

        page._run()

        assert len(started) == 1
        assert len(started[0][0]) == 1
        assert started[0][0][0].output_dir.parent == (
            tmp_path / "batch_output"
        ).resolve()
    finally:
        page.deleteLater()
