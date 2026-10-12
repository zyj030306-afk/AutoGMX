# M1 Test Harness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development task-by-task. Controller creates actual-file snapshots and review packages; workers never dispatch agents.

**Goal:** Isolate sentinel trajectory probes in transaction fixtures and make RMSD JUnit evidence xunit2-compatible without changing scientific results.

**Architecture:** Narrow test-only helper raises the existing unavailable-sampling exception at fixture-owned sampling boundaries. Real coordinator/admission/publication/rollback/validation remain. JUnit evidence records suite-level owner attribution with original JSON and calibration gates.

**Tech Stack:** Python, pytest, MDAnalysis, PowerShell wrapper; no dependency changes.

**Spec:** [approved scope](2026-10-10-m1-test-harness-design.md), grounded in user-confirmed M1-preflight-20261010-01.md.

## Global Constraints

- Only test harness and source-controlled documentation changes; no production, dependency, global warnings/JUnit config or version change.
- No fabricated validated coordinates, elements, actual timestamps or scientific validity. Unknown sampling stays UNAVAILABLE; existing simulated planned counts stay planned-only.
- Preserve real publication/admission/source identity/registry/cache/rollback and invalid TPR unknown-element/hbond fail-closed semantics.
- Preserve RMSD real-tool independent calibration prerequisites, full-series assertions, JSON evidence and environment skip contract.
- All generated scripts, scratch, reports, raw logs, JUnit, cache/bytecode/TEMP/TMP and review evidence must be under D:\autogmx. Use D:\autogmx\scripts\Run-AutoGMXTests.ps1 with unique RunName; process-local routing only.
- Preserve existing dirty/untracked changes; actual-file snapshot diff, not HEAD-based attribution. Do not commit/stage/reset/clean/package/push/bump version or start UU/BAT/MD.
- One implementer at a time, independent spec+quality review after each task, final integration review. Do not rerun completed suites in review absent a named unanswered question.

## Task 1: Sentinel sampling boundary isolation

**Files:** Modify tests/test_analysis_trust_standalone_v0614.py (_patch_coordinator), tests/test_analysis_trust_pipeline_v0614.py (_setup). Create tests/transaction_sampling.py and tests/test_transaction_sampling_harness_v0634.py. Existing six covering test modules consume these helpers without extra edits unless a concrete incompatible call is found and controller authorizes it.

