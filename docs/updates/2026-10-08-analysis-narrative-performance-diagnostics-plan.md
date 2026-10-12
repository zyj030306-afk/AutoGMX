# Analysis Narrative, Performance and Diagnostics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restore readable, evidence-bound Analysis reports, reduce lossless metadata overhead, and retain actionable failure diagnostics.

**Architecture:** Preserve the current frozen registry, metadata-reference schema and publication transaction. Add a pure frozen-result presentation adapter, improve exact-repeat storage and canonical JSON I/O, and repair the existing diagnostic handoff rather than changing scientific algorithms.

**Tech Stack:** Python >=3.10, existing Matplotlib/Markdown/Qt integrations, standard-library JSON/SHA256, pytest. No new runtime dependency.

**Spec:** [Approved design](2026-10-08-analysis-narrative-performance-diagnostics-design.md), approved by the user's “继续” on 2026-10-08.

## Global Constraints

- 正常科学解读的统计数值只来自 `result.statistics`。
- SUSPECT、INVALID、BLOCKED、FAILED、NOT_APPLICABLE、SKIPPED、LEGACY_UNVERIFIED 不生成正常科学结论。
- 非时间结果不出现时间区间、ACF、ESS、时间 CI 或平台断言；n=1 不出现 SD/漂移/收敛。
- 不修改 SASA probe、半径、PBC 几何阈值或 scientific validator 以使旧数据通过。
- 不自动修改 TPR，不从原子名猜元素，不把读取不到元素解释为没有氢键。
- 纯重渲染不改变冻结 result_set_digest、结果数值、status 或原 run/execution 身份。
- 所有新测试、缓存、日志、JUnit、scratch、派生证据、生成报告与发行包均位于 `D:\autogmx`。
- 不把该主机 D: 路径写入便携软件配置；不自动推送 GitHub，不擅自启动 MD。
- Keep Python >=3.10 and the existing dependencies; reject non-string JSON keys, NaN/Inf and unsupported objects at strict boundaries.
- Source checkout: `C:\Users\name is zyj\Desktop\school\postgraduate\Royal Jelly acid\codex\.autogmx-v0611-source-133104`; do not reset, relocate or stage pre-existing dirty changes.

## Execution and evidence conventions

Execute Tasks 1–5 in order, one implementer at a time, with a separate spec/quality review after each task. Each task's brief, baseline copies, report and incremental review diff belong under `D:\autogmx\tmp\sdd\2026-10-08-analysis-closure`. Do not use the skill's default C: scratch directory.

Record the actual file contents before each task, not merely HEAD: HEAD predates substantial maintained source changes. Review the task's delta against those copies. Do not commit application files by staging whole dirty files; leave application changes for an explicitly scoped integration commit. Plan/design documents may be committed independently. Preserve the ledger and old test evidence rather than deleting them after review.

Use unique RED/GREEN run names with:

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'v0634-task1-red-20261008-01' -TestArguments @('tests/test_analysis_report_projection_v0634.py','-q')
```

The driver supplies pytest basetemp, bytecode/cache routing, JUnit and raw logs on D:. Never reuse a run directory. A task report must include exact commands, RED output before the fix, GREEN output after it, changed files and unresolved concerns. Tests and application edits use `apply_patch`.

## Task 1: Frozen-result narrative projection and complete MD/HTML/CSV output

**Files:**
- Create: `analysis/frozen_report_projection.py` — pure metadata/statistics-to-text projection, no raw-file reads.
- Modify: `analysis/scientific_report.py` — `_snapshot_report_rows`, report body/statistics table and the old `_narrative` RMSD platform template.
- Create: `tests/test_analysis_report_projection_v0634.py`.
- Cover existing: `tests/test_final_report_trust_v0614.py`, `tests/test_analysis_non_temporal_statistics_v0633.py`, `tests/test_analysis_metadata_references_v0633.py`, `tests/test_scientific_report_windows_path.py`.

**Interfaces:**
- Consumes: `AnalysisResult`, `resolve_result_details(details)`, frozen canonical `statistics` and `statistics.by_source`, existing GUI report payload.
- Produces: `project_frozen_figure(result: AnalysisResult, *, source: str | None = None) -> dict[str, Any]` with title/kind/caption, stats/diagnostic_statistics, statistical_basis, figure_metadata, stability, analysis/meaning/related/caution, reason/warnings, and source association.
- Keeps `_snapshot_report_rows(snapshot, records, output_root)` returning aligned figure/analysis rows plus one `RenderedResult` per result key. Multiple plots may create multiple presentation rows, never duplicate trace entries.

- [ ] **Step 1: Add failing pure projection tests with this minimal fixture.**

```python
from analysis.result_model import AnalysisResult, AnalysisStatus
from analysis.frozen_report_projection import project_frozen_figure

