"""Dedicated resume preparation handshake; no science or widget access.

``committed`` is a provisional launch offer, not a terminal success. Consumers
must wait for ``exited`` and atomically take the lease before starting science.
Cancellation invalidates that offer and can start a retained rollback producer.
Connect an owner's destroyed signal to detach; the job itself has no parent.
"""
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from threading import Event
from time import monotonic

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot

from analysis import resume
from app.gui.analysis_resume_worker import DecodedFrozenExecution, decode_verified_execution_request
from workflow.control import clear_stop_request, request_stop
from workflow.file_identity import (
    StrongFileIdentityRegistry, file_validation_scope, strong_file_identity_scope,
)


@dataclass(frozen=True)
class PreparationContext:
    token: int
    action: str
    source_dir: Path
    target_dir: Path
    preview_digest: str | None


@dataclass(frozen=True)
class PreparationReady:
    context: PreparationContext
    request_digest: str
    request: dict
    execution: DecodedFrozenExecution
    session_log: tuple[Path, Path, int, tuple[int, int] | None] | None = None


@dataclass(frozen=True)
class PreparationOutcome:
    context: PreparationContext
    status: str
    request_digest: str | None
    message: str


@dataclass(frozen=True)
class PreparationProgress:
    context: PreparationContext
    message: str
    percent: float


