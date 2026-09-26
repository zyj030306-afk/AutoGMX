# Portable Linux/HPC Execution Bundle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an additive Windows GUI/CLI export that creates a thin, path-portable Linux/HPC tar.gz handoff while keeping the target AutoGMX workflow, scheduler ownership, checkpoint/resume, and scientific configuration authoritative.

**Architecture:** A pure Python exporter in `server/portable_bundle.py` collects only schema-referenced files, rewrites known path fields relative to `config/project.yaml`, computes a path-free bundle scientific projection, and writes a deterministic manifest/checksum set. A small generated launcher/verifier calls the target server's existing AutoGMX CLI after ordered bootstrap and performs fail-closed checks; the GUI and CLI both call the same exporter.

**Tech Stack:** Python 3.10+, PyYAML, standard-library `tarfile`/`hashlib`/`subprocess`/`pathlib`, existing PySide6 GUI, Bash LF scripts, existing AutoGMX pipeline/checkpoint/runtime APIs.

## Global Constraints

- Keep the existing `project.yaml` schema unchanged, including `hardware`, `execution`, and `wsl`.
- Keep `project.yaml`, `server_profile.yaml`, and `runtime_environment.json` separate.
- Thin bundle only: do not ship Python, Conda, GROMACS, AmberTools, CUDA, `workflow/`, `server/`, or a second AutoGMX/scheduler/checkpoint system.
- Support `auto`, `slurm`, and `local`; do not add a formal PBS backend unless an existing backend is reused.
- Never silently alter scientific fields or infer missing P450 oxidation/spin/multiplicity/axial-ligand state.
- Never delete or migrate checkpoints, logs, trajectories, runtime metadata, or completed outputs.
- Server profile secrets, Windows absolute paths, archive traversal, symlink escapes, and force-field mismatches are export blockers.
- Bootstrap command order is preserved exactly as confirmed; no implicit `LD_LIBRARY_PATH` pollution or dependency installation.
- Shell scripts are UTF-8/LF and executable in the tarball; all other files are UTF-8/0644.
- Target execution must delegate to the installed AutoGMX CLI/API; never call `gmx mdrun`, `sbatch`, or `qsub` as an alternate workflow.
- Compatibility language must say “Portable Linux/HPC execution bundle with target-environment validation”, not “runs on any Linux server”.

## Task 1: Core bundle data model, profile validation, and path-safe scientific projection

**Files:**
- Create: `server/portable_bundle.py`
- Create: `server/__init__.py` export additions only if needed
- Test: `tests/test_portable_bundle_core_v0617.py`

**Interfaces:**
- `export_execution_bundle(config_path: Path, output_path: Path, server_profile: Mapping[str, Any] | None = None, *, mode: str = "new-run") -> ExportResult`
- `validate_server_profile(profile: Mapping[str, Any]) -> list[Diagnostic]`
- `build_bundle_scientific_projection(config: Mapping[str, Any], input_hashes: Mapping[str, str]) -> dict[str, Any]`
- `inspect_project_inputs(config_path: Path) -> CollectedInputs`

- [ ] **Step 1: Write failing tests** for profile secret rejection, reserved scientific-key rejection, missing input blocking, Windows/UNC path detection, deterministic collision names, directory collection, path-free projection, and HEM/P450 preservation.
- [ ] **Step 2: Run the focused tests** and verify they fail because the service does not exist.
- [ ] **Step 3: Implement the service** with explicit known path-field traversal for project input, ligand, heme/MCPB/QM/MM, buffer/solution, topology, and analysis references. Resolve symlinks into regular copied content or block them; reject paths outside the project/input roots unless explicitly referenced and safely copied. Rewrite copied fields to `../inputs/<portable-name>` or `../inputs/<directory>/` without string replacement.
- [ ] **Step 4: Implement `build_bundle_scientific_projection`** from canonical input content hashes plus forcefield/environment/heme/ligand/simulation/QM/topology identity; omit all absolute paths, host/scheduler/resource/module/walltime values. Preserve `coordination_links`, `covalent_crosslinks`, `heme_type_suggestion`, route, and MCPB identity.
- [ ] **Step 5: Run the focused tests** and confirm PASS, including a P450 Fe–Cys coordination round trip and a force-field mismatch blocker.

