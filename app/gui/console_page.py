"""Project console: asynchronous CLI jobs, never an embedded system shell."""
from __future__ import annotations

import codecs
import platform
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QMenu,
)
from app.console import ConsoleCommand, WRITE_COMMANDS, console_help, parse_console_line, resolve_console_project
from app.paths import console_process_command, program_dir
from version import __version__


class ConsoleLineEdit(QLineEdit):
    """Reject multiline clipboard text before QLineEdit can collapse it."""
    rejected = Signal(str)

    def insertFromMimeData(self, source):  # noqa: N802
        text = source.text()
        if any(ord(c) < 32 for c in text):
            self.rejected.emit('一次只接受一行命令；多行粘贴未输入。')
            return
        self.insert(text)

    def paste(self):
        self.insertFromMimeData(QApplication.clipboard().mimeData())

    def keyPressEvent(self, event):  # noqa: N802
        if event.matches(QKeySequence.Paste):
            self.paste()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):  # noqa: N802
        menu = QMenu(self)
        menu.addAction('复制', self.copy)
        menu.addAction('剪切', self.cut)
        menu.addAction('粘贴（单行）', self.paste)
        menu.addAction('全选', self.selectAll)
        menu.exec(event.globalPos())

    def dropEvent(self, event):  # noqa: N802
        self.insertFromMimeData(event.mimeData())
        event.acceptProposedAction()


