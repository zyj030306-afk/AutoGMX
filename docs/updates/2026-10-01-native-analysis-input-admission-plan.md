# Native analysis input admission Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Repair and retest the v0.6.28 native-input admission failure without changing numerical results or weakening provenance.

**Architecture:** Use explicit registration from native writers and the validated capability-probe cache. Preserve the existing bound runner, identity registry, and publication transaction.

**Tech Stack:** Python, pytest, GROMACS, Qt GUI, existing release builders, UU remote UI.

## Global Constraints

- Preserve original PDB, simulation data, failed-run checkpoints and user-owned drafts.
- No extension-based admission, numerical-policy changes or GitHub push.
- Version the repaired package as v0.6.29; report local and remote evidence separately.

### Task 1: Native admission and regressions

**Files:** `analysis/input_binding.py`, `analysis/capabilities.py`, `analysis/standard.py`, `tests/test_analysis_native_input_admission_v0629.py`.

**Interfaces:** bound runner `validate_native_output(path)` and `register_native_input(path, *, parents=None, role, expected_sha256)`; distance writer gains optional keyword-only runner/parents while existing three-argument callers remain compatible. Writers hash their intended bytes with existing platform newline semantics; cache readers hash the exact bytes parsed. Registration rejects a race that substitutes different bytes.

- [x] Add failing tests using `AnalysisExecutionBoundary`, `BoundAnalysisRunner`, actual capability probe and selection writer. Assert `boundary.verify_generated(selection)` and `boundary.verify_generated(capabilities)` after helper calls; use fake numerical outputs, not fabricated GROMACS success claims.
- [x] Run `python -m pytest -q tests/test_analysis_native_input_admission_v0629.py` and record failures before repair.
- [x] Implement explicit helper registration and pre-write containment checks; delete `_prepare` suffix admission and add `-sf` command verification.
- [x] Test changed/unregistered `.ndx/.txt/.dat/.sel/.json` rejection before both run and resume; outside-root writer must not create output. Exercise multi-ligand distance/contact and fresh-boundary probe cache hits.
- [x] Reproduce and repair relative-path validation/IO disagreement for selection writing, fresh probes and cache hits; protect unrelated process-CWD files.
- [x] Run focused trust/checkpoint/upgrade tests, then the full pytest suite on frozen final code with external basetemp and JUnit evidence. Review exact diff and `git diff --check`. Final code: 4,153 passed, 36 skipped; focused gate: 85 passed, 1 skipped.

### Task 2: Release and real retest

**Files:** release notes/version metadata and closure report under `docs/updates`; existing release-builder outputs only.

- [x] Add v0.6.29 release notes describing observed `.sel` failure, synthetic next-JSON failure, scope and residual runtime limits. Run `python packaging/versioning.py set 0.6.29`, then `check`.
- [x] Compile tracked Python files, run packaging tests, and build/verify source ZIP and Linux TAR.GZ with existing tools. Packaging tests are included in the passing final full suite; packaged Python compilation and integrity checks pass.
- [x] Inspect current UU state. Transfer only the new versioned package to the existing remote AutoGMX handoff directory after required action-time confirmations, keeping old source and data intact. Source ZIP/checksum sent and received; extracted folder observed on 2026-10-01. Subsequent local report-only rebuilds do not change deployed production source.
- [ ] Launch through an allowed pre-existing GUI entry point if available; otherwise ask the user to launch the package manually. Reuse only verified-compatible checkpoints, or use a separate retest output root on the same scientific inputs.
- [ ] Observe the previously failing distance stage and subsequent publication. Record actual PASS/FAIL/incomplete results; fix newly reproduced in-scope defects and repeat safe gates. Do not claim successful comparison or SASA validation merely from a passed stage.

Plan self-review: no independent subsystem redesign, placeholder, unknown numerical recipe, or unrelated refactoring is required. User requested self-directed repair/retest; execute inline in this checkout. The executing-plans skill is unavailable, so use this explicit TDD/checkpoint fallback without delegation.

2026-10-02 status: source gates completed. Runtime acceptance remains incomplete after physical Esc stopped computer use on 2026-10-01; user-assisted launcher handoff has been provided.
