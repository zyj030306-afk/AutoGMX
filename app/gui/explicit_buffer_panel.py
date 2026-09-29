"""Editor for automatic or imported one-to-four-form explicit buffers."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from .safe_inputs import WheelSafeComboBox, WheelSafeDoubleSpinBox, WheelSafeSpinBox

from workflow.buffer_library import buffer_form_template


class _FormEditor(QGroupBox):
    def __init__(self, index: int, parent=None) -> None:
        super().__init__(f"形态 {index}", parent)
        self.index = index
        self.enabled_box = QCheckBox("启用该形态")
        self.enabled_box.setChecked(index <= 2)
        self.label = QLineEdit("质子化/酸式形态" if index == 1 else "去质子化/碱式形态")
        self.charge = WheelSafeSpinBox()
        self.charge.setRange(-8, 8)
        self.charge.setValue(0 if index == 1 else -1)
        self.fraction = WheelSafeDoubleSpinBox()
        self.fraction.setRange(0, 100)
        self.fraction.setDecimals(3)
        self.fraction.setSuffix(" %")
        self.fraction.setValue(50 if index <= 2 else 0)
        self.smiles = QLineEdit()
        self.smiles.setPlaceholderText("由内置缓冲液库自动填写；修改后需重新确认")
        self.paths: dict[str, QLineEdit] = {}
        self.path_rows: list[tuple[QLineEdit, QPushButton]] = []

        layout = QFormLayout(self)
        layout.addRow(self.enabled_box)
        layout.addRow("形态名称", self.label)
        layout.addRow("形式净电荷", self.charge)
        layout.addRow("固定质子化 SMILES", self.smiles)
        layout.addRow("手动摩尔比例", self.fraction)
        for key, label, file_filter in (
            ("itp", "审定 ITP", "Topology (*.itp)"),
            ("gro", "单分子 GRO", "Coordinates (*.gro)"),
            ("prm", "PRM（可选）", "Parameters (*.prm *.itp)"),
        ):
            edit = QLineEdit()
            button = QPushButton("选择…")
            button.clicked.connect(
                lambda _checked=False, field=edit, title=f"选择形态 {index} {label}",
                filters=file_filter: self._browse(field, title, filters)
            )
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(edit, 1)
            row_layout.addWidget(button)
            layout.addRow(label, row)
            self.paths[key] = edit
            self.path_rows.append((edit, button))
        self.enabled_box.toggled.connect(self._sync_enabled)
        self._automatic = True
        self._sync_enabled()

    def _browse(self, field: QLineEdit, title: str, file_filter: str) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self, title, field.text().strip() or str(Path.home()), file_filter,
        )
        if selected:
            field.setText(str(Path(selected).resolve()))

    def set_parameterization(self, automatic: bool) -> None:
        self._automatic = bool(automatic)
        self._sync_enabled()

    def _sync_enabled(self, *_args) -> None:
        enabled = self.enabled_box.isChecked() and self.parentWidget().isEnabled()
        for widget in (self.label, self.charge, self.fraction):
            widget.setEnabled(enabled)
        self.smiles.setEnabled(enabled and self._automatic)
        for edit, button in self.path_rows:
            edit.setEnabled(enabled and not self._automatic)
            button.setEnabled(enabled and not self._automatic)

    def clear_parameters(self) -> None:
        for field in self.paths.values():
            field.clear()

    def configuration(self) -> dict[str, object]:
        return {
            "enabled": self.enabled_box.isChecked(),
            "form_id": f"form_{self.index}",
            "label": self.label.text().strip() or f"Form {self.index}",
            "formal_charge": self.charge.value(),
            "smiles": self.smiles.text().strip() or None,
            "fraction": self.fraction.value() / 100.0,
            **{key: field.text().strip() or None for key, field in self.paths.items()},
        }


class ExplicitBufferPanel(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.buffer_id = "none"
        self.target_ph = 7.4
        self.title = QLabel("请选择需要显式装箱的缓冲液。")
        self.title.setWordWrap(True)
        self.title.setObjectName("Hint")
        self.parameterization = WheelSafeComboBox()
        self.parameterization.addItem("自动生成 GAFF2/AM1-BCC 参数（AMBER）", "acpype")
        self.parameterization.addItem("导入审定 ITP/GRO", "import")
        self.ratio_mode = WheelSafeComboBox()
        self.ratio_mode.addItem("按目标 pH 与 pKa 计算两形态比例", "target-ph")
        self.ratio_mode.addItem("手动设置 1–4 种形态比例", "manual")
        self.pka = WheelSafeDoubleSpinBox()
        self.pka.setRange(0.01, 13.99)
        self.pka.setDecimals(3)
        self.pka.setValue(7.0)
        self.counter_cation = WheelSafeComboBox()
        self.counter_cation.addItem("Na+", "NA")
        self.counter_cation.addItem("K+", "K")
        self.counter_anion = WheelSafeComboBox()
        self.counter_anion.addItem("Cl-", "CL")
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setObjectName("Hint")
        self.forms = [_FormEditor(index, self) for index in range(1, 5)]
        self.confirmed = QCheckBox(
            "已核对目标 pH、固定质子化形态、整数电荷和比例；自动生成结果仍需查看报告"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.title)
        settings = QFormLayout()
        settings.addRow("参数来源", self.parameterization)
        settings.addRow("比例算法", self.ratio_mode)
        settings.addRow("采用的 pKa", self.pka)
        settings.addRow("负电形态的反离子", self.counter_cation)
        settings.addRow("正电形态的反离子", self.counter_anion)
        settings.addRow("当前比例", self.summary)
        layout.addLayout(settings)
        for editor in self.forms:
            layout.addWidget(editor)
            editor.enabled_box.toggled.connect(self._update_ratio)
            editor.fraction.valueChanged.connect(self._update_ratio)
            editor.smiles.textChanged.connect(self._invalidate_confirmation)
            editor.charge.valueChanged.connect(self._invalidate_confirmation)
        layout.addWidget(self.confirmed)
        self.parameterization.currentIndexChanged.connect(self._parameterization_changed)
        self.ratio_mode.currentIndexChanged.connect(self._update_ratio)
        self.pka.valueChanged.connect(self._update_ratio)
        self._update_ratio()
        self.setEnabled(False)

    def _invalidate_confirmation(self, *_args) -> None:
        self.confirmed.setChecked(False)

    def set_buffer(self, buffer_id: str, target_ph: float) -> None:
        buffer_id = str(buffer_id or "none")
        new_ph = float(target_ph)
        changed = buffer_id != self.buffer_id or abs(new_ph - self.target_ph) > 1e-9
        self.buffer_id = buffer_id
        self.target_ph = new_ph
        if changed:
            template = buffer_form_template(buffer_id, self.target_ph) or {
                "pka": 7.0, "counter_cation": "NA", "counter_anion": "CL",
                "forms": [],
            }
            self.pka.setValue(float(template["pka"]))
            self.counter_cation.setCurrentIndex(
                max(0, self.counter_cation.findData(template.get("counter_cation", "NA")))
            )
            self.counter_anion.setCurrentIndex(
                max(0, self.counter_anion.findData(template.get("counter_anion", "CL")))
            )
            ratio_mode = str(template.get("ratio_mode") or "target-ph")
            self.ratio_mode.setCurrentIndex(max(0, self.ratio_mode.findData(ratio_mode)))
            template_forms = list(template.get("forms", []))
            for index, editor in enumerate(self.forms):
                item = template_forms[index] if index < len(template_forms) else None
                editor.enabled_box.setChecked(item is not None)
                editor.label.setText(str(item.get("label")) if item else f"其他形态 {index + 1}")
                editor.charge.setValue(int(item.get("formal_charge", 0)) if item else 0)
                editor.smiles.setText(str(item.get("smiles") or "") if item else "")
                editor.fraction.setValue(100 / len(template_forms) if item and template_forms else 0)
                editor.clear_parameters()
            self.parameterization.setCurrentIndex(self.parameterization.findData("acpype"))
            self.confirmed.setChecked(False)
        self.title.setText(
            f"{buffer_id} 显式模型：内置库会填写固定质子化结构，并通过 Open Babel、"
            "AmberTools/ACPYPE 生成候选 GAFF2 参数；不会把候选参数标记为实验审定结果。"
        )
        self._parameterization_changed()
        self._update_ratio()

    def _parameterization_changed(self, *_args) -> None:
        automatic = self.parameterization.currentData() == "acpype"
        for editor in self.forms:
            editor.set_parameterization(automatic)
        self.confirmed.setChecked(False)

    def _update_ratio(self, *_args) -> None:
        automatic = self.ratio_mode.currentData() == "target-ph"
        self.pka.setEnabled(automatic and self.isEnabled())
        if automatic:
            for index, editor in enumerate(self.forms):
                editor.enabled_box.blockSignals(True)
                editor.enabled_box.setChecked(index < 2)
                editor.enabled_box.setEnabled(index < 2)
                editor.enabled_box.blockSignals(False)
            ratio = 10.0 ** max(-300.0, min(300.0, self.target_ph - self.pka.value()))
            base = ratio / (1.0 + ratio)
            for editor, fraction in zip(self.forms, (1 - base, base, 0.0, 0.0)):
                editor.fraction.blockSignals(True)
                editor.fraction.setValue(fraction * 100)
                editor.fraction.setEnabled(False)
                editor.fraction.blockSignals(False)
        else:
            for index, editor in enumerate(self.forms):
                editor.enabled_box.setEnabled(index > 0 and self.isEnabled())
                editor.fraction.setEnabled(editor.enabled_box.isChecked() and self.isEnabled())
        for editor in self.forms:
            editor._sync_enabled()
        enabled = [editor for editor in self.forms if editor.enabled_box.isChecked()]
        total = sum(editor.fraction.value() for editor in enabled)
        details = "；".join(f"形态 {item.index}={item.fraction.value():.2f}%" for item in enabled)
        suffix = "" if abs(total - 100) <= 0.01 else "（手动比例必须合计 100%）"
        self.summary.setText(f"目标 pH {self.target_ph:g}；{details}；合计 {total:.2f}%{suffix}")

    def set_active(self, active: bool) -> None:
        self.setEnabled(bool(active))
        self._parameterization_changed()
        self._update_ratio()

    def configuration(self, forcefield_family: str | None) -> dict[str, object]:
        return {
            "parameterization": str(self.parameterization.currentData() or "acpype"),
            "ratio_mode": str(self.ratio_mode.currentData() or "target-ph"),
            "pka": self.pka.value(),
            "counter_cation": str(self.counter_cation.currentData() or "NA"),
            "counter_anion": str(self.counter_anion.currentData() or "CL"),
            "forcefield_family": forcefield_family,
            "forms": [editor.configuration() for editor in self.forms],
            "confirmed": self.confirmed.isChecked(),
        }


__all__ = ["ExplicitBufferPanel"]
