"""Read-only completion trust validation, owned by a dedicated Qt thread."""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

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

    def _check_cancel(self):
        if self._cancel_event.is_set():
            raise _ValidationCancelled()

    def _progress(self, path, done, total):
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
