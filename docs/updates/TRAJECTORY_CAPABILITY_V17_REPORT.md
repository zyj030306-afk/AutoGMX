# Trajectory Capability V17 — source and runtime validation

Date: 2026-09-30. Scope: AutoGMX v0.6.27 source. The user-supplied
single-frame/low-frame specification is the behavior contract. Source tests
use synthetic trajectories and command runners; no real EM or production MD
GROMACS execution is claimed.

## Implementation evidence

| Question | Source-level answer |
| --- | --- |
| Why did one-frame input produce blank-looking charts? | A one-point `ax.plot` had no marker, so only axes were visible. |
| How does `plot_xvg` draw a point now? | Shared `render_series` uses a visible scatter marker for each finite singleton segment; it never duplicates a point. |
| How is `n=0` handled? | No ordinary chart is saved when all Y data are nonfinite or no numeric rows exist; the plot attempt reports no data. Raw XVG/CSV export remains independent. |
| What is the profile? | Immutable `TrajectoryCapabilityProfile` records selected interval, selected count, role counts, requested metric decisions, reference mode and preflight/realized stage. |
| Which frame count is used? | The selected analysis time interval, not the original trajectory total. Indexed timestamp bisection supports nonuniform frame times without a full coordinate scan. |
| Is actual evidence used? | Yes. Stage A uses reader metadata; Stage B reconciles materialized role and heavy-sampling counts. A role-specific guard is also applied to receptor-relative ligand RMSD/RMSF. |
| Geometry, aligned and heavy counts? | `processed.trajectory_roles.geometry/aligned.frame_count`; heavy count from `sampling.heavy_analyses.actual_sampling.frame_count`. SASA and receptor-relative ligand counts use their trajectory-role evidence. |
| RMSF, PCA, DCCM and clustering at one frame? | `NOT_APPLICABLE` with `INSUFFICIENT_TEMPORAL_FRAMES`; no relevant GROMACS command is launched. |
| First-frame-reference RMSD at one frame? | `NOT_APPLICABLE` with `SINGLE_FRAME_TRIVIAL_SELF_REFERENCE`; a self-comparison zero is not published as stability. |
| TPR-reference RMSD at one frame? | `SNAPSHOT_ONLY`; one structural deviation from the TPR reference is allowed without temporal interpretation. |
| FEL and basins? | `NOT_APPLICABLE_DEPENDENCY` with `PCA_PROJECTION_UNAVAILABLE` when the numerical heavy trajectory has only one frame. |
| Animation at one frame? | `NOT_APPLICABLE`; MP4 encoding is not launched. |
| Static metrics? | SASA, Rg, distance, contacts, H-bond count, secondary structure and residue geometry remain runnable as snapshots when their underlying algorithms can produce the result. |
| Dataset status? | Deliberate metric-level non-applicability is not a dataset failure; static metric outcomes can still produce a successful dataset. |
| Comparison? | Deliberate not-applicable metrics stay metric-level; both sides are `not_applicable_both`, one side identifies that side. Snapshot and dynamic aggregate semantics are incompatible and are not quantitatively compared. Unknown legacy temporal identity is not silently guessed. |
| Insight/report? | A single time-axis point reports its value and `n=1`, never SD=0, occupancy, trend, stability or convergence. The frozen result and CSV rows carry snapshot semantics. |
| Performance boundary? | No additional full-coordinate pass is introduced to count frames. Normal indexed readers use `len` and O(log N) indexed timestamp lookups for bounded intervals; old in-memory test readers with an existing `times` array remain supported. |
| Scientific generation? | Bumped to `v0.6.27-trajectory-capability-v17`: the scientific decision to suppress degenerate dynamics changes report/cache semantics. PBC, sampling stride and numerical formulas are unchanged. |

## Verification gate

Final validation was completed on 2026-09-30 with Python 3.14.5 on Windows.
The source and version stayed unchanged throughout the complete regression.
`TEMP`/`TMP` and pytest's `--basetemp` were separate, isolated directories;
pytest's cache provider was disabled. Earlier interrupted runs and runs made
while source/version changed are not release evidence.

| Check | Final evidence |
| --- | --- |
| Complete source regression | 4,072 passed, 33 skipped, 2 xfailed, 117 warnings; 12 subtests passed; 1,352.50 seconds. |
| Complete JUnit record | 4,119 test cases including subtests, 0 failures, 0 errors; 35 skipped XML entries include the 2 xfails. |
| V17 capability module within the complete run | All 13 tests passed. |
| Independently extracted source ZIP | 14 capability/plotting/standalone single-frame tests passed, with 1 synthetic-XTC destructor warning. |
| `python -m compileall -q .` | PASS in the independently extracted reviewed source tree; unrelated local pytest scratch trees are not source. |
| Release version consistency | PASS, version 0.6.27. |
| Source ZIP | Manifest, per-file SHA-256, CRC, payload identity, safe paths and required V17 files verified; 1,029 source files plus the manifest. |
| Linux TAR.GZ | 974 regular-file entries, payload identity, safe paths, SHA-256 sidecar and required V17 files verified; 5 executable entry scripts have LF line endings. |
| Shell syntax | PASS for 9 tracked Linux/HPC shell scripts using Git Bash on Windows; this is not native Linux execution. |
| Documentation / diff hygiene | Local links in 7 release documents checked; `git diff --check` passed. |

The complete stdout log and JUnit are retained under the local validation
directory `AutoGMX-Pytest-V17/final6-evidence`. The detached PowerShell wrapper
did not retain the child's numeric exit code (`null` in `result.json`); the
complete pytest summary and JUnit's zero failures/errors are the full-run
evidence, not an invented exit-code value.

The 33 skips cover missing symlink privileges, Windows-versus-POSIX checks and
unavailable real GROMACS. The two existing wheel-propagation xfails describe
Qt 6.11.2 offscreen behavior; native desktop wheel propagation remains a user
validation item. The 117 warnings are retained in the log, including synthetic
MDAnalysis reader/type/mass/offset warnings and pytest's JUnit property warning;
this is not a warning-free or real-GROMACS run.

Both archives exclude the three pre-existing local-only design drafts, Git
metadata, bytecode/test caches and generated runtime/release outputs. Archive
verification is repeated after the final report update and rebuild. Checksums
are supplied in adjacent `.sha256` files, not embedded in a report contained
inside the archive itself.

```text
TRAJECTORY_CAPABILITY_SOURCE_GATE: PASS
TRAJECTORY_CAPABILITY_RUNTIME_GATE: USER_VALIDATION_REQUIRED
REAL_SINGLE_FRAME_EM_GROMACS: NOT RUN
REAL_MULTIFRAME_MD_GROMACS: NOT RUN
```

Real runtime validation must confirm the GUI prompt on the user's one-frame EM
input, absence of `gmx covar`, `anaeig`, `cluster`, RMSF/DCCM and MP4 work, a
visible marker for valid static values, and unchanged multi-frame production
MD behavior. The current machine lacks evidence for those runtime gates.
