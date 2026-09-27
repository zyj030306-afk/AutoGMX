# Enzyme analysis verification pass — heavy atoms, FEL, PCA

Continues `2026-09-15-rmsd-v3-verification.md`. No P450 change.

## 1. Fixed: ligand RMSD measured all atoms, not heavy atoms

**Defect.** `analysis/scientific_report.py` has always *claimed*
`配体重原子 RMSD（蛋白拟合后）` / `Ligand heavy-atom RMSD after receptor
fitting` (`:106`, `:134`, `:1181`), but the underlying measurement used the
full ligand index group built from `atom_start..atom_end`, which includes
hydrogens. The caption and the data disagreed.

**Fix.** Derived heavy-atom companion groups now exist alongside every ligand
group, and the ligand RMSD branch prefers them:

- `workflow/system_builder.py`: new `is_hydrogen_atom_name()`;
  `Ligand_Component_N_Heavy` and `Ligand_Heavy` are emitted by
  `build_project_analysis_atom_groups`; `write_analysis_index` emits
  `<residue-group>_Heavy` for every `extra_residue_groups` entry (this is the
  standalone path's `Ligand_<RESNAME>`).
- `analysis/standard.py`: ligand RMSD and the multimer per-ligand RMSD resolve
  `<group>_Heavy` first and fall back to the full group only when no heavy
  group exists; provenance records the group actually measured.
- `analysis/standard.py`: `legacy_ligand_group_names()` now excludes derived
  `*_Heavy` groups, so they are never analysed as if they were extra ligands.
- `analysis/scientific_report.py`: a `*_Heavy` selection resolves to the
  underlying component and is flagged `heavy_atoms_only: true`.

The all-atom group is **kept** for hydrogen-bond detection, which needs
hydrogens. Nothing was deleted.

`is_hydrogen_atom_name` uses the force-field naming convention (optional
leading digit, then `H`: `H`, `HA`, `1HG1`, `HZ3`) because a GROMACS `.gro`
file has no element column. That is a convention, not an element lookup, and it
is documented in the function docstring.

## 2. Fixed: PCA alignment provenance was inaccurate

`reference="average structure used by gmx covar"` was wrong. `gmx covar` does a
least-squares fit of each analysed frame onto the `-s` reference structure
using the supplied group, then computes the covariance on the fitted
coordinates. Both provenance sites (success and failure paths) now say exactly
that, and name the group.

## 3. Verified: FEL is genuinely probability-derived

`analysis/energy_landscape.py:boltzmann_free_energy` computes
`ΔG = -RT ln(P)` over a normalised 2-D histogram and shifts the sampled minimum
to zero — algebraically identical to `-RT ln(P/Pmax)`. Unsampled bins stay
`NaN`; nothing is interpolated into existence. `temperature_K` and `bins` are
arguments and are written into the returned summary and the `.json` sidecar.

New numeric checks: the highest-probability bin is exactly 0 kJ/mol; a 2:1
population ratio gives a gap of 1.729 kJ/mol at 300 K (matches `-RT ln 0.5`);
and the gap scales exactly linearly with temperature (6× from 100 K to 600 K).

## 4. Confirmed unchanged (no regression introduced)

- RMSF uses `analysis_reference` with `-nofit`; no `-s` substitution happened.
- Rg and SASA remain absolute observables; nothing subtracts `value[0]`.
- H-bond output is labelled "inter-group hydrogen bonds" with explicit
  receptor/ligand objects. There is still **no** protein-intramolecular H-bond
  series, so the two can never be conflated — that gap is listed below rather
  than claimed.

## 5. Test results

| Suite | Result |
|---|---|
| Heavy-atom selection, FEL/PCA provenance, landscape, figures, first-frame engine + GROMACS harness, capture, wiring, GUI, comparison, preprocess, raw plot, multimer | **141 passed, 1 skipped** |
| Analysis provenance / report trust / consistency / manifest / upgrade / comparison plotting+reporting+colour GUI | **213 passed, 8 skipped** |
| Index/protonation, VMD integration, heavy selection, multimer contract, VMD multimer | **86 passed** |
| `py_compile` on the changed modules | clean |

Skips: GROMACS absent (1), host denies symlink creation (8). None counted as a pass.

## 6. Still open

1. **Real GROMACS numerical equivalence** for the first-frame engine — harness
   exists (`tests/test_first_frame_rmsd_gromacs_equivalence.py`), needs `gmx`
   plus `AUTOGMX_RMSD_FIXTURE_TPR`/`_XTC`.
2. **Catalytic geometry** (spec §39–46) — not implemented at all.
3. **Protein-intramolecular H-bonds** as a separate series — not implemented.
4. **WT-vs-mutant residue mapping** (spec §63) — not implemented; residue
   indices are still compared positionally.
5. **Joint PCA across systems** and **DSSP** — not implemented.
6. **Reference cache hard gate** — identity is recorded but not yet enforced as
   a content-addressed validated cache.
7. Heavy-atom detection is name-convention based, since `.gro` has no element
   column. If a force field names a hydrogen without a leading `H`, or names a
   heavy atom with one, that atom lands in the wrong set. The group sizes are
   recorded in the index for review.
