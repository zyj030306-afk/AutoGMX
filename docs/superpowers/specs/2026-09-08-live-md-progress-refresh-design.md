# AutoGMX v0.6.11 Live MD Progress Refresh Design

## Context

The production MD on the remote workstation was verified to advance from step
29,805,000 (59,610 ps) to step 29,856,000 (59,712 ps), while AutoGMX remained
at step 26,772,000 (53.544 ns). The checkpoint, trajectory, energy, and log
files also continued to grow. The simulation was healthy; the monitoring path
was stale.

The current implementation collapses several different states—missing log,
temporarily unreadable log, and a readable log with no matched Step/Time
record—into `None`. `collect_simulation_progress` then converts `None` to step
zero, and `reconcile_simulation_progress` silently retains the preceding
snapshot. Meanwhile the GUI can keep a benchmark or historical ETA indefinitely
and add that unchanged duration to the current clock on every refresh. This
produces a frozen step count and a completion time that continually moves later.

## Scope and Safety

This change affects read-only progress monitoring and ETA presentation only.
It must not write to production logs, checkpoints, trajectories, energy files,
or project configuration. Installing a new package on the remote workstation is
out of scope while the current MD is running; the new package is prepared for a
later controlled upgrade.

The release version becomes 0.6.11 so that the corrected package cannot be
confused with earlier 0.6.10 archives.

## Chosen Approach

Use a bounded, status-aware log reader plus an explicit GUI ETA/freshness
tracker. This is more reliable than merely increasing the tail size and much
smaller than introducing a permanent background file-watcher thread.

### Status-aware bounded log reads

`workflow/progress.py` will expose a structured progress-read result containing:

- the latest `MdrunPoint`, when available;
- a status distinguishing `ok`, `missing`, `temporarily_unreadable`, and
  `no_complete_record`;
- bounded diagnostic metadata such as observed file size and attempted bytes.

The reader will open the file once per attempt, obtain its size from that same
open handle, and read from a bounded tail. This avoids a path-stat/open race on
a growing Windows file. Windows sharing violations receive a small, bounded
retry sequence that is short enough not to block the GUI. If the first tail
contains no complete Step/Time pair, the reader expands backward through bounded
windows up to 8 MiB. It never reads an unbounded production log into memory.

The existing public parsing helper remains compatible for callers that only
need `MdrunPoint | None`. Simulation collection uses the structured result so a
temporary read failure is never represented as genuine step zero.

### Monotonic progress reconciliation

`SimulationProgress` will carry the active log-read status without changing the
meaning of its physical progress fields. Reconciliation retains the last valid
numeric snapshot only when the new read explicitly lacks a trustworthy point.
It will report the reason to the GUI. A valid advancing point replaces the
cached snapshot immediately; a valid lower point is retained only for a genuine
same-stage rollback/truncation window.

GPU evidence is still inherited across transient head-read failures, independently
of numeric progress freshness.

### ETA and freshness behavior

Both the main project page and home-page resume view will share a small,
unit-testable ETA tracker.

- Only advancing live MD samples calibrate the live rate.
- Before two useful live samples exist, active production MD shows `正在校准`.
  An old benchmark is not presented as the current production speed.
- A newly calculated ETA is stored as a monotonic deadline. Between normal log
  writes, remaining time counts down from that fixed deadline, so the displayed
  completion time does not slide forward every second.
- The tracker records the last successful step advance. A read problem is shown
  immediately. If no trusted advance arrives for 60 seconds, the numeric ETA is
  cleared and the UI shows `进度暂不可读，正在重新校准` until a new point arrives.
- After progress resumes, stale state clears on the first advancing sample and
  ETA calibration resumes automatically.
- Benchmark and historical `Performance:` records remain available as clearly
  labelled diagnostics, but they cannot populate or preserve the live ETA for
  an active production run.

The 60-second threshold tolerates ordinary `nstlog` gaps and short Windows file
locks while ensuring a multi-minute frozen display is never presented as fresh.

### User-visible diagnostics

The status line will distinguish:

- a short writer/file-sharing delay;
- a readable tail with no complete Step/Time record;
- a valid but temporarily non-advancing step; and
- restored live progress.

Messages will state the age of the last trusted update when stale. They will not
claim that GROMACS itself is stalled based only on monitoring failure.

## Data Flow

1. The one-second GUI timer requests a simulation snapshot.
2. The bounded reader returns the latest point and explicit read status.
3. Simulation collection calculates stage and aggregate physical progress.
4. Reconciliation accepts an advancing point or retains the last trustworthy
   snapshot with a reason.
5. The shared ETA tracker consumes only advancing samples and derives a fixed
   deadline.
6. The two GUI views render the same freshness, ETA, and diagnostic semantics.

## Error Handling

- File-not-found is normal before a stage starts and is not described as a lock.
- Permission/sharing errors are retried briefly, then reported as temporary.
- A partial final write is reported as `no_complete_record`; the preceding valid
  point remains visible.
- Unexpected configuration errors continue to surface and are not reclassified
  as file-lock problems.
- Log truncation or checkpoint restart cannot make displayed progress move
  backward within the same configured stage.
- Monitoring exceptions never stop, signal, or modify an mdrun process.

## Verification

Regression coverage will include:

- an approximately 19 MiB log whose newest Step/Time record is near the end;
- a log containing appended restart banners and cuFFT failure/fallback text;
- growth between size inspection and read, using a same-handle test double;
- transient Windows sharing violations followed by a successful read;
- a readable partial final Step/Time block;
- explicit status propagation without conversion to step zero;
- monotonic reconciliation across unreadable, partial, advancing, and truncated
  samples;
- a fixed ETA deadline between log writes;
- ETA invalidation after 60 seconds without a trusted advance;
- automatic recovery on the next advancing point;
- identical behavior in the project and resume GUI paths; and
- the existing progress, restart, lifecycle, packaging, and full source suites.

After tests pass, build a complete v0.6.11 source archive, extract it to a clean
verification directory, run targeted tests from the extracted copy, verify the
archive manifest, and publish its SHA-256 checksum. Test reporting must clearly
separate source-tree results from extracted-package results.

## Acceptance Criteria

- A growing production `md.log` updates step and physical time in AutoGMX within
  the next normal refresh cycle after a complete Step/Time record is available.
- A transient failed read cannot reset progress or masquerade as step zero.
- A stale live reading is labelled with its age and loses its numeric ETA after
  60 seconds.
- The displayed completion timestamp stays fixed between progress samples and
  recalibrates only from new live evidence.
- The current remote MD is not interrupted or mutated during development,
  testing, packaging, or delivery.