def rmsd_result():
    stats = {'mean': 0.27857684323114273, 'std': 0.02987,
             'min': 0.0, 'max': 0.3711, 'n_frames': 10001,
             'temporal_semantics': 'TIME_SERIES'}
    return AnalysisResult('rmsd', 'receptor_backbone', 'run', 'execution',
        AnalysisStatus.SUCCESS, statistics=stats, details={'figure_analysis': {
            'kind': 'protein_rmsd', 'statistical_basis': 'time_series',
            'stats': stats, 'analysis': 'stale mean 987654',
            'meaning': '相对平台支持在相应区间进行柔性分析',
            'stability': {'status': 'DRIFT', 'interpretation': 'strong drift detected'},
            'figure_metadata': {'object_a': {'name': 'Backbone'},
                                'units': {'y': 'nm'}, 'question': '相对参考构象的偏移'}}})

def test_canonical_chinese_observation_replaces_old_prose():
    row = project_frozen_figure(rmsd_result())
    assert '均值' in row['analysis'] and '0.2786' in row['analysis']
    assert '987654' not in str(row)
    assert row['figure_metadata']['object_a']['name'] == 'Backbone'
    assert row['statistical_basis'] == 'time_series'
    assert '相对平台支持' not in row['meaning']
```

Add concrete parametrized cases for every suppressed status, snapshot `value=0.2/n_points=1`, non-temporal `n_points=3`, malformed metadata ref, stale details.stats, absent metadata and two by-source means (0.1 and 0.9). Block raw `read_xvg`, directory discovery and old sidecar reads during final rendering. Add actual Markdown/HTML/CSV assertions both with and without a PNG record; no-figure results must still have readable explanations.

- [ ] **Step 2: Run the task's RED command above and retain the expected missing-module/behavior failure.**
- [ ] **Step 3: Implement the pure adapter and integrate per-source rows.**

The source key must resolve against the frozen source map; caller `result_key` is not permission to attach another source's metadata. Single-source canonical fallback is allowed only when unambiguous. Resolve references strictly. Check duplicated stats before using supplemental diagnostics. Do not return cached narrative/sidecar prose in the new row.

```python
usable = result.allows_scientific_interpretation
diagnostic = result.status is AnalysisStatus.SUSPECT
row['stats'] = canonical_source_stats if usable else {}
row['diagnostic_statistics'] = canonical_source_stats if diagnostic else {}
row['statistical_basis'] = basis
```

`canonical_source_stats` means the current result's statistics for that exact source, and `basis` is derived from canonical temporal semantics plus matching frozen metadata; their calculation belongs in `project_frozen_figure`. Format finite values at existing `.4g` precision. Give each metric a concise, conditional Chinese meaning and limitations; do not treat unknown drift/plateau as convergence. Keep trace statistics as the whole canonical result, independent of per-figure projections. Retain raw frozen JSON as supplementary evidence, not the main explanation. Print narrative even if the figure file is absent. Unknown/suppressed outcomes must print actual warning/failure/capability reasons and dependencies, not a blanket unavailable string.

- [ ] **Step 4: Run GREEN and the listed existing report/metadata/non-temporal trust tests using the D: driver.**
- [ ] **Step 5: Save the incremental diff and report; obtain separate spec and quality verdicts before Task 2.**

## Task 2: Readable PDF and GUI report-path contract

**Files:** Modify `analysis/scientific_report.py::_write_pdf` and its output payload; add only the required readable-PDF publication guards in `analysis/pipeline.py` and `analysis/standalone.py`; create `tests/test_analysis_report_pdf_v0634.py`; inspect/test the current `app/gui/main_window.py` report completion/open path without redesigning it.

**Interfaces:** Consumes Task 1's aligned records/analyses; preserves `_write_pdf(report_path, records, analyses, summary, big_thesis=None) -> str | None` and `generate_scientific_report`'s existing report payload keys.

- [ ] **Step 1: Add RED tests capturing actual Matplotlib text and PDF pages.**

```python
def test_pdf_uses_readable_analysis_not_json(monkeypatch, tmp_path):
    from matplotlib.axes import Axes
    from analysis.scientific_report import _write_pdf
    texts = []
    original = Axes.text
    def capture(self, x, y, text, *args, **kwargs):
        texts.append(str(text))
        return original(self, x, y, text, *args, **kwargs)
    monkeypatch.setattr(Axes, 'text', capture)
    row = {'title': '蛋白 RMSD', 'result_key': 'rmsd::receptor_backbone',
           'status': 'SUCCESS', 'analysis': '冻结统计均值 0.2786 nm',
           'meaning': '偏移不等于活性变化', 'related': '结合 RMSF',
           'caution': '单条轨迹不代表独立重复', 'evidence_text': 'RAW_JSON_SENTINEL',
           'sampling': None, 'artifact_ids': [], 'reason': '', 'warnings': ''}
    assert _write_pdf(tmp_path / 'report.pdf', [{}], [row], {}) is None
    assert any('冻结统计均值' in text for text in texts)
    assert any('偏移不等于活性变化' in text for text in texts)
