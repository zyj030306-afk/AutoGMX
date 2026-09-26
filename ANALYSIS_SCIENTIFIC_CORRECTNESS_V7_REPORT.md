# AutoGMX v0.6.18 Analysis scientific-correctness remaining closure

Date: 2026-09-23  
Baseline: AutoGMX v0.6.17  
Scope: integrated Analysis resume, planned/realized scientific identity, PBC reference roles, RMSD, GROMACS capability dispatch, PCA/FEL diagnostics, thermodynamics, contacts/SASA/clustering, and release verification.

## Verification boundary

The source-only Windows environment has no `gmx`, `gmx_mpi`, `gmx.exe`, or `gmx_mpi.exe` on `PATH`. Therefore real GROMACS execution and numerical equivalence are explicitly:

```text
REAL_GROMACS_2020_3_VERIFICATION = NOT RUN
REAL_MODERN_GROMACS_VERIFICATION = NOT RUN
REAL_GMX_RMS_EQUIVALENCE = NOT RUN
```

Unit, synthetic, and command-fixture tests are not reported as real-tool PASS.

## Final verification status

- Focused closure suite (V7 Analysis, release identity/versioning, contacts, trust pipeline, and report regressions): **125 passed, 2 skipped**.
- Heme/host/index/installer regression region: **127 passed**.
- Full project `python -m pytest -q -x -p no:cacheprovider`: **3584 passed, 33 skipped, 12 subtests passed, 70 warnings**. Skips are platform capability or missing-GROMACS skips; warnings are existing MDAnalysis XTC reader finalizer warnings.
- `python -m compileall -q .`: exit code **0**; Python reported it could not list two pre-existing pytest scratch/cache directories. Explicit source-tree compilation (`analysis app workflow server tests packaging`) completed with exit code **0** and no output.
- `python packaging/versioning.py check`: **PASS**, active version `0.6.18`, no drift.
- Real GROMACS executables: **not installed**; real-tool results remain `NOT RUN` as stated above.
- Archive builders now generalize local `Source tree`/`Source root` metadata in packaged Markdown/text only; historical working-tree reports remain unchanged. Manifest hashes describe the bytes actually shipped.
- Source archive: 905 manifest entries; archive manifest/version, entry sizes and SHA-256 values verified. Linux archive: 776 entries; required version files, tar paths, executable bits, entry filters and checksum verified. Neither archive contains cache/bytecode/virtualenv/runtime paths, credential-named files, or this machine's absolute checkout path.

## Definition and resume closure

1. Integrated resume now builds the current `PlannedAnalysisDefinition` and its `PlannedAnalysisDefinitionDigest` before `_load_resumable_replica_summary()` can adopt a summary. Stored planned digests, embedded realized-definition planned payloads, input paths/content hashes, required artifacts, checkpoint state, and trust snapshots are checked. A scientific mismatch is recorded as `SCIENTIFIC_CACHE_MISS` and triggers re-analysis; it is not treated as a failed result or silently reused output.
2. `PlannedAnalysisDefinitionDigest` is the deterministic hash of the requested scientific observable: input content identity, selected analyses, time window, PBC policy, reference/fitting/sampling policy, SASA, H-bond, contact basis/cutoff, PCA, clustering, FEL, DCCM, and multimer policy. Presentation fields are excluded.
3. `RealizedAnalysisDefinitionDigest` is the hash of the planned definition plus observed effective trajectory/reference hashes, frame/timestamp/sampling evidence, actual command argv/flags, GROMACS capabilities, reference roles, and resolved observable provenance. Numeric results and artifact records are bound to this realized identity.
4. Scientific fields that force a cache miss include RMSD reference, window, PBC, fit/measurement groups, sampling/heavy sampling, SASA, H-bond backend/definition, contact basis/cutoff, PCA mass weighting/fitting/PBC/selection, clustering method/cutoff, FEL coordinates/temperature, DCCM definition, and multimer policy. Language, DPI, font, plot/report format, and animation presentation settings do not change the numeric signature.
5. Results from the old path without a compatible planned/realized digest remain readable as `LEGACY_UNVERIFIED` but are not adopted as trusted current numerics.

## PBC and RMSD

6. The monomer pipeline remains:

```text
selected window → trjconv -pbc whole → effective first-frame reference
→ trjconv -pbc nojump → trjconv -pbc mol -center -ur compact
→ trjconv -fit rot+trans → optional post-reconstruction heavy sampling
```

