# AutoGMX v0.6.25 Intermediate Reuse Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. This run uses inline execution because the user authorized implementation in the current chat.

**Goal:** Correct capped heavy sampling and reuse verified scientific intermediates without changing observable definitions.

**Architecture:** A canonical sampling dict passes source count and stride through both entry points. Run-scoped exact/parse/validation registries and a separate runner-owned bounded fingerprint registry reuse only immutable evidence; standalone functions retain uncached fallback. Numerical sharing is restricted to identical RMSD fit groups and FEL definitions.

**Tech Stack:** Python 3.14, MDAnalysis, NumPy, GROMACS command wrappers, pytest, PySide6 offscreen tests, existing source/Linux archive builders.

## Global Constraints

- AutoGMX baseline `0.6.24`, target `0.6.25`; `max_analysis_frames=0` is full-frame.
- Full selected-interval PBC reconstruction precedes any `-skip`; Geometry, Aligned, SASA and receptor-relative ligand trajectories keep their V12 roles.
- Exact scientific identity is full-content SHA-256; checkpoint output fingerprint serialization and 64 MiB strategy stay compatible.
- Preserve SASA per-frame assembly, compactness validator, contact/H-bond/Distance definitions, PCA/DCCM selection difference, FEL default 60 bins and all trust/provenance/comparison gates.
- Do not enable unverified multi-term energy or multi-output SASA, introduce a persistent cache, or add an analysis scheduler.
- Runtime gate stays `USER_VALIDATION_REQUIRED` without a real GROMACS 2020.3/modern workload.

---

### Task 1: Canonical heavy sampling and frame evidence

**Files:** Modify `analysis/standalone.py`, `analysis/pipeline.py`, `analysis/trajectory.py`, `analysis/scientific_report.py`; test `tests/test_analysis_v14_reuse.py` and existing sampling tests.

**Interfaces:** `choose_analysis_sampling()` adds `source_interval_frame_count` and `estimated_output_frames` aliases; `prepare_heavy_analysis_trajectory(..., planned_stride: int | None = None, source_interval_frames: int | None = None)` consumes the plan. An actual materialized frame count over cap raises `SAMPLING_CAP_NOT_REALIZED` at each entry point.

- [ ] Add an integrated failing test: `100001/5000` yields `-skip 21` in the heavy command, unlike the current caller handoff.
- [ ] Run the focused test and confirm failure at the missing `-skip`.
- [ ] Implement the plan aliases and pass the exact stride plus source interval count from both entry points. Keep legacy direct-call behavior for existing callers.
- [ ] Verify materialized output count against the cap when actual evidence is available; record unknown evidence as unknown, never as a measured count.
- [ ] Test `3334/1000 -> 4`, cap zero, Standalone/Pipeline parity, no `-skip` before `nojump`, and Geometry `mdmat` routing.

```python
assert plan["source_interval_frame_count"] == 100_001
assert plan["frame_stride"] == 21
assert heavy_command[heavy_command.index("-skip") + 1] == "21"
assert actual_heavy["frame_count"] <= 5_000
```

### Task 2: Exact and bounded file identity registries

**Files:** Create `workflow/file_identity.py`; modify `analysis/provenance.py`, `analysis/rmsd_identity.py`, `analysis/first_frame_rmsd.py`, `analysis/trajectory.py`, `workflow/checkpoint.py`, `workflow/runner.py`; test `tests/test_analysis_v14_reuse.py` and checkpoint tests.

**Interfaces:** `StrongFileIdentityRegistry.sha256(path) -> str`; `BoundedFileFingerprintRegistry.fingerprints(paths, full_hash_limit, sample_size) -> list[dict]`; context accessors are scoped to one analysis run. CommandRunner owns the bounded registry and invalidates expected output paths after successful execution.

- [ ] Write exact-digest 5-request/1-read and mutation tests, including changed size/timestamps and mutation during hashing.
- [ ] Write bounded-registry tests comparing its returned records to the existing `output_fingerprints()` result for small/large fixtures, then replacement invalidation.
- [ ] Implement stat-keyed registries with pre/post stat and separate strategies; route the named scientific SHA paths through the strong registry while preserving uncached fallback.
- [ ] Route CommandRunner checkpoint executable/input/output fingerprints through its bounded registry without changing schema or portable checkpoint matching.
- [ ] Run focused identity and checkpoint regressions.

