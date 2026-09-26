# Selected-Residue Interaction Analysis Design

**Date:** 2026-08-25  
**Status:** Approved in conversation  
**Project:** AutoGMX  
**Depends on:** `2026-08-24-selected-residue-vmd-analysis-design.md`

## 1. Purpose

Extend the existing selected-residue numerical analysis so the user may opt in
to pairwise distance, contact, and hydrogen-bond analysis between only the
protein residues they explicitly selected. The existing per-residue RMSD,
RMSF, center-of-mass displacement, and `phi`/`psi`/`chi1`-`chi4` analysis
remains the default and is not replaced by VMD visualization.

The pairwise feature is independent of VMD. VMD may display the same residue
selection, but no quantitative result depends on VMD being installed, open, or
playing.

## 2. User-visible behavior

The selected-residue panel gains one checkbox:

> Analyze distances, contacts, and hydrogen bonds between selected residues

The localized Chinese label is:

> 分析所选氨基酸之间的距离、接触和氢键

The checkbox is unchecked by default. It is enabled only when at least two
protein residues are selected. If the selection later falls below two, the
checkbox is cleared and disabled, while ordinary one-residue analysis remains
available.

The selected set is the deterministic, deduplicated union of checked table
rows and valid manual expressions. No unselected protein residue, ligand,
water molecule, or ion is added implicitly.

The existing **Analyze selected residue changes** action remains the only
execution button:

- checkbox off: run only the existing per-residue analysis;
- checkbox on: run the existing per-residue analysis and the new pairwise
  interaction analysis in the same background job.

Every selected residue always receives the existing measurements:

1. heavy-atom RMSD;
2. per-atom RMSF and residue-level RMSF summary;
3. center-of-mass displacement;
4. `phi`, `psi`, and available `chi1`-`chi4` dihedral time series.

## 3. Pairwise scope and definitions

For `N` selected residues, the interaction analyzer evaluates exactly
`N * (N - 1) / 2` unordered pairs. Chain-safe stable residue keys and exact
topology atom indices identify both members of every pair. Displayed chain or
residue labels are never used as the computational identity.

For every stored trajectory frame and selected pair, calculate:

- **Center-of-mass distance:** distance between mass-weighted residue centers;
- **Minimum heavy-atom distance:** minimum distance over all non-hydrogen atom
  pairs;
- **Contact state:** true when the minimum heavy-atom distance is less than or
  equal to `0.45 nm`;
- **Hydrogen bonds:** explicit donor-hydrogen-acceptor geometries satisfying a
  donor-acceptor distance less than or equal to `0.35 nm` and a
  donor-hydrogen-acceptor angle greater than or equal to `150 degrees`.

Protein donor and acceptor candidates come from a documented standard
amino-acid atom-name table, intersected with the actual bonded atoms in the
topology. Histidine and other protonation-dependent cases follow the explicit
bonded hydrogens present in the input topology. The analyzer does not invent
missing hydrogens.

If masses are unavailable for an otherwise valid residue, its geometric center
is used in place of the center of mass and the fallback is recorded as a
warning. If explicit bonded hydrogens are unavailable, hydrogen-bond status is
reported as `unavailable`, not as zero occupancy; distance and contact analysis
continues.

## 4. Trajectory and PBC handling

The numerical worker uses the same validated processed full-frame trajectory
prepared for the existing selected-residue analysis. For a multimer this means
the established molecule-whole and protein-plus-ligand clustering pipeline has
already removed visual box splitting while retaining solvent and ions in the
trajectory. VMD is not invoked for the calculation.

All stored frames are analyzed. The VMD display frame step is display-only and
must never reduce the numerical frame count. Translation or rotational fitting
does not alter pair distances, but the processed trajectory prevents false
pair jumps caused by periodic-image splitting. If a scientifically compatible
processed trajectory cannot be prepared, the interaction job fails clearly
instead of silently analyzing an unsafe raw trajectory.

