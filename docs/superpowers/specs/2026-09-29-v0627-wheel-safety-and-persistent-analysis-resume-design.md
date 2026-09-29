# AutoGMX v0.6.27 — Wheel-Safe GUI Controls and Persistent Analysis Resume

## Status

User-approved design. This document combines the v0.6.26 GUI Wheel-Safe Parameter Controls V15.1 specification with the v0.6.27 Persistent Analysis Resume V16 specification, using the current repository as the source of truth.

The current repository is at AutoGMX 0.6.26. The v0.6.27 release will include both changes. Neither change alters scientific algorithms or scientific identity.

## Context and baseline

The current checkout is clean at commit 0010181, “release: AutoGMX v0.6.26 analysis closure”. The repository version check reports PASS for 0.6.26.

The production GUI currently directly constructs 62 QComboBox, 27 QSpinBox, and 23 QDoubleSpinBox controls. The relevant production modules include main_window.py, heme_panel.py, explicit_buffer_panel.py, phosphate_buffer_panel.py, residue_focus.py, linux_export_dialog.py, install_wizard.py, analysis_comparison_panel.py, and workflow_graph.py. The inspected GUI source has no existing wheel override or application-wide wheel filter.

The analysis implementation already has several useful foundations:

- AnalysisPage constructs validated standalone and batch requests.
- StandaloneAnalysisWorker owns the GUI execution boundary and calls the existing analysis workflows.
- run_standalone_analysis writes an analysis plan and a complete-analysis cache.
- CommandRunner supports verified command checkpoints and records command identity, input identity, output fingerprints, and diagnostics.
- Selected-residue, Big Thesis, comparison, and batch paths already have immutable or widget-independent request types.
- Stop requests are stored separately from the GUI, and analysis summaries and manifests already use atomic-write helpers.

These facilities are complementary, not interchangeable: the complete-analysis manifest validates a complete result; command checkpoints validate individual command outputs; the new resume request preserves the original user request across processes.

## Goals

1. Prevent ordinary mouse-wheel events from changing parameter controls while preserving parent-page scrolling and intentional keyboard, typing, button, and popup interactions.
2. Restore an interrupted single or batch analysis after AutoGMX exits by reading a frozen request from disk, checking exact inputs and trustworthy checkpoints, and continuing through the existing worker and command runner.
3. Fail closed whenever request integrity, scientific parameters, input content, checkpoint evidence, output ownership, or legacy request completeness cannot be established.
4. Keep reports, audits, release notes, and the user guide organized under docs/updates.
5. Release both changes as AutoGMX 0.6.27 without changing ANALYSIS_IMPLEMENTATION_GENERATION.

## Non-goals

- No scientific algorithm, GROMACS command, sampling definition, PBC policy, result definition, or scientific identity change.
- No wheel preference toggle, modifier-based wheel editing, global QApplication event interception, synthetic wheel-event forwarding, or post-change rollback.
- No second standalone-analysis worker, duplicate analysis engine, or resume inferred from current GUI defaults.
- No reuse based solely on output-file presence, timestamps, filenames, or saved percentage.
- No automatic search of unrelated disks for missing inputs.
- No claim of full Windows runtime validation before real Windows restart, crash, and mouse testing.
- No push to GitHub.

## Design A — wheel-safe parameter controls

### Widget boundary

Add a focused GUI module, preferably app/gui/safe_inputs.py, defining:

- WheelSafeComboBox, derived from QComboBox.
- WheelSafeSpinBox, derived from QSpinBox.
- WheelSafeDoubleSpinBox, derived from QDoubleSpinBox.

Each class sets Qt.StrongFocus. Each wheelEvent implementation calls event.ignore() and does not call its base class implementation. This prevents wheel-based parameter mutation and delegates normal scroll navigation to Qt's parent propagation.

Production constructors in the audited GUI modules will use the explicit safe class names. Existing control ranges, defaults, items, signals, type checks, and restart/config serialization remain unchanged. The subclasses remain instances of their Qt base types.

The open ComboBox popup is not filtered or intercepted. Its item view retains native scrolling. Keyboard editing, Tab focus, direct text entry, spin arrows, and intentional popup selection remain enabled and retain normal signals.

### Regression protection

Add focused offscreen Qt tests for focused and unfocused controls, no value/index changes or mutation signals on wheel, native QScrollArea propagation, small and pixel deltas where supported, disabled controls, popup-list scrolling, keyboard and typing edits, arrow buttons, and restart/config compatibility.

Add an AST-based production-constructor policy test. Raw Qt constructors are permitted in the safe-input implementation and only in any individually documented and tested deliberate exception. Elsewhere the policy requires the safe subclasses and reports file/line locations.

### GUI audit

Before replacement, record exact constructor counts and every production use with widget type, module, container context, existing event handling, and deliberate wheel-dependent behavior in GUI_WHEEL_SAFETY_V15_PRE_REPAIR_AUDIT.md. Expected initial counts are the measured repository values above, not hard-coded assumptions.

## Design B — persistent analysis request and state

### Persistence boundary

