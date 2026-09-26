# AutoGMX v0.6.23 — Manual Real-GROMACS Validation Checklist

**Status: NOT RUN.** This checklist contains command templates and evidence to collect; it is not a validation report. Do not mark a row passed until the named GROMACS executable has run against an inspected real fixture and its outputs have been reviewed. Synthetic MDAnalysis fixtures and mocked command runners do not satisfy this checklist.

Run the first matrix with **GROMACS 2020.3**, then repeat the applicable matrix with the user's **modern GROMACS** installation. Set `GMX` to the intended executable (`gmx` or `gmx_mpi`) and record `"$GMX" --version`, executable path/hash, platform, and `"$GMX" <command> -h` output for release-sensitive options. Verify every command against that build's help before use; legacy and modern H-bond syntax is not interchangeable.

## Inputs and run record

Prepare and inspect real, mutually consistent files for each dataset:

```bash
export GMX=gmx
export TPR=/absolute/path/to/topol.tpr
export XTC=/absolute/path/to/production.xtc
export EDR=/absolute/path/to/production.edr
export NDX=/absolute/path/to/index.ndx
export OUT=/absolute/path/to/v0623-validation
mkdir -p "$OUT"
"$GMX" --version | tee "$OUT/gromacs-version.txt"
sha256sum "$TPR" "$XTC" "$EDR" "$NDX" > "$OUT/input-sha256.txt"
```

Record the dataset identity, atom count, topology/trajectory frame count, timestamps, box type, NDX membership hashes, selected receptor/chain/ligand/HEME groups, units, exact command lines and stdin selections, exit codes, output hashes, and any warnings. Preserve raw logs and outputs. Do not silently change selections or options to force agreement; document any unavoidable backend difference.

## Command templates

These are starting templates, not guaranteed cross-version invocations. Set `GMX`, `TPR`, `XTC`, `EDR`, `NDX`, and output paths above. Select groups interactively or provide the documented group numbers to stdin as required by the executable.

```bash
# Whole molecules / PBC-prepared geometry input; record the selected output group.
"$GMX" trjconv -s "$TPR" -f "$XTC" -n "$NDX" -o "$OUT/whole.xtc" -pbc whole

# Protein fit/RMSD reference comparison: use the same explicit fit and measure groups.
"$GMX" rms -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" -o "$OUT/rmsd.xvg" -tu ns
"$GMX" rmsf -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" -o "$OUT/rmsf.xvg" -res

# COM distance (aligned only if the analysis question explicitly calls for it).
"$GMX" distance -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" \
  -select 'com of group "Receptor" plus com of group "Ligand_Component_1"' \
  -oall "$OUT/distance-com.xvg"

# Minimum-distance/contact trace; enter receptor then ligand group(s) when prompted.
"$GMX" mindist -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" \
  -od "$OUT/minimum-distance.xvg" -on "$OUT/contact-count.xvg" -d 0.45

# Legacy H-bond: use the option names advertised by the 2020.3 gmx hbond -h.
# Choose receptor and ligand groups in the exact order requested by the prompt.
"$GMX" hbond -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" \
  -num "$OUT/hbond-count-legacy.xvg" -dist "$OUT/hbond-distance-legacy.xvg" \
  -ang "$OUT/hbond-angle-legacy.xvg"

# Solvent-accessible surface area; choose exactly the audited surface/output selections.
"$GMX" sasa -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" \
  -surface 'group "SASA_Surface"' -output 'group "Ligand_Component_1"' \
  -o "$OUT/sasa.xvg"

# Radius of gyration; record the selection and whether this backend uses PBC.
"$GMX" gyrate -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" -o "$OUT/gyrate.xvg"

# Residue distance matrix and covariance/PCA basis.
"$GMX" mdmat -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" \
  -mean "$OUT/mdmat-mean.xpm" -t 1.5
"$GMX" covar -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" \
  -o "$OUT/eigenvalues.xvg" -v "$OUT/eigenvectors.trr"
"$GMX" anaeig -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" \
  -v "$OUT/eigenvectors.trr" -first 1 -last 2 -2d "$OUT/pc1-pc2.xvg"

# Energy-term extraction: select one named term from the prompt and record its unit.
"$GMX" energy -f "$EDR" -o "$OUT/energy-term.xvg"
```

For modern GROMACS, additionally validate the modern selection-based H-bond path, modern DSSP, and `anaeig -over`. These templates match the current modern command route; check the installed build's help and record the requested comparison metric and all selected groups:

