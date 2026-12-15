"""Molecular docking engine selection, execution and results in the desktop UI."""

from __future__ import annotations

import codecs
import json
import math
import re
import shutil
import sys
from contextlib import ExitStack
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QSignalBlocker, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget,
    QStackedWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app.paths import is_frozen
from workflow.docking import (
    LIGAND_SUFFIXES, RECEPTOR_SUFFIXES, REFERENCE_SUFFIXES, DockingBox, DockingJob,
    DockingPose, VinaOptions, create_docking_job, fit_docking_box, load_vina_box,
    find_executable, save_docking_results, selected_docking_pose, validate_prepared_input, validate_vina_inputs,
    vina_preparation_methods,
)
from workflow.docking_engines import (
    ENGINES, NativeDockingJob, create_native_docking_job, native_docking_preflight, validate_native_output,
)
from workflow.errors import WorkflowError
from workflow.runtime_capabilities import CapabilityStatus, RuntimeCapabilityRegistry, RuntimeEnvironmentKey
from workflow.task_readiness import TaskReadiness, executable_stamp, file_stamp, usable_output_parent
from .workspace import ActionGrid, PageHeader, StepState, WorkflowNavigation, WorkspaceTabs
from .safe_inputs import StructurePathEdit, WheelSafeComboBox, WheelSafeDoubleSpinBox, WheelSafeSpinBox


def _filter(suffixes: tuple[str, ...]) -> str:
    return "结构文件 (" + " ".join(f"*{suffix}" for suffix in suffixes) + ")"


def _int_input(minimum: int, maximum: int, value: int) -> WheelSafeSpinBox:
    field = WheelSafeSpinBox()
    field.setRange(minimum, maximum)
    field.setValue(value)
    return field


def _number_input(minimum: float, maximum: float, value: float) -> WheelSafeDoubleSpinBox:
    field = WheelSafeDoubleSpinBox()
    field.setDecimals(3)
    field.setRange(minimum, maximum)
    field.setValue(value)
    return field


