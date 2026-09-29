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

## Review round 4 fixes

Changed files: `analysis/resume.py`, `app/gui/main_window.py`,
`tests/test_analysis_resume_confirmation_v0627.py`, and this report.

- `confirm_resume_state()` now requires a single-use capability attached only by
  successful, live-lease `revalidate_confirmed_resume()`. It binds the resolved
  output root, lease object, immutable request snapshot, complete state and
  inspection snapshot, verified input/checkpoint evidence, and the exact
  persisted resume state. An ordinary preview inspection, stale state, another
  lease, or a consumed proof cannot authorize the cancelled-to-running edge.
  The public transition function has no confirmation override.
- The real `ResidueFocusPanel.restore_draft()` receives the frozen frame or
  time value, selection, and interaction setting. Widget values are checked
  after restoration; missing catalog keys, unavailable catalogs, and unsupported
  report languages fail visibly. No unsupported language option is added.
- The confirmed handler prepares the complete frozen UI before changing resume
  metadata, clearing the stop marker, or publishing `running`. The Task 11
  legacy builder seam accepts the same preparation callback before adopting
  request/state files, and remains fail-closed without actual evidence.
- Replaced synthetic ordering and repeated-resume tests with two actual dialog
  confirmation → page handler → existing worker construction/start → stop-marker
  write → terminal callback cycles. A deterministic Qt worker substitutes only
  for GROMACS. Tests assert the eight-event order, two durable cancellations,
  immutable request bytes/digest, and `resume_count == 2`. Additional tests use
  real Qt controls and catalogs and verify that restoration failure leaves
  state and stop-marker bytes unchanged.

Exact verification command:

```
$env:QT_QPA_PLATFORM='offscreen'; python -m pytest -p no:cacheprovider --basetemp .pytest-tmp-task8-round4-verified tests/test_analysis_resume_manifest_v0627.py tests/test_analysis_resume_checkpoint_readonly_v0627.py tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_gui_v0627.py tests/test_analysis_resume_confirmation_v0627.py -q
```

Complete output:

```
................................................................
........ [ 85%]
............                                                             [100%]
============================== warnings summary ===============================
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[trusted]
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[tampered]
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[missing]
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[failed]
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[cancelled]
tests/test_analysis_persistent_resume_v0627.py::test_checkpoint_reuse_regenerates_downstream_via_standalone_pipeline
tests/test_analysis_resume_gui_v0627.py::test_only_real_trusted_complete_cache_classifies_completed
tests/test_analysis_resume_gui_v0627.py::test_cancel_during_real_output_hash_joins_readonly_worker[artifact]
  C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\Lib\site-packages\_pytest\unraisableexception.py:67: PytestUnraisableExceptionWarning: Exception ignored while calling deallocator <function ReaderBase.__del__ at 0x0000021AC0D3C1A0>: None

  Traceback (most recent call last):
    File "C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\Lib\site-packages\MDAnalysis\coordinates\base.py", line 1533, in __del__
      self.close()
      ~~~~~~~~~~^^
    File "C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\Lib\site-packages\MDAnalysis\coordinates\XDR.py", line 204, in close
      self._xdr.close()
      ^^^^^^^^^
  AttributeError: 'XTCReader' object has no attribute '_xdr'

    warnings.warn(pytest.PytestUnraisableExceptionWarning(msg))

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
84 passed, 8 warnings in 37.34s
```

Self-review: `git diff --check` passed. No GROMACS command, sampling rule,
scientific identity, implementation generation, or worker algorithm changed.
The request file remains byte-for-byte immutable across both resumed cycles.
The eight warnings arise from the pre-existing MDAnalysis `XTCReader` destructor
in the focused suite. No real GROMACS run or Windows crash-restart validation
was performed. Legacy adoption remains unavailable until Task 11 supplies a
complete evidence builder.

## Review round 5 fixes

Round 5 addressed the two remaining load-bearing issues without changing the
scientific request, worker algorithm, GROMACS commands, sampling, result
definitions, or `ANALYSIS_IMPLEMENTATION_GENERATION`.

### Frozen selected-residue identity

- The confirmed GUI path now decodes the complete immutable `ResidueCatalog`
  from `residue_request.catalog`, including every entry's key, chain, residue
  identity, atom indices, names/masses, dihedrals, topology atom count, chain
  source, warning, and topology fingerprint.
- It replaces the live `ResidueFocusPanel` catalog through its real
  `set_catalog()` and `restore_draft()` APIs before restoring the selection.
  Selection keys are checked against that frozen catalog, not merely against a
  current page catalog with overlapping `residue:N` keys. The restored panel
  snapshot, catalog equality, selected entries, reference, and fingerprint are
  compared exactly before confirmation can proceed.