```bash
# Modern selection-based H-bond backend (not the legacy index-prompt command).
"$GMX" hbond -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" \
  -r 'group "Receptor"' -t 'group "Ligand_Component_1"' \
  -num "$OUT/hbond-count-modern.xvg" -dist "$OUT/hbond-distance-modern.xvg" \
  -ang "$OUT/hbond-angle-modern.xvg"

# Modern DSSP command, where shipped by the build.
"$GMX" dssp -s "$TPR" -f "$OUT/whole.xtc" -n "$NDX" \
  -sel 'group "Receptor"' -hmode dssp \
  -o "$OUT/dssp-assignment.dat" -num "$OUT/dssp-count.xvg"

# Native overlap between two independently produced covariance bases.
"$GMX" anaeig -s "$TPR" -n "$NDX" \
  -v "$OUT/eigenvectors-half1.trr" -v2 "$OUT/eigenvectors-half2.trr" \
  -first 1 -last 2 -over "$OUT/eigenvector-overlap.xvg"
```

Also run the `gyrate`, `sasa`, `covar`, and `energy` templates above on modern GROMACS, preserving raw outputs and effective command options. Do not substitute legacy H-bond output for modern H-bond output without retaining distinct backend identity.

## Required fixture matrix

Complete each row separately for GROMACS 2020.3 and modern GROMACS where the tool exists. Use the same physical input, selection membership, time window, units, and sampling when comparing results. A missing executable/command is **NOT AVAILABLE**, not PASS.

| Fixture | Evidence and expected review |
|---|---|
| Periodic-boundary contact | Include a receptor/ligand pair crossing a box face. Confirm the geometry input, PBC ownership and contact count/minimum distance agree with an independently inspected reference calculation; check for split molecules and double counting. |
| Geometry minimum-image distance | Compare a specified atom-pair or minimum-pair observable with the same selections and minimum-image/PBC policy. Do not compare it as though it were COM/COG separation. |
| Single-frame SASA | Use a valid one-frame structure with a finite box and complete surface/component membership. Confirm the spatial per-frame assembly is accepted without a temporal-continuity claim; inspect final coordinates and SASA selections. |
| P450 Protein + HEME + substrate SASA | Use a real P450 topology with explicit receptor, HEME and substrate groups. Confirm receptor assembly precedes HEME/substrate mapping and that each component remains internally intact. |
| Multi-chain receptor SASA | Supply a disjoint `Protein_Chain_*` partition whose union is exactly `Receptor`. Confirm all chains are included once, with no overlap, omission or unintended chain-to-ligand remapping. |
| Ligand periodic-boundary crossing | Inspect a trajectory that crosses a boundary. Compare wrapped input, geometry trajectory and receptor-relative ligand trajectory; report cadence/alias assumptions and any ambiguity. Do not claim the unique physical path is recoverable from wrapped coordinates alone. |
| Legacy GROMACS H-bond | Record the actual legacy command/backend, cutoffs, angle convention, donor/acceptor policy, merge setting, groups and PBC. Preserve count, distance and angle outputs. |
| Modern GROMACS H-bond | Record the modern selection syntax and effective geometry separately. Compare quantitatively with legacy only if the complete effective scientific identity is demonstrably equal; otherwise label the outputs incompatible. |
| AutoGMX RMSD vs `gmx rms` | Match atom membership, fit group, reference coordinates, PBC handling, time window, stride and units. Explain any reference-frame difference. |
| `mdmat` behavior | Record group, threshold, units, command and generated matrix. Check residue ordering, symmetry/diagonal behavior and interpretation of the time-averaged smallest atom-pair distance. |
| PCA `covar` / `anaeig` | Match input role, fit/PBC flags, atom selection, mass weighting and frame range. Compare eigenvalues/subspace or projection with the same basis; do not compare mode numbers alone. |
| `gmx energy` parsing | Save raw selected-term output. Verify term name, time axis, units, numeric row parsing, missing/nonfinite rows and summary statistics against the raw file. |
| Modern DSSP | Run only where `gmx dssp` is available. Record selected receptor atoms/residues, assignment/count output, time window and warnings; do not silently substitute a different secondary-structure backend. |
| Modern gyration | Record selection, PBC behavior and backend. Compare only under a matched group and matching periodic/trajectory definition. |
| Modern `anaeig -over` | Record eigenvector bases, modes, atom identity and overlap options. Verify parsed overlap values against raw output and keep incompatible bases separate. |

## Gate recording

For every attempted command, record `PASS`, `FAIL`, `NOT AVAILABLE`, or `NOT RUN`, with the exact evidence path and reviewer. A fixture passes only when the real executable ran, outputs are nonempty and parseable, selections/units are verified, and the expected scientific comparison was reviewed. Record unresolved discrepancies as failures or open issues; do not infer a pass from source tests.

Until this checklist is completed against real GROMACS 2020.3 and a modern GROMACS build, keep:

```text
SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED
SCIENTIFIC_RUNTIME_VALIDATION_RESULT = NOT RUN
```
