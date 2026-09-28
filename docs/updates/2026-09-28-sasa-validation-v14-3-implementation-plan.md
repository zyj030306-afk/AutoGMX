# AutoGMX v0.6.25 SASA Validation V14.3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Validate each unchanged complex-context SASA spatial artifact once, preserve independent observable checks and trust precedence, and make validation progress and safe stopping visible, while qualifying the combined V14.2/V14.3 v0.6.25 source.

**Architecture:** Extend the existing run-scoped SASA spatial memo and exact-file-identity registry. Separate the common expensive geometry verdict from cheap per-observable binding, pass an identity-bound prevalidated result to `record_outcome()`, and use a non-serialized runtime context for progress and cancellation. Keep the existing GROMACS command, scientific checks, thresholds, and full frame set.

**Tech Stack:** Python 3, pytest, MDAnalysis, NumPy, PySide GUI progress, GROMACS command checkpoints, ZIP/TAR.GZ release builders.

## Global Constraints

- Current working-tree version is `0.6.25`; the attachment's `0.6.24` baseline is historical. Do not bump the numerical SASA implementation generation solely for execution reuse.
- Preserve `PER_FRAME_NEAREST_IMAGE_ASSEMBLY`, `SASA_IMAGE_POLICY_ID`, the existing triclinic `_minimum_image()`, representative-contact and pair-distance checks, all validated frames, `2e-3` coordinate tolerance, probe radius, `ndots`, and actual GROMACS command arguments.
- No path-only cache, sampled scientific hash, persistent validation cache, callback in provenance, per-frame Qt signal, cross-reuse with isolated SASA, or reuse of a cancelled partial result.
- Retain the inherited uncommitted V14.2 source changes. Review staged paths before any commit; do not push. The V14.2 source qualification and V14.3 source qualification form one final release gate.
- Real GROMACS 2020.3 and the user's 120k-atom/8 GB run remain `USER_VALIDATION_REQUIRED` until executed on that workload.

## File responsibilities

| File | Responsibility in this plan |
| --- | --- |
| `analysis/scientific_validation.py` | Common SASA result memo, spatial/binding split, frame-loop invariant hoist, optional runtime context dispatch. |
| `analysis/sasa_validation_runtime.py` | Non-serialized progress/cancel context and throttling; no provenance data. |
| `analysis/standard.py` | Per-output handoff, trust reduction, command warning preservation, and output-detail reuse. |
| `analysis/standalone.py` | Report validation substage through the existing progress callback without changing command counts. |
| `workflow/file_identity.py` | Optional cancel polling during SASA exact-hash block reads; default API behavior unchanged. |
| `analysis/reuse_context.py` | Request/execution/cache-hit and physical-read telemetry. |
| `tests/test_analysis_v14_3_sasa_validation.py` | New focused cache, status, hot-loop, progress, cancellation, resume, and equivalence regressions. |
| `docs/updates/` | Pre-repair audit, V14.3 source/performance reports, combined release notes and real-run checklist. |

## Task 1: Measure the pre-repair call chain

**Files:** Create `docs/updates/SASA_VALIDATION_V14_PRE_REPAIR_AUDIT.md`; test via `tests/test_analysis_v14_reuse.py`, `tests/test_analysis_v11_sasa_ligand_policy.py` and a temporary instrumented fixture in `tests/test_analysis_v14_3_sasa_validation.py`.

**Interfaces:** Consume `validate_scientific_evidence("sasa_geometry", evidence)`, `SASASurfaceGeometryValidator.validate()`, `SASASurfaceCompactnessValidator.validate()`, and `StrongFileIdentityRegistry` counters. Produce measured baseline counts and an audit table, not production timing claims.

- [ ] Add an instrumented successful three-output complex-context fixture, reusing the tiny topology/trajectory construction in the existing V11 SASA tests. Count geometry requests, compactness executions, physical exact-hash reads, output/source trajectory openings and frame reads. Distinguish requests from actual executions.
- [ ] Run `python -m pytest -q tests/test_analysis_v14_3_sasa_validation.py -k pre_repair_count` before changing production SASA code. Record exact observed counts; if a test fixture cannot exercise a real produced path, mark that counter `SOURCE_INFERRED` rather than inventing a measurement.
- [ ] Write the audit with the current V14.2 memo and strong SHA registry explicitly identified; classify findings as duplicate validation, hot-loop waste, state bug, progress gap, cancellation gap, safe reuse, or scientifically required work.

