# Comparison Startup Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development, one bounded implementation deliverable, independent spec/quality task review, then final whole-phase review. User already chose this workflow and approved this design; do not ask again.

**Goal:** Comparison and color rerender startup failures leave a visible, retryable state only after actual producer cleanup, preserving existing reports and scientific identity.

**Architecture:** Give both existing launch entry points a shared, comparison-specific startup/disposition boundary inside AnalysisPage. Track generation, kind and concrete objects; distinguish proven-never-started disposal from retained, cancelled running producers. Preserve existing terminal relays, trusted loader, comparison engine and rerender worker; use actual thread exit to complete recovery and release admission.

**Tech Stack:** Python, PySide6 QObject/QThread/signals, threading.Event, pytest, existing trusted comparison/publication interfaces.

**Spec:** `docs/updates/2026-11-02-comparison-startup-recovery-design.md`, explicitly approved by user 2026-11-02. Previous background resume phase is complete and must not be repeated.

## Global Constraints

- Ordinary comparison startup failure displays its reason and restores retry only after producer/object cleanup; no success, result creation or deletion is claimed.
- Color startup failure preserves the original completed report, results and committed color request. It shows update failure and restores the original report after cleanup; no scientific metric recomputation.
- Match current generation and concrete objects; late started/progress/success cannot overwrite startup failure or dispose another task. Existing stale-thread scheduled retry remains one-shot, never a polling loop.
- Cover constructor, thread constructor, wiring, moveToThread false/raise, start-before/after/noop failures. Only proven-never-started workers can be directly deleted; started/finished or uncertain threads remain retained until safe actual exit. Uncertainty stays visible/conservative.
- After native start failure, set that task's cancellation event and retain activity protection until actual producer exit. No GUI wait, terminate or processEvents loop for production cleanup. A terminal signal is not proof of producer exit.
- During cleanup block duplicate comparison/rerender and related new-analysis admission. Explicit retry after cleanup launches once. Preserve unrelated batch completion and previous resume/preparation behavior.
- Preserve full trust/SHA256/evidence loaders, comparison algorithms, numerical results, source files, manifests and saved requests. Color rerender never invokes comparison engine/MD. No weakened checks or suppressed production diagnostics.
- All generated scripts/evidence/logs/reports/cache/bytecode/test output under D:/autogmx. Use unique stock D:/autogmx/scripts/Run-AutoGMXTests.ps1 runs (exits caller). Tests sequential, no source edits during runs; no ACL/TEMP changes, historical cleanup, deletion or denied-path traversal.
- Maintain source/test source/docs in current checkout; apply_patch source edits; explicit local Git staging. Preserve original None/ and three docs/superpowers/plans untracked entries. No version bump, push, release, package or actual MD/remote/Linux/HPC execution.
- Current permissions are unrestricted with approval policy never: omit sandbox_permissions in every exec call. Do not copy earlier escalation parameters.
- No implementer/reviewer subagents. Controller delegates reviews. Exclude initial-new-analysis async conversion, comparison trust-loader performance/reuse redesign, generic destroyed-page task retention, old native/PermissionError root causes and production acceptance.

## File map

- `app/gui/main_window.py`: existing comparison admission, launch, terminals and thread cleanup; add only local startup/disposition state/helpers needed by these paths. Do not build a generic job framework.
- `app/gui/comparison_worker.py`: if required to uphold the original-report contract, add an optional comparison-only execution admission gate. GUI opens it only after native start returns successfully and current lifecycle is confirmed; on startup failure it cancels and releases the gate so a live thread exits without executing the engine/rerender. Existing direct worker construction/run remains compatible. This scoped file extension was recorded as a controller ruling after self-review; no scientific or publication algorithm redesign.
- `tests/test_analysis_comparison_startup_recovery.py` (new): maintained failure/cleanup/retry tests with real QObject/QThread events and immutable report snapshots.
- `tests/test_analysis_comparison_lifecycle_v0613.py`, `tests/test_analysis_comparison_color_gui_v0614.py`: change only concrete affected assertions/fixtures while retaining stale generation and no-science checks.
- This plan and `docs/updates/README.md`: exact implementation/test/review status, preserving historical evidence.

