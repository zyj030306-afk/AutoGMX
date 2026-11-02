# Analysis Resume / Rerun / Copy Background Preparation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development, sequential implementers, independent task review (spec and quality) after each deliverable, and one final integration review. User already chose this method; do not request the execution choice again.

**Goal:** Keep recovery, frozen rerun and copy preparation responsive while preserving exact scientific identity, one-use launch authority and safe resource ownership.

**Architecture:** Extract verified execution data from QObject construction; add a dedicated parentless preparation worker/job with prepare/GUI-assembly/commit/handoff phases; integrate both page and standalone copy dialog. The worker owns lease/proof and all preparation I/O. GUI constructs existing science QObjects from detached validated data and starts only after the current committed preparation producer exits. Late cancellation performs background rollback under the same live lease before cleanup.

**Tech Stack:** Python, PySide6, real QThread/QObject event loops, existing resume/state/lease/full identity and publication APIs, pytest.

**Spec:** `docs/updates/2026-11-02-analysis-resume-preparation-design.md`, explicitly approved by user on 2026-11-02. Baseline design commit `0612a35`; existing source completion phase at `e74e655` is complete.

## Global Constraints

- Retain complete existing trust loaders, transaction, full SHA256, strict selected-residue decoding, scientific definitions and exact-identity cache rules. No existence/mtime shortcut, suppressed validation, or scientific recomputation/mutation.
- Restore frozen controls and wire the exact science QObject before clearing stop or persisting running. One-use confirmation remains bound to the same lease/root/request/state; keep it worker-owned, never deepcopy/serialize it or hold an RLock across handshake/thread boundaries.
- Source request/results/state remain immutable for copy/rerun. Ordinary resume changes only existing permitted state/ownership/log metadata. Copy writes matching request and created state, never science commands. Rerun uses a different empty output outside source and frozen parameters, then launches immediately.
- Support cancel at every handshake and between commit/accept/exit/start. No cancelled/stale/duplicate job can commit, launch, display success or close another run's lease. Preserve original stop until assembly succeeded; restore stop and legal cancelled history after interrupted commit/launch. Never erase history or unknown/partial files.
- Lease is retained until safe handoff or terminal disposition, all producers and logs finish. No worker QWidget, GUI blocking wait, terminate or processEvents around sync preparation. Parentless retained job must abort itself if widget dies while awaiting assembly. Progress at most10Hz; all hashing/cancel checkpoints remain.
- All generated local scratch, diagnostics, reports, raw logs, JUnit, cache, bytecode and test output under D:/autogmx. Use stock `D:/autogmx/scripts/Run-AutoGMXTests.ps1`, unique RunName (it exits its caller shell); tests sequential, no source edits while tests run. Current sandbox needs reviewed escalation for D: writes/test runs; request exact D: action, never generate on C: or change permissions to bypass denial.
- Maintained source/test source/docs stay in current C: checkout. Use apply_patch, explicit Git staging, preserve original four untracked entries and historical failures. No cleanup/delete/permission changes, machine TEMP, version bump, push/package/release, real MD or remote deployment.
- No implementer/reviewer subagents; controller owns delegation. Missing legacy builder remains blocked; injected complete builders get Qt-free strict preparation. First new-analysis preparation, batch recovery and native/remote/large-production acceptance remain outside this phase.

### Task 1: Cancellable domain preparation and pure decoded execution boundary

**Files:** Modify `analysis/resume.py`, `app/gui/analysis_resume_worker.py`, `app/gui/main_window.py` only at frozen preparation extraction; create `tests/test_analysis_verified_execution_preparation.py`; extend domain confirmation/copy tests only where new optional hooks require assertions.

**Consumes:** `decode_frozen_request`, existing execution relocation logic, `revalidate_confirmed_resume`, `copy_resume_request_as_new`, `inspect_resume`.

**Produces:** In `analysis_resume_worker.py` define:

```python
@dataclass(frozen=True)
class DecodedFrozenExecution:
    execution_request: dict
    decoded: dict
    frozen_input_records: tuple[dict, ...]
```

