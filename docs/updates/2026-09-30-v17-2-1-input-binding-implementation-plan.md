# V17.2.1 Input Binding and Publication Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. This session uses inline execution; executing-plans is not installed, so its fallback is the explicit red/green/checkpoint sequence below. No subagent delegation is requested.

**Goal:** Freeze the selected scientific sources, reject foreign generated trajectories and changed inputs, and publish external-input results without weakening artifact containment or repeating source SHA scans.

**Architecture:** Preserve the existing dataset-ID GUI, AnalysisInputs, worker, checkpoint and comparison architecture. A small Qt-free execution boundary holds run-local source stat evidence and generated-parent lineage; an adapter guards existing command runners. Existing StrongFileIdentityRegistry supplies exact hashes for analysis-only checkpoint identity and provenance schema 3 extends the existing source-role records while readers retain schemas 1/2.

**Tech Stack:** Python 3.14.5, PySide6, pathlib/dataclasses/contextvars, pytest, existing GROMACS coordinator and StrongFileIdentityRegistry.

## Global Constraints

- `normalize_relative_path remains strict`; `ArtifactManifestWriter remains strict`.
- `build_run_id remains path-independent`; location metadata never enters scientific identity.
- No new scheduler, selection model, request framework or persistent resume redesign.
- No source XTC copy, no symlink disguise, no drive-root publication root.
- No changes to numerical algorithms, PBC, sampling, stride or max_analysis_frames.
- Preserve `selected frames = 10001`, `heavy stride = 3`, `heavy frames = 3334`.
- Stable source strong SHA: calculate once and reuse the existing registry.
- `INPUT_CHANGED_DURING_RUN`, `SELECTED_SOURCE_INPUT_MISSING`, `DATASET_BINDING_MISMATCH`, `TRAJECTORY_LINEAGE_MISMATCH` fail closed.
- External EDR/NDX/GRO/TPR/trajectory admission and generated-artifact containment are separate policies.
- No schema-1/2 automatic rewrite; schema version is not scientific implementation generation.
- Source and regression reports belong in `docs/updates`.
- Full pytest must have `0 failed`; compileall must PASS before final source gate PASS.
- `WINDOWS_GROMACS_RUNTIME_GATE = USER_VALIDATION_REQUIRED` unless a real workload actually runs.
- Final local application version: 0.6.28; scientific implementation generation remains unchanged.
- Do not add the three pre-existing untracked user drafts, push, or regenerate release packages in this workstream.

## File responsibilities

| File | Responsibility |
| --- | --- |
| `analysis/input_binding.py` (new) | Lightweight role/path preflight, stable source observation, generated lineage admission, runner adapter and diagnostics. |
| `analysis/provenance.py`, `docs/schemas/run-provenance-v3.schema.json` | Explicit external/source vs root/generated builders; schema-3 energy/index records; backward reader. |
| `analysis/legacy_result_adapter.py` | Accept schema 3 without changing trusted numerical publication verification. |
| `analysis/standalone.py`, `analysis/pipeline.py` | Invoke boundary before source consumption; check returned trajectory roles; check sources immediately before publication/cache adoption. |
| `analysis/input_datasets.py`, `app/gui/main_window.py`, `app/gui/analysis_resume_worker.py` | Keep dataset-ID model; detach binding metadata; log exact source paths and transfer same-session registry proof only. |
| `workflow/file_identity.py`, `workflow/runner.py`, `analysis/resume.py` | Existing exact registry scope and analysis-only exact command identity; reusable live evidence across freeze/execute workers. |
| `tests/test_analysis_binding_boundary_v17_2_1.py` (new) | Source freeze, generated containment/lineage, selection evidence and preflight timing. |
| `tests/test_analysis_provenance_v17_2_1.py` (new) | All source roles, schema 1/2/3, relocation, mutation, cross-drive policy and hash reuse. |
| `tests/test_analysis_checkpoint_v17_2_1.py` (new) | Unsampled-byte edits, duplicate basenames, content/role/command/backend identity and legacy recovery. |
| `tests/test_analysis_comparison_cross_tree.py` | Explicitly assert summary, metric files and HTML report materialization after verified publication. |

### Task 1: Source admission and schema compatibility

**Files:** create `analysis/input_binding.py`, `tests/test_analysis_provenance_v17_2_1.py`; modify `analysis/provenance.py`, `analysis/legacy_result_adapter.py`; create v3 schema.

**Interfaces:**

```python
class AnalysisInputContractError(RuntimeError):
    pass

class AnalysisExecutionBoundary:
    def __init__(self, root: Path, sources: Mapping[str, Path | None], *,
                 dataset_id: str | None = None): ...
    def verify_sources(self) -> None: ...
    def source_identity(self) -> dict[str, dict[str, object]]: ...
    def register_generated(self, path: Path, *, parents: Sequence[Path], role: str) -> None: ...
    def verify_generated(self, path: Path) -> None: ...
    def as_dict(self) -> dict[str, object]: ...

def build_external_scientific_input_provenance(root: Path, path: Path) -> FileProvenance: ...
def build_root_scoped_artifact_provenance(root: Path, path: Path) -> FileProvenance: ...
```

