"""Graphical expert editor for the shared AutoGMX workflow definition."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFormLayout, QGraphicsItem, QGraphicsPathItem,
    QGraphicsRectItem, QGraphicsScene, QGraphicsTextItem, QGraphicsView,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QVBoxLayout, QWidget,
)

from .safe_inputs import WheelSafeComboBox

from workflow.state_machine.compiler import compile_workflow_definition
from workflow.state_machine.schema import NodeDefinition, NodeStatus, WorkflowDefinition
from workflow.state_machine.store import WorkflowStore
from workflow.config import time_to_ps
from workflow.mdp import render_mdp


NODE_COLORS = {
    "environment_check": "#D7E9F7",
    "component_review": "#D7E9F7",
    "structure_repair": "#D7E9F7",
    "ligand_state_review": "#E8E0F3",
    "protonation_review": "#E8E0F3",
    "crystal_water_selection": "#D8EFE8",
    "forcefield_selection": "#F7E8C6",
    "box_design": "#D8EFE8",
    "solution_recipe": "#D8EFE8",
    "system_build": "#F7E8C6",
    "em_restrained": "#F7DAD4",
    "em_unrestrained": "#F7DAD4",
    "heating": "#F7DAD4",
    "nvt": "#F7DAD4",
    "npt": "#F7DAD4",
    "equilibration_gate": "#F4E9B9",
    "production_md": "#F2C8C4",
    "replica_convergence": "#F4E9B9",
    "analysis_window": "#D9DDF5",
    "analysis": "#D9DDF5",
    "report": "#D9DDF5",
}
STATUS_COLORS = {
    NodeStatus.RUNNING.value: "#1976D2",
    NodeStatus.PASSED.value: "#2E7D32",
    NodeStatus.FAILED.value: "#C62828",
    NodeStatus.BLOCKED.value: "#ED6C02",
    NodeStatus.PAUSED.value: "#6A1B9A",
    NodeStatus.STALE.value: "#757575",
}


class WorkflowNodeItem(QGraphicsRectItem):
    WIDTH = 210.0
    HEIGHT = 72.0

    def __init__(self, node: NodeDefinition, canvas: "WorkflowGraphCanvas") -> None:
        super().__init__(0, 0, self.WIDTH, self.HEIGHT)
        self.node_id = node.id
        self.canvas = canvas
        self.setFlags(
            QGraphicsItem.ItemIsMovable
            | QGraphicsItem.ItemIsSelectable
            | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setBrush(QBrush(QColor(NODE_COLORS.get(node.kind, "#ECEFF1"))))
        self.setPen(QPen(QColor("#607D8B"), 1.5))
        title = QGraphicsTextItem(node.title, self)
        title.setTextWidth(self.WIDTH - 16)
        title.setPos(8, 5)
        kind = QGraphicsTextItem(f"{node.id}\n{node.kind}", self)
        kind.setDefaultTextColor(QColor("#455A64"))
        kind.setTextWidth(self.WIDTH - 16)
        kind.setPos(8, 31)

    def itemChange(self, change, value):
        result = super().itemChange(change, value)
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.canvas.edge_update.start(0)
        return result

    def set_runtime_status(self, status: str | None) -> None:
        color = STATUS_COLORS.get(str(status or ""), "#607D8B")
        width = 3.5 if status in STATUS_COLORS else 1.5
        self.setPen(QPen(QColor(color), width))


class WorkflowGraphCanvas(QGraphicsScene):
    nodeSelected = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.definition: WorkflowDefinition | None = None
        self.node_items: dict[str, WorkflowNodeItem] = {}
        self.edge_items: list[QGraphicsPathItem] = []
        self._redrawing = False
        self.edge_update = QTimer(self)
        self.edge_update.setSingleShot(True)
        self.edge_update.timeout.connect(self.redraw_edges)
        self.selectionChanged.connect(self._selection_changed)

    def load_definition(self, definition: WorkflowDefinition) -> None:
        self.clear()
        self.definition = definition
        self.node_items = {}
        self.edge_items = []
        levels: dict[str, int] = {}
        rows: dict[int, int] = {}
        for node_id in definition.topological_order():
            node = definition.node(node_id)
            level = max((levels[item] + 1 for item in node.depends_on), default=0)
            levels[node_id] = level
            row = rows.get(level, 0)
            rows[level] = row + 1
            item = WorkflowNodeItem(node, self)
            item.setPos(level * 250.0, row * 100.0)
            self.addItem(item)
            self.node_items[node_id] = item
        self.redraw_edges()
        bounds = self.itemsBoundingRect().adjusted(-50, -50, 100, 100)
        self.setSceneRect(bounds)

    def redraw_edges(self) -> None:
        if self._redrawing or self.definition is None:
            return
        self._redrawing = True
        try:
            for edge in self.edge_items:
                self.removeItem(edge)
            self.edge_items = []
            for node in self.definition.nodes:
                target = self.node_items[node.id]
                for dependency in node.depends_on:
                    source = self.node_items[dependency]
                    start = source.sceneBoundingRect().center()
                    start.setX(source.sceneBoundingRect().right())
                    end = target.sceneBoundingRect().center()
                    end.setX(target.sceneBoundingRect().left())
                    middle = (start.x() + end.x()) / 2
                    path = QPainterPath(start)
                    path.cubicTo(middle, start.y(), middle, end.y(), end.x(), end.y())
                    edge = QGraphicsPathItem(path)
                    edge.setPen(QPen(QColor("#90A4AE"), 1.4))
                    edge.setZValue(-10)
                    self.addItem(edge)
                    self.edge_items.append(edge)
        finally:
            self._redrawing = False

    def _selection_changed(self) -> None:
        selected = [item for item in self.selectedItems() if isinstance(item, WorkflowNodeItem)]
        self.nodeSelected.emit(selected[0].node_id if selected else "")

    def apply_runtime_state(self, state: dict[str, Any] | None) -> None:
        records = (state or {}).get("nodes", {})
        for node_id, item in self.node_items.items():
            raw = records.get(node_id, {}) if isinstance(records, dict) else {}
            item.set_runtime_status(raw.get("status") if isinstance(raw, dict) else None)


class WorkflowGraphEditor(QWidget):
    """Editable DAG with a node library and JSON parameter inspector."""

    definitionChanged = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.project_root: Path | None = None
        self.project_config: dict[str, Any] = {}
        self.base_definition: WorkflowDefinition | None = None
        self.current_definition: WorkflowDefinition | None = None
        self.editable = False
        self.selected_node_id = ""

        self.mode_label = QLabel("尚未加载项目工作流")
        self.mode_label.setWordWrap(True)
        self.clone_button = QPushButton("克隆内置模板并进入专家编辑")
        self.clone_button.clicked.connect(self.enable_expert_editing)
        self.save_button = QPushButton("保存专家工作流")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.save_project_definition)
        self.export_button = QPushButton("导出自定义模板…")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_definition)

        self.library_kind = WheelSafeComboBox()
        for label, kind in (
            ("外部命令", "external_command"),
            ("人工审核门", "manual_review"),
            ("质量门", "quality_gate"),
            ("自定义分析", "analysis_custom"),
            ("轨迹后处理", "trajectory_postprocess"),
        ):
            self.library_kind.addItem(label, kind)
        self.add_button = QPushButton("添加节点")
        self.add_button.setEnabled(False)
        self.add_button.clicked.connect(self.add_node)
        library = QWidget()
        library_layout = QVBoxLayout(library)
        library_layout.addWidget(QLabel("节点库"))
        library_layout.addWidget(self.library_kind)
        library_layout.addWidget(self.add_button)
        library_layout.addStretch(1)

        self.canvas = WorkflowGraphCanvas()
        self.canvas.nodeSelected.connect(self.select_node)
        self.view = QGraphicsView(self.canvas)
        self.view.setRenderHint(QPainter.Antialiasing, True)
        self.view.setDragMode(QGraphicsView.RubberBandDrag)

        self.node_title = QLineEdit()
        self.node_id = QLabel("—")
        self.node_kind = QLabel("—")
        self.node_dependencies = QLineEdit()
        self.node_dependencies.setPlaceholderText("逗号分隔的上游节点 ID")
        self.node_params = QPlainTextEdit()
        self.node_params.setPlaceholderText("节点参数 JSON")
        self.node_params.setMinimumWidth(310)
        self.node_params.setMinimumHeight(220)
        self.node_preview = QPlainTextEdit()
        self.node_preview.setReadOnly(True)
        self.node_preview.setPlaceholderText("选择可执行 MD 节点后显示 MDP 与命令预览")
        self.node_preview.setMinimumHeight(220)
        self.apply_button = QPushButton("应用节点修改并验证")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply_node_changes)
        self.remove_button = QPushButton("删除可选节点")
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self.remove_node)
        self.validation_label = QLabel("只读模板；克隆后才能修改。")
        self.validation_label.setWordWrap(True)
        inspector = QWidget()
        inspector_layout = QVBoxLayout(inspector)
        form = QFormLayout()
        form.addRow("节点 ID", self.node_id)
        form.addRow("类型", self.node_kind)
        form.addRow("标题", self.node_title)
        form.addRow("依赖", self.node_dependencies)
        form.addRow("参数 JSON", self.node_params)
        form.addRow("MDP / 命令预览", self.node_preview)
        inspector_layout.addLayout(form)
        inspector_layout.addWidget(self.apply_button)
        inspector_layout.addWidget(self.remove_button)
        inspector_layout.addWidget(self.validation_label)
        inspector_layout.addStretch(1)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(library)
        splitter.addWidget(self.view)
        splitter.addWidget(inspector)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([170, 850, 340])

        actions = QHBoxLayout()
        actions.addWidget(self.mode_label, 1)
        actions.addWidget(self.clone_button)
        actions.addWidget(self.save_button)
        actions.addWidget(self.export_button)
        layout = QVBoxLayout(self)
        layout.addLayout(actions)
        layout.addWidget(splitter, 1)

    def load_project(
        self, config: dict[str, Any], project_root: Path | None = None,
    ) -> None:
        """Load a project graph; ``None`` provides a safe unsaved preview."""
        self.project_root = Path(project_root) if project_root is not None else None
        self.project_config = dict(config)
        definition = compile_workflow_definition(config)
        self.base_definition = definition
        self.current_definition = definition
        self.editable = str(definition.metadata.get("mode")) == "expert"
        self.canvas.load_definition(definition)
        self.refresh_runtime_state()
        self._update_mode_controls()

    def _update_mode_controls(self) -> None:
        definition = self.current_definition
        if definition is None:
            return
        mode = "专家自定义" if self.editable else "内置模板只读预览"
        self.mode_label.setText(
            f"{mode} · {definition.metadata.get('template_title')} · "
            f"{len(definition.nodes)} 个节点"
        )
        self.clone_button.setVisible(not self.editable)
        self.save_button.setEnabled(self.editable and self.project_root is not None)
        self.export_button.setEnabled(self.editable)
        self.add_button.setEnabled(self.editable)
        self.apply_button.setEnabled(self.editable and bool(self.selected_node_id))
        self.remove_button.setEnabled(self.editable and bool(self.selected_node_id))

    def enable_expert_editing(self) -> None:
        if self.current_definition is None:
            return
        metadata = dict(self.current_definition.metadata)
        metadata["mode"] = "expert"
        metadata["base_template_id"] = self.current_definition.template_id
        self.current_definition = replace(self.current_definition, metadata=metadata)
        self.editable = True
        self.validation_label.setText(
            "已克隆为项目自定义工作流。硬门禁仍不可删除；修改依赖后会立即检查环和未知节点。"
        )
        self._update_mode_controls()
        self.definitionChanged.emit(self.current_definition)

    def select_node(self, node_id: str) -> None:
        self.selected_node_id = node_id
        if not node_id or self.current_definition is None:
            self.node_id.setText("—")
            self.node_kind.setText("—")
            self.node_title.clear()
            self.node_dependencies.clear()
            self.node_params.clear()
            self.node_preview.clear()
            self._update_mode_controls()
            return
        node = self.current_definition.node(node_id)
        self.node_id.setText(node.id)
        self.node_kind.setText(node.kind)
        self.node_title.setText(node.title)
        self.node_dependencies.setText(", ".join(node.depends_on))
        self.node_params.setPlainText(json.dumps(dict(node.params), indent=2, ensure_ascii=False))
        self.node_preview.setPlainText(self._node_execution_preview(node))
        self.remove_button.setEnabled(self.editable and node.optional and not node.hard_gate)
        self._update_mode_controls()

    def _node_execution_preview(self, node: NodeDefinition) -> str:
        stage_by_kind = {
            "em_unrestrained": "em",
            "heating": "heating",
            "nvt": "nvt",
            "npt": "npt",
            "production_md": "md",
        }
        stage = stage_by_kind.get(node.kind)
        if stage is None:
            if node.kind in {
                "external_command", "manual_review", "quality_gate",
                "analysis_custom", "trajectory_postprocess",
            }:
                return (
                    "当前内置执行器未注册此自定义节点。保存图可以保留设计，"
                    "但正式预检会阻止运行，绝不会静默跳过。"
                )
            return "该节点属于准备、审核、汇合或报告阶段；运行时证据写入 workflow_state.json。"
        config = json.loads(json.dumps(self.project_config, ensure_ascii=False, default=str))
        simulation = config.setdefault("simulation", {})
        workflow = config.setdefault("workflow", {})
        protocol = workflow.setdefault("protocol", {})
        params = dict(node.params)
        if stage == "em":
            simulation["minimization_steps"] = int(params.get("steps", simulation.get("minimization_steps", 50000)))
            simulation["em_force_tolerance_kj_mol_nm"] = float(params.get("emtol", simulation.get("em_force_tolerance_kj_mol_nm", 1000)))
        elif stage == "heating":
            heating = dict(protocol.get("heating", {}))
            heating.update({
                "enabled": True,
                "start_K": float(params.get("start_K", heating.get("start_K", 50))),
                "duration_ps": float(params.get("duration_ps", heating.get("duration_ps", 100))),
            })
            protocol["heating"] = heating
            simulation["temperature_K"] = float(params.get("target_K", simulation.get("temperature_K", 300)))
            simulation["random_seed"] = int(params.get("seed", simulation.get("random_seed", -1)))
        elif stage == "nvt":
            simulation["nvt_time_ps"] = float(params.get("duration_ps", simulation.get("nvt_time_ps", 1000)))
            simulation["temperature_K"] = float(params.get("temperature_K", simulation.get("temperature_K", 300)))
            simulation["random_seed"] = int(params.get("seed", simulation.get("random_seed", -1)))
        elif stage == "npt":
            simulation["npt_time_ps"] = float(params.get("duration_ps", simulation.get("npt_time_ps", 2000)))
            simulation["temperature_K"] = float(params.get("temperature_K", simulation.get("temperature_K", 300)))
            simulation["pressure_bar"] = float(params.get("pressure_bar", simulation.get("pressure_bar", 1)))
        else:
            simulation["production_time_ns"] = time_to_ps(
                params.get("duration_ns", simulation.get("production_time_ns", 100)),
                default_unit="ns",
            ) / 1000.0
            simulation["timestep_fs"] = float(params.get("timestep_fs", simulation.get("timestep_fs", 2)))
            simulation["trajectory_interval_ps"] = float(params.get("trajectory_interval_ps", simulation.get("trajectory_interval_ps", 10)))
            simulation["energy_interval_ps"] = float(params.get("energy_interval_ps", simulation.get("energy_interval_ps", 2)))
        mdp = render_mdp(stage, config)
        command = (
            f"gmx grompp -f {stage}_runtime.mdp -c <upstream.gro> -r <reference.gro> "
            f"-p topol.top -n index.ndx -o {stage}.tpr -maxwarn 0\n"
            f"gmx mdrun -deffnm {stage} -cpt <configured minutes> [detected CPU/GPU flags]"
        )
        return mdp + "\n; Command preview\n" + command

    def _replace_node(self, replacement: NodeDefinition) -> None:
        assert self.current_definition is not None
        nodes = tuple(
            replacement if node.id == replacement.id else node
            for node in self.current_definition.nodes
        )
        updated = replace(self.current_definition, nodes=nodes)
        self.current_definition = updated
        self.canvas.load_definition(updated)
        self.definitionChanged.emit(updated)

    def apply_node_changes(self) -> None:
        if not self.editable or self.current_definition is None or not self.selected_node_id:
            return
        node = self.current_definition.node(self.selected_node_id)
        try:
            params = json.loads(self.node_params.toPlainText() or "{}")
            if not isinstance(params, dict):
                raise ValueError("参数 JSON 顶层必须是对象")
            dependencies = tuple(
                item.strip() for item in self.node_dependencies.text().replace("，", ",").split(",")
                if item.strip()
            )
            replacement = replace(
                node, title=self.node_title.text().strip(),
                depends_on=dependencies, params=params,
            )
            self._replace_node(replacement)
            self.validation_label.setText("节点修改有效；保存后下游指纹将重新计算。")
        except Exception as exc:
            QMessageBox.critical(self, "工作流修改无效", str(exc))

    def add_node(self) -> None:
        if not self.editable or self.current_definition is None:
            return
        kind = str(self.library_kind.currentData())
        existing = {node.id for node in self.current_definition.nodes}
        number = 1
        while f"{kind}_{number:02d}" in existing:
            number += 1
        node_id = f"{kind}_{number:02d}"
        dependency = (self.selected_node_id,) if self.selected_node_id else ()
        candidate = NodeDefinition(
            node_id, kind, self.library_kind.currentText(), dependency,
            params={}, optional=True, hard_gate=False,
        )
        try:
            updated = replace(
                self.current_definition,
                nodes=(*self.current_definition.nodes, candidate),
            )
        except Exception as exc:
            QMessageBox.critical(self, "无法添加节点", str(exc))
            return
        self.current_definition = updated
        self.canvas.load_definition(updated)
        self.definitionChanged.emit(updated)
        self.validation_label.setText(f"已添加可选节点 {node_id}。")

    def remove_node(self) -> None:
        if not self.editable or self.current_definition is None or not self.selected_node_id:
            return
        node = self.current_definition.node(self.selected_node_id)
        if node.hard_gate or not node.optional:
            QMessageBox.warning(self, "不能删除", "内置必需节点或硬门禁不能删除。")
            return
        dependents = [item.id for item in self.current_definition.nodes if node.id in item.depends_on]
        if dependents:
            QMessageBox.warning(
                self, "请先断开依赖",
                "以下节点仍依赖它：" + ", ".join(dependents),
            )
            return
        updated = replace(
            self.current_definition,
            nodes=tuple(item for item in self.current_definition.nodes if item.id != node.id),
        )
        self.current_definition = updated
        self.selected_node_id = ""
        self.canvas.load_definition(updated)
        self.definitionChanged.emit(updated)

    def save_project_definition(self) -> None:
        if not self.editable or self.current_definition is None or self.project_root is None:
            return
        try:
            store = WorkflowStore(self.project_root)
            config_path = self.project_root / "config" / "project.yaml"
            if config_path.is_file():
                import yaml

                raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("project.yaml 顶层不是映射")
                workflow = raw.setdefault("workflow", {})
                if not isinstance(workflow, dict):
                    raise ValueError("project.yaml 的 workflow 字段不是映射")
                workflow.update({
                    "schema_version": 1,
                    "mode": "expert",
                    "template_id": self.current_definition.template_id,
                    "template_version": self.current_definition.template_version,
                    "expert_definition": self.current_definition.to_dict(),
                })
                temporary = config_path.with_suffix(".yaml.tmp")
                temporary.write_text(
                    yaml.safe_dump(raw, sort_keys=False, allow_unicode=True),
                    encoding="utf-8",
                )
                os.replace(temporary, config_path)
            store.initialize(self.current_definition)
            self.validation_label.setText(f"已保存：{store.definition_path}")
        except Exception as exc:
            QMessageBox.critical(self, "保存工作流失败", str(exc))

    def export_definition(self) -> None:
        if self.current_definition is None:
            return
        selected, _ = QFileDialog.getSaveFileName(
            self, "导出自定义工作流", str(Path.home() / "autogmx_workflow.yaml"),
            "YAML (*.yaml *.yml)",
        )
        if not selected:
            return
        import yaml

        Path(selected).write_text(
            yaml.safe_dump(
                self.current_definition.to_dict(), sort_keys=False, allow_unicode=True,
            ),
            encoding="utf-8",
        )

    def refresh_runtime_state(self) -> None:
        if self.project_root is None:
            return
        try:
            state = WorkflowStore(self.project_root).read_state()
        except Exception:
            state = None
        self.canvas.apply_runtime_state(state)
