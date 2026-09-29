# Persistent analysis resume v16 — pre-repair source audit

Date: 2026-09-29  
Scope: source inventory only. This audit makes no behavioural change and does not claim a real Windows restart/crash or a real GROMACS workload validation.

## Contract baseline and compatibility boundary

`ANALYSIS_IMPLEMENTATION_GENERATION` is currently the literal
`"v0.6.26-analysis-closure-v15"` (`analysis/scientific_identity.py:13`), and
the standalone plan includes it in its scientific payload
(`analysis/standalone.py:1057`). It is a scientific-identity boundary and is
not changed by this audit.

The existing analysis persistence is output/result oriented, not an
interrupted-request journal:

| Artifact | Existing writer / meaning |
| --- | --- |
| `analysis_plan.json` | Written before preprocessing and rewritten after actual sampling/effective trajectory evidence (`analysis/standalone.py:2190-2212`, `2304-2325`, `3066-3070`). |
| `analysis_summary.json` | Final publication summary; its control identity is registered in `PUBLICATION_CONTROL_PATHS` (`analysis/artifact_manifest.py:25-32`), and combined residue/Big-Thesis output may replace it (`app/gui/main_window.py:7240-7258`). |
| `.analysis_cache/commands/*.json` | Exact command-output checkpoints created/reused by `CommandRunner`; see checkpoint migration below. |
| `logs/analysis_live.log`, `logs/commands.log` | GUI live/session log and command log; the live log is overwritten at each GUI start (`app/gui/main_window.py:10937-10960`). |
| `batch_analysis_summary.json`, `batch_analysis_report.html` | Atomically written batch queue snapshot/report (`analysis/batch_analysis.py:150-185`, `189-281`) from `_write_batch_summaries` (`app/gui/main_window.py:11730-11741`). |
| `comparison/comparison_request.json` | Comparison request, written only after comparison computation has begun (`analysis/comparison.py:663-671`). |

There is no analysis-run `request.json` or analysis-run `state.json` write in
the listed analysis GUI/worker source. `workflow_state.json` belongs to the
separate workflow state machine (`workflow/state_machine/store.py:87-97`),
whose `initialize` records workflow nodes and may preserve a workflow
`execution` object (`workflow/state_machine/store.py:116-150`); it is not an
analysis-page resume record.

## Single-analysis request and worker boundary

`AnalysisInputs` holds topology, trajectory, coordinates, energy, index,
ligand-residue selection/primary identity, support/candidate files, selected
roots, scan summary, project status, and warnings
(`analysis/standalone.py:157-195`). Its runnable contract requires topology
and either trajectory or coordinates (`174-181`).

The core worker call is `run_standalone_analysis(inputs, output_dir,
selection, ...)`. Its explicit request surface is: time window; GROMACS
executable; language/progress; animation frame cap/FPS; analysis frame cap and
heavy-analysis sampling mode; free-energy temperature; contact and clustering
cutoffs; PCA mass weighting; CPU threads; complex-only export; multimer mode;
effective-reference capture; RMSD reference; system type; and SASA assembly
policy (`analysis/standalone.py:1925-1953`). The routine normalizes selected
analyses, converts the ns window to ps, and selects the multimer aggregate
identity (`1960-1994`). It writes planned selection, time range, sampling,
capabilities, output options and scientific definitions into the plan
(`2190-2212`), then records actual/effective sampling and rewrites the plan
(`2242-2325`).

`StandaloneAnalysisWorker` freezes GUI scalar values in its constructor:
inputs/output/selection, window, executable/language, animation controls,
frame cap, CPU limit, complex-only mode, RMSD reference, multimer identity,
optional selected-residue request, optional Big-Thesis request, and
`big_thesis_only` (`app/gui/main_window.py:6866-6912`). In `run`, it constructs
the stoppable/resumable command runner rooted at
`<output>/.analysis_cache/commands` (`6985-7012`) and hands the standard
subset to `run_standalone_analysis` with the corresponding options
(`7043-7061`). It subsequently hands the immutable selected-residue request
to `run_selected_residue_workflow` (`7097-7108`) and the immutable Big-Thesis
request plus discovered standard sources to `run_big_thesis_plots`
(`7163-7197`). The latter stages are merged into/rewrite the shared summary
as noted above.

The selected-residue request is already a frozen model containing topology,
trajectory, coordinates, ligands/catalog/selected keys, reference frame,
topology and active-VMD identities, output/GROMACS, multimer evidence,
metrics, and time window (`analysis/residue_workflow.py:129-153`). Its
interaction subrequest freezes topology, trajectory, catalog, selected keys,
and the contact/H-bond thresholds (`analysis/residue_interactions.py:69-91`).
The frozen Big-Thesis request covers output and source roots, the four
RMSD/RMSF toggles, units and rendering cap (`analysis/big_thesis_plotting.py:84-135`).

## Batch and comparison boundaries

`AnalysisBatchJob` is an ordered, frozen per-dataset request: dataset/inputs,
output directory, standard selection, selected-residue and Big-Thesis
requests, Big-Thesis-only flag, details, window, executable/language,
animation/frame/RMSD/CPU/complex-only controls, and multimer detection/
aggregate identity (`app/gui/main_window.py:7723-7747`). `_build_batch_plan`
validates all checked datasets, creates/verifies each dataset output directory,
freezes inputs and optional subrequests, and appends jobs in checked-dataset
order (`11114-11298`).

