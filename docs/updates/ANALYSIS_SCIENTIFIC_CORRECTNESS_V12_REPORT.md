# AutoGMX v0.6.23 — Analysis Scientific Correctness V12 Report

## Scope and source-level evidence

V12 closes machine-identity, provenance, single-frame SASA, comparison-compatibility and trust gaps. It preserves the existing per-frame SASA assembly, triclinic minimum-image primitive, multichain receptor partition, temporal ligand imaging, RMSD/PCA algorithms and checkpoint framework. No real GROMACS execution was performed or simulated.

The final version-synchronized full suite passed with **3,799 passed, 33 skipped, 86 warnings, 12 subtests passed and 0 failed** in 3543.36 seconds. The pre-release full suite had also passed with 3,799 passed and 0 failed in 3272.01 seconds. The complete Analysis suite passed with 873 passed, 13 skipped and 0 failed; the final focused V12/comparison/release-contract set passed with 370 passed, 2 skipped and 0 failed. Named-source `compileall` and the 0.6.23 version-consistency check passed. The source archive manifest verified 955 files (956 ZIP entries including the manifest); the Linux TAR.GZ verified 806 unique entries and `server/install_server.sh` mode `0755`. The clean-extracted source archive passed 160 focused V12/Analysis/release tests with 2 Windows-specific skips. Final rebuilt archive checks are repeated after this report update.

## Required contract answers