## Task 2: Manifest, checksums, tar writer, and archive portability

**Files:**
- Modify: `server/portable_bundle.py`
- Create: `tests/test_portable_bundle_archive_v0617.py`

**Interfaces:**
- `manifest.json` schema version 1 with bundle ID, creator/version, platform, project/server profile paths, required capabilities, scientific projection digest, and file records.
- `SHA256SUMS` excludes itself and records manifest/config/input/launcher/script hashes.

- [ ] **Step 1: Add failing archive tests** for required tree, UTF-8/LF, POSIX modes (scripts 0755, other files 0644), no absolute/traversal/symlink entries, no Windows paths in authoritative config, and tamper detection.
- [ ] **Step 2: Implement a tar.gz writer** that explicitly sets `TarInfo.mode`, normalizes member names under `<project>-linux-job/`, and writes no directory escape or symlink entry.
- [ ] **Step 3: Generate `manifest.json`, `SHA256SUMS`, `BUNDLE_VERSION`, and UTF-8 `README.txt`** after rewriting configs; hash manifest/config/input/launcher/scripts but never checksum files themselves.
- [ ] **Step 4: Add archive verification helpers** used by tests and by the generated launcher; ensure repeated exports with the same content have equal scientific projection and stable relative file names.
- [ ] **Step 5: Run archive tests** and verify tar metadata and SHA256 tamper failure.

## Task 3: Thin target launcher, bootstrap, dependency plan, runtime provenance, and scheduler preview

**Files:**
- Create: `server/bundle_templates/bundle_runner.py`
- Create: `server/bundle_templates/bundle_verify.py`
- Create: `server/bundle_templates/run.sh`
- Create: `server/bundle_templates/status.sh`
- Create: `server/bundle_templates/resume.sh`
- Create: `server/bundle_templates/server_bootstrap.sh`
- Modify: `server/portable_bundle.py`
- Test: `tests/test_portable_bundle_runtime_v0617.py`

**Interfaces:**
- Launcher commands: `check`, `dry-run`, `run`, `status`, `resume`.
- `bundle_verify.py` reports `REQUIRED/PASS`, `REQUIRED/MISSING`, `OPTIONAL/AVAILABLE`, `OPTIONAL/MISSING`, and `NOT_APPLICABLE`.
- Runtime provenance path: `reports/runtime_environment.json`.

- [ ] **Step 1: Add failing harness tests** for Python >=3.10, AutoGMX discovery order (profile root, `AUTOGMX_ROOT`, safe executable lookup), GROMACS candidate order plus real `--version`, Slurm auto detection (`sbatch/squeue/scancel`), local fallback, module initialization diagnostics, conditional MCPB/AmberTools/CP2K checks, and secret-free provenance.
- [ ] **Step 2: Implement ordered bootstrap** that sources only confirmed commands, checks `type module`, attempts configured discoverable Lmod/Environment Modules initialization, and never installs packages or injects `LD_LIBRARY_PATH`.
- [ ] **Step 3: Implement side-effect-free `--check`**: verify hashes/portability, discover Python/AutoGMX/GROMACS, run actual version/help probes, derive conditional dependency plan, detect scheduler, write sanitized provenance, and invoke only target AutoGMX validation/doctor in a documented read-only mode.
- [ ] **Step 4: Implement `--dry-run`** as check plus resource/stage/scheduler preview, with no prepare, calculation, submission, or MD.
- [ ] **Step 5: Implement `run`, `status`, and `resume`** as thin delegation to target `autogmx`/`autogmx-workflow`/configured wrapper, with new-run output root and existing runtime/checkpoint metadata left authoritative. Guard duplicate active jobs and completed stages by querying existing AutoGMX status/runtime data, not `pgrep` or a new state machine.
- [ ] **Step 6: Run runtime tests** against mocked executables and a Linux shell harness; assert broken `--version`/`MCPB.py -h` fails closed.

