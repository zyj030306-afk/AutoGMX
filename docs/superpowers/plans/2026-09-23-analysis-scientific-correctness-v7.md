# AutoGMX v0.6.18 Analysis Scientific Correctness Closure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the remaining AutoGMX v0.6.17 Analysis scientific-identity, capability, provenance, trust, and release gaps and publish a verified v0.6.18 source/Linux bundle.

**Architecture:** Extend the existing `AnalysisResult`, `AnalysisStatus`, provenance, digest, checkpoint/resume, comparison, P450/heme, and platform-release layers. Planned scientific configuration is materialized before integrated resume validation; realized trajectory/command evidence is recorded after execution and bound to the numeric result. Reports are generated from structured provenance rather than duplicated prose.

**Tech Stack:** Python 3.11+, pathlib/dataclasses/json, pytest, existing GROMACS command runner, MDAnalysis/numpy where already optional, `zipfile`/`tarfile`/`hashlib` release tooling.

## Global Constraints

- Preserve the current v6 monomer pipeline: `whole → effective first-frame reference → nojump → center → fit → sampling`.
- Never restore `center → nojump`, `skip before nojump`, `rmsd -= rmsd[0]`, pseudo-probability FEL bins, hidden all-atom contact fallback, or default 310 K.
- Do not pass `-nofit` to `gmx anaeig` merely because `gmx covar` supports it; covariance and projection policies are separate.
- Parse GROMACS boolean help forms such as `-[no]fit`, `-[no]mwa`, `-[no]pbc`, and `-[no]rmpbc` without relying on literal `-nofit` text.
- Resume is permitted only after planned scientific digest compatibility and realized evidence/artifact validation; presentation-only changes must not invalidate compatible numeric results.
- Mock/unit tests are never reported as real GROMACS verification. Missing real tools are reported as `NOT RUN`.
- Historical v0.6.15/v0.6.16/v0.6.17 documents and tests remain historical and are not rewritten as current identity.
- Version promotion to `0.6.18` occurs only after the scientific and release gates pass.

---

### Task 1: V7 audit and planned/realized definition model

**Files:**
- Create: `ANALYSIS_V7_PRE_REPAIR_AUDIT.md`
- Modify: `analysis/provenance.py`
- Modify: `analysis/plan.py`
- Test: `tests/test_analysis_v7_identity.py`

**Interfaces:**
- Produce `PlannedAnalysisDefinition` and `RealizedAnalysisDefinition` serializable mappings, plus `planned_analysis_definition_digest()` and `realized_analysis_definition_digest()` wrappers over the existing digest layer.
- Preserve existing `AnalysisDefinitionDigest` strings and add explicit schema/version fields so old snapshots fail closed.

- [ ] Record every current module/function, command, observable, provenance/cache/trust behavior, remaining risk, planned correction, and regression in `ANALYSIS_V7_PRE_REPAIR_AUDIT.md` before changing implementation.
- [ ] Add tests proving presentation fields do not alter the scientific digest while RMSD reference, PBC, PCA `mwa`, time window, contact basis/cutoff, and FEL temperature do.
- [ ] Add immutable helpers that normalize planned scientific options before digesting and realized execution evidence after materialization.
- [ ] Run `python -m pytest -q tests/test_analysis_v7_identity.py` and confirm old v6 digest snapshots remain readable only as legacy/untrusted.

### Task 2: Integrated project resume scientific cache gate

**Files:**
- Modify: `analysis/pipeline.py`
- Modify: `analysis/provenance.py`
- Modify: `analysis/checkpoint.py` if required by existing checkpoint API
- Test: `tests/test_analysis_v7_resume.py`

**Interfaces:**
- `_validate_analysis_summary()` accepts the current planned digest and validates stored planned/realized digests before output adoption.
- `_load_resumable_replica_summary()` receives a planned definition/digest and returns a reused summary only after `SCIENTIFIC_CACHE_MISS` checks pass.