Add a Qt-independent analysis resume module. It owns schema validation, canonical request serialization and digesting, atomic request/state writes, input identity inspection, status classification, and output-directory ownership. GUI widgets, Qt objects, callbacks, worker instances, and Python object serialization never enter the JSON files.

For one standalone analysis, persist:

- .analysis_cache/resume/request.json: immutable frozen request.
- .analysis_cache/resume/state.json: atomically updated execution state.

For a batch, persist an ordered frozen batch request and comparison request at the batch root, plus the per-job frozen request/state in each job output directory. The root state records queue state and intentionally skipped versus stop-skipped reasons. Each job output directory remains bound to one frozen scientific request.

### Frozen request contents

The request records schema version, mode, request digest, creation and software provenance, and all effective analysis inputs. Each input record includes role, original path, resolved path, file size, and exact SHA-256 content identity. Only inputs actually selected for the frozen job are included. Hash each distinct input once per freeze/inspection and propagate cancellation/progress during large-file hashing.

The frozen single-analysis request includes the user's selected analyses, time start/end and end-enabled choice, maximum analysis frames and sampling mode, RMSD reference mode, multimer mode and aggregate fingerprint, CPU limit, complex-only output choice, animation settings, report language, selected-residue request, Big Thesis request, and any other parameter that changes requested output or scientific interpretation.

The selected-residue request records stable selected residue keys, selected metrics, interaction options, reference-frame request, cutoffs, time range, frame cap, input roles, and multimer identity. The residue catalog is reconstructed only from the exact-identity-matched topology, and every saved selected key must resolve before execution. The Big Thesis request records requested plot families, source dependencies, unit/render settings, and the scientific source requirements for each family.

The batch request contains ordered, widget-independent jobs with dataset identity, inputs, standard selection, residue and Big Thesis requests, shared analysis parameters, output paths, and optional ComparisonRequest. Comparison provenance is execution/request metadata and does not become part of the scientific identity of an individual dataset.

The digest is calculated over deterministic canonical JSON excluding the digest field itself. request.json is written atomically before any analysis command or preprocessing begins and is never rewritten after launch. state.json repeats the digest and carries status, update time, last stage/message, resume count, execution provenance, batch item states, verified-input relocation mappings, and display-only progress telemetry. Progress percentages never determine reuse.

### Input verification and relocation

Inspection reads the frozen request and state without modifying either, clearing stop requests, migrating checkpoints, or taking ownership. Every input is rechecked against its frozen exact content identity.

- Existing original path with changed content produces INPUT_CHANGED and blocks resume.
- Missing original path may be explicitly relocated by the user. The candidate is accepted only when its exact content identity matches the frozen identity; same-name matching alone is never sufficient.
- A proposed replacement remains transient during read-only inspection. It is recorded in mutable state only after explicit resume confirmation and successful ownership acquisition; the immutable request and digest remain unchanged.
- A command checkpoint whose command/path/input/output identity no longer matches is not reused. In particular, a relocated input may cause a command to rerun. Resume remains safe because reuse is decided by the existing command identity contract, not by the resume UI.

### Checkpoint and complete-result boundaries

The complete-analysis manifest remains responsible for trusted complete-result reuse. CommandRunner checkpoints remain responsible for per-command reuse. The new resume request only reconstructs the original request.

Inspection must be read-only. CommandRunner currently has checkpoint validation paths that may migrate an older checkpoint into a new marker. Separate validation from optional marker publication so inspection cannot write. Legacy command checkpoint files are never edited or relabeled; a verified legacy hit may be consumed in memory without publishing a replacement marker. A checkpoint is reused only after command, executable, inputs, outputs, and output fingerprints satisfy the existing identity contract. An incomplete output without a completed trusted checkpoint reruns even if the output file exists.

For complete results, use the existing complete-analysis cache and artifact-trust validation. If the result is valid and complete, the preview offers opening results, rerunning, or copying as a new analysis; it does not present a completed task as resumable.

## Design C — ownership, worker reuse, and GUI flow

### Single-writer ownership

An output directory uses a cross-platform process lock with owner metadata. The lock is held for the writer's lifetime and is acquired for both initial analysis and resume. Active or ambiguous owners block a second writer. A process crash releases the operating-system lock; leftover owner metadata is identified as stale and may be adopted only through the explicit resume flow. Batch execution additionally owns its batch root and acquires each dataset output lock before that item runs.

Resume inspection does not acquire the writer lock. After the user explicitly confirms continuation, AutoGMX acquires the lock, revalidates the request/input state against races, clears the old analysis stop request, atomically marks state running, then starts the existing StandaloneAnalysisWorker. Stop requests are not cleared before confirmation.

### Reuse the existing analysis workflow

Reconstruct the frozen inputs and request objects from validated JSON. Launch the existing StandaloneAnalysisWorker, run_standalone_analysis, selected-residue and Big Thesis workflow functions, ComparisonWorker, and CommandRunner(resume=True). Do not implement a parallel ResumeWorker or copy the scientific pipeline.

