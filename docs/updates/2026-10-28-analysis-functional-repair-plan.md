# Analysis Functional Repair Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development to implement this plan task-by-task, with independent task review and one final integration review.

**Goal:** Make copied analyses reopenable, expose verified published results honestly, and rerun frozen parameters immediately in a user-selected new directory.

**Architecture:** Extend the existing durable request/lease and confirmed launch boundaries. Keep publication availability separate from complete-cache proof; reuse the existing GUI worker and cleanup lifecycle.

**Tech Stack:** Python, PySide6, pytest, existing AutoGMX scientific publication and resume APIs.

**Spec:** `docs/updates/2026-10-28-analysis-functional-repair-design.md`.

## Global Constraints

- Preserve old output bytes and frozen scientific parameters; do not derive rerun parameters from current GUI controls.
- All generated local artifacts, logs, cache, test temp, scripts and reports go under `D:\autogmx`; maintained source, test source and tracked docs stay in the repository.
- Use `D:\autogmx\scripts\Run-AutoGMXTests.ps1` with a fresh unique RunName for each changed-code test run; the wrapper exits its shell.
- Do not weaken scientific trust, input SHA256, publication transaction, lease or confirmation capability checks. Do not claim auxiliary completeness from standard publication alone.
- Preserve original untracked files; stage only explicit task files. No push, release archive, version bump, remote MD run or security/permission change in this plan.
- Use apply_patch for edits. Implementers and reviewers must not spawn subagents. Sequential implementers only.
- Preserve failing evidence; report fixture failures, warnings and scope limits accurately. Do not repeat unchanged failures to obtain green results.

### Task 1: Durable copy and confirmed initial start

**Files:** Modify `analysis/resume.py`; create `tests/test_analysis_resume_functional_copy.py`.

**Interfaces:** Keep `copy_resume_request_as_new(inspection, output_dir)` compatible; extend with keyword-only `proposed_relocations=None`. Return a validated frozen request only after matching initial state exists. `confirm_resume_state` retains its current signature and single-use proof contract.

- [x] Add regression tests using existing `frozen`, `snapshot` helpers: copy then inspect yields RESUMABLE_EXACT, state is created and bound to new digest, source inventory unchanged; relocated identical inputs are copied with verified locations usable in later inspect; mismatched input, changed source snapshot, same/nested/nonempty target and live target lock reject; injected state-write failure cannot return success.
- [x] Run focused RED tests using wrapper and retain output on D:.
- [x] Revalidate source snapshot read-only with proposed relocations, preserve scientific values and consistently rebind approved input paths and output-owned auxiliary paths. Under target lease initialize request/state, bind lease as existing initialization code does, check target race collisions without deleting unrelated data. Partial writes fail closed.
- [x] For fresh created state, validate the persisted confirmation capability first, then follow the existing legal transitions:

```python
# Inside confirm_resume_state, under the same lease lock, after capability checks:
if read_resume_state(root)["state"] == "created":
    _transition_resume_state(root, "preparing_environment",
        request_digest=request_digest, lease=lease, confirmation=capability)
# Existing guarded transition to running follows; consume proof only on success.
```

- [x] Cover valid created confirmation, direct created->running rejection, unpersisted/stale/other-lease/reused proof rejection. Run focused copy plus existing confirmation/persistent-resume tests; self-review and commit explicit task files.

### Task 2: Verified publication availability without false completion

**Files:** Modify `analysis/resume.py`, `app/gui/analysis_resume_dialog.py`; create `tests/test_analysis_resume_published_results.py`.

**Interfaces:** Add `ResumeStatus.PUBLISHED_RESULTS_AVAILABLE = "published_results_available"`. Existing COMPLETED keeps exact complete-cache criteria. Copy helper accepts the new status only after read-only revalidation. GUI offers open/rerun/copy and no resume for the new status. Existing dialog copy action forwards its `proposed_relocations` to Task 1 helper and has a relocated-input regression case.