The user-selected first-frame, explicit-frame, or time-based reference remains
applicable to the per-residue RMSD and displacement calculations. Pairwise
distances, contacts, and hydrogen bonds are absolute per-frame measurements and
do not change with the reference choice.

## 5. Outputs

Existing files under `analysis_standalone/selected_residues/` remain unchanged.
When the checkbox is enabled, add:

```text
analysis_standalone/selected_residues/interactions/
  data/
    selected_pair_timeseries.csv
    selected_pair_summary.csv
    selected_pair_hydrogen_bonds.csv
  plots/
    contact_occupancy_heatmap.{png,pdf,svg,tiff}
    hydrogen_bond_occupancy_heatmap.{png,pdf,svg,tiff}
    pair_mean_distance_nm.{png,pdf,svg,tiff}
    pair_mean_distance_angstrom.{png,pdf,svg,tiff}
    pair_mean_distance_dual_unit.{png,pdf,svg,tiff}
    top_pairs/
      <stable-pair-name>/
        com_distance_nm.{png,pdf,svg,tiff}
        com_distance_angstrom.{png,pdf,svg,tiff}
        com_distance_dual_unit.{png,pdf,svg,tiff}
        minimum_distance_nm.{png,pdf,svg,tiff}
        minimum_distance_angstrom.{png,pdf,svg,tiff}
        minimum_distance_dual_unit.{png,pdf,svg,tiff}
        contact_and_hbond_state.{png,pdf,svg,tiff}
  SELECTED_RESIDUE_INTERACTION_REPORT.md
```

`selected_pair_timeseries.csv` contains stable residue keys, display labels,
frame index, time, center-of-mass distance in nm and angstrom, minimum
heavy-atom distance in nm and angstrom, contact state, and hydrogen-bond count
or unavailable status.

`selected_pair_summary.csv` contains frame count, finite-data count, mean,
standard deviation, minimum, maximum, contact occupancy, hydrogen-bond
occupancy or unavailable status, and the thresholds used.

`selected_pair_hydrogen_bonds.csv` records each accepted per-frame donor,
hydrogen, and acceptor identity with distance and angle. It is present with a
header even when no bond is observed. When hydrogen-bond analysis is
unavailable, the reason is recorded in the report and manifest.

All pair rows remain available in CSV and heatmaps. To bound plot count, only
the 20 pairs with the greatest standard deviation in minimum heavy-atom
distance receive individual time-series plots. Ties are resolved by the stable
pair key so output is deterministic. If there are 20 or fewer pairs, every pair
is plotted.

Every finite angstrom value must be exactly the corresponding nm value
multiplied by 10 within floating-point serialization tolerance. Dual-unit plots
use linked axes derived from one underlying nm series rather than independently
computed data.

The main `selection_manifest.json` and `SELECTED_RESIDUE_REPORT.md` link the
interaction outputs and state whether the optional analysis was requested,
completed, unavailable in part, or not requested. Thresholds, selected stable
keys, topology atom indices, frame count, input fingerprints, warnings, and
output fingerprints are recorded.

## 6. Architecture

### GUI

`app/gui/residue_focus.py` owns the checkbox and includes one immutable boolean
in `ResidueFocusSelection`, named `analyze_interactions`. No worker reads a
widget. The selection snapshot validates that interaction analysis has at least
two selected entries.

### Numerical core

Create `analysis/residue_interactions.py` for pair construction, donor/acceptor
typing, frame streaming, distance/contact/hydrogen-bond calculations, summaries,
CSV serialization, and result validation. It consumes only immutable residue
catalog entries and trajectory/topology paths.

Create `analysis/residue_interaction_plotting.py` for heatmaps, deterministic
top-pair ranking, nm/angstrom/dual-unit figures, and the interaction report.
Plotting remains separate from the numerical core so numeric CSV results can
survive a partial plotting failure.

`analysis/residue_dynamics.py` remains the orchestration boundary. It runs and
validates the existing per-residue calculation first, invokes the optional
interaction analyzer when requested, merges output metadata, and atomically
promotes the completed result tree.