7. `nojump_coordinate_reference` is the effective first-frame coordinate structure materialized from the whole trajectory. The `-pbc mol` `molecule_definition_source` is the compatible TPR/run-input topology, not that coordinate GRO. `center_reference`, `fit_reference`, and `rmsd_reference` are recorded separately in provenance and the realized definition.
8. Sampling is never applied before continuity reconstruction. Heavy-analysis downsampling is a later derived trajectory with its own actual frame count/stride evidence.
9. First-frame RMSD uses effective trajectory frame 0 as both reference and mobile, with the same atom order, fit group, and measurement group. No `rmsd -= rmsd[0]` correction exists. The source test fixture reaches a same-frame floor below `1e-12 nm`; each production evidence record carries a numerical-floor-derived `validated_rmsd_zero_tolerance_nm` and explicitly says that real GROMACS equivalence is not run here.
10. A failed first-frame baseline is `RMSD_REFERENCE_BASELINE_INVALID` and blocks deterministic interpretation. The integration fixture that compares a real GROMACS curve writes the measured same-frame floor/tool tolerance when GROMACS and a TPR/XTC fixture are supplied.

## GROMACS capability and PCA closure

11. The capability parser understands official `-[no]fit`, `-[no]mwa`, `-[no]pbc`, and `-[no]rmpbc` help declarations and records positive/negative flags, default, and toggle support. It does not infer support from a literal `-nofit` substring alone.
12. Covariance fitting is owned by AutoGMX preprocessing only when the probed `gmx covar` capability supports an explicit no-fit flag; otherwise provenance records `gmx covar` default fitting. Actual argv is checked against the recorded fit/PBC/mass-weighting state.
13. Projection fitting is a separate `ProjectionFitPolicy` owned by `gmx anaeig` semantics. No synthetic `-nofit` is added to `anaeig`.
14. PCA provenance separates covariance input/reference/fit/PBC/mass-weighting from projection input/eigenvectors/projection fit/PBC and actual command argv. The realized fields are the single source for result JSON and reports.
15. PCA diagnostics calculate eigenvalue spectrum, explained/cumulative variance, PC1/PC2 cosine content, split-half subspace overlap, independent-replica overlap when supplied, occupancy/unsampled fraction, and effective sampling. `PCAConfidenceAssessment` is `HIGH`, `MODERATE`, `LOW`, or `INSUFFICIENT_DATA`; it is not inferred from a pretty PC1/PC2 image.
16. Low/insufficient PCA confidence produces `PCA_LOW_CONFIDENCE`/`PCA_INSUFFICIENT_DATA`. The status is scoped to PCA and its dependent FEL chain, not unrelated RMSD, SASA, or clustering results. FEL receives the same assessment as `FELConfidenceAssessment` and is reported only as a relative sampled 2D landscape/geometric basin, never as a kinetic metastable or binding free-energy state.

## Thermodynamics, Gyrate, contacts, SASA, and clustering

17. Primary thermodynamic statistics are parsed from `gmx energy` stdout (`Average`, `Err.Est.`, `RMSD`, `Tot-Drift`, unit) and marked `gmx_energy_edr`. XVG means/SD/trend/intervals are `TimeSeriesDescriptiveStatistics` with source `python_xvg`; they cannot be labelled EDR full precision. If the table is unavailable, the report says XVG approximation.
18. Pressure interpretation uses mean, error estimate, drift, interval, ensemble, and barostat context; a large instantaneous range is not an automatic simulation-failure rule.
19. Gyrate dispatch has distinct modern selection-framework and legacy index/stdin backends selected from version plus help signature. Provenance records backend, selection policy, version, mass/PBC policy, and actual argv; an unsupported backend fails closed.
20. Clustering records global trajectory alignment separately from GROMOS pairwise RMSD fitting, PBC behavior, cutoff, method, selections, sampling, and actual frames. Cluster counts/populations remain algorithm- and cutoff-dependent geometric groups, not automatically metastable states.
21. Contacts use `Receptor_Heavy`/ligand-heavy groups on the normal path. Missing heavy groups produce an explicit `all_atom_fallback` basis and `CONTACT_HEAVY_GROUP_UNAVAILABLE` suspect trust evidence; no fallback is labelled heavy atom. The resolved basis is in planned/realized identity, provenance, report, and compatibility checks.
22. SASA `-probe` and `-ndots` are emitted when requested; otherwise effective values are explicitly `gromacs_default`. Surface/output selections distinguish complex-context and isolated-ligand observables, and missing/guessed radii downgrade trust.