## Task 4: Shared CLI export command and Windows GUI dialog

**Files:**
- Modify: `md_workflow.py` (add `export-linux` parser/dispatch only)
- Create: `app/gui/linux_export_dialog.py`
- Modify: `app/gui/main_window.py` (button/action and dialog wiring only)
- Test: `tests/test_portable_bundle_cli_gui_v0617.py`

**Interfaces:**
- CLI: `md_workflow.py export-linux --config PROJECT_YAML --output ARCHIVE [--server-profile PROFILE]`.
- GUI dialog returns profile/resource/bootstrap selections and calls `export_execution_bundle`.
- Confirmation summary displays scientific configuration, execution target, bootstrap commands, and `Export`/`BLOCK` status.

- [ ] **Step 1: Add failing CLI/dialog tests** for auto/slurm/local choices, saved profile loading, custom Python/GROMACS fields, visible bootstrap commands, output selection, and no mutation of `project.yaml`.
- [ ] **Step 2: Implement CLI dispatch** without opening a project lock or running scientific calculations; print structured `ExportResult` JSON and nonzero on blockers.
- [ ] **Step 3: Implement a small Qt dialog** with execution platform, profile selector/save, Python/GROMACS controls, HPC resources, ordered advanced bootstrap text, and final scientific/execution summary. Do not duplicate exporter logic in button handlers.
- [ ] **Step 4: Add “导出 Linux/HPC 任务”** near the existing ProjectPage parameter/run navigation and disable it only while the project workflow is actively mutating files.
- [ ] **Step 5: Run GUI/CLI tests** with mocked file dialogs and exporter service.

## Task 5: Server profile persistence, documentation, and release integration

**Files:**
- Create: `config/server_profile.yaml` default template (execution-only fields)
- Modify: `server/README.md`
- Modify: `docs/releases/v0.6.17.md`
- Modify: `packaging/build_release_archives.py` only if release tests need the new source/docs files
- Create: `docs/reports/portable-linux-hpc-execution-bundle-v0617.md`
- Test: `tests/test_portable_bundle_release_v0617.py`

**Interfaces:**
- Default profile uses `scheduler: auto`, `python.executable: auto`, `autogmx.root: auto`, `gromacs.executable: auto`, blank partition, one node/rank, and reasonable OpenMP default.
- No personal paths, passwords, tokens, private keys, cookies, API keys, or secrets.

- [ ] **Step 1: Add failing release tests** for default profile boundaries, README command examples, no real server hardcoding, and bundle source inclusion.
- [ ] **Step 2: Implement profile save/load validation** and document the thin bundle limitations, target compatibility requirements, no auto-install behavior, and new-run semantics.
- [ ] **Step 3: Write the final report** with architecture, modified files, real bundle tree, usage, complete test counts, compatibility matrix, and explicit `NOT IMPLEMENTED`/`NOT TESTED`/`BLOCKED` limitations.
- [ ] **Step 4: Run release-focused tests** and source compilation.

## Task 6: Phase-gated full verification and real smoke harness

**Files:**
- Create: `tests/test_portable_bundle_smoke_v0617.py`
- Modify: none unless verification reveals a defect

- [ ] **Step 1: Run `python -m compileall app workflow server`**.
- [ ] **Step 2: Export a real protein-only fixture** and verify tar layout, hashes, LF/modes, no Windows paths, and a Linux shell `bash run.sh --check` using mocked target tools.
- [ ] **Step 3: Run protein+ligand, duplicate basename, Unicode/space/parenthesis, missing input, symlink/path escape, SHA256 tamper, Slurm/local, conditional dependency, active/completed/checkpoint, and P450/MCPB round-trip tests.
- [ ] **Step 4: Run the full suite with a workspace basetemp** and report passed/failed/skipped/xfailed/not-run without relabeling external-tool or real-HPC checks.
- [ ] **Step 5: Build and reopen the final source/Linux release artifacts**, recording SHA256 hashes and the bundle smoke result.
