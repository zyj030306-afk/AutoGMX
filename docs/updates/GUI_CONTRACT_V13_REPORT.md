# AutoGMX V13 GUI contract closure — candidate source report

Date: 2026-09-27. Tested source identity: **0.6.23**, commit `fd03538` before version synchronization. This report describes the v0.6.24 candidate implementation; it does not assert a completed 0.6.24 package. The historical [pre-repair audit](GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md) is the classification baseline. Current source and executed tests take precedence over that audit.

## Evidence and gates

| Gate | Status and boundary |
| --- | --- |
| `GUI_BACKEND_SOURCE_GATE` | **PASS for the tested v0.6.23 source identity.** Focused V13: 62 passed; supported GUI: 266 passed; Analysis: 874 passed, 13 skipped, 79 warnings; full suite: 3,862 passed, 33 skipped, 86 warnings, 12 subtests passed; `compileall` passed. Version-synchronized release gates remain Task 10. |
| `GUI_RUNTIME_GATE` | **PASS for automated offscreen Qt tests:** the supported GUI suite constructed real PySide6 widgets and exercised signals and workers under `QT_QPA_PLATFORM=offscreen`. The 18-step interactive walkthrough remains unperformed. |
| `SCIENTIFIC_RUNTIME_VALIDATION_GATE` | **USER_VALIDATION_REQUIRED / NOT RUN.** No real GROMACS 2020.3 or modern executable/fixture run is claimed. See the [real GROMACS checklist](../../REAL_GROMACS_VALIDATION_CHECKLIST.md). |

Focused commands used repo-local pytest temp directories and `-p no:cacheprovider` because the default pytest temp/cache location can be inaccessible on this host. The full suite used a byte-preserving external source copy of commit `fd03538` with these four candidate documents copied in, plus an external pytest basetemp and `QT_QPA_PLATFORM=offscreen`. This avoided recursive scans of historical checkout caches. The full suite completed before the subsequent packaging-manifest/test-only changes; the release-focused suite and both LF/CRLF variants of the corrected archive assertion were then tested separately. Task 10 repeats the complete suite on the version-synchronized final tree.

| Gate | Command | Result |
| --- | --- | --- |
| Focused V13 | `$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_gui_backend_contract_v0624.py -q -p no:cacheprovider --basetemp=.pytest_task9_focused` | 62 passed in 4.24s; no skips/warnings reported. |
| Supported GUI | `$gui = @(rg --files tests \| rg 'test_.*gui.*\.py$'); python -m pytest -q -p no:cacheprovider --basetemp=.pytest_task9_gui $gui` | 266 passed in 42.28s; no skips/warnings reported. |
| Analysis | `$analysis = @(rg --files tests \| rg 'test_analysis.*\.py$'); python -m pytest -q -p no:cacheprovider --basetemp=.pytest_task9_analysis $analysis` | 874 passed, 13 skipped, 79 warnings in 390.49s. All 13 skips are Windows symlink-privilege/unavailability cases. Warnings are MDAnalysis missing reference attributes/mass, XTCReader deallocator warnings, and one trajectory offset reload warning. |
| Full suite | `python -m pytest -q -p no:cacheprovider --basetemp=<external-task-temp>/byte-copy-full-basetemp` in the byte-preserving external source copy, `QT_QPA_PLATFORM=offscreen` | Exit 0: **3,862 passed, 33 skipped, 86 warnings, 12 subtests passed in 1017.14s (0:16:57)**. |
| Compilation | `python -m compileall -q .` in the same external source copy | Exit 0, no diagnostics. |

An earlier full-suite attempt in a Windows `git archive` extraction exposed a line-ending-sensitive assertion in `tests/test_server_release_v0612.py`: the archive preserves the versioned record's CRLF bytes while `Path.read_text()` presents LF text for the generated root release note. This was a test expectation bug, not a production archive defect. The assertion now compares the versioned record to the archive sanitizer's expected source bytes; the affected test passed in both the current LF worktree and the CRLF `git archive` extraction (1 passed in each). The byte-preserving full-suite run above is the measured source gate; Task 10 reruns the full suite with this correction and release-manifest changes. Of the 33 skips, the summary includes unavailable Windows symlinks, POSIX-only checks, and real GROMACS unavailable. The 86 warnings include MDAnalysis reference/mass and XTCReader warnings. The saved full log is outside the source tree at `%LOCALAPPDATA%\Temp\autogmx-v0624-task9\byte-copy-full.log`.

