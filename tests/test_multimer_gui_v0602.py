"""Offscreen coverage for the MD-project multimer control."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication

import app.gui.main_window as main_window
from app.gui.main_window import ProjectPage
from workflow.components import Component
from workflow.config import load_yaml


def _component(identifier: str, chain: str, kind: str = "protein") -> Component:
    residue = "ALA" if kind == "protein" else "DA"
    return Component(
        id=identifier,
        label=f"{kind} chain {chain}",
        kind=kind,
        chain=chain,
        residue_names=[residue],
        residue_ids=["1"],
        atom_indices=[1],
        atom_count=1,
        residue_count=1,
    )


@pytest.fixture
def project_page(keep_qapplication_alive):
    page = ProjectPage()
    yield page
    page.shutdown_network_lookup()
    page.deleteLater()
    QApplication.processEvents()


def test_md_page_auto_checks_two_protein_chains_and_user_cancel_sticks(
    project_page: ProjectPage,
) -> None:
    project_page.receptor_components = [
        _component("protein_c", "C"),
        _component("protein_d", "D"),
    ]

    project_page._refresh_md_multimer_detection(reset_override=True)

    assert project_page.md_multimer_mode.isChecked() is True
    assert project_page._md_multimer_user_override is False
    assert "已自动启用" in project_page.md_multimer_status.text()

    project_page.md_multimer_mode.setChecked(False)
    project_page._refresh_md_multimer_detection(reset_override=False)

    assert project_page.md_multimer_mode.isChecked() is False
    assert project_page._md_multimer_user_override is True
    assert "用户已关闭" in project_page.md_multimer_status.text()


def test_md_page_counts_only_protein_chains_and_new_input_resets_override(
    project_page: ProjectPage,
) -> None:
    project_page.receptor_components = [
        _component("protein_c", "C"),
        _component("dna_d", "D", kind="nucleic acid"),
    ]
    project_page._refresh_md_multimer_detection(reset_override=True)
    assert project_page.md_multimer_mode.isChecked() is False
    assert "1 条蛋白链" in project_page.md_multimer_status.text()

    project_page.md_multimer_mode.setChecked(True)
    assert project_page._md_multimer_user_override is True
    project_page._refresh_md_multimer_detection(reset_override=False)
    assert project_page.md_multimer_mode.isChecked() is True
    assert project_page._md_multimer_user_override is True

    project_page.receptor_components = [
        _component("protein_c", "C"),
        _component("protein_d", "D"),
    ]
    project_page._refresh_md_multimer_detection(reset_override=True)
    assert project_page.md_multimer_mode.isChecked() is True
    assert project_page._md_multimer_user_override is False
    assert "已自动启用" in project_page.md_multimer_status.text()


def test_md_page_preview_config_freezes_mode_source_and_detected_count(
    project_page: ProjectPage,
) -> None:
    project_page.receptor_components = [
        _component("protein_c", "C"),
        _component("protein_d", "D"),
    ]
    project_page._refresh_md_multimer_detection(reset_override=True)

    automatic = project_page._workflow_preview_config()
    assert automatic["analysis"]["multimer_mode"] is True
    assert automatic["analysis"]["multimer_detection_source"] == "structure-auto"
    assert automatic["analysis"]["detected_protein_chain_count"] == 2

    project_page.md_multimer_mode.setChecked(False)
    manual = project_page._workflow_preview_config()
    assert manual["analysis"]["multimer_mode"] is False
    assert manual["analysis"]["multimer_detection_source"] == "user"
    assert manual["analysis"]["detected_protein_chain_count"] == 2


def test_md_page_writes_same_multimer_values_to_project_yaml(
    project_page: ProjectPage, tmp_path: Path,
) -> None:
    source = Path(__file__).parents[1] / "examples" / "two_peptide_complex.pdb"
    project_page.input.setText(str(source))
    project_page.output.setText(str(tmp_path / "md-project"))
    project_page._scan()
    assert project_page.md_multimer_mode.isChecked() is True
    assert project_page._md_multimer_user_override is False
    scanned = project_page._workflow_preview_config()["analysis"]
    assert scanned["multimer_detection_source"] == "structure-auto"
    assert scanned["detected_protein_chain_count"] == 2

    project_page.md_multimer_mode.setChecked(False)
    result = project_page._write_project()

    assert result is not None
    config_path, config = result
    saved = load_yaml(config_path)
    assert config["analysis"]["multimer_mode"] is False
    assert saved["analysis"]["multimer_mode"] is False
    assert saved["analysis"]["multimer_detection_source"] == "user"
    assert saved["analysis"]["detected_protein_chain_count"] == 2


def test_md_multimer_control_is_on_simulation_form_not_vmd_preview(
    project_page: ProjectPage,
) -> None:
    form = project_page.advanced_container.layout().itemAt(0).layout()
    assert form.labelForField(project_page.md_multimer_mode).text() == "多聚体流程"
    mode_row, _ = form.getWidgetPosition(project_page.md_multimer_mode)
    status_row, _ = form.getWidgetPosition(project_page.md_multimer_status)
    assert status_row == mode_row + 1
    assert project_page.md_multimer_mode.text() == "多聚体体系（全部蛋白链＋配体聚合）"
    assert "不增加链间约束" in project_page.md_multimer_mode.toolTip()


def _write_single_chain_pdb(path: Path) -> None:
    path.write_text(
        "ATOM      1  N   ALA B   1       0.000   0.000   0.000  1.00 20.00           N\n"
        "ATOM      2  CA  ALA B   1       0.100   0.000   0.000  1.00 20.00           C\n"
        "ATOM      3  C   ALA B   1       0.200   0.000   0.000  1.00 20.00           C\n"
        "ATOM      4  O   ALA B   1       0.300   0.000   0.000  1.00 20.00           O\n"
        "END\n",
        encoding="utf-8",
    )


def _drop_file_urls(field, urls):
    mime = QMimeData()
    mime.setUrls(urls)
    position = field.rect().center()
    args = (Qt.MoveAction | Qt.CopyAction, mime, Qt.LeftButton, Qt.ShiftModifier)
    enter = QDragEnterEvent(position, *args)
    move = QDragMoveEvent(position, *args)
    drop = QDropEvent(QPointF(position), *args)
    QApplication.sendEvent(field, enter)
    if enter.isAccepted():
        QApplication.sendEvent(field, move)
        if move.isAccepted():
            QApplication.sendEvent(field, drop)
    QApplication.processEvents()
    return enter.isAccepted(), move.isAccepted(), drop.isAccepted(), drop.dropAction()


def test_md_input_drop_replaces_path_and_runs_component_scan(
    project_page: ProjectPage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "测试 # structure.PDB"
    _write_single_chain_pdb(source)
    project_page.input.setText("old-structure.pdb")
    result = _drop_file_urls(project_page.input, [QUrl.fromLocalFile(str(source))])

    assert result == (True, True, True, Qt.CopyAction)
    assert source.is_file() and Path(project_page.input.text()) == source
    assert project_page._last_successful_scan_input == source.resolve()
    assert [component.chain for component in project_page.receptor_components] == ["B"]

    browsed = Path(__file__).parents[1] / "examples" / "two_peptide_complex.pdb"
    monkeypatch.setattr(main_window.QFileDialog, "getOpenFileName", lambda *args: (str(browsed), ""))
    project_page._choose_input()
    assert project_page._last_successful_scan_input == browsed.resolve()
    assert len(project_page.receptor_components) == 2


@pytest.mark.parametrize("kind", ["multiple", "unsupported", "directory", "missing", "remote"])
def test_md_input_ignores_invalid_file_drop(
    project_page: ProjectPage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    source = tmp_path / "structure.pdb"
    _write_single_chain_pdb(source)
    directory = tmp_path / "directory.pdb"
    directory.mkdir()
    unsupported = tmp_path / "data.txt"
    unsupported.touch()
    urls = {
        "multiple": [QUrl.fromLocalFile(str(source))] * 2,
        "unsupported": [QUrl.fromLocalFile(str(unsupported))],
        "directory": [QUrl.fromLocalFile(str(directory))],
        "missing": [QUrl.fromLocalFile(str(tmp_path / "missing.pdb"))],
        "remote": [QUrl("https://example.invalid/structure.pdb")],
    }[kind]
    project_page.input.setText(str(source))
    scans = []
    monkeypatch.setattr(project_page, "_scan", lambda: scans.append(True))

    _, _, accepted, _ = _drop_file_urls(project_page.input, urls)

    assert not accepted and not scans
    assert project_page.input.text() == str(source)


def test_write_project_rescans_changed_valid_input_and_resets_override(
    project_page: ProjectPage, tmp_path: Path,
) -> None:
    structure_a = Path(__file__).parents[1] / "examples" / "two_peptide_complex.pdb"
    structure_b = tmp_path / "single-chain.pdb"
    _write_single_chain_pdb(structure_b)
    project_page.input.setText(str(structure_a))
    project_page._scan()
    assert project_page._last_successful_scan_input == structure_a.resolve()
    assert project_page.md_multimer_mode.isChecked() is True

    project_page.md_multimer_mode.setChecked(False)
    assert project_page._md_multimer_user_override is True
    project_page.input.setText(str(structure_b))
    project_page.output.setText(str(tmp_path / "project-b"))

    result = project_page._write_project()

    assert result is not None
    config_path, config = result
    assert project_page._last_successful_scan_input == structure_b.resolve()
    assert [component.chain for component in project_page.receptor_components] == ["B"]
    assert project_page._md_multimer_user_override is False
    assert project_page.md_multimer_mode.isChecked() is False
    assert config["project"]["input_structure"].endswith("single-chain.pdb")
    assert config["analysis"]["multimer_mode"] is False
    assert config["analysis"]["multimer_detection_source"] == "structure-auto"
    assert config["analysis"]["detected_protein_chain_count"] == 1
    assert load_yaml(config_path)["analysis"] == config["analysis"]


def test_write_project_never_reuses_old_components_for_invalid_changed_input(
    project_page: ProjectPage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    structure_a = Path(__file__).parents[1] / "examples" / "two_peptide_complex.pdb"
    project_page.input.setText(str(structure_a))
    project_page._scan()
    assert project_page._last_successful_scan_input == structure_a.resolve()
    old_component_ids = [component.id for component in project_page.components]

    missing = tmp_path / "missing.pdb"
    project_page.input.setText(str(missing))
    project_page.output.setText(str(tmp_path / "must-not-exist"))
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        main_window.QMessageBox,
        "warning",
        lambda _parent, title, message: warnings.append((title, message)),
    )

    result = project_page._write_project()

    assert result is None
    assert warnings and warnings[-1][0] == "输入无效"
    assert project_page._last_successful_scan_input == structure_a.resolve()
    assert [component.id for component in project_page.components] == old_component_ids
    assert not (tmp_path / "must-not-exist" / "config" / "project.yaml").exists()


def test_failed_rescan_does_not_replace_last_successful_input_or_write_old_state(
    project_page: ProjectPage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    structure_a = Path(__file__).parents[1] / "examples" / "two_peptide_complex.pdb"
    project_page.input.setText(str(structure_a))
    project_page._scan()
    old_component_ids = [component.id for component in project_page.components]

    malformed = tmp_path / "malformed.pdb"
    malformed.write_text(
        "MODEL        1\nENDMDL\nMODEL        2\nENDMDL\nEND\n",
        encoding="utf-8",
    )
    project_page.input.setText(str(malformed))
    project_page.output.setText(str(tmp_path / "must-not-write-old-state"))
    failures: list[tuple[str, str]] = []
    monkeypatch.setattr(
        main_window.QMessageBox,
        "critical",
        lambda _parent, title, message: failures.append((title, message)),
    )

    result = project_page._write_project()

    assert result is None
    assert failures and failures[-1][0] == "组分识别失败"
    assert project_page._last_successful_scan_input == structure_a.resolve()
    assert [component.id for component in project_page.components] == old_component_ids
    assert not (
        tmp_path / "must-not-write-old-state" / "config" / "project.yaml"
    ).exists()