Define `decode_verified_execution_request(request, approved) -> DecodedFrozenExecution`: detach the request through its existing JSON round trip, apply verified replacements to main/support/binding paths and the transient topology-fingerprint path, call unchanged `decode_frozen_request`, and rebase execution-only input records. Implement the existing `_prepare_frozen_single_analysis_with_identity` domain transformation once, with no QWidget/QObject creation, disk/state mutation or science command. GUI's existing private preparation becomes `decode_verified_execution_request` followed by `_construct_prepared_single_analysis(request, execution)`, the latter creating/wiring/tracking the existing science worker from `execution.decoded` and `execution.frozen_input_records` without hashes/reads/decode. Existing sync initial-new-analysis behavior remains valid; new async paths consume the constructor directly.

Add keyword-only optional `cancel_event=None, progress=None` to `revalidate_confirmed_resume` and `copy_resume_request_as_new`, preserving all current callers and validations. Forward to unchanged inspect/input checks and insert cooperative checks before/after heavy work and before target mutation. A cancelled copy may retain an already-committed matching request/created pair; write failures retain partial evidence and never claim rollback. Thread-local validation scope covers strict topology hash checkpoints; cancellation before/after noninterruptible parser returns must be honored. Keep source/target collision rules and all publication checks.

- [ ] Add RED meaningful tests: exact standard fields, relocated main/support/binding paths, rebased auxiliary output/fingerprint, old catalog key alias rejected through actual strict decoder seam, immutable request bytes, and helper creates no QObject/command. Use existing real frozen fixture and make_workflow_request/catalog helpers.
- [ ] Add cancellation assertions for optional hooks using real lease/proof/source-copy fixtures. Representative core checks:

```python
event = threading.Event()
event.set()
with resume.acquire_output_lease(root, request['request_digest']) as lease:
    with pytest.raises(resume.ResumeCancelled):
        resume.revalidate_confirmed_resume(
            root, preview, proposed_relocations={}, lease=lease,
            cancel_event=event)
assert (root / 'request.json').read_bytes() == frozen_bytes
assert resume.read_resume_state(root)['state'] == previous_state
```

Also cancel at a nonzero real hash checkpoint and during source-copy verification; ensure no target scientific files created or source mutation. Default no-hook behavior still produces current one-use proof and copy output.
- [ ] Run fresh `resume-domain-red-*` stock wrapper before implementation; retain exact failures. Implement extraction/hooks, then focused GREEN on new file and affected domain test nodes. Cover existing failed-start cleanup boundaries when refactoring GUI constructor; do not change startup protocol yet. Use unique names and record exact commands.
- [ ] Self-review input/proof/state rules, explicit commit, full report D: with every failure/change/noise and limits. Do not implement worker/job or async GUI in this task.

### Task 2: Dedicated background preparation handshake and lifetime

**Files:** Create `app/gui/analysis_preparation.py` and `tests/test_analysis_preparation_worker.py`; extend Task1 hooks only if an identified protocol need cannot be met otherwise, reporting any interface change to controller.

**Consumes:** Task1's exact data/decoder/constructor split and cancel/progress-compatible domain APIs. **Produces:** Dedicated worker/job interfaces (not a general execution framework):

```python
@dataclass(frozen=True)
class PreparationContext:
    token: int
    action: str                 # resume / rerun / copy
    source_dir: Path
    target_dir: Path
    preview_digest: str | None

@dataclass(frozen=True)
class PreparationReady:
    context: PreparationContext
    request_digest: str
    request: dict
    execution: DecodedFrozenExecution

@dataclass(frozen=True)
class PreparationOutcome:
    context: PreparationContext
    status: str                 # committed / copied / cancelled / failed
    request_digest: str | None
    message: str

class AnalysisPreparationJob(QObject):
    ready = Signal(object)
    outcomeReady = Signal(object)
    progress = Signal(object)   # identity-bound, max10Hz
    exited = Signal(object)     # context; actual tracked I/O producer finish
    # __init__(context, inspection, proposed_relocations, *, identity_registry=None)
    # start(); commit(context, request_digest); cancel(); detach()
    # take_lease(context, request_digest): once, committed + all I/O exited only
```

Worker is a QObject moved to the parentless job's retained QThread, receives thread-safe Event and immutable context. Its preparation slot returns to its event loop after ready, so queued commit/abort can run. The live lease and original proof stay in worker-owned protocol state. GUI never receives or copies confirmation capability and never directly calls worker slots across threads.