class AnalysisPreparationWorker(QObject):
    ready = Signal(object)
    outcomeReady = Signal(object)
    progress = Signal(object)
    finished = Signal()

    def __init__(self, context, inspection, relocations, *, cancel_event, identity_registry,
                 prepare_session_log=False):
        super().__init__()
        self.context = context
        # Explicit reconstruction drops any capability: never deepcopy a proof.
        self.preview = replace(inspection, request=deepcopy(inspection.request),
                               state=deepcopy(inspection.state))
        self.relocations = dict(relocations or {})
        self.cancel_event = cancel_event
        self.identity_registry = identity_registry
        self.lease = None
        self.proof = None
        self.payload = None
        self.snapshot = None
        self.digest = None
        self.phase = 'new'
        self.stop_boundary = False
        self.outcome = None
        self.diagnostics = []
        self._last_progress_at = None
        self.prepare_session_log = prepare_session_log

    def _check_cancel(self):
        if self.cancel_event.is_set():
            raise resume.ResumeCancelled('Analysis preparation cancelled')

    def _progress(self, message, percent):
        now = monotonic()
        if self._last_progress_at is None or now - self._last_progress_at >= .1:
            self._last_progress_at = now
            self.progress.emit(PreparationProgress(self.context, str(message), float(percent)))

    def _file_progress(self, path, done, total):
        self._progress(f'Validating: {path.name}', 100.0 * done / max(1, total))

    def _decode(self, request, approved):
        self._check_cancel()
        result = decode_verified_execution_request(request, approved)
        self._check_cancel()
        return result

    def _revalidate(self, preview):
        return resume.revalidate_confirmed_resume(
            self.context.target_dir, preview, proposed_relocations=self.relocations,
            lease=self.lease, cancel_event=self.cancel_event, progress=self._progress)

    @Slot()
    def run(self):
        # A second native producer is used only to dispose a launch offer after
        # the original producer exited. Worker and lease remain retained.
        if self.phase != 'new':
            self._dispose('cancelled' if self.cancel_event.is_set() else 'failed',
                          'Preparation ended without an accepted launch')
            return
        self.phase = 'preparing'
        try:
            with strong_file_identity_scope(self.identity_registry), file_validation_scope(
                self._check_cancel, self._file_progress
            ):
                self._prepare()
        except Exception as exc:
            self._dispose('cancelled' if self.cancel_event.is_set() else 'failed', str(exc))

    def _prepare(self):
        self._check_cancel()
        context = self.context
        if context.action not in {'resume', 'rerun', 'copy'}:
            raise ValueError('Unknown preparation action')
        legacy = self.preview.status is resume.ResumeStatus.LEGACY_RECOVERY_POSSIBLE
        if legacy:
            if context.action != 'resume' or context.preview_digest is not None or self.relocations:
                raise ValueError('Legacy preparation requires complete builder-resolved inputs')
        elif (self.preview.request is None
              or self.preview.request.get('request_digest') != context.preview_digest
              or Path(self.preview.request['output_dir']).resolve() != context.source_dir.resolve()):
            raise ValueError('Preparation context does not match preview')
        if context.action == 'resume' and context.target_dir.resolve() != context.source_dir.resolve():
            raise ValueError('Resume target does not match source')
        self._progress('Validating frozen analysis request', 0)
        if context.action in {'rerun', 'copy'}:
            copied = resume.copy_resume_request_as_new(
                self.preview, context.target_dir, proposed_relocations=self.relocations,
                cancel_event=self.cancel_event, progress=self._progress)
            self.digest = copied['request_digest']
            self._check_cancel()
            if context.action == 'copy':
                # Domain copy returns only after validated request/state and
                # target lease release. Job gates delivery on producer exit.
                self.phase = 'terminal'
                self._emit('copied', 'Frozen analysis request copied')
                self.finished.emit()
                return
            self.relocations = {}
            self.lease = resume.acquire_output_lease(context.target_dir, self.digest)
            preview = resume.inspect_resume(context.target_dir, cancel_event=self.cancel_event,
                                            progress=self._progress)
            if preview.request != copied:
                raise ValueError('Copied target request changed before preparation')
            if preview.state is None or preview.state['state'] != 'created':
                raise ValueError('Copied target state changed before preparation')
        else:
            self.digest = context.preview_digest
            self.lease = resume.acquire_output_lease(context.target_dir, self.digest)
            preview = self.preview
            if legacy:
                # Existing adoption validates completeness/provenance. Its
                # callback is pure strict domain preparation, never a QWidget.
                request = resume.adopt_legacy_resume_under_lease(
                    context.target_dir, preview, lease=self.lease,
                    prepare_request=lambda value: self._decode(value, {}))
                self.digest = request['request_digest']
                preview = resume.inspect_resume(context.target_dir, cancel_event=self.cancel_event,
                                                progress=self._progress)
        self._check_cancel()
        self.proof = self._revalidate(preview)
        self.digest = self.proof.request['request_digest']
        approved = resume.confirmed_resume_relocations(self.proof, proposed_relocations=self.relocations)
        execution = self._decode(self.proof.request, approved)
        session_log = None
        if self.prepare_session_log:
            session_log = prepare_resume_session_log(context.target_dir, execution.decoded['selection'])
        self.snapshot = PreparationReady(context, self.digest, deepcopy(self.proof.request), execution, session_log)
        # The GUI may mutate domain data while assembling; compare against the
        # private detached baseline before spending the original capability.
        self.payload = deepcopy(self.snapshot)
        self._check_cancel()
        self.phase = 'ready'
        self.ready.emit(self.payload)
        # Return to the worker event loop: no lock is held across GUI assembly.

    @Slot(object, str)
    def commit(self, context, digest):
        if self.phase != 'ready' or context != self.context or digest != self.digest:
            return
        self.phase = 'committing'
        try:
            with strong_file_identity_scope(self.identity_registry), file_validation_scope(
                self._check_cancel, self._file_progress
            ):
                self._check_cancel()
                current = self._revalidate(self.proof)
                if current != self.proof or self.payload != self.snapshot:
                    raise ValueError('Prepared resume snapshot changed before commit')
                approved = resume.confirmed_resume_relocations(current, proposed_relocations=self.relocations)
                if self._decode(current.request, approved) != self.snapshot.execution:
                    raise ValueError('Prepared execution changed before commit')
                self._check_cancel()
                resume.persist_confirmed_resume(self.context.target_dir, self.proof,
                                                proposed_relocations=self.relocations, lease=self.lease)
                self._check_cancel()
                self.stop_boundary = True
                clear_stop_request(self.context.target_dir, 'analysis')
                self._check_cancel()
                resume.confirm_resume_state(self.context.target_dir, request_digest=digest,
                                            lease=self.lease, proof=self.proof)
                self._check_cancel()
                self.phase = 'committed'
                self._emit('committed', 'Frozen analysis prepared for launch')
                self.finished.emit()
        except Exception as exc:
            self._dispose('cancelled' if self.cancel_event.is_set() else 'failed', str(exc))

    @Slot()
    def abort(self):
        if self.phase in {'ready', 'committed'}:
            self._dispose('cancelled', 'Analysis preparation cancelled')

    def _emit(self, status, message):
        self.outcome = PreparationOutcome(self.context, status, self.digest, message)
        self.outcomeReady.emit(self.outcome)

    def _dispose(self, status, message):
        if self.phase == 'terminal':
            return
        errors = []
        if self.lease is not None and self.stop_boundary:
            try:
                request_stop(self.context.target_dir, scope='analysis', reason=message)
                state = resume.read_resume_state(self.context.target_dir)
                if state['state'] in {'running', 'preparing_environment'}:
                    resume.transition_resume_state(self.context.target_dir, 'cancelled',
                                                   request_digest=self.digest, lease=self.lease)
            except Exception as exc:
                errors.append(f'Could not restore stop/state: {exc}')
        if self.lease is not None and not errors:
            try:
                self.lease.close()
            except Exception as exc:
                errors.append(f'Could not close preparation lease: {exc}')
            else:
                self.lease = None
        self.diagnostics.extend(errors)
        self.phase = 'terminal'
        self._emit('failed' if errors else status, '; '.join([message, *errors]))
        self.finished.emit()


