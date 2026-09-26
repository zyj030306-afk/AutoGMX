# AutoGMX RMSD V4 — final verification

**Final status: `RMSD_V4_IMPLEMENTED_GROMACS_VERIFICATION_PENDING`**

Source implementation for this specification is complete and tested. The real
GROMACS numerical release gate (spec §3–§12, §73) has **not** been run, because
this host has no GROMACS. Per spec §74 this prevents a `RELEASE_READY` claim.

## 1. What changed in this pass

| Spec item | Change |
|---|---|
| §13–§19 reference identity | New `analysis/rmsd_identity.py`; identity is content-bound and gates reuse |
| §22–§29 TPR identity | TPR content hash recorded; comparison distinguishes TPR references |
| §30–§34 protein fit policy | C-alpha split into explicitly named self-aligned and backbone-aligned metrics; fit/measure atom counts recorded |
| §42–§47 project-open hydration | `ProjectPage.hydrate_analysis_controls()`; called from both project-open paths |
| §54–§55 superseded docs | Old wiring report carries a SUPERSEDED banner |

## 2. Reference identity (§14, §19)

`effective_trajectory_identity()` binds:

```text
schema_version, effective_trajectory_sha256 (file content),
requested_start_ps, requested_end_ps, frame_stride,
pbc_policy, fit_policy
```

`reference_identity()` hashes that payload together with `first_frame_sha256`,
actual first/last frame time, frame count, atom count, serialization version and
the fit/measurement selections. The identity is content-bound: changing the
trajectory *bytes* changes the identity even when every configuration string is
identical.

## 3. Cache policy (§15, §67)

`reusable_reference()` reuses a cached reference only when **all** hold:

1. an identity is recorded and equals the recomputed expected identity;
2. a reference artifact hash is recorded;
3. the artifact on disk still hashes to that recorded value.

Otherwise the reference is regenerated and the RMSD is recomputed. Nothing is
silently reused.

## 4. Verified invalidation

| Change | Result |
|---|---|
| `requested_start_ps` 0 → 50000 | identity differs; end-to-end test with a real TRR confirms different identity and preserved `requested_start_ps` |
| `requested_end_ps` | identity differs |
| `frame_stride` 1 → 10 | identity differs |
| `pbc_policy` | identity differs |
| `fit_policy` | identity differs |
| trajectory content | identity differs |
| same inputs re-run | identical manifest returned, artifact mtime unchanged (reused, not regenerated) |
| artifact bytes tampered | not reusable |
| no recorded hash | not reusable |

## 5. TPR reference identity (§23–§28)

The TPR branch records `tpr_sha256` (file content — **not** the path),
`reference_structure_identity`, and the fit/measurement selection names. An
unreadable TPR yields `tpr-reference-identity-unknown` rather than a fabricated
identity.

Comparison behaviour:

| Case | Behaviour |
|---|---|
| first-frame vs TPR | blocked: `RMSD_REFERENCE_POLICY_MISMATCH` |
| first-frame vs first-frame | allowed, warned dataset-local |
| TPR same hash vs TPR same hash | common reference allowed, no mismatch warning |
| TPR hash A vs TPR hash B | warned `TPR_REFERENCE_IDENTITY_MISMATCH`; no common-reference aggregate |
| TPR without hash (either side) | warned `tpr_reference_identity_unknown`; descriptive only |
| no policy evidence at all | `legacy_unknown`; descriptive only |

## 6. Protein RMSD fit policy (§30–§34)

**Audited:** historically C-alpha RMSD fitted *and* measured C-alpha. Per §32
that was **not** changed silently.

| Metric | fit | measure |
|---|---|---|
| `receptor_backbone` | Backbone | Backbone |
| `complex` | Backbone | Complex |
| `protein_calpha_self_aligned` | C-alpha | C-alpha (legacy definition, preserved) |
| `protein_calpha_backbone_aligned` | Backbone | C-alpha (orientation now matches backbone RMSD) |

The ambiguous bare `protein_calpha` output name is gone, so the two definitions
can never be confused (§33). Captions read
`Cα RMSD（自身拟合，旧版定义）` and `Cα RMSD（主链拟合）`. All RMSD provenance
records `fit_selection_name`, `measurement_selection_name` and both atom counts
(§34).

## 7. Ligand RMSD (§35–§41)

Default remains **protein-aligned ligand heavy-atom RMSD**: fit = Backbone,
measure = the ligand's heavy-atom group, reference = ligand coordinates in
effective frame[0], and **no** ligand self-fit. Heavy-atom groups
(`Ligand_*_Heavy`) are derived alongside the all-atom groups, and `*_Heavy`
groups are excluded from ligand enumeration so they are never analysed as extra
ligands. Existing 3 Å translation → 0.300000 nm regression still passes.

## 8. Project-open / restart / standalone (§42–§47)

`hydrate_analysis_controls()` restores the policy from the loaded config in both
`_restart_existing_project` and `_start_resumed_project`, with signals blocked so
hydration cannot itself trigger a write. Verified:

| Stored config | GUI after open |
|---|---|
| `tpr` | `tpr` |
| `first_analyzed_frame` | `first_analyzed_frame` |
| absent (legacy) | `first_analyzed_frame` (execution default) |
| unrecognised e.g. `tpr_legacy` | surfaced visibly as `未识别：tpr_legacy`, and re-saved unchanged |

