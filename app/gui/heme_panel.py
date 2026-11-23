"""Compact, state-explicit heme-center configuration panel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .safe_inputs import WheelSafeComboBox, WheelSafeDoubleSpinBox, WheelSafeSpinBox

from workflow.heme_plan import route_options


class _RouteCard(QFrame):
    """One visible, selectable route with status and cost disclosure."""

    selected = Signal(str)

    def __init__(
        self, route_id: str, title: str, details: str, eta: str, parent=None,
    ) -> None:
        super().__init__(parent)
        self.route_id = route_id
        self.setFrameShape(QFrame.StyledPanel)
        self.button = QRadioButton(title)
        self.status = QLabel("保存配置后检测环境")
        self.status.setWordWrap(True)
        self.details = QLabel(details)
        self.details.setWordWrap(True)
        self.eta = QLabel(eta)
        self.eta.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.button)
        layout.addWidget(self.status)
        layout.addWidget(self.details, 1)
        layout.addWidget(self.eta)
        self.button.toggled.connect(
            lambda checked: self.selected.emit(self.route_id) if checked else None
        )

    def set_capability(self, status: str, detail: str) -> None:
        labels = {
            "recommended": "推荐", "available": "可用", "unknown": "待验证",
            "missing": "缺少环境", "unavailable": "不可用", "unconfirmed": "待确认",
        }
        self.status.setText(f"{labels.get(status, status)}：{detail}")
        colors = {
            "recommended": "#157347", "available": "#157347", "unknown": "#8a6d1d",
            "missing": "#a15c00", "unavailable": "#b42318", "unconfirmed": "#666666",
        }
        self.status.setStyleSheet(f"color:{colors.get(status, '#666666')};font-weight:600;")


class HemeWorkflowPanel(QWidget):
    """Edit one safely reviewed configuration per detected Fe-porphyrin center."""

    environmentCheckRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.centers: list[dict[str, Any]] = []
        self.configs: dict[str, dict[str, Any]] = {}
        self._current_id: str | None = None
        self._loading = False
        self._project_ph = 7.4
        self._capabilities: dict[str, dict[str, dict[str, Any]]] = {}

        self.target = WheelSafeComboBox()
        self.route = WheelSafeComboBox()
        self.route.addItem("必须选择处理路线", "unconfigured")
        self.route.addItem("使用经审定的完整本地 .ff 模板", "forcefield-template")
        self.route.addItem("生成 MCPB.py 金属中心交接项目", "mcpb")
        self.route.addItem("该中心进入 QM/MM，不启动固定拓扑 MD", "qmmm")
        self.route.addItem("明确排除血红素，建立 apo 体系", "exclude")
        self.route.hide()  # Persistent compatibility model; visible choices are cards below.
        self.route_cards: dict[str, _RouteCard] = {}
        self.route_group = QButtonGroup(self)
        self.route_group.setExclusive(True)
        route_grid = QGridLayout()
        for column, option in enumerate(route_options({}, {})):
            details = (
                f"适用：{option.applicability}\n"
                f"优点：{'；'.join(option.advantages)}\n"
                f"限制：{'；'.join(option.limitations)}\n"
                f"自动化：{option.automation}"
            )
            eta = (
                f"预计：{option.eta_low_seconds / 60:g}–"
                f"{option.eta_high_seconds / 60:g} 分钟（正式计算另计）"
            )
            card = _RouteCard(option.id, option.title, details, eta)
            card.selected.connect(self._select_route_card)
            self.route_group.addButton(card.button)
            self.route_cards[option.id] = card
            route_grid.addWidget(card, 0, column)
        route_widget = QWidget()
        route_widget.setLayout(route_grid)
        self.exclude_route = QRadioButton("明确排除血红素并建立 apo 体系")
        self.exclude_route.toggled.connect(
            lambda checked: self._set_route_data("exclude") if checked else None
        )
        self.route_group.addButton(self.exclude_route)
        self.check_environment = QPushButton("检查三条路线环境")
        self.check_environment.clicked.connect(self.environmentCheckRequested)
        self.heme_type = WheelSafeComboBox()
        self.heme_type.addItem("未确认", "unconfirmed")
        self.heme_type.addItem("Heme b", "b")
        self.heme_type.addItem("Heme c", "c")
        self.heme_type.addItem("其他铁卟啉", "other")
        self.oxidation = WheelSafeComboBox()
        self.oxidation.addItem("未确认", None)
        self.oxidation.addItem("Fe²⁺", 2)
        self.oxidation.addItem("Fe³⁺", 3)
        self.spin = WheelSafeComboBox()
        self.spin.addItem("未确认", "unconfirmed")
        self.spin.addItem("低自旋", "low")
        self.spin.addItem("中间自旋", "intermediate")
        self.spin.addItem("高自旋", "high")
        self.coordination = WheelSafeComboBox()
        self.coordination.addItem("未确认", None)
        self.coordination.addItem("四配位（无轴向配体）", 4)
        self.coordination.addItem("五配位（1 个轴向配体）", 5)
        self.coordination.addItem("六配位（2 个轴向配体）", 6)
        self.multiplicity = WheelSafeSpinBox()
        self.multiplicity.setRange(0, 15)
        self.multiplicity.setSpecialValueText("未确认")
        self.confirmed_ph = WheelSafeDoubleSpinBox()
        self.confirmed_ph.setRange(0.0, 14.0)
        self.confirmed_ph.setDecimals(2)
        self.confirmed_ph.setSingleStep(0.1)
        self.axial = QLineEdit()
        self.axial.setPlaceholderText("用分号分隔，例如 A:HIS93:NE2;A:CYS357:SG")
        self.axial_confirmed = QCheckBox("我已核对 Fe–配体距离、原子名称和配位数")
        self.parameter_source = QLineEdit()
        self.parameter_source.setPlaceholderText("参数集名称、文献 DOI、实验/计算状态或 apo 排除理由")
        self.template_directory = QLineEdit()
        self.template_directory.setPlaceholderText("完整的、与蛋白力场同家族的 *.ff 目录")
        browse = QPushButton("选择 .ff 目录…")
        template_row = QWidget()
        template_layout = QHBoxLayout(template_row)
        template_layout.setContentsMargins(0, 0, 0, 0)
        template_layout.addWidget(self.template_directory, 1)
        template_layout.addWidget(browse)
        self.mcpb_engine = WheelSafeComboBox()
        self.mcpb_engine.addItem("手动运行/导入官方 MCPB.py QM 输出", "manual")
        self.mcpb_engine.addItem("Gaussian（使用已授权的本地程序）", "gaussian")
        self.mcpb_executable = QLineEdit()
        self.mcpb_executable.setPlaceholderText("Gaussian 可执行文件路径")
        self.mcpb_reviewed_input = QLineEdit()
        self.mcpb_reviewed_input.setPlaceholderText("已审定的 MCPB.py .in 文件路径")
        self.mcpb_large_multiplicity = WheelSafeSpinBox()
        self.mcpb_large_multiplicity.setRange(0, 99)
        self.mcpb_large_multiplicity.setSpecialValueText("取已审定输入中的 lgmodel_spin")
        self.mcpb_large_multiplicity.valueChanged.connect(self._store)
        from .gaussian_fields import GaussianFields
        self.mcpb_gaussian = GaussianFields(template=True)
        self.mcpb_gaussian.changed.connect(self._store)
        self.qmmm_base_mode = WheelSafeComboBox()
        self.qmmm_base_mode.addItem("已验证 heme 模板", "forcefield-template")
        self.qmmm_base_mode.addItem("已完成 MCPB.py 全体系", "mcpb")
        self.qmmm_base_mode.addItem("导入审定的完整拓扑/坐标", "import")
        self.qmmm_mcpb_bundle = QLineEdit()
        self.qmmm_mcpb_bundle.setPlaceholderText("MCPB 模式：已完成路线的 mcpb_bundle.json")
        self.qmmm_mcpb_browse = QPushButton("选择 MCPB 清单…")
        qmmm_mcpb_row = QWidget()
        qmmm_mcpb_layout = QHBoxLayout(qmmm_mcpb_row)
        qmmm_mcpb_layout.setContentsMargins(0, 0, 0, 0)
        qmmm_mcpb_layout.addWidget(self.qmmm_mcpb_bundle, 1)
        qmmm_mcpb_layout.addWidget(self.qmmm_mcpb_browse)
        self.qmmm_topology = QLineEdit()
        self.qmmm_topology.setPlaceholderText("导入模式：完整 .top")
        self.qmmm_coordinates = QLineEdit()
        self.qmmm_coordinates.setPlaceholderText("导入模式：匹配的 .gro")
        self.qmmm_group = QLineEdit()
        self.qmmm_group.setPlaceholderText("留空则由 heme 与已确认轴向配体生成")
        self.qmmm_charge = WheelSafeSpinBox()
        self.qmmm_charge.setRange(-20, 20)
        self.qmmm_multiplicity = WheelSafeSpinBox()
        self.qmmm_multiplicity.setRange(1, 15)
        self.qmmm_method = WheelSafeComboBox()
        for title, value in (("PBE", "PBE"), ("BLYP", "BLYP"), ("自定义 CP2K 输入", "INPUT")):
            self.qmmm_method.addItem(title, value)
        self.qmmm_cp2k_input = QLineEdit()
        self.qmmm_cp2k_input.setPlaceholderText("仅 INPUT 方法需要 CP2K 输入文件")
        self.state_confirmed = QCheckBox("我已确认氧化态、自旋态、配位模型和参数来源")
        self.mechanistic_class = WheelSafeComboBox()
        for label, value in (("未确认", "UNKNOWN"), ("经典单加氧酶", "CONVENTIONAL_MONOOXYGENASE"), ("过氧化酶", "PEROXYGENASE"), ("非典型过氧化物代谢", "PEROXIDE_METABOLIZING_ATYPICAL"), ("自定义", "CUSTOM")):
            self.mechanistic_class.addItem(label, value)
        self.electron_donor = WheelSafeComboBox()
        for value in ("UNRESOLVED", "NONE", "CPR", "FERREDOXIN", "FERREDOXIN_REDUCTASE", "REDOX_PARTNER"):
            self.electron_donor.addItem(value, value)
        self.oxidant_source = WheelSafeComboBox()
        for value in ("UNRESOLVED", "MOLECULAR_OXYGEN", "HYDROGEN_PEROXIDE", "ORGANIC_HYDROPEROXIDE", "FATTY_ACID_HYDROPEROXIDE"):
            self.oxidant_source.addItem(value, value)
        self.catalytic_state = WheelSafeComboBox()
        for value in ("UNRESOLVED", "FERRIC_RESTING", "FERRIC_SUBSTRATE_BOUND", "FERROUS", "DIOXY", "PEROXO", "HYDROPEROXO_COMPOUND_0", "COMPOUND_I", "COMPOUND_II", "INHIBITOR_COORDINATED", "CUSTOM"):
            self.catalytic_state.addItem(value, value)
        self.peroxide_shunt = QCheckBox("显式 peroxide-shunt 模式")
        self.detected = QLabel("尚未检测到 HEM/HEC 中的 Fe。")
        self.detected.setWordWrap(True)

        layout = QFormLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addRow("当前血红素中心", self.target)
        layout.addRow("处理路线", route_widget)
        layout.addRow("", self.exclude_route)
        layout.addRow("路线环境", self.check_environment)
        layout.addRow("自动检测", self.detected)
        layout.addRow("血红素类型", self.heme_type)
        layout.addRow("Fe 氧化态", self.oxidation)
        layout.addRow("自旋态", self.spin)
        layout.addRow("自旋多重度", self.multiplicity)
        layout.addRow("总配位数", self.coordination)
        layout.addRow("参数化确认 pH", self.confirmed_ph)
        layout.addRow("轴向配体", self.axial)
        layout.addRow("轴向配体确认", self.axial_confirmed)
        layout.addRow("参数来源/排除理由", self.parameter_source)
        layout.addRow("完整本地力场", template_row)
        layout.addRow("MCPB QM 引擎", self.mcpb_engine)
        layout.addRow("MCPB QM 程序", self.mcpb_executable)
        layout.addRow("MCPB 已审定输入", self.mcpb_reviewed_input)
        layout.addRow("MCPB 大模型多重度", self.mcpb_large_multiplicity)
        layout.addRow("MCPB Gaussian 优化条件", self.mcpb_gaussian)
        layout.addRow("QM/MM 基础拓扑", self.qmmm_base_mode)
        layout.addRow("QM/MM MCPB 清单", qmmm_mcpb_row)
        layout.addRow("QM/MM 完整拓扑", self.qmmm_topology)
        layout.addRow("QM/MM 匹配坐标", self.qmmm_coordinates)
        layout.addRow("QM 原子组", self.qmmm_group)
        layout.addRow("QM 区总电荷", self.qmmm_charge)
        layout.addRow("QM 区多重度", self.qmmm_multiplicity)
        layout.addRow("CP2K 方法", self.qmmm_method)
        layout.addRow("自定义 CP2K 输入", self.qmmm_cp2k_input)
        layout.addRow("化学状态确认", self.state_confirmed)
        layout.addRow("Mechanistic class", self.mechanistic_class)
        layout.addRow("电子供体", self.electron_donor)
        layout.addRow("氧化剂来源", self.oxidant_source)
        layout.addRow("催化态", self.catalytic_state)
        layout.addRow("过氧化物旁路", self.peroxide_shunt)

        self.target.currentIndexChanged.connect(self._target_changed)
        self.route.currentIndexChanged.connect(self._route_changed)
        browse.clicked.connect(self._choose_template_directory)
        self.qmmm_mcpb_browse.clicked.connect(self._choose_mcpb_bundle)
        self.mcpb_engine.currentIndexChanged.connect(self._route_changed)
        self.qmmm_base_mode.currentIndexChanged.connect(self._route_changed)
        for widget in (
            self.heme_type, self.oxidation, self.spin, self.coordination,
            self.qmmm_base_mode, self.qmmm_method,
            self.mechanistic_class, self.electron_donor, self.oxidant_source,
            self.catalytic_state,
        ):
            widget.currentIndexChanged.connect(self._store)
        for widget in (
            self.multiplicity, self.confirmed_ph, self.qmmm_charge,
            self.qmmm_multiplicity,
        ):
            widget.valueChanged.connect(self._store)
        for widget in (
            self.axial, self.parameter_source, self.template_directory,
            self.mcpb_executable, self.mcpb_reviewed_input,
            self.qmmm_topology, self.qmmm_coordinates, self.qmmm_group,
            self.qmmm_cp2k_input, self.qmmm_mcpb_bundle,
        ):
            widget.textChanged.connect(self._store)
        self.axial_confirmed.toggled.connect(self._store)
        self.state_confirmed.toggled.connect(self._store)
        self.peroxide_shunt.toggled.connect(self._store)
        self._route_changed()

    def _default(self, center: dict[str, Any]) -> dict[str, Any]:
        return {
            "route": "unconfigured",
            "heme_type": center.get("heme_type_suggestion", "unconfirmed"),
            "oxidation_state": None,
            "spin_state": "unconfirmed",
            "multiplicity": 0,
            "coordination_number": None,
            "confirmed_ph": self._project_ph,
            "axial_ligands": list(center.get("suggested_axial_ligands", [])),
            "axial_ligands_confirmed": False,
            "parameter_source": "",
            "template_directory": "",
            "mcpb": {
                "qm_engine": "manual", "qm_executable": "",
                "method": "", "basis": "",
                "qm_timeout_seconds": 86400,
            },
            "qmmm": {
                "base_topology_mode": "forcefield-template",
                "imported_topology": "", "imported_coordinates": "",
                "qm_group": "", "qm_charge": 0, "qm_multiplicity": 1,
                "qm_method": "PBE", "cp2k_input": "",
            },
            "state_confirmed": False,
            "p450": {"mechanistic_class": "UNKNOWN", "catalytic_state": "UNRESOLVED", "redox": {"electron_donor": {"kind": "UNRESOLVED", "confirmed": False}, "oxidant_source": {"kind": "UNRESOLVED", "confirmed": False}, "peroxide_shunt": False}},
            "exclusion_reason": "",
        }

    def set_centers(self, centers: list[dict[str, Any]]) -> None:
        self._store()
        old = self.configs
        self.centers = list(centers)
        self.configs = {
            str(center["id"]): dict(old.get(str(center["id"]), self._default(center)))
            for center in centers
        }
        self.target.blockSignals(True)
        self.target.clear()
        for center in centers:
            self.target.addItem(
                f"{center['id']} | {center['iron']['label']}", center["id"],
            )
        self.target.blockSignals(False)
        self._current_id = None
        self.target.setCurrentIndex(0 if centers else -1)
        self._target_changed()
        self.setEnabled(bool(centers))

    def _center(self, center_id: str | None) -> dict[str, Any] | None:
        return next((item for item in self.centers if item["id"] == center_id), None)

    def _store(self, *_args) -> None:
        if self._loading or not self._current_id:
            return
        route = str(self.route.currentData() or "unconfigured")
        reason = self.parameter_source.text().strip()
        self.configs[self._current_id] = {
            "route": route,
            "heme_type": self.heme_type.currentData(),
            "oxidation_state": self.oxidation.currentData(),
            "spin_state": self.spin.currentData(),
            "multiplicity": self.multiplicity.value(),
            "coordination_number": self.coordination.currentData(),
            "confirmed_ph": self.confirmed_ph.value(),
            "axial_ligands": [
                item.strip() for item in self.axial.text().split(";") if item.strip()
            ],
            "axial_ligands_confirmed": self.axial_confirmed.isChecked(),
            "parameter_source": reason,
            "template_directory": self.template_directory.text().strip(),
            "mcpb": {
                "qm_engine": self.mcpb_engine.currentData(),
                "qm_executable": self.mcpb_executable.text().strip(),
                "reviewed_input": self.mcpb_reviewed_input.text().strip(),
                "large_multiplicity": self.mcpb_large_multiplicity.value() or None,
                **self.mcpb_gaussian.values(),
                "qm_timeout_seconds": 86400,
            },
            "qmmm": {
                "base_topology_mode": self.qmmm_base_mode.currentData(),
                "mcpb_bundle": self.qmmm_mcpb_bundle.text().strip(),
                "imported_topology": self.qmmm_topology.text().strip(),
                "imported_coordinates": self.qmmm_coordinates.text().strip(),
                "qm_group": self.qmmm_group.text().strip(),
                "qm_charge": self.qmmm_charge.value(),
                "qm_multiplicity": self.qmmm_multiplicity.value(),
                "qm_method": self.qmmm_method.currentData(),
                "cp2k_input": self.qmmm_cp2k_input.text().strip(),
            },
            "state_confirmed": self.state_confirmed.isChecked(),
            "p450": {"mechanistic_class": self.mechanistic_class.currentData(), "catalytic_state": self.catalytic_state.currentData(), "redox": {"electron_donor": {"kind": self.electron_donor.currentData(), "confirmed": self.electron_donor.currentData() != "UNRESOLVED"}, "oxidant_source": {"kind": self.oxidant_source.currentData(), "confirmed": self.oxidant_source.currentData() != "UNRESOLVED"}, "peroxide_shunt": self.peroxide_shunt.isChecked()}},
            "exclusion_reason": reason if route == "exclude" else "",
        }

    def _target_changed(self, *_args) -> None:
        self._store()
        center_id = self.target.currentData()
        self._current_id = str(center_id) if center_id else None
        center = self._center(self._current_id)
        if center is None:
            self.detected.setText("尚未检测到 HEM/HEC 中的 Fe。")
            return
        config = self.configs.setdefault(self._current_id, self._default(center))
        self._loading = True
        try:
            for widget, value in (
                (self.route, config.get("route")),
                (self.heme_type, config.get("heme_type")),
                (self.oxidation, config.get("oxidation_state")),
                (self.spin, config.get("spin_state")),
                (self.coordination, config.get("coordination_number")),
            ):
                index = widget.findData(value)
                widget.setCurrentIndex(index if index >= 0 else 0)
            p450 = config.get("p450", {}) if isinstance(config.get("p450"), dict) else {}
            redox = p450.get("redox", {}) if isinstance(p450.get("redox"), dict) else {}
            for widget, value in ((self.mechanistic_class, p450.get("mechanistic_class", "UNKNOWN")), (self.catalytic_state, p450.get("catalytic_state", "UNRESOLVED")), (self.electron_donor, (redox.get("electron_donor") or {}).get("kind", "UNRESOLVED")), (self.oxidant_source, (redox.get("oxidant_source") or {}).get("kind", "UNRESOLVED"))):
                index = widget.findData(value)
                widget.setCurrentIndex(index if index >= 0 else 0)
            self.peroxide_shunt.setChecked(bool(redox.get("peroxide_shunt")))
            self.axial.setText(";".join(config.get("axial_ligands", [])))
            self.multiplicity.setValue(int(config.get("multiplicity") or 0))
            self.confirmed_ph.setValue(float(config.get("confirmed_ph", self._project_ph)))
            self.axial_confirmed.setChecked(bool(config.get("axial_ligands_confirmed")))
            self.parameter_source.setText(str(
                config.get("parameter_source") or config.get("exclusion_reason") or ""
            ))
            self.template_directory.setText(str(config.get("template_directory") or ""))
            mcpb = config.get("mcpb", {}) if isinstance(config.get("mcpb"), dict) else {}
            qmmm = config.get("qmmm", {}) if isinstance(config.get("qmmm"), dict) else {}
            for widget, value in (
                (self.mcpb_engine, mcpb.get("qm_engine", "manual")),
                (self.qmmm_base_mode, qmmm.get("base_topology_mode", "forcefield-template")),
                (self.qmmm_method, qmmm.get("qm_method", "PBE")),
            ):
                index = widget.findData(value)
                widget.setCurrentIndex(index if index >= 0 else 0)
            self.mcpb_executable.setText(str(mcpb.get("qm_executable") or ""))
            self.mcpb_reviewed_input.setText(str(mcpb.get("reviewed_input") or ""))
            self.mcpb_large_multiplicity.setValue(int(mcpb.get("large_multiplicity") or 0))
            self.mcpb_gaussian.restore(mcpb)
            self.qmmm_topology.setText(str(qmmm.get("imported_topology") or ""))
            self.qmmm_coordinates.setText(str(qmmm.get("imported_coordinates") or ""))
            self.qmmm_mcpb_bundle.setText(str(qmmm.get("mcpb_bundle") or ""))
            self.qmmm_group.setText(str(qmmm.get("qm_group") or ""))
            self.qmmm_charge.setValue(int(qmmm.get("qm_charge") or 0))
            self.qmmm_multiplicity.setValue(int(qmmm.get("qm_multiplicity") or 1))
            self.qmmm_cp2k_input.setText(str(qmmm.get("cp2k_input") or ""))
            self.state_confirmed.setChecked(bool(config.get("state_confirmed")))
        finally:
            self._loading = False
        candidates = ", ".join(
            f"{item['label']} ({item['distance_A']} Å)"
            for item in center.get("axial_candidates", [])
        ) or "未找到 3.0 Å 内候选；需要人工检查结构与原子命名"
        coordination = ", ".join(
            f"{item.get('heme_atom')} ↔ {item.get('partner')} ({item.get('distance_A')} Å)"
            for item in center.get("coordination_links", [])
        ) or "无显式 Fe 配位 CONECT"
        covalent = ", ".join(
            f"{item.get('heme_atom')} ↔ {item.get('partner')}"
            for item in center.get("covalent_crosslinks", [])
        ) or "无显式 heme 共价连接"
        self.detected.setText(
            f"类型建议：heme {center.get('heme_type_suggestion')}；"
            f"卟啉 N：{len(center.get('porphyrin_nitrogens', []))}；"
            f"候选轴向配体：{candidates}；"
            f"金属配位：{coordination}；"
            f"共价连接：{covalent}"
        )
        self._route_changed()
        self._show_capabilities()

    def _set_route_data(self, route_id: str) -> None:
        index = self.route.findData(route_id)
        if index >= 0 and self.route.currentIndex() != index:
            self.route.setCurrentIndex(index)

    def _select_route_card(self, route_id: str) -> None:
        if not self._loading:
            self._set_route_data(route_id)

    def set_project_ph(self, value: float) -> None:
        self._project_ph = float(value)
        if not self._current_id:
            return
        current = self.configs.get(self._current_id, {})
        if not current.get("state_confirmed"):
            self.confirmed_ph.setValue(self._project_ph)

    def set_route_capabilities(
        self, center_id: str, rows: dict[str, dict[str, Any]],
    ) -> None:
        self._capabilities[str(center_id)] = rows
        if self._current_id == str(center_id):
            self._show_capabilities()

    def _show_capabilities(self) -> None:
        rows = self._capabilities.get(str(self._current_id), {})
        for route_id, card in self.route_cards.items():
            row = rows.get(route_id, {})
            card.set_capability(
                str(row.get("status") or "unknown"),
                str(row.get("detail") or "保存配置后检测环境"),
            )

    def _route_changed(self, *_args) -> None:
        self._store()
        route = str(self.route.currentData() or "unconfigured")
        for route_id, card in self.route_cards.items():
            card.button.blockSignals(True)
            card.button.setChecked(route == route_id)
            card.button.blockSignals(False)
        self.exclude_route.blockSignals(True)
        self.exclude_route.setChecked(route == "exclude")
        self.exclude_route.blockSignals(False)
        self.template_directory.setEnabled(route == "forcefield-template")
        mcpb = route == "mcpb"
        for widget in (self.mcpb_engine, self.mcpb_reviewed_input, self.mcpb_large_multiplicity):
            widget.setEnabled(mcpb)
        gaussian = mcpb and self.mcpb_engine.currentData() == "gaussian"
        self.mcpb_executable.setEnabled(gaussian)
        self.mcpb_gaussian.setEnabled(gaussian)
        qmmm = route == "qmmm"
        for widget in (
            self.qmmm_base_mode, self.qmmm_mcpb_bundle,
            self.qmmm_topology, self.qmmm_coordinates,
            self.qmmm_group, self.qmmm_charge, self.qmmm_multiplicity,
            self.qmmm_method, self.qmmm_cp2k_input,
        ):
            widget.setEnabled(qmmm)
        self.qmmm_mcpb_bundle.setEnabled(
            qmmm and self.qmmm_base_mode.currentData() == "mcpb"
        )
        self.qmmm_mcpb_browse.setEnabled(
            qmmm and self.qmmm_base_mode.currentData() == "mcpb"
        )
        chemistry = route not in {"unconfigured", "exclude"}
        for widget in (
            self.heme_type, self.oxidation, self.spin, self.coordination,
            self.axial, self.axial_confirmed,
        ):
            widget.setEnabled(chemistry)

    def _choose_template_directory(self) -> None:
        start = self.template_directory.text().strip() or str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "选择完整 GROMACS .ff 力场目录", start)
        if selected:
            self.template_directory.setText(str(Path(selected).resolve()))

    def _choose_mcpb_bundle(self) -> None:
        start = self.qmmm_mcpb_bundle.text().strip() or str(Path.home())
        selected, _filter = QFileDialog.getOpenFileName(
            self, "选择已完成的 MCPB 路线清单", start,
            "MCPB bundle (mcpb_bundle.json);;JSON (*.json)",
        )
        if selected:
            self.qmmm_mcpb_bundle.setText(str(Path(selected).resolve()))

    def configuration(
        self, forcefield_family: str | None, ph: float | None = None,
    ) -> dict[str, Any]:
        if ph is not None:
            self.set_project_ph(float(ph))
        self._store()
        centers = {}
        for center in self.centers:
            center_id = str(center["id"])
            item = dict(self.configs.get(center_id, self._default(center)))
            item["forcefield_family"] = forcefield_family
            centers[center_id] = item
        return {"enabled": bool(centers), "centers": centers}