Resume: acquire lease, revalidate current preview, compute approved relocation, strictly decode detached execution. Rerun: full source copy under existing rules, reacquire target lease and inspect/revalidate target request before decode; compare and bind new digest. Copy: full source verification and target request/created initialization only; no ready/commit science phase, report copied only when safe completion is known. Default missing legacy builder fails; injected builder uses pure preparation callback and original adoption validation, without QWidget access.

Commit: accept exact live context/digest once; after GUI assembled objects, revalidate original request/state and input/checkpoint evidence against prepared snapshot under same lease, reject drift (do not silently switch prepared data); persist confirmation, clear stop and confirm running using original API/proof. Check cancellation throughout. Copy/new-target partial writes and after-commit resume history are retained accurately.

Late cancellation can arrive after committed outcome emission or initial I/O thread exit, before accepted launch. Job must retain lease and perform legal stop/state recovery in background before terminal release; a narrowly scoped retained cleanup producer is permitted for this race. No GUI blocking lock acquisition/I/O rollback, no orphan thread waiting forever for a destroyed widget, no early lease close after outcome but before cleanup. `take_lease` is one-use, validates context/digest/cancel/producer exit, and does no file I/O. Detached close failures stay conservative and visibly recorded in job diagnostics; no permissions/deletion.

- [ ] Write RED real Qt-thread protocol tests before implementation. Key handshake assertion:

```python
job.start()
wait_until(lambda: ready_payloads)
assert resume.read_resume_state(root)['state'] == original_state
assert stop_request_path(root, 'analysis').read_bytes() == original_stop
with pytest.raises(resume.OutputLeaseError):
    resume.acquire_output_lease(root, request['request_digest'])
job.commit(ready_payloads[0].context, ready_payloads[0].request_digest)
wait_until(lambda: outcomes and io_exited)
lease = job.take_lease(context, request['request_digest'])
assert resume.read_resume_state(root)['state'] == 'running'
```

Add independent failure/cancel paths, no broad sleep/repeat loop. Verify loader/hash/decode/metadata calls on real non-GUI thread and no science commands; wrong/duplicate commit, old context/root/digest, source/input/state drift, missing/invalid manifest, pre-set/during-hash/after-ready/during-commit/after-outcome/after-thread-exit cancel. Destroy owner while waiting ready; held lease persists until recovery/producer exit; exactly one final disposition and one handoff. Exercise start-before/after-native-start exceptions, no outcome, progress rate bound without checkpoint reduction, actual committed source copy with immutable scientific snapshot.
- [ ] Run unique `resume-preparation-worker-red-*`, implement protocol/lifetime, then focused GREEN whole new file. Before broadening tests, resolve concrete failures and retain evidence. Self-review ordering; commit and full D: report. GUI integration belongs Task3.

### Task 3: Responsive page/dialog recovery, rerun and copy integration

**Files:** Modify `app/gui/main_window.py`, `app/gui/analysis_resume_dialog.py`; extend preparation module only for scoped ownership needs; create `tests/test_analysis_preparation_gui.py`; adapt relevant existing resume/rerun/copy/persistent tests to actual asynchronous state/producer events; update this plan and docs/updates README.

**Consumes:** `DecodedFrozenExecution`, `_construct_prepared_single_analysis`, Task2 context/ready/outcome/job APIs. **Produces:** All three GUI entry points use background preparation, current accepted data drives exact original science QObject, one-use lease handoff and original completion/log barriers remain.

- [ ] Add RED real Qt heartbeat tests before changing GUI. Separate event-synchronized350ms stalls for revalidation, strict residue decode/catalog, rerun source-copy verification and standalone dialog copy. Verify non-GUI identities and multiple ticks while blocked; maximum-gap bound only supplementary. Include real root/request/state/stop/lease fixtures, exact source snapshots and actual publication fixture.
- [ ] On accepted resume/rerun create one current identity-bound job, disable relevant actions/parameters, show preparation status and allow cancel. Directory pickers remain GUI, preserve duplicate nested picker protection and recheck active work afterward. Dialog copy uses same backend with a scoped owner; standalone dialog works, parent AnalysisPage observes copy activity in has_active_work. Closing/cancel applies to preparation as well as preview inspection. A failed operation restores correct retry controls; no success or dismissal until actual outcome/exit/start conditions.
- [ ] Ready handler checks context/job/root/digest/cancel, restores frozen controls using supplied verified residue/catalog (no sync decoder fallback), constructs/stages `_construct_prepared_single_analysis` output, then sends commit. Preserve run pending terminal from preparation admission through completion phase. Outcome and thread exit can arrive in either order; launch is eligible only on current committed, uncancelled result, all preparation I/O producers exited and safe one-use lease handoff. Worker wiring/controls failure sends background abort before state running.

