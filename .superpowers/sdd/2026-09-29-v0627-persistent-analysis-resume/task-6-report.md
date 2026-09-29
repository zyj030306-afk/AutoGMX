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

## Fix round 4

Replaced the three shallow round-3 tests with behavioral tests at the actual
production boundaries. Retained all four earlier request/inspection/tuple
regressions. No production code changed.

### Coverage and seams

- Disk-only reconstruction: both end-enabled choices freeze a rich request,
  release the lease, and delete the original page, snapshot, worker, and lease
  references before reading request.json. Recursive type-and-value assertions
  cover every AnalysisInputs, SelectedResidueWorkflowRequest (including catalog,
  dihedrals, nullable atom masses, both fingerprint tuples, active VMD fields,
  reference, multimer settings, metrics and interactions), and BigThesisPlotRequest
  field. Every decoded worker argument is asserted, and the complete effective
  request dictionary checks persisted presentation choices as well. Mode/unit
  choices retain the domain's string-literal representation; paths remain Path
  objects and fingerprint/catalog containers remain tuples.
- A newly constructed real AnalysisPage, with contradictory controls and no
  input objects, calls its actual _start_frozen_single_analysis method. Its
  scientific-worker constructor arguments must equal the freshly decoded disk
  values. A minimal QObject worker stops without scientific commands. This
  exercises the real disk-read and worker-construction boundary, not widget
  restoration functionality assigned to later tasks.
- Freeze ordering: actual AnalysisPage._run, real QThreads, and the actual
  AnalysisResumeIOWorker execute for both already-ready and repair-required
  environments. At the environment-start callback, request.json and state.json
  must already exist with matching digests and preparing_environment state.
  A controlled environment process/record feeds the real environment completion
  handler and queued continuation. At the scientific worker's run callback,
  the same on-disk evidence must exist in running state with the lease retained.
  No legacy fake-QThread fallback is used and no GROMACS is invoked.
- Terminal lifecycle: actual _on_done, _on_failed, _on_analysis_cancelled and
  _analysis_finished handlers are exercised for trusted completion, tampered
  trust mirror, missing manifest, scientific failure, and cancellation with a
  late failure signal. Trusted bundles come from the standalone coordinator;
  the trust-loader spy delegates to the real validator and asserts state is
  still running at validation time. Terminal state must be readable while
  owner.json is still running. The lease-close spy verifies durable terminal
  state before delegating to the real close, after which owner.json must be
  released. A trusted summary alone cannot complete the missing/tampered cases.
- Partial postprocessing recovery (the requested equivalent standalone test):
  the real standalone coordinator runs twice with a CommandRunner subclass
  replacing only executable argv with a real Python subprocess producing
  numerical XVG/trajectory fixture outputs. The normal checkpoint, command-log,
  fingerprint, scientific pipeline and CSV export paths remain active. Existing
  standalone trust-test render/report fixtures are injected. After deleting
  only one PNG, one CSV and the HTML report, the second coordinator run actually
  regenerates all three, bypasses the incomplete whole-run cache, and launches
  zero external commands. Every numerical output's command log has exactly one
  launch and one verified checkpoint reuse. The test does not write regenerated
  files; render/report fixtures are invoked by production postprocessing.

### Exact commands and outputs

From the active checkout:

`python -m pytest tests/test_analysis_persistent_resume_v0627.py -q --basetemp=.task6-r4b -p no:cacheprovider`

`14 passed, 6 warnings in 9.16s`

`python -m pytest tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_manifest_v0627.py tests/test_analysis_resume_checkpoint_readonly_v0627.py tests/test_standalone_analysis_v055.py tests/test_analysis_trust_standalone_v0614.py tests/test_analysis_v8_resume.py -q --basetemp=.task6-r4-suite -p no:cacheprovider`

`122 passed, 60 warnings in 59.36s`

Final targeted rerun after adding the pre-release owner.json assertion:

`python -m pytest tests/test_analysis_persistent_resume_v0627.py -q --basetemp=.task6-r4-final -p no:cacheprovider`

`14 passed, 6 warnings in 9.45s`

`python -m py_compile tests/test_analysis_persistent_resume_v0627.py`

Exit 0; no output.

`git diff --check`

Exit 0; no whitespace errors (Git prints its existing LF-to-CRLF notice).

All pytest warnings were the existing MDAnalysis XTCReader deallocator
AttributeError (`_xdr` absent while closing sentinel trajectory bytes). Local
basetemp and disabled cacheprovider avoided the Windows temp permission issue.

### Self-review and concerns

- No production seams/refactoring were needed. The immutable-request protocol,
  serialized lease-owned state, scientific worker, algorithms, commands,
  sampling definitions, wheel-safe controls and generation remain untouched.
- Initially considered exposing presentation fields in decode_frozen_request;
  rejected that unnecessary change because these are persisted choices, not
  arguments to the existing scientific worker. Their complete disk values and
  all actual decoded worker arguments are covered separately.
- Pre-commit fix skill assumes Yarn scripts; this Python repository has no
  package.json. Used the repository's pytest suite, py_compile and whitespace
  checks instead of running nonexistent Yarn tasks.
- Headless Qt is exercised, not a visible desktop. Environment preparation and
  expensive PNG/report renderers are controlled seams; the production handoff,
  state, trust, command-checkpoint and postprocessing coordinator are real.
- No unresolved Task-6 behavioral-test concern found in self-review.
