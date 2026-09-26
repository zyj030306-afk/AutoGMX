# AutoGMX v0.6.22 Multichain Anchor Coherence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (the user's previously selected mode) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. The supplied source snapshot has no `.git`; do not initialize Git or attempt commits. Use this plan's ledger and filesystem-based review evidence.

**Goal:** Prevent a complete but false hash-bound record for a spatially split multichain receptor from producing a scientifically VALIDATED ligand positional trajectory, then finish the v0.6.22 source release gate.

**Architecture:** Keep upstream GROMACS whole/cluster/center preprocessing and its hash-bound record. At the public ligand spatial-preparation boundary, reopen the actual Geometry trajectory and require every secondary receptor chain's unshifted COG displacement from the primary chain to be its unique nearest lattice image in every frame, using the existing `_minimum_image()`. Fail closed before writing the ligand trajectory when this spatial evidence is missing or ambiguous; version the affected ligand-cache identity.

**Tech Stack:** Python 3, NumPy, MDAnalysis, pytest, PowerShell, existing AutoGMX archive builders.

## Global Constraints

- Authoritative design: `docs/superpowers/specs/2026-09-26-v0622-multichain-anchor-coherence-design.md`; original V11 §§9–10, 15, 48–50 remain binding.
- Preserve existing `_minimum_image()` mathematics and `whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit` production route; do not add another receptor-assembly writer.
- Actual Geometry topology/coordinates, exact/disjoint chain partition, right-handed finite triclinic box, every saved frame, and unique nearest-image semantics are required before `MULTICHAIN_LIGAND_ANCHOR_VALIDATED`.
- Unverified/ambiguous/split/unreadable evidence must return `MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED` without creating or fitting a ligand trajectory.
- Bump only the multichain ligand-anchor policy identity; do not change isolated/complex SASA identities or historical v0.6.21 documents.
- `SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN` unless real GROMACS 2020.3/modern and inspected scientific fixtures actually run.
- Do not deliver pre-fix v0.6.22 archives as final. Full `python -m pytest -q`, compilation/version checks, both archive rebuilds, sidecars and archive reopening are mandatory for source PASS.
- The source has no Git metadata. Use `apply_patch`; avoid Git initialization, commits, destructive resets, or unrelated file deletion. Preserve all preexisting user files and scratch state.

## File map

| File | Responsibility |
|---|---|
| `analysis/trajectory.py` | Validate hash-bound multimer evidence and actual per-frame chain-image geometry before ligand writer invocation. |
| `analysis/periodic_assembly.py` | Own the single `MULTICHAIN_ANCHOR_POLICY_VERSION` constant; `_minimum_image()` stays unchanged. |
| `analysis/plan.py`, `analysis/standard.py`, `analysis/comparison.py` | Preserve affected planned/realized/comparison identity propagation; change only if the new version is not already consumed. |
| `tests/test_analysis_v11_sasa_ligand_policy.py` | Real-file negative and positive spatial evidence regressions, triclinic/tie/failure cases and cache-version assertions. |
| `ANALYSIS_SCIENTIFIC_CORRECTNESS_V11_REPORT.md`, `RELEASE_NOTES_v0.6.22.md`, `docs/releases/v0.6.22.md` | Truthful current source/runtime/archives evidence after final gate. |
| `.superpowers/sdd/2026-09-26-v0622-multichain-anchor-coherence/` | Plan-specific ledger, task briefs/reports and review packages; not shipped. |

---

### Task 1: Geometry-bound multichain anchor gate and regressions

**Files:**
- Modify: `analysis/trajectory.py:338-390,652-714,835-909`
- Modify: `analysis/periodic_assembly.py:30`
- Test: `tests/test_analysis_v11_sasa_ligand_policy.py:743-860`
- Inspect without unrelated edits: `analysis/plan.py:171-197`, `analysis/standard.py`, `analysis/comparison.py`

