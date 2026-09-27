# RMSD reference mode: config → execution → report → comparison

> **SUPERSEDED — not the current implementation state.**
>
> This report was written while the execution default was still `tpr`. The
> default is now `first_analyzed_frame`, the GUI exposes the control, reference
> identity became a cache gate, and the GROMACS equivalence harness exists.
>
> Current source of truth:
> [`2026-09-15-rmsd-v4-final-verification.md`](2026-09-15-rmsd-v4-final-verification.md)
> (and [`2026-09-15-rmsd-v3-verification.md`](2026-09-15-rmsd-v3-verification.md)).
> Read this file only as history.

`analysis.rmsd_reference_mode` is now a first-class, validated setting.

| Layer | Behaviour |
|---|---|
| `configs/default.yaml` | Declares `rmsd_reference_mode: tpr` with the opt-in documented |
| `analysis/pipeline.py` | `configured_rmsd_reference_mode()` validates and injects the mode; unknown values raise instead of defaulting |
| `analysis/pipeline.py` | Effective-trajectory capture is enabled exactly when the mode is `first_analyzed_frame` |
| `analysis/standalone.py` | New `rmsd_reference_mode` argument normalised by `normalize_rmsd_reference_mode()` |
| `analysis/standard.py` | TPR branch records `reference_mode`, `reference_scope`, `weighting` in provenance |
| `analysis/scientific_report.py` | Reference captions are derived from recorded evidence |
| `analysis/comparison.py` | `rmsd_reference_policy()` gates multi-system aggregation |

## Report labelling

Captions previously hardcoded "TPR 参考姿势". They now resolve from the
configured mode, then from the recorded reference text, and otherwise fall back
to `旧版未记录参考…`. A record with no reference evidence is no longer labelled
as a TPR reference. This is why one v0.5.33 legacy expectation was updated.

## Comparison gating

- `first_analyzed_frame` vs `tpr` → blocked with `RMSD_REFERENCE_POLICY_MISMATCH`,
  reported before the generic "fit differs" message.
- Two `first_analyzed_frame` datasets → allowed, with an explicit
  dataset-local-reference warning.
- Two `tpr` datasets → allowed without a reference warning.
- Unrecorded/one-sided policy → allowed descriptively, warning that no
  quantitative aggregate is claimed.

## Evidence

- Reference-mode wiring and caption resolution: 21 passed.
- Analysis provenance / scientific report / consistency / manifest regression:
  135 passed, 4 skipped (host denies symlink creation).
- Comparison plotting / reporting / colour-GUI regression: 60 passed,
  4 skipped (same symlink limitation).
- `py_compile` on all changed analysis modules: clean.

## Superseded

This report was written while the default was still `tpr`. It has since been
changed to `first_analyzed_frame` per specification §17/§19, the GUI control was
added, and the GROMACS numerical-baseline harness was written. See
`2026-09-15-rmsd-v3-verification.md` for the current state.

## Remaining

- Real GROMACS numerical equivalence: still unmeasured (no `gmx` on this host).
- Reference/cache identity binding for the effective-frame artifact, heavy-atom
  ligand selection, and the shared-reader batching for many metrics remain open.
- P450 was not touched. No installer or release archive was rebuilt in this step.