```python
registry = StrongFileIdentityRegistry()
assert len({registry.sha256(path) for _ in range(5)}) == 1
assert registry.actual_full_reads == 1
assert bounded.fingerprints([path]) == output_fingerprints([path])
```

### Task 3: Reuse aligned trajectory and reference evidence

**Files:** Modify `analysis/trajectory.py`, `analysis/standalone.py`, `analysis/pipeline.py`; test `tests/test_analysis_v14_reuse.py` and RMSD reference tests.

**Interfaces:** `actual_sampling_from_role_evidence(path, aligned_record, expected_stride=1)` returns the same `ActualSamplingEvidence` as a reader scan when full timestamps and exact identity agree. `capture_effective_first_frame(..., aligned_evidence=None)` accepts verified hash/count/first/last time while still reading frame-zero coordinates.

- [ ] Add a reader-call-count test and old/new reference identity + NPZ equivalence test.
- [ ] Reuse aligned timestamps and hash when validated; fall back to normal reads if evidence is absent or mismatched.
- [ ] Preserve lazy raw-trajectory metadata inspection and run focused tests.

```python
assert derived.as_dict() == read_actual_sampling_evidence(fitted).as_dict()
assert optimized_manifest["reference_identity"] == baseline_manifest["reference_identity"]
```

### Task 4: SASA spatial memo and independent outputs

**Files:** Modify `analysis/scientific_validation.py`, `analysis/standard.py`; add focused SASA tests.

**Interfaces:** A run-scoped `SASASpatialValidationMemo` caches only the compactness validator result under exact spatial/topology/source/membership/policy identity and file stat. The geometry validator continues per-output command/path/membership checks.

- [ ] Add complex/receptor/two-ligand fixture asserting one compactness execution and four independently checked output memberships/digests.
- [ ] Add modified SASA XTC, Geometry source, topology and surface definition invalidation tests.
- [ ] Implement the memo at the compactness call boundary; preserve first execution of `SASASurfaceCompactnessValidator` and all failure codes.
- [ ] Run focused SASA, trust and comparison tests.

```python
assert memo.requests >= 4
assert memo.actual_runs == 1
assert len({row["observable_definition_digest"] for row in outputs}) == 4
```

### Task 5: Compatible first-frame RMSD batching

**Files:** Modify `analysis/first_frame_rmsd.py`, `analysis/standard.py`; test synthetic MDAnalysis fixtures.

**Interfaces:** `write_first_frame_rmsd_batch(tpr, trajectory, index, requests, *, runner=None) -> dict[Path, dict]` groups only exact trajectory/reference/fit membership/masses/weighting, computes a fit transform once per group/frame, writes the original individual XVGs, and returns each old evidence shape.

- [ ] Freeze baseline sequential XVG time/value output for receptor, complex and C-alpha fixtures; add ligand-trajectory and self-fit isolation assertions.
- [ ] Factor the weighted Kabsch transform without changing validation or floating operations, then batch compatible requests in one trajectory iteration.
- [ ] Keep the TPR-reference GROMACS branch untouched; compare every row with baseline within existing tolerance.

```python
for name in ("receptor_backbone", "complex", "protein_calpha_backbone_aligned"):
    np.testing.assert_allclose(batch[name], sequential[name], rtol=0, atol=1e-12)
assert batch_stats["trajectory_passes"] < len(sequential)
```

### Task 6: One-pass component validation and NDX snapshot

**Files:** Modify `analysis/scientific_validation.py`, `analysis/standard.py`, `workflow/system_builder.py`; add focused tests.

**Interfaces:** `validate_component_whole_batch(evidence_rows) -> list[ScientificValidationResult]` prepares each component independently and traverses a shared Geometry trajectory once. `AnalysisIndexSnapshot` stores one-based groups in first-seen order and returns independent copies to old callers.

