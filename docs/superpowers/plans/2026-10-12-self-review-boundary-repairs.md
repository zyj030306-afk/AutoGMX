# Self-Review Boundary Repairs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the four confirmed v0.6.34 self-review defects while preserving scientific identity, frozen-result status, safe-stop ownership, and existing public APIs.

**Architecture:** Add one shared effective-environment identity to `CommandRunner`; add a small Qt-free frozen-report evidence normalizer consumed by the existing result adapter and renderer; replace unbounded post-stop pipe draining with a bounded reader/retention helper; and make explicit `NON_TEMPORAL` semantics win over point-count inference. Existing publication transactions, result digests, process controllers, and output routing remain the owners of their current contracts.

**Tech Stack:** Python 3.14, pytest, existing `workflow.runner`, `analysis.legacy_result_adapter`, `analysis.frozen_report_projection`, `analysis.scientific_report`, JSON/JUnit evidence, and `D:\autogmx\scripts\Run-AutoGMXTests.ps1`.

## Global Constraints

- Keep maintained source, tracked tests, Git history, and tracked documentation in the current C: checkout; put all generated logs, caches, bytecode, basetemp, reports, JUnit, diagnostics, extracted copies, and packages under `D:\autogmx`.
- Preserve the four original RED diagnostic runs and old failure evidence; do not delete `None/` or the three unrelated local draft plans.
- Do not embed host-specific `D:\` paths in portable configuration, change machine-wide TEMP/TMP, traverse reparse points, or bypass a permission denial.
- Do not change GROMACS, SASA, PBC, fitting, sampling, validator, source-role, or hash algorithms; do not globally suppress warnings.
- INVALID, SUSPECT, BLOCKED, and LEGACY_UNVERIFIED results remain non-success; missing actual evidence remains unknown rather than planned.
- Do not bump the release version, publish an archive, or push to GitHub in this plan. Update `docs/updates` only after fresh evidence exists.
- Every test command uses a new unique `-RunName` through `D:\autogmx\scripts\Run-AutoGMXTests.ps1`.

---

### Task 1: Bind effective execution environment to command checkpoints

**Files:**
- Modify: `workflow/runner.py` (`CommandResult` only if required by Task 3; `_command_checkpoint`, `run`, `inspect_resume_checkpoint`, `can_resume`, identity comparison helpers)
- Modify: `analysis/input_binding.py` only if forwarding an explicit `env` keyword is needed (the wrapper must keep the same keyword intact)
- Create: `tests/test_runner_environment_identity_v0635.py`
- Read-only seed: `D:\autogmx\tmp\test_self_review_cache_env_scoped_20261012.py`

**Interfaces:**
- Add a private `CommandRunner._effective_environment(environment: Mapping[str, str] | None) -> dict[str, str]` that copies `os.environ`, applies stringified explicit overrides, and normalizes Windows environment-key comparison exactly as the process launcher does.
- Add a private `CommandRunner._environment_identity(environment: Mapping[str, str]) -> dict[str, object]` returning `{"schema_version": 1, "sha256": <canonical effective-environment digest>}`; never return or serialize the variable map.
- Pass one effective environment and one environment-identity record into `_command_checkpoint`; include it in both ordinary identity and exact-scope `scientific_identity` before the checkpoint path is hashed.
- Extend `inspect_resume_checkpoint(command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(), env: Mapping[str, str] | None = None)` and `can_resume(command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(), env: Mapping[str, str] | None = None)`; existing callers without `env` remain valid.

- [ ] **Step 1: Write the failing maintained tests**

```python
@pytest.mark.parametrize("exact_scope", [False, True])
def test_changed_explicit_environment_reexecutes_in_ordinary_and_exact_scope(tmp_path, exact_scope):
    output = tmp_path / "observable.txt"
    source = tmp_path / "frozen-source.dat"
    source.write_bytes(b"unchanged scientific source")
    runner = CommandRunner(tmp_path / "logs", resume=True)
    command = [sys.executable, "-B", "-c",
               "import os,pathlib; pathlib.Path('observable.txt').write_text(os.environ['AUTOGMX_REVIEW_DEFINITION'])"]
    def scope():
        return (exact_analysis_command_scope(tmp_path, {}, {"topology": source})
                if exact_scope else nullcontext())
    with scope():
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output],
                   env={"AUTOGMX_REVIEW_DEFINITION": "definition-A"})
    with scope():
        runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output],
                   env={"AUTOGMX_REVIEW_DEFINITION": "definition-B"})
    assert output.read_text(encoding="utf-8") == "definition-B"
    assert runner.external_command_launches == 2
    assert runner.command_checkpoint_hits == 0
