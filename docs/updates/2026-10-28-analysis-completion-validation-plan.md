# Analysis Completion Validation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development task-by-task; sequential implementers, independent task review and one final integration review.

**Goal:** Keep Qt responsive during the full standalone completion trust check, with unchanged scientific gates and safe cancellation/lease ownership.

**Architecture:** Add a narrowly scoped validation worker and typed identity-bearing outcomes, then integrate it with the existing analysis run token, producer tracking and terminal cleanup barrier. Worker does no QWidget work; GUI accepts only current non-cancelled outcomes before publishing success.

**Tech Stack:** Python, PySide6/QThread, existing trustworthy publication loader and file-validation cancellation hooks, pytest.

**Spec:** `docs/updates/2026-10-28-analysis-completion-validation-design.md`, explicitly approved by user on 2026-10-28.

## Global Constraints

- Retain the complete existing trust loader, transaction, full SHA256 and scientific-status rules; no file-existence shortcut or reduced verification.
- Do not recalculate/change scientific values, identities, definitions or committed artifacts. Preserve existing copy/published-result/frozen-rerun behavior.
- No completed state before validated success. Preserve output lease until terminal disposition, scientific/validation producers and log finish barriers are satisfied. Cancellation/old outcomes never overwrite another run or a cancelled/failed terminal.
- GUI must remain responsive during validation. No worker reads/modifies QWidget, no terminate, no blocking GUI wait, no processEvents around a synchronous validation call.
- All generated scripts/evidence/logs/reports/cache/temp under `D:\autogmx`; source, test source and maintained docs remain in repo. Test through unique RunName stock `D:\autogmx\scripts\Run-AutoGMXTests.ps1` (exits shell).
- Preserve historical failures and original four untracked entries. No cleanup/deletion, permission changes, machine TEMP changes, release/version bump, push/package or real MD in this plan. Use apply_patch, explicit staging only.
- No implementer/reviewer subagents; controller owns delegation. Tests sequential with no source changes while a run is active. Do not repeat unchanged failures to obtain green.
- Scope is completion validation only. Recovery/rerun preparation remains synchronous and explicitly unresolved this phase. Historical native failures/PermissionError/real remote acceptance remain separate.

### Task 1: Identity-bound completion validation worker

**Files:** Create `app/gui/analysis_completion_validation.py`; create `tests/test_analysis_completion_validation_worker.py`.

**Interfaces to produce:**

```python
@dataclass(frozen=True)
class CompletionValidationContext:
    token: int
    output_dir: Path
    request_digest: str | None

@dataclass(frozen=True)
class CompletionValidationOutcome:
    context: CompletionValidationContext
    status: str  # exactly "success", "failed", "cancelled"
    message: str
    summary: dict | None

@dataclass(frozen=True)
class CompletionValidationProgress:
    context: CompletionValidationContext
    message: str
    done_bytes: int
    total_bytes: int

class AnalysisCompletionValidationWorker(QObject):
    progress = Signal(object)
    outcomeReady = Signal(object)
    finished = Signal()
    # __init__(context, summary, *, cancel_event, identity_registry=None)
    # @Slot() run(): one outcome and finished exactly once.
```

- [x] Add focused RED regressions importing the new module inside tests: actual QThread loader call is off GUI, context preserved, detached summary copied in worker, success/missing manifest/untrusted result/exception/pre-cancel/during-hash/post-loader-cancel each emits exactly one conservative outcome and finished. Include actual committed publication fixture and tampered artifact proof, not only mocked boolean status.
- [x] Run the new worker file RED via stock wrapper with fresh `completion-worker-red-*` RunName; retain exact output.
- [x] Implement the dedicated worker. Copy summary in background, use existing strong identity registry scope and `file_validation_scope(check_cancel, progress)` around unchanged `load_snapshot_or_legacy`. Missing trust manifest retains the existing Chinese missing-manifest reason. Only loader SUCCESS yields success; cancellation before/after and through hash checkpoints yields cancelled even if loader catches an interrupted read and returns a failure. Unexpected exceptions yield failed; never emit success after cancellation. Do not write resume state, acquire/release leases, or touch QWidget in this module's worker.
- [x] Run focused GREEN after source changes; check actual trusted-loader path and original result bytes unchanged. Self-review, explicit commit, full D: report with RED/GREEN/noise/limitations.

### Task 2: GUI completion barrier, ownership and regression integration

**Files:** Modify `app/gui/main_window.py`; extend `app/gui/analysis_completion_validation.py` only for scoped job/lifetime management; create `tests/test_analysis_completion_validation_gui.py`; update relevant completion assertions in `tests/test_analysis_persistent_resume_v0627.py` and `tests/test_analysis_combined_publication_gui_v0634.py`; maintain dated docs/updates entry and this plan.

**Consumes:** Task 1 exact context/outcome/progress/worker interface. **Produces:** `_on_done` schedules full validation; separate current-identity GUI outcome method applies terminal and original display logic. Private helpers `_completion_needs_validation(self) -> bool`, `_schedule_completion_validation(self, summary: dict)`, `_apply_completed_analysis_summary(self, summary: dict)`, `_matches_completion_validation(self, outcome) -> bool`, `_accept_completion_validation_outcome(self, outcome)` are owned by this task. The first preserves the current scientific predicate; the schedule helper owns job setup; the display helper preserves completed-state-before-display; the final two enforce the identity/terminal rules before result application. Scoped validation job/thread is part of active work and cleanup barriers; no change to public resume APIs.