- [ ] Build current analysis options, selected analyses, input hashes, time window, PBC/RMSD/fit/measurement/sampling/SASA/H-bond/contact/PCA/clustering/FEL/DCCM/multimer policies before attempting summary reuse.
- [ ] Persist `planned_analysis_definition`, `planned_analysis_definition_digest`, `realized_analysis_definition`, and `realized_analysis_definition_digest` in `analysis_plan.json` and `analysis_summary.json`.
- [ ] Return a cache-miss decision (not a corrupted-result error) when any scientific field differs; preserve old files and record the reason in recovery/provenance.
- [ ] Keep language, DPI, plot format, animation FPS, font, and report formatting in presentation identity only.
- [ ] Add tests for changed RMSD reference and PCA `mwa` causing no resume, and language-only change reusing numeric results.

### Task 3: PBC reference-role closure

**Files:**
- Modify: `analysis/trajectory.py`
- Modify: `analysis/pipeline.py`
- Modify: `analysis/standard.py`
- Test: `tests/test_analysis_v7_pbc_roles.py`

**Interfaces:**
- `preprocess_trajectory()` returns explicit `nojump_coordinate_reference`, `molecule_definition_source`, `center_reference`, `fit_reference`, and `rmsd_reference` records in addition to compatibility keys.

- [ ] Keep monomer command order and full-resolution reconstruction unchanged.
- [ ] Use the effective reconstructed first-frame coordinate only for nojump coordinates; use a compatible TPR/run-input source for `-pbc mol`, with an explicit fallback diagnostic if unavailable.
- [ ] Record source paths, SHA-256, atom counts, timestamps, and roles separately in plan/provenance.
- [ ] Add synthetic assertions for whole/nojump/center/fit ordering, atom count, timestamps, continuity, and distinct nojump versus molecule-definition roles.

### Task 4: Capability parser, PCA ownership, and Gyrate dispatch

**Files:**
- Modify: `analysis/capabilities.py`
- Modify: `analysis/standard.py`
- Test: `tests/test_analysis_v7_capabilities.py`
- Test: `tests/test_analysis_v7_pca.py`
- Test: `tests/test_analysis_v7_gyrate.py`

**Interfaces:**
- Add `parse_boolean_option_capabilities(help_text, option_names) -> dict[str, dict[str, object]]`.
- Produce `ResolvedPCAExecutionDefinition` with separate covariance fit/PBC/mass-weighting and projection fit/PBC policies.
- Dispatch `ModernGyrateBackend` only when selection-framework help is present; otherwise use a separately probed legacy backend.

- [ ] Fixture-test GROMACS 2020.3, 2024.x, and 2026.x help containing `-[no]fit`, `-[no]mwa`, `-[no]pbc`, and `-[no]rmpbc`.
- [ ] Emit `-nofit` for `gmx covar` only when capability proves it; never derive an `anaeig` `-nofit` flag from covariance capability.
- [ ] Ensure actual argv, fit owner, PBC owner/flag, `-mwa`, GROMACS version, and backend are one structured source used by JSON and reports.
- [ ] Implement modern Gyrate selection CLI separately from legacy stdin/index CLI and fail closed when neither signature is verified.

### Task 5: PCA diagnostics, FEL confidence, thermodynamic source, and scientific trust

**Files:**
- Modify: `analysis/standard.py`
- Modify: `analysis/energy_landscape.py`
- Modify: `analysis/scientific_validation.py`
- Modify: `analysis/scientific_report.py`
- Test: `tests/test_analysis_v7_diagnostics.py`
- Test: `tests/test_analysis_v7_thermodynamics.py`

**Interfaces:**
- `_pca_eigenvalue_diagnostics()` returns eigenvalues, explained/cumulative variance, PC1/PC2 cosine content, split-half overlap, replica overlap, sampling diagnostics, and `PCAConfidenceAssessment`.
- Thermodynamic records distinguish `PrimaryThermodynamicStatistics` (`gmx_energy_edr`) from `TimeSeriesDescriptiveStatistics` (`python_xvg`).