```

The maintained test must additionally assert that the checkpoint JSON and `commands.log` contain neither `definition-A` nor `definition-B`, that two dictionaries with the same effective values in different insertion order reuse, and that `inspect_resume_checkpoint`/`can_resume` accept the same `env` and agree with `run`.

- [ ] **Step 2: Run only the new test to capture RED**

Run:

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'repair-env-red-20261012-01' -TestArguments @('tests/test_runner_environment_identity_v0635.py','-q')
```

Expected: the changed-environment assertions fail because the current checkpoint identity omits the effective environment.

- [ ] **Step 3: Implement the identity boundary**

Build the effective environment once in `run()` before checkpoint lookup and pass that same mapping to `Popen`. Canonicalize the complete mapping as sorted UTF-8 JSON of string key/value pairs for the digest; store only the schema and SHA256. Add the environment record to the exact scientific projection. A checkpoint lacking the new environment record must fail identity comparison, including the existing legacy full-input migration path; do not migrate it merely because source hashes match.

- [ ] **Step 4: Run the new tests and adjacent checkpoint regressions**

Run the new file plus `tests/test_runner_checkpoint.py`, `tests/test_analysis_resume_checkpoint_readonly_v0627.py`, and `tests/test_analysis_binding_boundary_v17_2_1.py` through a fresh D: run. Expected: all pass, old dry-run secret test still sees only the safe `GMX_CUDA_GRAPH` log field, and no environment value appears in a marker or log.

- [ ] **Step 5: Commit the isolated change**

```powershell
git add workflow/runner.py analysis/input_binding.py tests/test_runner_environment_identity_v0635.py
git commit -m "fix: bind effective environment to command reuse"
```

### Task 2: Freeze report-summary evidence and remove the `standard` bypass

**Files:**
- Create: `analysis/report_evidence.py` (Qt-free validation/normalization of result-local PCA, capability, and frame-source evidence)
- Modify: `analysis/legacy_result_adapter.py` (`adapt_current_analysis(output_root, selected_analyses=(), standard=None, figure_records=(), basins=None, provenance=None, artifacts=None, *, analysis_outcomes=None, output_provenance=None, minimum_box_dimension_nm=None, report_evidence=None)` and result `details` construction)
- Modify: `analysis/standalone.py` and `analysis/pipeline.py` (construct bound evidence only after current outcomes, materialized roles, hashes, and realized capability data exist; pass it to the adapter and renderer)
- Modify: `analysis/scientific_report.py` (PCA/trajectory/frame-source summary consumers use frozen result evidence only; preserve old `standard` argument for descriptive compatibility)
- Create: `tests/test_report_frozen_summary_v0635.py`
- Read-only seed: `D:\autogmx\tmp\test_self_review_edges_20261012.py`

**Interfaces:**
- `build_bound_report_evidence(*, standard: Mapping, outcomes: Sequence[Mapping], trajectory_capability: Mapping | None, frame_sources: Sequence[Mapping], run_id: str, execution_id: str) -> dict[str, dict[str, object]]` returns evidence keyed by the current outcome id; it rejects missing lineage, duplicate outcome ids, non-OK actual reader status, bool/negative/planned-only frame counts, mismatched source hashes, and ambiguous role/path matches by returning an explicit `available=False` record with a reason.
- `normalize_frozen_report_evidence(value: Mapping[str, object]) -> dict[str, object]` accepts only the versioned schema and JSON-safe fields; it never copies arbitrary `standard` values.
- The adapter receives the optional mapping and stores the selected record under `AnalysisResult.details["report_evidence"]`; the existing result-set digest consequently protects it without adding a numerical result or publication-control row.
- The renderer reads `result_snapshot.results[*].details["report_evidence"]`; if absent or unavailable it emits “未知/未记录” and never falls back to `standard.pca_diagnostics`, `standard.trajectory_capability`, or `standard.frame_sources`.

- [ ] **Step 1: Write failing cross-format tests**

Create one test module with these concrete cases:

