# AutoGMX 0.5.94 Python test report

Date: 2026-08-20

## Environment

- Python 3.12.13
- Matplotlib 3.11.1
- pytest 9.1.1
- Platform: Windows

## Results

- New RMSD presentation regressions before implementation: 2 failed and 2 passed, confirming the 0.5.93 title/derived-layer behavior was detected.
- Focused RMSD, scientific-report, analysis-upgrade and ensemble regression set after implementation: 43 passed in 22.65 seconds.
- Version, installer, deployment and packaging regression set: 16 passed in 1.22 seconds.
- Full source compilation: passed.
- Complete pytest suite: 975 passed plus 12 passed subtests in 96.16 seconds; no failures.

## RMSD verification

- Single-trajectory RMSD axes contain exactly one Matplotlib line with the unchanged XVG Y values and the existing ps-to-ns display conversion.
- Title is `RMSD`; axes are `Time (ns)` and `RMSD (nm)`; the upper-left legend is `RMSD (nm)`.
- No mean line, moving-average line or `Key result` text box is present on the RMSD time-series figure.
- Three-replica RMSD contains exactly three independent raw lines labelled `Replica 1`, `Replica 2` and `Replica 3`, with no cross-replica mean line.
- PNG, SVG, PDF, TIFF, CSV, `.analysis.json` and `.analysis.md` outputs were generated and checked.
- A deterministic PNG preview was visually inspected for title, axes, legend position, single raw curve and absence of overlays.
- A non-RMSD gyration regression confirms the pre-existing mean, moving average and statistics text remain unchanged for other metrics.

## Scientific and workflow scope

No MD simulation was run for this presentation-only release. Tests confirm the change is confined to analysis plotting and release metadata. RMSD inputs and values, force fields, MDP, TPR, GROMACS commands, trajectories, `.cpt` files, command checkpoints and recovery behavior were not modified.
