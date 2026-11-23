"""Qt contract tests for the multi-dataset analysis selector."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest

from analysis.input_datasets import (
    AnalysisDataset,
    AnalysisDatasetDiscovery,
    DatasetStatus,
)
from analysis.standalone import AnalysisInputs
from app.gui.analysis_dataset_panel import AnalysisDatasetPanel


def _dataset(
    root: Path,
    *,
    dataset_id: str,
    prefix: str,
    directory_name: str,
    status: DatasetStatus = DatasetStatus.READY,
    reasons: tuple[str, ...] = (),
) -> AnalysisDataset:
    directory = (root / directory_name).resolve()
    topology = directory / f"{prefix}.tpr"
    trajectory = directory / f"{prefix}.xtc"
    if status is DatasetStatus.READY:
        inputs = AnalysisInputs(
            topology=topology,
            trajectory=trajectory,
            coordinates=directory / f"{prefix}.gro",
            energy=directory / f"{prefix}.edr",
            index=directory / f"{prefix}.ndx",
        )
    else:
        inputs = AnalysisInputs(
            candidates={
                "TPR": [topology, directory / f"{prefix}-other.tpr"],
                "轨迹": [trajectory],
            },
        )
    return AnalysisDataset(
        dataset_id=dataset_id,
        label=f"{directory_name} / {prefix}",
        source_root=root.resolve(),
        directory=directory,
        relative_directory=directory_name,
        prefix=prefix,
        inputs=inputs,
        status=status,
        reasons=reasons,
        output_slug=prefix,
    )


@pytest.fixture
def discovery(tmp_path: Path) -> AnalysisDatasetDiscovery:
    return AnalysisDatasetDiscovery(
        datasets=(
            _dataset(
                tmp_path,
                dataset_id="ready-1",
                prefix="md",
                directory_name="replica_1",
            ),
            _dataset(
                tmp_path,
                dataset_id="ready-2",
                prefix="benchmark",
                directory_name="replica_2",
            ),
            _dataset(
                tmp_path,
                dataset_id="blocked",
                prefix="ambiguous",
                directory_name="replica_3",
                status=DatasetStatus.AMBIGUOUS,
                reasons=("存在 2 个无法唯一配对的 .tpr 文件",),
            ),
        ),
        selected_roots=(str(tmp_path.resolve()),),
        scan_summary={},
    )


@pytest.fixture
def panel(keep_qapplication_alive) -> AnalysisDatasetPanel:
    widget = AnalysisDatasetPanel()
    yield widget
    widget.close()
    widget.deleteLater()
    keep_qapplication_alive.processEvents()


def _click_cell(
    panel: AnalysisDatasetPanel,
    dataset_id: str,
    column: int,
    app,
) -> None:
    panel.resize(1200, 480)
    panel.show()
    app.processEvents()
    item = panel.item_for_dataset(dataset_id)
    row = panel.tree.indexOfTopLevelItem(item)
    index = panel.tree.model().index(row, column)
    point = panel.tree.visualRect(index).center()
    QTest.mouseClick(
        panel.tree.viewport(),
        Qt.MouseButton.LeftButton,
        pos=point,
    )
    app.processEvents()


def test_panel_starts_with_no_checked_dataset(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
) -> None:
    panel.set_discovery(discovery)

    assert panel.checked_dataset_ids() == ()
    assert "2 套完整可分析组合" in panel.summary_label.text()
    assert "1 套不完整或有歧义组合" in panel.summary_label.text()


def test_blocked_row_cannot_be_checked(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
) -> None:
    panel.set_discovery(discovery)
    blocked = panel.item_for_dataset("blocked")

    assert not bool(blocked.flags() & Qt.ItemFlag.ItemIsUserCheckable)
    assert blocked.checkState(panel.CHECK_COLUMN) is Qt.CheckState.Unchecked
    assert "有歧义" in blocked.text(panel.STATUS_COLUMN)
    assert ".tpr" in blocked.toolTip(panel.TPR_COLUMN)


def test_current_row_does_not_imply_batch_check(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
) -> None:
    panel.set_discovery(discovery)
    changed = QSignalSpy(panel.currentDatasetChanged)

    panel.set_current_dataset_id("ready-1")

    assert panel.current_dataset_id() == "ready-1"
    assert panel.checked_dataset_ids() == ()
    assert changed.count() == 1
    assert changed.at(0) == ["ready-1"]


@pytest.mark.parametrize(
    "column",
    (
        AnalysisDatasetPanel.NAME_COLUMN,
        AnalysisDatasetPanel.TPR_COLUMN,
        AnalysisDatasetPanel.TRAJECTORY_COLUMN,
    ),
)
def test_user_click_on_ready_row_only_changes_current_dataset(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    keep_qapplication_alive,
    column: int,
) -> None:
    panel.set_discovery(discovery)
    checked = QSignalSpy(panel.checkedDatasetIdsChanged)

    _click_cell(panel, "ready-1", column, keep_qapplication_alive)

    assert panel.current_dataset_id() == "ready-1"
    assert panel.checked_dataset_ids() == ()
    assert checked.count() == 0


def test_repeated_normal_cell_click_preserves_explicit_batch_selection(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    keep_qapplication_alive,
) -> None:
    panel.set_discovery(discovery)
    checked = QSignalSpy(panel.checkedDatasetIdsChanged)

    panel.item_for_dataset("ready-1").setCheckState(panel.CHECK_COLUMN, Qt.Checked)
    _click_cell(panel, "ready-2", panel.NAME_COLUMN, keep_qapplication_alive)
    _click_cell(panel, "ready-2", panel.TPR_COLUMN, keep_qapplication_alive)

    assert panel.current_dataset_id() == "ready-2"
    assert panel.checked_dataset_ids() == ("ready-1",)
    assert checked.count() == 1


def test_checkbox_click_can_cancel_without_changing_current_dataset(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    keep_qapplication_alive,
) -> None:
    panel.set_discovery(discovery)
    _click_cell(panel, "ready-1", panel.NAME_COLUMN, keep_qapplication_alive)
    panel.item_for_dataset("ready-1").setCheckState(panel.CHECK_COLUMN, Qt.Checked)

    _click_cell(panel, "ready-1", panel.CHECK_COLUMN, keep_qapplication_alive)

    assert panel.current_dataset_id() == "ready-1"
    assert panel.checked_dataset_ids() == ()

    _click_cell(panel, "ready-1", panel.NAME_COLUMN, keep_qapplication_alive)
    assert panel.checked_dataset_ids() == ()


def test_compact_columns_preserve_status_and_restore_all_details(
    panel: AnalysisDatasetPanel, discovery: AnalysisDatasetDiscovery, keep_qapplication_alive,
) -> None:
    panel.set_discovery(discovery)
    panel.resize(530, 360)
    panel.show()
    keep_qapplication_alive.processEvents()
    assert panel.show_all_columns.isVisible()
    assert not panel.tree.isColumnHidden(panel.STATUS_COLUMN)
    assert panel.tree.horizontalScrollBar().maximum() == 0
    assert all(panel.tree.isColumnHidden(column) for column in panel._DETAIL_COLUMNS)
    panel.show_all_columns.click()
    assert not any(panel.tree.isColumnHidden(column) for column in panel._DETAIL_COLUMNS)
    assert panel.current_dataset_id() is None and panel.checked_dataset_ids() == ()


def test_user_click_on_blocked_row_does_not_check_it(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    keep_qapplication_alive,
) -> None:
    panel.set_discovery(discovery)

    _click_cell(panel, "blocked", panel.NAME_COLUMN, keep_qapplication_alive)

    assert panel.current_dataset_id() == "blocked"
    assert panel.checked_dataset_ids() == ()


def test_check_signal_and_result_follow_visible_row_order(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
) -> None:
    panel.set_discovery(discovery)
    changed = QSignalSpy(panel.checkedDatasetIdsChanged)
    panel.item_for_dataset("ready-2").setCheckState(
        panel.CHECK_COLUMN, Qt.CheckState.Checked
    )
    panel.item_for_dataset("ready-1").setCheckState(
        panel.CHECK_COLUMN, Qt.CheckState.Checked
    )

    assert panel.checked_dataset_ids() == ("ready-1", "ready-2")
    assert changed.count() == 2
    assert changed.at(1) == [("ready-1", "ready-2")]


def test_output_preview_uses_ordered_unique_subdirectories(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    tmp_path: Path,
) -> None:
    panel.set_discovery(discovery)
    output_root = tmp_path / "batch results"
    panel.set_output_root(output_root)

    first = panel.output_subdirectory("ready-1")
    second = panel.output_subdirectory("ready-2")
    assert first == (output_root / "01_md").resolve()
    assert second == (output_root / "02_benchmark").resolve()
    assert panel.item_for_dataset("ready-1").text(panel.OUTPUT_COLUMN) == "01_md"
    assert panel.item_for_dataset("ready-1").toolTip(
        panel.OUTPUT_COLUMN
    ) == str(first)


def test_file_cells_show_root_relative_paths_and_absolute_tooltips(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
) -> None:
    panel.set_discovery(discovery)
    dataset = discovery.datasets[0]
    item = panel.item_for_dataset(dataset.dataset_id)

    assert item.text(panel.TPR_COLUMN) == "replica_1/md.tpr"
    assert item.text(panel.TRAJECTORY_COLUMN) == "replica_1/md.xtc"
    assert item.text(panel.COORDINATES_COLUMN) == "replica_1/md.gro"
    assert item.text(panel.ENERGY_COLUMN) == "replica_1/md.edr"
    assert item.text(panel.INDEX_COLUMN) == "replica_1/md.ndx"
    assert item.toolTip(panel.TPR_COLUMN) == str(dataset.inputs.topology.resolve())


def test_set_discovery_does_not_emit_check_signal_or_keep_old_checks(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
) -> None:
    panel.set_discovery(discovery)
    panel.item_for_dataset("ready-1").setCheckState(
        panel.CHECK_COLUMN, Qt.CheckState.Checked
    )
    changed = QSignalSpy(panel.checkedDatasetIdsChanged)

    panel.set_discovery(discovery)

    assert panel.checked_dataset_ids() == ()
    assert changed.count() == 0


def test_clear_and_unknown_dataset_contract(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    tmp_path: Path,
) -> None:
    panel.set_discovery(discovery)
    panel.set_current_dataset_id("ready-1")
    panel.set_output_root(tmp_path)
    panel.clear()

    assert panel.current_dataset_id() is None
    assert panel.checked_dataset_ids() == ()
    assert panel.output_subdirectory("ready-1") is None
    with pytest.raises(KeyError):
        panel.item_for_dataset("unknown")

    panel.set_current_dataset_id("unknown")
    assert panel.current_dataset_id() is None


def test_set_output_root_none_clears_output_previews(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    tmp_path: Path,
) -> None:
    panel.set_discovery(discovery)
    panel.set_output_root(tmp_path)

    panel.set_output_root(None)

    assert panel.output_subdirectory("ready-1") is None
    assert panel.item_for_dataset("ready-1").text(panel.OUTPUT_COLUMN) == ""


def test_output_preview_disambiguates_duplicate_casefolded_slugs(
    panel: AnalysisDatasetPanel,
    tmp_path: Path,
) -> None:
    discovery = AnalysisDatasetDiscovery(
        datasets=(
            _dataset(
                tmp_path,
                dataset_id="aaaaaaaa-first",
                prefix="Run",
                directory_name="replica_1",
            ),
            _dataset(
                tmp_path,
                dataset_id="bbbbbbbb-second",
                prefix="run",
                directory_name="replica_2",
            ),
        ),
        selected_roots=(str(tmp_path.resolve()),),
        scan_summary={},
    )
    panel.set_discovery(discovery)
    root = tmp_path / "results"
    panel.set_output_root(root)

    outputs = tuple(
        panel.output_subdirectory(dataset.dataset_id)
        for dataset in discovery.datasets
    )
    assert all(output is not None for output in outputs)
    assert len({output.name.casefold() for output in outputs if output}) == 2
    assert outputs[0].name.startswith("01_")
    assert outputs[1].name.startswith("02_")


def test_output_preview_resolves_to_a_child_of_output_root(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    tmp_path: Path,
) -> None:
    panel.set_discovery(discovery)
    root = (tmp_path / "results").resolve()
    panel.set_output_root(root)

    for dataset in discovery.datasets:
        output = panel.output_subdirectory(dataset.dataset_id)
        assert output is not None
        assert output.parent == root
        assert output.is_relative_to(root)


def test_existing_symlink_escape_is_rejected(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    tmp_path: Path,
) -> None:
    panel.set_discovery(discovery)
    root = tmp_path / "results"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "01_md"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    panel.set_output_root(root)

    assert panel.output_subdirectory("ready-1") is None
    item = panel.item_for_dataset("ready-1")
    assert "不安全输出路径" in item.text(panel.OUTPUT_COLUMN)
    assert "总输出目录" in item.toolTip(panel.OUTPUT_COLUMN)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction contract")
def test_existing_junction_escape_is_rejected(
    panel: AnalysisDatasetPanel,
    discovery: AnalysisDatasetDiscovery,
    tmp_path: Path,
) -> None:
    panel.set_discovery(discovery)
    root = tmp_path / "junction-results"
    root.mkdir()
    outside = tmp_path / "junction-outside"
    outside.mkdir()
    junction = root / "01_md"
    command = [
        os.environ.get("COMSPEC", "cmd.exe"),
        "/d",
        "/c",
        "mklink",
        "/J",
        str(junction),
        str(outside),
    ]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0 or not junction.exists():
        pytest.skip(
            "junction creation is unavailable: "
            + (completed.stderr or completed.stdout).strip()
        )

    try:
        panel.set_output_root(root)

        assert panel.output_subdirectory("ready-1") is None
        item = panel.item_for_dataset("ready-1")
        assert "不安全输出路径" in item.text(panel.OUTPUT_COLUMN)
        assert "链接" in item.toolTip(panel.OUTPUT_COLUMN)
    finally:
        if junction.exists():
            os.rmdir(junction)
