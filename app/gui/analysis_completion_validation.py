"""Read-only completion trust validation, owned by a dedicated Qt thread."""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from time import monotonic

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot

from analysis.legacy_result_adapter import load_snapshot_or_legacy
from workflow.file_identity import file_validation_scope, strong_file_identity_scope


@dataclass(frozen=True)
class CompletionValidationContext:
    token: int
    output_dir: Path
    request_digest: str | None


@dataclass(frozen=True)
class CompletionValidationOutcome:
    context: CompletionValidationContext
    status: str
    message: str
    summary: dict | None


@dataclass(frozen=True)
class CompletionValidationProgress:
    context: CompletionValidationContext
    message: str
    done_bytes: int
    total_bytes: int


class _ValidationCancelled(Exception):
    pass


class AnalysisCompletionValidationWorker(QObject):
    progress = Signal(object)
    outcomeReady = Signal(object)
    finished = Signal()

    def __init__(self, context, summary, *, cancel_event, identity_registry=None):
        super().__init__()
        self.context = context
        self._summary = summary
        self._cancel_event = cancel_event
        self._identity_registry = identity_registry
        self._started = False
        self._last_progress_at = None

    def _check_cancel(self):
        if self._cancel_event.is_set():
            raise _ValidationCancelled()

    def _progress(self, path, done, total):
        now = monotonic()
        if self._last_progress_at is not None and now - self._last_progress_at < 0.1:
            return
        self._last_progress_at = now
        # Limit queued UI telemetry only. file_validation_scope still checks
        # cancellation on both sides of every original hashing checkpoint.
        self.progress.emit(CompletionValidationProgress(
            self.context, f"校验输出证据：{path.name}", done, total))

    @Slot()
    def run(self):
        if self._started:
            return
        self._started = True
        status, message, summary = 'failed', '分析结果信任清单校验失败，未发布完成状态。', None
        try:
            self._check_cancel()
            detached = deepcopy(self._summary)
            self._check_cancel()
            if not isinstance(detached, dict):
                raise ValueError('分析工作线程返回了无效摘要。')
            root = self.context.output_dir
            if not (root / 'manifest' / 'artifact_manifest.json').exists():
                message = '分析结果信任清单缺失，未发布完成状态。'
            else:
                with strong_file_identity_scope(self._identity_registry), file_validation_scope(
                    self._check_cancel, self._progress
                ):
                    loaded = load_snapshot_or_legacy(root)
                self._check_cancel()
                if loaded.status.value == 'SUCCESS':
                    status, message, summary = 'success', '分析结果信任清单校验通过。', detached
        except _ValidationCancelled:
            status, message = 'cancelled', '分析结果信任校验已取消。'
        except Exception as exc:
            message = f'分析结果信任清单校验失败，未发布完成状态：{exc}'
        finally:
            # A loader can catch an interrupted evidence read and return INVALID.
            # Cancellation still owns the terminal outcome in that case.
            if self._cancel_event.is_set():
                status, message, summary = 'cancelled', '分析结果信任校验已取消。', None
            self.outcomeReady.emit(CompletionValidationOutcome(self.context, status, message, summary))
            self.finished.emit()


# This retainer belongs only to completion checks. Neither job nor thread has a
# QWidget parent: forced page deletion must not destroy a running QThread.
_completion_validation_jobs = set()


class AnalysisCompletionValidationJob(QObject):
    outcomeReady = Signal(object)
    progress = Signal(object)
    exited = Signal(object)

    def __init__(self, context, summary, run, *, identity_registry=None):
        super().__init__()
        self.context = context
        self.run_record = run
        self.cancel_event = Event()
        self.thread = QThread()
        self.worker = AnalysisCompletionValidationWorker(
            context, summary, cancel_event=self.cancel_event,
            identity_registry=identity_registry,
        )
        self._received_outcome = False
        self._exited = False
        self._detached = False
        self.thread.started.connect(self.worker.run)
        self.worker.outcomeReady.connect(self._on_outcome)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.finished.connect(self.thread.quit, Qt.DirectConnection)
        self.thread.finished.connect(self._on_thread_finished)
        if self.worker.moveToThread(self.thread) is False:
            from shiboken6 import delete
            delete(self.worker)
            self.thread.deleteLater()
            raise RuntimeError('completion validation worker could not move to its thread')

    def start(self):
        _completion_validation_jobs.add(self)
        self.run_record.producer_threads.add(self.thread)
        self.run_record.worker_finished = False
        try:
            self.thread.start()
            if not (self.thread.isRunning() or self.thread.isFinished()):
                raise RuntimeError('completion validation thread did not start')
        except Exception:
            self.cancel_event.set()
            if not (self.thread.isRunning() or self.thread.isFinished()):
                from shiboken6 import delete
                delete(self.worker)
                self._received_outcome = True
                self._on_thread_finished()
            raise

    def detach(self):
        self._detached = True
        self.cancel_event.set()

    @Slot(object)
    def _on_outcome(self, outcome):
        if self._received_outcome:
            return
        self._received_outcome = True
        if not isinstance(outcome, CompletionValidationOutcome) or outcome.context != self.context:
            outcome = CompletionValidationOutcome(
                self.context, 'failed', '分析结果校验返回了无效摘要。', None)
        if not self._detached:
            self.outcomeReady.emit(outcome)
        self._release_if_finished()

    @Slot(object)
    def _on_progress(self, progress):
        if not self._detached:
            self.progress.emit(progress)

    @Slot()
    def _on_thread_finished(self):
        if self._exited:
            return
        self._exited = True
        run = self.run_record
        run.producer_threads.discard(self.thread)
        run.worker_finished = not run.producer_threads
        # These bookkeeping operations are intentionally independent of a page
        # slot, which Qt disconnects when its QWidget is deleted.
        if self._detached and run.worker_finished and run.owned_lease is not None:
            try:
                run.owned_lease.close()
            except Exception as exc:
                # Retain ownership/evidence rather than raising out of a Qt
                # slot or pretending that detached cleanup succeeded.
                run.cleanup_error = str(exc)
            else:
                run.owned_lease = None
        self.exited.emit(self.context)
        self._release_if_finished()

    def _release_if_finished(self):
        # A queued outcome and thread.finished can be delivered in either order.
        if self._exited and self._received_outcome:
            if self._detached and self.run_record.owned_lease is not None:
                return
            _completion_validation_jobs.discard(self)
            self.thread.deleteLater()
            self.deleteLater()