```python
# Counter shape expected from the instrumented test and report:
counts = {
    "geometry_requests": 0,
    "common_geometry_executions": 0,
    "compactness_executions": 0,
    "exact_sha_requests": 0,
    "exact_sha_actual_full_reads": 0,
    "sasa_trajectory_scans": 0,
    "source_trajectory_scans": 0,
}
```

## Task 2: Fix fail-closed SASA trust reduction

**Files:** Modify `analysis/standard.py:1590-1868`; create tests in `tests/test_analysis_v14_3_sasa_validation.py`.

**Interfaces:** Produce `_merge_sasa_validation_records(*records: Mapping[str, Any]) -> dict[str, Any]`. It accepts existing `PASS`/`SUCCESS`/`VALID`, `SUSPECT`/`WARNING`, and `INVALID`/`FAILED`/`BLOCKED` aliases; unknown or absent status is invalid. Equal severity retains the first nonblank code. `record_outcome()` applies it to SASA only, leaving unrelated metrics untouched.

- [ ] Write failing tests for valid geometry plus `SASA_RESULT_SUSPECT`, invalid geometry plus VdW warning, and all-valid evidence. Assert outcome, common provenance, and output detail agree; no later success overwrites a worse prior verdict.
- [ ] Run `python -m pytest -q tests/test_analysis_v14_3_sasa_validation.py -k trust_precedence` and confirm failure on the old assignment behavior.
- [ ] Implement one reducer; replace SASA last-write-wins assignments in `record_outcome()` with accumulation and reduction. Keep command failure and invalid output membership invalid even when geometry passes.
- [ ] Rerun the focused tests and `tests/test_analysis_v9_sasa_surface.py`.

```python
assert _merge_sasa_validation_records(
    {"status": "PASS", "code": "VALIDATION_PASS"},
    {"status": "SUSPECT", "code": "SASA_RESULT_SUSPECT"},
)["code"] == "SASA_RESULT_SUSPECT"
```

## Task 3: Cache the complete common geometry proof under strong identity

**Files:** Modify `analysis/scientific_validation.py:66-250,943-1156,1973`; modify `workflow/file_identity.py` only as needed for cancel-aware exact reads; test in `tests/test_analysis_v14_3_sasa_validation.py` and `tests/test_analysis_v14_reuse.py`.

**Interfaces:** Add `SASASpatialValidationMemo.validate_common_geometry(evidence, *, runtime_context=None) -> ScientificValidationResult`, `SASASpatialValidationMemo.common_geometry_requests/executions/cache_hits`, and `SASASurfaceGeometryValidator.validate_binding(evidence) -> ScientificValidationResult`. Keep `validate_scientific_evidence(kind, evidence)` working and add only keyword-only `runtime_context=None` for SASA-aware callers.

- [ ] Write a failing three-observable test: common geometry executes once, while `validate_binding()` executes for each observable. Change topology/source/SASA content, surface membership, image policy, and assembly policy separately; each change must miss or fail closed. Changing only output selection must hit common geometry but still rerun binding.
- [ ] Run the focused identity test to confirm the old outer validator repeats.
- [ ] Extend the existing `_spatial_key()` with every common policy and parent field in the approved design. Recompute/verify the in-memory frame-mapping digest against `frame_evidence` before a cache hit so a mutated record cannot reuse the old result. Continue to call `exact_sha256()` for all three files; its current run-scoped registry avoids physical rereads when file stamps are stable.
- [ ] Split common static/frame/compactness checks from command, role, canonical surface, and output-specific binding. Cache deep-copied completed common verdicts, including common INVALID, but never a raised cancellation or incomplete result. Retain old public result codes and messages for equivalent evidence.
- [ ] Run new identity tests, V11 SASA policy tests, and V14 memo tests.

```python
def validate_scientific_evidence(
    kind: str, evidence: Mapping[str, Any] | None, *, runtime_context=None,
) -> ScientificValidationResult:
    if str(kind).casefold() == "sasa_geometry":
        return SASASurfaceGeometryValidator().validate(
            evidence, runtime_context=runtime_context,
        )
    validator = _VALIDATORS.get(str(kind).casefold())
    return _pass(f"No specialized validator registered for {kind}") if validator is None else validator().validate(evidence)
```

## Task 4: Reuse validated evidence in outcome and detail recording

**Files:** Modify `analysis/standard.py:1590-1868,3253-3500`; modify `analysis/scientific_validation.py` for an identity-bound handoff type; tests in `tests/test_analysis_v14_3_sasa_validation.py`.