- Missing catalog data, duplicate/non-string selection keys, malformed catalog
  data, unsupported reference modes, `first` references with a non-null value,
  non-finite/negative values, boolean frame values, non-integral frame values,
  and non-numeric time values now fail closed with an actionable error. No
  malformed value is silently normalized or discarded.

### Worker/thread setup boundary

- Added a shared `confirmed_resume_relocations()` projection so the exact
  lease-verified relocation set is used both for persistence and worker
  construction; stale mappings are still pruned when originals return.
- Added `_prepare_frozen_single_analysis()` and `_launch_prepared_single_analysis()`.
  Decode, relocation, worker construction, signal wiring, thread creation, and
  worker/thread affinity setup all complete before the confirmed handler clears
  the stop marker or publishes `running`.
- If persistence or any preparation step fails, request/state/stop-marker bytes
  remain untouched and the lease is released. If `QThread.start()` fails or
  returns without a running/finished thread after the durable boundary, the
  handler recreates a safe stop request and transitions `running` back to
  `cancelled` while retaining a resumable history; an already-started thread is
  allowed to finish under the existing terminal callbacks.
- Legacy adoption uses the same preparation callback and remains fail-closed
  unless Task 11 supplies a complete evidence builder.

### Added regression coverage

The confirmation test module now includes real Qt widget tests for overlapping
catalog keys, exact frozen catalog restoration, malformed `first`/`frame`/
`time_ns` reference values, and fault injection for decode, worker construction,
thread construction, and thread-start failures. The existing production handler
test still executes two disk-backed stop/resume cycles and asserts the exact
eight-event ordering, immutable request bytes/digest, and `resume_count == 2`.

Exact verification command:

```
$env:QT_QPA_PLATFORM='offscreen'; python -m pytest -p no:cacheprovider --basetemp .pytest-tmp-task8-round5-focused1 tests/test_analysis_resume_manifest_v0627.py tests/test_analysis_resume_checkpoint_readonly_v0627.py tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_gui_v0627.py tests/test_analysis_resume_confirmation_v0627.py -q
```

Complete output:

```
.................................
............................... [ 70%]
..............................                                           [100%]
============================== warnings summary ===============================
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[trusted]
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[tampered]
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[missing]
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[failed]
tests/test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release[cancelled]
tests/test_analysis_persistent_resume_v0627.py::test_checkpoint_reuse_regenerates_downstream_via_standalone_pipeline
tests/test_analysis_resume_gui_v0627.py::test_only_real_trusted_complete_cache_classifies_completed
tests/test_analysis_resume_gui_v0627.py::test_cancel_during_real_output_hash_joins_readonly_worker[artifact]
  C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\Lib\site-packages\_pytest\unraisableexception.py:67: PytestUnraisableExceptionWarning: Exception ignored while calling deallocator <function ReaderBase.__del__ at 0x000001B130AC2610>: None

  Traceback (most recent call last):
    File "C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\Lib\site-packages\MDAnalysis\coordinates\base.py", line 1533, in __del__
      self.close()
      ~~~~~~~~~~^^
    File "C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\Lib\site-packages\MDAnalysis\coordinates\XDR.py", line 204, in close
      self._xdr.close()
      ^^^^^^^^^
  AttributeError: 'XTCReader' object has no attribute '_xdr'

    warnings.warn(pytest.PytestUnraisableExceptionWarning(msg))

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
102 passed, 8 warnings in 51.93s
```

Additional syntax verification:

```
python -m py_compile analysis/resume.py app/gui/main_window.py app/gui/analysis_resume_worker.py tests/test_analysis_resume_confirmation_v0627.py
```

`git diff --check` passed. The eight warnings are the same pre-existing
MDAnalysis `XTCReader` destructor warnings; no focused-suite failures occurred.
No real GROMACS execution or Windows crash/restart validation was performed.

The fault-injection parametrization exercised decode failure, worker
construction failure, `QThread` construction failure, `QThread.start()` raising,
and a no-op thread start. All five cases passed: the pre-boundary cases kept
state and stop-marker bytes unchanged; post-boundary start cases recreated the
stop marker and ended in `cancelled`, never stranded at `running`. The one
legitimate residual window is a thread that successfully starts and then fails
asynchronously: it is intentionally owned by the existing worker terminal
callbacks, which issue the stop-aware cancellation/failure transition and
release the lease after `thread.finished`; the handler does not dispose a live
thread synchronously.