class ConsolePage(QFrame):
    project_changed = Signal(object)

    def __init__(self, parent=None, *, current_project=None, busy_guard=None):
        super().__init__(parent)
        self.project = None
        self.process = None
        self.jobs = {}
        self.current_project = current_project
        self.busy_guard = busy_guard
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)
        title = QLabel(f'项目控制台 · v{__version__}')
        title.setObjectName('Title')
        root.addWidget(title)
        hint = QLabel('AutoGMX 专用命令，不是 PowerShell。分析使用项目已保存配置，不使用分析页未保存的残基选择。')
        hint.setWordWrap(True)
        root.addWidget(hint)
        root.addWidget(QLabel('项目配置（project.yaml）'))
        row = QHBoxLayout()
        self.project_path = QLineEdit(readOnly=True)
        self.project_path.setAccessibleName('当前项目配置路径')
        self.project_path.setPlaceholderText('请选择已有项目')
        self.choose_project_button = QPushButton('选择项目配置…')
        self.choose_project_button.clicked.connect(self.choose_project)
        self.current_project_button = QPushButton('使用当前 MD 项目')
        self.current_project_button.setEnabled(current_project is not None)
        self.current_project_button.clicked.connect(self.use_current_project)
        row.addWidget(self.project_path, 1)
        row.addWidget(self.choose_project_button)
        row.addWidget(self.current_project_button)
        root.addLayout(row)
        self.project_info = QLabel(f'主机：{platform.node()}；未选择项目')
        self.project_info.setTextFormat(Qt.PlainText)
        self.project_info.setWordWrap(True)
        root.addWidget(self.project_info)
        self.status_label = QLabel('就绪 · 未启动任务')
        self.status_label.setTextFormat(Qt.PlainText)
        root.addWidget(self.status_label)
        self.output = QPlainTextEdit(readOnly=True)
        self.output.setObjectName('Console')
        self.output.setAccessibleName('控制台输出')
        self.output.setMaximumBlockCount(2000)
        self.output.setUndoRedoEnabled(False)
        root.addWidget(self.output, 1)
        root.addWidget(QLabel('命令（Enter 执行；help 查看帮助）'))
        row = QHBoxLayout()
        self.command_input = ConsoleLineEdit()
        self.command_input.setMaxLength(4096)
        self.command_input.setAccessibleName('AutoGMX 命令')
        self.command_input.setPlaceholderText('status / logs --tail 100 / run --from md --to md')
        self.command_input.returnPressed.connect(self.execute)
        self.command_input.rejected.connect(self._append)
        self.execute_button = QPushButton('执行')
        self.execute_button.setObjectName('Primary')
        self.execute_button.clicked.connect(self.execute)
        self.stop_button = QPushButton('安全停止')
        self.stop_button.setObjectName('Danger')
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop)
        self.clear_button = QPushButton('清屏')
        self.clear_button.clicked.connect(self.output.clear)
        row.addWidget(self.command_input, 1)
        row.addWidget(self.execute_button)
        row.addWidget(self.stop_button)
        row.addWidget(self.clear_button)
        root.addLayout(row)
        self.drain_timer = QTimer(self)
        self.drain_timer.setInterval(40)
        self.drain_timer.timeout.connect(self._drain)
        self._append(console_help())

    def has_active_work(self):
        return bool(self.jobs)

    def _append(self, text):
        if not text:
            return
        bar = self.output.verticalScrollBar()
        old = bar.value()
        follow = old >= bar.maximum() - 2
        # Bound even unbroken long lines. Full command output remains on disk.
        text = str(text)
        for start in range(0, len(text), 32768):
            self.output.appendPlainText(text[start:start + 32768].rstrip())
        bar.setValue(bar.maximum() if follow else min(old, bar.maximum()))

    def set_project(self, config_path):
        if self.has_active_work():
            raise ValueError('任务或查询运行中，不能切换项目。')
        project = resolve_console_project(Path(config_path))
        self.project = project
        self.project_path.setText(str(project.config_path))
        self.project_info.setText(f'主机：{platform.node()}；输出目录：{project.root}')
        self.stop_button.setEnabled(True)
        self.project_changed.emit(project)
        self._append(f'已选择项目：{project.config_path}')

    def choose_project(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择项目配置', '', 'YAML (*.yaml *.yml)')
        if path:
            try:
                self.set_project(path)
            except Exception as exc:
                self._append(f'项目错误：{exc}')

    def use_current_project(self):
        try:
            path = self.current_project() if self.current_project else None
            if not path:
                raise ValueError('MD 页尚未保存项目。')
            self.set_project(path)
        except Exception as exc:
            self._append(f'项目错误：{exc}')

    def _confirm(self, command):
        if command.name not in WRITE_COMMANDS | {'stop'}:
            return True
        detail = ('只请求安全停止，等待退出；不自动强杀。' if command.name == 'stop' else
                  '将执行工作流并写入项目；resume 可能继续分析和报告。')
        program, args = console_process_command(['--config', str(self.project.config_path), command.name, *command.arguments])
        return QMessageBox.question(self, '确认执行',
            f'{detail}\n项目：{self.project.root}\n程序：{program}\n参数：{args}',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def execute(self):
        try:
            command = parse_console_line(self.command_input.text())
            if command.name == 'help':
                self._append(console_help())
            elif command.name == 'clear':
                self.output.clear()
            elif command.name == 'use':
                self.set_project(command.arguments[0])
            elif self.project is None:
                self._append('请先选择 project.yaml。')
                return
            else:
                if command.name in WRITE_COMMANDS:
                    if self.process is not None:
                        raise ValueError('已有工作流运行中；仍可使用 status / logs / stop。')
                    if self.busy_guard and self.busy_guard():
                        raise ValueError('其他 MD/分析界面仍有活动任务，请先等待或安全停止。')
                if self._confirm(command):
                    self._launch(command)
                else:
                    self._append('已取消；没有执行命令。')
            self.command_input.clear()
        except Exception as exc:
            self._append(f'命令错误：{exc}')

    def _launch(self, command):
        writing = command.name in WRITE_COMMANDS
        if writing and self.process is not None:
            raise ValueError('已有工作流运行中。')
        helpers = [data['command'].name for data in self.jobs.values() if not data['writing']]
        if command.name in helpers or (not writing and command.name != 'stop' and helpers):
            raise ValueError('请等待当前查询完成。')
        # Re-resolve before dispatch to detect a changed YAML/output mapping.
        fresh = resolve_console_project(self.project.config_path)
        if fresh != self.project:
            raise ValueError('项目输出路径已改变，请重新选择配置后执行。')
        program, args = console_process_command(['--config', str(fresh.config_path), command.name, *command.arguments])
        process = QProcess(self)
        process.setWorkingDirectory(str(program_dir()))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('PYTHONUTF8', '1')
        environment.insert('PYTHONIOENCODING', 'utf-8')
        environment.insert('PYTHONUNBUFFERED', '1')
        process.setProcessEnvironment(environment)
        process.setProcessChannelMode(QProcess.MergedChannels)
        self.jobs[process] = {'command': command, 'writing': writing,
                             'decoder': codecs.getincrementaldecoder('utf-8')(errors='replace'),
                             'pending': '', 'clipped': False}
        process.readyReadStandardOutput.connect(lambda p=process: self._capture(p))
        process.finished.connect(lambda code, status, p=process: self._complete(p, code, status))
        process.errorOccurred.connect(lambda error, p=process: self._error(p, error))
        if writing:
            self.process = process
            self.status_label.setText(f'运行中：{command.name}')
        self.choose_project_button.setEnabled(False)
        self.current_project_button.setEnabled(False)
        self._append(f'> {command.name} {" ".join(command.arguments)}')
        self.drain_timer.start()
        process.start(program, args)
        process.closeWriteChannel()

    def _capture(self, process):
        data = self.jobs.get(process)
        if not data:
            return
        raw = bytes(process.readAllStandardOutput())
        pending = data['pending'] + data['decoder'].decode(raw)
        if len(pending) > 131072:
            data['clipped'] = True
        data['pending'] = pending[-131072:]

    def _drain_one(self, process):
        data = self.jobs.get(process)
        if not data:
            return
        self._capture(process)
        if data['clipped']:
            self._append('[显示输出过快：截取最新内容；完整工作流日志保留在项目 logs/console_sessions。]')
            data['clipped'] = False
        self._append(data['pending'])
        data['pending'] = ''

    def _drain(self):
        for process in list(self.jobs):
            self._drain_one(process)

    def _error(self, process, error):
        if process not in self.jobs:
            return
        self._append(f'进程错误：{process.errorString()}')
        if error == QProcess.FailedToStart:
            self._complete(process, 2, QProcess.CrashExit)

    def _complete(self, process, code, status):
        if process not in self.jobs:
            return
        self._drain_one(process)
        if process.bytesAvailable():
            QTimer.singleShot(40, lambda: self._complete(process, code, status))
            return
        data = self.jobs.pop(process)
        self._append(data['decoder'].decode(b'', final=True))
        success = code == 0 and status == QProcess.NormalExit
        if data['writing']:
            self.process = None
            label = '命令已完成' if success else '任务已响应取消' if code == 130 else '命令失败'
            self.status_label.setText(f'{label}；退出码 {code}')
            self._append(f'{label}，退出码：{code}。检查点是否可续跑请用 status 查询，仍需 GROMACS 校验。')
        elif data['command'].name == 'stop' and success:
            self.status_label.setText('安全停止请求已发送；用 status 查询退出状态')
        else:
            self._append(f'{data["command"].name} 结束，退出码：{code}')
        process.deleteLater()
        if not self.jobs:
            self.drain_timer.stop()
            self.choose_project_button.setEnabled(True)
            self.current_project_button.setEnabled(self.current_project is not None)
        self.stop_button.setEnabled(self.project is not None)

    def stop(self):
        if self.project is None:
            return
        command = ConsoleCommand('stop')
        try:
            if self._confirm(command):
                self._launch(command)
        except Exception as exc:
            self._append(f'停止失败：{exc}')
