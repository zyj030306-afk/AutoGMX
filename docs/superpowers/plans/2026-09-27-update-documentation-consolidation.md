# Update Documentation Consolidation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put all version updates, release notes, test reports, and scientific audit reports in one `docs/updates/` folder, with current links and release tooling.

**Architecture:** Move the 178 tracked update/report Markdown files from the repository root, `docs/releases/`, `docs/reports/`, the three standalone `docs/*.md` change notes, and `docs/superpowers/sdd/` into one flat directory. Keep guides, specifications, implementation plans, and the manual GROMACS validation checklist in their current locations. Adjust relative links and release path contracts without changing scientific validation claims.

**Tech Stack:** Markdown, Python packaging scripts, Git, pytest.

## Global Constraints

- Active software version remains `0.6.23`; this documentation migration does not claim new scientific runtime validation.
- Preserve the contents of historical scientific and test evidence except for relative link repair.
- Keep all moved file basenames, except the two generic `all-organic-solvents-with-nh4cl` SDD names, which gain that prefix to preserve context.
- The repository's ignored test caches and run data are outside this migration.

---

### Task 1: Relocate update documentation and repair links

**Files:** Move root `MODIFIED_FILES_*.md`, `PYTHON_TEST_REPORT*.md`, `RELEASE_NOTES_*.md`, `ANALYSIS_*.md`, `AUTOGMX_V0*.md`, `MODIFICATION_NOTES.md`, `PYTHON_MIGRATION_REPORT.md`, `PONYTAIL_AUDIT_*.md`, `GROMACS_OFFICIAL_AUDIT.md`, `PYTHON_BOOTSTRAP_FIX.md`; all files under `docs/releases/`, `docs/reports/`, `docs/superpowers/sdd/`; and `docs/analysis-selection-labels-20260907.md`, `docs/gui-text-wrap-20260906.md`, `docs/manifest-lock-fix-20260907.md`. Create `docs/updates/README.md` and a dated repository update note.

- [x] Move the 178 files with collision checks and Git history preservation.
- [x] Recalculate local Markdown links from each file's new directory and fix links from guides and plans into moved files.
- [x] Add an index and record the GitHub publication, source validation, and remaining real GROMACS validation limit.
- [x] Verify that every moved document is under `docs/updates/` and every existing local Markdown target still resolves.

### Task 2: Keep release tooling aligned with the new location

**Files:** Modify `packaging/versioning.py`, `packaging/build_release_archives.py`, `packaging/build_server_release.py`, `packaging/build_windows_exe.py`, and relevant `tests/test_release_*.py` plus `tests/test_server_release_v0612.py` and `tests/test_packaging_fusion_v055.py`.

- [x] Change release record lookup to `docs/updates/v<version>.md`.
- [x] Change source/server packaging references from old root report paths to `docs/updates/` paths; include the centralized update folder in the Windows payload.
- [x] Update packaging and version test expectations to the new paths.
- [x] Run version consistency and focused release/packaging tests.

### Task 3: Final repository checks and publication

**Files:** Modify `README.md` and the moved v0.6.23 release record and release notes only where current repository status is described.

- [x] Correct stale README source qualification language and link the update index.
- [x] Check `git diff --check`, moved-file counts, current version consistency, and a source archive dry run or build.
- [x] Commit the documentation/tooling migration and push the current branch to `origin` using the repository's configured credentials and proxy.
