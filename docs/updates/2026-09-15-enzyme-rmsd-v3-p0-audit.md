# Enzyme RMSD V3 — P0 source audit

Status: preliminary source audit; no analysis implementation changed.
This report is not the P1–P9 completion or scientific acceptance report.
No user trajectory was processed; no numerical baseline/tolerance was measured.

## Actual standard / standalone flow

analysis/pipeline.py:562 and analysis/standalone.py:1637 both call
analysis/trajectory.py:preprocess_trajectory.

Monomer:

raw trajectory → trjconv with -b/-e/-skip and -pbc mol -center -ur compact
→ md_center.xtc → optional separate -pbc nojump → md_nojump.xtc
→ -fit rot+trans (Backbone, otherwise Solute) → md_fit.xtc.

Multimer:

raw trajectory → window/skip + -pbc whole → md_whole.xtc
→ cluster(Multimer_Aggregate) → md_cluster.xtc
→ aggregate-center/mol → md_center.xtc → Backbone fit → md_fit.xtc.

Thus window/skip precede the later nojump/fit, not the conceptual order in V3.
Both pipelines mark trajectory_preprocessed_time_range=True before standard
analysis. Heavy analyses may receive a separately subsampled heavy trajectory.

md_fit.xtc also feeds trjconv -dump requested_start_ps to create
analysis_reference.gro. This reference currently supports tools including RMSF;
it is not the reference passed to standard RMSD.

Standard RMSD → XVG → analysis/plotting.py:read_xvg/read_xvg_text
→ plotting _time_axis (ps to ns, no time reset) → scientific report/provenance.

## RMSD audit answers

| Question | Source finding |
|---|---|
| 1. Command | gmx rms -s <tpr> -f <md_fit.xtc> -n <index> -o <rmsd/label.xvg>; stdin is fit-group index then measurement-group index (standard.py:534). |
| 2. -s | Passed tpr argument; normal integrated run is the production TPR. Standalone uses inputs.topology. |
| 3. -f | processed fitted trajectory, normally processed/md_fit.xtc. |
| 4. Already cropped? | Yes for the two principal pipelines: initial trjconv applies the time window and stride. |
| 5. RMSD reapplies filters? | Standard run helper appends no trajectory time args when trajectory_preprocessed_time_range=True; direct callers without that flag receive -b/-e. No rms -dt/skip found in this command path. |
| 6. Reference creation | analysis_reference.gro is trjconv from fitted with -dump requested start; actual RMSD still uses TPR coordinates. |
| 7. analysis_reference_structure | PBC-neutral coordinate reference for selected tools; standard.py falls back to tpr if this artifact is absent. It is not an RMSD reference-mode option. |
| 8–9. Weighting | Neither -mw nor -nomw is emitted for rms. Uses installed GROMACS default; normally mass-weighted, but exact runtime/help/version evidence has not been collected here. Mass source in this path is the TPR. |
| 10. Fit group | Main receptor Backbone; C-alpha RMSD fits C-alpha; multimer chain metrics can fit their chain backbone. |
| 11. Measure group | receptor Backbone; optional C-alpha; complex Complex; ligand named Ligand groups. |
| 12. Same protein/ligand fit? | Main receptor and ligand use Backbone. Optional C-alpha metric uses its own group. |
| 13. Plot overwrites first point? | No first-point zeroing found in inspected plotting path. Moving average is an overlay; time conversion is unit scaling. This is not a full-repository proof. |
| 14. Report hardcodes TPR? | Yes. scientific_report.py:323/380/391 and :545 synthesize TPR labels, including reference-structure role. |
| 15. Comparison reference mode? | _compatibility checks metric, selection, fit and physical provenance; no dedicated rmsd_reference_mode/reference_scope/weighting policy found. Free-text fit reference is not the requested explicit contract. |
| 16. Window/stride invalidation? | Changes alter initial trjconv command and dependencies. There is no RMSD frame[0] artifact identity to invalidate yet. Actual-first-frame time is not explicitly measured by preprocess_trajectory. |
| 17. Old cache reuse? | Existing command/dependency fingerprints and analysis checkpoint adoption exist; no V3 policy generation or legacy_unknown reference classification was found. Dedicated migration/reuse tests are required before changing defaults. |

## Confirmed root cause and limits

The source-defined cause of a nonzero initial standard RMSD is that it compares
the effective first frame to TPR reference coordinates, not to itself.
The numerical cause/value for a specific user's trajectory cannot be established
without that trajectory and actual command output.

Ligand RMSD is already Backbone-aligned in this path, rather than ligand-self-fit.
Whether every generated ligand group contains only heavy atoms remains to be
traced through the actual index builders; it is not asserted here.

Same-frame baseline, acceptance tolerance, reference serialization precision,
before/after first RMSD values, actual first-frame time and GROMACS integration
result: NOT MEASURED. No artificial zeroing is proposed.

## Other metric findings

- RMSF uses analysis_reference and -nofit after preprocessing; receptor uses
  -res, optional C-alpha/per-ligand outputs can be atom-level. First residue is
  not reference-zeroed.
- Rg and SASA use TPR and fitted trajectory as absolute observables.
- H-bond execution distinguishes receptor/ligand output groups and count versus
  angle/distance distributions. This is not catalytic angle analysis.
- PCA uses heavy trajectory, covar Backbone/Backbone, then anaeig with that
  eigenbasis. Provenance calls covariance mass-weighted although the command
  shown does not explicitly select weighting; runtime defaults require audit.
- energy_landscape.py:54–85 computes histogram probabilities, -RT ln(P),
  then subtracts the sampled minimum (equivalent to -RT ln(P/Pmax)).
  Temperature and binning enter the API/output. It is not merely a scatter.
- No configurable catalytic distance/angle/dihedral execution path was found
  in standard.py. Other analysis submodules need a broader follow-up audit.

## Next implementation boundaries

Reuse the existing preprocessed trajectory instead of introducing a parallel
trajectory pipeline. Resolve actual frame[0] from that sequence, retain real
simulation timestamps, measure serialization error with GROMACS, and preserve
or explicitly approve weighting separately. Change only RMSD reference behavior,
not every tool's -s argument. Add explicit reference/fit/measure/weighting/scope
provenance and compatibility checks; classify old results only from evidence.

V3 completion: NOT COMPLETE. No PASS claim for first-frame zero, numeric
tolerance, graph/reference identity, historical migration or full comparison.
