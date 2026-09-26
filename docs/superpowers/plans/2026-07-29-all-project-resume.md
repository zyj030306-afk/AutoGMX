# All-Project Checkpoint Resume Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Execute this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let any preserved AutoGMX project with `config/project.yaml` safely continue from its first incomplete preparation, simulation, analysis, or reporting stage without deleting or blindly overwriting existing results.

**Architecture:** Extend the existing content-fingerprinted `CheckpointStore`; deterministic preparation outputs are regenerated in a staging directory and adopted only when byte-identical. GROMACS stages reuse complete outputs only after current QC, and partial stages require a local `.cpt` so `mdrun -cpi -append` performs its own consistency check. Analysis reuses replica summaries only when both the summary and production inputs are checkpoint-valid. A read-only project catalog lets the GUI scan and select any project without starting concurrent writers.

**Tech Stack:** Python 3.10+, PySide6, GROMACS 2020+, pytest, JSON/YAML checkpoints.

## Global Constraints

- Preserve all existing MD, trajectory, topology, and analysis files.
- Never recover a stage from file existence alone.
- Never overwrite conflicting untracked output.
- Continue external commands as argument arrays without a shell.
- Keep GROMACS 2020+ and current Python compatibility.
- Produce one source ZIP and one SHA256 file after the full test suite passes.

---

### Task 1: Recovery evidence and report

**Files:**
- Modify: `workflow/checkpoint.py`
- Create: `workflow/resume.py`
- Test: `tests/test_resume_recovery_v0571.py`

**Interfaces:**
- Produces: `RecoveryReport.record(step, action, reason, files)` and atomic `reports/resume_recovery.json`.
- Produces: `CheckpointStore.adopt_existing(...)`, which records validator metadata only after all outputs are non-empty.

- [ ] Write tests for atomic recovery records and rejection of missing/empty outputs.
- [ ] Implement the minimal recovery report and checkpoint adoption API.
- [ ] Run the focused tests.

### Task 2: Deterministic preparation recovery

**Files:**
- Modify: `workflow/pipeline.py`
- Test: `tests/test_resume_recovery_v0571.py`

**Interfaces:**
- Consumes: `RecoveryReport` and `CheckpointStore.adopt_existing`.
- Produces: safe adoption for `input_conversion`, `structure`, and `topology`.

- [ ] Test byte-identical converted-input adoption and tamper rejection.
- [ ] Regenerate input conversion in `.staging` and compare before adoption.
- [ ] Test complete topology adoption and dependency tamper rejection.
- [ ] Rebuild topology in a temporary staging directory and compare the full declared dependency set.
- [ ] Run focused preparation tests.

### Task 3: Simulation stage continuation

**Files:**
- Modify: `workflow/simulation.py`
- Modify: `md_workflow.py`
- Test: `tests/test_resume_recovery_v0571.py`

**Interfaces:**
- Produces: adoption of a missing `grompp` marker only when a same-stage `.cpt` and non-empty `.tpr` exist.
- Produces: completed-stage adoption only after current scientific QC; partial logs without `.cpt` remain blocked.

- [ ] Test `.tpr` plus `.cpt` recovery and generated `-cpi/-append` arguments.
- [ ] Test that partial output without `.cpt` is preserved and rejected.
- [ ] Set stale `running/pausing` stage state to `interrupted` when `resume` starts.
- [ ] Run focused simulation and state-machine tests.

### Task 4: Replica and ensemble analysis continuation

**Files:**
- Modify: `analysis/pipeline.py`
- Test: `tests/test_resume_recovery_v0571.py`

**Interfaces:**
- Produces: per-replica checkpoint validation keyed to TPR/XTC/EDR/index inputs.
- Produces: ensemble checkpoint validation keyed to all replica summaries.

- [ ] Test that a valid completed replica is loaded without rerunning analysis.
- [ ] Test that changed production inputs invalidate replica reuse.
- [ ] Skip valid ensemble aggregation and continue only the first incomplete replica/task.
- [ ] Run focused analysis tests.

### Task 5: Multi-project catalog and GUI selection

**Files:**
- Create: `workflow/project_catalog.py`
- Modify: `app/gui/main_window.py`
- Test: `tests/test_project_catalog_v0571.py`

**Interfaces:**
- Produces: `scan_projects(root) -> list[ProjectResumeEntry]` with config path, project root, progress, checkpoint availability, and active-process hint.
- Consumes: one selected catalog entry in the existing single-project resume launcher.

- [ ] Test recursive discovery, duplicate suppression, old/new project loading, and unreadable configs.
- [ ] Add “scan project folder” and a selectable project dialog; never launch multiple writers.
- [ ] Run focused catalog and GUI import tests.

### Task 6: Regression, version, and release

**Files:**
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: packaging metadata containing `0.5.70`

- [ ] Run all resume, simulation, analysis, catalog, and GUI tests.
- [ ] Run the full pytest suite.
- [ ] Synchronize version `0.5.71` only after tests pass.
- [ ] Build exactly one source ZIP and write its SHA256 sidecar.
- [ ] Verify archive paths, version files, and hash.

## Self-review

- Spec coverage: preparation, system preparation, all MD stages, replicas, analysis, report handoff, old/new project selection, safe stop, and cross-version state migration are covered.
- Safety: no task permits existence-only adoption; deterministic compare, checkpoint evidence, GROMACS CPT validation, or current QC is mandatory.
- Placeholders: none.
- Type consistency: project catalog returns one immutable entry; recovery report and checkpoint APIs are shared by all callers.
