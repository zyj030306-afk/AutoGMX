# Task 6 implementation report

## Implemented

- Added `app/gui/analysis_resume_worker.py` with the two requested Qt I/O
  operations. `freeze` hashes selected input paths, converts typed identities
  into JSON mappings, binds the still-held output lease, and atomically writes
  `request.json` plus the initial state. `inspect` delegates to the existing
  read-only inspection API and never acquires ownership or launches commands.
- Added `build_single_analysis_request(page)` in `app/gui/main_window.py`.
  It snapshots the validated controls and domain requests into JSON-safe data,
  while preserving the existing wheel-safe widget instances.
- The single-analysis path now acquires an unbound lease before hashing,
  freezes the request before environment preparation, decodes the persisted
  request for the scientific worker, and holds the lease until terminal state
  persistence. Completion is gated by the existing trusted publication bundle
  when one is present.
- Added request round-trip, freeze ordering, and read-only inspection tests in
  `tests/test_analysis_persistent_resume_v0627.py`.

## Commands and output

`python -m compileall -q app\\gui\\analysis_resume_worker.py app\\gui\\main_window.py`

Passed.

`python -m pytest tests\\test_analysis_persistent_resume_v0627.py -q --basetemp=.task6-basetemp`

`3 passed, 1 warning in 2.92s`

`python -m pytest tests\\test_analysis_resume_manifest_v0627.py tests\\test_analysis_resume_checkpoint_readonly_v0627.py -q --basetemp=.task6-basetemp2`

`35 passed, 1 warning in 3.64s`

`python -m pytest tests\\test_standalone_analysis_v055.py tests\\test_analysis_trust_standalone_v0614.py tests\\test_analysis_v8_resume.py -q --basetemp=.task6-basetemp3`

`73 passed, 55 warnings in 82.21s`

The original brief command was also attempted verbatim; it produced 7 passes
followed by 101 setup errors because pytest could not enumerate the Windows
temporary directory. This is an environment permission failure before test
bodies execute, not a regression in the implementation.

The brief's exact command without an explicit workspace basetemp could not
create `AppData\\Local\\Temp\\pytest-of-name is zyj` because this Windows
environment denied directory enumeration; the same tests pass with the local
basetemp commands above.

## Self-review

- No scientific command is present in the new I/O worker.
- Scientific cache identity and `ANALYSIS_IMPLEMENTATION_GENERATION` are
  unchanged; continuation metadata remains outside the request's scientific
  values.
- The lease is bound before the immutable request is published and is closed
  after the terminal state transition.
- Existing standalone, trust, checkpoint, and resume tests pass.

## Fix round 1

- Restored JSON-array topology fingerprints to validated `(path, size, sha256)`
  tuples for selected-residue requests, preserving the existing workflow
  compatibility comparison.
- Completion now fails closed when a scientific request has no authoritative
  artifact manifest or when its trust publication does not validate.
- Cancellation clears pending environment-repair callbacks before ownership is
  released, and the stop handler routes to the scientific worker once the
  freeze handoff has started.
- Added a selected-residue serialize/decode regression covering tuple identity
  and `None` VMD fingerprint handling.

Fix-round command:

`python -m pytest tests\\test_analysis_persistent_resume_v0627.py -q --basetemp=.task6-r1 -p no:cacheprovider`

`4 passed in 2.28s`

Review-round focused suite:

`python -m pytest tests\\test_analysis_persistent_resume_v0627.py tests\\test_analysis_resume_manifest_v0627.py tests\\test_analysis_resume_checkpoint_readonly_v0627.py tests\\test_selected_residue_analysis_gui_v0601.py::test_main_run_splits_gui_only_flag_from_standard_worker_selection -q --basetemp=.task6-r1-suite -p no:cacheprovider`

`40 passed in 5.70s`

## Fix round 2

- Added a monotonic environment-continuation generation token. Every queued
  environment callback checks the token and cancellation state before starting
  another repair, run, or frozen scientific handoff.
- Cancellation invalidates the token before releasing the lease, and a
  cancellation cannot be overwritten by a later failed terminal transition.
- The scientific worker phase takes precedence over stale I/O-thread handles
  in the stop path.

Round-2 commands:

`python -m pytest tests\\test_analysis_persistent_resume_v0627.py tests\\test_analysis_resume_manifest_v0627.py tests\\test_analysis_resume_checkpoint_readonly_v0627.py -q --basetemp=.task6-r2 -p no:cacheprovider`

`39 passed in 3.64s`

`python -m pytest tests\\test_selected_residue_analysis_gui_v0601.py::test_main_run_splits_gui_only_flag_from_standard_worker_selection -q --basetemp=.task6-r2-gui -p no:cacheprovider`

`1 passed in 1.16s`

## Fix round 3

Added deterministic behavioral coverage for disk-only reconstruction of both
selected-residue and Big Thesis requests, freeze-before-environment ordering,
terminal lease release/state persistence, and numerical checkpoint reuse with
explicit downstream artifact regeneration.

`python -m pytest tests\\test_analysis_persistent_resume_v0627.py -q --basetemp=.task6-r3b -p no:cacheprovider`

`7 passed in 1.52s`

## Concerns

- The full Qt interaction path was not exercised in a visible desktop session.
- The existing PySide/MDAnalysis test environment emits unrelated deallocator
  and pytest-cache permission warnings.