`ResidueDynamicsWorker` continues to receive an immutable request. Its progress
messages distinguish per-residue calculation, pairwise calculation, plotting,
and final validation. Cancellation checks occur during frame streaming and
between plot writes.

### Cache

The interaction cache signature includes:

- ordered selected stable residue keys and topology atom indices;
- topology and processed-trajectory fingerprints;
- numerical algorithm revision;
- contact and hydrogen-bond thresholds;
- every-stored-frame mode;
- the interaction checkbox state.

VMD representation, color, display mode, current frame, playback state,
solvent visibility, and display step are excluded. Enabling interactions may
reuse validated per-residue outputs but must calculate the missing pairwise
outputs. Disabling interactions does not delete a previously validated
interaction result, but the current manifest marks it as not requested and the
current report does not present it as part of that run.

## 7. Failure handling

- Fewer than two selected residues prevents an interaction request but never
  prevents ordinary one-residue analysis.
- Missing explicit hydrogens produces a scoped warning and `unavailable`
  hydrogen-bond values; it is not treated as zero occupancy.
- A residue with no heavy atoms fails validation before frame streaming.
- Nonfinite or negative distances fail numeric validation.
- Cancellation never promotes a final complete manifest.
- CSV output is retained if one or more plots fail; status becomes
  `numeric_complete_plots_partial` and every failed path is listed.
- A corrupt CSV, manifest, fingerprint, or unit relationship invalidates the
  affected cache and forces recomputation.
- Unselected residues appearing in any interaction row are a hard validation
  failure.

Warnings are kept separate from failures. Scientific absence of an expected
bond is a valid zero observation; inability to evaluate bonds is unavailable,
not zero.

## 8. Performance boundaries

The existing limit of 50 selected residues remains, giving at most 1,225
unordered pairs. Frames are streamed without retaining all coordinates in
memory. Time-series rows may be written incrementally to bounded temporary
files before atomic promotion. Atom-pair distance work is vectorized per
selected pair or frame batch, but correctness and cancellation responsiveness
take priority over maximum parallelism.

The GUI remains responsive throughout. No VMD launch, reload, focus-state
change, or representation update is required for numerical analysis.

## 9. Verification

Automated tests must cover:

1. the interaction checkbox is unchecked by default;
2. fewer than two selected residues disables only interaction analysis;
3. checkbox-off runs generate no interaction computation or current-run output;
4. only the exact selected stable keys appear in pair construction and output;
5. duplicate residue numbers on different chains remain distinct;
6. known geometries produce exact center, minimum-distance, contact, and
   hydrogen-bond results at and around both thresholds;
7. an explicitly PBC-split dimer produces continuous processed distances;
8. missing hydrogens yield unavailable status while other metrics complete;
9. all finite angstrom values equal nm values times 10;
10. reference-mode changes affect existing reference-based metrics but not
    absolute pairwise measurements;
11. top-20 plot ranking is deterministic and all pairs remain in CSV/heatmaps;
12. cache reuse and invalidation follow the signature rules;
13. cancellation, corrupt cache, and partial plotting failures are safe;
14. existing RMSD, RMSF, center-of-mass displacement, dihedral, VMD focus,
    multimer, solvent, and autoplay tests do not regress.

Real-data acceptance uses the existing two-chain project. Select a bounded set
of residues, run once with the checkbox off and once on, and verify that only
the selected residue keys occur in the interaction CSV. Spot-check one distance
row for the factor-of-ten unit invariant, inspect both heatmaps and one
individual pair plot, compare stored-frame count with the trajectory, and
record hydrogen-bond unavailability as a warning rather than a false zero if
the topology lacks explicit hydrogens.

## 10. Non-goals

This increment does not automatically analyze every protein residue. It does
not include ligand-residue, water-mediated, or ion-mediated interactions. It
does not infer salt bridges, hydrophobic contacts, `pi` stacking, free energy,
binding affinity, catalytic function, or stability claims. Such analyses may
be proposed separately if needed.

