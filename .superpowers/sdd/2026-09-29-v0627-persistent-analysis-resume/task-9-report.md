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
