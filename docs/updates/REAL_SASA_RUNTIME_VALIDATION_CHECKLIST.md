# AutoGMX v0.6.25 — real SASA runtime validation checklist

Status: `SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED`. The following is a user-run checklist for the same approximately 120,000-atom, 200 ns, 8 GB trajectory that showed a long pause near `GROMACS sasa 已结束 (37/54)`. Do not overwrite the original input or checkpoint directory; run on a copy and retain logs.

## Capture for a reproducible comparison

| Item | Value/evidence |
| --- | --- |
| AutoGMX source package SHA-256 and commit |  |
| GROMACS version and binary SHA-256 |  |
| TPR, XTC, EDR and NDX SHA-256 |  |
| OS, CPU, RAM, storage/filesystem and scheduler |  |
| Analysis modules, time window, frame cap and ligand groups |  |
| Number of complex-context SASA outputs |  |
| First shared SASA validation elapsed time and frame count |  |
| Later common geometry cache hits |  |
| SASA/source full trajectory scans and exact SHA physical reads |  |
| Each `gmx sasa` command elapsed time and exit code |  |
| Python scientific-validation elapsed time and CPU utilization |  |
| Safe-stop click time, validator stop time, preserved XVG/checkpoint |  |
| Resume checkpoint hit and validation restart evidence |  |
| Time from task 37/54 to 38/54 |  |
| SASA XVG time/value comparison and final trust statuses |  |

Observe the task manager process name as well as GUI text: high CPU alone does not distinguish `gmx.exe` from Python. If the GUI shows a completed command and then another `gmx sasa` launch, inspect which command is active before attributing the pause to validation. The user's unavailable F: drive log was not used to claim a diagnosed live-stage cause.

Check that the GUI shows a scientific-validation substage and bounded frame progress, while the main command denominator stays unchanged. On one safe-stop trial, verify a stop within a bounded frame interval, no completed validation verdict for a partial scan, the prior successful XVG retained, and a verified command-checkpoint hit on resume followed by fresh validation. Do not infer a pass from source-level counters alone; attach `analysis_live.log`, `tables/analysis_reuse_summary.json`, command/checkpoint logs, package checksums and timing evidence to a real-run sign-off.