```

Add long-CJK and long-unbroken-warning pagination tests; a final-page sentinel must survive. Mock unavailable Chinese glyph coverage to require an explicit warning and no newly successful unreadable PDF. Test GUI completion binds `summary['report']['html']` and report opening uses that same file; use existing Qt test patterns and skip only for a genuinely missing optional Qt runtime.

- [ ] **Step 2: Run unique Task 2 RED.**
- [ ] **Step 3: Replace evidence-first PDF body with Task 1 narrative, object caption and limitations; wrap to available width and paginate overflow.**

```python
sections = [('图注', analysis.get('caption', '')),
            ('结果分析', analysis['analysis']),
            ('科学意义', analysis['meaning']),
            ('需要结合的结果', analysis['related']),
            ('注意事项', analysis['caution'])]
```

Check actual required glyphs in the selected font rather than family-name existence alone. On font failure return an explicit warning through the existing warning channel; preserve old PDF bytes on an unsuccessful write and do not expose a stale PDF as the current output. Keep same-directory temp/fsync/replace behavior. Do not change global plotting style for unrelated figures.

Execution ruling: `PUBLICATION_CONTROL_PATHS` requires PDF. Keep this contract fail-closed: full publication must require this render's newly successful readable PDF, not merely any pre-existing file at its path. Direct MD/HTML generation can return its paths and a font warning, but the standalone/pipeline transaction must reject/roll back an incomplete bundle. Do not silently make PDF optional or publish an unreadable diagnostic substitute. A Linux/HPC installation without an appropriate CJK font has an explicit deployment limitation.

- [ ] **Step 4: Run Task 2 GREEN plus Task 1 and existing report/publication boundary tests.**
- [ ] **Step 5: Save diff/report and pass task review.**

## Task 3: Lossless repeated metadata and compatible bounded JSON I/O

**Files:** Modify `analysis/metadata_references.py`, `analysis/provenance.py`, `analysis/artifact_manifest.py`, `analysis/plan.py`; audit/change only required reader and normalization boundaries in `analysis/pipeline.py`, `analysis/standalone.py`, `analysis/runtime_metadata.py` and `analysis/comparison.py`; create `tests/test_analysis_large_metadata_v0634.py` and `tests/test_analysis_streaming_json_v0634.py`.

**Interfaces:** Preserve `canonical_json(value) -> str`, `digest_json(value) -> str`, `atomic_write_json(path, value)`, `compact_repeated_metadata(payload, *, keys, min_bytes=8192)`, and existing reference schema 1. If needed introduce `iter_canonical_json(value) -> Iterator[str]` and consume it only at strict writer/digest boundaries; declare its validation/encoding semantics in its docstring.

- [ ] **Step 1: Add failing parent/child reference and byte-compatibility tests.**

```python
def test_parent_child_compaction_round_trip():
    from analysis.metadata_references import compact_repeated_metadata, resolve_metadata_references
    leaf = {'frames': list(range(5000)), 'status': 'VALID'}
    roles = {'sasa_spatial_definition': leaf}
    payload = {'spatial_analysis': {'sasa_spatial_definition': leaf},
               'trajectory_roles': roles, 'realized': {'trajectory_roles': roles}}
    stored = compact_repeated_metadata(payload, keys=('trajectory_roles', 'sasa_spatial_definition'))
    assert resolve_metadata_references(stored, stored) == payload

