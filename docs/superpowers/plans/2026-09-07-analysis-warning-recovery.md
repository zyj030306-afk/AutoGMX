# Analysis Warning Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make standalone analysis tolerate two-column PCA projections and chemically inapplicable hydrogen-bond selections while retaining recoverable animation diagnostics.

**Architecture:** Extend the shared XVG readers/consumers with an explicit two-column PC1/PC2 contract. Keep standard-analysis outcome recording as the source of truth for hydrogen-bond applicability and add tests at the smallest affected boundaries. Rebuild the source archive only after focused and regression tests pass.

**Tech Stack:** Python 3, pytest, NumPy, Matplotlib, existing GROMACS command runner and release archive builder.

## Global Constraints

## Completion audit execution

Execute inline: the named executing-plans skill is not installed in this session.

- [x] Reproduce Unicode XTC failure and surface/CSV omissions with `tests/test_log_issue_completion_v0610.py`; initial run had three failures.
- [x] Add `analysis/reader_paths.py:native_reader_paths(*paths)`; scope ASCII aliases around animation reader and close on all exits. Native MP4 test verifies unchanged original bytes.
- [x] Fix remaining two-column surface consumer, explicit energy column selection, independent standalone surface selection, and CSV/insight headings. Bump standalone cache schema to 4.
- [x] Probe distance `-oav`, use only when supported, retain strict legend validation. Test one batch command and exact switch.
- [x] Add `_hbond_element_status(tpr,index)`; test explicit C/H skip, unknown-element legacy retry and genuine candidate retry. Test no atom-name guessing.
- [x] Run full pytest with unique project-local basetemp, compile and diff checks; record actual outcomes (1940 passed, 13 skipped, 1 Qt timer failure; whole Qt file isolated rerun 10 passed).
- [ ] Build in a fresh release directory, verify all manifest hashes after extraction, preserve older archives; document real-system verification limitations.

- Raw XVG and trajectory files must never be modified.
- No synthetic PCA time column may be written.
- Genuine command failures must remain visible in warnings and provenance.
- Runtime trajectories, caches, and logs remain excluded from release archives.

### Task 1: Support two-column PCA projection consumers

**Files:**
- Modify: `analysis/plotting.py:453-504`
- Modify: `analysis/energy_landscape.py:260-320`
- Test: `tests/test_pca_two_column_compatibility_v0610.py`

**Interfaces:**
- `plot_pca_projection(path: Path, output_base: Path) -> list[Path]` accepts either `[time, pc1, pc2]` or `[pc1, pc2]` columns.
- `analyze_energy_landscape(coordinate_xvg: Path, output_base: Path, *, temperature_K: float, coordinate_names: tuple[str, str])` accepts the same two layouts through `read_xvg`.

- [ ] **Step 1: Write failing tests** for a two-column XVG: assert `plot_pca_projection` creates outputs and `analyze_energy_landscape` returns basin/output data without requiring a time column; retain a three-column regression assertion.
- [ ] **Step 2: Run the focused tests** with `pytest tests/test_pca_two_column_compatibility_v0610.py -q`; expect failure from the current “requires time” validation.
- [ ] **Step 3: Implement the minimal column-layout branch**: use columns 0/1 as PC1/PC2 when width is 2, use columns 1/2 when width is at least 3, and use an unlabeled point index only for in-memory coloring (never write it back to XVG).
- [ ] **Step 4: Run focused and existing plotting/energy tests** and confirm all pass.

### Task 2: Verify hydrogen-bond inapplicability behavior

**Files:**
- Modify: `analysis/standard.py:70-110,621-740`
- Test: `tests/test_hbond_inapplicable_v0610.py`

**Interfaces:**
- `_hbond_not_applicable(error: str | None) -> bool` remains the classifier for GROMACS donor/acceptor diagnostics.
- Standard-analysis outcomes continue to use status `not-applicable` with a concise reason.

- [ ] **Step 1: Write failing test** using a fake runner that returns the exact GROMACS “no donors AND no acceptors” diagnostic; assert no legacy fallback is attempted, the outcome is `not-applicable`, and the warning is concise.
- [ ] **Step 2: Run the focused test** and verify it fails if the selection command is retried or the outcome is not recorded.
- [ ] **Step 3: Adjust the existing branch only as needed** so both selection and legacy diagnostic variants are classified before fallback, with no change to unrelated failures.
- [ ] **Step 4: Run focused standard-analysis regressions** and confirm genuine hbond failures still use the fallback/error path.

### Task 3: Update release evidence and rebuild archive

**Files:**
- Modify: `MODIFICATION_NOTES.md`
- Modify: `MODIFIED_FILES_V0610.md`
- Modify: `PYTHON_TEST_REPORT_V0610.md`
- Use: `packaging/build_release_archives.py`

- [ ] **Step 1: Run the complete relevant test set** covering animation, standalone analysis, PCA/energy landscape, standard analysis, and release checks.
- [ ] **Step 2: Record the verified changes and test counts** in the existing v0.6.10 evidence files.
- [ ] **Step 3: Build a new source-only archive** in `dist/release-20260907` without overwriting the earlier package; write SHA-256 sidecars.
- [ ] **Step 4: Extract the archive into a fresh temporary directory** and assert the modified modules, tests, design, and plan files exist; assert no trajectory/cache/log artifacts are included.