**Interfaces:** helper `patch_unavailable_transaction_sampling(monkeypatch, coordinator)` isolates `analysis.trajectory.read_actual_sampling_evidence` (including standard's dynamic import) and coordinator direct reader alias. Raise `OSError("transaction sentinel fixture: actual sampling unavailable")`. Do not patch `actual_sampling_from_role_evidence` itself: real role/hash checks remain. `_patch_coordinator` also supplies standalone unknown planned sampling without inventing frame count; `_setup` keeps its current simulated 200-frame planned record. If both helpers execute in one fixture, preserve pipeline planned sampling ordering explicitly, not by globally altering production.

- [ ] Step 1: Add RED regressions with a forbidden real reader spy and positive published snapshot/negative rollback assertions. Representative structure:

```python
def forbidden_reader(*args, **kwargs):
    raise AssertionError("transaction fixture tried real XTC reader")

def test_standalone_sampling_stays_unknown_and_transaction_publishes(tmp_path, monkeypatch):
    import MDAnalysis as mda
    from test_analysis_trust_standalone_v0614 import _run
    monkeypatch.setattr(mda.coordinates.core, "reader", forbidden_reader)
    summary = _run(tmp_path, monkeypatch)
    assert summary["trust_snapshot"]["result_set_digest"]
    plan = json.loads((tmp_path / "out" / "analysis_plan.json").read_text())
    assert plan["actual_sampling"]["status"] == "UNAVAILABLE"
    assert "actual_timestamps_ps" not in plan["actual_sampling"]
```

Add pipeline analogue asserting existing `selected_interval_frames == 200` remains planned, actual sampling UNAVAILABLE; helper restoration via monkeypatch.context; direct alias and dynamic import failure paths; transaction mutation/failure cases should verify old bundle bytes retained with real coordinator. Ensure spy call count is asserted zero because some production broad exceptions catch AssertionError. Use existing trusted snapshot/file APIs rather than guessing keys.

- [ ] Step 2: Run new tests only with unique `m1-sampling-red-20261010-01`; preserve expected failure output and production baseline hashes.
- [ ] Step 3: Implement minimal helper:

```python
def unavailable_sampling(*args, **kwargs):
    raise OSError("transaction sentinel fixture: actual sampling unavailable")

def patch_unavailable_transaction_sampling(monkeypatch, coordinator):
    from analysis import trajectory
    monkeypatch.setattr(trajectory, "read_actual_sampling_evidence", unavailable_sampling)
    monkeypatch.setattr(coordinator, "read_actual_sampling_evidence", unavailable_sampling)
```

Standalone planned mapping carries mode full, requested max, unknown original/selected/source/output counts, stride1, requested interval, unknown trajectory interval, explicit fixture-unavailable warning/method and cache_hit False. Never set actual timestamps/frame validity. Keep existing pipeline planned200 mapping; account for combined setup/_patch_coordinator paths in covering consumers. Prefer helper-owned chooser preserving only explicit simulated marker if necessary, not broad production copies. Actual sampling sources remain invalid as before.

- [ ] Step 4: GREEN new tests and six consumers once with scoped `-W error::pytest.PytestUnraisableExceptionWarning`: test_analysis_trust_standalone_v0614.py, test_analysis_trust_pipeline_v0614.py, test_analysis_publication_metadata_v0631.py, test_publication_integration_v0633.py, test_publication_error_boundaries_v0633.py, test_analysis_standalone_cross_tree_provenance.py, plus new harness. Then one dedicated scientific-boundary covering run: test_analysis_v14_reuse.py, test_first_frame_rmsd.py, test_effective_first_frame.py, test_trajectory_capability_v17.py, test_analysis_diagnostic_closure_v0634.py. No old I1 rerun/fullsuite. Report all warnings/skips/log categories exactly.
- [ ] Step 5: Write task-1-report.md with RED/GREEN commands/results, changed files, hashes, self-review and limits. No Git commit. Controller independently reviews actual-file delta.

## Task 2: RMSD xunit2 evidence compatibility

**Files:** Modify tests/test_first_frame_rmsd_gromacs_equivalence.py; create tests/test_rmsd_junit_harness_v0634.py. No production edits.

**Interfaces:** integration fixture uses `record_testsuite_property` instead of `record_property`. A private evidence recorder in the integration test module is acceptable to share serialization with a bounded testsuite regression; no reusable runtime framework. Suite property `rmsd_gromacs_equivalence` JSON must contain exact owner `test_first_frame_rmsd_gromacs_equivalence.py::test_python_engine_matches_gmx_rms_over_the_full_series`, evidence path and result dictionary. Preserve per-run JSON at tmp_path and result FULL_SERIES_EQUIVALENCE assertion.

- [ ] Step 1: Add RED subprocess xunit2 test for absent real inputs. Disable plugin autoload only in child env; run actual integration node with real-fixture/calibration env removed and fake _gmx path only if needed to force missing fixture. Use child pytest `--junitxml`, `--basetemp`, explicit cache_dir under parent tmp_path and `-W error::pytest.PytestWarning`; assert one skip, zero failures/errors, no per-test properties, no equivalence success recorded.
- [ ] Step 2: Add recording-only child test that uses the same private recorder and suite fixture with a clearly unit-only dummy result. Parse XML and JSON; assert exact owner/path/content roundtrip and suite-level property. This does not exercise or certify the real integration engine. New child modules via tmp_path.write_text are test artifacts on D:; tests' source in repository edited with apply_patch.
- [ ] Step 3: Run RED `m1-junit-red-20261010-01`. Minimal implementation:

```python
def _record_equivalence_evidence(tmp_path, result, record_testsuite_property):
    evidence_path = tmp_path / "rmsd_gromacs_equivalence.json"
    evidence_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    record_testsuite_property("rmsd_gromacs_equivalence", json.dumps({
        "test_owner": "test_first_frame_rmsd_gromacs_equivalence.py::test_python_engine_matches_gmx_rms_over_the_full_series",
        "evidence_path": str(evidence_path), "result": result,
    }, sort_keys=True))
    return evidence_path
```

Replace integration fixture and record call only; retain calibration code and full-series assertion unchanged.
- [ ] Step 4: GREEN new harness + actual equivalence module with xunit2 and scoped PytestWarning-as-error. Report real equivalence NOT RUN if environment skip; distinguish unit recording success. Do not rerun completed first-frame suite from Task1.
- [ ] Step 5: task-2-report.md with evidence and SHA delta; independent task review, no Git commit.

## Task 3: Evidence-classified documentation closure

**Files:** Modify docs/updates/v0.6.34.md and docs/updates/README.md; create docs/updates/M1_TEST_HARNESS_V0634_REPORT.md. Generated report task-3-report.md under D: ledger root.

- [ ] Step 1: Read approved design and Task1/2 reports/raw JUnit/run.json; no new suites. Verify exact counts/exit/warnings/skips per separate run and current implemented source hashes.
- [ ] Step 2: Add a dated M1 section and fresh report; link approved design/plan/report. Preserve historical I1/oldfull evidence and prior snapshot statements as history. Classify addressed sentinel XTC and xunit2 cases separately from untouched SASA/type/mass/offset, TPR diagnostics/netCDF4/log/Git noise. No all-fullGREEN, no fake real equivalence or remote runtime.
- [ ] Step 3: Verify actual-file delta restricted to these docs, no version/production/history mutation; write task-3 report. Independent review.

## Final gate

Controller generates overall M1 actual-file delta, verifies original baseline production/I1/history/UU identities unchanged, checks new ledger rulings and all three review verdicts, dispatches independent integration review. No repeated suites absent specific unanswered doubt. Keep all plan evidence on D:; no merge/commit/release. Final user answer lists every ledger Ruling in order with cost if wrong, report links, acceptance scope and remaining scientific/runtime gaps.