class DockingPage(QWidget):
    md_preparation_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._job: DockingJob | NativeDockingJob | None = None
        self._native_result: Path | None = None
        self._log_name = "vina.log"
        self.capabilities = RuntimeCapabilityRegistry()
        self._probes: dict[str, QProcess] = {}
        self._all_probes: set[QProcess] = set()
        self._probe_details: dict[str, str] = {}
        self._checked_inputs = None
        self._run_identity = None
        self._last_result = None
        self._pose_evidence = None
        self._directory: Path | None = None
        self._step_index = 0
        self._cancelled = False
        self._log_file = None
        self._decoder = None
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read_output)
        self.process.started.connect(self._process_started)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUTF8", "1")
        environment.insert("PYTHONUNBUFFERED", "1")
        self.process.setProcessEnvironment(environment)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(8)
        outer.addWidget(PageHeader("分子对接", "选择引擎，准备该方法需要的输入并运行。"))
        self.route_note = QLabel()
        self.route_note.setWordWrap(True)
        self.route_note.setObjectName("Hint")
        outer.addWidget(self.route_note)
        self.engine = WheelSafeComboBox()
        self.engine.setAccessibleName("对接引擎")
        self.engine.addItem("AutoDock Vina", "vina")
        for key, engine in ENGINES.items():
            self.engine.addItem(engine.title, key)
        engine_row = QFormLayout()
        engine_row.addRow("对接引擎", self.engine)
        outer.addLayout(engine_row)
        self.workspaces = WorkspaceTabs()
        inputs_view = self.workspaces.add_workspace("inputs", "输入分子")
        box_view = self.workspaces.add_workspace("box", "设置对接盒")
        search_view = self.workspaces.add_workspace("search", "搜索参数")
        environment_view = self.workspaces.add_workspace("environment", "环境检查")
        results_view = self.workspaces.add_workspace("results", "运行与结果")
        self.steps = WorkflowNavigation(self.workspaces, (
            ("inputs", "输入分子"), ("box", "设置对接盒"),
            ("search", "搜索参数"), ("environment", "环境检查"), ("results", "运行与结果"),
        ))
        outer.addWidget(self.steps)
        outer.addWidget(self.workspaces, 1)

        self.inputs = QWidget()
        controls = QVBoxLayout(self.inputs)
        controls.setContentsMargins(0, 0, 0, 0)
        inputs_view.addWidget(self.inputs)
        self.native_inputs = QStackedWidget()
        self._native_forms = {}
        molecular_inputs = {"receptor", "ligand", "reference", "static", "mobile", "complex"}
        for key, engine in ENGINES.items():
            group, form = self._group(engine.title)
            description = QLabel(engine.description)
            description.setWordWrap(True)
            description.setObjectName("Hint")
            form.addRow(description)
            program = QLineEdit()
            program.setPlaceholderText("留空时在 PATH 中查找 " + " / ".join(engine.executables))
            form.addRow("本机可执行文件", self._browse_row(program, "选择 " + engine.title))
            fields = {}
            for field in engine.fields:
                if field.kind == "count":
                    widget = row = _int_input(1, 1000, int(field.default))
                elif field.kind == "choice":
                    widget = row = WheelSafeComboBox()
                    for label, value in field.choices:
                        widget.addItem(label, value)
                else:
                    widget = (self._structure_field(field.suffixes) if field.key in molecular_inputs
                              else QLineEdit(field.default))
                    row = widget
                    if field.kind in {"file", "program"}:
                        file_filter = _filter(field.suffixes) if field.suffixes else "所有文件 (*)"
                        row = self._browse_row(widget, "选择" + field.label, file_filter)
                    elif field.key == "result":
                        widget.setPlaceholderText("例如 results/poses.mol2（使用引擎的实际文件名）")
                form.addRow(field.label, row)
                widget.setAccessibleName(field.label)
                fields[field.key] = widget
            if any(field.key == "config" for field in engine.fields):
                hint = QLabel("程序会在配置所在目录运行，并按配置写原生文件。请使用单独的作业目录和可信的本地配置。")
                hint.setObjectName("Hint")
                hint.setWordWrap(True)
                form.addRow(hint)
            frame = QWidget()
            stack_layout = QVBoxLayout(frame)
            stack_layout.setContentsMargins(0, 0, 0, 0)
            stack_layout.addWidget(group)
            stack_layout.addStretch(1)
            self.native_inputs.addWidget(frame)
            self._native_forms[key] = (frame, program, fields)
        inputs_view.addWidget(self.native_inputs)
        files, form = self._group("受体与配体")
        self.receptor = self._structure_field(RECEPTOR_SUFFIXES)
        self.ligand = self._structure_field(LIGAND_SUFFIXES)
        form.addRow("蛋白受体", self._browse_row(self.receptor, "选择蛋白受体", _filter(RECEPTOR_SUFFIXES)))
        form.addRow("小分子配体", self._browse_row(self.ligand, "选择小分子配体", _filter(LIGAND_SUFFIXES)))
        self.vina = QLineEdit(shutil.which("vina") or "")
        self.vina.setPlaceholderText("AutoDock Vina 1.2+ 可执行文件")
        environment_group, environment_form = self._group("对接环境")
        environment_form.addRow("Vina 程序", self._browse_row(self.vina, "选择 Vina 可执行文件"))
        self.probe_button = QPushButton("检查对接环境")
        self.probe_button.clicked.connect(self._check_environment)
        environment_form.addRow(self.probe_button)
        self.environment_status = QLabel()
        self.environment_status.setWordWrap(True)
        self.environment_status.setTextFormat(Qt.PlainText)
        environment_form.addRow(self.environment_status)
        environment_view.addWidget(environment_group)
        environment_view.addStretch(1)
        controls.addWidget(files)
        destination, destination_form = self._group("任务目录")
        self.output = QLineEdit(str(Path.home() / "AutoGMX-Docking"))
        destination_form.addRow("输出父目录", self._browse_row(self.output, "选择对接输出目录", directory=True))
        inputs_view.addWidget(destination)
        inputs_view.addStretch(1)

        box_group, form = self._group("对接盒（Å）")
        self.center = tuple(QLineEdit() for _ in "XYZ")
        self.size = tuple(_number_input(0.001, 1000, 22) for _ in "XYZ")
        for axis, center, size in zip("XYZ", self.center, self.size):
            center.setPlaceholderText(axis)
            center.setAccessibleName(f"对接盒中心 {axis}")
            size.setAccessibleName(f"对接盒边长 {axis}")
            size.setPrefix(f"{axis}  ")
        form.addRow("中心 X / Y / Z", self._row(*self.center))
        form.addRow("边长 X / Y / Z", self._row(*self.size))
        self.padding = _number_input(0, 100, 5)
        self.padding.setSuffix(" Å")
        form.addRow("自动计算时每侧留边", self.padding)
        reference = QPushButton("按参考配体计算…")
        reference.clicked.connect(self._fit_reference)
        receptor_box = QPushButton("覆盖整个受体")
        receptor_box.clicked.connect(lambda: self._fit_box(Path(self.receptor.text().strip())))
        import_box = QPushButton("导入 Vina 盒配置…")
        import_box.clicked.connect(self._import_box)
        box_actions = QWidget()
        box_actions.setLayout(ActionGrid(reference, receptor_box, import_box))
        form.addRow(box_actions)
        box_view.addWidget(box_group)
        box_view.addStretch(1)

        parameters, form = self._group("搜索参数")
        self.preset = WheelSafeComboBox()
        for label, value in (("快速", 8), ("标准", 16), ("精细", 32), ("高搜索强度", 64), ("自定义", None)):
            self.preset.addItem(label, value)
        self.preset.setCurrentIndex(1)
        self.exhaustiveness = _int_input(1, 4096, 16)
        self.exhaustiveness.setToolTip("搜索强度越高，通常耗时越长。")
        self.preset.currentIndexChanged.connect(self._apply_preset)
        self.exhaustiveness.valueChanged.connect(self._match_preset)
        form.addRow("精度预设", self.preset)
        form.addRow("搜索强度", self.exhaustiveness)
        self.num_modes = _int_input(1, 1000, 9)
        form.addRow("最多保留构象", self.num_modes)
        self.preparation = WheelSafeComboBox()
        self.preparation.addItem("Meeko", "meeko")
        self.preparation.addItem("Open Babel", "openbabel")
        self.preparation.setToolTip("PDB 配体由 Open Babel 准备。PDBQT 输入直接使用。")
        obabel = shutil.which("obabel") or ""
        if obabel:
            self.preparation.setCurrentIndex(1)
        form.addRow("PDBQT 准备方式", self.preparation)
        self.preparation_note = QLabel()
        self.preparation_note.setWordWrap(True)
        form.addRow(self.preparation_note)
        advanced_toggle = QCheckBox("高级参数")
        form.addRow(advanced_toggle)
        self.advanced = QWidget()
        advanced = QFormLayout(self.advanced)
        advanced.setContentsMargins(0, 0, 0, 0)
        self.scoring = WheelSafeComboBox()
        for label, name in (("Vina", "vina"), ("Vinardo", "vinardo")):
            self.scoring.addItem(label, name)
        self.energy_range = _number_input(0, 100, 3)
        self.min_rmsd = _number_input(0, 100, 1)
        self.spacing = _number_input(0.1, 2, 0.375)
        self.cpu = _int_input(0, 1024, 0)
        self.cpu.setSpecialValueText("自动")
        self.seed = _int_input(-(2 ** 31), 2 ** 31 - 1, 0)
        self.seed.setToolTip("填 0 由 Vina 自动生成种子。实际种子见运行日志。")
        python = Path(sys.executable)
        if is_frozen():
            python_text = shutil.which("python3") or shutil.which("python") or ""
        else:
            console = python.with_name("python.exe")
            python_text = str(console if console.is_file() else python)
        self.meeko_python = QLineEdit(python_text)
        self.obabel = QLineEdit(obabel)
        self._meeko_row = self._browse_row(self.meeko_python, "选择已安装 Meeko 的 Python")
        self._obabel_row = self._browse_row(self.obabel, "选择 Open Babel 可执行文件")
        for label, widget in (
            ("评分函数", self.scoring), ("能量窗口（kcal/mol）", self.energy_range),
            ("构象最小 RMSD（Å）", self.min_rmsd), ("网格间距（Å）", self.spacing),
            ("CPU 线程数", self.cpu),
            ("随机种子", self.seed), ("Meeko Python", self._meeko_row), ("Open Babel 程序", self._obabel_row),
        ):
            advanced.addRow(label, widget)
        self.preparation.currentIndexChanged.connect(self._update_preparation)
        self.ligand.textChanged.connect(self._update_preparation)
        self._update_preparation()
        self.advanced.setVisible(False)
        advanced_toggle.toggled.connect(self.advanced.setVisible)
        form.addRow(self.advanced)
        search_view.addWidget(parameters)
        search_view.addStretch(1)
        self._configuration_panels = (self.inputs, self.native_inputs, self.engine, destination, box_group, parameters)

        self.start = QPushButton("开始对接")
        self.start.setObjectName("Primary")
        self.start.clicked.connect(self._start)
        self.stop = QPushButton("停止对接")
        self.stop.setObjectName("Danger")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.request_stop)
        self.open_output = QPushButton("打开结果目录")
        self.open_output.setEnabled(False)
        self.open_output.clicked.connect(self._open_directory)
        self.status = QLabel("尚未运行。请先选择受体与配体。")
        self.status.setObjectName("LiveSummary")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.readiness_status = QLabel()
        self.readiness_status.setWordWrap(True)
        self.readiness_status.setTextFormat(Qt.PlainText)
        self.readiness_status.setObjectName("Hint")
        outer.addWidget(self.readiness_status)
        outer.addWidget(self.status)
        outer.addLayout(ActionGrid(self.start, self.stop, self.open_output, columns=3))

        self.result_hint = QLabel()
        self.result_hint.setWordWrap(True)
        self.result_hint.setObjectName("Hint")
        results_view.addWidget(self.result_hint)
        self.result_path = QLabel("结果目录尚未生成")
        self.result_path.setTextFormat(Qt.PlainText)
        self.result_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.result_path.setWordWrap(True)
        results_view.addWidget(self.result_path)
        self.results = QTableWidget(0, 4)
        self.results.itemDoubleClicked.connect(self._open_native_result_location)
        self.results.setEditTriggers(QTableWidget.NoEditTriggers)
        self.results.setSelectionBehavior(QTableWidget.SelectRows)
        self.results.setSelectionMode(QTableWidget.SingleSelection)
        self.results.itemSelectionChanged.connect(self._refresh_result_actions)
        self.export_pose = QPushButton("导出选中构象…")
        self.export_pose.clicked.connect(self._export_selected_pose)
        self.md_preparation = QPushButton("进入 MD 结构准备…")
        self.md_preparation.clicked.connect(self._guide_md_preparation)
        results_view.addLayout(ActionGrid(self.export_pose, self.md_preparation, columns=2))
        self._refresh_result_actions()
        self.results.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.results.setMinimumHeight(100)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setObjectName("Console")
        self.log.setMaximumBlockCount(800)
        self.log.setMinimumHeight(84)
        self.log.setPlaceholderText("对接准备、搜索和错误信息会显示在这里。")
        self.results_splitter = QSplitter(Qt.Vertical)
        self.results_splitter.setObjectName("AdjustablePanelSplitter")
        self.results_splitter.setChildrenCollapsible(False)
        self.results_splitter.setHandleWidth(8)
        self.results_splitter.addWidget(self.results)
        self.results_splitter.addWidget(self.log)
        self.results_splitter.setSizes([190, 230])
        results_view.addWidget(self.results_splitter, 1)
        self.engine.currentIndexChanged.connect(self._update_engine)
        self._set_result_columns(vina=True)
        self._update_engine()
        changed = [self.receptor, self.ligand, self.output, self.vina, self.meeko_python,
                   self.obabel, self.preparation, self.scoring, *self.center, *self.size,
                   self.exhaustiveness, self.num_modes, self.energy_range, self.min_rmsd,
                   self.spacing, self.cpu, self.seed]
        for _panel, program, fields in self._native_forms.values():
            changed.extend((program, *fields.values()))
        for widget in changed:
            signal = (widget.textChanged if isinstance(widget, QLineEdit) else
                      widget.currentIndexChanged if isinstance(widget, WheelSafeComboBox) else widget.valueChanged)
            signal.connect(self._refresh_readiness)
        self.workspaces.currentChanged.connect(self._refresh_readiness)

    def _update_engine(self) -> None:
        key = self.engine.currentData()
        vina = key == "vina"
        self.inputs.setVisible(vina)
        self.native_inputs.setVisible(not vina)
        if not vina:
            self.native_inputs.setCurrentWidget(self._native_forms[key][0])
            if self.workspaces.current_key() in {"box", "search"}:
                self.workspaces.open_workspace("inputs")
        for step in ("box", "search", "environment"):
            self.steps.steps[step].setVisible(vina)
            self.workspaces.setTabEnabled(self.workspaces.indexOf(self.workspaces.scroll_for(step)), vina)
        self._refresh_readiness()

    def _vina_paths(self):
        return Path(self.receptor.text().strip()), Path(self.ligand.text().strip())

    def _vina_geometry(self):
        try:
            center = tuple(float(field.text()) for field in self.center)
        except ValueError as exc:
            raise ValueError("请输入三轴中心坐标，或先计算、导入一个对接盒。") from exc
        return DockingBox(center, tuple(field.value() for field in self.size))

    def _vina_options(self):
        return VinaOptions(
            exhaustiveness=self.exhaustiveness.value(), num_modes=self.num_modes.value(),
            energy_range=self.energy_range.value(), min_rmsd=self.min_rmsd.value(),
            spacing=self.spacing.value(), cpu=self.cpu.value(), seed=self.seed.value(),
            scoring=self.scoring.currentData(),
        )

    def _required_tools(self):
        tools = {"Vina": (self.vina.text(), "vina", ("--version",))}
        methods = vina_preparation_methods(*self._vina_paths(), self.preparation.currentData())
        if "openbabel" in methods.values():
            tools["Open Babel"] = (self.obabel.text(), "obabel", ("-V",))
        modules = [f"import meeko.cli.mk_prepare_{role}" for role, method in methods.items() if method == "meeko"]
        if modules:
            tools["Meeko"] = (self.meeko_python.text(), "", ("-B", "-c", "; ".join(modules)))
        return tools

    @staticmethod
    def _tool_identity(name, command, args):
        return RuntimeEnvironmentKey(
            platform=sys.platform, backend="native",
            tools=((f"{name}:{command}:{args}", executable_stamp(command)),),
        )

    def _check_environment(self):
        if self.engine.currentData() != "vina" or self.busy():
            return
        for name, (value, default, args) in self._required_tools().items():
            try:
                command = find_executable(value, default, name)
            except ValueError as exc:
                identity = self._tool_identity(name, value.strip() or default, args)
                generation = self.capabilities.begin_check(name, identity)
                self.capabilities.publish_check(name, identity, generation, CapabilityStatus.FAILED)
                self._probe_details[name] = str(exc)
                continue
            identity = self._tool_identity(name, command, args)
            if self.capabilities.status(name, identity) == CapabilityStatus.CHECKING:
                continue
            generation = self.capabilities.begin_check(name, identity)
            process = QProcess(self)
            process.setProcessChannelMode(QProcess.MergedChannels)
            process.finished.connect(
                lambda code, status, n=name, p=process, i=identity, g=generation:
                self._probe_finished(n, p, i, g, code == 0 and status == QProcess.NormalExit)
            )
            process.errorOccurred.connect(
                lambda error, n=name, p=process, i=identity, g=generation:
                self._probe_finished(n, p, i, g, False) if error == QProcess.FailedToStart else None
            )
            timeout = QTimer(process)
            timeout.setSingleShot(True)
            timeout.timeout.connect(process.kill)
            self._probes[name] = process
            self._all_probes.add(process)
            process.start(command, list(args))
            timeout.start(12000)
        self._refresh_readiness()

    def _probe_finished(self, name, process, identity, generation, success):
        output = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
        if self._probes.get(name) is process:
            self._probes.pop(name)
        self._all_probes.discard(process)
        process.deleteLater()
        if name == "Vina":
            version = re.search(r"\bVina\s+v?(\d+)\.(\d+)", output, re.IGNORECASE)
            success = success and version is not None and tuple(map(int, version.groups())) >= (1, 2)
        elif name == "Open Babel":
            success = success and bool(re.search(r"\bOpen Babel\s+\d+\.\d+", output, re.IGNORECASE))
        if self.capabilities.publish_check(
            name, identity, generation, CapabilityStatus.READY if success else CapabilityStatus.FAILED,
        ):
            self._probe_details[name] = output[-1200:] or ("" if success else process.errorString())
        self._refresh_readiness()

    def _environment_check(self):
        labels = {
            CapabilityStatus.UNKNOWN: "尚未检测", CapabilityStatus.CHECKING: "正在检测",
            CapabilityStatus.STALE: "需要重新检测", CapabilityStatus.FAILED: "检测失败",
            CapabilityStatus.READY: "已就绪", CapabilityStatus.INSTALLING: "正在安装",
        }
        rows = []
        for name, (value, default, args) in self._required_tools().items():
            try:
                command = find_executable(value, default, name)
            except ValueError:
                command = value.strip() or default
            state = self.capabilities.status(name, self._tool_identity(name, command, args))
            rows.append((name, state, labels[state]))
        return rows

    def _native_arguments(self):
        key = self.engine.currentData()
        _panel, program, widgets = self._native_forms[key]
        fields = {}
        for name, widget in widgets.items():
            if isinstance(widget, WheelSafeComboBox):
                fields[name] = widget.currentData()
            elif isinstance(widget, WheelSafeSpinBox):
                fields[name] = str(widget.value())
            else:
                fields[name] = widget.text()
        return key, program.text(), fields

    def _draft_identity(self):
        key = self.engine.currentData()
        if key == "vina":
            return (key, tuple(file_stamp(path) for path in self._vina_paths()),
                    tuple(field.text() for field in self.center), tuple(field.value() for field in self.size),
                    self._vina_options(), self.preparation.currentData(), self.output.text(),
                    tuple(
                        self._tool_identity(name, value.strip() or default, args)
                        for name, (value, default, args) in self._required_tools().items()
                    ))
        key, program, fields = self._native_arguments()
        return key, program, tuple(fields.items()), self.output.text()

    def _readiness(self):
        output = usable_output_parent(self.output.text())
        input_error = ""
        box_error = ""
        environment = []
        if self.engine.currentData() == "vina":
            paths = self._vina_paths()
            stamps = tuple((path, file_stamp(path)) for path in paths)
            if self._checked_inputs is None or self._checked_inputs[0] != stamps:
                try:
                    # Avoid scanning a large structure repeatedly while editing settings.
                    validate_vina_inputs(*paths)
                except (OSError, ValueError) as exc:
                    input_error = str(exc)
                self._checked_inputs = (stamps, input_error)
            input_error = self._checked_inputs[1]
            try:
                self._vina_geometry()
                self._vina_options()
            except ValueError as exc:
                box_error = str(exc)
            environment = self._environment_check()
        else:
            try:
                native_docking_preflight(*self._native_arguments())
            except (OSError, ValueError, WorkflowError) as exc:
                input_error = str(exc)
        blockers = [(not self.busy(), "对接任务正在运行。"), (output, "请选择可写的输出父目录。"),
                    (not input_error, input_error), (not box_error, box_error)]
        blockers.extend((state == CapabilityStatus.READY, f"{name} {label}，请打开环境检查。")
                        for name, state, label in environment)
        return TaskReadiness.evaluate(*blockers), input_error, box_error, environment

    def _refresh_readiness(self, *_):
        readiness, input_error, box_error, environment = self._readiness()
        vina = self.engine.currentData() == "vina"
        self.start.setEnabled(readiness.allowed)
        self.readiness_status.setText(readiness.describe("当前输入已通过启动检查。" if vina else
                                                       "已通过原生输入检查，实际运行由外部程序验证。"))
        self.probe_button.setEnabled(not self.busy() and
                                     any(state != CapabilityStatus.CHECKING for _, state, _ in environment))
        details = [f"{name} · {label}" + (
            f"\n{self._probe_details[name]}" if state in {CapabilityStatus.FAILED, CapabilityStatus.READY}
            and self._probe_details.get(name) else "")
            for name, state, label in environment]
        self.environment_status.setText("\n".join(details))
        self.steps.set_step_state("inputs", StepState.BLOCKED if input_error else StepState.COMPLETED,
                                  "输入分子" if vina else "输入与参数")
        self.steps.set_step_state("box", StepState.BLOCKED if box_error else StepState.COMPLETED, "对接盒")
        self.steps.set_step_state("search", StepState.READY, "搜索设置")
        states = {state for _, state, _ in environment}
        env_state = (StepState.IN_PROGRESS if CapabilityStatus.CHECKING in states else
                     StepState.STALE if CapabilityStatus.STALE in states else
                     StepState.FAILED if CapabilityStatus.FAILED in states else
                     StepState.BLOCKED if CapabilityStatus.UNKNOWN in states else StepState.COMPLETED)
        self.steps.set_step_state("environment", env_state, "环境检查")
        if self.busy():
            run_state = StepState.IN_PROGRESS
        elif self._last_result is not None:
            identity, result_state = self._last_result
            run_state = result_state if identity == self._draft_identity() else StepState.STALE
        else:
            run_state = StepState.READY if readiness.allowed else StepState.NOT_STARTED
        self.steps.set_step_state("results", run_state, "运行与结果")

    def _set_result_columns(self, *, vina: bool) -> None:
        self.results.setHorizontalHeaderLabels(
            ("排名", "亲和力（kcal/mol）", "RMSD 下界（Å）", "RMSD 上界（Å）")
            if vina else ("引擎", "原生结果文件", "大小", "位置")
        )
        self.result_hint.setText(
            "亲和力为 Vina 评分。RMSD 相对于排名第一的构象。"
            if vina else "评分含义与单位由引擎定义。双击结果行可打开文件所在目录。"
        )
        self.open_output.setText("打开结果目录" if vina else "打开任务日志目录")

    def _open_native_result_location(self, _item) -> None:
        if self._native_result is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._native_result.parent)))

    @staticmethod
    def _group(title: str) -> tuple[QGroupBox, QFormLayout]:
        group = QGroupBox(title)
        form = QFormLayout(group)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        return group, form

    @staticmethod
    def _row(*widgets) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in widgets:
            layout.addWidget(widget, int(isinstance(widget, QLineEdit)))
        return row

    @staticmethod
    def _structure_field(suffixes: tuple[str, ...]) -> StructurePathEdit:
        field = StructurePathEdit(suffixes)
        field.setPlaceholderText("拖入 " + " / ".join(suffix[1:].upper() for suffix in suffixes))
        field.file_dropped.connect(field.setText)
        return field

    def _browse_row(self, field: QLineEdit, title: str, file_filter: str = "所有文件 (*)", *, directory=False) -> QWidget:
        button = QPushButton("选择…")

        def select() -> None:
            current = field.text().strip()
            if directory:
                path = QFileDialog.getExistingDirectory(self, title, current)
            else:
                path, _selected = QFileDialog.getOpenFileName(self, title, current, file_filter)
            if path:
                field.setText(path)

        button.clicked.connect(select)
        return self._row(field, button)

    def _update_preparation(self) -> None:
        meeko = self.preparation.currentData() == "meeko"
        pdb_ligand = self._vina_paths()[1].suffix.lower() == ".pdb"
        form = self.advanced.layout()
        form.setRowVisible(self._meeko_row, meeko)
        form.setRowVisible(self._obabel_row, not meeko or pdb_ligand)
        if pdb_ligand:
            note = "PDB 配体由 Open Babel 转换。请核对 3D 坐标、键级和质子化状态。"
        elif meeko:
            note = "使用已清理的蛋白。SDF/MOL2 配体应包含 3D 坐标及显式氢。PDBQT 直接使用。"
        else:
            note = "使用已清理的蛋白和已有 3D 坐标的配体。转换时补氢，运行前请核对质子化与金属位点。"
        self.preparation_note.setText(note)

    def _apply_preset(self) -> None:
        if (value := self.preset.currentData()) is not None:
            self.exhaustiveness.setValue(value)

    def _match_preset(self, value: int) -> None:
        index = self.preset.findData(value)
        self.preset.setCurrentIndex(index if index >= 0 else self.preset.count() - 1)

    def _show_box(self, box: DockingBox) -> None:
        if any(not field.minimum() <= value <= field.maximum() for field, value in zip(self.size, box.size)):
            raise ValueError("对接盒边长超出可编辑范围（0.001–1000 Å）。")
        with ExitStack() as signals:
            for field in (*self.center, *self.size):
                signals.enter_context(QSignalBlocker(field))
            for field, value in zip(self.center, box.center):
                field.setText(f"{value:.9g}")
            for field, value in zip(self.size, box.size):
                field.setValue(value)
        self._refresh_readiness()
        self.status.setText("对接盒已填入。可继续修改中心及边长。")

    def _fit_box(self, source: Path) -> None:
        try:
            self._show_box(fit_docking_box(source, self.padding.value()))
        except (ValueError, OSError, WorkflowError) as exc:
            self.status.setText(str(exc))

    def _fit_reference(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择与受体同坐标系的参考配体", "", _filter(REFERENCE_SUFFIXES))
        if path:
            self._fit_box(Path(path))

    def _import_box(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 Vina 盒配置", "", "配置 (*.txt *.conf *.cfg);;所有文件 (*)")
        if path:
            try:
                self._show_box(load_vina_box(Path(path)))
            except (ValueError, OSError) as exc:
                self.status.setText(str(exc))

    def checking_environment(self) -> bool:
        return bool(self._all_probes)

    def busy(self) -> bool:
        return self._job is not None

    def _show_run(self) -> None:
        self.workspaces.open_workspace("results")
        if location := self._native_result or self._directory:
            self.result_path.setText(str(location))
            self.result_path.setToolTip(str(location))

    def _start(self) -> None:
        readiness, *_ = self._readiness()
        if not readiness.allowed:
            self._refresh_readiness()
            return
        try:
            key = self.engine.currentData()
            draft = self._draft_identity()
            if key == "vina":
                job = self._create_vina_job()
                if job is None:
                    return
            else:
                job = create_native_docking_job(*self._native_arguments(), Path(self.output.text().strip()))
            self._log_name = "vina.log" if key == "vina" else "docking.log"
            self._log_file = (job.directory / self._log_name).open("w", encoding="utf-8")
        except (OSError, ValueError, WorkflowError) as exc:
            self.status.setText(str(exc))
            return
        self._job = job
        self._run_identity = draft
        self._directory = job.directory
        self._step_index = 0
        self._cancelled = False
        self._pose_evidence = None
        self.results.setRowCount(0)
        self._native_result = None
        self._refresh_result_actions()
        self._set_result_columns(vina=key == "vina")
        self.stop.setText("Glide 停止方式" if key == "glide" else "停止对接")
        self.log.clear()
        for panel in self._configuration_panels:
            panel.setEnabled(False)
        self._show_run()
        self._refresh_readiness()
        self.stop.setEnabled(True)
        self.open_output.setEnabled(True)
        self._launch_step()

    def _create_vina_job(self) -> DockingJob | None:
        box = self._vina_geometry()
        draft = self._draft_identity()
        if math.prod(box.size) > 27000 and QMessageBox.question(
            self, "较大的搜索空间",
            "对接盒体积超过 27,000 Å³。大范围搜索通常需要提高搜索强度。继续运行？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        if draft != self._draft_identity() or not self._readiness()[0].allowed:
            self._refresh_readiness()
            return None
        options = self._vina_options()
        preparation = self.preparation.currentData()
        program = self.meeko_python if preparation == "meeko" else self.obabel
        return create_docking_job(
            Path(self.receptor.text().strip()), Path(self.ligand.text().strip()),
            Path(self.output.text().strip()), box, options, vina=self.vina.text(),
            preparation=preparation, preparation_program=program.text(), openbabel_program=self.obabel.text(),
        )

    def _launch_step(self) -> None:
        job = self._job
        step = job.steps[self._step_index]
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.status.setText(step.title + "中…")
        self._append_log(f"\n{step.title}\n" + repr(list(step.command)) + "\n")
        directory = job.working_directory if isinstance(job, NativeDockingJob) else job.directory
        self.process.setWorkingDirectory(str(directory))
        self.process.start(step.command[0], list(step.command[1:]))
        if isinstance(job, NativeDockingJob):
            self.process.closeWriteChannel()

    def _append_log(self, text: str) -> None:
        if not text:
            return
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText(text.replace("\r\n", "\n").replace("\r", "\n"))
        if self._log_file is not None:
            try:
                self._log_file.write(text)
                self._log_file.flush()
            except OSError as exc:
                handle, self._log_file = self._log_file, None
                try:
                    handle.close()
                except OSError:
                    pass
                self.log.appendPlainText(f"写入 {self._log_name} 失败：{exc}")

    def _read_output(self, *, final=False) -> None:
        data = bytes(self.process.readAllStandardOutput())
        if self._decoder is not None:
            self._append_log(self._decoder.decode(data, final=final))

    def _process_started(self) -> None:
        if self._cancelled:
            self.process.kill()

    def request_stop(self) -> None:
        job = self._job
        if job is None or self._cancelled:
            return
        if isinstance(job, NativeDockingJob) and job.engine == "glide":
            QMessageBox.information(
                self, "停止 Glide",
                "请在 Maestro 的 Job Monitor 停止此任务。AutoGMX 将继续等待 Job Control 返回。",
            )
            return
        if QMessageBox.question(
            self, "停止分子对接", "结束当前对接任务？已写出的日志和输入文件会保留。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes or self._job is not job:
            return
        self._cancelled = True
        self.stop.setEnabled(False)
        self.status.setText("正在停止对接…")
        if self.process.state() == QProcess.Running:
            self.process.kill()

    def _process_error(self, error) -> None:
        if self._job is not None and error == QProcess.FailedToStart:
            message = "对接已停止。" if self._cancelled else f"无法启动外部程序：{self.process.errorString()}"
            self._finish(message)

    def _process_finished(self, code: int, exit_status) -> None:
        job = self._job
        if job is None:
            return
        self._read_output(final=True)
        step = job.steps[self._step_index]
        if self._cancelled:
            self._finish("对接已停止。")
        elif code != 0 or exit_status != QProcess.NormalExit:
            self._finish(f"{step.title}失败（退出码 {code}）。请查看运行日志。")
        else:
            try:
                if isinstance(job, NativeDockingJob):
                    result = Path(step.output)
                    root = job.directory if result.is_relative_to(job.directory) else job.working_directory
                    validate_native_output(result, directory=root)
                    if self._step_index == len(job.steps) - 1:
                        self._show_native_result(job)
                        self._finish(f"{ENGINES[job.engine].title} 已生成原生结果。", completed=True)
                    else:
                        self._step_index += 1
                        self._launch_step()
                elif self._step_index == len(job.steps) - 1:
                    poses = save_docking_results(job.directory)
                    self._pose_evidence = (
                        job.directory, file_stamp(job.directory / "poses.pdbqt"),
                        file_stamp(job.directory / "docking.json"),
                    )
                    self._show_results(poses)
                    self.results.selectRow(0)
                    self._finish(f"对接完成。已保存 {len(poses)} 个构象，首选评分 {poses[0].affinity:g} kcal/mol。", completed=True)
                else:
                    validate_prepared_input(job.directory / step.output, ligand=step.output == "ligand.pdbqt")
                    self._step_index += 1
                    self._launch_step()
            except (ValueError, OSError, EOFError) as exc:
                self._finish(str(exc))

    def _show_native_result(self, job: NativeDockingJob) -> None:
        self._native_result = job.result
        self.result_path.setText(str(job.result))
        self.result_path.setToolTip(str(job.result))
        self.results.setRowCount(1)
        for column, value in enumerate((
            ENGINES[job.engine].title, job.result.name, f"{job.result.stat().st_size:,} B", "双击打开所在目录",
        )):
            item = QTableWidgetItem(value)
            item.setToolTip(str(job.result))
            self.results.setItem(0, column, item)

    def _show_results(self, poses: list[DockingPose]) -> None:
        self.results.setRowCount(len(poses))
        for row, pose in enumerate(poses):
            for column, value in enumerate((pose.rank, pose.affinity, pose.rmsd_lower, pose.rmsd_upper)):
                self.results.setItem(row, column, QTableWidgetItem(f"{value:g}"))

    def _refresh_result_actions(self):
        if not hasattr(self, "export_pose"):
            return
        self.export_pose.setEnabled(bool(self._pose_evidence and self.results.selectedItems() and not self.busy()))
        self.md_preparation.setEnabled(bool((self._pose_evidence or self._native_result) and not self.busy()))

    def _export_selected_pose(self):
        evidence = self._pose_evidence
        row = self.results.currentRow()
        if self.busy() or evidence is None or row < 0 or not self.results.selectedItems():
            return
        directory, poses, metadata = evidence
        name, _ = QFileDialog.getSaveFileName(
            self, "导出选中配体构象", str(directory / f"pose-{row + 1}.pdbqt"), "PDBQT (*.pdbqt)",
        )
        if not name or evidence != self._pose_evidence or self.busy():
            return
        try:
            if poses != file_stamp(directory / "poses.pdbqt") or metadata != file_stamp(directory / "docking.json"):
                raise ValueError("对接结果或来源记录已变化，无法导出当前选择。")
            target = Path(name).with_suffix(".pdbqt")
            companion = target.with_suffix(".provenance.json")
            if target.exists() or companion.exists():
                raise ValueError("请选择尚未使用的导出文件名。")
            pose = selected_docking_pose(directory, row + 1)
            record = json.loads((directory / "docking.json").read_text(encoding="utf-8"))
            record.update({
                "docking_job": str(directory), "pose_rank": row + 1, "pose_file": str(target),
                "structure_state": "docked_ligand_pdbqt_requires_complex_preparation",
            })
            with target.open("x", encoding="utf-8") as handle:
                handle.write(pose)
            try:
                with companion.open("x", encoding="utf-8") as handle:
                    json.dump(record, handle, ensure_ascii=False, indent=2)
            except OSError:
                target.unlink(missing_ok=True)
                raise
            self.status.setText(f"已导出构象 {row + 1} 和来源记录。")
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))

    def _guide_md_preparation(self):
        if self.busy() or not (self._pose_evidence or self._native_result):
            return
        if QMessageBox.question(
            self, "准备 MD 结构",
            "请在结构准备工具中保留同一坐标系的受体和所选配体，转换并核对复合物后，"
            "在 MD 页导入完整结构并执行预检。现在进入 MD 页？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) == QMessageBox.Yes:
            self.md_preparation_requested.emit()

    def _finish(self, message: str, *, completed: bool = False) -> None:
        self._append_log("\n" + message + "\n")
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None
        self._decoder = None
        self._job = None
        result_state = StepState.COMPLETED if completed else StepState.NOT_STARTED if self._cancelled else StepState.FAILED
        self._last_result = (self._run_identity, result_state)
        self._refresh_result_actions()
        for panel in self._configuration_panels:
            panel.setEnabled(True)
        self._refresh_readiness()
        self.stop.setEnabled(False)
        self.status.setText(message)

    def _open_directory(self) -> None:
        if self._directory is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._directory)))
