"""Read-only directory inspection UI; execution confirmation belongs to the caller."""

from pathlib import Path
import threading

from PySide6.QtCore import QThread, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QVBoxLayout,
)

from analysis.resume import InputIdentity, ResumeInspection, ResumeStatus, input_relocation_key
from .analysis_resume_worker import AnalysisResumeIOWorker
from .analysis_preparation import AnalysisPreparationJob, PreparationContext
from .safe_inputs import WheelSafeComboBox
from workflow.file_identity import StrongFileIdentityRegistry


STATUS_LABELS = {
    ResumeStatus.RESUMABLE_EXACT: "可以安全续分析",
    ResumeStatus.RESUMABLE_RELOCATED_INPUTS: "可以安全续分析",
    ResumeStatus.INPUT_MISSING: "需要重新定位输入",
    ResumeStatus.INPUT_CHANGED: "输入已改变，不能续分析",
    ResumeStatus.LEGACY_RECOVERY_POSSIBLE: "旧版本分析可迁移恢复",
    ResumeStatus.LEGACY_INSUFFICIENT_INFORMATION: "旧版本信息不足，无法安全恢复",
    ResumeStatus.COMPLETED: "分析已经完成",
    ResumeStatus.PUBLISHED_RESULTS_AVAILABLE: "已发布结果可用",
    ResumeStatus.SCIENTIFIC_MISMATCH: "科学定义不一致，不能续分析",
    ResumeStatus.CORRUPT_RESUME_MANIFEST: "恢复清单无效，不能续分析",
    ResumeStatus.UNTRUSTED_OUTPUT_DIRECTORY: "输出证据不可信，不能续分析",
    ResumeStatus.ACTIVE_OUTPUT_LOCK: "ACTIVE_OUTPUT_LOCK：输出目录正在被占用",
    ResumeStatus.AMBIGUOUS_OUTPUT_OWNER: "输出所有权无法确认",
}


class _PreviewThread(QThread):
    progress = Signal(str, float)

    def __init__(self, dialog):
        super().__init__(dialog)
        self.directory = dialog.output_dir
        self.relocations = dict(dialog.proposed_relocations)
        self.registry = dialog.identity_registry
        self.cancel_event = threading.Event()
        self.native_started = threading.Event()
        self.started.connect(self.native_started.set, Qt.DirectConnection)
        self.result = None
        self.error = None
        self.start_error = None

    def run(self):
        try:
            worker = AnalysisResumeIOWorker(
                "inspect", None, self.directory, proposed_relocations=self.relocations,
                cancel_event=self.cancel_event, identity_registry=self.registry,
            )
            worker.progress.connect(self.progress.emit, Qt.DirectConnection)
            worker.succeeded.connect(self._save_result, Qt.DirectConnection)
            worker.failed.connect(self._save_error, Qt.DirectConnection)
            worker.cancelled.connect(self._save_error, Qt.DirectConnection)
            worker.run()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__

    def _save_result(self, result):
        self.result = result

    def _save_error(self, message):
        self.error = message