### Task 1: Safe comparison and color startup failure recovery

**Consumes:** Existing `_start_comparison(request, datasets=None)`, `_start_comparison_color_rerender(colors)`, generation-bound ComparisonTerminalRelay, `_on_comparison_thread_finished`, `restore_comparison_request`, `_run`, `has_active_work` and manual comparison availability.

**Produces:** Same callable entry points with contained failures; ordinary failed or original color succeeded/retryable only after cleanup. Private helpers/fields are comparison-specific; report their names and disposition contract. No downstream task requires a new public API.

- [ ] Add failing maintained tests before production edits. Existing D probe demonstrates three original defects; import/adapt its contracts, do not repeat it merely to recover evidence. Use controlled runnable trust seam only for lifetime tests and label this boundary. Preserve separate real trust integration tests.

```python
from types import SimpleNamespace
import pytest
from shiboken6 import delete
from analysis.comparison import ComparisonRequest
from app.gui import main_window as gui

@pytest.mark.parametrize('kind', ['comparison', 'color'])
def test_constructor_failure_returns_retryable_ui(tmp_path, monkeypatch, keep_qapplication_alive, kind):
    monkeypatch.setattr(gui.QTimer, 'singleShot', lambda *_args: None)
    monkeypatch.setattr(gui, 'restore_comparison_request',
        lambda *_a, **_k: SimpleNamespace(state='runnable', message=''))
    page = gui.AnalysisPage()
    request = ComparisonRequest('ref', ('cmp',), ('rmsd',), tmp_path / 'comparison')
    report = tmp_path / 'previous-report.md'
    before = b'original completed report'
    report.write_bytes(before)
    def fail(*_args, **_kwargs):
        raise RuntimeError('injected constructor failure')
    try:
        if kind == 'color':
            page._completed_comparison_results = (object(),)
            page._completed_comparison_root = request.output_root
            page._completed_comparison_report = report
            page._pending_comparison_request = request
            page._comparison_status = 'succeeded'
            monkeypatch.setattr(gui, 'ComparisonColorRerenderWorker', fail)
            page._start_comparison_color_rerender({'ref': '#123456', 'cmp': '#ABCDEF'})
        else:
            monkeypatch.setattr(gui, 'ComparisonWorker', fail)
            page._start_comparison(request, {'ref': object(), 'cmp': object()})
        assert not page.has_active_work()
        assert page._comparison_thread is None
        assert page.run_button.isEnabled()
        assert not page.stop_analysis_button.isEnabled()
        assert page._comparison_status == ('failed' if kind == 'comparison' else 'succeeded')
        assert report.read_bytes() == before
        if kind == 'color':
            assert page._pending_comparison_request is request
            assert page._completed_comparison_report == report
    finally:
        page._analysis_eta_timer.stop()
        delete(page)
```

Also test QThread constructor/wiring exceptions, malformed/late/double callback identity, native-start-after error and terminal/exit ordering. Use a real worker loop waiting on a bounded Event: start the real QThread then raise from its Python start wrapper; wait for actual worker entry and hold it so activity/button/close/new-run guards can be asserted. After setting cancellation, late worker success must not publish success or commit rerender colors. Release event and await actual exit, then assert final status/report and one explicit retry. Native producer finish may be delivered before the queued terminal; cover no terminal and out-of-order delivery with event synchronization, never arbitrary long sleeps. Cleanup every test's live native thread in finally without destroying it early.

- [ ] Run unique `comparison-startup-red-20261102-*` using stock wrapper on only new tests; record expected failing nodes. Do not modify source while running.
- [ ] Implement shared startup/disposition in the existing page. Establish current task identity before wiring; retain references around start. Treat explicit move false as failure (old API None remains accepted). Detect silent native start no-op via available real QThread state; do not use fake-thread compatibility branches in production. Adapt test fakes to expose honest lifecycle observations if needed.

```python
# Required ordering, not a new framework:
# capture kind/generation/prior color publication
# construct -> bind disposal/exit observation -> move -> wire -> start
# except before proven start: dispose exactly owned objects -> finalize failure
# except after/uncertain start: latch failure -> cancel -> retain until actual exit
# actual exit for same identity: finalize failure once -> restore retry/report
```