def test_digest_preserves_legacy_canonical_bytes():
    import hashlib, json
    from analysis.provenance import canonical_json, digest_json
    from analysis.result_model import freeze_json, thaw_json
    value = {'中文': [-0.0, 1e-20, '\\n', True, None], 'a': (1, 2)}
    expected = json.dumps(thaw_json(freeze_json(value)), sort_keys=True,
        separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    assert canonical_json(value) == expected
    assert digest_json(value) == hashlib.sha256(expected.encode('utf-8')).hexdigest()
```

Cover local namespaces, escaped pointers, repeated parent/different parents, existing refs, digest/target damage, cycles, no input mutation, non-string keys, bad floats/types, frozen mappings, large unique vs repeated values and tiny values. Existing unsafely overlapping compaction must fail RED; new serialization memory behavior must have an observable allocation/buffer assertion or a separate benchmark rather than a trivial equal-string test only.

- [ ] **Step 2: Run unique Task 3 RED before touching production code.**
- [ ] **Step 3: Make reference ownership non-overlapping and digest-safe.**

Only exact repeated mappings at `ligand_image_definition`, `trajectory_roles`, `spatial_analysis`, `sasa_spatial_definition`, `metric_definitions` and canonical UTF-8 size >=8192 are candidates. Protect canonical subtrees and targets from descendant rewrite or ancestor removal. Memoize exact repeated object/digest work only within one immutable serialization operation; never a persistent identity-only cache over mutable payloads. Verify expanded equality and expanded scientific digests. Preserve all unique and frame-level evidence.

Reader audit targets are concrete: standalone `_load_complete_analysis_cache` accesses `trajectory_roles`; pipeline's summary validation recomputes the realized-definition digest and inspects role records; comparison `discover_metric_sources` currently expands the whole summary just to supplement per-output provenance. Resolve referenced definitions before these accesses/digest checks, but do not add full-summary expansion at identity-only readers. Normalization currently copies repeated values before compaction; remove redundant copying only with an operation-local, validated mechanism and measured evidence.

- [ ] **Step 4: Implement and benchmark bounded canonical I/O without changing bytes.**

```python
hasher = hashlib.sha256()
for chunk in iter_canonical_json(value):
    hasher.update(chunk.encode('utf-8'))
```

The writer must stream to a same-directory unique temp, flush/fsync and atomically replace; write/encoding/replace failure leaves the old file intact. Do not accept arbitrary objects or Path at global strict boundaries. Retain existing runtime Path normalization only where already permitted. Keep `canonical_json` returning exactly the legacy bytes for callers that need a string. Avoid redundant whole-object freeze/thaw where strict validation can be performed without copying. Maintain Windows retry and `_no_links` checks. Benchmark before choosing the small/large-object path; if streaming is slower, report it and choose a measured safe path rather than claiming speed from the API name.

- [ ] **Step 5: Run Task 3 GREEN, metadata/report tests, publication transaction/recovery/consistency and plan/standalone/pipeline trust tests.**
- [ ] **Step 6: Save a D: benchmark of 3 medians each for repeated, unique-large and small payloads: elapsed time, peak memory, file bytes, decoded equality and digest. Pass task review.**

## Task 4: Complete SASA diagnostics and unknown-safe hydrogen-bond preflight

**Files:** Modify `analysis/standard.py`, `analysis/legacy_result_adapter.py` and Task 1's projector only where richer frozen diagnostics are consumed; create `tests/test_analysis_diagnostic_closure_v0634.py`; cover existing SASA/hbond/native-input and failure diagnostics tests.

**Interfaces:** Keep `_hbond_element_status(tpr, index)`'s per-group mapping contract but make unknown/missing-group handling explicit at callers. Freeze current validation dictionaries including `details`; keep failure reason codes and existing status precedence.

- [ ] **Step 1: Add RED tests for lost validation details and unknown preflight.**

```python
validation = {'status': 'INVALID', 'code': 'SASA_FINAL_GEOMETRY_FAILED',
              'message': 'final component translation is inconsistent',
              'details': {'frame_index': 559, 'component_id': 'Ligand_L01'}}
```

Build an actual invalid SASA outcome with this dictionary and assert the frozen result keeps its message and details. Exercise parse failure, unavailable elements, missing group, out-of-range index and explicit C/H-only group through the hbond dispatch; `{}` plus modern “no donors AND no acceptors” must not become NOT_APPLICABLE. Candidate elements cannot prove actual donors/acceptors. Preserve legacy fallback SUSPECT and record initial/fallback semantics. Add PCA sampling-schema diagnostics to report fixtures, including missing direct top-level ESS but populated nested fields.

- [ ] **Step 2: Run unique Task 4 RED.**
- [ ] **Step 3: Preserve validation evidence through standard outcome and adapter.**

```python
provenance['scientific_validation'] = geometry_validation.to_dict()
element_check = element_status.get(ligand_group, 'unknown-elements')
known_no_candidates = element_check == 'no-candidates'
```

Do not overwrite richer geometry failure with code-only membership failure. Prefer a specific validation message over a bare `reason` code; retain both in frozen details. Only the explicitly known-no-candidates path can support non-applicability under the relevant backend rules. Record unknown/candidate status and backend evidence without changing TPR, command geometry, scientific thresholds or result status merely to make tests green. Keep PCA LOW and FEL BLOCKED where frozen diagnostics require them.

- [ ] **Step 4: Run Task 4 GREEN and all existing affected SASA/hbond/adapter/report trust tests.**
- [ ] **Step 5: Save diff/report and pass task review.**

## Task 5: Real-evidence derived render, covering regression and version closure

**Files:** Add generated verification/benchmark scripts only under `D:\autogmx\scripts`; modify `version.py`, `pyproject.toml`, synchronized installer/runtime version metadata, `README.md`, `docs/updates/README.md`; create maintained `docs/updates/v0.6.34.md`. Generated raw reports stay under `D:\autogmx\reports`.

**Interfaces:** Consume the existing frozen results from `D:\autogmx\evidence\uu-v0633-20261008-0834\final\results\analysis_results.json` using the registry loader; call `generate_scientific_report(..., result_snapshot=snapshot)` into a fresh D: derived directory. Do not bypass snapshot digest validation or rewrite its payload.

- [ ] **Step 1: Load/validate the snapshot and record immutable source hashes.**

```python
from analysis.result_registry import load_frozen_registry
snapshot = load_frozen_registry(source_results_path)
before = snapshot.result_set_digest
report = generate_scientific_report(derived_root, {}, [], {}, [], result_snapshot=snapshot)
assert report['result_set_digest'] == before
assert snapshot.result_set_digest == before
```

`source_results_path` is the exact existing final/results path above; `derived_root` is a unique child of `D:\autogmx\evidence` created for this validation. Resolve only presentation asset paths when available; never use a raw file to regenerate statistics. This baseline must generate narrative without requiring PNG files. Record canonical RMSD mean, Backbone object, real temporal basis, Chinese content and strong-drift limitation, all 45 status counts, unique trace keys and suppression of the 18 noninterpretable results. Recheck original evidence hashes after rendering.

- [ ] **Step 2: Run covering regression followed by one full-source batch via the D: test driver. Record failures and warnings, repair only regressions in scope, and rerun exact covering tests after each repair.**
- [ ] **Step 3: Only after these gates pass, synchronize v0.6.34 and runtime compatibility generation using existing version tests.**

```python
__version__ = '0.6.34'
VERSION = __version__
```

Match pyproject, both installer formats and any existing compatibility/version consumers; use `rg` to find current 0.6.33 literals and classify historical documentation vs live version identities. Do not rewrite old release records. Add this design/plan and new version record to the updates index, distinguishing source tests, derived rendering, and unperformed real UU/Linux/HPC verification.

- [ ] **Step 4: Run the version/packaging contracts and the final covering batch after version edits. Preserve raw test and benchmark evidence with separate batch counts.**
- [ ] **Step 5: Save the entire current-task delta, obtain final whole-change review, resolve its findings in one scoped fix wave, and report residual limitations honestly. Do not push, run MD or claim a fresh remote runtime passed.**

## Plan self-review and execution handoff

Coverage: Task 1 covers frozen narrative and metadata/statistical semantics; Task 2 covers PDF/font/pagination and GUI report binding; Task 3 covers lossless references, byte-compatible writer/hash and performance evidence; Task 4 covers SASA/hbond/PCA diagnostics; Task 5 covers real-evidence derived rendering, regression, version identity and documentation. Shared files are sequential, and each new function has a named producer/consumer above.

Execution options: (1) Subagent-driven task implementation with separate task reviews (recommended); (2) inline implementation with checkpoints. Use the user's selection if supplied; otherwise proceed with the recommended existing-session workflow. No new user-visible chat/task, remote launch or external publication is implied.