- [x] Add a test using `trusted_frozen` and real `publish_combined_analysis`: transition saved state legally, publish supplemental combined summary, verify trusted loader success and unchanged frozen results, then assert PUBLISHED_RESULTS_AVAILABLE rather than COMPLETED or UNTRUSTED. Include Chinese label, actions and read-only byte inventory.
- [x] RED via wrapper. Preserve synthetic-input backend limitations.
- [x] Refactor complete/cache inspection to retain verified committed-publication evidence without hashing it twice. Narrow fallback to missing complete cache and genuinely verified committed publication; retain existing request/input checks. Verify available source/scientific binding metadata for the publication against the frozen request; availability is explicitly not full-request completion. Invalid present cache, pending/corrupt publication, modified result artifact, no trust publication and forged completed state must remain refused. Auxiliary requests never become COMPLETED solely from standard cache.

```python
if completed:
    return ResumeInspection(ResumeStatus.COMPLETED, ...)
if published_results_available:
    return ResumeInspection(ResumeStatus.PUBLISHED_RESULTS_AVAILABLE, ...)
```

- [x] Test all refusal branches above, genuinely complete cache unchanged, missing cache without publication rejected, source untouched, new-status copy usable. Run new cases plus existing GUI and combined publication tests; self-review and commit explicit task files.

### Task 3: Connect immediate frozen rerun to existing execution lifecycle

**Files:** Modify `app/gui/main_window.py`, `app/gui/analysis_resume_dialog.py` only if needed; create `tests/test_analysis_rerun_functional.py`; update maintained docs under `docs/updates` after results exist.

**Interfaces:** Handle action `rerun` in `AnalysisPage._confirm_resume_preview_action`; call Task 1 copy helper with relocation proposals. Inspect the new target and reuse the existing confirmed resume preparation/start path, preserving decoded request options. Do not call `_run()` to collect current controls.

- [x] Add real dialog-signal/page-handler tests with `make_analysis_page`, trusted fixture, controlled picker, and controlled launch boundary. Assert source snapshot unchanged and requested scientific options equal decoded source even when UI differs. Target is new directory, target state reaches running using real lease/proof, one launch, selected-residue/Big Thesis outputs rebound and verified relocated inputs supported.
- [x] RED via wrapper. Test cancel/no changes, source/nonempty target, changed source/input after preview, active work, duplicate click, prepare/start failure cleanup. Use real filesystem and durable APIs; mocks limited to picker, scientific backend and launch seam.
- [x] Add narrow rerun handler, route successful copy into existing preparation lifecycle, maintain existing lock/log/thread ownership and safety controls. Cancel leaves current controls/state untouched. Errors are user-visible and release target ownership when no thread started. Disable repeated action during a start attempt; restore retry on cancel/failure. Active batch/comparison/residue/VMD work also blocks rerun. Dismiss the preview on a successfully launched rerun so progress is visible; retain it on cancel/failure.
- [x] Run focused new tests plus existing resume confirmation, GUI, combined publication and persistent request tests once for amended code. No broad unrelated suite. Record limitations and known historical failures, update docs index with dated entry; self-review and commit explicit task files.

Task 3 evidence (2026-10-28): expected RED 1 failed; focused GREEN 10 passed; expanded fixture run 13 passed / 1 import error, corrected auxiliary run 1 passed / 13 deselected. Final covering batch 100 passed / 119.05 s / exit 0, no failures/errors/skips or pytest warnings summary. Includes all three new repair files, existing resume confirmation/GUI files, `test_disk_only_reconstruction_preserves_every_effective_field` and `test_combined_summary_keeps_publication_and_numbers`. Full retained evidence and scope limits: `D:/autogmx/tmp/sdd/2026-10-28-analysis-functional-repair/task-3-report.md`. No separate reviewer/subagents, per controller's explicit instruction; integration closure below remains controller-owned.

## Integration closure

After all scoped reviews, conduct one read-only broad review of the combined range. Run a covering batch only to resolve a concrete remaining integration gap. Write final generated report to D:, preserve pre-repair evidence, and report what was verified and what still requires real scientific/remote testing.

### 2026-10-28 acceptance record

All three task reviews and the final whole-repair integration review are specification PASS / quality APPROVED, with no open actionable findings. Reviewed functional code range: `93b5997..1247be9`. Final covering evidence: 100 passed /0 failures/errors/skips /119.047s JUnit /exit 0; raw synthetic TPR and netCDF logs remain documented. Final report: `D:/autogmx/reports/AutoGMX-functional-repair-20261028.md`; independent final review: `D:/autogmx/tmp/sdd/2026-10-28-analysis-functional-repair/final-integration-review.md`. Historical failures and real scientific/remote/native/large-input latency limitations remain separate. Subsequent closure edits affect documentation only.
