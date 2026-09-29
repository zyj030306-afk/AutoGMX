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