```python
def test_unbound_summary_cannot_override_invalid_pca_in_md_html_csv_json(tmp_path, monkeypatch):
    invalid = AnalysisResult("pca_projection", "system", "run", "execution",
                             AnalysisStatus.INVALID,
                             failure=AnalysisFailure("PCA_INVALID", "frozen PCA validation failed"))
    registry = AnalysisResultRegistry("run", "execution")
    registry.register(invalid)
    snapshot = registry.freeze()
    monkeypatch.setattr(scientific_report, "_write_pdf", lambda *args, **kwargs: None)
    standard = {"pca_diagnostics": {"PCAConfidenceAssessment": {"level": "HIGH",
                 "raw_metrics": {"cosine_content": 0.123456789}}},
                "trajectory_capability": {"selected_frame_count": 987654321},
                "frame_sources": [{"analysis": "pca", "actual_frame_count": 987654321}]}
    report = scientific_report.generate_scientific_report(tmp_path, {}, ["pca"], standard, [],
                                                          result_snapshot=snapshot)
    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    html = Path(report["html"]).read_text(encoding="utf-8")
    assert "987654321" not in markdown + html
    assert "0.123456789" not in markdown + html
    assert "HIGH" not in markdown + html

def test_bound_evidence_is_rendered_but_later_standard_mutation_is_ignored(tmp_path, monkeypatch):
    result = AnalysisResult("rmsd", "system", "run", "execution", AnalysisStatus.SUCCESS,
        statistics={"mean": 0.4, "n_frames": 42, "temporal_semantics": "TIME_SERIES"},
        details={"report_evidence": {"schema_version": 1, "available": True,
                  "actual_frame_count": 42, "trajectory_role": "aligned"}})
    registry = AnalysisResultRegistry("run", "execution")
    registry.register(result)
    snapshot = registry.freeze()
    digest_before = snapshot.result_set_digest
    standard = {"trajectory_capability": {"selected_frame_count": 999999},
                "frame_sources": [{"analysis": "rmsd", "actual_frame_count": 999999}]}
    monkeypatch.setattr(scientific_report, "_write_pdf", lambda *args, **kwargs: None)
    report = scientific_report.generate_scientific_report(tmp_path, {}, ["rmsd"], standard, [],
                                                          result_snapshot=snapshot)
    standard["trajectory_capability"]["selected_frame_count"] = 7
    markdown = Path(report["markdown"]).read_text(encoding="utf-8")
    assert "42" in markdown and "999999" not in markdown
    assert snapshot.result_set_digest == digest_before
```

Add assertions for: a missing evidence record produces “未知/未记录”; INVALID/SUSPECT remains suppressed; planned frame counts are rejected; duplicate source-role matches are unknown; and the report manifest/trace use the same run/execution/digest. PDF text extraction is required when matplotlib is available; otherwise the test records a focused skip.

- [ ] **Step 2: Run the focused report tests to capture RED**