**Interfaces:** Add `SASAPrevalidatedGeometry(spatial_key, observable_digest, result)` as a frozen runtime-only token. Add keyword-only `prevalidated_sasa_geometry=None` to nested `record_outcome()`. A matching token still runs cheap binding; no token or mismatch falls back to the public validator. Nothing in the token is serialized.

- [ ] Write a failing successful-output test that counts `validate_scientific_evidence("sasa_geometry", ...)` calls through pre-command, common outcome, and detail creation. Assert one request for that output and one common expensive execution across complex/receptor/ligand outputs. Add a mismatched-token test that revalidates instead of trusting the token.
- [ ] Run focused tests and confirm the current three-request path.
- [ ] Pass the validated token from `run_sasa_output()` into `record_outcome()` for success, invalid, and failed-command branches. Recheck cheap identity/binding after `with_command_evidence()` modifies provenance, then copy the merged verdict to outcome, common provenance, and details. Retain normal validation when an external/internal caller has no token.
- [ ] Rerun focused tests, SASA/PBC tests, and checkpoint tests.

```python
@dataclass(frozen=True)
class SASAPrevalidatedGeometry:
    spatial_key: tuple[Any, ...]
    observable_digest: str
    result: ScientificValidationResult
```

## Task 5: Hoist frame invariants without changing science

**Files:** Modify `analysis/scientific_validation.py:1110-1450`; tests in `tests/test_analysis_v14_3_sasa_validation.py` and existing V11 SASA tests.

**Interfaces:** `_representative_contact_check()` consumes precomputed representative memberships and per-frame `output_positions`/box tolerance; the same `_minimum_image()` and decision logic remain. `SASASurfaceCompactnessValidator.validate()` still returns the same status/code/details for valid, tampered, ambiguous, and suspect fixtures.

- [ ] Write instrumented tests for one outside-index construction per validation, one source-frame access and one output float64 materialization per validated frame, and one component/representative membership preparation per validation.
- [ ] Run those tests and observe the existing repeated work.
- [ ] Move the outside mask, component arrays, and representative memberships before the frame loop. At each frame read source/output once, convert positions once, compute box norm and anchor center once, then pass views to existing per-component checks. Do not vectorize or alter `_minimum_image()`.
- [ ] Run the new counters and all existing V11 tampering, translation, pair-distance, representative-contact, tie, and ambiguity regressions; compare old and new status/code/details on fixed fixtures.

```python
surface_mask = np.zeros(n_atoms, dtype=bool)
surface_mask[surface_indices] = True
outside_indices = np.flatnonzero(~surface_mask)
component_indices = {
    str(item["component_id"]): np.asarray(item["atom_indices"], dtype=np.int64) - 1
    for item in components
}
for frame_number, expected_frame in enumerate(frame_records):
    output_ts = output.trajectory[frame_number]
    source_ts = source.trajectory[frame_number]
    output_positions = np.asarray(output_ts.positions, dtype=np.float64)
    source_positions = np.asarray(source_ts.positions, dtype=np.float64)
```

## Task 6: Expose validation progress and safe stop

**Files:** Create `analysis/sasa_validation_runtime.py`; modify `analysis/scientific_validation.py`, `analysis/standard.py`, `analysis/standalone.py:1578-1682`, `workflow/file_identity.py`; test in `tests/test_analysis_v14_3_sasa_validation.py` and GUI progress/checkpoint tests.

**Interfaces:** `SASAValidationRuntimeContext(cancel_check, progress_callback, min_emit_seconds=0.75, cancel_poll_frames=16)` has `check_cancelled()` and `report(stage, current, total, *, force=False)`; `AnalysisProgressRunner.report_scientific_validation(stage, current, total)` emits a message with unchanged main-task counters. Callbacks never enter scientific evidence.

- [ ] Write a 10,000-frame synthetic progress test asserting fewer than 100 emitted updates, initial and final messages, and unchanged command denominator. Write a cancellation test that raises within 16 further frames, stores no common result, and on resume hits the successful `gmx sasa` checkpoint but runs validation again.
- [ ] Run progress/cancel tests to confirm current visibility and cancellation gaps.
- [ ] Wire the existing runner's `raise_if_cancelled()` into the runtime context. Poll before validation, at most every 16 frames, and at exact-hash 1 MiB block boundaries when a SASA validation requests a new full hash. Do not swallow the existing cancellation exception.
- [ ] Throttle substage messages to at most one periodic update every 0.75 seconds, plus start/finish/cancel, and keep `completed` and `total_work` unchanged. Report `SCIENTIFIC_VALIDATING` both for the first pre-command scan and for fallback/resume scans after a checkpoint hit. Check that GUI safe-stop displays its existing stopping state.
- [ ] Rerun focused tests, `tests/test_runner_checkpoint.py`, and GUI progress tests.

