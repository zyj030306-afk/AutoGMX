"""Select existing conformations from the current workflow or other projects."""

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .safe_inputs import WheelSafeComboBox
from workflow.errors import WorkflowError
from workflow.research_catalog import ConformationEntry, scan_conformations, verify_sampling_entry
from workflow.research_tasks import read_conformation


class _CatalogScan(QThread):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, roots, suffixes, parent):
        super().__init__(parent)
        self.roots, self.suffixes = roots, suffixes

    def run(self):
        try:
            self.loaded.emit(scan_conformations(self.roots, self.suffixes, self.isInterruptionRequested))
        except (OSError, RuntimeError) as exc:
            self.failed.emit(str(exc))


class ResearchCatalogDialog(QDialog):
    def __init__(self, settings, suffixes, current, output_dir, parent=None):
        super().__init__(parent)
        self.setWindowTitle("构象目录")
        self.resize(1000, 520)
        self.settings, self.suffixes = settings, suffixes
        self.current, self.output_dir = current, output_dir
        self.roots = settings.value("conformation_project_roots", [], type=list)
        self.external = {}
        self.project_entries = []
        self.entries = []
        self.worker = None
        self.close_after_scan = False
        self.binding = None
        layout = QVBoxLayout(self)
        buttons = QHBoxLayout()
        self.root_actions = []
        for label, action in (("添加项目结果目录…", self.add_root), ("移除目录记录…", self.remove_root),
                              ("导入构象文件…", self.add_files), ("刷新", self.refresh)):
            button = QPushButton(label)
            button.clicked.connect(action)
            buttons.addWidget(button)
            self.root_actions.append(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        filters = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("搜索项目、任务、方法或路径")
        self.filter_metric = WheelSafeComboBox()
        for label, metric in (("全部", ""), ("时间（ps）", "time"), ("帧号", "frame"),
                              ("簇编号", "cluster"), ("状态编号", "state"), ("对接排名", "rank"),
                              ("FEL/FES 能量（kJ/mol）", "energy"), ("对接得分（kcal/mol）", "affinity"),
                              ("QM/MM 量子能量（kJ/mol）", "quantum_energy")):
            self.filter_metric.addItem(label, metric)
        self.low, self.high = QLineEdit(), QLineEdit()
        for field, hint in ((self.low, "下限"), (self.high, "上限")):
            field.setPlaceholderText(hint)
            field.setMaximumWidth(100)
            field.textChanged.connect(self.show_entries)
        self.query.textChanged.connect(self.show_entries)
        self.filter_metric.currentIndexChanged.connect(self.show_entries)
        for widget in (self.query, self.filter_metric, self.low, self.high):
            filters.addWidget(widget)
        layout.addLayout(filters)
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(("来源", "构象", "方法", "帧", "时间（ps）", "簇", "状态", "排名", "能量 / 单位"))
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.cellDoubleClicked.connect(self.choose)
        layout.addWidget(self.table)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        controls = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        controls.button(QDialogButtonBox.Ok).setText("使用所选构象")
        controls.accepted.connect(self.choose)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)
        self.refresh()

    def add_root(self):
        folder = QFileDialog.getExistingDirectory(self, "选择科研结果或常规 MD 的项目目录", self.output_dir)
        if folder and folder not in self.roots:
            self.roots.append(folder)
            self.settings.setValue("conformation_project_roots", self.roots)
            self.refresh()

    def remove_root(self):
        if not self.roots:
            return
        folder, ok = QInputDialog.getItem(self, "移除目录记录", "目录", self.roots, 0, False)
        if ok:
            self.roots.remove(folder)
            self.settings.setValue("conformation_project_roots", self.roots)
            self.refresh()

    def add_files(self):
        patterns = " ".join(f"*{item}" for item in (*self.suffixes, ".json"))
        paths, _ = QFileDialog.getOpenFileNames(self, "选择已有坐标或构象清单", "", f"构象 ({patterns})")
        for raw in paths:
            path = Path(raw)
            self.external[raw] = ConformationEntry(raw, "手动导入", path.name, "")
        self.show_entries()

    def refresh(self):
        if self.worker:
            return
        roots = tuple(dict.fromkeys([*self.roots, *([self.output_dir] if self.output_dir else [])]))
        self.show_entries()
        if not roots:
            return
        self.status.setText("正在读取所选项目的构象清单…")
        for button in self.root_actions:
            button.setEnabled(False)
        self.worker = _CatalogScan(roots, self.suffixes, self)
        self.worker.loaded.connect(self._loaded)
        self.worker.failed.connect(self.status.setText)
        self.worker.finished.connect(self._scan_finished)
        self.worker.start()

    def _loaded(self, entries):
        self.project_entries = entries
        self.show_entries()

    def _scan_finished(self):
        self.worker.deleteLater()
        self.worker = None
        for button in self.root_actions:
            button.setEnabled(True)
        if self.close_after_scan:
            super().reject()

    def reject(self):
        if self.worker:
            self.close_after_scan = True
            self.worker.requestInterruption()
        else:
            super().reject()

    def show_entries(self):
        metric = self.filter_metric.currentData()
        self.low.setEnabled(bool(metric))
        self.high.setEnabled(bool(metric))
        try:
            from math import isfinite

            low, high = (float(edit.text().strip()) if edit.text().strip() and metric else None
                         for edit in (self.low, self.high))
            if any(value is not None and not isfinite(value) for value in (low, high)) or (
                low is not None and high is not None and low > high
            ):
                raise ValueError
        except ValueError:
            self.table.setRowCount(0)
            self.entries = []
            self.status.setText("请输入有效的数值区间。")
            return
        query = self.query.text().strip().casefold()
        all_entries = {row.binding: row for row in [*self.external.values(), *self.current, *self.project_entries]}
        self.entries = []
        for row in all_entries.values():
            if query and query not in f"{row.project} {row.name} {row.method} {row.binding}".casefold():
                continue
            if metric in {"energy", "affinity", "quantum_energy"}:
                kind, unit = {"energy": ("relative", "kJ/mol"), "affinity": ("affinity", "kcal/mol"),
                              "quantum_energy": ("quantum", "kJ/mol")}[metric]
                value = row.energy if (row.energy_kind, row.energy_unit) == (kind, unit) else None
            else:
                value = getattr(row, metric, None)
            if metric and (value is None or (low is not None and value < low) or (high is not None and value > high)):
                continue
            self.entries.append(row)
        self.table.setRowCount(len(self.entries))
        for index, row in enumerate(self.entries):
            energy = "" if row.energy is None else f"{row.energy:g} {row.energy_unit}".strip()
            if row.energy_kind == "quantum" and energy:
                energy = f"QM {energy}"
            for column, value in enumerate((row.project, row.name, row.method, row.frame, row.time, row.cluster, row.state, row.rank, energy)):
                item = QTableWidgetItem("" if value is None else f"{value:g}" if isinstance(value, float) else str(value))
                item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                item.setToolTip(row.binding)
                self.table.setItem(index, column, item)
        self.status.setText(f"{len(self.entries)} 个构象。选择后将核对清单与坐标。")

    def choose(self, *_):
        index = self.table.currentRow()
        if index < 0 or self.worker is not None:
            return
        entry = self.entries[index]
        if not entry.binding.startswith("@"):
            path = Path(entry.binding)
            try:
                if entry.source_manifest is not None:
                    verify_sampling_entry(entry, self.suffixes)
                elif path.suffix.casefold() == ".json":
                    read_conformation(path, self.suffixes)
                elif path.suffix.casefold() not in self.suffixes or not path.is_file() or not path.stat().st_size:
                    raise ValueError("所选坐标不存在或格式不兼容。")
            except (OSError, ValueError, KeyError, TypeError, WorkflowError) as exc:
                self.status.setText(str(exc))
                return
        self.binding = entry.binding
        self.accept()
