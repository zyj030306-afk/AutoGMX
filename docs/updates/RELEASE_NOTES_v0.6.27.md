# AutoGMX v0.6.27 — Combined V15.1/V16/V16.1/V17 release notes

The release includes wheel-safe native Qt parameter controls, verified
cross-session analysis continuation, external scientific-input provenance for
comparison, and selected-interval trajectory capability decisions. The
requested analysis selection is preserved separately from the realized
selection, including machine-readable status, reason, frame count and
trajectory role.

The VMD residue-focus state writer now retries a transient Windows sharing
denial during atomic replacement. A persistent denial still raises without
overwriting the previous state; synthetic fault-injection tests cover both
paths.

For one selected frame, AutoGMX offers static SASA, Rg, distance, contact,
H-bond count and other supported structural measurements without presenting
them as dynamic averages or stability evidence. It does not run RMSF, PCA,
DCCM, clustering, FEL/basins or animation, and it suppresses a first-frame
self-reference RMSD. A TPR-reference RMSD remains possible as a one-frame
structural deviation. Effective aligned, geometry, SASA, receptor-relative
ligand and heavy trajectory evidence is checked after materialization; the
receptor-relative ligand RMSD/RMSF commands have an additional role-level
guard.

Single finite points render as markers with `n=1` annotation. No finite
points produce no ordinary scientific chart. Source XVG and one-row CSV data
remain unchanged. Snapshot result reports have no temporal SD, trend,
occupancy, stability or convergence conclusion. Comparison keeps
not-applicable metrics at metric level and refuses snapshot-versus-trajectory
mean comparisons. Unknown legacy temporal identity is not guessed.

See the [release record](v0.6.27.md), [pre-repair audit](TRAJECTORY_CAPABILITY_V17_PRE_REPAIR_AUDIT.md),
[V17 validation report](TRAJECTORY_CAPABILITY_V17_REPORT.md),
[plotting report](SINGLE_FRAME_PLOTTING_V17_REPORT.md),
[wheel safety report](GUI_WHEEL_SAFETY_V15_REPORT.md),
[persistent-resume audit](ANALYSIS_RESUME_V16_PRE_REPAIR_AUDIT.md), and
[provenance report](COMPARISON_PROVENANCE_V16_REPORT.md).

The generation is `v0.6.27-trajectory-capability-v17`. Source tests and archive
integrity cannot substitute for a real Windows/GROMACS EM run or a production
multi-frame MD regression; both remain `USER_VALIDATION_REQUIRED`.