`AnalysisBatchState.create` preserves the supplied `BatchRunItem` order;
`begin_next` changes the next `PENDING` record to `RUNNING`
(`analysis/batch_analysis.py:47-101`). Completion accepts only succeeded,
failed, or cancelled (`103-127`). Crucially, `request_stop` sets
`stop_requested` and changes *every remaining `PENDING` record* to `SKIPPED`
with one finish timestamp (`129-139`). This is the current stop-path location
that marks pending records `SKIPPED`; it is not a persistent resume queue.

`_start_batch` freezes the comparison request, creates batch state from
`BatchRunItem(dataset_id, label, output_dir)`, writes a batch summary/report,
then starts the first serial job (`app/gui/main_window.py:11397-11450`). Each
job clears its analysis stop marker immediately before the worker is created
(`11452-11524`). Terminal handlers map worker success/failure/cancellation to
`SUCCEEDED`/`FAILED`/`CANCELLED` and rewrite batch summaries
(`11535-11686`).

Comparison request construction freezes reference ID, comparator IDs,
metrics, output root, and presentation colors (`app/gui/main_window.py:11300-11336`).
`ComparisonRequest` additionally defines fixed bootstrap defaults of seed
`20260909`, replicates `2000`, and optional block length (`analysis/comparison.py:67-125`).
`ComparisonWorker` creates `ComparisonEngine(request, datasets, progress,
cancelled)` and relays result/cancel/failure without its own persistence
(`app/gui/comparison_worker.py:9-46`).

## Write order before worker start

### Single GUI analysis (`AnalysisPage._run`)

After validation/request construction, the source order is:

1. Clear `<output>/...analysis stop request` via `clear_stop_request`
   (`app/gui/main_window.py:12399-12403`; deletion implementation:
   `workflow/control.py:62-68`).
2. Reset in-memory GUI state and create/overwrite
   `<output>/logs/analysis_live.log`; its header contains start time, output
   directory, and selected flags (`12403-12407`, `10937-10960`).
3. Append output/performance/start messages to that log (`12407-12423`).
4. Configure in-memory UI/thread state and construct/connect/start
   `StandaloneAnalysisWorker` (`12424-12485` and following connection lines).

Thus there is a pre-worker stop-marker deletion and log write, but no durable
analysis request/state snapshot before thread start. If the analysis
environment is not ready, `_run` instead starts the environment repair process
with `resume_analysis=True` before any analysis plan/worker is built
(`12310-12318`). `_start_analysis_environment_process` is the environment
setup hand-off (`10561-10564`); it is not analysis resume persistence.

### Batch startup

`_build_batch_plan` first creates/verifies dataset output directories
(`11120-11179`). `_start_batch` initializes in-memory batch state, writes
`batch_analysis_summary.json` and `batch_analysis_report.html`, then invokes
`_start_next_batch_job` (`11397-11450`). The latter transitions the in-memory
record to `RUNNING` through `begin_next`, clears the selected job's stop
marker, creates/overwrites that job's live log, appends messages, and then
constructs/starts the worker (`11452-11524`). No request/state JSON for
relaunch is written at either boundary.

## Command checkpoint migration side effects

`CommandRunner.can_resume` rejects missing required inputs, derives the exact
checkpoint identity, then calls `_reusable_command_checkpoint(...,
migrate=True)` (`workflow/runner.py:644-663`). Validation may write a
checkpoint: after matching a candidate's portable identity and acceptable
current output fingerprints/content, if the candidate is an older filename or
its identity differs from the current full identity, it writes a migrated
checkpoint at the current path with current fingerprints, `migrated_from`,
and (when present) stdout/stderr (`588-641`). This is a write during a
validation/reuse path, including older-version marker migration.

`CommandRunner.run` does the same reusable-checkpoint validation before
launching a command (`workflow/runner.py:1017-1059`). Therefore its resume
probe can perform that migration write before it decides to return a cached
`CommandResult`; exact identity/fingerprint revalidation and hit accounting
then occur at `1060-1086`. The atomic JSON writer used by migration creates
the parent, writes `*.tmp`, and replaces the target (`665-673`).

Existing test expectations are:

- runner checkpoints match the config hash and output existence
  (`tests/test_runner_checkpoint.py:81-91`);
- replaced inputs and modified outputs invalidate a checkpoint
  (`tests/test_checkpoint_inputs.py:8-26`);
- unchanged output content with a changed timestamp remains reusable and
  refreshes the recorded timestamp (`29-43`);
- requested output-list changes reject reuse (`46-52`);
- a legacy marker missing `output_fingerprints` is upgraded during
  `is_complete` (`55-66`);
- config-hash migration is accepted only with exact recorded inputs/outputs
  and records the old/current hashes plus basis (`69-89`), while changed or
  unrecorded inputs and changed output content reject migration
  (`91-119`).

## Evidence check and self-review

Required evidence command run from the repository root:

```powershell
rg -n 'request.json|state.json|clear_stop_request|_reusable_command_checkpoint|can_resume|SKIPPED|StandaloneAnalysisWorker|run_standalone_analysis' docs/updates/ANALYSIS_RESUME_V16_PRE_REPAIR_AUDIT.md
```

The output is recorded after this file's final edit in the task report. It
must show all contract anchors named by the task brief. Self-review completed:
all listed source areas were inspected; each behavioural statement above has
a source file and line location; report language distinguishes existing
source behaviour from proposed future persistence; no scientific algorithm,
GROMACS command, sampling/result definition, scientific identity, or
`ANALYSIS_IMPLEMENTATION_GENERATION` was changed.
