"""Qt-only selected-residue catalog and request-state panel."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .safe_inputs import WheelSafeComboBox, WheelSafeDoubleSpinBox, WheelSafeSpinBox

from analysis.residue_dynamics import ReferenceFrameRequest
from analysis.residue_selection import (
    MAX_SELECTED_RESIDUES,
    ResidueCatalog,
    ResidueCatalogEntry,
    ResidueSelectionResolution,
    parse_residue_expression,
)
from analysis.vmd_residue_focus import FocusGroup, ResidueFocusRequest


_FOCUS_COLOR_IDS = (
    1, 4, 7, 10, 11, 3, 9, 12, 22, 23, 27, 28, 29, 30, 31,
    0, 2, 5, 6, 8, 13, 14, 15, 16, 17, 18, 19, 20, 21, 24, 25, 26,
)


@dataclass(frozen=True)
class ResidueFocusDraft:
    """Immutable editable state saved independently for one dataset."""

    table_checked_keys: tuple[str, ...] = ()
    manual_expression: str = ""
    reference_mode: str = "first"
    reference_frame: int = 1
    reference_time_ns: float = 0.0
    analyze_interactions: bool = False


@dataclass(frozen=True)
class ResidueFocusSelection:
    """Immutable request copied from the panel on the GUI thread."""

    entries: tuple[ResidueCatalogEntry, ...]
    focus: ResidueFocusRequest | None
    reference: ReferenceFrameRequest
    errors: tuple[str, ...]
    analyze_interactions: bool = False


class ResidueFocusPanel(QWidget):
    """Own residue selection/reference state and expose frozen snapshots."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._catalog: ResidueCatalog | None = None
        self._entries_by_key: dict[str, ResidueCatalogEntry] = {}
        self._items_by_key: dict[str, QTreeWidgetItem] = {}
        self._table_checked_keys: set[str] = set()
        self._manual_keys: set[str] = set()
        self._manual_resolution = ResidueSelectionResolution((), ())
        self._syncing_items = False
        self._busy = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        group = QGroupBox("氨基酸列表与参考设置")
        group.setCheckable(True)
        group.setChecked(True)
        group.setToolTip("取消标题前的勾选可收起本面板；选择内容会保留。")
        group_layout = QVBoxLayout(group)
        content = QWidget(group)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        group_layout.addWidget(content)
        group.toggled.connect(content.setVisible)
        self.focus_group = group
        self.focus_content = content

        self.catalog_status = QLabel("尚未读取 TPR 残基目录。")
        self.catalog_status.setObjectName("Hint")
        self.catalog_status.setWordWrap(True)
        layout.addWidget(self.catalog_status)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索链、残基名、残基号或内部编号")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._apply_search_filter)
        layout.addWidget(self.search_input)

        self.residue_table = QTreeWidget()
        self.residue_table.setColumnCount(5)
        self.residue_table.setHeaderLabels(
            ("选择", "链 / segment", "残基名", "残基号", "内部编号")
        )
        self.residue_table.setRootIsDecorated(False)
        self.residue_table.setAlternatingRowColors(True)
        self.residue_table.setMinimumHeight(150)
        self.residue_table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.residue_table)
        # Stable aliases make the small widget easy to embed and test.
        self.table = self.residue_table

        manual_row = QHBoxLayout()
        manual_row.addWidget(QLabel("手工选择"))
        self.manual_input = QLineEdit()
        self.manual_input.setPlaceholderText("例如 A:45,67-72; B:101")
        self.manual_input.setClearButtonEnabled(True)
        self.manual_input.textChanged.connect(self._on_manual_changed)
        manual_row.addWidget(self.manual_input, 1)
        layout.addLayout(manual_row)

        self.validation_label = QLabel("请先加载 TPR 残基目录。")
        self.validation_label.setObjectName("Hint")
        self.validation_label.setWordWrap(True)
        layout.addWidget(self.validation_label)

        options = QFormLayout()
        reference_widget = QWidget()
        reference_layout = QGridLayout(reference_widget)
        reference_layout.setContentsMargins(0, 0, 0, 0)
        reference_layout.setHorizontalSpacing(6)
        self.reference_mode = WheelSafeComboBox()
        self.reference_mode.addItem("第一帧", "first")
        self.reference_mode.addItem("帧编号（从 1 开始）", "frame")
        self.reference_mode.addItem("时间（ns，映射到最近帧）", "time_ns")
        self.reference_combo = self.reference_mode
        self.reference_frame = WheelSafeSpinBox()
        self.reference_frame.setRange(1, 999_999_999)
        self.reference_frame.setValue(1)
        self.reference_frame.setPrefix("第 ")
        self.reference_frame.setSuffix(" 帧")
        self.reference_time = WheelSafeDoubleSpinBox()
        self.reference_time.setRange(0.0, 1_000_000_000.0)
        self.reference_time.setDecimals(6)
        self.reference_time.setSuffix(" ns")
        self.reference_frame_spin = self.reference_frame
        self.reference_time_spin = self.reference_time
        reference_layout.addWidget(self.reference_mode, 0, 0)
        reference_layout.addWidget(self.reference_frame, 0, 1)
        reference_layout.addWidget(self.reference_time, 0, 2)
        reference_layout.setColumnStretch(2, 1)
        options.addRow("参考构象", reference_widget)
        layout.addLayout(options)

        self.interaction_checkbox = QCheckBox(
            "分析所选氨基酸之间的距离、接触和氢键"
        )
        self.interaction_checkbox.setChecked(False)
        self.interaction_checkbox.setToolTip(
            "默认关闭；开启后只计算当前明确选择的氨基酸两两之间的相互作用。"
        )
        layout.addWidget(self.interaction_checkbox)

        self.resolved_reference_label = QLabel(
            "实际参考帧会在数值分析开始前从完整轨迹时间轴解析。"
        )
        self.resolved_reference_label.setObjectName("Hint")
        self.resolved_reference_label.setWordWrap(True)
        layout.addWidget(self.resolved_reference_label)

        outer.addWidget(group)

        self.reference_mode.currentIndexChanged.connect(self._reference_mode_changed)
        self._reference_mode_changed()
        self._update_control_state()

    @property
    def catalog(self) -> ResidueCatalog | None:
        return self._catalog

    def set_catalog(self, catalog: ResidueCatalog) -> None:
        if not isinstance(catalog, ResidueCatalog):
            raise TypeError("catalog must be a ResidueCatalog")
        self._catalog = catalog
        self._entries_by_key = {
            entry.key: entry
            for entry in sorted(catalog.entries, key=lambda item: item.residue_index)
        }
        self._table_checked_keys.clear()
        self._manual_keys.clear()
        self._manual_resolution = ResidueSelectionResolution((), ())
        self.manual_input.clear()
        self.search_input.clear()
        self._syncing_items = True
        try:
            self.residue_table.clear()
            self._items_by_key.clear()
            for entry in self._entries_by_key.values():
                insertion = entry.insertion_code.strip()
                item = QTreeWidgetItem(
                    (
                        "",
                        entry.chain_label,
                        entry.resname,
                        f"{entry.resid}{insertion}",
                        str(entry.residue_index),
                    )
                )
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(0, Qt.Unchecked)
                item.setData(0, Qt.UserRole, entry.key)
                self.residue_table.addTopLevelItem(item)
                self._items_by_key[entry.key] = item
        finally:
            self._syncing_items = False
        self.residue_table.resizeColumnToContents(0)
        self.residue_table.resizeColumnToContents(1)
        if catalog.entries:
            source = catalog.chain_source or "unknown"
            self.catalog_status.setText(
                f"已从 TPR 读取 {len(catalog.entries)} 个蛋白残基；"
                f"System 原子数 {catalog.topology_atom_count}；链来源 {source}。"
            )
        else:
            self.catalog_status.setText(
                catalog.warning or "TPR 中未检测到可选择的蛋白残基。"
            )
        self.catalog_status.setToolTip(catalog.warning or "")
        self._update_control_state()

    def clear_catalog(self) -> None:
        self._catalog = None
        self._entries_by_key.clear()
        self._items_by_key.clear()
        self._table_checked_keys.clear()
        self._manual_keys.clear()
        self._manual_resolution = ResidueSelectionResolution((), ())
        self._syncing_items = True
        try:
            self.residue_table.clear()
            self.manual_input.clear()
            self.search_input.clear()
            self.reference_mode.setCurrentIndex(0)
            self.reference_frame.setValue(1)
            self.reference_time.setValue(0.0)
            self.interaction_checkbox.setChecked(False)
        finally:
            self._syncing_items = False
        self.catalog_status.setText("尚未读取 TPR 残基目录。")
        self.resolved_reference_label.setText(
            "实际参考帧会在数值分析开始前从完整轨迹时间轴解析。"
        )
        self._update_control_state()

    def set_checked_keys(self, keys: tuple[str, ...] | list[str]) -> None:
        self._table_checked_keys = {
            str(key) for key in keys if str(key) in self._entries_by_key
        }
        self._sync_item_checks()
        self._update_control_state()

    def checked_keys(self) -> tuple[str, ...]:
        return tuple(
            entry.key
            for entry in self._ordered_entries(self._table_checked_keys)
        )

    def export_draft(self) -> ResidueFocusDraft:
        """Freeze only editable UI state, never catalog entries or atom indices."""

        return ResidueFocusDraft(
            table_checked_keys=tuple(sorted(self._table_checked_keys)),
            manual_expression=self.manual_input.text(),
            reference_mode=str(self.reference_mode.currentData() or "first"),
            reference_frame=int(self.reference_frame.value()),
            reference_time_ns=float(self.reference_time.value()),
            analyze_interactions=self.interaction_checkbox.isChecked(),
        )

    def restore_draft(self, draft: ResidueFocusDraft) -> tuple[str, ...]:
        """Restore a draft against the current catalog and report missing table keys."""

        if not isinstance(draft, ResidueFocusDraft):
            raise TypeError("draft must be a ResidueFocusDraft")
        if self._catalog is None:
            raise RuntimeError("a residue catalog must be loaded before restoring a draft")
        reference_index = self.reference_mode.findData(draft.reference_mode)
        if reference_index < 0:
            raise ValueError(f"unsupported reference mode: {draft.reference_mode!r}")

        available_keys = set(self._entries_by_key)
        missing_keys = tuple(
            key for key in draft.table_checked_keys if key not in available_keys
        )
        restored_table_keys = {
            key for key in draft.table_checked_keys if key in available_keys
        }
        manual_resolution = parse_residue_expression(
            draft.manual_expression,
            self._catalog,
        )

        blocked_widgets = (
            self.residue_table,
            self.manual_input,
            self.reference_mode,
            self.reference_frame,
            self.reference_time,
            self.interaction_checkbox,
        )
        blockers = [QSignalBlocker(widget) for widget in blocked_widgets]
        try:
            self._table_checked_keys = restored_table_keys
            self._manual_resolution = manual_resolution
            self._manual_keys = {
                entry.key for entry in manual_resolution.entries
            }
            self.manual_input.setText(draft.manual_expression)
            self._sync_item_checks()
            self.reference_mode.setCurrentIndex(reference_index)
            self.reference_frame.setValue(draft.reference_frame)
            self.reference_time.setValue(draft.reference_time_ns)
            self.interaction_checkbox.setChecked(draft.analyze_interactions)
            self._update_control_state()
        finally:
            for blocker in reversed(blockers):
                blocker.unblock()
        return missing_keys

    def snapshot(self, focus_mode: str = "context") -> ResidueFocusSelection:
        reference = self._reference_request()
        entries = self._selected_entries()
        errors = self._validation_errors(entries)
        focus: ResidueFocusRequest | None = None
        if entries and not errors:
            groups = tuple(
                FocusGroup(
                    entry.key,
                    _FOCUS_COLOR_IDS[position % len(_FOCUS_COLOR_IDS)],
                    tuple(entry.atom_indices),
                )
                for position, entry in enumerate(entries)
            )
            focus = ResidueFocusRequest(
                str(focus_mode or "context"),
                groups,
            )
        return ResidueFocusSelection(
            entries=entries,
            focus=focus,
            reference=reference,
            errors=errors,
            analyze_interactions=(
                len(entries) >= 2
                and not errors
                and self.interaction_checkbox.isChecked()
            ),
        )

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._update_control_state()

    def set_resolved_reference(self, resolved: object | None) -> None:
        if resolved is None:
            self.resolved_reference_label.setText(
                "实际参考帧会在数值分析开始前从完整轨迹时间轴解析。"
            )
            return
        if isinstance(resolved, dict):
            frame_number = resolved.get("frame_number")
            time_ps = resolved.get("time_ps")
            requested_mode = resolved.get("requested_mode")
            requested_value = resolved.get("requested_value")
            error_ps = resolved.get("mapping_error_ps", 0.0)
        else:
            frame_number = getattr(resolved, "frame_number", None)
            time_ps = getattr(resolved, "time_ps", None)
            requested_mode = getattr(resolved, "requested_mode", None)
            requested_value = getattr(resolved, "requested_value", None)
            error_ps = getattr(resolved, "mapping_error_ps", 0.0)
        try:
            time_ns = float(time_ps) / 1000.0
            error_ns = float(error_ps) / 1000.0
        except (TypeError, ValueError):
            self.resolved_reference_label.setText("实际参考帧信息不可用。")
            return
        request_text = {
            "first": "第一帧",
            "frame": f"帧编号 {requested_value:g}" if requested_value is not None else "帧编号",
            "time_ns": f"时间 {requested_value:g} ns" if requested_value is not None else "时间",
        }.get(str(requested_mode), str(requested_mode or "请求"))
        self.resolved_reference_label.setText(
            f"参考请求：{request_text}；实际：第 {int(frame_number)} 帧，"
            f"{time_ns:.6g} ns；映射误差 {error_ns:.6g} ns。"
        )

    def _ordered_entries(self, keys: set[str]) -> tuple[ResidueCatalogEntry, ...]:
        return tuple(
            sorted(
                (self._entries_by_key[key] for key in keys if key in self._entries_by_key),
                key=lambda entry: entry.residue_index,
            )
        )

    def _selected_entries(self) -> tuple[ResidueCatalogEntry, ...]:
        return self._ordered_entries(self._table_checked_keys | self._manual_keys)

    def _reference_request(self) -> ReferenceFrameRequest:
        mode = str(self.reference_mode.currentData() or "first")
        if mode == "frame":
            return ReferenceFrameRequest("frame", float(self.reference_frame.value()))
        if mode == "time_ns":
            return ReferenceFrameRequest("time_ns", float(self.reference_time.value()))
        return ReferenceFrameRequest("first", None)

    def _validation_errors(
        self,
        entries: tuple[ResidueCatalogEntry, ...] | None = None,
    ) -> tuple[str, ...]:
        if self._catalog is None:
            return ("请先加载 TPR 拓扑并读取蛋白残基目录。",)
        if not self._catalog.entries:
            return (
                self._catalog.warning or "TPR 中没有可选择的蛋白残基。",
            )
        errors = list(self._manual_resolution.errors)
        chosen = self._selected_entries() if entries is None else entries
        if len(chosen) > MAX_SELECTED_RESIDUES:
            errors.append(
                f"最多选择 {MAX_SELECTED_RESIDUES} 个残基；当前为 {len(chosen)} 个。"
            )
        return tuple(errors)

    def _on_manual_changed(self, _text: str = "") -> None:
        if self._catalog is None:
            self._manual_resolution = ResidueSelectionResolution((), ())
            self._manual_keys.clear()
        else:
            self._manual_resolution = parse_residue_expression(
                self.manual_input.text(), self._catalog
            )
            self._manual_keys = {
                entry.key for entry in self._manual_resolution.entries
            }
        self._sync_item_checks()
        self._update_control_state()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._syncing_items or column != 0:
            return
        key = str(item.data(0, Qt.UserRole) or "")
        if not key:
            return
        if item.checkState(0) == Qt.Checked:
            self._table_checked_keys.add(key)
        else:
            self._table_checked_keys.discard(key)
        self._sync_item_checks()
        self._update_control_state()

    def _sync_item_checks(self) -> None:
        union = self._table_checked_keys | self._manual_keys
        self._syncing_items = True
        try:
            for key, item in self._items_by_key.items():
                expected = Qt.Checked if key in union else Qt.Unchecked
                if item.checkState(0) != expected:
                    item.setCheckState(0, expected)
        finally:
            self._syncing_items = False

    def _apply_search_filter(self, text: str) -> None:
        query = str(text).strip().casefold()
        for key, item in self._items_by_key.items():
            entry = self._entries_by_key[key]
            haystack = " ".join(
                (
                    entry.chain_label,
                    entry.segid,
                    entry.chain_id,
                    entry.resname,
                    str(entry.resid),
                    str(entry.residue_index),
                    entry.key,
                )
            ).casefold()
            item.setHidden(bool(query and query not in haystack))

    def _reference_mode_changed(self, _index: int = 0) -> None:
        mode = str(self.reference_mode.currentData() or "first")
        enabled = not self._busy and self._catalog is not None
        self.reference_frame.setVisible(mode == "frame")
        self.reference_time.setVisible(mode == "time_ns")
        self.reference_frame.setEnabled(enabled and mode == "frame")
        self.reference_time.setEnabled(enabled and mode == "time_ns")

    def _update_control_state(self, _value: object = None) -> None:
        entries = self._selected_entries()
        errors = self._validation_errors(entries)
        catalog_ready = self._catalog is not None and bool(self._catalog.entries)
        controls_enabled = catalog_ready and not self._busy
        for widget in (
            self.search_input,
            self.residue_table,
            self.manual_input,
            self.reference_mode,
        ):
            widget.setEnabled(controls_enabled)
        self._reference_mode_changed()
        if len(entries) < 2:
            self.interaction_checkbox.setChecked(False)
        self.interaction_checkbox.setEnabled(
            controls_enabled and len(entries) >= 2 and not errors
        )
        if errors:
            self.validation_label.setObjectName("ErrorText")
            self.validation_label.setStyleSheet("color: #B42318; font-weight: 600;")
            self.validation_label.setText("\n".join(errors))
        elif entries:
            self.validation_label.setObjectName("SuccessText")
            self.validation_label.setStyleSheet("")
            self.validation_label.setText(
                f"已选择 {len(entries)} 个残基；表格与手工选择按唯一拓扑编号取并集。"
            )
        else:
            self.validation_label.setObjectName("Hint")
            self.validation_label.setStyleSheet("")
            self.validation_label.setText("请选择 1–50 个蛋白残基。")
        style = self.validation_label.style()
        style.unpolish(self.validation_label)
        style.polish(self.validation_label)

__all__ = ["ResidueFocusDraft", "ResidueFocusPanel", "ResidueFocusSelection"]