- [x] Write failing tests using sibling `WT/09_md/md.*` files and output `analysis/run1`: preflight opens for readability but never calls hash; missing selected source fails `SELECTED_SOURCE_INPUT_MISSING`; optional provided EDR/NDX are not silently discarded; generated `../`/link escapes reject; mutation before publication rejects.

```python
def test_preflight_never_hashes_sources(tmp_path, monkeypatch):
    source = tmp_path / 'md.xtc'
    source.write_bytes(b'source')
    monkeypatch.setattr('analysis.input_binding.exact_sha256', lambda _p: pytest.fail('full SHA during preflight'))
    boundary = AnalysisExecutionBoundary(tmp_path / 'out', {'trajectory': source})
    boundary.verify_sources()
```

- [x] Run those tests with explicit interpreter, offscreen Qt and external scratch; confirm missing interface/failed contract before implementation.
- [x] Implement role/stat/root checks using existing `_stamp`, `_root`, `_safe_path`; classify missing/unreadable/escape errors without weakening those helpers. Verify source stamps before and after exact SHA, and before publication.
- [x] Extend RunProvenance with optional `energy` and `user_index` defaults, emit schema 3; reader accepts 1/2/3 and legacy missing fields. Keep `build_run_id()` unchanged; existing primary-role serialization remains compatible. Implement independent source and generated builders; add schema-3 JSON schema with optional legacy-compatible fields only under v3.
- [x] Run v1/v2 existing provenance/manifest/trusted-loader suites plus v3 tests; do not claim skipped symlink IO PASS.

### Task 2: Guard actual execution and generated lineage

**Files:** modify standalone/pipeline, create boundary integration tests.

**Interfaces:** consumes Task 1 boundary; produces runner adapter and trajectory admission:

```python
class BoundAnalysisRunner:
    def __init__(self, runner, boundary: AnalysisExecutionBoundary): ...
    def run(self, command: Sequence[str], **kwargs): ...
    def __getattr__(self, name: str): ...

def admit_preprocessed_trajectories(boundary, processed: Mapping[str, object]) -> None: ...
def admit_heavy_trajectory(boundary, heavy: Mapping[str, object], aligned: Path) -> None: ...
```

- [x] Formalize the audited mutation and foreign-heavy fault injection as failing coordinator tests. Before calling `run_standard_analyses`, assert no command consumed M5-run trajectory and error is `TRAJECTORY_LINEAGE_MISMATCH`.
- [x] Guard required source/generated command inputs and output containment in the adapter. Record successful command-derived outputs with parent lineage; permit correct generated `-f` and source `-s`. Delegate cancellation/progress and counters to the original runner.
- [x] Create boundary before sampling/probe/coordinate export, log full source roles, detach AnalysisInputs with deepcopy, and validate sources on cached-return paths.
- [x] Admit preprocessing roles by root, actual source SHA and parent SHA; register helper-native materializations only after matching their parent lineage. Validate heavy path before reading actual sampling; validate spatial paths before numerical consumers. Retain plan's separate roles and add execution-boundary trace.
- [x] Verify sources after numerical processing and immediately inside the publication transaction before authoritative manifest commit. Apply the same checks to integrated pipeline; use its existing analysis_root for provenance containment, leaving plots/numerical logic untouched.
- [x] Run standalone trust/report/dual-role/heavy sampling tests and integrated replica/trust tests. Keep 10001→stride3→3334 regression unchanged.

### Task 3: Binding evidence, unique CLI admission and no rediscovery

**Files:** modify AnalysisInputs/input_datasets/main_window/resume decode; add GUI identity tests.

**Interfaces:** AnalysisInputs gains `dataset_id: str | None`, `dataset_label: str | None`, `binding_paths: dict[str, str]`; these are diagnostics, not scientific identity.

- [x] Add fixture `M5/09_md`, `WT/09_md`, `MUT/09_md`, same md basenames; use real panel UserRole/checked IDs and `_build_batch_plan`; assert WT selected object, job inputs, plan and first source trjconv. Mark dataset bug NOT_REPRODUCED if all unchanged.
- [x] Add negative expected-binding mismatch test and assert failure precedes every fake GROMACS call. Add explicit-file and ambiguous-scope CLI tests.
- [x] Populate detached binding metadata on existing dataset objects; deepcopy GUI job inputs, preserve in frozen decode and plan. Maintain panel architecture and checked-vs-current semantics.
- [x] Route executing convenience/CLI discovery through existing conservative resolver, requiring one unambiguous selected dataset. Keep standalone `discover_inputs` inventory API for legacy callers; no upward search or nearby replacement after binding.
- [x] Run existing discovery/panel/gui backend/stale catalog/resume round-trip suites.