**Interfaces:**
- Consumes: `analysis.periodic_assembly._minimum_image(delta, cell) -> (nearest, shift, tie)` and the NDX-derived `receptor_chain_partition` with `chains[*].atom_indices` and `atom_indices`.
- Produces: `_multichain_ligand_anchor_validation(evidence, *, topology: Path, geometry: Path, receptor_chain_partition: Mapping[str, Any]) -> dict[str, Any]` with `VALIDATED` only after provenance and actual spatial checks; otherwise `UNVERIFIED` plus diagnostics. The public `prepare_v10_spatial_analysis_trajectories()` passes its current TPR/topology and partition to that helper. The policy constant changes from `multichain-geometry-cluster-hash-bound-v2` to `multichain-geometry-cluster-spatial-v3` and existing planned/realized identity consumers must observe that value.

- [ ] **Step 1: Write RED regressions for the intact split fixture and valid fixture.** In the V11 test module, add a case using the existing helper without mutating its complete evidence record; strengthen the existing `validated=True` test to check frame/chain evidence:

```python
def test_complete_hash_bound_record_cannot_validate_split_multichain_anchor(tmp_path):
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case="intact_complete_record",
    )
    definition = result["ligand_image_definition"]
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls
```
- [ ] **Step 2: Run RED tests.** Run `python -m pytest -p no:cacheprovider -q --basetemp=.pytest-v11-anchor-red-20260926 tests/test_analysis_v11_sasa_ligand_policy.py -k multichain --tb=short`; require the intact split case to fail because the current code returns VALID.
- [ ] **Step 3: Implement exact per-frame geometry check.** After existing path/hash/mode/pipeline verification, open `mda.Universe(str(topology), str(geometry))`. Verify atom count and complete, in-range, unique chain sets whose union matches the partition's Receptor members; verify at least one frame, finite coordinates and `cell.shape == (3,3)`, all finite, `det(cell)>0`. Use this core check inside a new helper, with errors converted to UNVERIFIED and the trajectory closed in `finally`:

```python
delta = secondary_positions.mean(axis=0) - primary_positions.mean(axis=0)
nearest, shift, tie = _minimum_image(delta, cell)
runner_up = _nearest_alternative_lattice_distance(nearest, cell)
tolerance = np.finfo(np.float32).eps * max(1.0, np.linalg.norm(cell, ord=2)) * 128.0
improvement = np.linalg.norm(delta) - np.linalg.norm(nearest)
if improvement > tolerance:
    return {"status": "UNVERIFIED", "code": "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED",
            "frame": frame, "chain_id": chain_id, "reason": "split periodic image"}
if (tie or runner_up - np.linalg.norm(nearest) <= tolerance
        or not np.allclose(delta, nearest, rtol=0.0, atol=tolerance)):
    return {"status": "UNVERIFIED", "code": "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED",
            "frame": frame, "chain_id": chain_id, "reason": "ambiguous periodic image"}
```

`_nearest_alternative_lattice_distance` is the existing exact bounded helper in `analysis/periodic_assembly.py`; import it with `_minimum_image`. Merge these diagnostics into the existing UNVERIFIED result shape. On success record `frame_count`, `checked_chain_ids`, Geometry hash, and `max_image_discrepancy_angstrom` with the existing anchor evidence. Do not change either lattice primitive or translate coordinates.
- [ ] **Step 4: Add edge-case tests with actual trajectory files.** Assert a skew triclinic split is rejected using a displacement where fractional rounding differs from `_minimum_image`; an orthorhombic half-cell tie is UNVERIFIED; an empty/nonfinite/singular trajectory or partition overlap fails closed; a stale Geometry hash and modified clustered bytes remain rejected. Tests must inspect status/code and absence of output, not only helper return values. Reuse `_md_fixture`, `_write_index`, and the existing fit runner where practical; use fresh per-test paths.
- [ ] **Step 5: Verify policy/cache isolation.** Assert `MULTICHAIN_ANCHOR_POLICY_VERSION == "multichain-geometry-cluster-spatial-v3"`; the existing planned ligand positional digest changes with this policy, while isolated and complex SASA definitions do not. Confirm realized ligand provenance includes the v3 policy and comparison rejects v2/v3 mismatch. Update versioned trust or comparison consumers only where inspection proves a gap.
- [ ] **Step 6: Run GREEN affected suite and focused compilation.** Run V11/V10/V9 trajectory, analysis comparison, and provenance tests with a new `--basetemp` and report exact counts. Run `python -m py_compile analysis/trajectory.py analysis/periodic_assembly.py tests/test_analysis_v11_sasa_ligand_policy.py`. Do not run archive builders yet.
- [ ] **Step 7: Self-review and report.** Verify no source files outside the scoped set changed, no `True`/status-only path became valid, valid clustered Geometry still runs one fit operation, and error-code evidence is readable. Write the exact test commands/results and any concerns to this plan workspace's `task-1-report.md`.

