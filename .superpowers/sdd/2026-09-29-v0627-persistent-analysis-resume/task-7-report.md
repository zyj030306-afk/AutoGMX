# Task 7 report — read-only analysis resume preview

## Delivered

- Added `AnalysisResumeDialog`, a directory-only QFileDialog entry point with a short-lived `QThread`/`AnalysisResumeIOWorker(operation="inspect")` boundary.
- Added localized fail-closed states, request provenance, digest, exact input identity results, independent checkpoint evidence, reconstructed pending-plan counts, transient input relocation proposals, cancellation, and byte-preserving dismissal.
- Added the Analysis page `续分析…` action. Preview actions emit proposals only; Task 8 still owns confirmation, lease acquisition, under-lock revalidation, state transitions, control locking, and scientific launch.
- Added immutable copy-as-new support requiring a distinct empty directory and recomputing the request digest.
- Extended `inspect_resume` with read-only input/race/manifest/cache/artifact validation and added metadata-only `read_resume_state` for existing terminal bookkeeping.
- Added a `read_only` cache-validation mode so preview cannot enter the existing cache relocation write branch.

## Tests

Command:

```text
$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_gui_v0627.py tests/test_analysis_resume_manifest_v0627.py tests/test_analysis_resume_checkpoint_readonly_v0627.py tests/test_gui_wheel_safe_inputs_v0627.py tests/test_gui_wheel_safe_constructor_policy_v0627.py tests/test_analysis_trust_standalone_v0614.py -q -p no:cacheprovider --basetemp=.task7-test-tmp-06
```

Output: `135 passed, 2 xfailed, 58 warnings in 66.42s (0:01:06)`.

The two xfails are the existing documented Qt 6.11 offscreen wheel-propagation limitations. The warnings are existing MDAnalysis `XTCReader.__del__` cleanup warnings in synthetic trust fixtures.

Additional checks:

```text
git diff --check                         # passed
python -m compileall -q ...              # passed
```

## Self-review

- Inspection does not acquire `AnalysisOutputLease`, write request/state, clear stop markers, mutate command checkpoints, or treat stale owner metadata as a live process.
- Input relocation is transient and accepted only after exact byte size and SHA-256 matching; changed originals, races, same-name-only candidates, corrupt manifests, unknown schemas, and untrusted artifacts disable confirmation.
- Saved progress percentages are never rendered as verified work. Verified operation IDs remain empty unless exact operation evidence is available; independently verified command-checkpoint evidence is shown separately.
- Completed is authoritative only when the complete standalone cache and artifact trust publication validate. Output-file presence and saved `completed` state alone cannot classify completion.
- Existing Begin/stop/scientific controls remain unchanged by preview; preview actions cannot start the scientific worker.

## Concerns and manual-validation limits

- Batch outputs and legacy directories without a complete per-item frozen request/input snapshot fail closed as insufficient information; no historical parameters are inferred.
- Selected-residue and Big Thesis auxiliary workflows are not promoted to COMPLETED by the standalone cache validator; they remain resumable/untrusted unless their dedicated evidence is added in a later task.
- The current standalone planner reconstructs operation labels, not every exact historical argv. Therefore preview conservatively reports zero verified operations and lists the reconstructed plan as pending; Task 8 must perform exact under-lock revalidation before launch.
- GUI visual inspection was not performed in a real desktop session; automated Qt tests use the offscreen platform. Manual validation should click `续分析…`, select a directory (never JSON), try missing/changed/relinked inputs, dismiss during hashing, and verify all directory bytes/entries remain unchanged.

