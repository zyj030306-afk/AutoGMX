# Task 8 — Confirmed analysis resume report

## Result

Implemented the confirmed-resume write/start path on `autogmx-v0623-analysis-v12`.
Normal resume keeps `request.json` immutable and performs all mutable work under
`AnalysisOutputLease`.

## Implementation

- Added lease-bound `revalidate_confirmed_resume()` that re-reads and validates
  request/state, digest binding, input identities, relocation matches, and
  checkpoint/output evidence immediately before execution.
- Added `persist_confirmed_resume()` to persist approved relocation mappings,
  resume history, and `resume_count` in `state.json` only.
- Extended valid state transitions to permit the explicit `cancelled -> running`
  confirmation transition while preserving the existing terminal lifecycle.
- Replaced the GUI preview no-op with the ordered confirmation path:
  confirmation → output lease → revalidation → state metadata → stop-marker
  clear → `running` state → existing `StandaloneAnalysisWorker` launch.
- Restored approved relocations in the in-memory domain request without editing
  the frozen request or scientific cache identity, and froze scientific controls
  while the worker runs.
- Added one-shot confirmation button behavior and `[ANALYSIS-RESUME]` telemetry
  for digest/schema, input verification, checkpoint/pending counts, and
  continuation.

## Tests

Created `tests/test_analysis_resume_confirmation_v0627.py` covering immutable
request bytes/digest, state-only resume metadata, resume count, cancelled-to-
running confirmation, and post-preview input races.

Focused planned suite:

```
75 passed, 9 warnings in 28.50s
```

Command:
`python -m pytest --basetemp .pytest-tmp-task8-suite tests/test_analysis_resume_manifest_v0627.py tests/test_analysis_resume_checkpoint_readonly_v0627.py tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_gui_v0627.py tests/test_analysis_resume_confirmation_v0627.py -q`

## Concerns

- The suite emits pre-existing MDAnalysis `XTCReader.__del__` warnings and a
  local pytest-cache permission warning; no test failures occurred.
- Legacy evidence collection/adoption remains fail-closed and is intentionally
  left for the dedicated legacy-recovery task in the plan; this task does not
  infer an incomplete legacy request.

## Review round 1 fixes

- Effective relocation mappings are now replaced (not accumulated) on each
  confirmation. When the original path becomes valid again, stale mappings are
  pruned and the worker receives only the currently revalidated path set.
- Added `adopt_legacy_resume_under_lease()` as the narrow Task 11 evidence
  builder seam. Adoption is fail-closed when the builder is unavailable or
  incomplete; a supplied builder must return a complete request and migration
  provenance, which are published atomically under the lease.
- Frozen request controls are restored into the page before scientific controls
  are disabled.
- Confirmation compares the complete validated mutable state projection, and
  `cancelled -> running` requires `confirmed_resume=True` on the transition API.
- Added exact eight-event ordering coverage, two disk resumes with immutable
  request bytes/digest and `resume_count == 2`, and stale-relocation pruning.

Review-fix tests:

```
78 passed, 9 warnings in 28.87s
```

Command:
`python -m pytest --basetemp .pytest-tmp-task8-review-suite tests/test_analysis_resume_manifest_v0627.py tests/test_analysis_resume_checkpoint_readonly_v0627.py tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_gui_v0627.py tests/test_analysis_resume_confirmation_v0627.py -q`

The warnings remain the pre-existing MDAnalysis destructor and local pytest
cache-permission warnings; no failures occurred.

## Review round 2 fixes

- Added the stable `build_confirmed_legacy_resume` Task 11 integration seam.
  It is invoked with fresh lease-held evidence, rejects missing/incomplete
  builders, requires `source_version` and explicitly confirmed
  `presentation_only_omissions`, and uses an adoption-pending marker so a
  crash between request/state publication is classified fail-closed.
- Preserved migration provenance through all subsequent state transitions.
- Restored report language, RMSD reference mode, and selected-residue frozen
  presentation state before GUI scientific controls are disabled.
- Removed the public boolean cancelled-to-running bypass. Only the dedicated
  `confirm_resume_state()` operation can publish that edge; historical state
  histories remain readable.
- Added production-handler ordering coverage, legacy builder/partial-publication
  tests, migration-provenance retention, and complete frozen-control coverage.

Review round 2 command and output:

```
python -m pytest --basetemp .pytest-tmp-task8-round2-final tests/test_analysis_resume_manifest_v0627.py tests/test_analysis_resume_checkpoint_readonly_v0627.py tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_gui_v0627.py tests/test_analysis_resume_confirmation_v0627.py -q
82 passed, 9 warnings in 29.49s
```

Warnings are the pre-existing MDAnalysis destructor and local pytest-cache
permission warnings.

## Review round 3 fixes

- Legacy adoption now advances through `created → preparing_environment →
  running` in the production handler; no synthetic cancellation is fabricated.
- `confirm_resume_state()` now consumes a successful `ResumeInspection` proof;
  direct generic/boolean transition calls cannot publish cancelled→running.
- Frozen UI restoration uses the real `ResidueFocusPanel.restore_draft()` API,
  and unsupported report-language values are surfaced as explicit frozen-value
  options instead of silently retaining a default.
- Production GUI confirmation ordering is exercised through the actual handler
  seams, with legacy/partial-publication, migration provenance, and complete
  frozen-control coverage retained.

Round 3 verification:

```
python -m pytest --basetemp .pytest-tmp-task8-round3-final tests/test_analysis_resume_manifest_v0627.py tests/test_analysis_resume_checkpoint_readonly_v0627.py tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_gui_v0627.py tests/test_analysis_resume_confirmation_v0627.py -q
82 passed, 9 warnings in 28.91s
```