- [x] Add RED true Qt heartbeat/real-worker regressions. Controlled 350ms validation must not run on GUI; require multiple timer ticks while a synchronized backend is blocked, and compare broad maximum-gap bounds only as supplementary evidence. Use actual frozen request + real lease/state to prove running/lease retained while validating, completed before release, cancelled/failed not overwritten, old/duplicate outcomes ignored, output/identity preserved. Exercise native-independent thread start failure, page destruction, validation/scientific thread-finish order, log backlog/fault, no premature new-run/batch launch. Keep plot-only/no-frozen paths and existing batch behavior.
- [x] RED before GUI implementation through fresh stock-wrapper run. Inspect exact source lifecycle before changing the barriers; report concrete ambiguity promptly.
- [x] Integrate a narrowly scoped validation job and typed outcomes. Run must own pending-terminal disposition from scientific launch through result validation, so producer-finish events cannot release lease or advance work before terminal handling. Construct/wire QObjects in their correct threads. Keep parentless validation thread/job alive independent of QWidget deletion using the smallest scoped retainer; page destruction requests cancellation and defers non-widget resource release until its validation producer ends. No generic execution framework.

```python
def _on_done(self, summary):
    if not isinstance(summary, dict):
        self._on_failed("分析工作线程返回了无效摘要。")
        return
    if self._completion_needs_validation():
        self._schedule_completion_validation(summary)
        return
    self._apply_completed_analysis_summary(summary)

def _on_completion_validation_outcome(self, outcome):
    if not self._matches_completion_validation(outcome):
        return
    self._accept_completion_validation_outcome(outcome)
```

- [x] Add completion-validation branch before generic scientific/environment stop handling; cancel cooperatively and retain busy/lease until actual validation exit. Expose activity through has_active_work/close handling. Bind all progress/results to immutable run context; do not trust sender alone. Handle invalid/late payload and start/cleanup failures conservatively without success or closing another run's lease.
- [x] Update existing immediate completion assertions to wait for actual terminal signals/state and finished resources; do not bypass asynchronous production validation for test convenience or weaken scientific assertions. Reuse existing disabled-probe page helper and explicit QThread cleanup. Keep the original 100-pass regression scope intact.
- [x] Run focused new GUI cases first, then one covering batch on the amended code: both new completion files; `tests/test_analysis_command_log_gui_v0634.py`; `tests/test_analysis_persistent_resume_v0627.py`; `tests/test_analysis_combined_publication_gui_v0634.py::test_committed_worker_result_passes_real_single_completion_gate`; three previous functional repair files; `tests/test_analysis_resume_confirmation_v0627.py`; `tests/test_analysis_resume_gui_v0627.py`. Narrow subsequent reruns to concrete changed code after any failure. Synthetic parser/reader warnings and real permission failures must remain reported accurately.
- [x] Update docs/updates README dated status with exact measured scope/limits and D: report links. Self-review; explicit commit only changed task files. Full report D: including every failure, intervening change, commands, output and concerns.

## Final closure

### Task 2 implementation evidence (2026-10-28; independent reviews complete)

Implementation and local commits are recorded in [Task 2 report](D:/autogmx/tmp/sdd/2026-10-28-analysis-completion-validation/task-2-report.md). GUI now schedules the complete trust loader on the dedicated worker with immutable identity acceptance, a pending-terminal barrier established before scientific start, parentless retained validation lifetime, cooperative stop, and producer/log/lease barriers. Direct completion callers retain explicit scientific finish semantics; plot-only and batch display remain synchronous.

RED: 1 failed / 1 passed /26.736 s. Intervening fixture corrections and scoped failures remain in the report. Covering `completion-task2-covering-20261028-07`: 173 passed /5 genuine regressions /2 synthetic XTCReader warnings /301.946 s JUnit /exit 1. Five never-started scientific launch-cleanup regressions were corrected by clearing pending only for the current, token-matching, proven-never-started staged thread. Post-covering worker telemetry is bounded to 10Hz without dropping cancellation/hash checkpoints or initial progress notice.

Final scoped `completion-task2-final-delta-20261028-08`: 24 passed /42.129 s JUnit /exit 0, no failures/errors/skips or pytest warning summary. Includes whole worker file, deterministic progress/cancel checkpoints, GUI heartbeat/stop, both failed launch families (nine cases), and the previously-unrun original combination-number preservation node. Final controlled 350ms block: 34 GUI ticks, maximum gap 62.216 ms; completed precedes lease close and immutable evidence remains unchanged. This final scoped batch validates the discard/telemetry delta; the entire earlier covering batch was not repeated on final code. Raw synthetic TPR/netCDF records are separately documented, not suppressed.

Both task reviews and the [final integration review](D:/autogmx/tmp/sdd/2026-10-28-analysis-completion-validation/final-integration-review.md) give specification PASS / quality APPROVED. Final reviewed range is `66aff58073fa4d65e651da395a738badef73d2b4..f0db33aeba35ad230137b38c240876ecbadc5438`, with no actionable final findings. Task 1 worker evidence and both task review reports remain in the same D: directory. This closure changes documentation only.

Resume confirmation and rerun preparation stay synchronous and open; no real MD, remote/native stability, packaging, release or full production-input performance claim. Detached lease-close failure after page destruction remains conservatively retained without a live retry owner, a documented future lifecycle edge. The complete evidence, decisions and remaining scope are in the [phase report](D:/autogmx/reports/AutoGMX-analysis-completion-validation-20261028.md).

After both task reviews, run one broad read-only integration review on the entire current plan range. Extra tests only for an unresolved concrete risk. The original controlled diagnostic completion node may be used for before/after evidence; its resume-confirmation node is expected to remain failing and must not be hidden or called resolved. Record observed heartbeat improvement, durable state/lease ordering and remaining scope separately. No real remote/scientific/native stability acceptance claim.
