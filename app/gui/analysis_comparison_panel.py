"""Qt panel for selecting reference/comparator datasets for analysis comparison."""
from __future__ import annotations

from collections.abc import Iterable
import json
import re

try:
    from PySide6.QtCore import Qt, QSettings, Signal
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (
        QCheckBox, QColorDialog, QComboBox, QGroupBox, QHBoxLayout, QLabel,
        QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
    )
    from .safe_inputs import WheelSafeComboBox
except ImportError:  # pragma: no cover
    class AnalysisComparisonPanel:  # type: ignore[no-redef]
        """Qt-free import placeholder."""
        pass
else:
    from analysis.input_datasets import AnalysisDataset, DatasetStatus

    class AnalysisComparisonPanel(QWidget):
        """Independent reference/comparator/metric selection state machine."""

        COLORS_SETTINGS_KEY = "analysis/comparison_system_colors_v1"
        _HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
        _DEFAULT_COLORS = (
            "#0072B2",  # blue
            "#D55E00",  # vermilion
            "#009E73",  # green
            "#CC79A7",  # purple
            "#F0E442",  # yellow
            "#56B4E9",  # sky blue
        )

        referenceDatasetChanged = Signal(str)
        checkedComparatorIdsChanged = Signal(object)
        comparisonEnabledChanged = Signal(bool)
        metricsChanged = Signal(object)
        colorsChanged = Signal(object)
        runComparisonRequested = Signal()

        METRICS = (
            ("rmsd", "RMSD"),
            ("rmsf", "RMSF"),
            ("gyration", "Gyration"),
            ("sasa", "SASA"),
            ("hbond", "H-bond count"),
            ("distance_com", "Distance COM"),
            ("contacts_minimum_distance", "Contacts minimum distance"),
            ("contacts_contact_count", "Contacts contact count"),
        )

        def __init__(self, parent: QWidget | None = None) -> None:
            super().__init__(parent)
            self._datasets: tuple[AnalysisDataset, ...] = ()
            self._datasets_by_id: dict[str, AnalysisDataset] = {}
            self._checked_ids: tuple[str, ...] = ()
            self._reference_id = ""
            self._comparator_ids: tuple[str, ...] = ()
            self._manually_unchecked_ids: set[str] = set()
            self._available_before: set[str] = set()
            self._comparison_enabled = False
            self._updating = False
            self._system_colors: dict[str, str] = self._load_system_colors()
            self._selected_comparator_id = ""

            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            self.reason_label = QLabel("至少需要 2 个已勾选且就绪的数据集。")
            self.reason_label.setWordWrap(True)
            layout.addWidget(self.reason_label)

            ref_box = QGroupBox("参考体系（Reference）")
            ref_layout = QVBoxLayout(ref_box)
            self.reference_combo = WheelSafeComboBox()
            self.reference_combo.currentIndexChanged.connect(self._on_reference_changed)
            ref_layout.addWidget(self.reference_combo)
            self.reference_color_button = QPushButton("参考体系颜色")
            self.reference_color_button.clicked.connect(self._choose_reference_color)
            ref_layout.addWidget(self.reference_color_button)
            layout.addWidget(ref_box)

            cmp_box = QGroupBox("比较体系（Comparators）")
            cmp_layout = QVBoxLayout(cmp_box)
            self.comparator_list = QListWidget()
            self.comparator_list.setMaximumHeight(132)
            self.comparator_list.itemChanged.connect(self._on_comparator_item_changed)
            self.comparator_list.currentItemChanged.connect(self._on_comparator_current_item_changed)
            cmp_layout.addWidget(self.comparator_list)
            self.comparator_color_button = QPushButton("比较体系颜色")
            self.comparator_color_button.clicked.connect(self._choose_comparator_color)
            cmp_layout.addWidget(self.comparator_color_button)
            layout.addWidget(cmp_box)

            metric_box = QGroupBox("比较指标")
            metric_layout = QVBoxLayout(metric_box)
            self.metrics_list = QListWidget()
            self.metrics_list.setMaximumHeight(170)
            for key, label in self.METRICS:
                item = QListWidgetItem(label, self.metrics_list)
                item.setData(Qt.ItemDataRole.UserRole, key)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
            self.metrics_list.itemChanged.connect(self._on_metric_changed)
            metric_layout.addWidget(self.metrics_list)
            layout.addWidget(metric_box)

            self.auto_compare_checkbox = QCheckBox("自动比较")
            self.auto_compare_checkbox.setChecked(False)
            layout.addWidget(self.auto_compare_checkbox)
            self.run_comparison_button = QPushButton("立即运行比较")
            self.run_comparison_button.setObjectName("Primary")
            self.run_comparison_button.setEnabled(False)
            self.run_comparison_button.clicked.connect(self.runComparisonRequested.emit)
            layout.addWidget(self.run_comparison_button)
            self._refresh_widgets()

        def set_manual_run_available(self, available: bool) -> None:
            self.run_comparison_button.setEnabled(bool(available) and self._comparison_enabled)

        def set_datasets(self, datasets: Iterable[AnalysisDataset]) -> None:
            old = self._snapshot()
            self._datasets = tuple(datasets)
            self._datasets_by_id = {d.dataset_id: d for d in self._datasets}
            self._reconcile(old)

        def set_checked_dataset_ids(self, ids: Iterable[str]) -> None:
            old = self._snapshot()
            normalized: list[str] = []
            seen: set[str] = set()
            for value in ids:
                value = str(value)
                if value not in seen:
                    seen.add(value)
                    normalized.append(value)
            current = tuple(normalized)
            available_now = {i for i in current if self._is_ready(i)}
            self._manually_unchecked_ids.intersection_update(
                self._available_before & available_now
            )
            self._checked_ids = current
            self._reconcile(old)

        def set_reference_dataset_id(self, dataset_id: str) -> None:
            old = self._snapshot()
            available = self._available_ids()
            candidate = str(dataset_id or "")
            if candidate not in available:
                candidate = available[0] if available else ""
            if candidate != self._reference_id:
                previous = self._reference_id
                self._reference_id = candidate
                if (
                    previous and previous in available
                    and previous not in self._manually_unchecked_ids
                    and previous not in self._comparator_ids
                ):
                    # Keep comparator ordering stable: when the new reference
                    # was a comparator, put the old reference at that slot;
                    # otherwise append it after the existing user order.
                    try:
                        slot = self._comparator_ids.index(candidate)
                    except ValueError:
                        slot = len(self._comparator_ids)
                    values = list(self._comparator_ids)
                    values.insert(slot, previous)
                    self._comparator_ids = tuple(values)
            self._reconcile(old)

        def reference_dataset_id(self) -> str:
            return self._reference_id

        def checked_comparator_ids(self) -> tuple[str, ...]:
            return self._comparator_ids

        def comparison_enabled(self) -> bool:
            return self._comparison_enabled

        def system_colors(self) -> dict[str, str]:
            """Return validated colors keyed by stable dataset ID."""
            return dict(self._system_colors)

        def set_system_color(self, dataset_id: str, color: str) -> None:
            """Set one dataset color and emit exactly once if it changed."""
            dataset_id = str(dataset_id or "")
            if not dataset_id:
                raise ValueError("dataset ID is required for a system color")
            if not isinstance(color, str) or self._HEX_COLOR.fullmatch(color) is None:
                raise ValueError("system color must be exactly #RRGGBB")
            normalized = color.upper()
            if self._system_colors.get(dataset_id) == normalized:
                return
            self._system_colors[dataset_id] = normalized
            self._save_system_colors()
            self._refresh_color_buttons()
            self.colorsChanged.emit(dict(self._system_colors))

        def _load_system_colors(self) -> dict[str, str]:
            raw = QSettings("AutoGMX", "AutoGMX").value(self.COLORS_SETTINGS_KEY, "{}")
            if not isinstance(raw, str):
                return {}
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError):
                return {}
            if not isinstance(payload, dict):
                return {}
            return {
                str(dataset_id): str(color).upper()
                for dataset_id, color in payload.items()
                if isinstance(dataset_id, str)
                and isinstance(color, str)
                and self._HEX_COLOR.fullmatch(color) is not None
            }

        def _save_system_colors(self) -> None:
            settings = QSettings("AutoGMX", "AutoGMX")
            settings.setValue(
                self.COLORS_SETTINGS_KEY,
                json.dumps(self._system_colors, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
            )
            settings.sync()

        def _ensure_system_colors(self, dataset_ids: Iterable[str]) -> None:
            changed = False
            for index, dataset_id in enumerate(dataset_ids):
                dataset_id = str(dataset_id)
                if dataset_id not in self._system_colors:
                    self._system_colors[dataset_id] = self._DEFAULT_COLORS[index % len(self._DEFAULT_COLORS)]
                    changed = True
            if changed:
                self._save_system_colors()

        def _color_for(self, dataset_id: str) -> str:
            self._ensure_system_colors((dataset_id,))
            return self._system_colors[dataset_id]

        def _set_button_color(self, button: QPushButton, color: str, label: str) -> None:
            button.setText(f"{label}  {color}")
            button.setStyleSheet(
                "QPushButton { background-color: %s; color: %s; }" % (
                    color, "#000000" if QColor(color).lightness() > 150 else "#FFFFFF",
                )
            )

        def _refresh_color_buttons(self) -> None:
            reference = self._reference_id
            if reference:
                self._set_button_color(
                    self.reference_color_button, self._color_for(reference), "参考体系颜色",
                )
            else:
                self.reference_color_button.setText("参考体系颜色")
                self.reference_color_button.setStyleSheet("")
            comparator = self._selected_comparator_id
            if comparator not in self._comparator_ids:
                comparator = self._comparator_ids[0] if self._comparator_ids else ""
                self._selected_comparator_id = comparator
            if comparator:
                self._set_button_color(
                    self.comparator_color_button, self._color_for(comparator), "比较体系颜色",
                )
                self.comparator_color_button.setEnabled(True)
            else:
                self.comparator_color_button.setText("比较体系颜色")
                self.comparator_color_button.setStyleSheet("")
                self.comparator_color_button.setEnabled(False)

        def _choose_color(self, dataset_id: str, title: str) -> None:
            if not dataset_id:
                return
            current = QColor(self._color_for(dataset_id))
            color = QColorDialog.getColor(current, self, title)
            if color.isValid():
                self.set_system_color(dataset_id, color.name().upper())

        def _choose_reference_color(self) -> None:
            self._choose_color(self._reference_id, "选择参考体系颜色")

        def _choose_comparator_color(self) -> None:
            self._choose_color(self._selected_comparator_id, "选择比较体系颜色")

        def selected_metrics(self) -> tuple[str, ...]:
            return tuple(
                str(self.metrics_list.item(row).data(Qt.ItemDataRole.UserRole))
                for row in range(self.metrics_list.count())
                if self.metrics_list.item(row).checkState() is Qt.CheckState.Checked
            )

        def _snapshot(self) -> tuple[str, tuple[str, ...], bool, tuple[str, ...]]:
            return (
                self._reference_id, self._comparator_ids,
                self._comparison_enabled, self.selected_metrics(),
            )

        def _is_ready(self, dataset_id: str) -> bool:
            dataset = self._datasets_by_id.get(dataset_id)
            return dataset is not None and dataset.status is DatasetStatus.READY

        def _available_ids(self) -> tuple[str, ...]:
            checked = set(self._checked_ids)
            return tuple(
                d.dataset_id for d in self._datasets
                if d.dataset_id in checked and d.selectable
            )

        def _reconcile(self, old=None) -> None:
            old = self._snapshot() if old is None else old
            available = self._available_ids()
            available_set = set(available)
            self._manually_unchecked_ids.intersection_update(available_set)
            if self._reference_id not in available_set:
                self._reference_id = available[0] if available else ""
            desired = [
                value for value in self._comparator_ids
                if value in available_set and value != self._reference_id
            ]
            existing = set(desired)
            for value in available:
                if (
                    value != self._reference_id and value not in existing
                    and value not in self._manually_unchecked_ids
                ):
                    desired.append(value)
                    existing.add(value)
            self._comparator_ids = tuple(desired)
            self._ensure_system_colors(available)
            if self._selected_comparator_id not in self._comparator_ids:
                self._selected_comparator_id = self._comparator_ids[0] if self._comparator_ids else ""
            self._available_before = available_set
            self._refresh_widgets()
            self._emit_changes(old)

        def _refresh_widgets(self) -> None:
            self._updating = True
            try:
                self.reference_combo.blockSignals(True)
                self.reference_combo.clear()
                for dataset_id in self._available_ids():
                    d = self._datasets_by_id[dataset_id]
                    self.reference_combo.addItem(d.label, dataset_id)
                index = self.reference_combo.findData(self._reference_id)
                self.reference_combo.setCurrentIndex(index if index >= 0 else -1)
                self.reference_combo.blockSignals(False)

                self.comparator_list.blockSignals(True)
                self.comparator_list.clear()
                # Keep every eligible non-reference dataset visible so a user
                # can explicitly re-check one they previously unchecked.
                available_nonref = [
                    value for value in self._available_ids()
                    if value != self._reference_id
                ]
                ordered_ids = list(self._comparator_ids) + [
                    value for value in available_nonref
                    if value not in self._comparator_ids
                ]
                for dataset_id in ordered_ids:
                    if dataset_id == self._reference_id:
                        continue
                    item = QListWidgetItem(
                        self._datasets_by_id[dataset_id].label,
                        self.comparator_list,
                    )
                    item.setData(Qt.ItemDataRole.UserRole, dataset_id)
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(
                        Qt.CheckState.Checked
                        if dataset_id in self._comparator_ids
                        else Qt.CheckState.Unchecked
                    )
                selected_index = next(
                    (i for i in range(self.comparator_list.count())
                     if self.comparator_list.item(i).data(Qt.ItemDataRole.UserRole) == self._selected_comparator_id),
                    -1,
                )
                self.comparator_list.setCurrentRow(selected_index)
                self.comparator_list.blockSignals(False)
                self._refresh_color_buttons()

                self._comparison_enabled = (
                    len(self._available_ids()) >= 2
                    and bool(self._reference_id)
                    and bool(self._comparator_ids)
                    and bool(self.selected_metrics())
                )
                if self._comparison_enabled:
                    message = "比较已就绪。"
                elif len(self._available_ids()) < 2:
                    message = "至少需要 2 个已勾选且就绪的数据集。"
                elif not self._comparator_ids:
                    message = "请至少选择一个 Comparator。"
                elif not self.selected_metrics():
                    message = "请至少选择一个指标。"
                else:  # defensive fallback for inconsistent external models
                    message = "比较暂不可用。"
                self.reason_label.setText(message)
            finally:
                self._updating = False

        def _emit_changes(self, old) -> None:
            old_ref, old_cmp, old_enabled, old_metrics = old
            metrics = self.selected_metrics()
            if old_ref != self._reference_id:
                self.referenceDatasetChanged.emit(self._reference_id)
            if old_cmp != self._comparator_ids:
                self.checkedComparatorIdsChanged.emit(tuple(self._comparator_ids))
            if old_enabled != self._comparison_enabled:
                self.comparisonEnabledChanged.emit(self._comparison_enabled)
            if old_metrics != metrics:
                self.metricsChanged.emit(tuple(metrics))

        def _on_reference_changed(self, index: int) -> None:
            if not self._updating and index >= 0:
                self.set_reference_dataset_id(
                    str(self.reference_combo.itemData(index) or "")
                )

        def _on_comparator_item_changed(self, item: QListWidgetItem) -> None:
            if self._updating:
                return
            old = self._snapshot()
            dataset_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
            if item.checkState() is Qt.CheckState.Checked:
                self._manually_unchecked_ids.discard(dataset_id)
                if dataset_id != self._reference_id and dataset_id not in self._comparator_ids:
                    self._comparator_ids = self._comparator_ids + (dataset_id,)
            else:
                self._manually_unchecked_ids.add(dataset_id)
                self._comparator_ids = tuple(
                    value for value in self._comparator_ids if value != dataset_id
                )
            self._refresh_widgets()
            self._emit_changes(old)

        def _on_comparator_current_item_changed(self, current, _previous) -> None:
            if self._updating or current is None:
                return
            dataset_id = str(current.data(Qt.ItemDataRole.UserRole) or "")
            if dataset_id in self._comparator_ids:
                self._selected_comparator_id = dataset_id
                self._refresh_color_buttons()

        def _on_metric_changed(self, _item: QListWidgetItem) -> None:
            if self._updating:
                return
            # The item has already changed, so one signal with the new tuple is
            # emitted.  Recompute enabled state without touching selection state.
            old_enabled = self._comparison_enabled
            metrics = self.selected_metrics()
            self._refresh_widgets()
            self.metricsChanged.emit(tuple(metrics))
            if old_enabled != self._comparison_enabled:
                self.comparisonEnabledChanged.emit(self._comparison_enabled)


__all__ = ["AnalysisComparisonPanel"]
