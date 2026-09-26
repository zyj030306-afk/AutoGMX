# Resume Topology Recovery and MD Dashboard v0.5.75 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Execute this plan inline task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Safely continue post-solvation projects whose root topology contains generated solvent/ion rows, then show the continued task in the normal MD progress page with live CPU, memory, GPU, VRAM, physical-time and ETA telemetry.

**Architecture:** Keep strict semantic comparison for root topology directives, includes, parameters, proteins, ligands and unknown molecule counts, but canonicalize only the known post-solvation `[ molecules ]` rows before recovery comparison. Reuse the existing `ProjectPage` telemetry timer for homepage-launched resume processes; `MainWindow` remains the process owner and forwards logs, stop requests and terminal state into that page.

**Tech Stack:** Python 3.10+, PySide6, GROMACS 2020+, pytest, YAML/JSON checkpoints.

## Global Constraints

- Preserve old project files and never blindly overwrite a topology.
- Ignore count differences only for known generated solvent, ion and explicit-buffer molecule types.
- Keep protein, ligand, include, parameter and unknown molecule comparisons strict.
- Do not modify the user's external F: project, GROMACS installation or WSL environment.
- Publish exactly one `AutoGMX-Source-v0.5.75.zip` and one SHA256 sidecar.

---

### Task 1: Stage-aware root topology recovery

**Files:**
- Modify: `workflow/pipeline.py`
- Modify: `tests/test_resume_recovery_v0571.py`

**Interfaces:**
- Produces: `_dynamic_molecule_names(config, topology_data) -> set[str]`.
- Produces: `_canonical_root_topology(path, dynamic_molecules=...) -> tuple`.

- [x] Add a failing test showing `SOL`, standard ions and the configured explicit-buffer moleculetype may differ after solvation/genion.
- [x] Add a control assertion showing a protein count change remains a scientific mismatch.
- [x] Canonicalize only known dynamic `[ molecules ]` rows during staged root-topology comparison and diff generation.
- [x] Run the focused resume tests and confirm all pass.

### Task 2: Route homepage resume into the MD dashboard

**Files:**
- Modify: `app/gui/main_window.py`
- Create: `tests/test_resume_dashboard_v0575.py`

**Interfaces:**
- Consumes: `ProjectPage.monitor_external_resume(project_root, config_path, config, started_at, stop_callback)`.
- Consumes: `ProjectPage.finish_external_resume(code, cancelled=...)`.
- Produces: `MainWindow.main_tabs: QTabWidget` for deterministic page switching.

- [x] Test external-resume page selection, telemetry timer activation, stop-button state and final cleanup.
- [x] Route the MD-page stop button to the homepage process owner's safe-stop callback.
- [x] Include external resume in active-workflow and close-window guards.
- [x] Switch to the MD tab before starting `md_workflow.py resume` and forward its merged output into the MD log.
- [x] Finish the shared dashboard state for success, cancellation and failure.
- [x] Run the focused GUI tests in Qt offscreen mode.

### Task 3: Regression, version and release

**Files:**
- Modify: all existing version-bearing source, installer and documentation files.
- Create: `MODIFIED_FILES_V0575.md`
- Create: `PYTHON_TEST_REPORT_V0575.md`

**Interfaces:**
- Produces: version-consistent v0.5.75 source tree and one source archive plus SHA256.

- [x] Run focused resume and GUI tests.
- [x] Run the complete pytest suite.
- [x] Change exact v0.5.74 version references to v0.5.75 without altering unrelated historical notes.
- [x] Record modified files and verified test results.
- [x] Build the source-only archive and independently verify its SHA256.

## Self-review

- Spec coverage: the topology blocker, automatic MD-page jump, all requested resource metrics, physical progress, ETA, safe stop and release packaging are represented.
- Safety: canonicalization is an allow-list, not an existence-only recovery bypass.
- Placeholder scan: no deferred implementation steps or undefined interfaces.
- Type consistency: `MainWindow` owns `QProcess`; `ProjectPage` owns telemetry display and receives only a stop callback.