### Task 4: Exact analysis checkpoint identity, safe legacy reuse

**Files:** modify file_identity/runner; create checkpoint regression tests.

**Interfaces:**

```python
@contextmanager
def exact_analysis_command_scope(root: Path, source_identity: Mapping,
                                 source_paths: Mapping[str, Path]): ...

def current_exact_analysis_command_scope() -> Mapping | None: ...
```

- [x] Add failing 65 MiB unsampled-byte edit with restored mtime test under analysis scope, duplicate basename different source test, and source relocation same bytes test. Compare scientific command identity, not just filenames.
- [x] In analysis scope only, command required-input content identity uses `exact_sha256` through shared registry. Persist content/settings/backend/normalized command and role projection separate from execution locations. Replace known source tokens by role, generated paths by root-relative role in scientific projection; output availability/containment remain independent.
- [x] Compare new analysis checkpoint scientific projections, keep raw argv/cwd for diagnostics. Permit legacy records only when all required-input hashes were full and exact original command/backend/output evidence matches; reject sampled-only untrusted legacy records. Do not change global MD bounded-output strategy or silently promote uncertain old checkpoints.
- [x] Invoke scope from adapter and verify successful numerical checkpoints survive simulated publication-only failure with zero new launches when trusted evidence exists.
- [x] Run checkpoint inputs/runner/read-only resume/V14 reuse and new tests; inspect cache-read counters, not wall-clock guesses.

### Task 5: Reuse existing registry across frozen-input workers

**Files:** modify file_identity/resume/analysis_resume_worker/main_window; add transient transfer tests.

**Interfaces:** `strong_file_identity_scope(registry: StrongFileIdentityRegistry | None = None)`; same-session registry can be passed to IO/execution workers without serialization. `hash_input()` uses exact registry while retaining existing admission/cancellation/race exceptions.

- [x] Add a test freezing and executing with one live registry: original source hash yields one actual_full_read, later source consumers hit it; any change invalidates it. A forged stored digest cannot populate the registry.
- [x] Replace resume's independent byte-hash loop with existing exact SHA callback/cancellation interface and before/after path/stat checks. Do not remove no-link guards from legacy resume readers; explicit source alias admission resolves target separately.
- [x] Give freeze/inspect IO worker a live registry and pass it explicitly into prepared numerical worker; wrap scope in target thread. Resume inspection can recompute once for the new session, then reuse those live bytes; don't trust stale stored SHA or reuse incompatible stamp.
- [x] Run cancellation, mid-hash replacement, resume inspect read-only, GUI freeze/launch and relocation tests. Document 5+ GiB measurements as USER_VALIDATION_REQUIRED if only instrumented/scaled cases available.

### Task 6: Closure evidence, version and local commit

**Files:** required three final reports, changelog/version metadata and test assertions.

- [x] Strengthen existing cross-tree comparison fixture with real nonempty CSV/metric/report assertions after publications verify:

```python
assert (request.output_root / 'comparison_summary.csv').stat().st_size > 0
assert (request.output_root / 'report/comparison_report.html').stat().st_size > 0
assert list(request.output_root.rglob('top_changed.csv'))
```

- [x] Self-review changed files with Python/Qt review skill, check hard prohibitions by diff, and fix only demonstrated in-scope errors. Update app version through existing release helper to 0.6.28; leave scientific implementation generation unchanged and preserve old schema reader regressions.
- [x] Run focused tests first, then full `python -m pytest -q` on frozen final code with new external basetemp/JUnit/log; don't edit source while full suite runs.
- [x] Run `python -m compileall -q .` and tracked-Python compilation; distinguish ignored old scratch traversal warnings from actual compilation failures.
- [x] Write final DATASET_BINDING_V17_2_1_REPORT, EXTERNAL_INPUT_PROVENANCE_V17_2_1_REPORT, V17_2_1_REGRESSION_REPORT with PASS/FAIL/NOT_APPLICABLE/USER_VALIDATION_REQUIRED classifications, exact counters and runtime limits.
- [x] Check `git diff --check`, stage only task files, make local scoped commits if gates pass; never include user's three drafts. No push or release package generation.

## Plan self-review

Covered: source-selected binding evidence; role admission; external sibling/cross-volume policy;
strict generated containment; source mutation; early failure timing; path-independent run ID;
EDR/user NDX provenance and legacy schemas; lineage; content checkpoint identity; stable source
SHA reuse; failed-publication recovery; materialized comparison and classified final gates.
No placeholder, algorithm, GUI-selection or scheduler rewrite is needed.

Execution choice: inline in this existing checkout, as requested by “继续”; unavailable
executing-plans skill does not block the documented TDD fallback. User approved the minimal
design in the pre-repair audit; no additional permission is inferred for push/package creation.
