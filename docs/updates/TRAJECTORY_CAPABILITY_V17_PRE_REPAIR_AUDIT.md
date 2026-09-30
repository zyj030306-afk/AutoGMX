# Trajectory Capability V17 — pre-repair source audit

Scope: the source at `e42c418` (v0.6.26 metadata, before V17 edits). This is
an audit of behavior, not evidence from a real EM/GROMACS run.

1. `analysis/standalone.py:choose_analysis_sampling` first learns the selected
   interval count after input/index setup and cache resolution. It used `len`
   plus a uniform-`dt` arithmetic estimate for a bounded time window, so a
   nonuniform trajectory could be miscounted; full-range uses `len` directly.
2. The full selected trajectory count is also recorded there as
   `selected_interval_frames`/`source_interval_frame_count`; no unified
   scientific capability decision used it.
3. `prepare_heavy_analysis_trajectory` and `read_actual_sampling_evidence`
   record heavy sampling under `sampling.heavy_analyses.actual_sampling`.
4. `preprocess_trajectory` writes Geometry role evidence under
   `processed.trajectory_roles.geometry.frame_count`.
5. The same registry writes Aligned role evidence under
   `processed.trajectory_roles.aligned.frame_count`; standalone also reads
   aligned `sampling.actual_sampling.frame_count`.
6. `run_standard_analyses` entered `gmx covar`/`gmx anaeig` for requested PCA
   without a single-frame gate.
7. It likewise entered `gmx cluster`, allowing a trivial 1×1 matrix/NaN
   cluster statistic to reach downstream handling.
8. Requested DCCM entered a second `gmx covar` on heavy trajectory, regardless
   of whether temporal covariance was defined.
9. FEL/basins relied on a produced PCA projection and downstream failure or
   `upstream-missing`; no precomputed dependency capability existed.
10. RMSF entered `gmx rmsf`, which can produce zero fluctuation for a single
    coordinate frame and appear scientifically normal.
11. First-analyzed-frame RMSD entered the first-frame writer, yielding a
    trivial self-reference zero for one frame.
12. TPR-reference RMSD used `gmx rms`; a one-frame structural deviation is
    meaningful, but had no snapshot label.
13. Requested animation called `generate_trajectory_animation`, potentially
    encoding one frame rather than declaring animation not applicable.
14. `plot_xvg` used unmarked `ax.plot` for all series. A one-point segment
    therefore rendered as visually empty axes; a mean line and `mean ± SD`
    annotation could further misrepresent a single observation.
15. `derive_figure_insight` assigned SD=0 and `flat` trend to one point;
    `write_figure_insight` always emitted a mean/SD/trend table. Empty numeric
    XVG raised, while all-NaN series could still enter plotting and be caught
    as a generic warning instead of an explicit no-data state.
16. Comparison already recognized `not_applicable` sources and missing inputs
    at metric level, but did not distinguish capability reason sides or
    snapshot values from trajectory aggregates. Legacy outputs with unknown
    temporal semantics were not explicitly identified.

The provenance containment repair is separate and had already been committed.
EDR term discovery, gyrate-group availability and H-bond chemistry selection
remain separate from trajectory frame capability.