_preparation_jobs = set()


class AnalysisPreparationJob(QObject):
    ready = Signal(object)
    outcomeReady = Signal(object)
    progress = Signal(object)
    exited = Signal(object)
    _commitRequested = Signal(object, str)
    _abortRequested = Signal()

    def __init__(self, context, inspection, proposed_relocations, *, identity_registry=None,
                 prepare_session_log=False):
        super().__init__()
        self.context = context
        self.cancel_event = Event()
        self.thread = QThread()
        self.worker = AnalysisPreparationWorker(
            context, inspection, proposed_relocations, cancel_event=self.cancel_event,
            identity_registry=identity_registry if identity_registry is not None else StrongFileIdentityRegistry(),
            prepare_session_log=prepare_session_log)
        self._started = False
        self._active = False
        self._detached = False
        self._ready_digest = None
        self._commit_sent = False
        self._outcome = None
        self._handed_off = False
        self._released = False
        self._cleanup_started = False
        self._terminal_emitted = False
        self._native_started = Event()
        self.diagnostics = self.worker.diagnostics
        self.thread.started.connect(self._native_started.set, Qt.DirectConnection)
        self.thread.started.connect(self.worker.run)
        self.worker.ready.connect(self._on_ready)
        self.worker.outcomeReady.connect(self._on_outcome)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self.thread.quit, Qt.DirectConnection)
        self.thread.finished.connect(self._on_thread_finished)
        self._commitRequested.connect(self.worker.commit, Qt.QueuedConnection)
        self._abortRequested.connect(self.worker.abort, Qt.QueuedConnection)
        if self.worker.moveToThread(self.thread) is False:
            raise RuntimeError('Preparation worker could not move to its thread')

    @property
    def active(self):
        """True through cleanup producer exit (not just outcome delivery)."""
        return self._active

    @property
    def has_pending_ownership(self):
        """Block new work until handoff/disposal, including failed cleanup.

        This GUI-only bookkeeping predicate deliberately remains true when a
        producer exited but close/rollback failed. ``active`` alone is not a
        safe page-level admission check. No lease lock or file I/O is queried.
        """
        return self._started and not self._released and not self._handed_off

    def start(self):
        if self._started:
            return
        self._started = True
        _preparation_jobs.add(self)
        self._start_producer()

    def _start_producer(self):
        self._active = True
        self._native_started.clear()
        try:
            self.thread.start()
            if not (self.thread.isRunning() or self._native_started.is_set()):
                raise RuntimeError('Preparation thread did not start')
        except Exception as exc:
            self.cancel_event.set()
            self.diagnostics.append(f'Preparation thread start failed: {exc}')
            if self.thread.isRunning() or self._native_started.is_set():
                self._abortRequested.emit()
            else:
                self._active = False
                self._outcome = PreparationOutcome(self.context, 'failed', self.worker.digest, str(exc))
                if not self._detached:
                    self.outcomeReady.emit(self._outcome)
                self.exited.emit(self.context)
                self._release()
            raise

    def commit(self, context, request_digest):
        if (context != self.context or request_digest != self._ready_digest
                or self._ready_digest is None or self._commit_sent
                or self.cancel_event.is_set() or not self._active):
            return False
        self._commit_sent = True
        self._commitRequested.emit(context, request_digest)
        return True

    @Slot()
    def cancel(self):
        if self._handed_off or self._released:
            return
        self.cancel_event.set()
        if self._active:
            self._abortRequested.emit()
        elif (self._started and self.worker.lease is not None
              and self.worker.phase != 'terminal'):
            self._start_cleanup()

    @Slot()
    def detach(self):
        self._detached = True
        self.cancel()

    @Slot(object)
    def _on_ready(self, payload):
        if self._released or payload is not self.worker.payload:
            return
        if self.cancel_event.is_set() or self._detached:
            self._abortRequested.emit()
            return
        if not isinstance(payload, PreparationReady) or payload.context != self.context:
            self.cancel()
            return
        if self._ready_digest is not None:
            return
        self._ready_digest = payload.request_digest
        self.ready.emit(payload)

    @Slot(object)
    def _on_progress(self, payload):
        if (not self._released and isinstance(payload, PreparationProgress)
                and not self._detached and not self.cancel_event.is_set()
                and payload.context == self.context):
            self.progress.emit(payload)

    @Slot(object)
    def _on_outcome(self, outcome):
        if (self._released or not isinstance(outcome, PreparationOutcome)
                or outcome.context != self.context or outcome is not self.worker.outcome):
            return
        if outcome is self._outcome:
            return
        if self._outcome is not None and self._outcome.status != 'committed':
            return
        self._outcome = outcome
        if outcome.status == 'committed':
            if not self._detached and not self.cancel_event.is_set():
                self.outcomeReady.emit(outcome)
        # Terminal/copy outcomes wait for actual exit, including queued ordering.
        elif not self._active:
            self._finish_terminal()

    @Slot()
    def _on_thread_finished(self):
        if not self._active:
            return
        self._active = False
        # Same-worker signal ordering normally supplies outcome first, but use
        # its retained value if finished is delivered first. No file/lock reads.
        if self.worker.outcome is not None and self.worker.outcome is not self._outcome:
            self._on_outcome(self.worker.outcome)
            if self._released:
                self.exited.emit(self.context)
                return
        if self._outcome is None:
            self.cancel_event.set()
            self.diagnostics.append('Preparation producer exited without an outcome')
            if self.worker.lease is not None and self.worker.phase != 'terminal':
                self._start_cleanup()
                return
            self._outcome = PreparationOutcome(self.context, 'failed', self.worker.digest,
                                               'Preparation producer exited without an outcome')
        if self._outcome.status == 'committed' and self.cancel_event.is_set():
            self._start_cleanup()
            return
        if self._outcome.status != 'committed':
            self._finish_terminal()
        self.exited.emit(self.context)

    def _start_cleanup(self):
        if self._cleanup_started or self._released:
            return
        self._cleanup_started = True
        try:
            self._start_producer()
        except Exception:
            # Start diagnostics and retained lease identify unresolved cleanup.
            pass

    def _finish_terminal(self):
        if self._released or self._terminal_emitted:
            return
        self._terminal_emitted = True
        outcome = self._outcome
        if outcome.status == 'copied' and self.cancel_event.is_set():
            outcome = PreparationOutcome(self.context, 'cancelled', outcome.request_digest,
                                         'Copy cancelled; any created request/state are retained')
        if not self._detached:
            self.outcomeReady.emit(outcome)
        self._release()

    def take_lease(self, context, request_digest):
        """One-use GUI bookkeeping only; no filesystem calls or lease locks."""
        if (self._active or self._handed_off or self._released or self.cancel_event.is_set()
                or context != self.context or self._outcome is None
                or self._outcome.status != 'committed'
                or request_digest != self._outcome.request_digest
                or request_digest != self._ready_digest):
            return None
        lease = self.worker.lease
        if lease is None:
            return None
        self.worker.lease = None
        self._handed_off = True
        self._release()
        return lease

    def _release(self):
        if self._active or self.worker.lease is not None:
            return  # retain failed rollback/close diagnostics and ownership
        self._released = True
        _preparation_jobs.discard(self)
        # Both producers have exited; deletion cannot race worker callbacks.
        from shiboken6 import delete
        delete(self.worker)


