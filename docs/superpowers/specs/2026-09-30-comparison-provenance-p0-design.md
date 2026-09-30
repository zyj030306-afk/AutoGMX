# Comparison Provenance P0 Repair — Design

## Goal

Allow trustworthy scientific inputs to live outside a dataset's output tree, including in sibling dataset folders, without weakening containment for generated analysis artifacts or changing numerical scientific identity. A successful standalone publication must remain eligible for the existing batch and comparison gates.

## Source evidence

The current `analysis.provenance.normalize_relative_path` resolves every path and rejects it unless it is beneath one root. `build_run_provenance` uses the same helper for `input_structure`, `tpr`, `source_trajectory`, and `analysis_trajectory`. Standalone publication passes `root=output_dir.parent`; therefore an input such as `project/wt/06_em/em.gro` is rejected when generated output is `project/any/13_em-603b397b/`. A synthetic fixture with that sibling layout reproduces `ValueError: Path is outside provenance root`.

The artifact boundary is separately enforced: `analysis.artifact_manifest._safe_path` and `ArtifactManifestWriter.register_file` validate generated files against the manifest's output root using `normalize_relative_path`. These checks must remain strict. The pipeline caller uses its project root for project-contained inputs and must retain that behavior.

`build_run_id` currently depends on full SHA-256 values for the TPR, source trajectory, and analysis trajectory plus time range, atom count, and object-registry digest; it does not consume file paths, timestamps, or output names. This identity contract remains unchanged.

The user-provided `any.rar` corroborates the failure on a real run: the Comparator failure log reports 83.1% progress and the exact outside-root exception for `wt/06_em/em.gro`; the batch summary records both datasets as failed (zero succeeded) with provenance-path messages, with generated outputs under sibling `any/` directories. The archive contains no Reference/Comparator result publication or comparison result files, consistent with the comparison not reaching publication; the batch summary does not preserve whether auto-compare was enabled, so that detail is not independently established by this bundle. The archive has 26 command-checkpoint metadata files per dataset, each with output fingerprints; these are candidates for reuse, not proof that the current trust validator will accept them. The same log also records a one-frame GROMACS clustering process failure, which is independent of the terminal provenance exception and remains a follow-up item.

## Design

Treat the `root` argument to `build_run_provenance` as the publication/output containment root. Define file provenance by semantic role:

- `input_structure`, `tpr`, and `source_trajectory` are scientific inputs. They may resolve inside or outside the publication root. Each is fully read and validated, and its provenance retains exact SHA-256 and byte size. A path inside the publication root may retain its root-relative path. An outside path is represented only by an explicit external-input scope and a sanitized logical hint (basename in its role field); absolute paths, drive letters, and ancestry are not serialized.
- `analysis_trajectory` is a generated analysis artifact and must resolve inside the publication root. Escapes, symlink escapes, missing/unreadable files, hashing failures, and files that change during identity capture fail closed.

Represent this distinction explicitly in `FileProvenance`, with backward-compatible defaults for old records. New run-provenance serialization uses a new run-provenance schema version. A legacy record without scope is interpreted as root-scoped; existing v0.6.25/0.6.26 manifests remain readable and their content/digests are not rewritten during loading. The artifact-manifest schema and generated-artifact records do not gain external-path semantics.

Standalone passes its output directory as the publication root. Pipeline provenance continues to use its existing project root. No global common-ancestor or drive-root computation is introduced. No input file is copied or linked into the output tree. The existing exact-SHA implementation and any established run-scoped identity reuse remain the hashing source.

When publication succeeds and batch datasets are trusted/succeeded, existing auto-comparison logic may start. A failed/invalid publication remains ineligible; no exception is swallowed and no trust gate is bypassed. Manual comparison and per-metric compatibility/degradation behavior continue to use the current trusted-publication loader and comparison engine.

## Scope boundaries

Do not change `normalize_relative_path`, artifact `_safe_path`/writer containment, result definitions, GROMACS commands, sampling, numerical outputs, scientific compatibility policies, or `ANALYSIS_IMPLEMENTATION_GENERATION`. Do not add absolute paths to run identity or public trust manifests. Do not couple one-frame analysis, missing energy terms, gyrate-group selection, or hydrogen-bond capability issues to this fix; record these separately.

## Validation contract

Tests cover external input structure, TPR, and source trajectory; output-root-contained generated analysis trajectory; sibling-tree standalone publication; reference and comparator datasets from different trees; batch success and actual comparison scheduling; old schema loading; path-independent identity under relocation; changed-content identity; missing/changed external input failure; retained artifact traversal and symlink rejection; pipeline in-project provenance; manual comparison; and reuse of valid numerical checkpoints after a prior publication failure. Focused trust/provenance/comparison tests, the full pytest suite, and `compileall` are release gates. Real Windows workload behavior remains `USER_VALIDATION_REQUIRED` unless actually observed.

## Evidence documents

Place the pre-repair audit, unrelated follow-up findings, and final report in `docs/updates/` to keep repository audits and reports consolidated. The pre-repair audit must cite current source and an executable regression reproduction; the follow-up file records the independent one-frame, gyrate, energy-term, and H-bond observations without implementing them.