Keep a failed-start latch distinct from ordinary successful terminal state so stale signals cannot overwrite it. Do not automatically requeue a failed color request forever; retain original committed colors and allow deliberate later retry. Continue the existing single scheduled replacement behavior for a previously invalidated worker, without allowing old cleanup to alter a new run. Ensure `_run` and comparison entry guards prevent overlapping work during cleanup; terminal handlers must not make shared controls imply a disposed thread before actual exit.

If native thread work could begin before `thread.start()` returns, gate entry to the existing worker's actual engine/rerender. A start-after error must cancel and release that wait without running science or touching prior publication; a successful start opens the gate exactly once. Test this with the real ComparisonWorker/ComparisonColorRerenderWorker and injected engine/rerender sentinels, preserving prior report bytes and committed request. Merely preserving GUI pointers does not prove prior files stayed intact. Add only directly affected tests after the initial covering run, accurately marking that batch as pre-gate evidence; do not repeat it.

- [ ] Run focused GREEN of the new file; resolve concrete failures and retain all prior runs. Self-review original color bytes/results/request, thread ownership, started-versus-unstarted disposal, stale generation and cleanup admission. Do not expand to unrelated performance/reuse changes.
- [ ] Once focused tests pass, run ONE covering batch with unique name (increment suffix if occupied):

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'comparison-startup-covering-20261102-01' -TestArguments @(
 'tests/test_analysis_comparison_startup_recovery.py',
 'tests/test_analysis_comparison_gui_v0613.py',
 'tests/test_analysis_comparison_lifecycle_v0613.py',
 'tests/test_analysis_comparison_color_gui_v0614.py',
 'tests/test_analysis_comparison_cross_tree.py',
 'tests/test_analysis_comparison_trust_v0614.py',
 'tests/test_analysis_preparation_gui.py::test_pending_ownership_blocks_admission_and_unstarted_science_timeout',
 'tests/test_analysis_preparation_gui.py::test_page_cancellation_at_every_handshake', '-q')
