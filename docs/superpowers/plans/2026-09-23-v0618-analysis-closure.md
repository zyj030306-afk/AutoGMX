# AutoGMX v0.6.18 Analysis Scientific Closure Implementation Plan

> **For agentic workers:** This plan records the remaining release-gate work after the v0.6.18 analysis repairs already present in the working source.

**Goal:** Close the remaining v0.6.18 release gates, keep scientific/cache identity truthful, and produce verified source and Linux archives.

**Architecture:** Preserve the existing AnalysisResult, planned/realized definition, provenance, trust, checkpoint/resume, and packaging architecture. Apply only targeted compatibility/documentation/cache fixes, then validate with focused and full tests before building clean archives.

**Tech Stack:** Python 3, pytest, PowerShell, existing AutoGMX packaging scripts.

## Global Constraints

- Do not rewrite the Analysis architecture or regress the v0.6.17 scientific repairs.
- Historical v0.6.17 documents remain unchanged; only current user-facing metadata is updated.
- Real GROMACS equivalence is reported as PASS only when the executable is actually available and run.
- Do not ship caches, bytecode, temporary outputs, virtual environments, secrets, or machine-specific absolute paths.

### Task 1: Audit current release state and stale version contracts

**Files:**
- Inspect: `tests/`, `README.md`, `server/README.md`, `config/server_profile.yaml`, `workflow/simulation.py`, packaging metadata.
- Modify only current-version assertions and user-facing metadata that still claim v0.6.17.

- [x] Run targeted searches for `0.6.17` and classify historical versus active references.
- [x] Update active assertions/docs to dynamic/current v0.6.18 without changing historical release records.
- [x] Run release/version tests.

### Task 2: Close contact cache identity

**Files:**
- Modify: `analysis/standalone.py` and related cache-signature helpers.
- Test: existing analysis cache/contact tests, plus a regression for heavy-group fallback identity.

- [x] Trace actual contact atom basis through normal and fallback paths.
- [x] Ensure `_analysis_cache_signature()` records `all_atom_fallback` when that path is realized and that the digest changes between bases.
- [x] Run focused cache/contact tests.

### Task 3: Full verification and report closure

**Files:**
- Modify: `ANALYSIS_SCIENTIFIC_CORRECTNESS_V7_REPORT.md` and release notes only with observed final counts/status.

- [x] Run focused V7, PCA, RMSD, trust, release, and full pytest suites.
- [x] Run `python -m compileall -q .`.
- [x] Detect GROMACS executables and record real-tool status without claiming unrun tests.
- [x] Update report counts and add `AUTOGMX_V0618_ANALYSIS_REMAINING_CLOSURE_PASS` only after every gate passed.

### Task 4: Build and inspect release archives

**Files:**
- Generate: `dist/AutoGMX-Source-v0.6.18.zip`, `dist/AutoGMX-Linux-v0.6.18.tar.gz`, and matching `.sha256` files.

- [x] Build the requested v0.6.18 artifacts to `dist` with the existing archive builders.
- [x] Reopen both archives and verify manifest/version, hashes, filtering, and Linux executable bits.
- [x] Confirm no bytecode, caches, temporary directories, virtual environments, secrets, or absolute local paths are present.