class AnalysisResumeDialog(QDialog):
    """Own a short-lived I/O thread and transient relocation proposals.

    actionRequested is a proposal only: consumers must acquire a lease and
    revalidate before loading controls or starting the existing analysis worker.
    """

    actionRequested = Signal(str, object, object)

    def __init__(self, output_dir: Path, parent=None):
        super().__init__(parent)
        self.output_dir = Path(output_dir)
        self.inspection = None
        self.identity_registry = StrongFileIdentityRegistry()
        self.proposed_relocations = {}
        self._thread = None
        self._cancel_event = None
        self._dismiss_pending = False
        self._preparation_job = None
        self._copy_outcome = None
        self._copy_exited = False
        self._copy_token = 0
        self._picking_target = False
        self.setWindowTitle("续分析预览（只读）")
        self.resize(820, 620)
        layout = QVBoxLayout(self)
        self.status_label = QLabel("等待检查")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.details = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.details)
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        relink = QHBoxLayout()
        self.input_role = WheelSafeComboBox()
        self.relink_button = QPushButton("重新定位输入…")
        self.relink_button.clicked.connect(self._pick_relocation)
        relink.addWidget(self.input_role)
        relink.addWidget(self.relink_button)
        layout.addLayout(relink)
        row = QHBoxLayout()
        self.confirm_button = QPushButton("确认并继续分析")
        self.confirm_button.clicked.connect(lambda: self._propose_action("resume"))
        self.open_results_button = QPushButton("打开结果")
        self.open_results_button.clicked.connect(self._open_results)
        self.rerun_button = QPushButton("重新运行…")
        self.rerun_button.clicked.connect(lambda: self._propose_action("rerun"))
        self.copy_button = QPushButton("复制为新分析…")
        self.copy_button.clicked.connect(self._copy_as_new)
        self.retry_button = QPushButton("重新检查")
        self.retry_button.clicked.connect(self.start_inspection)
        self.retry_button.hide()
        self.cancel_button = QPushButton("关闭 / 取消检查")
        self.cancel_button.clicked.connect(self.reject)
        for button in (self.confirm_button, self.open_results_button, self.rerun_button,
                       self.copy_button, self.retry_button, self.cancel_button):
            row.addWidget(button)
        layout.addLayout(row)
        self._set_busy(True)

    def _set_busy(self, busy):
        for button in (self.confirm_button, self.open_results_button, self.rerun_button,
                       self.copy_button, self.relink_button):
            button.setEnabled(False)
        self.input_role.setEnabled(not busy)
        if busy:
            self.retry_button.hide()
            self.progress.setRange(0, 0)

    def start_inspection(self):
        if self._thread is not None or self._preparation_busy():
            return
        self.inspection = None
        self.details.clear()
        self.input_role.clear()
        self._set_busy(True)
        self.status_label.setText("正在检查输入与检查点（不会修改目录）…")
        thread = None
        try:
            thread = _PreviewThread(self)
            thread.progress.connect(self._on_inspection_progress, Qt.QueuedConnection)
            thread.finished.connect(self._inspection_finished, Qt.QueuedConnection)
            self._thread = thread
            self._cancel_event = thread.cancel_event
            thread.start()
            if not (thread.isRunning() or thread.native_started.is_set()):
                raise RuntimeError("检查线程没有启动")
        except Exception as exc:
            message = str(exc) or type(exc).__name__
            if thread is not None and (thread.isRunning() or thread.native_started.is_set()):
                thread.start_error = message
                thread.cancel_event.set()
                self.status_label.setText("检查启动失败，正在等待线程退出：" + message)
                return
            self._thread = self._cancel_event = None
            if thread is not None:
                thread.deleteLater()
            self._on_failed(message)

    @Slot(str, float)
    def _on_inspection_progress(self, message, percent):
        thread = self._thread
        if (thread is not None and self.sender() is thread and not thread.cancel_event.is_set()):
            self._on_progress(message, percent)

    @Slot(str, float)
    def _on_progress(self, message, percent):
        self.progress.setRange(0, 100)
        self.progress.setValue(int(percent))
        self.progress.setFormat(message + " %p%")

    @Slot(str)
    def _on_failed(self, message):
        self.inspection = None
        self.details.clear()
        self.input_role.clear()
        self._set_busy(False)
        self.status_label.setText("检查未通过：" + message)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat("检查未完成")
        self.retry_button.show()

    @Slot()
    def _inspection_finished(self):
        thread = self._thread
        if thread is None or self.sender() is not thread:
            return
        self._thread = self._cancel_event = None
        thread.deleteLater()
        if self._dismiss_pending:
            super().reject()
        elif thread.start_error or thread.error or thread.result is None:
            self._on_failed(thread.start_error or thread.error or "检查结束后没有返回结果")
        else:
            try:
                self.render_inspection(thread.result)
            except Exception as exc:
                self._on_failed(str(exc))

    @Slot(object)
    def render_inspection(self, result: ResumeInspection):
        self.retry_button.hide()
        self.inspection = result
        self._set_busy(False)
        self.status_label.setText(STATUS_LABELS[result.status] + "\n" + result.message)
        request = result.request or {}
        lines = [f"输出目录：{self.output_dir}", f"状态：{result.status.value}",
                 f"模式：{request.get('mode', '未知')}",
                 f"请求来源：{request.get('software', {})} · {request.get('created_at', '未知')}",
                 f"请求摘要：{request.get('request_digest', '未知')}",
                 f"已验证操作：{len(result.verified_checkpoint_ids)}；重建计划待验证/执行操作（估算）：{len(result.pending_work)}",
                 f"独立验证的检查点证据：{len(result.checkpoint_evidence)}（不等同于已完成操作）",
                 "输入身份："]
        self.input_role.clear()
        records = (request.get("inputs") or [])
        for index, item in enumerate(result.input_checks):
            record = InputIdentity(**records[index])
            lines.append(f"{item.role}: {item.status} · 原始位置 {record.original_path} · 当前 {item.matched_path or '缺失'}\n"
                         f"  SHA-256 预期 {item.expected_sha256} / 实际 {item.actual_sha256 or '未知'}")
            if item.status in {"missing", "changed", "relocated"}:
                self.input_role.addItem(f"{item.role} · {record.original_path}", input_relocation_key(record))
        lines += ["检查点证据：", *result.checkpoint_evidence, "待处理计划：", *result.pending_work]
        self.details.setPlainText("\n".join(lines))
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.progress.setFormat("检查结束（不是分析进度）")
        self.relink_button.setEnabled(self.input_role.count() > 0)
        self.confirm_button.setEnabled(result.status in {
            ResumeStatus.RESUMABLE_EXACT, ResumeStatus.RESUMABLE_RELOCATED_INPUTS,
            ResumeStatus.LEGACY_RECOVERY_POSSIBLE,
        })
        completed = result.status in {ResumeStatus.COMPLETED, ResumeStatus.PUBLISHED_RESULTS_AVAILABLE}
        self.confirm_button.setVisible(not completed)
        for button in (self.open_results_button, self.rerun_button, self.copy_button):
            button.setVisible(completed)
            button.setEnabled(completed)

    def _pick_relocation(self):
        role = self.input_role.currentData()
        if not role:
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择与原始内容完全相同的输入")
        if path:
            self.propose_relocation(role, Path(path))

    def propose_relocation(self, role, path):
        if self._thread is not None or self._preparation_busy():
            return
        self.proposed_relocations[str(role)] = Path(path)
        self.start_inspection()

    def _propose_action(self, action):
        if self.inspection is None or self._thread is not None or self._preparation_busy():
            return
        if action == "resume" and not self.confirm_button.isEnabled():
            return
        if action == "rerun":
            if not self.rerun_button.isEnabled():
                return
            self.rerun_button.setEnabled(False)
        if action == "resume":
            # The caller owns the lease and race revalidation.  Disable the
            # one-shot confirmation so a second click cannot launch twice.
            self.confirm_button.setEnabled(False)
        self.actionRequested.emit(action, self.inspection, dict(self.proposed_relocations))

    def _open_results(self):
        if self.inspection and self.inspection.status in {ResumeStatus.COMPLETED, ResumeStatus.PUBLISHED_RESULTS_AVAILABLE}:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output_dir)))

    def _copy_as_new(self):
        if self.inspection is None or self._thread is not None or self._preparation_busy() or self._picking_target:
            return
        owner = self.parent()
        try:
            if hasattr(owner, 'has_active_work') and (owner.has_active_work() or owner._batch_active):
                raise ValueError('请等待当前分析工作完成后再复制。')
            self._picking_target = True
            target = QFileDialog.getExistingDirectory(self, "选择不同的空输出目录")
            if not target:
                return
            if self._preparation_busy() or (hasattr(owner, 'has_active_work')
                    and (owner.has_active_work() or owner._batch_active)):
                raise ValueError('当前已有分析工作，无法复制。')
            self._copy_token += 1
            context = PreparationContext(self._copy_token, 'copy', self.output_dir, Path(target),
                                         self.inspection.request.get('request_digest'))
            job = AnalysisPreparationJob(context, self.inspection, dict(self.proposed_relocations),
                                         identity_registry=self.identity_registry)
            self.bind_preparation(job)
            self._copy_outcome, self._copy_exited = None, False
            if hasattr(owner, '_register_copy_preparation'):
                owner._register_copy_preparation(job)
            job.outcomeReady.connect(self._on_copy_outcome)
            job.exited.connect(self._on_copy_exited)
            job.start()
        except Exception as exc:
            job = self._preparation_job
            if job is not None and (job.active or job.has_pending_ownership):
                job.cancel()
            else:
                self.finish_preparation(False)
            QMessageBox.warning(self, "无法复制", str(exc))
        finally:
            self._picking_target = False

    def _preparation_busy(self):
        job = self._preparation_job
        return job is not None and (job.active or job.has_pending_ownership)

    def bind_preparation(self, job):
        self._preparation_job = job
        self.destroyed.connect(job.detach)
        job.progress.connect(self._on_preparation_progress)
        self._set_busy(True)
        self.status_label.setText('正在复制分析请求…' if job.context.action == 'copy' else '正在准备分析…')

    @Slot(object)
    def _on_preparation_progress(self, progress):
        job = self._preparation_job
        if job is not None and progress.context == job.context and not job.cancel_event.is_set():
            self._on_progress(progress.message, progress.percent)

    def finish_preparation(self, launched):
        job = self._preparation_job
        if job is not None and (job.active or job.has_pending_ownership):
            return
        self._preparation_job = None
        if launched:
            self.accept()
        elif self._dismiss_pending:
            super().reject()
        elif self.inspection is not None:
            self.render_inspection(self.inspection)
            if job is not None and job.context.action == 'rerun':
                self.rerun_button.setEnabled(True)

    @Slot(object)
    def _on_copy_outcome(self, outcome):
        if self._preparation_job is not None and outcome.context == self._preparation_job.context:
            self._copy_outcome = outcome
            self._finish_copy()

    @Slot(object)
    def _on_copy_exited(self, context):
        if self._preparation_job is not None and context == self._preparation_job.context:
            self._copy_exited = True
            self._finish_copy()

    def _finish_copy(self):
        outcome, job = self._copy_outcome, self._preparation_job
        if outcome is None or not self._copy_exited or job is None or job.active:
            return
        if job.has_pending_ownership:
            self.status_label.setText('复制清理失败；保留输出占用：' + outcome.message)
            return
        success = outcome.status == 'copied' and not job.cancel_event.is_set() and not self._dismiss_pending
        self.finish_preparation(False)
        if success:
            QMessageBox.information(self, '已复制请求', f'已创建新的不可变请求，未启动分析。\n{outcome.context.target_dir}')
        elif outcome.status == 'failed':
            QMessageBox.warning(self, '无法复制', outcome.message)

    def reject(self):
        if self._preparation_job is not None:
            self._dismiss_pending = True
            self._preparation_job.cancel()
            self.status_label.setText('正在安全停止准备…')
            return
        if self._thread is not None:
            self._dismiss_pending = True
            self._cancel_event.set()
            self.status_label.setText("正在取消检查；未修改分析目录…")
            return
        super().reject()

    def closeEvent(self, event):
        if self._thread is not None or self._preparation_job is not None:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)
