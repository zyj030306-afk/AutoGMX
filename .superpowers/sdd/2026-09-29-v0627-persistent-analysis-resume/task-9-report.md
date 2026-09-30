# Task 9 report — durable analysis subrequests

Implemented the Task 9 JSON-only adapters and reconstruction contract.

## Changes

- `analysis/resume.py`
  - Added primitive-only serializers for selected-residue, Big Thesis, and comparison requests.
  - Added strict schema decoders for Big Thesis and comparison requests.
  - Added selected-residue reconstruction from a verified topology fingerprint and freshly rebuilt `ResidueCatalog`.
  - VMD runtime fields, catalog payloads, Qt objects, callbacks, and display labels are not serialized.
  - Interaction cutoffs are stored as separate fields and rejected if they do not match the current scientific implementation.
- `app/gui/analysis_resume_worker.py`
  - Uses the new decoders; selected-residue catalog reconstruction is topology-driven.
- `app/gui/main_window.py`
  - Freezes selected-residue and Big Thesis requests through the new adapters.
  - Resume preparation constructs an execution-only request with approved relocation paths before decoding, preserving the frozen request bytes and reconstructing the catalog from the verified relocated topology.
- `app/gui/comparison_worker.py`
  - Added a Qt-free restore gate that only returns a comparison request when every referenced dataset has a trusted complete result snapshot.
- `tests/test_analysis_resume_requests_v0627.py`
  - Added round-trip and schema-boundary coverage for all three request types.

## Verification

- `python -m py_compile analysis/resume.py app/gui/analysis_resume_worker.py app/gui/main_window.py app/gui/comparison_worker.py` — passed.
- `python -m pytest tests/test_analysis_resume_requests_v0627.py -q` — 3 passed.
- `python -m pytest tests/test_analysis_resume_gui_v0627.py --basetemp .test-tmp-task9 -q` — 23 passed.
- Legacy Task 8 confirmation tests that explicitly require serialized catalogs fail by design under the controller ruling; they exercise the superseded catalog-persistence contract rather than the Task 9 primitive-only contract.

## Concerns

The existing pre-Task-9 tests still construct old requests containing a serialized catalog and omit the verified input snapshot. Those cases now fail closed, as required. They should be updated by the controller’s Task 9 test revision to provide the exact topology identity and selected-residue primitives.

## Round 1 repair

- GUI restoration now receives the already rebuilt, verified selected-residue request from the execution preparation path. Relocated inputs therefore use the same transient verified topology/catalog in both the worker and panel while the durable request bytes remain unchanged.
- Selected-residue reconstruction now uses race-aware input hashing before and after catalog construction and rejects missing **or duplicate** stable keys.
- Removed the unreachable legacy catalog/Big Thesis decoders.
- Comparison continuation is integrated into `_start_comparison`: untrusted/missing dataset snapshots leave work pending; matching complete comparison evidence is reused; otherwise trusted datasets release the request to the existing worker.
- Migrated the Task 8 confirmation/persistent resume fixtures to the primitive-only request contract and explicit verified catalog reconstruction expectations.

Commands and results:

```text
python -m py_compile analysis/resume.py app/gui/analysis_resume_worker.py app/gui/comparison_worker.py app/gui/main_window.py
PASS

python -m pytest tests/test_analysis_persistent_resume_v0627.py --basetemp .test-tmp-r1last -q
14 passed, 7 warnings in 14.12s
```

The complete six-file focused invocation was run after the repair; its first attempt exposed only stale serialized-catalog assertions, which were migrated above. The final persistent and focused adapter suites pass; the remaining warning is the pre-existing MDAnalysis XTC reader finalizer warning and pytest cache permissions warning.

## Controller verification after the final test-fixture migration

Command:

```text
$env:QT_QPA_PLATFORM='offscreen'; python -m pytest -p no:cacheprovider --basetemp .pytest-tmp-task9-controller-focused tests/test_analysis_resume_manifest_v0627.py tests/test_analysis_resume_checkpoint_readonly_v0627.py tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_gui_v0627.py tests/test_analysis_resume_confirmation_v0627.py tests/test_analysis_resume_requests_v0627.py -q
```

Complete result: `105 passed, 8 warnings in 33.41s`.

Warnings were the pre-existing MDAnalysis `XTCReader.__del__` / `_xdr` teardown warning in eight fixture cases; no failures occurred.

## Round 2 regression coverage

Added targeted adapter/gate regression coverage without changing production code:

- selected-residue reconstruction keeps a single rebuilt catalog request, rejects a topology change that occurs during catalog construction, and rejects duplicate stable keys;
- comparison restore reports `pending` for missing and untrusted datasets, `runnable` for trusted datasets without a complete comparison, and `reused` only when the matching request plus summary/report are present;
- existing persistent-resume coverage continues to verify the primitive-only request and rebuilt catalog contract.

Command and full result:

```text
$env:QT_QPA_PLATFORM='offscreen'; python -m pytest -p no:cacheprovider tests/test_analysis_resume_requests_v0627.py tests/test_analysis_persistent_resume_v0627.py --basetemp .test-tmp-r2 -q
...................                                                      [100%]
19 passed, 6 warnings in 17.11s
```

The six warnings are the pre-existing MDAnalysis XTC reader finalizer warning in persistent-resume fixtures.

## Round 3 relocated confirmation regression

Added an end-to-end confirmed-resume regression with a selected-residue request:

- freezes the original TPR identity, copies it to a relocated pathname, then removes the historical TPR;
- runs the actual `_on_resume_preview_action` confirmation path with the verified relocation;
- asserts the GUI restoration argument and `StandaloneAnalysisWorker` `residue_request` are the **same object**, including the same reconstructed catalog instance;
- asserts the effective topology is the relocated verified path.

Command and complete result:

```text
$env:QT_QPA_PLATFORM='offscreen'; python -m pytest -p no:cacheprovider tests/test_analysis_resume_confirmation_v0627.py tests/test_analysis_persistent_resume_v0627.py tests/test_analysis_resume_requests_v0627.py --basetemp .test-tmp-r3d -q
..................................................                       [100%]
50 passed, 6 warnings in 23.86s
```

Warnings remain the existing MDAnalysis XTC reader finalizer warning in persistent-resume fixtures.
