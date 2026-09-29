"""Asynchronous installation wizard backed by the same audited installer CLI."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QByteArray, QProcess, QSettings, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QPushButton,
    QSplitter, QVBoxLayout, QWidget, QWizard, QWizardPage,
)

from .safe_inputs import WheelSafeComboBox

from installer.install_progress import parse_progress_line
from app.paths import script_process_command

from .theme import PALETTE

ROOT = Path(__file__).resolve().parents[2]


class StageRail(QFrame):
    """Four-step calibration rail shared by every installer page."""

    STAGES = ("检测电脑", "选择方案", "安装组件", "运行验证")

    def __init__(self, active: int) -> None:
        super().__init__()
        self.setObjectName("InstallerStageRail")
        self.labels: list[QLabel] = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(5)
        for index, title in enumerate(self.STAGES):
            label = QLabel(f"{index + 1:02d}  {title}")
            label.setAccessibleName(f"安装步骤 {index + 1}：{title}")
            self.labels.append(label)
            layout.addWidget(label, 1)
        self.set_active(active)

    def set_active(self, active: int) -> None:
        for index, label in enumerate(self.labels):
            label.setProperty("stageState", "done" if index < active else "active" if index == active else "next")
            label.style().unpolish(label)
            label.style().polish(label)


class ProcessPage(QWizardPage):
    def __init__(self, title: str, command: str) -> None:
        super().__init__()
        self.setTitle(title)
        self.command = command
        self.stage = {"detect": 0, "plan": 1, "install": 2}.get(command, 3)
        self.output = QPlainTextEdit(readOnly=True)
        self.output.setObjectName("Console")
        self.output.setAccessibleName("安装实时日志")
        self.status = QLabel("进入此页面后将自动开始。")
        self.status.setObjectName("InstallerStatus")
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.retry = QPushButton("重试当前步骤")
        self.retry.setObjectName("Secondary")
        self.retry.setVisible(False)
        self.retry.clicked.connect(self.initializePage)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        self.rail = StageRail(self.stage)
        status_panel = QWidget()
        status_layout = QVBoxLayout(status_panel)
        status_layout.setContentsMargins(0, 0, 0, 2)
        status_layout.addWidget(self.rail)
        status_layout.addWidget(self.status)
        status_layout.addWidget(self.progress)
        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.setObjectName("AdjustablePanelSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(10)
        self.splitter.addWidget(status_panel)
        self.splitter.addWidget(self.output)
        self.splitter.setSizes([160, 380])
        self.splitter.handle(1).setToolTip("上下拖动：调整安装状态区与实时日志区的高度")
        self._ui_settings = QSettings("AutoGMX", "AutoGMX")
        saved_splitter = self._ui_settings.value("ui/install_splitter_state")
        if isinstance(saved_splitter, QByteArray):
            self.splitter.restoreState(saved_splitter)
        self.splitter.splitterMoved.connect(
            lambda _position, _index: self._ui_settings.setValue(
                "ui/install_splitter_state", self.splitter.saveState(),
            )
        )
        layout.addWidget(self.splitter, 1)
        layout.addWidget(self.retry)
        self.process: QProcess | None = None
        self._complete = False

    def isComplete(self) -> bool:  # noqa: N802 - Qt API
        return self._complete

    def initializePage(self) -> None:  # noqa: N802 - Qt API
        self._complete = False; self.completeChanged.emit(); self.output.clear()
        self.retry.setVisible(False)
        self.wizard().button(QWizard.BackButton).setEnabled(False)
        self.rail.set_active(self.stage)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        mode = self.wizard().field("mode") or "auto"
        runtime_prefix = Path(
            getattr(self.wizard(), "runtime_prefix", ROOT / "runtime")
        ).expanduser().resolve()
        args = [
            str(ROOT / "install.py"), self.command,
            "--prefix", str(runtime_prefix),
        ]
        if self.command in {"plan", "install"}:
            args += ["--mode", str(mode)]
            args += [
                "--gromacs-acceleration",
                str(self.wizard().field("gromacs_acceleration") or "auto"),
            ]
            args += [
                "--gromacs-version",
                str(self.wizard().field("gromacs_version") or "auto"),
            ]
            gromacs_prefix = str(self.wizard().field("gromacs_prefix") or "").strip()
            if gromacs_prefix:
                args += ["--gromacs-prefix", gromacs_prefix]
            if self.wizard().field("with_ligand_environment"):
                args.append("--with-ligand-environment")
            if self.wizard().field("install_build_tools"):
                args.append("--install-build-tools")
        if self.command == "install":
            args.append("--yes")
            if self.wizard().field("remove_old_environment"):
                args.append("--remove-old-environment")
            if self.wizard().field("configure_path"):
                args.append("--configure-path")
            if self.wizard().field("allow_admin"):
                args.append("--allow-admin")
        self.status.setText(f"正在{self.title()}。窗口可以保持在后台，完成后会自动启用“继续”。")
        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(ROOT))
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._process_error)
        program, process_args = script_process_command(args)
        self.process.start(program, process_args)

    def _read(self) -> None:
        if self.process:
            text = bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
            self.output.appendPlainText(text)
            for line in text.splitlines():
                payload = parse_progress_line(line)
                if payload is None:
                    continue
                try:
                    percent = max(0, min(100, int(payload.get("percent", 0))))
                except (TypeError, ValueError):
                    percent = 0
                stage = str(payload.get("stage") or self.title())
                self.progress.setRange(0, 100)
                self.progress.setValue(percent)
                self.status.setText(f"{stage} · {percent}%")

    def _finished(self, code: int) -> None:
        self._read()
        self._complete = code == 0
        if code == 0 and self.command == "install":
            self.rail.set_active(3)
        self.progress.setRange(0, 100)
        self.progress.setValue(100 if code == 0 else 0)
        self.status.setText(
            "此步骤已完成。选择“继续”进入下一阶段。"
            if code == 0 else
            f"失败（退出码 {code}）。请查看末尾日志；修正设置后可点击“重试当前步骤”。"
        )
        self.retry.setVisible(code != 0)
        self.wizard().button(QWizard.BackButton).setEnabled(True)
        self.completeChanged.emit()

    def _process_error(self, _error) -> None:
        if self.process and self.process.state() != QProcess.NotRunning:
            return
        self._complete = False
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.status.setText("无法启动安装进程。请确认私有 Python 与项目文件完整，然后重试。")
        self.retry.setVisible(True)
        self.wizard().button(QWizard.BackButton).setEnabled(True)
        self.completeChanged.emit()

    def cleanupPage(self) -> None:  # noqa: N802 - Qt API
        if self.process and self.process.state() != QProcess.NotRunning:
            self.process.terminate()
            if not self.process.waitForFinished(2000):
                self.process.kill()
        self.wizard().button(QWizard.BackButton).setEnabled(True)


class ModePage(QWizardPage):
    def __init__(self, default_gromacs_prefix: Path | None = None) -> None:
        super().__init__(); self.setTitle("选择安装方案")
        label = QLabel(
            "“自动”会优先复用宿主机已检测到的 GROMACS；缺少合格版本时安装到本地目录，"
            "不会自动转入 WSL、Docker 或虚拟机。"
        )
        label.setObjectName("InstallerIntro")
        label.setWordWrap(True)
        self.mode = WheelSafeComboBox()
        self.mode.addItems(["auto", "existing", "source", "micromamba", "system", "wsl", "docker"])
        self.registerField("mode", self.mode, "currentText", self.mode.currentTextChanged)
        location = QLabel(
            "可以单独指定 GROMACS 的安装目录。留空时使用运行环境下的默认位置；"
            "Micromamba/WSL 模式会把含 GROMACS 的隔离科学环境放在该目录。"
        )
        location.setWordWrap(True)
        self.gromacs_prefix = QLineEdit()
        self.gromacs_prefix.setPlaceholderText("选择新安装 GROMACS 的本机目录")
        if default_gromacs_prefix is not None:
            self.gromacs_prefix.setText(str(default_gromacs_prefix))
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._choose_gromacs_prefix)
        path_row = QHBoxLayout()
        path_row.addWidget(self.gromacs_prefix)
        path_row.addWidget(browse)
        self.registerField("gromacs_prefix", self.gromacs_prefix)
        version_label = QLabel(
            "GROMACS 版本：auto 安装最新兼容版本；也可选择或输入 2020+ 的具体版本。"
        )
        version_label.setWordWrap(True)
        self.gromacs_version = WheelSafeComboBox()
        self.gromacs_version.setEditable(True)
        self.gromacs_version.addItems(["auto", "2026.3", "2026.0", "2025.4", "2025.3", "2025.2", "2024.5"])
        self.registerField(
            "gromacs_version", self.gromacs_version,
            "currentText", self.gromacs_version.currentTextChanged,
        )
        acceleration_label = QLabel(
            "GROMACS 加速版本：auto 会在宿主机检测 NVIDIA/CUDA；"
            "本机 CUDA Toolkit 不可用时自动回退 CPU。"
        )
        acceleration_label.setWordWrap(True)
        self.gromacs_acceleration = WheelSafeComboBox()
        self.gromacs_acceleration.addItems(["auto", "cuda", "cpu"])
        self.registerField(
            "gromacs_acceleration", self.gromacs_acceleration,
            "currentText", self.gromacs_acceleration.currentTextChanged,
        )
        self.configure_path = QCheckBox(
            "安装完成后自动把 GROMACS 加入 PATH（Linux/WSL 写入 shell 配置，Windows 更新用户 PATH）"
        )
        self.configure_path.setChecked(True)
        self.configure_path.setToolTip(
            "不勾选也会在安装目录生成 activate-autogmx.sh / .ps1，可手动 source 使用。"
        )
        self.registerField("configure_path", self.configure_path)
        self.with_ligand_environment = QCheckBox(
            "可选：安装 WSL2 自动配体环境（AmberTools、ACPYPE、Open Babel）"
        )
        self.with_ligand_environment.setChecked(False)
        self.with_ligand_environment.setToolTip(
            "不勾选仍可使用已有 GROMACS 并导入审定的 ITP/GRO。电脑没有 WSL2 时，"
            "启用此项需要管理员权限并可能重启；也可稍后从环境管理安装。"
        )
        self.registerField("with_ligand_environment", self.with_ligand_environment)
        self.install_build_tools = QCheckBox(
            "缺少时自动安装 VS 2022 C++ Build Tools（winget 或 Python 官方下载）"
        )
        self.install_build_tools.setChecked(False)
        self.install_build_tools.setToolTip(
            "仅在 Windows 本机缺少 C/C++ 编译器且安装方案需要源码构建时执行；"
            "还必须明确勾选允许管理员操作。已有合格工具链时只检测和复用。"
        )
        self.registerField("install_build_tools", self.install_build_tools)
        self.allow_admin = QCheckBox("允许执行安装计划中明确列出的管理员操作")
        self.allow_admin.setChecked(False)
        self.registerField("allow_admin", self.allow_admin)
        self.remove_old_environment = QCheckBox(
            "安装前卸载旧 AutoGMX 私有环境（保留外部 GROMACS、WSL、系统 Python 和项目）"
        )
        self.remove_old_environment.setChecked(False)
        self.remove_old_environment.setToolTip(
            "删除所选 runtime 的旧 Python/Conda、Micromamba 状态及专属缓存；"
            "不会删除位于该私有环境之外的 GROMACS、WSL 发行版、源码或模拟项目；"
            "封装在待删 Conda 环境内的 GROMACS 会在重装时恢复。"
        )
        self.registerField("remove_old_environment", self.remove_old_environment)
        self.scope = QLabel()
        self.scope.setWordWrap(True)
        self.scope.setObjectName("Hint")
        self.with_ligand_environment.toggled.connect(self._update_scope)
        self.install_build_tools.toggled.connect(self._update_scope)
        self.allow_admin.toggled.connect(self._update_scope)
        self.mode.currentTextChanged.connect(self._update_scope)
        self._update_scope()

        target_group = QGroupBox("安装目标")
        target_form = QFormLayout(target_group)
        target_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        target_form.addRow("安装模式", self.mode)
        target_form.addRow("GROMACS 位置", path_row)
        target_form.addRow("", location)

        compute_group = QGroupBox("计算环境")
        compute_form = QFormLayout(compute_group)
        compute_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        compute_form.addRow("GROMACS 版本", self.gromacs_version)
        compute_form.addRow("加速方式", self.gromacs_acceleration)
        compute_form.addRow("", version_label)
        compute_form.addRow("", acceleration_label)

        optional_group = QGroupBox("可选组件与系统权限")
        optional_layout = QVBoxLayout(optional_group)
        analysis_note = QLabel(
            "核心分析环境会自动安装：NumPy、SciPy、Pandas、Matplotlib、Seaborn、"
            "Plotly、Pillow、MDAnalysis、ImageIO、私有 FFmpeg 和报告工具，"
            "并逐项验证 GROMACS 分析命令。"
        )
        analysis_note.setWordWrap(True)
        analysis_note.setObjectName("Hint")
        optional_layout.addWidget(analysis_note)
        optional_layout.addWidget(self.with_ligand_environment)
        optional_layout.addWidget(self.install_build_tools)
        optional_layout.addWidget(self.remove_old_environment)
        optional_layout.addWidget(self.configure_path)
        optional_layout.addWidget(self.allow_admin)
        optional_layout.addWidget(self.scope)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(StageRail(1))
        layout.addWidget(label)
        layout.addWidget(target_group)
        layout.addWidget(compute_group)
        layout.addWidget(optional_group)
        layout.addStretch()

    def _update_scope(self, _value=None) -> None:
        if self.with_ligand_environment.isChecked():
            text = (
                "完整安装：将检查/安装 WSL2 配体工具。若系统尚无 WSL2，安装计划会要求"
                "管理员权限和重启；必须先在计划页确认。"
            )
        elif self.mode.currentText() == "existing":
            text = "兼容核心安装：复用已有 GROMACS，不安装 WSL2，不要求重启。"
        else:
            text = "核心安装：暂不安装 WSL2 配体工具，以后可在环境管理中添加。"
        if self.allow_admin.isChecked():
            text += " 已允许计划中列出的管理员操作。"
        if self.install_build_tools.isChecked():
            text += " 缺少 MSVC 时将先安装 VS 2022 C++ Build Tools。"
        self.scope.setText(text)

    def _choose_gromacs_prefix(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择 GROMACS 安装目录", self.gromacs_prefix.text())
        if path:
            self.gromacs_prefix.setText(path)


class InstallWizard(QWizard):
    def __init__(self, parent=None, *, runtime_prefix: Path | None = None) -> None:
        super().__init__(parent)
        self.runtime_prefix = Path(
            runtime_prefix or os.environ.get("AUTOGMX_RUNTIME_PREFIX", ROOT / "runtime")
        ).expanduser().resolve()
        self.setWindowTitle("AutoGMX 安装向导")
        self.setWizardStyle(QWizard.ModernStyle)
        self.setOption(QWizard.NoBackButtonOnStartPage, True)
        self.setButtonText(QWizard.NextButton, "继续 →")
        self.setButtonText(QWizard.BackButton, "← 返回")
        self.setButtonText(QWizard.CancelButton, "取消")
        self.setButtonText(QWizard.FinishButton, "完成")
        self.resize(920, 680)
        self.setMinimumSize(820, 600)
        self.setSizeGripEnabled(True)
        self._window_settings = QSettings("AutoGMX", "AutoGMX")
        saved_geometry = self._window_settings.value("ui/install_wizard_geometry")
        if isinstance(saved_geometry, QByteArray):
            self.restoreGeometry(saved_geometry)
        p = PALETTE
        self.setStyleSheet(f"""
            QFrame#InstallerStageRail {{ background: {p['console_bg']}; border-radius: 8px; }}
            QFrame#InstallerStageRail QLabel {{ padding: 8px 10px; border-radius: 5px; font-weight: 600; }}
            QFrame#InstallerStageRail QLabel[stageState="active"] {{ background: {p['accent']}; color: #FFFFFF; }}
            QFrame#InstallerStageRail QLabel[stageState="done"] {{ background: #143F43; color: #8AD3CE; }}
            QFrame#InstallerStageRail QLabel[stageState="next"] {{ background: #17303A; color: #91A8B3; }}
            QLabel#InstallerHero {{ color: {p['ink']}; font-size: 20pt; font-weight: 800; }}
            QLabel#InstallerIntro {{ color: {p['muted']}; font-size: 10pt; }}
            QLabel#InstallerStatus {{ background: {p['accent_soft']}; color: {p['accent_dk']}; padding: 9px 11px; border-radius: 6px; font-weight: 600; }}
            QGroupBox {{ background: {p['surface']}; border: 1px solid {p['border']}; border-radius: 8px; margin-top: 12px; padding: 12px 10px 8px 10px; font-weight: 700; }}
            QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 5px; color: {p['accent_dk']}; }}
        """)
        welcome = QWizardPage(); welcome.setTitle("准备 AutoGMX 计算环境")
        hero = QLabel("从这台电脑，到可运行的分子动力学工作站")
        hero.setObjectName("InstallerHero")
        intro = QLabel(
            "向导将依次检测宿主机 GROMACS、选择 CPU/CUDA 与本地安装位置、执行安装并验证环境。"
            "配体参数化工具可以本次安装，也可以稍后从环境管理中添加。"
        )
        intro.setObjectName("InstallerIntro")
        intro.setWordWrap(True)
        welcome_layout = QVBoxLayout(welcome)
        welcome_layout.setSpacing(14)
        welcome_layout.addWidget(StageRail(0))
        welcome_layout.addWidget(hero)
        welcome_layout.addWidget(intro)
        welcome_layout.addStretch()
        self.addPage(welcome)
        self.addPage(ProcessPage("系统检测", "detect"))
        default_gromacs = self.runtime_prefix / (
            "gromacs-windows" if os.name == "nt" else "gromacs"
        )
        self.addPage(ModePage(default_gromacs))
        self.addPage(ProcessPage("安装计划", "plan"))
        self.addPage(ProcessPage("下载、安装与自检", "install"))

    def done(self, result: int) -> None:
        self._window_settings.setValue("ui/install_wizard_geometry", self.saveGeometry())
        super().done(result)