- [ ] Add valid/invalid component fixture comparing batch and individual status/code/details.
- [ ] Add NDX parse-count and mutation tests, including duplicate headers and one-based membership.
- [ ] Implement one topology preparation and one Geometry pass per compatible batch; isolate each component's early failure and ambiguity.
- [ ] Use a run-scoped NDX snapshot only when file identity is unchanged; run selection, SASA and RMSD regressions.

```python
assert [row.code for row in batched] == [row.code for row in sequential]
assert geometry_passes == 1
assert read_index_atom_groups(index)["Protein"][0] >= 1
```

### Task 7: FEL and XVG definition-scoped reuse

**Files:** Create `analysis/fel_surface.py`; modify `analysis/plotting.py`, `analysis/energy_landscape.py`; add focused tests.

**Interfaces:** `FELSurfaceData` contains read-only arrays and a source/columns/bins/temperature definition key. `ParsedXVGRegistry` uses stat-keyed copy-on-read; `read_xvg()` works normally without a run context.

- [ ] Compare existing plotting/basin `free_energy`, `xedges`, `yedges` on a fixed PC fixture.
- [ ] Implement exact-definition surface reuse and prove second XVG, altered bins/temperature/columns miss the cache.
- [ ] Implement XVG parse cache with copy-on-read, mutation isolation and standalone-report fallback tests.
- [ ] Run FEL, plotting and report regressions.

```python
np.testing.assert_allclose(plot_surface.free_energy, basin_surface.free_energy, equal_nan=True)
assert different_temperature_surface is not plot_surface
```

### Task 8: Telemetry, report scope and active documentation

**Files:** Create `analysis/reuse_context.py` as needed; modify `analysis/scientific_report.py`, `analysis/standard.py`, `app/gui/main_window.py`, `README.md`, `docs/updates/MODIFICATION_NOTES.md`, update index.

**Interfaces:** `analysis_reuse_summary.json` reports actual requests/reads/scans and checkpoint hits. Each important outcome/report metric records trajectory role, path or hash, actual frame count when known, and sampling policy; unknown remains explicit.

- [ ] Add report tests for PCA/clustering/DCCM heavy role, FEL derived source, mdmat Geometry, and distinct RMSD/SASA/H-bond/Distance/Contacts sources.
- [ ] Emit telemetry from actual counters, never estimated speedups.
- [ ] Correct GUI tooltip, README and active modification text to state heavy-only cap and full PBC-before-sampling behavior.
- [ ] Confirm report wording never substitutes estimated frame count for unknown actual count.

```python
assert sources["mdmat"]["trajectory_role"] == "geometry"
assert sources["pca"]["sampling_policy"] == "capped"
assert summary["exact_sha_actual_full_reads"] <= summary["exact_sha_requests"]
```

### Task 9: Version, evidence reports and release gates

**Files:** Modify `analysis/scientific_identity.py`, version metadata via `packaging/versioning.py`, package manifest allowlists, README/update index; create V14 final/performance/release/checklist reports and source/Linux archives.

**Interfaces:** implementation generation is `v0.6.25-analysis-sampling-reuse-v14`; the bump is justified by corrected capped frame-set semantics, not by pure I/O reuse. Archives and sidecars use version 0.6.25.

- [ ] Record capability-gated energy/SASA choices with `NOT ENABLED / NOT VERIFIED`; complete the 65-question evidence report using measured test/counter results.
- [ ] Run focused V14 tests, all Analysis tests, full `python -m pytest -q`, `python -m compileall -q .`, version check, and repeat full pytest after any later Python/test edit.
- [ ] Build source ZIP and Linux TAR.GZ, verify sidecars/manifests/path safety/file counts/permissions, extract the source ZIP and run the release qualification tests there.
- [ ] Record actual archive hashes and gate states; commit the final source without claiming real GROMACS or HPC performance validation.

```python
assert version == "0.6.25"
assert source_archive_sha256 == source_sidecar_sha256
assert linux_archive_sha256 == linux_sidecar_sha256
assert runtime_gate == "USER_VALIDATION_REQUIRED"
```
