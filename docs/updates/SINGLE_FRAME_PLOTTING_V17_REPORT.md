# Single-frame plotting V17 — evidence and limitations

Before V17, the normal curve renderer called `ax.plot` without a marker. One
finite sample has no line segment, so the generated PNG/SVG looked empty even
though its XVG contained a valid row. The insight writer also represented a
one-point standard deviation as zero and called its trend flat.

The shared renderer now draws one-point finite runs as circular markers and
two-or-more-point runs as lines. It does not connect across nonfinite gaps or
duplicate observations to manufacture a line. A one-frame time-axis plot has
an explicit `Single-frame result (n=1)` label. A series with zero finite
values produces no ordinary chart; a valid one-row XVG remains available for
CSV export. Single-point insights show the value and `n=1`, with temporal SD
and trend not applicable. Mixed-length series are labelled as such and report
per-series sample counts without formatting an absent SD.

The scientific report classifies a one-point time-axis series as a snapshot,
publishes value/`n=1` rather than mean ± SD, and suppresses stability and
convergence text. This is a presentation and interpretation correction, not a
change to underlying numeric measurements. Synthetic plotting tests inspect
the marker artist, generated SVG label, no-data rejection, gap behavior and
single-point report text. The user's real EM PNG remains to be visually
checked on a real GROMACS run (`USER_VALIDATION_REQUIRED`).

## Final validation (2026-09-30)

The complete frozen-source regression finished with 4,072 passed, 33 skipped,
2 xfailed, 117 warnings and 12 subtests passed; JUnit records 0 failures and
0 errors. All 13 V17 capability/plotting tests passed in that run. An
independently extracted source archive also passed those tests and the
standalone single-frame integration test: 14 passed, 1 synthetic-XTC warning.
Its generated SASA PNG was visually inspected: the finite value has a visible
marker, `Single-frame result (n=1)` and `Temporal statistics: N/A`, with no
manufactured line or temporal SD/trend claim. This is a synthetic fixture,
not the user's real EM image.

`compileall` passed in the clean extracted source. Source ZIP and Linux TAR.GZ
payload/integrity checks passed and are repeated after rebuilding the final
reports; details and platform limitations are recorded in the
[V17 validation report](TRAJECTORY_CAPABILITY_V17_REPORT.md).

```text
SINGLE_FRAME_PLOTTING_SOURCE_GATE: PASS
SINGLE_FRAME_PLOTTING_RUNTIME_GATE: USER_VALIDATION_REQUIRED
```