Run:

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'repair-report-red-20261012-01' -TestArguments @('tests/test_report_frozen_summary_v0635.py','-q')
```

Expected: the unbound injected PCA/capability/frame values are currently visible in at least Markdown/HTML and the source is not yet accepted by the new evidence contract.

- [ ] **Step 3: Implement the producer-to-freeze evidence path**

At the existing post-analysis points in standalone and pipeline, derive evidence from current `analysis_outcomes`, `processed["trajectory_roles"]`, realized `trajectory_capability`, and `standard["frame_sources"]`. A row is usable only when the current outcome id, path, role, SHA256, reader time-axis status, and non-negative integer actual frame count agree. Do not use `selected_interval_frames`, `estimated_analyzed_frames`, preflight profiles, or an unrelated row. Pass the resulting mapping into `adapt_current_analysis`; keep the old standard dictionary available for non-scientific labels.

- [ ] **Step 4: Implement the frozen-only renderer**

Replace the three summary reads in `analysis/scientific_report.py` with a projection over the frozen registry. Keep result-local PCA diagnostic prose only when the result status/evidence allows it; keep invalid/suspect diagnostics visibly labeled. Write frame-source JSON, Markdown, HTML, CSV, PDF, and trace from the same projection. If evidence is unavailable, write the reason and “未知/未记录” rather than a planned count or caller-supplied value.

- [ ] **Step 5: Run report, publication, metadata, and PDF regressions**

Run the new module plus `tests/test_analysis_report_projection_v0634.py`, `tests/test_analysis_report_pdf_v0634.py`, `tests/test_analysis_metadata_references_v0633.py`, `tests/test_analysis_final_closure_v0634.py`, `tests/test_publication_transaction_v0633.py`, and both trust pipeline/standalone modules. Expected: existing frozen-only figure tests remain green, report publication hashes remain valid, and no caller-supplied summary can alter the frozen digest.

- [ ] **Step 6: Commit the isolated change**

```powershell
git add analysis/report_evidence.py analysis/legacy_result_adapter.py analysis/standalone.py analysis/pipeline.py analysis/scientific_report.py tests/test_report_frozen_summary_v0635.py
git commit -m "fix: close frozen report summary evidence boundary"
```

### Task 3: Bound post-stop output draining without changing safe-stop ownership

**Files:**
- Modify: `workflow/runner.py` (`CommandResult`, `_run_interruptible`, `_run_streaming`, `_complete_stop`, command record fields, and one bounded drain helper)
- Create: `tests/test_runner_bounded_drain_v0635.py`
- Read-only seed: `D:\autogmx\tmp\test_self_review_edges_20261012.py`

**Interfaces:**
- Extend `CommandResult` with `output_complete: bool = True` and `output_incomplete_reason: str | None = None` after existing fields so positional callers remain valid.
- Add `CommandRunner.post_stop_drain_seconds = 0.5` and `CommandRunner.post_stop_output_limit = 1_048_576`; tests may override these instance values without changing portable configuration.
- Add a private bounded reader/drain helper returning `(stdout, stderr, output_complete, reason)` and retaining at most the limit per stream after stop/parent exit. Reasons use stable values such as `pipe_eof_timeout` and `output_retention_limit`.

- [ ] **Step 1: Write failing timeout/pipe tests**

Move the two `streaming=False/True` descendant-inherited-pipe cases from the D: diagnostic into `tests/test_runner_bounded_drain_v0635.py`. Add a parent-exits-first case, a large-output/backpressure case, and a command-record assertion for `output_complete=False` and `COMMAND_OUTPUT_INCOMPLETE` without requiring the descendant to be killed.

- [ ] **Step 2: Run the focused drain tests to capture RED**

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'repair-drain-red-20261012-01' -TestArguments @('tests/test_runner_bounded_drain_v0635.py','-q')
```

Expected: the current two inherited-pipe cases exceed the 2-second bound and no incomplete-output field exists.

- [ ] **Step 3: Implement bounded draining**

Use a monotonic deadline shared by reader cleanup, writer cleanup, and dispatcher observation. After the deadline, stop retaining new bytes and let only daemon cleanup continue; never call an unbounded `communicate()` from the caller and never join each reader with an independent two-second timeout. Preserve existing timeout return code 124, cancellation/safe-stop states, checkpoint verification, process ownership, and callback-error precedence. A parent exit with incomplete pipes keeps its actual exit code and marks output incomplete; a timeout remains 124. Do not kill descendants merely because they hold inherited pipes.

- [ ] **Step 4: Run drain and stop-race regressions**

Run the new file plus `tests/test_console_runner_stop_failures_v0633.py`, `tests/test_console_runner_stop_race_v0631.py`, `tests/test_windows_safe_stop_v0615_runner.py`, `tests/test_windows_safe_stop_v0615_checkpoint.py`, and `tests/test_runner_checkpoint.py`. Expected: safe-stop checkpoint classification and existing partial-output assertions remain unchanged; the finite descendant test returns within the bounded deadline and leaves no test-owned process after its finite lifetime.

- [ ] **Step 5: Commit the isolated change**

```powershell
git add workflow/runner.py tests/test_runner_bounded_drain_v0635.py
git commit -m "fix: bound command output drain after stop"
```

### Task 4: Preserve non-temporal semantics for one-point results

**Files:**
- Modify: `analysis/frozen_report_projection.py::_basis` and its observation/statistics projection branch
- Create: `tests/test_report_non_temporal_single_point_v0635.py`

**Interfaces:**
- `_basis(stats, metadata) -> str` checks explicit `temporal_semantics == "NON_TEMPORAL"` before point/frame counts and returns the validated metadata basis or `non_temporal`.
- Explicit `SNAPSHOT` remains snapshot. Explicit `TIME_SERIES` with one observed frame remains snapshot; absent/unknown semantics with one point stays `frozen_result`, never an inferred MD snapshot.

- [ ] **Step 1: Write the failing maintained tests**

Cover single histogram bin (`histogram_bins`), single cluster (`clusters`), single residue/atom position (`residue_or_atom_positions`), explicit one-frame time series, explicit snapshot, unknown semantics, and a multi-point non-temporal case. Assert non-temporal rows retain mean/min/max and never contain “单帧数值”.

