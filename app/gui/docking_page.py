"""AutoDock Vina preparation, parameter selection and results in the desktop UI."""

from __future__ import annotations

import codecs
import math
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from app.paths import is_frozen
from workflow.docking import (
    LIGAND_SUFFIXES, RECEPTOR_SUFFIXES, REFERENCE_SUFFIXES, DockingBox, DockingJob,
    DockingPose, VinaOptions, create_docking_job, fit_docking_box, load_vina_box,
    save_docking_results, validate_prepared_input,
)
from workflow.errors import WorkflowError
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
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._job: DockingJob | None = None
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
        title = QLabel("分子对接")
        title.setObjectName("PageTitle")
        outer.addWidget(title)

        self.inputs = QWidget()
        controls = QVBoxLayout(self.inputs)
        controls.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.inputs)
        files, form = self._group("受体与配体")
        self.receptor = self._structure_field(RECEPTOR_SUFFIXES)
        self.ligand = self._structure_field(LIGAND_SUFFIXES)
        form.addRow("蛋白受体", self._browse_row(self.receptor, "选择蛋白受体", _filter(RECEPTOR_SUFFIXES)))
        form.addRow("小分子配体", self._browse_row(self.ligand, "选择小分子配体", _filter(LIGAND_SUFFIXES)))
        self.output = QLineEdit(str(Path.home() / "AutoGMX-Docking"))
        form.addRow("输出父目录", self._browse_row(self.output, "选择对接输出目录", directory=True))
        self.vina = QLineEdit(shutil.which("vina") or "")
        self.vina.setPlaceholderText("AutoDock Vina 1.2+ 可执行文件")
        form.addRow("Vina 程序", self._browse_row(self.vina, "选择 Vina 可执行文件"))
        controls.addWidget(files)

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
        form.addRow(self._row(reference, receptor_box, import_box))
        controls.addWidget(box_group)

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
        self.preparation.setToolTip("PDBQT 输入直接使用。Meeko 的配体输入须已有 3D 坐标和显式氢。")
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
        self._update_preparation()
        self.advanced.setVisible(False)
        advanced_toggle.toggled.connect(self.advanced.setVisible)
        form.addRow(self.advanced)
        controls.addWidget(parameters)

        self.start = QPushButton("开始对接")
        self.start.setObjectName("Primary")
        self.start.clicked.connect(self._start)
        self.stop = QPushButton("停止")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.request_stop)
        self.open_output = QPushButton("打开结果目录")
        self.open_output.setEnabled(False)
        self.open_output.clicked.connect(self._open_directory)
        outer.addWidget(self._row(self.start, self.stop, self.open_output))
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.results = QTableWidget(0, 4)
        self.results.setHorizontalHeaderLabels(("排名", "亲和力（kcal/mol）", "RMSD 下界（Å）", "RMSD 上界（Å）"))
        self.results.setEditTriggers(QTableWidget.NoEditTriggers)
        self.results.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.results.setMinimumHeight(160)
        outer.addWidget(self.results)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setObjectName("Console")
        self.log.setMaximumBlockCount(800)
        self.log.setMinimumHeight(130)
        outer.addWidget(self.log, 1)

    @staticmethod
    def _group(title: str) -> tuple[QGroupBox, QFormLayout]:
        group = QGroupBox(title)
        return group, QFormLayout(group)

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
        form = self.advanced.layout()
        form.setRowVisible(self._meeko_row, meeko)
        form.setRowVisible(self._obabel_row, not meeko)
        self.preparation_note.setText(
            "使用已清理的蛋白；配体 SDF/MOL2 应包含 3D 坐标及显式氢。PDBQT 直接使用。"
            if meeko else "使用已清理的蛋白和已有 3D 坐标的配体。转换时补氢，运行前请核对质子化与金属位点。"
        )

    def _apply_preset(self) -> None:
        if (value := self.preset.currentData()) is not None:
            self.exhaustiveness.setValue(value)

    def _match_preset(self, value: int) -> None:
        index = self.preset.findData(value)
        self.preset.setCurrentIndex(index if index >= 0 else self.preset.count() - 1)

    def _show_box(self, box: DockingBox) -> None:
        if any(not field.minimum() <= value <= field.maximum() for field, value in zip(self.size, box.size)):
            raise ValueError("对接盒边长超出可编辑范围（0.001–1000 Å）。")
        for field, value in zip(self.center, box.center):
            field.setText(f"{value:.9g}")
        for field, value in zip(self.size, box.size):
            field.setValue(value)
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

    def busy(self) -> bool:
        return self._job is not None

    def _start(self) -> None:
        if self.busy():
            return
        try:
            if not self.output.text().strip():
                raise ValueError("请选择输出父目录。")
            try:
                center = tuple(float(field.text()) for field in self.center)
            except ValueError as exc:
                raise ValueError("请输入三轴中心坐标，或先计算、导入一个对接盒。") from exc
            box = DockingBox(center, tuple(field.value() for field in self.size))
            if math.prod(box.size) > 27000 and QMessageBox.question(
                self, "较大的搜索空间",
                "对接盒体积超过 27,000 Å³。大范围搜索通常需要提高搜索强度。继续运行？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
            options = VinaOptions(
                exhaustiveness=self.exhaustiveness.value(), num_modes=self.num_modes.value(),
                energy_range=self.energy_range.value(), min_rmsd=self.min_rmsd.value(),
                spacing=self.spacing.value(),
                cpu=self.cpu.value(), seed=self.seed.value(), scoring=self.scoring.currentData(),
            )
            preparation = self.preparation.currentData()
            program = self.meeko_python if preparation == "meeko" else self.obabel
            job = create_docking_job(
                Path(self.receptor.text().strip()), Path(self.ligand.text().strip()),
                Path(self.output.text().strip()), box, options, vina=self.vina.text(),
                preparation=preparation, preparation_program=program.text(),
            )
            self._log_file = (job.directory / "vina.log").open("w", encoding="utf-8")
        except (OSError, ValueError, WorkflowError) as exc:
            self.status.setText(str(exc))
            return
        self._job = job
        self._directory = job.directory
        self._step_index = 0
        self._cancelled = False
        self.results.setRowCount(0)
        self.log.clear()
        self.inputs.setEnabled(False)
        self.start.setEnabled(False)
        self.stop.setEnabled(True)
        self.open_output.setEnabled(True)
        self._launch_step()

    def _launch_step(self) -> None:
        job = self._job
        step = job.steps[self._step_index]
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.status.setText(step.title + "中…")
        self._append_log(f"\n{step.title}\n" + repr(list(step.command)) + "\n")
        self.process.setWorkingDirectory(str(job.directory))
        self.process.start(step.command[0], list(step.command[1:]))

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
                self.log.appendPlainText(f"写入 vina.log 失败：{exc}")
                self._log_file = None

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
                if self._step_index == len(job.steps) - 1:
                    poses = save_docking_results(job.directory)
                    self._show_results(poses)
                    self._finish(f"对接完成。已保存 {len(poses)} 个构象，首选评分 {poses[0].affinity:g} kcal/mol。")
                else:
                    validate_prepared_input(job.directory / step.output, ligand=step.output == "ligand.pdbqt")
                    self._step_index += 1
                    self._launch_step()
            except (ValueError, OSError) as exc:
                self._finish(str(exc))

    def _show_results(self, poses: list[DockingPose]) -> None:
        self.results.setRowCount(len(poses))
        for row, pose in enumerate(poses):
            for column, value in enumerate((pose.rank, pose.affinity, pose.rmsd_lower, pose.rmsd_upper)):
                self.results.setItem(row, column, QTableWidgetItem(f"{value:g}"))

    def _finish(self, message: str) -> None:
        self._append_log("\n" + message + "\n")
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None
        self._decoder = None
        self._job = None
        self.inputs.setEnabled(True)
        self.start.setEnabled(True)
        self.stop.setEnabled(False)
        self.status.setText(message)

    def _open_directory(self) -> None:
        if self._directory is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._directory)))