```python
def _on_preparation_ready(self, payload):
    job = self._preparation_job
    if not self._matches_preparation_ready(payload):
        return
    prepared = self._construct_prepared_single_analysis(payload.request, payload.execution)
    self._restore_frozen_request_controls(
        payload.request, verified_residue=payload.execution.decoded['residue_request'])
    self._stage_prepared_single_analysis(prepared)
    job.commit(payload.context, payload.request_digest)
```

Task3 owns `_preparation_job`, `_matches_preparation_ready(payload) -> bool` (matching live job/token/source/target/digest and uncancelled state), and `_on_preparation_ready(payload)`. The pseudocode gives successful ordering; exception handlers dispose only proven-never-started objects, keep started science producers alive and request stop. Normal launch is the exact assembled objects, not a new decode/construction. Parentless preparation survives owner destruction without touching dead widgets.
- [ ] Stop handling checks preparation first; cannot fall through to old environment-preparation branch or synchronously acquire worker state lock. Main close/new analysis/batch/rerun/relocation actions respect preparation and cleanup activity. Maintain first-terminal wins and old/double callback guards. Do not redesign new-analysis startup, comparison, unrelated native lifetime or completion worker rules.
- [ ] Adapt existing tests' immediate assertions to explicit Qt event/state/exit waits, never reduce scientific/proof/lease assertions or create production sync compatibility bypass. Test all handshake cancels, root/context mismatch, target race, immutable source fields, auxiliary references/path relocation, same/nonempty/descendant target rejection, controls rollback/retry and worker failures.
- [ ] Run focused new GUI RED/GREEN and only changed existing nodes while iterating. Then ONE sequential covering batch:

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'resume-preparation-covering-20261102-01' -TestArguments @(
 'tests/test_analysis_verified_execution_preparation.py',
 'tests/test_analysis_preparation_worker.py',
 'tests/test_analysis_preparation_gui.py',
 'tests/test_analysis_resume_confirmation_v0627.py',
 'tests/test_analysis_resume_gui_v0627.py',
 'tests/test_analysis_persistent_resume_v0627.py',
 'tests/test_analysis_resume_functional_copy.py',
 'tests/test_analysis_resume_published_results.py',
 'tests/test_analysis_rerun_functional.py',
 'tests/test_analysis_completion_validation_worker.py',
 'tests/test_analysis_completion_validation_gui.py',
 'tests/test_analysis_command_log_gui_v0634.py',
 'tests/test_analysis_combined_publication_gui_v0634.py::test_committed_worker_result_passes_real_single_completion_gate',
 'tests/test_analysis_combined_publication_v0634.py::test_combined_summary_keeps_publication_and_numbers','-q')
