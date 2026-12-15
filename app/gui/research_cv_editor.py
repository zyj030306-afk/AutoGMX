"""Edit MetaD CV definitions and TMD target conditions."""

import json

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHeaderView, QHBoxLayout, QLabel, QLineEdit,
    QInputDialog, QPushButton, QTableWidget, QVBoxLayout,
)

from .safe_inputs import WheelSafeComboBox
from workflow.errors import ValidationError
from workflow.research_plumed import GROUP_CV_TYPES, METAD_CV_TYPES, validate_metad_cvs
from workflow.research_target_state import validate_target_conditions


_TITLES = {"distance": "原子间距离", "com_distance": "质心距离", "angle": "键角", "torsion": "二面角",
           "coordination": "平滑配位数", "linear": "线性组合"}


def _selection_text(value):
    return f"@{value}" if isinstance(value, str) else ", ".join(map(str, value)) if isinstance(value, list) else ""


def _parse_selection(text):
    if text.startswith("@"):
        return text[1:].strip()
    return [int(atom.strip()) for atom in text.split(",") if atom.strip()]


class ResearchCvEditor(QDialog):
    def __init__(self, method, values, parent=None):
        super().__init__(parent)
        self.method = method
        self.target = method == "tmd"
        self.values = None
        self.setWindowTitle("编辑目标状态条件" if self.target else "编辑集体变量（CV）")
        self.resize(850, 380)
        layout = QVBoxLayout(self)
        tip = QLabel("输入逗号分隔的全体系原子编号，或用 @组名引用 NDX 组。距离用 nm，角度用 rad。")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.table = QTableWidget(0, 9)
        limits = ("下限", "上限") if self.target else ("下壁", "上壁")
        self.table.setHorizontalHeaderLabels(("CV 类型", "原子或组 A", "组 B", "σ", *limits, "KAPPA", "R₀（nm）", "线性分量"))
        if self.target:
            for column in (3, 6):
                self.table.setColumnHidden(column, True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.table)
        if method in {"infrequent_metad", "bias_exchange_metad", "parallel_tempering_metad"}:
            for column in (4, 5, 6):
                self.table.setColumnHidden(column, True)
        actions = QHBoxLayout()
        self.add_button = QPushButton("添加条件" if self.target else "添加 CV")
        self.add_button.clicked.connect(lambda: self.add_row())
        remove = QPushButton("删除当前行")
        remove.clicked.connect(self.remove_row)
        actions.addWidget(self.add_button)
        actions.addWidget(remove)
        actions.addStretch()
        layout.addLayout(actions)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("应用")
        buttons.accepted.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.maximum = 8 if self.target or method == "bias_exchange_metad" else 4
        if values:
            self._validate(values)
        for item in values or [{}]:
            self.add_row(item)

    def _validate(self, values):
        if self.target:
            validate_target_conditions(values)
        else:
            validate_metad_cvs(values, self.method)

    def add_row(self, item=None):
        item = item or {}
        row = self.table.rowCount()
        if row >= self.maximum:
            return
        self.table.insertRow(row)
        kinds = WheelSafeComboBox()
        if self.target:
            kinds.addItem("TMD 参考 RMSD", "rmsd")
        for key, label in _TITLES.items():
            kinds.addItem(label, key)
        kinds.setCurrentIndex(kinds.findData(item.get("kind", "rmsd" if self.target else "distance")))
        self.table.setCellWidget(row, 0, kinds)
        first, second = item.get("groups", [item.get("atoms"), None])
        for column, value in enumerate((
            _selection_text(first), _selection_text(second),
            *(str(item[key]) if key in item else "" for key in ("sigma", "lower", "upper", "wall_kappa", "r0_nm")),
        ), 1):
            self.table.setCellWidget(row, column, QLineEdit(value))
        terms = QPushButton("编辑分量…")
        terms.setProperty("terms", json.dumps(item.get("terms", []), ensure_ascii=False, indent=2))
        terms.clicked.connect(lambda: self._edit_terms(terms))
        self.table.setCellWidget(row, 8, terms)
        self.table.setCurrentCell(row, 0)
        self.add_button.setEnabled(self.table.rowCount() < self.maximum)
        kinds.currentIndexChanged.connect(lambda: self._refresh_row(kinds))
        self._refresh_row(kinds)

    def _edit_terms(self, button):
        hint = '[{"kind":"distance","atoms":[1,2],"coefficient":1},{"kind":"distance","atoms":[3,4],"coefficient":-1}]'
        current = button.property("terms")
        text, ok = QInputDialog.getMultiLineText(self, "编辑线性分量", "输入 2–8 个同单位 CV 及其非零系数。",
                                                 current if current != "[]" else hint)
        if ok:
            button.setProperty("terms", text)

    def remove_row(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)
            self.add_button.setEnabled(True)

    def _refresh_row(self, picker):
        row = next(i for i in range(self.table.rowCount()) if self.table.cellWidget(i, 0) is picker)
        key = picker.currentData()
        _, count, unit = METAD_CV_TYPES.get(key, ("", 0, "与分量同单位" if key == "linear" else "nm"))
        selector = self.table.cellWidget(row, 1)
        selector.setEnabled(key not in {"rmsd", "linear"})
        selector.setPlaceholderText("@组 A 或原子号" if key in GROUP_CV_TYPES else f"{count} 个原子或 @组名")
        self.table.cellWidget(row, 2).setEnabled(key in GROUP_CV_TYPES)
        for column in (3, 4, 5):
            field = self.table.cellWidget(row, column)
            field.setPlaceholderText("无量纲" if unit == "dimensionless" else unit)
            field.setEnabled(self.target or column == 3 or key != "torsion")
        strength = self.table.cellWidget(row, 6)
        strength.setPlaceholderText("kJ/mol" if unit == "dimensionless" else f"kJ/mol/{unit}²")
        strength.setEnabled(key != "torsion")
        self.table.cellWidget(row, 7).setEnabled(key == "coordination")
        self.table.cellWidget(row, 8).setEnabled(key == "linear")

    def _apply(self):
        values = []
        try:
            for row in range(self.table.rowCount()):
                kind = self.table.cellWidget(row, 0).currentData()
                first, second, sigma, lower, upper, strength, radius = (
                    self.table.cellWidget(row, col).text().strip() for col in range(1, 8)
                )
                entry = {"kind": kind}
                if not self.target:
                    entry["sigma"] = float(sigma)
                if kind in GROUP_CV_TYPES:
                    entry["groups"] = [_parse_selection(first), _parse_selection(second)]
                elif kind == "linear":
                    entry["terms"] = json.loads(self.table.cellWidget(row, 8).property("terms"))
                elif kind != "rmsd":
                    entry["atoms"] = _parse_selection(first)
                if kind == "coordination":
                    entry["r0_nm"] = float(radius)
                for key, raw in (("lower", lower), ("upper", upper), ("wall_kappa", strength)):
                    if raw and (key != "wall_kappa" or not self.target):
                        entry[key] = float(raw)
                values.append(entry)
            self._validate(values)
        except (ValueError, ValidationError) as exc:
            self.status.setText(str(exc))
            return
        self.values = values
        self.accept()
