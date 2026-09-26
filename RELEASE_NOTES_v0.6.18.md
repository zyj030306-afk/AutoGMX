# AutoGMX v0.6.18

## Analysis scientific-correctness remaining closure

AutoGMX v0.6.18 closes the remaining Analysis identity and trust gaps while preserving the v0.6.17 architecture and historical release records.

- Integrated project resume now computes the planned scientific definition before adopting an old analysis summary. Scientific changes are cache misses; presentation-only changes can reuse compatible numeric outputs.
- Planned and realized analysis definitions are persisted separately, including input hashes, effective trajectory/reference roles, timestamps, sampling, command flags, GROMACS capabilities, and resolved observable semantics.
- Monomer PBC provenance now distinguishes the effective nojump coordinate reference from the TPR molecule-definition source used for `-pbc mol`.
- First-frame RMSD carries an explicit numerical-floor calibration record and rejects an invalid baseline without subtracting the first value.
- GROMACS boolean capability parsing understands official `-[no]fit`, `-[no]mwa`, `-[no]pbc`, and `-[no]rmpbc` declarations. PCA covariance and projection fitting ownership are recorded separately; `anaeig` is not given a synthetic `-nofit`.
- PCA convergence diagnostics now include cosine content, split-half/replica subspace overlap, occupancy and effective sampling, with confidence propagated to FEL interpretation.
- Thermodynamic reports distinguish parsed `gmx energy` EDR statistics from descriptive Python XVG statistics.
- Modern and legacy Gyrate command semantics are dispatched separately and recorded.
- Contact atom-basis fallback, SASA probe/ndots settings, and clustering pairwise RMSD semantics are explicit and trust-gated.
- Windows publication writes tolerate short-lived file locks while preserving atomic rollback semantics.

### Verification boundary

This source-only Windows environment does not contain GROMACS executables. Real GROMACS 2020.3, modern GROMACS, and full-series `gmx rms` equivalence are therefore reported as `NOT RUN`, never as mock PASS. See [ANALYSIS_SCIENTIFIC_CORRECTNESS_V7_REPORT.md](../ANALYSIS_SCIENTIFIC_CORRECTNESS_V7_REPORT.md) for the complete question matrix and recomputation policy.

The full project regression completed with 3584 passed, 33 skipped, and 12 subtests passed. Source compilation and version synchronization passed. The v0.6.18 source ZIP and Linux TAR.GZ were reopened and checked for manifest/version, paths, executable modes, and SHA-256 sidecars.

### Historical compatibility

The v0.6.15, v0.6.16, and v0.6.17 release records are retained unchanged. Cached numerical results made under an older or incomplete scientific definition are retained only as lineage/audit artifacts and must be recomputed before deterministic interpretation.