- [ ] Compute cosine content from projected PC series when available, split-half subspace overlap when enough frames exist, and pairwise replica overlap when replica eigenvectors are available; otherwise record `INSUFFICIENT_DATA` rather than `None` placeholders without status.
- [ ] Define HIGH/MODERATE/LOW/INSUFFICIENT confidence from sampling amount, cosine content, split-half overlap, replica overlap, PC1+PC2 fraction, and unsampled region diagnostics.
- [ ] Propagate low PCA confidence into FEL validation and report wording without calling geometric basins stable/metastable states.
- [ ] Parse `gmx energy` evidence fields (`Average`, `Err.Est.`, `RMSD`, `Tot-Drift`, unit) and never label Python XVG summaries as EDR precision.
- [ ] Add trust failures for thermodynamic source mismatch, PCA command/provenance mismatch, and low-confidence PCA/FEL.

### Task 6: Contact, SASA, clustering, and report provenance closure

**Files:**
- Modify: `analysis/standard.py`
- Modify: `analysis/scientific_report.py`
- Modify: `analysis/comparison.py`
- Test: `tests/test_analysis_v7_contact_sasa_cluster.py`

**Interfaces:**
- Contact provenance exposes actual `atom_basis` (`heavy-atom` or explicit `all_atom_fallback`) and trust status.
- SASA provenance exposes effective probe/ndots values and actual argv.
- Clustering provenance separates global trajectory alignment from pairwise RMSD fitting.

- [ ] Make missing heavy groups produce `CONTACT_HEAVY_GROUP_UNAVAILABLE`/SUSPECT or explicit all-atom fallback; never claim heavy atoms when the command used all atoms.
- [ ] Ensure configured SASA probe/ndots are present in command, or remove misleading configurable fields and record GROMACS defaults.
- [ ] Record clustering pairwise metric fitting/PBC independently from preprocessing alignment and keep cutoff configurable.
- [ ] Generate contact/SASA/clustering report text from structured provenance and block deterministic interpretation for SUSPECT/INVALID outcomes.

### Task 7: v0.6.18 release documentation, version synchronization, and archives

**Files:**
- Create: `ANALYSIS_SCIENTIFIC_CORRECTNESS_V7_REPORT.md`
- Create: `RELEASE_NOTES_v0.6.18.md`
- Create/modify: `docs/releases/v0.6.18.md`
- Modify: `version.py`, `pyproject.toml`, current release metadata, `packaging/build_release_archives.py`, `packaging/build_server_release.py`, and relevant release tests
- Test: `tests/test_release_v0618.py`

**Interfaces:**
- Version authority remains `version.py`; builders use `prepare_release_version()` and emit `AutoGMX-Source-v0.6.18.zip` and `AutoGMX-Linux-v0.6.18.tar.gz` with checksum files.

- [ ] Update only active current-version metadata after the scientific gate; preserve historical v0.6.17 documents/tests.
- [ ] Answer all 34 V7 report questions, including explicit real-tool PASS/FAIL/SKIP/NOT RUN fields and reanalysis/retention lists.
- [ ] Add release notes documenting the scientific closure and `AUTOGMX_V0618_ANALYSIS_REMAINING_CLOSURE_PASS` only when every release gate is satisfied.
- [ ] Build, reopen, and verify source ZIP and Linux TAR.GZ manifests, versions, checksums, file filtering, executable bits, no secrets/absolute paths, and no temporary workdirs.

### Task 8: Full verification and closure

**Files:**
- Modify: `ANALYSIS_SCIENTIFIC_CORRECTNESS_V7_REPORT.md` with final measured results only

- [ ] Run focused V7 tests, all Analysis tests, release tests, full project pytest, and `python -m compileall -q .` with isolated basetemp directories.
- [ ] Probe `gmx`, `gmx_mpi`, `gmx.exe`, and `gmx_mpi.exe`; report real GROMACS 2020.3/modern verification as `NOT RUN` when absent.
- [ ] Reopen both final archives and independently recompute SHA-256.
- [ ] Confirm no forbidden V6 regressions (`center → nojump`, pre-nojump skip, RMSD baseline subtraction, pseudo-FEL bins, hidden heavy-contact fallback, anaeig `-nofit`).
- [ ] Write `AUTOGMX_V0618_ANALYSIS_REMAINING_CLOSURE_PASS` only after all gates and evidence are present.
