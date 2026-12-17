"""Monitor and resume a prepared GROMACS project inside the main window."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QVBoxLayout, QWidget)

from app.paths import is_frozen, program_dir
from config.version_policy import extract_gromacs_version, is_supported_gromacs_version
from workflow.task_readiness import TaskReadiness, file_stamp
from workflow.prepared_md import (ACTIVE, BINARY, LIBRARIES, STAGES, STOP, TOOL,
                                  checkpoint_step_from_log, last_step, load_project,
                                  read_settings, read_status, read_tail, runner_active)

LABELS = {'ready': '等待开始', 'preprocessing': '生成阶段输入', 'running': '运行中',
          'completed': '已完成', 'failed': '失败', 'stopping': '正在保存检查点', 'paused': '已暂停'}


class PreparedMdPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.root: Path | None = None
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read_output)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)
        self.process_output = ''
        self.process_failure = ''
        self.last_text = ''
        self._runtime_stamp = None
        self._runtime_dispatch = None
        self._runtime_detail = ""
        self.runtime_probe = QProcess(self)
        self.runtime_probe.setProcessChannelMode(QProcess.MergedChannels)
        self.runtime_probe.finished.connect(self._runtime_probe_finished)
        self.runtime_probe.errorOccurred.connect(self._runtime_probe_error)
        self._probe_timer = QTimer(self)
        self._probe_timer.setSingleShot(True)
        self._probe_timer.timeout.connect(self.runtime_probe.kill)

        layout = QVBoxLayout(self)
        heading = QLabel('接管已准备的 MD 项目')
        heading.setObjectName('PageTitle')
        layout.addWidget(heading)
        self.project = QLabel('选择已准备项目的 prepared-md.json，继续已有阶段。')
        self.project.setTextFormat(Qt.PlainText)
        self.project.setWordWrap(True)
        layout.addWidget(self.project)
        actions = QHBoxLayout()
        self.choose = QPushButton('打开已准备项目…')
        self.choose.clicked.connect(self._select_project)
        self.check_runtime = QPushButton('检查 WSL 环境')
        self.check_runtime.clicked.connect(self._check_runtime)
        self.start = QPushButton('开始 / 继续 MD')
        self.start.setObjectName('Primary')
        self.start.clicked.connect(self._start)
        self.stop = QPushButton('安全暂停')
        self.stop.clicked.connect(self._stop)
        self.log_dir = QPushButton('打开项目目录')
        self.log_dir.clicked.connect(self._open_project)
        for button in (self.choose, self.check_runtime, self.start, self.stop, self.log_dir):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        self.stage = QLabel('尚未打开项目。')
        self.stage.setTextFormat(Qt.PlainText)
        self.stage.setWordWrap(True)
        layout.addWidget(self.stage)
        self.readiness = QLabel()
        self.readiness.setTextFormat(Qt.PlainText)
        self.readiness.setWordWrap(True)
        self.readiness.setObjectName('Hint')
        layout.addWidget(self.readiness)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        layout.addWidget(self.progress)
        self.completed = QLabel()
        self.completed.setWordWrap(True)
        layout.addWidget(self.completed)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setObjectName('Console')
        self.log.setMaximumBlockCount(350)
        layout.addWidget(self.log, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(1500)
        self._refresh()

    def busy(self) -> bool:
        return self.process.state() != QProcess.NotRunning

    def _select_project(self):
        if self.busy():
            return
        filename, _ = QFileDialog.getOpenFileName(self, '打开已准备的 MD 项目', '', '项目 (prepared-md.json)')
        if filename:
            self.open_project(Path(filename))

    def open_project(self, path: Path) -> None:
        if self.busy():
            return
        try:
            root = load_project(path)
        except (OSError, KeyError, ValueError) as exc:
            self.stage.setText(str(exc))
            return
        self.root = root
        self.process_output = ''
        self.process_failure = ''
        self.project.setText(str(root))
        self._refresh()

    def _open_project(self):
        if self.root:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.root)))

    @staticmethod
    def _wsl_command():
        return Path(os.environ.get("SystemRoot", "")) / "System32" / "wsl.exe"

    def checking_environment(self):
        return self._runtime_dispatch is not None

    def _runtime_ready(self):
        return self._runtime_stamp is not None and self._runtime_stamp == file_stamp(self._wsl_command())

    def _check_runtime(self):
        if self.busy() or self.checking_environment():
            return
        command = self._wsl_command()
        self._runtime_stamp = None
        self._runtime_dispatch = file_stamp(command)
        if self._runtime_dispatch is None:
            self._runtime_detail = "找不到 Windows 的 WSL 启动程序。"
            self._refresh()
            return
        self._runtime_detail = ""
        self.runtime_probe.start(str(command), [
            "-d", "Ubuntu", "--exec", "env", f"LD_LIBRARY_PATH={LIBRARIES}:/usr/lib/wsl/lib",
            f"GMXLIB={TOOL}/share/gromacs/top", BINARY, "--version",
        ])
        self._probe_timer.start(45000)
        self._refresh()

    def _runtime_probe_finished(self, code, status):
        stamp, self._runtime_dispatch = self._runtime_dispatch, None
        self._probe_timer.stop()
        output = bytes(self.runtime_probe.readAllStandardOutput()).decode("utf-8", errors="replace")
        version = extract_gromacs_version(output)
        if code == 0 and status == QProcess.NormalExit and version and is_supported_gromacs_version(version):
            self._runtime_stamp = stamp
            self._runtime_detail = f"Ubuntu · GROMACS {version}"
        else:
            self._runtime_detail = f"WSL GROMACS 检测失败。{output.strip()[-400:] or self.runtime_probe.errorString()}"
        self._refresh()

    def _runtime_probe_error(self, error):
        if error == QProcess.FailedToStart:
            self._runtime_probe_finished(-1, QProcess.CrashExit)

    def _start_readiness(self):
        if self.root is None:
            return TaskReadiness(('请选择已准备项目。',))
        try:
            load_project(self.root / 'prepared-md.json')
            state = read_status(self.root)
            return TaskReadiness.evaluate(
                (not self.busy() and not runner_active(self.root), '项目已有运行器，请等待退出。'),
                (self._runtime_ready(), '正在验证 WSL GROMACS。' if self.checking_environment()
                 else '请先验证接管项目所用的 WSL GROMACS。'),
                ((state['stage'], state['status']) != ('md_100ns', 'completed'), '项目已完成。'),
            )
        except (OSError, KeyError, ValueError) as exc:
            return TaskReadiness((str(exc),))

    def _start(self):
        if not self._start_readiness().allowed:
            self._refresh()
            return
        self.process_output = ''
        self.process_failure = ''
        if is_frozen():
            program = program_dir() / 'autogmx-cli.exe'
            args = ['prepared-md', str(self.root / 'prepared-md.json')]
        else:
            program = Path(sys.executable)
            console = program.with_name('python.exe')
            if console.is_file():
                program = console
            args = ['-u', '-m', 'app.cli', 'prepared-md', str(self.root / 'prepared-md.json')]
        self.process.setWorkingDirectory(str(program_dir()))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('PYTHONUTF8', '1')
        environment.insert('PYTHONIOENCODING', 'utf-8')
        self.process.setProcessEnvironment(environment)
        self.process.start(str(program), args)
        self._refresh()

    def _stop(self):
        if not self.busy() or not self.root or not self.stop.isEnabled():
            return
        if QMessageBox.question(self, '安全暂停', '保存检查点后暂停此项目？') != QMessageBox.Yes:
            return
        if not self.busy() or not self.stop.isEnabled():
            return
        try:
            (self.root / STOP).touch()
        except OSError as exc:
            self.process_output = str(exc)
        self._refresh()

    def _process_error(self, _error):
        self.process_failure = self.process.errorString()
        self._refresh()

    def _process_finished(self, code, exit_status):
        if code != 0 and exit_status == QProcess.NormalExit:
            self.process_failure = f'运行器已退出（退出码 {code}）'
        self._read_output()
        self._refresh()

    def _read_output(self):
        self.process_output = (self.process_output + bytes(self.process.readAllStandardOutput()).decode('utf-8', 'replace'))[-4000:]
        self._refresh()

    def _refresh(self, *_args):
        self.choose.setEnabled(not self.busy())
        self.check_runtime.setEnabled(not self.busy() and not self.checking_environment())
        readiness = self._start_readiness()
        self.start.setEnabled(readiness.allowed)
        note = readiness.describe('已准备项目可启动或继续。')
        if self._runtime_detail:
            note += "\n" + self._runtime_detail
        self.readiness.setText(note)
        self.stop.setEnabled(False)
        self.log_dir.setEnabled(self.root is not None)
        if not self.root:
            return
        try:
            state = read_status(self.root)
            running = runner_active(self.root)
            run = self.root / 'run'
            key = state['stage']
            label = next(label for stage, label, *_ in STAGES if stage == key)
            status = state['status']
            stop_requested = (self.root / STOP).is_file()
            owns_runner = self.busy() and state.get('pid') == self.process.processId()
            if self.busy() and not owns_runner:
                shown_status = '正在启动运行器'
            elif self.process_failure and not running and status != 'failed':
                shown_status = self.process_failure
            elif running and status in ACTIVE and stop_requested and status != 'stopping':
                shown_status = '已请求暂停，正在等待当前操作结束'
            elif status in ACTIVE and not running:
                shown_status = '运行器已退出 · 可尝试继续'
            else:
                shown_status = LABELS.get(status, status)
            self.stop.setEnabled(owns_runner and status in ACTIVE and not stop_requested)
            self.stage.setText(f'{label} · {shown_status}')
            rows = read_tail(run / f'{key}.log')
            step = max(last_step(rows), checkpoint_step_from_log(rows))
            settings = read_settings(run, key)
            target = int(settings['nsteps'])
            if 'dt' in settings:
                dt = float(settings['dt'])
                scale, unit = (1000, 'ns') if key == 'md_100ns' else (1, 'ps')
                self.progress.setFormat(f'{step * dt / scale:.2f} / {target * dt / scale:.2f} {unit} · %p%')
            else:
                self.progress.setFormat(f'{step:,} / {target:,} 步 · %p%')
            self.progress.setValue(1000 if status == 'completed' else
                                   min(1000, round(1000 * step / target)) if target > 0 else 0)
            done = [label for stage, label, *_ in STAGES if (run / f'{stage}.complete').is_file()]
            self.completed.setText('已完成  ' + '、'.join(done) if done else '')
            errors = state.get('error') if status == 'failed' else ''
            live = read_tail(self.root / 'logs' / f'{key}-grompp.log', 2000) if status == 'preprocessing' else ''
            lines = '\n'.join(rows.strip().splitlines()[-50:])
            text = '\n'.join(part for part in (errors, live or lines, self.process_output, self.process_failure) if part)
            if text != self.last_text:
                self.log.setPlainText(text)
                self.log.moveCursor(QTextCursor.End)
                self.last_text = text
        except (OSError, KeyError, ValueError, StopIteration) as exc:
            self.stage.setText(f'无法读取项目状态：{exc}')
