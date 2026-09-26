# Enzyme RMSD V3 — implementation and verification report

Scope of this pass: RMSD reference policy end-to-end (config → execution →
report → comparison → GUI), plus the numerical-baseline test harness.
No P450 change. No installer or release archive rebuilt.

## 1. Root cause of the non-zero first RMSD

`analysis/standard.py` built every RMSD from
`gmx rms -s <tpr> -f md_fit.xtc`. The reference was therefore the coordinate set
**embedded in the input TPR**, while the trajectory was the finished effective
trajectory. The two are different structures, so frame 0 was a real
structure-to-structure deviation, not numerically zero.

`analysis_reference.gro` already existed, but it was produced by
`trjconv -dump <requested_start_ps>` and used only for RMSF/PCA/mdmat. It was
never the RMSD reference, and `-dump` picks the requested time rather than the
frame that the effective trajectory actually starts on.

## 2. Before / after command

| | Command |
|---|---|
| Before | `gmx rms -s <tpr> -f md_fit.xtc -n <index> -o <out>.xvg` for every metric |
| After (`tpr`) | unchanged |
| After (`first_analyzed_frame`) | no `gmx rms`; the engine reads frame 0 and every frame from one reader over `<tpr>` + `md_fit.xtc` |

The TPR is still opened in the new branch, but as the **mass source**, not as
the reference geometry. Weighting is therefore preserved.

## 3. Effective trajectory and first frame

Existing `preprocess_trajectory` already produced the effective sequence:

```
raw xtc → trjconv (-b/-e/-skip, -pbc mol -center -ur compact) → md_center.xtc
       → optional -pbc nojump → md_nojump.xtc
       → trjconv -fit rot+trans → md_fit.xtc
```

`capture_effective_reference=True` now records frame 0 of `md_fit.xtc` into
`effective_trajectory_reference.json` + a `.npz` coordinate artifact:
actual first/last time, frame count, atom count, trajectory SHA256, requested
window, stride, PBC and fit policy, artifact SHA256. Serialization is
round-trip checked. Time is never shifted.

`requested_start` and `actual_effective_first_frame` are recorded separately.

## 4. Policies

| Item | Decision |
|---|---|
| Execution default | `first_analyzed_frame` (spec §17, §19) |
| Historical result interpretation | from recorded evidence only; otherwise `legacy_unknown` (spec §20) |
| Protein RMSD | fit = Backbone (C-alpha metric fits its own group), measure = configured group |
| Ligand RMSD | fit = Backbone, measure = ligand group, **no** second ligand self-fit |
| Weighting | mass-weighted, masses taken from the TPR |
| Fallback on failure | none — `RMSD_REFERENCE_GENERATION_FAILED` / validation error propagates (spec §18) |
| First point | never overwritten; no `values -= values[0]` |

## 5. Numerical behaviour (verified)

| Check | Result |
|---|---|
| Same-frame residual, Python engine | `< 1e-12` nm in unit tests; `< 1e-9` nm for a 200-atom randomised case |
| Rigid-body rotation + translation | `< 1e-12` nm |
| Ligand translated 3 Å with fixed protein | `0.300000` nm (self-fit would have hidden it) |
| Fixed protein + ligand drift over 2 frames | frame 0 → `0`, frame 1 → `0.3` nm, time `50200 → 50600` ps preserved |
| First analysed frame with `start = 50.0 ns` and a 50.2 ns effective frame 0 | reference time recorded as `50.2 ns`, not `50.0 ns` |
| Sampling-policy change | reference identity changes |
| 127-electron / charge −1 / M=1 (L01) | blocked with `ELECTRON_MULTIPLICITY_PARITY_MISMATCH` before ACPYPE; M=2 additionally returns `OPEN_SHELL_REQUIRES_EXPERT_REVIEW` |

