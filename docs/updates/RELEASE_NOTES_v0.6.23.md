# AutoGMX v0.6.23 — Analysis Scientific Correctness V12

## Scientific changes

- A single canonical `PER_FRAME_NEAREST_IMAGE_ASSEMBLY` identity now follows complex-context SASA through planning, realized evidence, observable digests, provenance, cache definitions and comparison identity. Human-readable mapping and assembly policy remain separate fields.
- SASA is validated as a per-frame spatial observable, so one valid frame can produce valid SASA evidence. Temporal continuity remains not applicable to SASA and continues to be required only for genuinely temporal ligand observables.
- Geometry metrics retain machine role `geometry`; their provenance separates trajectory definition from fit definition and reports no fit when no metric-specific fit ran. Aligned RMSD/PCA provenance remains fitted and separate.
- Distance and H-bond comparison compatibility now depends on effective scientific definitions and backend semantics, not metric names alone or raw GROMACS version alone. Unknown/unprobed H-bond backend identity fails closed.
- SASA trust aggregation propagates invalid and unknown validation states instead of promoting them to valid. The V12 implementation generation creates an intentional cache identity boundary; that cache invalidation is not evidence that prior numerical results were scientifically wrong.

## Validation status

- Final version-synchronized full suite: **3,799 passed, 33 skipped, 86 warnings, 12 subtests passed, 0 failed** in 3543.36 seconds. The focused V12/comparison/release-contract set passed with 370 passed, 2 skipped and 0 failed; the Analysis suite passed with 873 passed and 13 skipped. Named-source compilation and version consistency passed.
- Test-history disclosure: an earlier full run had a non-reproducing checkpoint `os.replace` permission error and a README/release-contract mismatch; after correction, the pre-release full rerun passed. The first final-version run had one unrelated Tcl simulator `TclError`; the exact test and full file passed separately, and an unchanged full rerun passed with zero failures.
- `SOURCE_REGRESSION_GATE`: **PASS** (`AUTOGMX_V0623_SOURCE_REGRESSION_PASS`). The source ZIP manifest contains 955 files (956 entries including the manifest); the Linux TAR.GZ contains 806 unique entries and preserves `server/install_server.sh` as mode `0755`. SHA-256 sidecars matched. A clean source-ZIP extraction passed 160 focused tests with 2 Windows-specific skips.
- `SCIENTIFIC_RUNTIME_VALIDATION_GATE`: **USER_VALIDATION_REQUIRED / NOT RUN**. No real GROMACS 2020.3 or modern runtime validation was executed or simulated. See [the manual checklist](../../REAL_GROMACS_VALIDATION_CHECKLIST.md).

The original V12 package is source-qualified; this does not certify real GROMACS runtime behavior. Historical v0.6.22 scientific claims remain unchanged; link paths were adjusted during the [2026-09-27 repository documentation update](2026-09-27-repository-documentation-update.md).