## Re-analysis policy

Results requiring recomputation are any derived values produced before the corrected whole→reference→nojump→center→fit path or with pre-reconstruction skipping; missing/mismatched planned or realized scientific identity; old RMSD reference/fit/measurement semantics; self-surface SASA; unverified H-bond/Gyrate backends; PCA/DCCM flag/fit/mass/PBC mismatches; implicit heavy-analysis caps; malformed or row-truncated FEL axes, pseudo-filled bins, fixed-temperature assumptions, or kinetic-state wording; and contact/clustering results without actual atom basis/metric provenance.

Raw immutable TPR/XTC/EDR/index inputs and unchanged P450/heme identity evidence may be retained as lineage. Presentation-only changes may reuse compatible numeric results. Legacy/SUSPECT/INVALID artifacts remain auditable but are not silently promoted to trusted current results.

## Required question matrix

| # | Question | Closure answer |
|---:|---|---|
| 1 | Integrated resume compatibility | Planned digest first; realized identity/artifacts/trust then validated; mismatch is cache miss. |
| 2 | Planned digest | Requested scientific inputs/policies and input hashes, excluding presentation. |
| 3 | Realized digest | Planned definition plus observed trajectory/reference/sampling/argv/backend evidence. |
| 4 | Nojump reference | Effective first frame of reconstructed whole trajectory. |
| 5 | `-pbc mol` source | Compatible TPR/run-input molecular definition. |
| 6 | Monomer PBC pipeline | whole → effective reference → nojump → mol-center → fit. |
| 7 | Sampling order | Reconstruction first; heavy sampling after. |
| 8 | AutoGMX first-frame RMSD | Synthetic engine floor <`1e-12 nm`; real production value not available in this environment. |
| 9 | GROMACS first-frame RMSD | `NOT RUN` (no GROMACS). |
| 10 | Full RMSD equivalence | `NOT RUN` (no GROMACS). |
| 11 | Zero tolerance | Per-run numerical-floor calibration metadata; no physical constant. |
| 12 | `covar -fit` | Capability-resolved explicit `-nofit` when supported, otherwise default fitting recorded. |
| 13 | `covar -pbc` | Capability-resolved PBC flag/owner recorded. |
| 14 | `covar -mwa` | Actual `-mwa` argv and provenance must agree. |
| 15 | Boolean parser | Yes, official `-[no]*` forms parsed. |
| 16 | Covariance policy | AutoGMX preprocessing or explicitly recorded GROMACS default. |
| 17 | Projection policy | Separate `anaeig` projection semantics; no forced `-nofit`. |
| 18 | Projection provenance | Separate from covariance provenance. |
| 19 | Cosine content | Calculated when projection data exist; explicit insufficient state otherwise. |
| 20 | Split-half overlap | Calculated when enough frames exist. |
| 21 | Replica overlap | Calculated for independent replica bases when supplied. |
| 22 | PCA confidence | Combines cosine, split-half, replica, variance, occupancy, and sampling evidence. |
| 23 | FEL inheritance | Low/insufficient PCA becomes `FEL_LOW_CONFIDENCE`; deterministic wording suppressed. |
| 24 | Thermodynamic primary source | Parsed `gmx energy` EDR table when available. |
| 25 | XVG source | Python time-series descriptive statistics. |
| 26 | Source/provenance parity | Enforced by thermodynamic validator and report labels. |
| 27 | Modern Gyrate | Modern `-sel` command only when help proves the selection framework. |
| 28 | GROMACS 2020.3 | `NOT RUN`. |
| 29 | Modern GROMACS | `NOT RUN`. |
| 30 | Contact fallback | Explicit all-atom fallback and suspect status. |
| 31 | SASA probe/ndots | Actual flags or explicit GROMACS defaults. |
| 32 | v0.6.17 results to recompute | All results listed in the re-analysis policy above. |
| 33 | Old results retainable | Raw inputs, lineage, and presentation-only-compatible artifacts only. |
| 34 | v0.6.18 identifiers | Synchronized after the release gate; historical v0.6.15–v0.6.17 records remain unchanged. |

## Gate statement

Release gate status: PASS. Full project regression, source compilation, version synchronization, archive filtering, source manifest, Linux layout/modes, checksums, and the explicit real-tool `NOT RUN` boundary all passed. The source and Linux archives are rebuilt after this report and release-note update.

```text
AUTOGMX_V0618_ANALYSIS_REMAINING_CLOSURE_PASS
```
