# Cross-tree comparison provenance repair report

**Scope:** AutoGMX v0.6.27 repair of standalone provenance finalization for
scientific inputs stored outside a dataset output tree.

**Evidence labels:** `ARCHIVE` means observed in the supplied `any.rar`;
`SOURCE` means inspected implementation; `TEST` means automated synthetic
fixture; `USER VALIDATION` means the real Windows/GROMACS workload, which has
not been run in this session.

## Final report contract

| # | Question | Evidence-backed answer |
| ---: | --- | --- |
| 1 | Why did the real comparison not start? | `ARCHIVE`: both batch items failed during finalization with `ValueError: Path is outside provenance root`; no trusted publication was available. |
| 2 | Did `ComparisonEngine` actually begin in the archived run? | No comparison output was present in the archive, and the batch summary recorded zero successes. This is consistent with the engine not starting, but the archive does not record whether auto-compare was enabled, so the real-run start state is not independently provable. `TEST`: the engine did execute in synthetic automatic/manual fixtures. |
| 3 | Why was `output_dir.parent` wrong? | It made the parent of the generated-output directory the single provenance root for all roles. Inputs in sibling `wt/` or `M5/` trees still resolved outside that root. |
| 4 | Does `normalize_relative_path` still reject root escapes? | Yes. It was not weakened; generated trajectory and artifact containment still use strict root checks. `TEST`: provenance and artifact-manifest suites passed; Windows symlink-specific cases were skipped where symlink privilege was unavailable. |
| 5 | Is `ArtifactManifestWriter` containment preserved? | Yes. No artifact-root relaxation or schema change was made. Traversal remains rejected by existing `_safe_path`/writer checks and regression tests. |
| 6 | How are external scientific inputs represented? | Run-provenance schema 2 records `path_scope: external_input`, a sanitized basename hint, exact byte size, and full SHA-256; no absolute/drive path is serialized. |
| 7 | Can `input_structure` be external? | Yes, when it is supplied as that scientific-input role. |
| 8 | Can `tpr` be external? | Yes, with exact SHA-256 and size retained. |
| 9 | Can the source trajectory be external? | Yes, with exact SHA-256 and size retained. |
| 10 | What is the `analysis_trajectory` path policy? | It must remain inside the publication root; an external scope is rejected. Standalone now uses `root=output_dir`. |
| 11 | Does an absolute path enter `run_id`? | No. Paths and logical hints are not inputs to `build_run_id()`. |
| 12 | Does a drive letter enter `run_id`? | No. Drive paths are not serialized as provenance identity and are not inputs to `build_run_id()`. |
| 13 | Is exact SHA-256 retained? | Yes. Full-file hashing remains through the existing `hash_file_sha256` / `exact_sha256` implementation; input size is recorded too. |
| 14 | Does relocation of same-content inputs preserve identity? | Yes. `TEST`: relocating the same TPR/source/analysis bytes across directories preserved `run_id`. |
| 15 | Does changed content at the same input path change identity? | Yes for TPR, which participates in the existing run-identity contract. `TEST`: changing its bytes at the same external path changed `run_id`. |
| 16 | Are legacy `FileProvenance` records readable? | Yes. A schema-1 record without `path_scope` defaults to `root`; schema-1 records with external scope are rejected. Existing v1 loading tests passed. |
| 17 | Did provenance schema change? | Yes. New run provenance is schema 2; schema-1 run provenance remains readable. Artifact-manifest schema and numerical result-registry schema remain version 1. |
| 18 | Is pipeline provenance behavior preserved? | Yes. The pipeline caller continues to use its existing project root; pipeline trust/provenance regression tests passed. |
| 19 | Does the standalone sibling-tree fixture pass? | Yes. `TEST`: GRO/TPR/source XTC under `project/wt/06_em`, output under `project/any/...`; trusted run manifest, artifact manifest, result registry, and loader verification passed. GROMACS commands were simulated. |
| 20 | Does the cross-dataset batch fixture pass? | Yes. `TEST`: Reference and two Comparators were independently published from `ref/`, `wt/`, and `M5/` trees into separate `any/` output folders; the completed GUI batch snapshot carried their successful statuses. |
| 21 | Was a Comparator marked `SUCCEEDED`? | Yes, in the synthetic completed batch state, after its standalone trusted publication verified. This is not a claim about the archived real run. |
| 22 | Did automatic comparison actually start? | `TEST`: the GUI finalize/queued-launch seam passed the frozen request and dataset map to the worker constructor; the actual `ComparisonWorker` and `ComparisonEngine` were then run synchronously with those captured values and wrote a comparison summary. This did not use a native background Qt thread or a real GROMACS workload. |
| 23 | Does manual comparison still run? | `TEST`: the same `ComparisonEngine.run()` path succeeded against the trusted publications with a separate manual destination. The manual button interaction itself was not automated. |
| 24 | Is a missing metric still degraded per metric? | Yes. RMSD/RMSF absent from one comparator returned `missing_comparator` for that metric while available metrics still compared successfully. |
| 25 | Are scientific compatibility gates preserved? | Yes. The compatibility implementation was not changed; existing comparison compatibility/trust tests passed. |
| 26 | Can old failed-run command checkpoints be reused? | `TEST`: a simulated publication failure after numerical commands was followed by zero new command launches and verified checkpoint hits before successful publication. `ARCHIVE`: 26 checkpoint metadata files per dataset were present, but the source inputs were absent, so those exact user checkpoints were not validated or claimed reused. |
| 27 | Did existing comparison/provenance/artifact tests pass? | Yes. The focused set had 316 passed, 4 skipped, 0 failed. The final full suite also covered those tests. Focused skips were Windows symlink-permission cases; 76 MDAnalysis `XTCReader.__del__` warnings came from synthetic test trajectory bytes. |
| 28 | Did full pytest have zero failures? | Yes. The final run returned exit code 0: 4055 passed, 33 skipped, 2 xfailed, 0 failed, and 12 subtests passed (19m03s). The skips include unavailable Windows symlink privilege, POSIX-only checks, and real GROMACS checks unavailable on this machine. |
| 29 | Did `compileall` pass? | Yes. `python -m compileall -q .` returned exit code 0. It printed `Can't list` for two ignored old pytest directories; separately, all 598 Git-tracked Python files were syntax-compiled successfully. |
| 30 | Was the real Windows/GROMACS workload validated? | No. `USER_VALIDATION_REQUIRED`; no real `gmx` workload was run. Do not label this `FULL_RUNTIME_VALIDATED`. |