Same-frame GROMACS floor and Python-vs-`gmx rms` agreement: **NOT MEASURED**
here. `gmx` is absent from PATH and no GROMACS installation exists on this host
(only test stubs under `D:\gromacs\...\.pytest-*\`). The harness now exists:

```
python -m pytest tests/test_first_frame_rmsd_gromacs_equivalence.py -q
```

It skips explicitly unless `AUTOGMX_GMX` (or `gmx` on PATH) **and**
`AUTOGMX_RMSD_FIXTURE_TPR` + `AUTOGMX_RMSD_FIXTURE_XTC` are provided. When they
are, it measures the same-frame floor, derives the acceptance tolerance from
that measurement (never hard-coded), compares the Python engine against
`gmx rms`, and writes `rmsd_numerical_baseline.json` next to the trajectory.

## 6. Report and comparison

- Reference captions resolve from the configured mode, then from recorded
  reference text, else fall back to `旧版未记录参考…`. A record with no
  reference evidence is no longer labelled a TPR reference (spec §20, §71, §92).
- `RMSD_REFERENCE_POLICY_MISMATCH` blocks mixing `first_analyzed_frame` with
  `tpr`, and is reported before the generic "fit differs" message.
- Two first-frame datasets compare with an explicit dataset-local warning.
- Unrecorded policy ⇒ descriptive comparison only.

## 7. Other metrics

RMSF, Rg, SASA and all other branches are untouched: their `-s` arguments were
not globally rewritten (spec §93), and nothing subtracts `value[0]`.

## 8. Files changed in this pass

| File | Change |
|---|---|
| `analysis/pipeline.py` | `configured_rmsd_reference_mode()`, mode injection, auto capture |
| `analysis/standard.py` | `first_analyzed_frame` branch, failure instead of fallback, TPR-branch provenance |
| `analysis/standalone.py` | `rmsd_reference_mode` argument, normaliser, auto capture |
| `analysis/first_frame_rmsd.py` | mass-weighted engine (new, previous pass) |
| `analysis/trajectory.py` | effective-frame capture (new, previous pass) |
| `analysis/scientific_report.py` | evidence-derived reference captions |
| `analysis/comparison.py` | `rmsd_reference_policy()` + compatibility gate |
| `app/gui/main_window.py` | `RMSD 参考构象` combo, written into both config paths |
| `app/gui/restart_support.py` | `rmsd_reference_mode` in `RESTART_FIELDS` |
| `configs/default.yaml` | documents and declares the default |
| `pyproject.toml` | registers the `integration` marker |
| `tests/test_figure_reporting_v0533.py` | legacy expectation that hardcoded TPR |

## 9. Tests run

| Suite | Result |
|---|---|
| First-frame engine, GROMACS harness, capture, wiring, GUI, comparison, figure, raw plot, preprocess | **59 passed, 1 skipped** |
| Analysis provenance / report trust / consistency / manifest / upgrade | **153 passed, 4 skipped** |
| Safe-stop state, process control, checkpoint, runner, generation handover | **90 passed** |
| Comparison plotting / reporting / colour GUI | **60 passed, 4 skipped** (earlier in this pass) |
| `py_compile` on all changed modules | clean |
| `configs/default.yaml` parse | `first_analyzed_frame` |

All skips are host limitations: symlink creation denied, or GROMACS absent.
No skip is counted as a pass.

## 10. Remaining gaps (honest list)

1. **Not verified against GROMACS numerically.** Needs the harness above on a
   machine with real `gmx` and a real TPR/trajectory.
2. The engine runs through MDAnalysis rather than `gmx rms`, so an unusual TPR
   that MDAnalysis cannot parse will now fail the RMSD branch by default.
   Setting `analysis.rmsd_reference_mode: tpr` restores the old behaviour.
3. Ligand measurement groups are the configured `Ligand_*` index groups. Whether
   those are strictly heavy-atom sets is not asserted in this pass.
4. Reference cache identity is not yet a hard gate: a changed window changes the
   recorded identity string, but there is no content-addressed validated cache
   that refuses to reuse an old artifact.
5. Multi-replica combined trajectories, catalytic geometry descriptors, joint
   PCA, DSSP and comparison residue mapping from the same specification are not
   part of this pass.
6. `analysis.rmsd_reference_mode` is only restored through the restart flow;
   the generic project-open path does not hydrate analysis widgets at all
   (pre-existing behaviour, unchanged here).
7. Installer and release archives were **not** rebuilt for this change.
