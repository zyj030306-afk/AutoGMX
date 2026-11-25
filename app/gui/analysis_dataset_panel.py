"""Qt table for selecting independent GROMACS analysis datasets."""

from __future__ import annotations

from pathlib import Path
import stat

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QHeaderView,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from analysis.input_datasets import (
    AnalysisDataset,
    AnalysisDatasetDiscovery,
    DatasetStatus,
    unique_output_slugs,
)


class AnalysisDatasetPanel(QWidget):
    """Show discovered datasets without conflating row focus and batch checks."""

    currentDatasetChanged = Signal(str)
    checkedDatasetIdsChanged = Signal(object)

    CHECK_COLUMN = 0
    NAME_COLUMN = 1
    TPR_COLUMN = 2
    TRAJECTORY_COLUMN = 3
    COORDINATES_COLUMN = 4
    ENERGY_COLUMN = 5
    INDEX_COLUMN = 6
    STATUS_COLUMN = 7
    OUTPUT_COLUMN = 8

    _FILE_COLUMNS = (
        (TPR_COLUMN, "topology", "TPR"),
        (TRAJECTORY_COLUMN, "trajectory", "轨迹"),
        (COORDINATES_COLUMN, "coordinates", "坐标"),
        (ENERGY_COLUMN, "energy", "EDR"),
        (INDEX_COLUMN, "index", "NDX"),
    )
    _DETAIL_COLUMNS = (COORDINATES_COLUMN, ENERGY_COLUMN, INDEX_COLUMN, OUTPUT_COLUMN)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._discovery: AnalysisDatasetDiscovery | None = None
        self._datasets_by_id: dict[str, AnalysisDataset] = {}
        self._items_by_id: dict[str, QTreeWidgetItem] = {}
        self._output_root: Path | None = None
        self._output_directories: dict[str, Path] = {}
        self._output_names: dict[str, str] = {}
        self._rows_loaded = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.summary_label = QLabel("尚未导入分析数据。请选择项目文件夹，或手动添加 TPR 和轨迹。")
        self.summary_label.setObjectName("Hint")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)
        self.show_all_columns = QCheckBox("显示全部文件列")
        self.show_all_columns.toggled.connect(self._update_column_visibility)
        layout.addWidget(self.show_all_columns)

        self.tree = QTreeWidget()
        self.tree.setObjectName("AnalysisDatasetTree")
        self.tree.setColumnCount(9)
        self.tree.setHeaderLabels(
            (
                "批量",
                "组合名称",
                "TPR",
                "轨迹",
                "GRO/PDB",
                "EDR",
                "NDX",
                "状态",
                "输出子目录",
            )
        )
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.setSortingEnabled(False)
        self.tree.setTextElideMode(Qt.ElideMiddle)
        header = self.tree.header()
        header.setResizeContentsPrecision(64)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(self.CHECK_COLUMN, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(
            self.NAME_COLUMN, QHeaderView.ResizeMode.Interactive
        )
        header.setSectionResizeMode(
            self.STATUS_COLUMN, QHeaderView.ResizeMode.Stretch
        )
        header.setSectionResizeMode(
            self.OUTPUT_COLUMN, QHeaderView.ResizeMode.Interactive
        )
        self.tree.setColumnWidth(self.NAME_COLUMN, 130)
        for column, _attribute, _kind in self._FILE_COLUMNS:
            self.tree.setColumnWidth(column, 74)
        self.tree.setColumnWidth(self.OUTPUT_COLUMN, 105)
        self.tree.currentItemChanged.connect(self._on_current_item_changed)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.setContextMenuPolicy(Qt.ActionsContextMenu)
        copy_path = self.tree.addAction("复制当前列路径")
        copy_path.triggered.connect(self._copy_current_path)
        layout.addWidget(self.tree)
        self._update_column_visibility()

    def _copy_current_path(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            return
        column = self.tree.currentColumn()
        path_columns = {self.NAME_COLUMN, self.OUTPUT_COLUMN, *(c for c, _attribute, _kind in self._FILE_COLUMNS)}
        value = item.toolTip(column) if column in path_columns else item.toolTip(self.NAME_COLUMN)
        if value:
            QApplication.clipboard().setText(value)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_column_visibility()

    def _update_column_visibility(self) -> None:
        compact = self.width() < 740
        self.show_all_columns.setVisible(compact)
        hide_details = compact and not self.show_all_columns.isChecked()
        for column in self._DETAIL_COLUMNS:
            self.tree.setColumnHidden(column, hide_details)

    def set_discovery(self, discovery: AnalysisDatasetDiscovery) -> None:
        """Replace rows; complete datasets deliberately remain unchecked."""
        self.begin_discovery(discovery)
        self.append_discovery_rows(len(discovery.datasets))

    def begin_discovery(self, discovery: AnalysisDatasetDiscovery) -> None:
        """Replace the discovery and reset the view for incremental insertion."""
        previous = self.tree.blockSignals(True)
        try:
            self.tree.clear()
            self._items_by_id.clear()
            self._datasets_by_id.clear()
            self._output_directories.clear()
            self._discovery = discovery
            self._rows_loaded = 0
            slugs = unique_output_slugs(discovery.datasets)
            self._output_names = {
                item.dataset_id: f"{row:02d}_{slugs[item.dataset_id]}"
                for row, item in enumerate(discovery.datasets, start=1)
            }
            self.summary_label.setText(
                f"发现 {discovery.ready_count} 套完整可分析组合，"
                f"{discovery.blocked_count} 套不完整或有歧义组合"
            )
        finally:
            self.tree.blockSignals(previous)

    def append_discovery_rows(self, limit: int) -> bool:
        """Insert at most *limit* rows. Return true when the view is complete."""
        if self._discovery is None:
            return True
        datasets = self._discovery.datasets
        stop = min(self._rows_loaded + limit, len(datasets))
        previous = self.tree.blockSignals(True)
        try:
            for dataset in datasets[self._rows_loaded:stop]:
                self._append_dataset(dataset)
                self._update_output_preview(dataset.dataset_id)
            self._rows_loaded = stop
        finally:
            self.tree.blockSignals(previous)
        return stop == len(datasets)

    def clear(self) -> None:
        """Remove discovery rows and their transient selection/output state."""
        old_current = self.current_dataset_id()
        old_checked = self.checked_dataset_ids()
        previous = self.tree.blockSignals(True)
        try:
            self.tree.clear()
            self._discovery = None
            self._datasets_by_id.clear()
            self._items_by_id.clear()
            self._output_directories.clear()
            self._output_names.clear()
            self._rows_loaded = 0
            self.summary_label.setText("尚未导入分析数据。请选择项目文件夹，或手动添加 TPR 和轨迹。")
        finally:
            self.tree.blockSignals(previous)
        if old_current is not None:
            self.currentDatasetChanged.emit("")
        if old_checked:
            self.checkedDatasetIdsChanged.emit(())

    def current_dataset_id(self) -> str | None:
        item = self.tree.currentItem()
        if item is None:
            return None
        dataset_id = item.data(self.CHECK_COLUMN, Qt.ItemDataRole.UserRole)
        if not isinstance(dataset_id, str) or dataset_id not in self._items_by_id:
            return None
        return dataset_id

    def set_current_dataset_id(self, dataset_id: str | None) -> None:
        item = self._items_by_id.get(dataset_id) if dataset_id is not None else None
        if item is None:
            self.tree.clearSelection()
            self.tree.setCurrentItem(None)
            return
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)

    def checked_dataset_ids(self) -> tuple[str, ...]:
        checked: list[str] = []
        for row in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(row)
            dataset_id = item.data(self.CHECK_COLUMN, Qt.ItemDataRole.UserRole)
            dataset = self._datasets_by_id.get(dataset_id)
            if (
                dataset is not None
                and dataset.selectable
                and item.checkState(self.CHECK_COLUMN) is Qt.CheckState.Checked
            ):
                checked.append(dataset.dataset_id)
        return tuple(checked)

    def set_output_root(self, root: Path | None) -> None:
        self._output_root = (
            None if root is None else Path(root).expanduser().resolve()
        )
        self._refresh_output_previews()

    def output_subdirectory(self, dataset_id: str) -> Path | None:
        return self._output_directories.get(dataset_id)

    def item_for_dataset(self, dataset_id: str) -> QTreeWidgetItem:
        return self._items_by_id[dataset_id]

    def _append_dataset(self, dataset: AnalysisDataset) -> None:
        item = QTreeWidgetItem(self.tree)
        item.setData(
            self.CHECK_COLUMN, Qt.ItemDataRole.UserRole, dataset.dataset_id
        )
        item.setText(self.NAME_COLUMN, dataset.label)
        item.setToolTip(self.NAME_COLUMN, str(dataset.directory))
        item.setCheckState(self.CHECK_COLUMN, Qt.CheckState.Unchecked)

        flags = item.flags() | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if dataset.selectable:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        else:
            flags &= ~Qt.ItemFlag.ItemIsUserCheckable
        item.setFlags(flags)

        for column, attribute, candidate_kind in self._FILE_COLUMNS:
            paths = self._file_paths(dataset, attribute, candidate_kind)
            if not paths:
                item.setText(column, "—")
                continue
            item.setText(
                column,
                "; ".join(self._display_path(dataset, path) for path in paths),
            )
            item.setToolTip(
                column, "\n".join(str(path) for path in paths)
            )

        item.setText(self.STATUS_COLUMN, self._status_text(dataset))
        if dataset.reasons:
            item.setToolTip(self.STATUS_COLUMN, "\n".join(dataset.reasons))
        self._datasets_by_id[dataset.dataset_id] = dataset
        self._items_by_id[dataset.dataset_id] = item

    @staticmethod
    def _file_paths(
        dataset: AnalysisDataset,
        attribute: str,
        candidate_kind: str,
    ) -> tuple[Path, ...]:
        selected = getattr(dataset.inputs, attribute)
        if selected is not None:
            return (Path(selected),)
        paths = dataset.inputs.candidates.get(candidate_kind, ())
        return tuple(dict.fromkeys(Path(path) for path in paths))

    @staticmethod
    def _display_path(dataset: AnalysisDataset, path: Path) -> str:
        # Discovery already canonicalizes these paths. Display must not touch disk.
        try:
            return path.relative_to(dataset.source_root).as_posix()
        except ValueError:
            return str(path)

    @staticmethod
    def _status_text(dataset: AnalysisDataset) -> str:
        if dataset.status is DatasetStatus.READY:
            return "可分析"
        label = (
            "有歧义"
            if dataset.status is DatasetStatus.AMBIGUOUS
            else "不完整"
        )
        if not dataset.reasons:
            return label
        return f"{label}：{'；'.join(dataset.reasons)}"

    def _refresh_output_previews(self) -> None:
        self._output_directories.clear()
        previous = self.tree.blockSignals(True)
        try:
            for dataset_id in self._items_by_id:
                self._update_output_preview(dataset_id)
        finally:
            self.tree.blockSignals(previous)

    def _update_output_preview(self, dataset_id: str) -> None:
        item = self._items_by_id[dataset_id]
        if self._output_root is None:
            item.setText(self.OUTPUT_COLUMN, "")
            item.setToolTip(self.OUTPUT_COLUMN, "")
            return
        name = self._output_names[dataset_id]
        output, unsafe_reason = self._safe_output_subdirectory(name)
        if output is None:
            item.setText(self.OUTPUT_COLUMN, "不安全输出路径")
            item.setToolTip(self.OUTPUT_COLUMN, f"不安全输出路径：{unsafe_reason}")
            return
        self._output_directories[dataset_id] = output
        item.setText(self.OUTPUT_COLUMN, name)
        item.setToolTip(self.OUTPUT_COLUMN, str(output))

    def _safe_output_subdirectory(
        self, name: str
    ) -> tuple[Path | None, str | None]:
        """Resolve one preview without accepting a link-mediated escape."""
        if self._output_root is None:
            return None, "尚未选择总输出目录。"
        root = self._output_root.resolve()
        candidate = root / name
        if self._is_reparse_point(candidate):
            return (
                None,
                "候选子目录已经是符号链接、junction 或其他 reparse point。",
            )
        resolved = candidate.resolve()
        try:
            relative = resolved.relative_to(root)
        except ValueError:
            return None, f"解析后超出总输出目录 {root}。"
        if relative == Path("."):
            return None, "解析后等于总输出目录，不能作为独立组合子目录。"
        return resolved, None

    @staticmethod
    def _is_reparse_point(path: Path) -> bool:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        try:
            attributes = path.lstat().st_file_attributes
        except (AttributeError, OSError):
            return False
        flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        return bool(attributes & flag)

    def _on_current_item_changed(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        dataset_id = (
            current.data(self.CHECK_COLUMN, Qt.ItemDataRole.UserRole)
            if current is not None
            else ""
        )
        self.currentDatasetChanged.emit(
            dataset_id if isinstance(dataset_id, str) else ""
        )

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != self.CHECK_COLUMN:
            return
        dataset_id = item.data(self.CHECK_COLUMN, Qt.ItemDataRole.UserRole)
        dataset = self._datasets_by_id.get(dataset_id)
        if dataset is None:
            return
        if not dataset.selectable and (
            item.checkState(self.CHECK_COLUMN) is not Qt.CheckState.Unchecked
        ):
            previous = self.tree.blockSignals(True)
            try:
                item.setCheckState(self.CHECK_COLUMN, Qt.CheckState.Unchecked)
            finally:
                self.tree.blockSignals(previous)
            return
        if item.checkState(self.CHECK_COLUMN) is Qt.CheckState.Checked:
            # Explicitly checking a row also brings it into focus for per-dataset settings.
            if self.tree.currentItem() is item:
                self.currentDatasetChanged.emit(dataset_id)
            else:
                self.tree.setCurrentItem(item)
        self.checkedDatasetIdsChanged.emit(self.checked_dataset_ids())


__all__ = ["AnalysisDatasetPanel"]