## Implementation and safety boundary

- Standalone provenance root is the output directory.
- Only scientific-input roles may use explicit external-input scope.
- Generated trajectory and artifact paths remain output-root-contained.
- Schema-1 run provenance remains readable without rewriting it during load.
- Pipeline root behavior, run identity inputs, scientific algorithms, GROMACS
  commands, metrics, PBC, sampling, and compatibility policy are unchanged.
- The trusted loader now accepts run-provenance schema 1 or 2 while preserving
  the schema-1 numerical results snapshot contract.
- The final full-suite audit also closed pre-existing checkpoint regressions:
  exact checkpoint hits avoid a history scan, same-version legacy markers are
  preserved byte-for-byte, and verified cross-version records retain their
  original diagnostics when migrated. Test fixtures for generated multimer
  trajectories and the wheel-safe VMD control were brought into line with
  their current production contracts; the source scan excludes ignored
  `.superpowers` test scratch files.

## Release gates

```text
focused source gate: PASS (316 passed, 4 skipped)
full pytest: PASS (4055 passed, 33 skipped, 2 xfailed, 0 failed)
compileall: PASS (exit 0; 598 tracked Python files also compiled)
COMPARISON_PROVENANCE_SOURCE_GATE: PASS
COMPARISON_RUNTIME_VALIDATION_GATE: USER_VALIDATION_REQUIRED
```