- [ ] **Step 2: Run the focused projection tests to capture RED**

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'repair-projection-red-20261012-01' -TestArguments @('tests/test_report_non_temporal_single_point_v0635.py','-q')
```

Expected: the three explicit non-temporal one-point cases are currently projected as `snapshot`.

- [ ] **Step 3: Implement the precedence fix and report-field guard**

Move the explicit NON_TEMPORAL branch ahead of `n_points == 1`/`n_frames == 1`; retain the existing time-series single-frame guard and prevent snapshot prose from reading a missing `value` field for non-temporal data.

- [ ] **Step 4: Run projection, report, CSV, HTML, and PDF regressions**

Run the new file plus `tests/test_analysis_report_projection_v0634.py`, `tests/test_analysis_report_pdf_v0634.py`, and the report metadata/diagnostic closure modules. Expected: the basis and prose agree in every emitted format, while canonical statistics remain byte-for-byte unchanged.

- [ ] **Step 5: Commit the isolated change**

```powershell
git add analysis/frozen_report_projection.py analysis/scientific_report.py tests/test_report_non_temporal_single_point_v0635.py
git commit -m "fix: preserve non-temporal single-point report semantics"
```

### Task 5: Integrate, audit, document, and produce evidence

**Files:**
- Modify: `docs/updates/v0.6.34.md` by appending a dated 2026-10-12 section; do not rewrite historical verdicts.
- Create: `D:\autogmx\reports\AutoGMX-v0.6.34-boundary-repair-20261012-<run>.md` (generated only; not a tracked source file)
- Review: all four isolated diffs, `git diff --check`, source SHA guard, and the preserved original RED reports.

**Interfaces:**
- The closure report records exact commit IDs, test RunNames, counts, durations, skips, output paths, and NOT RUN statements for UU/GROMACS/MD/Linux/HPC and full-suite/security validation.
- The update note states only “source-level boundary regression closure” when supported; it does not claim all scientific runs or all historic issues are solved.

- [ ] **Step 1: Run each focused GREEN batch after Tasks 1–4**

Use unique RunNames under `D:\autogmx\tests`; preserve each `console.log`, `pytest.log`, `results.xml`, `run.json`, and basetemp. Do not run direct pytest from C:.

- [ ] **Step 2: Run the combined source-level gate**

Run the four new test files and the adjacent regressions from Tasks 1–4 in one fresh wrapper run. Record the exit code and JUnit totals; a skipped optional PDF dependency is listed separately from a pass.

- [ ] **Step 3: Inspect independent evidence**

Read the combined console/JUnit logs, inspect generated Markdown/HTML/CSV/JSON/PDF text for injected sentinels, verify command markers do not contain environment plaintext, verify no test-owned processes remain, run `git diff --check`, and compare maintained source hashes against the pre-repair guard.

- [ ] **Step 4: Append the dated update and write the D: closure report**

Include four defect dispositions, historical attribution, exact focused/adjacent results, limitations, and the fact that no version bump, package, GitHub push, UU remote run, or real GROMACS trajectory was performed.

- [ ] **Step 5: Commit the integrated source and documentation**

```powershell
git add workflow/runner.py analysis/report_evidence.py analysis/legacy_result_adapter.py analysis/standalone.py analysis/pipeline.py analysis/scientific_report.py analysis/frozen_report_projection.py tests/test_*_v0635.py docs/updates/v0.6.34.md
git commit -m "fix: close v0.6.34 self-review boundaries"
```

- [ ] **Step 6: Perform final read-only status check**

Run `git status --short`, `git log -5 --oneline`, and the source guard. Leave unrelated untracked files untouched. Do not push or package unless the user makes a new explicit request.

## Plan self-review

- **Spec coverage:** Tasks 1–4 map one-to-one to the four confirmed defects; Task 5 covers verification, evidence, and the dated update without adding release work.
- **Placeholder scan:** No `TBD`, `TODO`, “implement later”, or unspecified test-only step remains; all commands, files, interfaces, stable fields, and expected outcomes are named.
- **Type consistency:** `report_evidence` is optional at the adapter boundary, evidence keys are current outcome ids, frozen values are stored under result details, and renderer consumers read the same result-local field. `CommandResult` additions are trailing defaults, preserving positional callers.
- **Safety:** Environment plaintext is excluded from identities/logs; old checkpoints fail closed; output drain never kills an unowned descendant; scientific statuses and publication hashes remain authoritative.
- **Scope:** No unrelated refactor, algorithm change, version bump, package, push, or remote scientific certification is included.