The [V13 focused tests](../../tests/test_gui_backend_contract_v0624.py) include real offscreen `QApplication` interactions and backend-call assertions. Source tests and synthetic fixtures establish contract behavior in this environment; they do not establish production GROMACS numerical results.

## Classification ledger

The [23 pre-repair audit rows](GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md) classified 2 `CONFIRMED_BUG`, 2 `SEMANTIC_PARITY_GAP`, 4 `UI_LABEL_MISMATCH`, 1 `UX_ENHANCEMENT`, 6 `REGRESSION_ONLY`, and 8 `ALREADY_CORRECT`. These are audit-row counts, not defect counts. The two parity rows cover the same RMSD option through the standalone path and frozen batch job. No scientific algorithm or canonical metric ID was changed for display wording.

## Answers to the 48 required questions

1. **Confirmed bugs:** comparison auto-off could cite a successful Reference as a non-start reason; manual frame-cap edits left the execution preset display stale. The output-mode wording gap was classified `UI_LABEL_MISMATCH` in the audit and repaired as a contract presentation issue.
2. **Semantic parity:** Standalone lacked the Project RMSD reference choice; its single and batch paths now expose and freeze `first_analyzed_frame`/`tpr`.
3. **UI labels:** output requiredness by mode, Distance COM, receptor–ligand H-bond, and RMSF scope were the four audit rows.
4. **UX enhancement:** `立即运行比较` was added as a manual trigger, separate from the auto-off bug.
5. **Already correct:** single-input output fallback, Project RMSD option, comparison request identity, Contacts meaning, GUI preset-to-backend selection, selected-residue and big-thesis routes, and stable dataset IDs were preserved.
6. **Single output:** blank output resolves to a sibling `analysis_standalone/` directory for the selected input.
7. **Batch output:** a writable explicit total output root is required, with per-dataset directories below it.
8. **GUI distinction:** the output label/help changes with single versus dataset mode, describing optional versus required input.
9. **Batch preflight:** `_build_batch_plan()` raises `请选择批量分析的总输出目录。` before `_start_batch()` constructs a worker.
10. **Standalone selector:** `AnalysisPage.rmsd_reference_mode` has canonical `first_analyzed_frame` and `tpr` values.
11. **Frozen job:** `AnalysisBatchJob.rmsd_reference_mode` stores the selected value in the frozen dataclass; this is field-level freezing, not a claim of recursive immutability for nested mappings.
12. **Batch worker:** `_start_next_batch_item()` passes the job's mode to `StandaloneAnalysisWorker`, which passes it to `run_standalone_analysis()`.
13. **Single worker:** `_run()` validates the selector and passes its mode explicitly to `StandaloneAnalysisWorker`.
14. **First-frame parity:** both entry points use the same canonical ID; it means the first frame actually analyzed after time-window and sampling selection, not raw trajectory frame zero.
15. **TPR parity:** both entry points pass `tpr` to the existing backend mode. The mode uses TPR reference coordinates.
16. **Silent fallback:** no silent GUI/worker fallback was found; invalid modes fail validation, and a requested TPR mode is not rewritten to first frame.
17. **Auto-off status:** the user sees `比较已配置，但未启用‘自动比较’；本次分析完成后未自动运行比较。` and reason code `auto_disabled`.
18. **Successful Reference:** `_comparison_non_start_reason()` checks auto-off first and does not call `succeeded` a Reference failure; regressions exercise this state.
19. **Manual action:** `立即运行比较` is present after a completed, comparison-ready batch.
20. **Request reuse:** manual action calls `_create_comparison_request()` and `_start_comparison()`, the existing request/worker path.
21. **Compatibility:** the same `ComparisonWorker`/`ComparisonEngine` performs scientific compatibility checks; manual triggering does not bypass them.
22. **Distance label:** `受体–配体质心距离（COM）`.
23. **Backend observable:** `center_of_mass_separation`, a mass-weighted receptor–ligand COM distance.
24. **GUI/report wording:** both name COM explicitly, including Chinese and English figure titles.
25. **Contacts:** separate `最小距离 / 接触数` wording and minimum atom-pair/contact-count outputs remain.
26. **H-bond wording:** `受体–配体氢键` reflects the inter-group selection rather than a total-system bond count.
27. **RMSF wording:** `RMSF 涨落分析` covers receptor residue and available ligand positional outputs; report sublabels identify actual series.
28. **Preset to frames:** `平衡加速` maps to 5000, `超长轨迹加速` to 2500, and `全帧` to 0.
29. **Frames to preset:** spinbox edits update the selector to a matching named preset when the value matches.
30. **Custom state:** an unmatched manual frame cap selects `自定义` while retaining the number.
31. **Full-frame canonical value:** `max_analysis_frames = 0` still means analyze all frames.
32. **Batch snapshot:** the frozen job architecture remains; selected RMSD mode and frame cap are copied into each job before execution.
33. **Live widgets:** the batch worker consumes job fields, not live Qt widgets. The single worker also receives constructor values frozen at launch.
34. **Stable IDs:** dataset and comparison references continue to use `dataset_id`, not display labels or row positions.
35. **Checkbox mapping:** all ordinary and advanced analysis controls map to valid backend selection IDs; selected-residue and big-thesis controls use their separate request builders. The focused tests check checked/unchecked selection behavior.
36. **Orphan controls:** no orphan scientific GUI control was found in the inspected Analysis/Project paths. This is a source and covered-widget conclusion, not an exhaustive claim about every hidden UI state.
37. **Geometry:** geometry metrics retain `geometry`/no-fit semantics; aligned metrics retain their separate fit definition.
38. **SASA:** the GUI/report retain framewise spatial receptor-anchored SASA meaning; no temporal-continuity interpretation was introduced.
39. **Generation changed?** No. `ANALYSIS_IMPLEMENTATION_GENERATION` remains `v0.6.23-analysis-scientific-correctness-v12`.
40. **Reason if changed:** not applicable.
41. **Reason unchanged:** V13 changes GUI parameter reachability, labels, and comparison triggering; the existing RMSD numerical mode, observable definitions, and cache scientific identity are unchanged.
42. **Cache invalidation:** no global V13 cache reset is intended. Newly reachable Standalone TPR requests use the existing distinct scientific mode; prior first-frame results are not declared invalid.
43. **Focused V13 tests:** PASS, 62 passed.
44. **Full pytest:** PASS, 3,862 passed, 33 skipped, 86 warnings, 12 subtests passed in 1017.14s. An earlier Windows `git archive` attempt found a CRLF-sensitive test assertion; the assertion was corrected and the affected test passes under both LF and CRLF source copies. Final version-synchronized full testing remains required.
45. **compileall:** PASS, exit 0 in the same clean extraction.
46. **Qt tests executed:** yes, real PySide6 offscreen widget and signal tests, 266 passed in the supported GUI selection.
47. **`GUI_RUNTIME_GATE`:** PASS for automated offscreen Qt behavior; the practical click-through checklist is still open.
48. **`SCIENTIFIC_RUNTIME_VALIDATION_GATE`:** USER_VALIDATION_REQUIRED / NOT RUN for real GROMACS.

## Remaining limits

The v0.6.23-identity source gate passes for the tested V13 source. It cannot certify actual GROMACS execution, scientific numerical equivalence on real trajectories, or a human-visible desktop walkthrough. The [GUI checklist](GUI_RUNTIME_VALIDATION_CHECKLIST.md) records the latter as pending. Archive file counts, manifests, SHA-256 digests, fresh-extraction tests, and version-consistency outcomes belong to the later version/package stage and are not asserted here.