```

If that RunName is already used, choose the next unique suffix without deleting/reusing it. Subsequent runs only for concrete failures/changed code, do not repeat an unchanged broad batch for green. Preserve every result, synthetic parser/reader warning and actual permission failure with exact code boundaries.
- [ ] Update dated docs/updates README and plan with exact measured state/stop/lease/cancel order and limits, self-review, explicit source/docs commit, full D: report; no release/push/package/version bump. Distinguish source closure from real MD/remote/Linux/HPC/production scale.

## Final closure

After all task reviews, one strongest-available-model read-only integration review covers the whole current phase starting at e74e655. Any final findings use one fix wave and scoped re-review. Resolve cannot-verify items without pretending unavailable evidence exists; retain original basetemp access denial and historical diagnostics as historical evidence. Record all test/heartbeat observations, failures, source boundaries and decisions in D: ledger/report; user policy overrides skill scratch-on-C and delete-at-finish defaults.

## Execution checkpoint — 2026-11-02 (historical recovery snapshot)

- User approved this design and execution; do not request design approval again. Task 1 (`a102e565b85b3530640e694d65e29c6bd0af32eb`) and Task 2 (`b1b1084a5bba4044ba64e4cb608566eb80b54515`) independently passed spec and quality review. Their reports/reviews and ledger are in `D:/autogmx/tmp/sdd/2026-11-02-analysis-resume-preparation`.
- Task 3 implementation and test adaptations remain **uncommitted**. Preserve them and the four original untracked entries. Do not repeat implementation, RED tests or the covering batch. Task 3 has not had independent review or final integration review.
- The one planned covering run `D:/autogmx/tests/resume-preparation-covering-20261102-01` finished at 2026-11-02T12:13:16+08:00, exit 0: **267 passed, 2 warnings in 283.74s**. Both warnings are synthetic-fixture XTCReader deallocation errors (`_xdr` absent). Retained pytest.log also includes invalid synthetic TPR diagnostics and the netCDF4 warning; nothing was suppressed. `ApplicationRepairVerified` remains false: this is source-test evidence, not real MD/remote/native production acceptance.
- Two concrete self-review corrections remain to implement after that run: include preparation in the dialog `closeEvent` guard; defer GUI live-path/log-tail attachment from ready until successful lease handoff so pre-handoff abort cannot release ownership before presentation I/O finishes. Test only directly affected close/handshake/start-failure nodes afterward; the covering result refers to code before these pending changes.
- Preserve earlier failures: copy heartbeat GREEN01 had PermissionError writing its fixture's `analysis_sampling.json` before the GUI action; a buffered handshake run was interrupted without a final result; a later native-start-after-spawn timeout did not reproduce in scoped retry or covering and is not claimed as diagnosed. No ACL changes, deletion or bypass was performed.
- The Task 3 implementer and its recovery agent failed with `continuation_history_incomplete` / `cipher_incompatible`. Automatic approval review then failed with the same infrastructure error on a narrowly scoped D: ledger append. That append was **not executed**; the review explicitly did not determine the action unsafe. Do not bypass approval or write generated evidence on C:. Read-only root checks confirmed covering completion. Restore the Codex session/approval service before further D: writes or tests.
- Resume at Task 3 completion: inspect existing diff, make the two scoped corrections, targeted verification, update docs/README and full D: report, explicit local commit, independent spec/quality review, then final whole-phase integration review from `e74e655`. No push, package, release, version bump or real MD is authorized by this phase.

## Task 3 implementation completion — 2026-11-02

Implementation and source-test deliverables above are complete; independent Task 3 spec/quality and final whole-phase reviews remain pending. Full retained history, failure boundaries, file list and commit are recorded in `D:/autogmx/tmp/sdd/2026-11-02-analysis-resume-preparation/task-3-report.md`. No completed earlier task or covering batch was repeated after recovery. D: approved writes/tests resumed through the ordinary reviewed path; no permission bypass or historical cleanup occurred.

- The page and standalone dialog now use identity-bound preparation jobs; current context/token/root/digest, cancellation, committed outcome and actual producer exit all gate the one-use lease handoff. Pending ownership, copy work and launch recovery block new work. The original science QObject is assembled once using verified domain data, with no GUI strict-decoder fallback; controls roll back on failure. Close/reject waits preparation cleanup; forced owner destruction detaches the parentless job.
- Commit ordering remains `GUI assembly → backend revalidation → persist_confirmed_resume → clear_stop_request → confirm_resume_state → producer exit + accepted outcome → take_lease → presentation attachment → same science start`. Pre-commit cancellation preserves original state/stop; cancel after persist/clear but before confirm keeps created plus resume_count=1 (legal history, not erased); committed/handoff cancellation restores stop and records cancelled under the same lease. Copy/rerun source snapshots remain unchanged; copy target remains created and no science is launched.
- Post-handoff native-start failure uses parentless background stop/state recovery. Started science is never disposed as unstarted; state restoration waits the direct native-exit Event, then reconciles only that recovery's captured producer with GUI bookkeeping. Log drain, tail close and final live append precede the recovery release barrier; subsequent finalization cannot write through a released live path. No GUI filesystem rollback or blocking thread wait was added.
- The two pending corrections were applied (dialog close guard; live path/tail only after lease handoff). Scoped finish-01 then reproduced native-start-after incomplete bookkeeping: pytest 15 passed/1 failed/33.70s (JUnit33.567s), native ExitCode=-1073740791, wrapper shell1. Diagnostics: finish_requested=True, presentation_finished=True, worker_finished=False, terminal_pending=False, science_finished=True, logs_finished=False. The first timeout and finally timeout are retained; no separate Qt fatal/QThread destruction diagnostic was captured. The native code and older intermittent failure are not claimed to have a proved low-level cause.
- After the exact recovery/log-barrier fix, `resume-preparation-gui-finish-20261102-02`: 17 passed/18.50s (JUnit18.042s), native/shell exit0, 0 failures/errors/skips, no pytest warnings or logged WARNING/TPR CRITICAL. It covers six directly affected node families; new `after_delayed_gui_exit` deterministically withholds ordinary GUI producer completion and still proves real science exit, lease-held live appends, empty final producer set and detached tail/live path. Existing six handshake cancel points, before/noop/after native start, close/reject/destroy, ready identity/control rollback and outcome-after-exit paths pass.
- The prior only planned covering remains 267 passed/2 warnings/283.74s, before these final deltas; raw log has 64 synthetic TPR CRITICAL +1 netCDF4 WARNING. No sum of batches or claim of final full-suite/production acceptance. Earlier RED, fixture PermissionError, interrupted no-result handshake, assertion mistakes and native failure evidence remain intact; see exact per-run inventory in the report. Heartbeat tests prove off-thread work and at least five GUI ticks during separate350ms event barriers, not measured production throughput.
- Maintained source/docs remain here; all generated output remains D:. Original four untracked entries preserved. Missing legacy builder stays blocked; new-analysis preparation, batch recovery, native/remote/large-data/MD/Linux/HPC acceptance, version/package/push/release remain excluded. Self-review does not replace controller-owned independent reviews.

## Source and review closure — 2026-11-02

Task 3 was committed as `ca15e2a5cd524a0877f13ea039d3e42b532dbe6c`. Its independent review (`D:/autogmx/tmp/sdd/2026-11-02-analysis-resume-preparation/task-3-review.md`) reports specification PASS and quality APPROVED, no Critical/Important. All three implementation tasks have now independently passed.

Final whole-phase reviewer `/root/resume_phase_review` (`gpt-6-astra`, xhigh) returned **APPROVE / specification PASS / quality APPROVED** for exact `e74e6555ad1b11b4747ae6886f90354c28c3da9b..ca15e2a5cd524a0877f13ea039d3e42b532dbe6c`: 16 files, 2,839 additions / 195 deletions. It checked extraction and strict identity, worker-owned same-lease proof, full validation/cache/publication and science preflight, assembly-before-commit, one-use handoff, stop/legal history, late cancellation, immutable copy/rerun, destroyed-owner cleanup, native-start recovery and producer/log release barriers. No Critical/Important finding or fix wave was required. One nonblocking test-hygiene finding retains the synthetic TPR/netCDF4/XTCReader diagnostics already recorded above. No tests were rerun by either reviewer.

The final review original is in the reviewer's final message in this Codex chat. Attempts to write its D: report first failed Windows command parsing, then the controller's ordinary `require_escalated` D: write was **not executed** because automatic approval review failed with `continuation_history_incomplete` / `cipher_incompatible`. The service explicitly did not judge the action unsafe. Do not bypass approval, move generated reports onto C:, or claim `phase-review.md` exists. Remaining administrative work after service restoration is to save the returned review to `D:/autogmx/tmp/sdd/2026-11-02-analysis-resume-preparation/phase-review.md`, append final ledger disposition and write the D: phase summary. Source fixes and independent reviews are complete; no implementation, RED, covering or scoped test repetition is needed for this persistence-only recovery.

Verification remains exactly the earlier 267-pass/2-warning covering before final deltas and the final affected 17-pass/exit0 run. This is source-level closure with stated synthetic/native/production limitations, not a release or actual MD/UU/Linux/HPC acceptance. Existing source checkout and D: evidence were retained under the recorded rulings (possible later isolation work and extra storage); no cleanup, version bump, package or push was performed.

## Report persistence completed — 2026-11-02

After the user requested report persistence and the environment permitted D: writes, the controller saved the final reviewer's returned text to `D:/autogmx/tmp/sdd/2026-11-02-analysis-resume-preparation/phase-review.md` and the phase summary to `D:/autogmx/reports/AutoGMX-analysis-resume-preparation-20261102.md`. Both new files passed exact content readback; SHA256 was recorded in the D: ledger. Earlier failed-write entries above remain historical evidence, superseded by this completed disposition. No implementation or test run was repeated. Final spec/quality APPROVED and nonblocking diagnostic limits stand; persistence-only administrative work is complete.
