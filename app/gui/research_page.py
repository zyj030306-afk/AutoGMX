"""Desktop editor and monitor for explicitly selected advanced research jobs."""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from analysis.research_vmd import checked_scene_script
from analysis.vmd_integration import discover_vmd, launch_vmd_script, load_vmd_record, save_vmd_record, validate_vmd_executable
from workflow.control import request_stop
from workflow.errors import WorkflowCancelled, WorkflowError
from workflow.research_catalog import ConformationEntry
from workflow.research_methods import Category, DataType, METHODS
from workflow.research_tasks import compile_plan, import_window_catalog, run_plan
from workflow.research_wsl import run_in_wsl

from .research_catalog import ResearchCatalogDialog
from .research_cv_editor import ResearchCvEditor
from .research_graph import ResearchGraphView
from .safe_inputs import StructurePathEdit, WheelSafeComboBox
from .workspace import PageHeader, WorkspaceTabs


class ResearchWorker(QThread):
    log = Signal(str)
    outcome = Signal(str)
    spatial_views = Signal(object)

    def __init__(self, definition, selected, root, gmx, *, wsl=None):
        super().__init__()
        self.definition, self.selected, self.root, self.gmx = definition, selected, root, gmx
        self.scope = f"research-{uuid4().hex}"
        self.wsl = wsl

    def run(self):
        try:
            executor = run_in_wsl if self.wsl else run_plan
            results = executor(self.definition, self.selected, self.root, gmx=self.gmx,
                               emit=self.log.emit, stop_scope=self.scope, **(self.wsl or {}))
            views = {key: path for key, path in results.items()
                     if METHODS[self.definition.node(key).kind].output in (DataType.SPATIAL_VIEW, DataType.SOLVENT_DENSITY)}
            self.spatial_views.emit(views)
            self.outcome.emit("已完成所选任务。\n" + "\n".join(str(path) for path in results.values()))
        except WorkflowCancelled:
            self.outcome.emit("任务已安全停止。已完成的任务仍可复用。")
        except Exception as exc:
            self.outcome.emit(f"任务停止 · {exc}")

    def request_stop(self):
        request_stop(self.root, scope=self.scope)


class SpatialVmdWorker(QThread):
    outcome = Signal(str)

    def __init__(self, manifest, record, executable=None):
        super().__init__()
        self.manifest, self.record, self.executable = manifest, record, executable

    def run(self):
        try:
            script = checked_scene_script(self.manifest)
            if self.executable:
                installation = validate_vmd_executable(self.executable, source="用户手动选择")
                if not installation.validated:
                    self.outcome.emit(f"所选 VMD 无法通过验证 · {installation.detail}")
                    return
            else:
                installation = discover_vmd(load_vmd_record(self.record))
                if installation is None:
                    self.outcome.emit("未检测到可用的 VMD。可点「选择 VMD」定位已安装的程序，或打开网页预览。")
                    return
            result = launch_vmd_script(installation, script, ready_marker="AUTOGMX_VMD_PREVIEW_READY")
            try:
                save_vmd_record(self.record, installation)
            except OSError as exc:
                self.outcome.emit(f"已启动 VMD · 日志 {result['log']}\nVMD 路径未能保存 · {exc}")
                return
            self.outcome.emit(f"已启动 VMD · 日志 {result['log']}")
        except Exception as exc:
            self.outcome.emit(f"VMD 预览失败 · {exc}")