```python
def report_scientific_validation(self, stage: str, current: int, total: int) -> None:
    message = f"SASA {self.completed}/{max(self.estimated_total, self.completed)} · {stage} {current}/{total} 帧"
    self.progress(
        message,
        self.completed_work if self._weighted else self.completed,
        self.total_work if self._weighted else self.estimated_total,
    )
```

## Task 7: Telemetry, scientific equivalence, and combined documentation

**Files:** Modify `analysis/reuse_context.py`, `docs/updates/ANALYSIS_INTERMEDIATE_REUSE_V14_REPORT.md`, `docs/updates/PERFORMANCE_REUSE_V14_REPORT.md`, `docs/updates/RELEASE_NOTES_v0.6.25.md`; create `docs/updates/SASA_VALIDATION_REUSE_V14_REPORT.md`, `docs/updates/SASA_VALIDATION_PERFORMANCE_REPORT.md`, and `docs/updates/REAL_SASA_RUNTIME_VALIDATION_CHECKLIST.md`; test in `tests/test_analysis_v14_3_sasa_validation.py`.

**Interfaces:** Emit request/execution/hit, compactness, SHA request/actual-read, scan, frame, and elapsed-time counters with explicit `null` where unmeasured. Never infer a live-run speedup from fixture counts.

- [ ] Add tests that telemetry distinguishes logical requests from actual full reads/scans and that a cancelled result is not counted as a completed validation.
- [ ] Run focused telemetry and scientific-equivalence tests.
- [ ] Update `collect_reuse_counters()` and a compact SASA validation log (`CACHE_MISS`, frame progress, `CACHE_HIT`, final status/elapsed) using runtime-only counters. Do not serialize callbacks or registry objects.
- [ ] Write required reports answering the attachment's 38 source-level questions. Clearly mark fixture counts, source-inferred counts, unavailable real GROMACS evidence, and the trust-generation decision. Update V14.2 final qualification rows only with measured final results.
- [ ] Run documentation/version tests; retain `version.py`/`pyproject.toml` at `0.6.25` unless a real mismatch is found.

```python
telemetry = {
    "sasa_geometry_requests": 0,
    "sasa_common_geometry_executions": 0,
    "sasa_common_geometry_cache_hits": 0,
    "sasa_compactness_executions": 0,
    "sasa_frames_validated": 0,
    "sasa_validation_elapsed_seconds": 0.0,
}
```

## Task 8: Final V14.2 + V14.3 gates and source packages

**Files:** Finalize combined reports and release notes under `docs/updates/`; do not edit production source after the final full-suite gate without rerunning it.

**Interfaces:** Produce source ZIP, Linux TAR.GZ, their SHA-256 sidecars, archive verification, and an extracted-source test result. `SCIENTIFIC_RUNTIME_VALIDATION_GATE` stays `USER_VALIDATION_REQUIRED`.

- [ ] Run focused SASA/PBC/scientific validation, trust, progress, safe-stop, checkpoint, V14.2 reuse and release tests. Record pass/skip/fail counts.
- [ ] Run all Analysis tests. Then run `python -m pytest -q` from a clean source extraction or with confirmed test collection roots so stale root-level temporary directories cannot be recursively collected. A failing/interrupted run is not a PASS.
- [ ] Run `python -m compileall -q .`, version-consistency tests, and final `git diff --check` after the last source edit.
- [ ] Only after those gates pass, run `python packaging/build_release_archives.py --source-only` and `python packaging/build_server_release.py --output-dir dist --linux-only`. Verify each manifest, checksum sidecar, path safety, exclusions, Linux executable bits, and extracted-source test collection. Record archive paths, hashes, entry counts, and any platform limitation in the reports.
- [ ] Review the full dirty-tree diff and final Git status. Commit only intended combined v0.6.25 source/report changes if safe; do not push. If any required gate remains incomplete, preserve artifacts as provisional and do not set `AUTOGMX_V0625_SASA_VALIDATION_SOURCE_PASS`.

```powershell
python -m pytest -q tests/test_analysis_v14_3_sasa_validation.py tests/test_analysis_v14_reuse.py tests/test_analysis_v11_sasa_ligand_policy.py
python -m pytest -q
python -m compileall -q .
python packaging/build_release_archives.py --source-only
python packaging/build_server_release.py --output-dir dist --linux-only
```