Changing an unrelated setting (e.g. replicas) and saving preserves the stored
policy — the §45 accidental-overwrite guard — for both `tpr` and
`first_analyzed_frame`.

## 9. Failure semantics (§50–§53)

Fail-closed, unchanged: a first-frame reference failure raises
`RMSD_REFERENCE_GENERATION_FAILED` / `RMSD_REFERENCE_IDENTITY_MISMATCH` and the
run stops. There is no fallback to the TPR reference and the user's config is
never rewritten.

## 10. Non-regression (§62–§64)

- Search for `rmsd[0] = 0`, `values[0] = 0`, `values -= values[0]`,
  `rmsd -= rmsd[0]`: **no matches**.
- No global `-s` replacement: `gyrate`, `sasa`, `hbond`, `covar`, `mindist`
  still use `-s tpr`; `mdmat` deliberately keeps `analysis_reference` because it
  cannot disable topology-based reconstruction. RMSF keeps `analysis_reference`
  with `-nofit`.

## 11. Test results

| Suite | Result |
|---|---|
| RMSD identity, comparison policy, project-open hydration, protein fit policy, reference-mode GUI/wiring/low-level, first-frame engine + GROMACS harness, effective-frame capture, ligand heavy atoms, FEL/PCA, figures, raw plot, preprocess | **122 passed, 1 skipped** |
| Analysis provenance / report trust / consistency / artifact manifest / upgrade / comparison plotting+reporting+colour GUI | **213 passed, 8 skipped** |
| Earlier in this pass: heavy atoms / FEL / PCA / figures / engine / multimer | 141 passed, 1 skipped |
| `py_compile` on all changed modules | clean |

Skips: GROMACS absent (1), host denies symlink creation (8). None counted as a pass.

## 12. Answers to the required report (§79)

1–9. **Not measured** — no GROMACS executable on this host (only test stubs
under `D:\gromacs\*\.pytest-*\`). Executable, version, fixtures, same-frame
floors and derived tolerance are all pending.
10. No Python-vs-GROMACS difference is claimed either way.
11. Identity fields: see §2 above.
12. Reuse is refused when identity differs, when no identity/hash is recorded,
    or when the artifact bytes no longer match.
13. Window change → different identity, verified end-to-end.
14. Sampling change → different identity, verified.
15. PBC/fit change → different identity, verified.
16. TPR identity = SHA-256 of the TPR file content.
17. Two TPRs are distinguished by content hash; differing hashes raise
    `TPR_REFERENCE_IDENTITY_MISMATCH`.
18. TPR without a recorded hash → `tpr_reference_identity_unknown`, descriptive
    comparison only.
19. Backbone RMSD: fit Backbone, measure Backbone.
20. C-alpha RMSD: two explicit metrics — self-aligned (fit C-alpha) and
    backbone-aligned (fit Backbone); both measure C-alpha.
21. The historical C-alpha scientific definition is **not** changed; it is
    preserved under an explicit name and a second variant was added.
22. No migration needed: no existing output name changed meaning.
23. Ligand default group is heavy atoms.
24. Verified by the derived `*_Heavy` group excluding `H`/`HA`/`1HG1`/`HZ3`
    style names, with the atom count recorded in provenance.
25. Ligand RMSD: fit Backbone, measure ligand heavy atoms.
26. Ligand self-fit remains forbidden by default.
27. Project open calls `hydrate_analysis_controls()`.
28. Saving an unrelated setting preserves the stored policy (tested both ways).
29. Restart path: `rmsd_reference_mode` is in `RESTART_FIELDS`.
30. Standalone path: `normalize_rmsd_reference_mode()`, same default and errors.
31. Historical results: proven TPR → `tpr`, proven first-frame →
    `first_analyzed_frame`, insufficient evidence → `legacy_unknown`.
32. RMSF/Rg/SASA unchanged.
33. Old wiring report carries a SUPERSEDED banner pointing here.
34–36. **Windows build, packaged MDAnalysis smoke test and installer
    smoke-test: not performed in this pass.**
37. Test results in §11.
38. Remaining limitations in §13.

## 13. Remaining limitations

1. **Real GROMACS equivalence unmeasured** — the release gate. Run
   `tests/test_first_frame_rmsd_gromacs_equivalence.py` on a machine with `gmx`
   and real TPR/XTC fixtures; it measures the same-frame floor, derives the
   tolerance from it, compares all four error statistics and writes
   `rmsd_numerical_baseline.json`.
2. **Windows installer / release ZIP not rebuilt** in this pass, and the
   packaged MDAnalysis backend has not been smoke-tested inside the frozen EXE.
3. Reference identity is enforced inside `capture_effective_first_frame`. The
   result-level binding (a saved RMSD result declaring which reference identity
   produced it) is recorded but not yet a hard gate on result reuse (§48–§49).
4. Heavy-atom detection is name-convention based, because `.gro` has no element
   column.
5. Catalytic geometry (§39–§46 of the earlier enzyme spec), protein-intramolecular
   H-bond series, joint PCA and DSSP remain unimplemented.