Record execution provenance such as resumed, resume_count, prior state, verified checkpoint hits, newly launched commands, and input relocation separately from scientific identity. CommandRunner remains authoritative about actual cache hits. The GUI reports real hit/run events and derives displayed progress from verified operations; saved old percentages are never presented as recovered work.

### User flow and status results

Add a “续分析…” button to the analysis page. It opens a directory picker for a standalone output or batch root; users do not browse for internal JSON files. The preview is read-only and includes analysis mode, creation/version provenance, original request, input identities, current state, verified checkpoint evidence, pending work, and whether continuation is allowed.

The inspection result uses explicit statuses, including RESUMABLE_EXACT, RESUMABLE_RELOCATED_INPUTS, COMPLETED, INPUT_MISSING, INPUT_CHANGED, SCIENTIFIC_MISMATCH, LEGACY_RECOVERY_POSSIBLE, LEGACY_INSUFFICIENT_INFORMATION, CORRUPT_RESUME_MANIFEST, and UNTRUSTED_OUTPUT_DIRECTORY.

Loading a resumable request restores the frozen values and locks scientific controls against silent edits. A user who wants changed parameters chooses “复制为新分析”, which uses a new output directory. Missing inputs are relinked only by explicit browse-and-verify actions. Inspection errors are displayed as actionable explanations and never crash the GUI.

## Batch, comparison, and legacy behavior

Batch resume validates each SUCCEEDED dataset's final trusted result before skipping it. CANCELLED and PENDING items run again. A FAILED item requires an explicit retry decision. Items marked SKIPPED due to safe stop become PENDING; intentionally skipped items remain skipped with their reason.

The saved ComparisonRequest resumes only after its required datasets have validated successfully. A trusted completed comparison is not rerun without need.

Legacy v0.6.25/v0.6.26 recovery reads only existing analysis plans, summaries, complete-cache manifests, sampling records, command checkpoints, and batch summaries. It creates resume metadata only when the full scientific request and relevant input identities can be proven. Missing RMSD reference, multimer settings, selected analyses, time range, or input identity makes migration LEGACY_INSUFFICIENT_INFORMATION. Presentation-only omissions may be confirmed by the user and recorded as migration provenance. Legacy checkpoints are not edited.

## Error handling and invariants

- Unknown schema versions fail closed unless an explicit migration exists.
- Corrupt JSON, digest mismatch, changed same-path inputs, unresolved required inputs, and scientific mismatch block execution.
- A resume request cannot overwrite an output directory already bound to another request digest.
- Input identities are rechecked after ownership acquisition to prevent time-of-check/time-of-use replacement.
- Inspection performs no writes and leaves stop requests untouched.
- State updates are atomic; an interrupted write cannot publish partial JSON.
- Worker failure or safe stop updates state to failed or cancelled without changing request.json.
- New analysis may clear its own stale stop request under the existing new-run flow; resuming an old run clears it only after explicit confirmation and lock acquisition.

## Documentation and release

Update USER_GUIDE.md and add docs/updates/RELEASE_NOTES_v0.6.27.md.

Keep audits and task reports in docs/updates:

- GUI_WHEEL_SAFETY_V15_PRE_REPAIR_AUDIT.md
- GUI_WHEEL_SAFETY_V15_REPORT.md
- WINDOWS_WHEEL_SAFETY_VALIDATION_CHECKLIST.md
- ANALYSIS_RESUME_V16_PRE_REPAIR_AUDIT.md
- ANALYSIS_RESUME_V16_REPORT.md

Use the repository's versioning workflow to update active version metadata to 0.6.27. Keep ANALYSIS_IMPLEMENTATION_GENERATION unchanged because this release does not change scientific behavior. Do not claim real Windows runtime validation before the user performs the specified manual restart/crash and mouse checks.

## Verification plan

### Wheel controls

- Safe widget unit tests verify no wheel-driven mutation or signals in focused and unfocused states.
- A real offscreen QScrollArea test verifies Qt-native parent scrolling.
- Intentional keyboard, typing, spin-button, combo-popup selection, popup wheel, and restart/config paths remain functional.
- AST policy verifies no unauthorized production raw constructors.

### Persistent resume

Tests cover freeze-before-worker ordering, disk-only restart reconstruction, immutable request/digest, atomic state, read-only inspection, stop-marker timing, exact input changes, identical relocation, wrong replacement, scientific parameter mismatch, complete-result handling, incomplete outputs without checkpoints, valid command-checkpoint reuse, partial postprocessing, corrupt/unknown manifests, single-writer and stale-owner behavior, repeated stop/resume, selected-residue and Big Thesis restoration, batch status recovery, failed-item retry choice, stop-skipped versus intentional skip, comparison gating, and fail-closed legacy migration.

### Release gates

Run focused wheel tests, relevant GUI/restart/analysis/checkpoint/batch/comparison/residue regressions, full pytest, compileall, and packaging/version consistency checks after the final source edit. Source tests and automated checks are reported separately from real Windows mouse/restart/crash and real GROMACS workload validation. Until the manual Windows gates are performed, runtime validation remains USER_VALIDATION_REQUIRED.
