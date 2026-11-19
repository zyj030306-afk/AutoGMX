"""Shared Gaussian conditions for substrate and MCPB jobs."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFormLayout, QLineEdit, QWidget

from .safe_inputs import WheelSafeComboBox, WheelSafeSpinBox


class GaussianFields(QWidget):
    changed = Signal()

    def __init__(self, *, template=False):
        super().__init__()
        self.method = QLineEdit()
        self.basis = QLineEdit()
        hint = "留空沿用 MCPB 模板" if template else "必填，按所选模型填写"
        self.method.setPlaceholderText(hint)
        self.basis.setPlaceholderText(hint)
        self.convergence = WheelSafeComboBox()
        for label, key in (("沿用默认值", "default"), ("Loose", "loose"),
                           ("Tight", "tight"), ("VeryTight", "verytight")):
            self.convergence.addItem(label, key)
        layout = QFormLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addRow("方法", self.method)
        layout.addRow("基组", self.basis)
        layout.addRow("几何优化收敛", self.convergence)
        self.resources = {}
        for key, label, upper in (("max_cycles", "最大优化步数", 9999),
                                  ("cores", "CPU 核数", 1024),
                                  ("memory_mb", "总内存 (MB)", 16_777_216)):
            field = WheelSafeSpinBox()
            field.setRange(0, upper)
            field.setSpecialValueText("沿用默认值")
            field.valueChanged.connect(self.changed.emit)
            layout.addRow(label, field)
            self.resources[key] = field
        self.method.textChanged.connect(self.changed.emit)
        self.basis.textChanged.connect(self.changed.emit)
        self.convergence.currentIndexChanged.connect(self.changed.emit)

    def values(self):
        return {"method": self.method.text().strip(), "basis": self.basis.text().strip(),
                "convergence": self.convergence.currentData(),
                **{key: field.value() or None for key, field in self.resources.items()}}

    def restore(self, values):
        method, basis = values.get("method"), values.get("basis")
        if basis == "按审定方案设置" and method in (None, "", "B3LYP"):
            method = basis = ""
        self.method.setText(str(method or ""))
        self.basis.setText(str(basis or ""))
        self.convergence.setCurrentIndex(max(0, self.convergence.findData(values.get("convergence", "default"))))
        for key, field in self.resources.items():
            field.setValue(int(values.get(key) or 0))
