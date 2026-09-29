"""Compact editor for explicit K2HPO4/KH2PO4 buffer forms."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QWidget,
)

from .safe_inputs import WheelSafeComboBox, WheelSafeDoubleSpinBox

from workflow.phosphate_buffer import PHOSPHATE_SMILES


class PhosphateBufferPanel(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.target_ph = 7.4
        self.parameterization = WheelSafeComboBox()
        self.parameterization.addItem("自动生成 GAFF2/AM1-BCC 参数（AMBER）", "acpype")
        self.parameterization.addItem("导入审定 ITP/GRO", "import")
        self.ratio_mode = WheelSafeComboBox()
        self.ratio_mode.addItem("按目标 pH 与 pKa2=7.20 自动计算", "target-ph")
        self.ratio_mode.addItem("手动指定 K2HPO4 摩尔分数", "manual")
        self.manual_fraction = WheelSafeDoubleSpinBox()
        self.manual_fraction.setRange(0, 100)
        self.manual_fraction.setDecimals(2)
        self.manual_fraction.setValue(50)
        self.manual_fraction.setSuffix(" %")
        self.ratio_summary = QLabel()
        self.ratio_summary.setWordWrap(True)
        self.ratio_summary.setObjectName("Hint")
        self.warning = QLabel(
            "自动路线会计算两种固定质子化磷酸根的候选 GAFF2 参数。磷酸根是高电荷无机物，"
            "生成成功不等于已被实验验证；请检查参数化报告及生产前质量门。"
        )
        self.warning.setWordWrap(True)
        self.warning.setObjectName("Hint")
        self.confirmed = QCheckBox(
            "已确认目标 pH、K2HPO4/KH2PO4 比例和两种磷酸根的固定质子化结构"
        )

        layout = QFormLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addRow("参数来源", self.parameterization)
        layout.addRow("比例算法", self.ratio_mode)
        layout.addRow("手动 K2HPO4 比例", self.manual_fraction)
        layout.addRow("当前比例", self.ratio_summary)
        layout.addRow("参数说明", self.warning)
        self.fields: dict[str, dict[str, QLineEdit]] = {}
        self.path_buttons: dict[str, list[QPushButton]] = {}
        for formula, species in (("KH2PO4", "H2PO4-"), ("K2HPO4", "HPO4^2-")):
            form_fields: dict[str, QLineEdit] = {}
            smiles = QLineEdit(PHOSPHATE_SMILES[formula])
            smiles.setPlaceholderText(f"{species} 固定质子化 SMILES")
            layout.addRow(f"{formula} / {species} SMILES", smiles)
            form_fields["smiles"] = smiles
            buttons: list[QPushButton] = []
            for kind, label, file_filter in (
                ("itp", "ITP", "Topology (*.itp)"),
                ("gro", "单阴离子 GRO", "Coordinates (*.gro)"),
                ("prm", "PRM（可选）", "Parameters (*.prm *.itp)"),
            ):
                edit = QLineEdit()
                edit.setPlaceholderText(f"仅导入模式需要 {formula} 的{label}")
                button = QPushButton("选择…")
                button.clicked.connect(
                    lambda _checked=False, field=edit, title=f"选择 {formula} {label}",
                    filters=file_filter: self._browse(field, title, filters)
                )
                row = QWidget()
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(0, 0, 0, 0)
                row_layout.addWidget(edit, 1)
                row_layout.addWidget(button)
                layout.addRow(f"{formula} / {species} {label}", row)
                form_fields[kind] = edit
                buttons.append(button)
            self.fields[formula] = form_fields
            self.path_buttons[formula] = buttons
            smiles.textChanged.connect(self._invalidate_confirmation)
        layout.addRow("参数确认", self.confirmed)

        self.parameterization.currentIndexChanged.connect(self._parameterization_changed)
        self.ratio_mode.currentIndexChanged.connect(self._update_ratio)
        self.manual_fraction.valueChanged.connect(self._update_ratio)
        self._update_ratio()
        self.setEnabled(False)

    def _browse(self, field: QLineEdit, title: str, file_filter: str) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self, title, field.text().strip() or str(Path.home()), file_filter,
        )
        if selected:
            field.setText(str(Path(selected).resolve()))

    def _invalidate_confirmation(self, *_args) -> None:
        self.confirmed.setChecked(False)

    def set_target_ph(self, value: float) -> None:
        self.target_ph = float(value)
        self._update_ratio()

    def _fractions(self) -> tuple[float, float]:
        if self.ratio_mode.currentData() == "manual":
            base = self.manual_fraction.value() / 100.0
        else:
            ratio = 10.0 ** max(-300.0, min(300.0, self.target_ph - 7.20))
            base = ratio / (1.0 + ratio)
        return 1.0 - base, base

    def _parameterization_changed(self, *_args) -> None:
        automatic = self.parameterization.currentData() == "acpype"
        for formula, fields in self.fields.items():
            fields["smiles"].setEnabled(automatic and self.isEnabled())
            for kind in ("itp", "gro", "prm"):
                fields[kind].setEnabled(not automatic and self.isEnabled())
            for button in self.path_buttons[formula]:
                button.setEnabled(not automatic and self.isEnabled())
        self.confirmed.setChecked(False)

    def _update_ratio(self, *_args) -> None:
        manual = self.ratio_mode.currentData() == "manual"
        self.manual_fraction.setEnabled(manual and self.isEnabled())
        acid, base = self._fractions()
        self.ratio_summary.setText(
            f"目标 pH {self.target_ph:g}：KH2PO4≈{acid * 100:.2f}%；"
            f"K2HPO4≈{base * 100:.2f}%（装箱时按整数分子数重新取整）"
        )

    def set_active(self, active: bool) -> None:
        self.setEnabled(bool(active))
        self._parameterization_changed()
        self._update_ratio()

    def configuration(self, forcefield_family: str | None) -> dict[str, object]:
        _acid, base = self._fractions()
        forms = {
            formula: {
                key: field.text().strip() or None for key, field in fields.items()
            }
            for formula, fields in self.fields.items()
        }
        return {
            "parameterization": str(self.parameterization.currentData() or "acpype"),
            "ratio_mode": str(self.ratio_mode.currentData() or "target-ph"),
            "pka2": 7.20,
            "manual_k2hpo4_fraction": base,
            "forcefield_family": forcefield_family,
            "forms": forms,
            "confirmed": self.confirmed.isChecked(),
        }


__all__ = ["PhosphateBufferPanel"]