def prepare_resume_session_log(root, selection):
    """Prepare only presentation metadata, under the preparation lease/thread."""
    directory = root / 'logs'
    directory.mkdir(parents=True, exist_ok=True)
    live, commands = directory / 'analysis_live.log', directory / 'commands.log'
    try:
        stat = commands.stat()
        offset, identity = stat.st_size, (stat.st_dev, stat.st_ino)
    except FileNotFoundError:
        offset, identity = 0, None
    with live.open('a', encoding='utf-8') as handle:
        handle.write('\nAutoGMX 独立分析实时日志\n' + '=' * 72 + '\n'
                     + f'开始时间：{datetime.now().astimezone().isoformat()}\n'
                     + f'输出目录：{root}\n所选分析：' + ', '.join(selection) + '\n')
    return live, commands, offset, identity


_launch_recoveries = set()


class AnalysisLaunchRecovery(QThread):
    """Post-handoff rollback, owned by the science/log run, never its QWidget.

    Stop is restored immediately. State waits actual scientific producer exit;
    lease release additionally waits presentation drain. No GUI lease locks or
    filesystem recovery calls, including native start-before/after exceptions.
    """
    stateRestored = Signal()
    exited = Signal(object)

    def __init__(self, context, digest, run_record, science_finished, message):
        super().__init__()
        self.context, self.digest = context, digest
        self.run_record = run_record
        self.science_finished = science_finished
        self.logs_finished = Event()
        self.message = message
        self.error = None
        self.released = False
        self.active = False
        self._detached = False
        self._native_started = Event()
        self.started.connect(self._native_started.set, Qt.DirectConnection)
        self.finished.connect(self._finished)

    def start(self):
        _launch_recoveries.add(self)
        self.active = True
        try:
            super().start()
            if not (self.isRunning() or self._native_started.is_set()):
                raise RuntimeError('Launch recovery thread did not start')
        except Exception as exc:
            self.error = str(exc)
            if not (self.isRunning() or self._native_started.is_set()):
                self.active = False
                self.exited.emit(self.context)

    def run(self):
        try:
            request_stop(self.context.target_dir, scope='analysis', reason=self.message)
            self.science_finished.wait()
            state = resume.read_resume_state(self.context.target_dir)
            if state['state'] in {'running', 'preparing_environment'}:
                resume.transition_resume_state(self.context.target_dir, 'cancelled',
                    request_digest=self.digest, lease=self.run_record.owned_lease)
            self.stateRestored.emit()
            self.logs_finished.wait()
            self.run_record.owned_lease.close()
            self.released = True
        except Exception as exc:
            self.error = str(exc)

    @Slot()
    def detach(self):
        self._detached = True
        # No widget remains to present a tail. Science barrier still applies.
        self.logs_finished.set()

    @Slot()
    def _finished(self):
        self.active = False
        if self.released:
            self.run_record.owned_lease = None
            _launch_recoveries.discard(self)
        else:
            self.run_record.cleanup_error = self.error
        if not self._detached:
            self.exited.emit(self.context)
