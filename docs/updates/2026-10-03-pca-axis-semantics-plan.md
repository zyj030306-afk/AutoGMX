# PCA/XVG Axis Semantics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove false time-axis failures for PC1/PC2 coordinates without relaxing real time or numerical validation.

**Architecture:** Share axis diagnostics in the existing XVG parser. A small PCA consumer view supplies known column semantics without changing the cached raw parse. Reports and the XVG validator consume the same diagnostic fields.

**Tech Stack:** Python, pytest, existing NumPy/Matplotlib/report and frozen-result code.

## Global Constraints

- Do not modify raw XVG, sample count, time range, PCA/FEL numbers, PBC or confidence checks.
- Preserve dirty worktree changes, v0.6.31 archives and remote outputs; no commit/push.
- Keep documentation together in docs/updates (user preference).
- Execute inline with checkpoints. executing-plans is not available in this session; use its test-first/checkpoint intent without invoking an unavailable skill.

## Task 1: Shared axis semantics and trusted-result closure

**Files:** Modify analysis/plotting.py, analysis/scientific_report.py, analysis/scientific_validation.py and analysis/energy_landscape.py; create tests/test_xvg_axis_semantics.py.

**Interfaces:** Existing read_xvg/read_xvg_text remain compatible; expose pca_projection_data(data: dict) -> dict as an independent consumer view. Diagnostics add x_axis_semantics and axis_semantics_source; non-time axes use time_axis_status=NOT_APPLICABLE with no duplicate_timestamps.

- [x] Write failing parser/report/validator tests using the real GROMACS header and varying/repeated PC1; verify original bytes and malformed-row/nonfinite rejection.

```python
data = read_xvg(path)
assert data["diagnostics"]["x_axis_semantics"] == "NON_TEMPORAL"
assert data["diagnostics"]["time_axis_status"] == "NOT_APPLICABLE"
assert not analyze_figure({"source": str(path)})["analysis_warning"]
```

- [x] Run: `python -m pytest tests/test_xvg_axis_semantics.py -q`; capture actual old-code failures before implementation.
- [x] Implement label parsing with regex whitespace handling. Compute time diagnostics only for TIME/IMPLICIT_TIME; use independent PCA views for headerless two-column data and force time diagnostics on three-column PCA.

```python
data = pca_projection_data(read_xvg(path))
diagnostics = data["diagnostics"]
# NON_TEMPORAL excludes time tests, never nonfinite/ragged-row tests.
```

- [x] Wire PCA plotting, FEL/basin consumers, report and XVG validator; ensure actual time errors still propagate to frozen dependencies.
- [x] Run focused tests; include cache copy isolation, headerless projection, three-column nonmonotonic/duplicate/nonfinite axes, malformed rows and low confidence.
- [x] Run related plotting/PCA/FEL/adapter/standalone/integrated trust and reuse suites; inspect diff and compile changed files. Final targeted regression: 382 passed, 2 skipped (Windows/POSIX applicability), 72 MDAnalysis cleanup warnings, 655.22 s; not a full-suite claim.
- [x] Read the unchanged real downloaded 3334-row projection through repaired parser/report, recording status and SHA256 before/after. This is a local source validation, not a remote redeployment claim.
- [x] Update verification documentation with exact test counts and remote v0.6.31 evidence separately. No commit/push or archive rebuild.

Self-review: every approved requirement maps to a step; public signatures and diagnostics are defined; no unrelated refactor or silent validity upgrade.