### Task 2: Final source gate, scientific report and release archives

**Files:**
- Modify: `ANALYSIS_SCIENTIFIC_CORRECTNESS_V11_REPORT.md`
- Modify: `RELEASE_NOTES_v0.6.22.md`
- Modify: `docs/releases/v0.6.22.md`
- Verify/rebuild: `dist/AutoGMX-Source-v0.6.22.zip`, its `.sha256`, `dist/v0.6.22/AutoGMX-Linux-v0.6.22.tar.gz`, its `.sha256`

**Interfaces:**
- Consumes: reviewed Task 1 code, tests and `MULTICHAIN_ANCHOR_POLICY_VERSION` v3.
- Produces: the exact gate result and two verified v0.6.22 source/Linux archives; does not assert runtime validation.

- [ ] **Step 1: Run the complete source test gate after Task 1 review is clean.** From the source root run `python -m pytest -q --basetemp .pytest-v11-anchor-final-full-20260926` and record the entire summary, exit code, warnings, skips, subtests and failures. If any failure appears, fix the cause within Task 1 scope and re-review before repeating the full gate; do not label source PASS from a partial run.
- [ ] **Step 2: Compile and check version identity.** Run `python -m compileall -q analysis app compatibility config configs environment installer packaging runtime server templates tests vendor virtualization workflow` and `python packaging/versioning.py check`. Report any inaccessible historical scratch/cache separately; source syntax or version failures block release.
- [ ] **Step 3: Update source/runtime disclosures.** Answer V11 report questions 8, 9, 10, 28, 29, 36, 37, 40 and 41 consistently with the actual post-fix gate. State what the new spatial check proves and its limitation, exact full-suite counts, and `SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN`. Remove stale PENDING/pre-fix-archive claims from current v0.6.22 release notes only after successful full gate and archive rebuild. Preserve historical v0.6.21 notes.
- [ ] **Step 4: Build both requested archives and checksums.** Run `python packaging/build_release_archives.py --source-only` and `python packaging/build_server_release.py --linux-only --output-dir dist/v0.6.22 --release-version 0.6.22`. Never build a Windows executable without the requested toolchain. Record path, size, SHA-256, manifest count and builder output.
- [ ] **Step 5: Reopen the archives.** Use the source builder's `verify_source_archive(...)` and independent ZIP/TAR inspection. Check unique, relative safe paths; required V11 report/release/spec/plan and changed code/tests; no `.pytest-*`, `__pycache__`, `.pyc`, secrets, local workspace root, or Windows-only Linux paths; Linux launcher/install/doctor scripts keep executable `0755`; each `.sha256` sidecar matches its archive bytes. If release notes must include archive facts, update them, rebuild both once, and reverify final hashes.
- [ ] **Step 6: Record final marker and report.** If and only if the tests, compilation, version and archives pass, record `AUTOGMX_V0622_SOURCE_REGRESSION_PASS` and `SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN`, with exact source and Linux archive hashes in the plan-specific report. Otherwise record an honest blocker and leave archive claims pending.
