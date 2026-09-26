# AutoGMX v0.6.19

## Analysis scientific correctness V8

- Replaced circular first-frame RMSD tolerance scaling with an independent float64 forward-error bound and structured calibration evidence. GROMACS curve equivalence uses a separate independently calibrated fixture; the runtime comparison is not inferred from unit tests.
- Resolve the GROMACS scientific backend fingerprint before integrated resume. Backend/version changes invalidate reuse; host, GPU, scheduler, and thread resources are not scientific identity.
- Parse `gmx energy` summary units from stdout, normalize exact energy-term aliases, and distinguish EDR statistics from XVG approximations.
- Compute split-half PCA overlap from the first/second-half `gmx covar` TRR eigenvector sets using canonical-subspace SVD. Cross-check against native `gmx anaeig -over` at its three-decimal print resolution. Projection orientation remains explicitly heuristic; incomparable replica bases report insufficient data.
- Resolve each analysis command before execution and use the same immutable argv for execution and provenance. H-bond defaults/geometry and fallback attempts are recorded; semantic fallback remains SUSPECT.
- Preserve the TPR/GRO PBC reference-role separation in viewer processing, content-based scientific input identity, relocatable cache validation, and thread-count-independent numerical cache compatibility.
- Mark the V8 PCA overlap algorithm and exact-command contract in scientific cache identity; v0.6.18 derived numeric caches remain auditable but require recomputation before trusted v0.6.19 reuse.
- Keep release-version synchronization atomic across transient Windows file locks with bounded retries for replacement/rollback.
- Keep release-version synchronization atomic across transient Windows file locks with bounded retries for replacement/rollback.

## Verification boundary

`SOURCE_REGRESSION_GATE` and `SCIENTIFIC_RUNTIME_VALIDATION_GATE` are reported separately in [the V8 report](ANALYSIS_SCIENTIFIC_CORRECTNESS_V8_REPORT.md). This host has no real GROMACS executable, so GROMACS 2020.3, modern GROMACS, full RMSD equivalence, and real-tool PBC/H-bond/Gyrate/PCA/energy checks remain `NOT RUN`. No mock test is presented as runtime validation.

Final source regression: **3633 passed, 33 skipped, 12 subtests passed**; full compile, release identity, source manifest and Linux archive integrity checks passed. The v0.6.19 source and Linux archives have SHA-256 sidecars. The exact verification boundary and reanalysis policy are in the V8 report.

```text
SOURCE_REGRESSION_GATE = PASS
SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN
AUTOGMX_V0619_SOURCE_REGRESSION_PASS
```

Historical v0.6.18 release notes remain unchanged. See [docs/releases/v0.6.19.md](docs/releases/v0.6.19.md) for the final gate and artifact record.
