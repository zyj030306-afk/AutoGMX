# Manifest internal-lock exclusion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prevent Windows internal lock reads from blocking MD-to-analysis handoff.

**Architecture:** Filter four exact project-relative synchronization paths in the shared manifest collector. Preserve fingerprinting, file format, lock ownership, and real-data error propagation.

**Tech Stack:** Python pathlib, csv, pytest, existing native file lock.

## Global Constraints

- Exclude only `.workflow_state.lock`, `.autogmx-control/project.run.lock`, `.autogmx-control/admission.lock`, `.autogmx-control/restart.lock`.
- No broad suffix filtering, exception swallowing, dependency additions, scientific changes, remote deployment, or release replacement.
- Preserve all pre-existing dirty worktree changes.
- Execute inline as previously selected by user. The executing-plans skill is not available in this session; follow the steps directly.

## Task 1: Fix and verify the shared inventory

**Files:** Modify `workflow/project_manifest.py`; create `tests/test_project_manifest_lock_v0610.py`; create `docs/manifest-lock-fix-20260907.md`.

**Interfaces:** Consume `project_run_lock(root, check_processes=False)`, `_file_lock(path)`, `output_fingerprints(paths)`; preserve `write_file_manifest(project_root: Path) -> Path` and CSV columns.

- [x] Add a regression holding the native project lock while calling the manifest writer:

```python
with project_run_lock(tmp_path, check_processes=False):
    manifest = write_file_manifest(tmp_path)
    assert manifest.is_file()
    with pytest.raises(ProjectBusyError):
        with project_run_lock(tmp_path, check_processes=False):
            pytest.fail('second owner admitted')
```

- [x] Add parameterized checks for each of the four excluded paths, compare ordinary-file hashes, include control metadata and nested same-name files, and inject `PermissionError` from a real data read to verify it propagates without overwriting an existing manifest.
- [x] Run `python -B -m pytest -q tests/test_project_manifest_lock_v0610.py` and record the pre-fix failure.
- [x] Define the four exact relative paths as a frozen set, then add this collector condition:

```python
and path.relative_to(root).as_posix() not in _INTERNAL_LOCK_PATHS
```

- [x] Re-run the new test file and related checkpoint, project-lock, science-manifest, and standalone-analysis tests using pytest. Record actual results, not expected counts.
- [x] Review `git diff --check` and the focused diff; record that the user's 100 ns was not rerun and that standalone analysis does not call this manifest writer.
- [x] Commit only the implementation, new test, plan, and verification note, preserving all unrelated modifications. Do not publish or overwrite ZIPs.

## Self-review

The task covers each approved path, exact matching, retained metadata, native lock safety, unchanged hashes, strict data errors, related regressions, and scoped delivery. No UI or numerical algorithm changes are needed.