class ResearchPage(QWidget):
    """A common parameter editor and task queue shared by all registered methods."""

    def __init__(self, *, vmd_record=None):
        super().__init__()
        self.worker = None
        self.vmd_worker = None
        self.vmd_record = vmd_record or (Path(os.environ.get("AUTOGMX_RUNTIME_PREFIX", Path(__file__).resolve().parents[2] / "runtime"))
                                         .expanduser().resolve() / "install" / "vmd.json")
        self.drafts = {}
        self.base = Path.home()
        self.parameter_fields = {}
        self.input_fields = {}
        self.settings = QSettings("AutoGMX", "ResearchWorkflow")
        layout = QVBoxLayout(self)
        layout.addWidget(PageHeader("高级科研工作流", "配置方法、绑定已有数据并运行所选任务。"))
        self.workspaces = WorkspaceTabs()
        layout.addWidget(self.workspaces, 1)
        edit = self.workspaces.add_workspace("configure", "方法与参数")
        queue = self.workspaces.add_workspace("tasks", "任务与执行")
        graph = self.workspaces.add_workspace("dependencies", "依赖图")
        results = self.workspaces.add_workspace("log", "运行记录")
        graph.addWidget(QLabel("添加任务草稿，从右端圆点拖到下游任务。双击任务可补充输入和参数。"))
        self.dependency_graph = ResearchGraphView()
        self.dependency_graph.connectionRequested.connect(self._connect_graph)
        self.dependency_graph.editRequested.connect(self._edit_task)
        graph.addWidget(self.dependency_graph, 1)
        graph_actions = QHBoxLayout()
        add = QPushButton("添加任务草稿…")
        add.clicked.connect(self._add_graph_task)
        graph_actions.addWidget(add)
        unlink = QPushButton("解绑所选任务的输入…")
        unlink.clicked.connect(self._unlink_graph)
        graph_actions.addWidget(unlink)
        graph_actions.addStretch()
        graph.addLayout(graph_actions)

        find = QHBoxLayout()
        self.category = WheelSafeComboBox()
        self.category.addItem("全部类别")
        for category in Category:
            if any(category in (method.category, *method.additional_categories) for method in METHODS.values()):
                self.category.addItem(category.value, category)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索方法或缩写")
        self.method = WheelSafeComboBox()
        for field in (self.category, self.search, self.method):
            find.addWidget(field)
        edit.addLayout(find)
        self.form = QFormLayout()
        self.task_id = QLineEdit()
        self.task_id.setPlaceholderText("例如 pull_1")
        edit.addWidget(QLabel("任务 ID"))
        edit.addWidget(self.task_id)
        edit.addLayout(self.form)
        self.method_summary = QLabel()
        self.method_summary.setWordWrap(True)
        edit.addWidget(self.method_summary)
        actions = QHBoxLayout()
        for label, callback in (
            ("保存任务到工作流", self._upsert),
            ("恢复推荐初值", lambda: self._set_fields(self._current_inputs(), {})),
            ("载入上次参数", self._restore_parameters),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        edit.addLayout(actions)
        edit.addStretch()

        self.tasks = QTableWidget(0, 3)
        self.tasks.setHorizontalHeaderLabels(("执行", "任务 ID", "方法"))
        self.tasks.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tasks.cellDoubleClicked.connect(self._edit_row)
        self.tasks.setSelectionBehavior(QTableWidget.SelectRows)
        queue.addWidget(self.tasks)
        controls = QHBoxLayout()
        self.run_button = QPushButton("运行所选任务")
        self.run_button.clicked.connect(self._run)
        self.stop_button = QPushButton("安全停止")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.request_stop)
        for label, callback in (
            ("全选", lambda: self._choose_rows(True)), ("取消全选", lambda: self._choose_rows(False)),
            ("选中当前分类", self._choose_category), ("删除任务", self._remove_row), ("导入", self._import), ("导出", self._export),
            ("查看生效配置", self._preview),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            controls.addWidget(button)
        queue.addLayout(controls)
        self.gmx = QLineEdit(self.settings.value("gromacs", "gmx", type=str))
        self.output = QLineEdit(self.settings.value("output", "", type=str))
        run_form = QFormLayout()
        self.wsl_enabled = QCheckBox("使用本机 WSL 运行高级任务")
        self.wsl_enabled.setChecked(os.name == "nt" and self.settings.value("research_wsl_enabled", False, type=bool))
        self.wsl_distribution = QLineEdit(self.settings.value("research_wsl_distribution", "Ubuntu", type=str))
        self.wsl_python = QLineEdit(self.settings.value("research_wsl_python", "python3", type=str))
        self.wsl_gmx = QLineEdit(self.settings.value("research_wsl_gromacs", "gmx_mpi_d", type=str))
        self.wsl_gmx.setToolTip("填写 WSL 内的 GROMACS 路径或可执行程序名。纯数据分析可留空。")
        self.wsl_python.setToolTip("填写已装有 AutoGMX 所需依赖的 WSL Python 路径。")
        if os.name == "nt":
            run_form.addRow(self.wsl_enabled)
        gmx_row = self._picker(self.gmx)
        run_form.addRow("本机 GROMACS", gmx_row)
        run_form.addRow("WSL 发行版", self.wsl_distribution)
        run_form.addRow("WSL Python", self.wsl_python)
        run_form.addRow("WSL GROMACS", self.wsl_gmx)
        run_form.addRow("独立任务输出目录", self._picker(self.output, directory=True))

        def show_backend_fields(use_wsl):
            for field in (self.wsl_distribution, self.wsl_python, self.wsl_gmx):
                run_form.setRowVisible(field, use_wsl)
            run_form.setRowVisible(gmx_row, not use_wsl)

        self.wsl_enabled.toggled.connect(show_backend_fields)
        show_backend_fields(self.wsl_enabled.isChecked())
        queue.addLayout(run_form)
        actions = QHBoxLayout()
        actions.addWidget(self.run_button)
        actions.addWidget(self.stop_button)
        queue.addLayout(actions)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2500)
        results.addWidget(self.log, 1)
        self.spatial_result_bar = QWidget()
        view_layout = QHBoxLayout(self.spatial_result_bar)
        view_layout.setContentsMargins(0, 0, 0, 0)
        self.spatial_results = WheelSafeComboBox()
        self.spatial_results.setAccessibleName("三维图任务")
        self.spatial_vmd = QPushButton("用 VMD 打开")
        self.spatial_vmd.clicked.connect(lambda: self._start_spatial_vmd())
        self.spatial_choose_vmd = QPushButton("选择 VMD…")
        self.spatial_choose_vmd.clicked.connect(self._choose_spatial_vmd)
        self.spatial_open = QPushButton("网页预览")
        self.spatial_open.setToolTip("单帧构象支持点选原子并下载 GROMACS NDX。")
        self.spatial_open.clicked.connect(self._open_spatial_view)
        self.spatial_results.currentIndexChanged.connect(self._update_spatial_view_buttons)
        view_layout.addWidget(self.spatial_results, 1)
        view_layout.addWidget(self.spatial_vmd)
        view_layout.addWidget(self.spatial_choose_vmd)
        view_layout.addWidget(self.spatial_open)
        results.addWidget(self.spatial_result_bar)
        self.spatial_result_bar.hide()
        self.category.currentIndexChanged.connect(self._filter_methods)
        self.search.textChanged.connect(self._filter_methods)
        self.method.currentIndexChanged.connect(self._build_form)
        self._filter_methods()

    def busy(self):
        return self.worker is not None or self.vmd_worker is not None

    def _picker(self, field, *, directory=False):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(field)
        browse = QPushButton("浏览…")
        layout.addWidget(browse)

        def pick():
            if directory:
                path = QFileDialog.getExistingDirectory(self, "选择目录")
            else:
                path, _ = QFileDialog.getOpenFileName(self, "选择文件")
            if path:
                field.setText(path)
        browse.clicked.connect(pick)
        if isinstance(field, StructurePathEdit):
            field.file_dropped.connect(field.setText)
        return row

    def _filter_methods(self):
        previous = self.method.currentData()
        self.method.blockSignals(True)
        self.method.clear()
        category = self.category.currentData()
        search = self.search.text().strip().casefold()
        for method in METHODS.values():
            if category is not None and category not in (method.category, *method.additional_categories):
                continue
            if search and search not in (method.label + " " + method.id).casefold():
                continue
            self.method.addItem(method.label, method.id)
        if self.method.findData(previous) >= 0:
            self.method.setCurrentIndex(self.method.findData(previous))
        self.method.blockSignals(False)
        self._build_form()

    def _build_form(self):
        while self.form.rowCount():
            self.form.removeRow(0)
        self.input_fields.clear()
        self.parameter_fields.clear()
        method = METHODS.get(self.method.currentData())
        if method is None:
            self.method_summary.setText("没有匹配的方法。")
            return
        status = {
            "native_smoke": "真实后端试运行已通过",
            "analytical_reference": "已核对解析参考",
            "requires_external_mpi": "预览 · 需要外部 MPI 构建",
            "mpi_smoke": "已用外部 MPI 完成小体系实跑",
            "plumed_smoke": "已在 WSL 使用真实 GROMACS / PLUMED 验证",
            "mapping_smoke": "已在 WSL 实跑验证，需要带 mapping 模块的 PLUMED",
            "requires_plumed": "预览 · 需要 PLUMED 构建，本机未完成实跑",
            "qmmm_smoke": "已在 WSL 用 GROMACS–CP2K 实跑小体系 · 需已链接 CP2K 的 GROMACS",
            "mmpbsa_smoke": "已在 WSL 实跑验证 gmx_MMPBSA 1.7.1 与 GROMACS 2025.4",
            "existing_backend": "复用独立轨迹分析后端",
        }.get(method.validation_status, "")
        kind = "运行新采样" if method.samples else "处理已有数据"
        self.method_summary.setText(f"{kind}  |  {method.backend}" + (f"  |  {status}" if status else ""))
        for name, spec in method.inputs.items():
            field = StructurePathEdit(spec.binding_suffixes)
            field.setPlaceholderText("文件路径或 @任务ID" + ("（可选）" if not spec.required else ""))
            if os.name == "nt":
                field.setToolTip("使用 WSL 执行时可输入 wsl:/home/... 或同一发行版内的文件路径。")
            self.input_fields[name] = field
            picker = self._picker(field)
            if spec.kind is DataType.WINDOWS and method.id in {"wham", "umbrella_mbar"}:
                import_button = QPushButton("配对已有窗口…")
                import_button.clicked.connect(lambda _checked=False, target=field: self._import_window_pairs(target))
                picker.layout().addWidget(import_button)
            if spec.accepts_conformation:
                catalog = QPushButton("构象目录…")
                catalog.clicked.connect(lambda _checked=False, target=field, port=spec: self._pick_conformation(target, port))
                picker.layout().addWidget(catalog)
            self.form.addRow(spec.label, picker)
        for name, spec in method.parameters.items():
            if spec.kind is bool:
                field = QCheckBox()
            elif spec.kind is list:
                field = QPlainTextEdit()
                field.setMaximumHeight(125)
                samples = {
                    "windows": '[{"center_nm": 0.5, "structure": "window.gro"}]',
                    "temperatures_K": '[300, 320, 340, 360]',
                    "cvs": '[{"kind": "distance", "atoms": [1, 2], "sigma": 0.05}]',
                    "target_conditions": '[{"kind": "rmsd", "upper": 0.1}]',
                    "reaction_changes": '[{"atoms": [1, 4], "change": "form", "threshold_nm": 0.18}]',
                    "reaction_restraints": '[{"atoms": [1, 4], "target_nm": 0.18, "force_constant": 1000}]',
                    "lambda_schedule": '[{"coul": 0, "vdw": 0}, {"coul": 1, "vdw": 0}, {"coul": 1, "vdw": 1}]',
                    "centers_nm": '[0.45, 0.50, 0.55]',
                    "source_bounds": '[[0.35, 0.45]]',
                    "source_bounds_nm": '[0.35, 0.45]',
                    "source_weights": '[1, 3]',
                    "target_bounds": '[[0.6, 1.5]]',
                    "contacts": '[{"kind": "contact", "atoms": [1, 10]}]',
                    "axis_start_nm": '[1.0, 1.15, 1.0]',
                    "axis_end_nm": '[1.0, 1.15, 2.0]',
                    "bound_region_nm": '[0.10, 0.28]',
                    "bulk_region_nm": '[0.35, 0.60]',
                }
                field.setPlaceholderText(samples.get(name, "[]"))
            elif spec.choices:
                field = WheelSafeComboBox()
                field.addItems(list(spec.choices))
            else:
                field = QLineEdit()
            field.setToolTip(" · ".join(part for part in (spec.native, spec.hint) if part))
            self.parameter_fields[name] = field
            widget = field
            if name in {"cvs", "target_conditions"}:
                widget = QWidget()
                row = QVBoxLayout(widget)
                row.setContentsMargins(0, 0, 0, 0)
                cv_editor = QPushButton("编辑目标条件…" if name == "target_conditions" else "编辑 CV…")
                cv_editor.clicked.connect(lambda _checked=False, target=field, key=method.id: self._edit_cvs(target, key))
                row.addWidget(cv_editor)
                row.addWidget(field)
            elif name == "windows":
                widget = QWidget()
                row = QVBoxLayout(widget)
                row.setContentsMargins(0, 0, 0, 0)
                editor = QPushButton("编辑伞形窗口…")
                editor.clicked.connect(lambda _checked=False, target=field: self._edit_umbrella_windows(target))
                row.addWidget(editor)
                row.addWidget(field)
            self.form.addRow(spec.label + (f"（{spec.unit}）" if spec.unit else ""), widget)
        self._set_fields({}, {})

    def _edit_cvs(self, field, method):
        if self.busy():
            return
        try:
            values = json.loads(field.toPlainText()) if field.toPlainText().strip() else []
            if not isinstance(values, list):
                raise ValueError("CV 参数须为 JSON 列表。")
            dialog = ResearchCvEditor(method, values, self)
        except (ValueError, WorkflowError) as exc:
            self.status.setText(str(exc))
            return
        if dialog.exec():
            field.setPlainText(json.dumps(dialog.values, ensure_ascii=False, indent=2))
        dialog.deleteLater()

    def _pick_conformation(self, field, spec):
        if self.busy():
            return
        current_id = self.task_id.text().strip().casefold()
        current = [ConformationEntry(f"@{task_id}", "当前工作流", task_id, method.label)
                   for task_id, draft in self.drafts.items() if task_id.casefold() != current_id
                   and (method := METHODS[draft["method"]]).output is DataType.STRUCTURE and ".gro" in spec.suffixes]
        output = self.output.text().strip()
        output = str(self.base / Path(output).expanduser()) if output else ""
        dialog = ResearchCatalogDialog(self.settings, spec.suffixes, current, output, self)
        if dialog.exec():
            field.setText(dialog.binding)
        dialog.deleteLater()

    def _current_inputs(self):
        return {key: {"task": value[1:]} if value.startswith("@") else value
                for key, field in self.input_fields.items() if (value := field.text().strip())}

    def _restore_parameters(self):
        method = self.method.currentData()
        if method is None:
            return
        raw = self.settings.value(f"parameters/{method}", "", type=str)
        if not raw:
            self.status.setText("还没有此方法的参数历史。")
            return
        try:
            values = json.loads(raw)
        except ValueError:
            self.status.setText("此方法的参数历史无法读取。")
            return
        self._set_fields(self._current_inputs(), values)

    def _set_fields(self, inputs, parameters):
        method = METHODS.get(self.method.currentData())
        if method is None:
            return
        for key, field in self.input_fields.items():
            value = inputs.get(key, "")
            field.setText(f"@{value['task']}" if isinstance(value, dict) else value)
        for key, field in self.parameter_fields.items():
            value = parameters.get(key, method.parameters[key].default)
            if isinstance(field, QCheckBox):
                field.setChecked(bool(value))
            elif isinstance(field, QPlainTextEdit):
                field.setPlainText(json.dumps(value, indent=2, ensure_ascii=False) if value is not None else "")
            elif isinstance(field, QComboBox):
                field.setCurrentText(str(value or ""))
            else:
                field.setText("" if value is None else str(value))

    def _upsert(self):
        if self.busy():
            return
        method = METHODS.get(self.method.currentData())
        if method is None:
            return
        try:
            values = {}
            for key, spec in method.parameters.items():
                field = self.parameter_fields[key]
                if spec.kind is bool:
                    values[key] = field.isChecked()
                elif spec.kind is list:
                    if field.toPlainText().strip():
                        values[key] = json.loads(field.toPlainText())
                elif isinstance(field, QComboBox):
                    values[key] = field.currentText()
                elif field.text().strip():
                    values[key] = spec.kind(field.text().strip())
            inputs = self._current_inputs()
            task_id = self.task_id.text().strip()
            edited = {"id": task_id, "method": method.id, "inputs": inputs, "parameters": values}
            combined = {**self.drafts, task_id: edited}
            compile_plan({"schema_version": 1, "tasks": list(combined.values())}, self.base, draft=True)
        except (ValueError, WorkflowError) as exc:
            self.status.setText(str(exc))
            return
        previous = self._selected()
        self.drafts = combined
        self.settings.setValue(f"parameters/{method.id}", json.dumps(values, ensure_ascii=False))
        self._refresh_table(previous | {task_id})
        self.status.setText(f"已保存任务 {task_id}")

    def _refresh_table(self, selected):
        self.tasks.setRowCount(len(self.drafts))
        for row, (task_id, draft) in enumerate(self.drafts.items()):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            check.setCheckState(Qt.Checked if task_id in selected else Qt.Unchecked)
            self.tasks.setItem(row, 0, check)
            for column, value in ((1, task_id), (2, METHODS[draft["method"]].label)):
                item = QTableWidgetItem(value)
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                self.tasks.setItem(row, column, item)
        self.dependency_graph.load(self._definition(draft=True) if self.drafts else None)

    def _add_graph_task(self):
        if self.busy():
            return
        labels = {method.label: key for key, method in METHODS.items()}
        current = METHODS.get(self.method.currentData())
        index = list(labels).index(current.label) if current is not None else 0
        label, ok = QInputDialog.getItem(self, "添加任务草稿", "方法", list(labels), index, False)
        if not ok:
            return
        method = labels[label]
        reserved = {key.casefold() for key in self.drafts}
        suffix = 1
        while f"{method}-{suffix}" in reserved:
            suffix += 1
        task_id = f"{method}-{suffix}"
        self.drafts[task_id] = {"id": task_id, "method": method, "inputs": {}}
        self._refresh_table(self._selected())
        self.dependency_graph.canvas.node_items[task_id].setSelected(True)
        self.status.setText(f"已添加草稿 {task_id}")

    def _set_graph_binding(self, target, port, producer=None):
        if self.busy():
            return
        draft = self.drafts[target]
        sources = draft.get("inputs", {}).copy()
        if producer is None:
            sources.pop(port, None)
        else:
            sources[port] = {"task": producer}
        trials = {**self.drafts, target: {**draft, "inputs": sources}}
        try:
            compile_plan({"schema_version": 1, "tasks": list(trials.values())}, self.base, draft=True)
        except (ValueError, WorkflowError) as exc:
            self.status.setText(str(exc))
            return
        self.drafts = trials
        self._refresh_table(self._selected())
        if self.task_id.text().strip() == target and self.method.currentData() == draft["method"]:
            self.input_fields[port].setText(f"@{producer}" if producer is not None else "")
        self.status.setText(f"已更新 {target}.{port} 的输入绑定。")

    def _connect_graph(self, source, target):
        if self.busy():
            return
        output = METHODS[self.drafts[source]["method"]].output
        draft = self.drafts[target]
        ports = {f"{key} · {spec.label}": key for key, spec in METHODS[draft["method"]].inputs.items()
                 if spec.accepts_output(output)}
        if not ports:
            self.status.setText("下游任务没有类型兼容的输入。")
            return
        label, ok = QInputDialog.getItem(self, "绑定上游任务", f"用 @{source} 替换 {target} 的输入", list(ports), 0, False)
        if ok:
            self._set_graph_binding(target, ports[label], source)

    def _unlink_graph(self):
        target = self.dependency_graph.selected_node()
        if self.busy() or not target:
            return
        draft = self.drafts[target]
        ports = {key: value["task"] for key, value in draft.get("inputs", {}).items() if isinstance(value, dict)}
        if not ports:
            self.status.setText("所选任务没有上游任务绑定。")
            return
        labels = {f"{key} · @{producer}": key for key, producer in ports.items()}
        label, ok = QInputDialog.getItem(self, "解绑任务输入", target, list(labels), 0, False)
        if ok:
            self._set_graph_binding(target, labels[label])

    def _selected(self):
        return {self.tasks.item(row, 1).text() for row in range(self.tasks.rowCount())
                if self.tasks.item(row, 0).checkState() == Qt.Checked}

    def _choose_rows(self, selected):
        if not self.busy():
            self._refresh_table(set(self.drafts) if selected else set())

    def _choose_category(self):
        if self.busy():
            return
        category = self.category.currentData()
        if category is None:
            self._choose_rows(True)
            return
        selected = {task_id for task_id, draft in self.drafts.items()
                    if category in (METHODS[draft["method"]].category, *METHODS[draft["method"]].additional_categories)}
        self._refresh_table(self._selected() | selected)

    def _edit_row(self, row, _column):
        if self.busy() or row < 0:
            return
        self._edit_task(self.tasks.item(row, 1).text())

    def _edit_task(self, task_id):
        if self.busy():
            return
        draft = self.drafts[task_id]
        self.search.clear()
        self.category.setCurrentIndex(0)
        self.method.setCurrentIndex(self.method.findData(draft["method"]))
        self.task_id.setText(task_id)
        self._set_fields(draft.get("inputs", {}), draft.get("parameters", {}))
        self.workspaces.open_workspace("configure")

    def _remove_row(self):
        row = self.tasks.currentRow()
        if self.busy() or row < 0:
            return
        task = self.tasks.item(row, 1).text()
        if any(source == {"task": task} for draft in self.drafts.values()
               for source in draft.get("inputs", {}).values()):
            self.status.setText("请先移除其他任务对该结果的引用。")
            return
        selected = self._selected()
        self.drafts.pop(task)
        self._refresh_table(selected)

    def _definition(self, *, draft=False, selected=None):
        needed = None
        if selected is not None:
            needed = set(selected)
            pending = list(needed)
            while pending:
                for source in self.drafts[pending.pop()].get("inputs", {}).values():
                    if isinstance(source, dict) and source["task"] not in needed:
                        pending.append(source["task"])
                        needed.add(source["task"])
        return compile_plan({"schema_version": 1, "tasks": list(self.drafts.values())}, self.base,
                            draft=draft, required_tasks=needed)

    def _import(self):
        if self.busy():
            return
        name, _ = QFileDialog.getOpenFileName(self, "导入科研工作流", "", "JSON (*.json)")
        if not name:
            return
        try:
            path = Path(name).resolve()
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            compile_plan(data, path.parent)
        except (OSError, ValueError, WorkflowError) as exc:
            self.status.setText(str(exc))
            return
        self.base = path.parent
        self.drafts = {spec["id"]: spec for spec in data["tasks"]}
        self._refresh_table(set())

    def _effective_json(self):
        rows = [{"id": node.id, "method": node.kind, **node.params} for node in self._definition().nodes]
        return json.dumps({"schema_version": 1, "tasks": rows}, indent=2, ensure_ascii=False) + "\n"

    def _export(self):
        try:
            content = self._effective_json()
            name, _ = QFileDialog.getSaveFileName(self, "导出科研工作流", "research.json", "JSON (*.json)")
            if name:
                Path(name).write_text(content, encoding="utf-8")
        except (OSError, ValueError, WorkflowError) as exc:
            self.status.setText(str(exc))

    def _edit_umbrella_windows(self, field):
        if self.busy():
            return
        method = METHODS["umbrella"]
        try:
            values = json.loads(field.toPlainText()) if field.toPlainText().strip() else []
            if not isinstance(values, list) or len(values) > 250 or any(not isinstance(row, dict) for row in values):
                raise ValueError("窗口须为包含至多 250 项的 JSON 列表。")
        except ValueError as exc:
            self.status.setText(str(exc))
            return

        keys = ("center_nm", "structure", "force_constant", "equilibration_steps", "steps")
        dialog = QDialog(self)
        dialog.setWindowTitle("编辑伞形窗口")
        dialog.resize(920, 450)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("起始构象留空时从已绑定的 SMD 轨迹提取。采样步数与力常数留空时使用任务参数。"))
        table = QTableWidget(0, len(keys))
        table.setHorizontalHeaderLabels(("中心（nm）", "起始坐标", "力常数", "平衡步数", "采样步数"))
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(table)

        def add_window(entry=None):
            if table.rowCount() >= 250:
                return
            entry = entry or {}
            row = table.rowCount()
            table.insertRow(row)
            for column, key in enumerate(keys):
                value = str(entry[key]) if key in entry else ""
                if key == "structure":
                    path = StructurePathEdit((".gro", ".pdb"))
                    path.setText(value)
                    widget = self._picker(path)
                else:
                    widget = QLineEdit(value)
                table.setCellWidget(row, column, widget)
            table.setCurrentCell(row, 0)

        for value in values or [{}]:
            add_window(value)
        actions = QHBoxLayout()
        add = QPushButton("添加窗口")
        add.clicked.connect(lambda: add_window())
        remove = QPushButton("移除窗口")
        remove.clicked.connect(lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None)
        actions.addWidget(add)
        actions.addWidget(remove)
        actions.addStretch()
        layout.addLayout(actions)
        status = QLabel()
        status.setWordWrap(True)
        layout.addWidget(status)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)

        def apply():
            windows = []
            try:
                for row in range(table.rowCount()):
                    center = float(table.cellWidget(row, 0).text().strip())
                    if not 0 <= center < float("inf"):
                        raise ValueError("窗口中心须为有限的非负距离。")
                    entry = {"center_nm": center}
                    path = table.cellWidget(row, 1).findChild(QLineEdit).text().strip()
                    if path:
                        entry["structure"] = path
                    for column, key in enumerate(keys[2:], 2):
                        raw = table.cellWidget(row, column).text().strip()
                        if raw:
                            spec = method.parameters[key]
                            entry[key] = spec.validate(key, spec.kind(raw))
                    windows.append(entry)
                if not windows or len({row["center_nm"] for row in windows}) != len(windows):
                    raise ValueError("请填写至少一个窗口。各中心应互不重复。")
            except (ValueError, WorkflowError) as exc:
                status.setText(str(exc))
                return
            field.setPlainText(json.dumps(windows, ensure_ascii=False, indent=2))
            dialog.accept()

        buttons.accepted.connect(apply)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _import_window_pairs(self, target):
        dialog = QDialog(self)
        dialog.setWindowTitle("配对已有伞形窗口")
        dialog.resize(780, 420)
        layout = QVBoxLayout(dialog)
        table = QTableWidget(0, 2)
        table.setHorizontalHeaderLabels(("窗口 TPR", "同一窗口的 pullx XVG"))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(table)

        def add_window():
            if table.rowCount() >= 250:
                return
            row = table.rowCount()
            table.insertRow(row)
            for column, suffix in enumerate((".tpr", ".xvg")):
                table.setCellWidget(row, column, self._picker(StructurePathEdit((suffix,))))
        add_window()
        add_window()
        controls = QHBoxLayout()
        add = QPushButton("添加窗口")
        add.clicked.connect(add_window)
        controls.addWidget(add)
        remove = QPushButton("移除选中窗口")
        remove.clicked.connect(lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None)
        controls.addWidget(remove)
        layout.addLayout(controls)
        reviewed = QCheckBox("已核对每对文件来自同一静态谐和窗口，且各窗口使用同一体系及反应坐标")
        layout.addWidget(reviewed)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setEnabled(False)
        reviewed.toggled.connect(buttons.button(QDialogButtonBox.Save).setEnabled)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        fields = [tuple(table.cellWidget(row, column).findChild(QLineEdit).text().strip()
                        for column in range(2)) for row in range(table.rowCount())]
        if len(fields) < 2 or any(not path for row in fields for path in row):
            self.status.setText("请为至少两个窗口填写完整的 TPR 和拉伸坐标。")
            return
        name, _ = QFileDialog.getSaveFileName(self, "保存窗口结果清单", "windows.json", "JSON (*.json)")
        if name:
            try:
                manifest = import_window_catalog(Path(name), [tuple(Path(path) for path in row) for row in fields])
                target.setText(str(manifest))
            except (OSError, ValueError, WorkflowError) as exc:
                self.status.setText(str(exc))

    def _preview(self):
        try:
            content = self._effective_json()
        except (ValueError, WorkflowError) as exc:
            self.status.setText(str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("生效工作流")
        dialog.resize(680, 500)
        layout = QVBoxLayout(dialog)
        preview = QPlainTextEdit()
        preview.setPlainText(content)
        preview.setReadOnly(True)
        layout.addWidget(preview)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.exec()

    def _run(self):
        if self.busy():
            return
        try:
            selected = self._selected()
            if not selected or not self.output.text().strip():
                raise ValueError("请勾选要运行的任务，并选择输出目录。")
            definition = self._definition(selected=selected)
            root = Path(self.output.text().strip()).expanduser().resolve()
        except (OSError, ValueError, WorkflowError) as exc:
            self.status.setText(str(exc))
            return
        self.settings.setValue("output", str(root))
        gmx = self.gmx.text().strip() or "gmx"
        self.settings.setValue("gromacs", gmx)
        self.settings.setValue("research_wsl_enabled", self.wsl_enabled.isChecked())
        wsl = None
        if self.wsl_enabled.isChecked():
            wsl = {"distribution": self.wsl_distribution.text().strip(), "python": self.wsl_python.text().strip()}
            gmx = self.wsl_gmx.text().strip()
            self.settings.setValue("research_wsl_distribution", wsl["distribution"])
            self.settings.setValue("research_wsl_python", wsl["python"])
            self.settings.setValue("research_wsl_gromacs", gmx)
        self.log.clear()
        self._set_spatial_views({})
        self.status.setText("正在验证并执行所选任务。")
        self.workspaces.open_workspace("log")
        self.worker = ResearchWorker(definition, selected, root, gmx, wsl=wsl)
        self.worker.log.connect(self.log.appendPlainText)
        self.worker.outcome.connect(self.status.setText)
        self.worker.spatial_views.connect(self._set_spatial_views)
        self.worker.finished.connect(self._finished)
        self.run_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.worker.start()

    def _set_spatial_views(self, views):
        self.spatial_results.clear()
        for task, manifest in views.items():
            self.spatial_results.addItem(task, str(manifest))
        self.spatial_result_bar.setVisible(bool(views))
        self._update_spatial_view_buttons()

    def _update_spatial_view_buttons(self):
        manifest = self.spatial_results.currentData()
        self.spatial_open.setEnabled(bool(manifest and Path(manifest).with_name("spatial-view.html").is_file()))

    def _open_spatial_view(self):
        manifest = self.spatial_results.currentData()
        target = Path(manifest).with_name("spatial-view.html") if manifest else None
        if target is None or not target.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            self.status.setText("三维图无法打开，请在结果目录查看 spatial-view.html。")

    def _choose_spatial_vmd(self):
        if self.busy():
            return
        filters = "VMD 可执行文件 (*.exe);;所有文件 (*)" if os.name == "nt" else "所有文件 (*)"
        executable, _ = QFileDialog.getOpenFileName(self, "选择 VMD 可执行文件", "", filters)
        if executable:
            self._start_spatial_vmd(executable)

    def _start_spatial_vmd(self, executable=None):
        if self.busy():
            return
        manifest = self.spatial_results.currentData()
        if not manifest:
            return
        self.status.setText("正在验证并打开 VMD 预览。")
        self.vmd_worker = SpatialVmdWorker(Path(manifest), self.vmd_record, executable)
        self.vmd_worker.outcome.connect(self.status.setText)
        self.vmd_worker.finished.connect(self._spatial_vmd_finished)
        self.spatial_vmd.setEnabled(False)
        self.spatial_choose_vmd.setEnabled(False)
        self.run_button.setEnabled(False)
        self.vmd_worker.start()

    def _spatial_vmd_finished(self):
        self.vmd_worker.deleteLater()
        self.vmd_worker = None
        self.spatial_vmd.setEnabled(True)
        self.spatial_choose_vmd.setEnabled(True)
        self.run_button.setEnabled(True)

    def request_stop(self):
        if self.worker is not None:
            try:
                self.worker.request_stop()
                self.stop_button.setEnabled(False)
                self.status.setText("已请求安全停止，等待后端退出。")
            except OSError as exc:
                self.status.setText(str(exc))

    def _finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.run_button.setEnabled(True)
        self.stop_button.setEnabled(False)