1. **Canonical SASA image identity:** `PER_FRAME_NEAREST_IMAGE_ASSEMBLY`, exported as `SASA_IMAGE_POLICY_ID` from `analysis/scientific_identity.py`.
2. **Identity propagation:** Yes. Planned and realized definitions, structured trajectory evidence, observable definitions/digests, provenance, cache payloads and comparison identity use or resolve to the same canonical identity. Tests exercise this cross-layer contract.
3. **Old temporal SASA identity:** No active scientific runtime code uses the old frame-continuous SASA identity. Historical notes may retain it; the legacy identifier remains in incompatibility regression data where needed.
4. **Single-frame SASA:** Yes. One frame is valid spatial evidence when membership, per-frame assembly and final-coordinate compactness evidence validate.
5. **Temporal gate:** SASA no longer depends on temporal continuity. Its continuity state is `NOT_APPLICABLE`; ligand temporal observables retain their own continuity requirements.
6. **SASA validator evidence:** `validate_sasa_frame_evidence` checks canonical role/policy/reference, supported assembly type, valid component topology and partition, frame count and time axis (`SINGLE_FRAME` or strictly increasing), finite box/time evidence, complete per-frame component mappings and ambiguity-free nearest-image evidence. `SASASurfaceCompactnessValidator` separately reopens and validates final coordinates.
7. **Geometry role:** Machine trajectory role remains `geometry` for distance, contacts, H-bond, secondary structure/DSSP and residue-contact matrix/mdmat.
8. **Geometry fit provenance:** Those five metric families record `fit_applied=false`, `fit_group=null` and `fit_reference=null` when no metric-specific fit ran.
9. **Trajectory versus fit:** Yes. `trajectory_definition` describes role and trajectory semantics; the separate `fit` object describes only actual fitting.
10. **Implementation generation:** `v0.6.23-analysis-scientific-correctness-v12`.
11. **Canonical generation import:** Pipeline and standalone cache signatures import the same `ANALYSIS_IMPLEMENTATION_GENERATION` constant.
12. **Cache boundary:** Yes. The global generation change intentionally allows a one-time broad cache miss/reset for identities that include it.
13. **Cache versus numerical validity:** They are explicitly distinct. `CACHE_INVALIDATED_BY_IMPLEMENTATION_GENERATION` does not mean `NUMERICAL_RESULT_SCIENTIFICALLY_WRONG`.
14. **SASA comparison identity:** Yes. Complex-context identity contains `image_policy_id`, component image reference, assembly and compactness policies, role, surface identity, probe/ndots and measurement-PBC semantics. Isolated-ligand SASA correctly marks complex assembly fields not applicable.
15. **Legacy versus current SASA:** The old frame-continuous policy and current per-frame policy are comparison-incompatible; the gate fails closed unless all policy evidence agrees with the canonical ID.
16. **Distance identity:** Implemented as `_distance_scientific_identity()` and consumed by the comparison compatibility gate.
17. **Distance observable distinctions:** COM, COG, atom-pair and minimum-atom-pair measurements are distinct and include center/mass semantics, selections, trajectory role, measurement PBC/minimum-image/rmpbc ownership and backend family.
18. **H-bond identity:** Implemented as `_hbond_scientific_identity()` and consumed by the comparison compatibility gate.
19. **Legacy/modern H-bond:** Compatibility requires a recognized, matching backend semantic family and matching effective cutoffs, angle convention, donor/acceptor rules, merge policy, selection, PBC and trajectory/reconstruction semantics. Unknown or unprobed family fails closed.
20. **Raw GROMACS version:** Version is provenance evidence, not the sole compatibility criterion; it is excluded from effective identity when semantics match.
21. **SASA trust precedence:** Fail-closed severity is `INVALID/FAILED/BLOCKED > SUSPECT/WARNING/LEGACY_UNVERIFIED > VALID/SUCCESS/PASS`; produced results with invalid scientific validation aggregate to invalid.
22. **Unknown validation state:** Missing, malformed or unrecognized critical validation state fails closed as `INVALID`.
23. **Final full pytest:** Version-synchronized final source tree: **3,799 passed, 33 skipped, 12 subtests passed, 0 failed** in 3543.36 seconds.
24. **Compileall:** Named-source compile passed. The earlier `compileall -q .` also exited 0 but noted two historical pytest-cache directories it could not enumerate; the named-source compile is the clean evidence.
25. **Clean extracted archive qualification:** Yes. A clean extraction of the source ZIP passed 160 focused V12/Analysis/release tests with 2 Windows-specific skips. The Linux TAR.GZ was reopened and its entry safety, versioned paths, checksum and executable mode were verified.
26. **v0.6.22 stale results:** Complex SASA used the already-established per-frame numeric algorithm, so the defect was stale/missing machine identity rather than proof its numbers were wrong. Geometry metrics already ran on geometry trajectories; incorrect fit provenance calls for provenance/report regeneration, not automatic numerical reanalysis. Case-specific data errors remain possible and are not ruled out here.
27. **Intentionally invalidated cache scope:** Cache/resume identities that include the global implementation generation may miss after the bump. No per-observable generation refactor was added.
28. **`SOURCE_REGRESSION_GATE`:** **PASS** (`AUTOGMX_V0623_SOURCE_REGRESSION_PASS`). Focused tests, the Analysis suite, version-synchronized full suite, named-source compile, version consistency, source manifest, both archive checksums, Linux archive entry/mode checks and clean-extracted source qualification passed.
29. **`SCIENTIFIC_RUNTIME_VALIDATION_GATE`:** `USER_VALIDATION_REQUIRED / NOT RUN`. Real GROMACS 2020.3 and modern behavior must be validated by the user using the checklist.

## Test history disclosure

An earlier full-suite attempt ended with two failures: a Windows checkpoint marker `os.replace` permission error (the exact test passed in isolation) and a README/release-version contract mismatch. The README was restored to the then-current release contract, the exact documentation test passed in isolation, and the subsequent complete pre-release rerun passed with zero failures. On the first version-synchronized full run, one unrelated VMD/Tcl simulator test raised a bare `TclError`; that exact test passed in isolation, its complete file passed (38 passed), and the unchanged complete rerun passed with zero failures. These transient environment-sensitive failures are disclosed rather than erased; neither test's implementation was changed by V12.

Do not use `AUTOGMX_V0623_ANALYSIS_FULLY_RUNTIME_VALIDATED`; the source gate does not replace user-run GROMACS validation.