```

Subsequent testing only for concrete failures/amended nodes. Report exact warnings/native statuses, interrupted runs and fixture limitations. Do not run the earlier267-case resume covering again.

- [ ] Update plan and docs/updates README with exact results and remaining review gates, inspect whitespace/diff, explicitly commit intended source/test/docs. Write full `task-1-report.md` under this plan's D: workspace with BASE/HEAD, file list, commands/results/diagnostics, self-review and remaining risks. Return only status, commits, one-line test summary and concerns; no nested agent review.

## Review and closure

### Task 1 implementation checkpoint (2026-11-02)

Implementation and implementer self-review complete; independent task spec/quality and whole-phase review remain pending. `ComparisonStartup`, the existing generation relay, `_launch_comparison_producer`, `_release_comparison_producer`, `_finish_comparison_startup_failure`, and `_comparison_terminal_controls` implement one comparison-specific ownership/disposition boundary. Execution-gate file-map extension above is implemented with default-None compatibility for direct workers. No scientific algorithms, loaders, hashes, manifests, saved requests or numerical calculations were changed.

- Maintained tests were added before production edits. RED `comparison-startup-red-20261102-01`: **20 failed / 60.98s / exit1**. Fourteen cases prove missing startup recovery; six native cases had a local subclass Slot dispatch/entry timeout, so they do not establish native-after-start RED. That fixture was corrected to a module-level QObject slot after initial production edits; no retroactive RED/reversion claim.
- Focused GREEN `comparison-startup-green-20261102-01`: **20 passed / 7.56s / exit0**. Expanded uncertainty/delayed-terminal/identity/stop cases: `comparison-startup-green-20261102-02`, **24 passed / 7.58s / exit0**.
- ONE specified covering `comparison-startup-covering-20261102-01`: **79 passed / 149.78s / exit0**, before execution-gate strengthening. Kept native statuses, immutable bytes and exact commands in the D: report; no interrupted runs. Optional netCDF4 WARNING and five invalid synthetic TPR CRITICAL diagnostics remain in its pytest.log; no pytest warning summary or native crash.
- Concrete post-covering race found in self-review: preserving publication pointers cannot prevent native work entering publication before a start-wrapper exception. Controller-authorized minimal gate now releases science only after confirmed successful start; failure cancels before opening it. Real production-worker Event entry tests prove zero engine/rerender/report calls on failed native start and exactly one admitted operation on success, preserving original report/source bytes and failed-color committed requests. Only amended startup tests plus existing direct-worker success/cancel/no-science nodes rerun: `comparison-startup-gate-20261102-01`, **31 passed / 14.08s / exit0**. Covering was not repeated.
- Lifecycle/cross-tree fakes gained honest `isRunning`/`isFinished` observations; no production fake-thread branch or weakened trust assertions. Existing original four untracked entries and historical diagnostic evidence untouched. All generated output under D:/autogmx; no push, version, packaging, remote or real MD work.

Full report: `D:/autogmx/tmp/sdd/2026-11-02-comparison-startup-recovery/task-1-report.md`. Checkboxes above remain the task contract; this checkpoint records implementation evidence, not independent review approval.

Task review found one Important issue: ordinary denied close invalidated failed-start ownership and bypassed recovery; the native test masked this with private-state repairs. Fix round 1 preserves the failed-start owner/request when close is refused, leaving normal close/clear/destroy invalidation unchanged. Removed all three test repairs; real denied-close → native exit → explicit retry now passes for both task kinds. Only affected native cases and existing close/clear/destroy invalidation nodes ran: `comparison-startup-close-fix-20261102-01`, **16 passed / 7.66s / exit0**. Scoped independent re-review remains pending; this does not replace the original review or claim whole-suite revalidation.

Controller records BASE before dispatch, writes exact BASE..HEAD diff package to D:, dispatches independent task review (spec PASS and quality APPROVED both required), then strongest-available-model whole-phase integration review. Use skill fix-loop if findings occur, without pausing for approval already provided. Final report D:/autogmx/reports/AutoGMX-comparison-startup-recovery-20261102.md. Preserve D: ledger/workspace instead of deleting historical evidence. Reports are source verification, not native/scientific/remote acceptance; no release/version change.

### Final closure (2026-11-02)

The checkpoint and initial FAIL/NEEDS FIXES history above are preserved. Scoped fix review is now ADDRESSED / spec PASS / quality APPROVED, and the final whole-phase review of `aff9f4420e280c8765b55c7fdb911808fd66e97e..ab33351f1605f3427405759288a139bbd81b3663` is **APPROVE / spec PASS / quality APPROVED**, with no open Critical/Important. The retained nonblocking diagnostic Minor maps the five TPR records to synthetic sentinel fixture bytes; optional netCDF4 noise remains unsuppressed.

Final review: `D:/autogmx/tmp/sdd/2026-11-02-comparison-startup-recovery/phase-review.md`, SHA256 `EAD2698DC05F3DD2DA3D2AE1307A472EAB6E9FE3D159DAB8C138AA7C382A7378`. The review agent encountered a continuation-history/account error after saving this complete report; the controller read the report in full and verified its hash, range and final verdict. No duplicate review or test run was needed.

Summary: `D:/autogmx/reports/AutoGMX-comparison-startup-recovery-20261102.md`, SHA256 `F42D4C646AC1759B18DDB906560512E0232EAF017E86122800F24AB742503F98`. Verification remains three separate temporal boundaries: 79 covering cases before gate/close changes, 31 targeted cases after the gate, and 16 affected cases after the final close fix. No final full-suite, universal scientific equivalence, real-MD/remote/Linux/HPC or production acceptance claim. All implementation and review gates for this approved phase are complete; only this documentation closure follows the reviewed application code. Original untracked entries and historical D: evidence remain; no version bump, push or package.

## Plan self-review

One cohesive task implements both entries and their shared lifetime rules, so no artificial inter-task interface or duplicated implementation is required. All three observed failures and the approved started/uncertain/late-message/collision boundaries map to the new test deliverable. Existing real trust/no-science/stale-retry gates remain in the covering batch. No placeholder implementation or unrelated subsystem is requested; pseudocode records ordering while the existing concrete callbacks remain authoritative.
