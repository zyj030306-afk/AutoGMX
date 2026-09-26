# AutoGMX 0.5.95 Python test report

Date: 2026-08-20

## Environment

- Python 3.12.13
- PySide6 6.11.1
- pytest 9.1.1
- Platform: Windows (`win32`)

## Failure reproduction

- The user-provided native stack was `VmdSessionWorker.run → started.emit → lambda → _on_vmd_progress → QProgressBar.setValue` with Windows result `0xC0000005` (`3221225477`).
- The new thread-boundary regression before implementation produced 2 failed and 1 passed in 0.78 seconds, detecting both the worker `started` signal/emit and its direct GUI lambda.
- After the minimal production fix, the VMD/thread focused set produced 40 passed in 4.47 seconds.

## Verification before this report existed

- Full shipped-source compilation passed with no syntax error.
- Version/release tests before metadata changes produced 2 failed in 0.61 seconds; after synchronizing 0.5.95 identifiers and source records, the release/installer/packaging set produced 18 passed in 5.45 seconds.
- The pre-report VMD/release focused set produced 42 passed and 1 expected failure in 5.17 seconds; the only failure was the deliberate assertion that this report did not yet exist.
- A Qt-order regression exposed an existing layout-test isolation race: delayed automatic VMD scanning outlived a disposable `AnalysisPage`. Disabling that unrelated timer only inside the two layout tests made the reproducing mixed Qt set pass with 46 passed in 24.35 seconds; production VMD scanning was not changed.
- The complete pre-report suite finished with 980 passed, 12 passed subtests and 1 expected release-record failure in 118.09 seconds. The only failure was the deliberate missing-report assertion.

## Thread-safety result

- `VmdSessionWorker` no longer declares or emits the one-purpose startup signal.
- The unbound `worker.started.connect(lambda: ...)` path is absent.
- `AnalysisPage` initializes the 1% VMD startup status on the GUI thread before `QThread.start()`.
- Runtime progress remains connected through the QObject slot, and finished/failed/cancelled, strong-reference, logging, cache and button-recovery paths remain intact.

## Final report-present verification

- The final VMD/thread/release focused set produced 43 passed in 2.88 seconds.
- The final complete pytest suite produced 981 passed plus 12 passed subtests in 118.47 seconds, with zero failures.

## Scope

VMD Tcl, discovery and validation, GROMACS commands, PBC handling, trajectories, frame counts, ligand display, analysis concurrency, MD, `.cpt`, command checkpoints and recovery behavior were not modified. No real installed-VMD smoke test was run in this test environment; that remains a user-machine verification and is not represented as completed here.
