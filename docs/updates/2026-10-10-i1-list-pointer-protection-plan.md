# I1 List Pointer Target Protection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Preserve metadata compaction round trips for every already accepted list-index spelling without weakening reference validation or changing scientific results.

**Architecture:** Share the existing type-aware pointer walk to obtain both the target and its actual structural path. Reuse that actual path in compactor protection; keep public resolution/creation contracts and local/global namespaces intact. Two tasks: production/regression closure, then evidence/documentation closure; review each independently.

**Tech Stack:** Existing Python >=3.10, standard library, pytest and current AutoGMX reference/JSON contracts; no dependency change.

**Spec:** [User-confirmed design](2026-10-10-i1-list-pointer-protection-design.md), confirmed by “确定” on 2026-10-10.

## Global Constraints

- Preserve existing accepted pointer syntax; do not reject `/01` merely to pass tests. Mapping keys `01` and `1` remain distinct; only list/tuple traversal yields canonical index path components.
- Keep `_pointer_target(root, pointer)` target-value semantics and all public signatures, reference schema/source/pointer/digest strings, owner selection, strict missing-target/out-of-range/source/scope/schema/digest/cycle checks unchanged.
- Preserve local namespace and stable global root, ancestor/descendant protection, exact expanded values/canonical bytes, input non-mutation and unrelated safe compaction.
- Do not weaken digest verification, change science thresholds/TPR/SASA geometry/statistics/status/run/execution/frozen identity, or manufacture absent old diagnostic fields.
- All generated scratch, baselines, scripts, caches/TEMP/TMP/bytecode, raw logs, JUnit and reports stay under `D:\autogmx`; use only its `Run-AutoGMXTests.ps1` with unique run names.
- Preserve dirty maintained checkout, original UU final and all previous RED/GREEN/whole-review records. No reset/clean, stage/commit/package/push, version increment, UU BAT or MD launch.
- Source: `C:\Users\name is zyj\Desktop\school\postgraduate\Royal Jelly acid\codex\.autogmx-v0611-source-133104`; new plan workspace: `D:\autogmx\tmp\sdd\2026-10-10-i1-pointer-protection`.
- One implementer at a time; no worker/reviewer subagents. Main coordinates, snapshots and evidence; it does not implement production fixes. Do not rewrite earlier evidence as this task's pass or claim all-full GREEN/new remote/Linux/HPC runtime.

## Execution and review boundaries

Use actual working-tree SHA256 before/after snapshots, not HEAD. HEAD omits predecessor fixes and is only an identity record. New helper `D:\autogmx\scripts\Manage-I1PointerReview.ps1` extracts briefs, preserves snapshots and creates `git diff --no-index -U10` deltas. Expand a snapshot before changing an unlisted maintained file; ask the controller first.

Keep new progress ledger and all plan scratch; do not modify the previous plan's ledger. Tasks 1–2 have separate spec/quality gates; final integration review uses the union of their earliest actual-file baselines and includes no predecessor changes. Up to five task fix rounds per SDD; final review permits one consolidated fix and one scoped re-review, then honest adjudication. No full-source test repeat is required by this focused plan.

## Task 1: Shared pointer traversal, target protection and regression gates

**Files:** Modify only `analysis/metadata_references.py` and `tests/test_analysis_final_closure_v0634.py`.

**Interfaces:** Consumes current `_pointer_target`, `metadata_reference`, `resolve_metadata_references`, `compact_repeated_metadata` and `canonical_json`. Adds private `_pointer_target_with_path(root: Any, pointer: str) -> tuple[Any, tuple[str, ...]]`; `_pointer_target` remains a target-only wrapper. Compactor uses actual paths from the shared helper, retaining local_path prefix only for local scope.

- [ ] **Step 1: Preserve baseline and add failing parametrized accepted-index tests.** Extend the existing closure test file, retaining all predecessor tests. Minimal regression:

```python
@pytest.mark.parametrize('index_token', ['1', '01', '001', '\u0661'])
@pytest.mark.parametrize('sequence_type', [list, tuple])
@pytest.mark.parametrize('scope', ['global', 'local'])
@pytest.mark.parametrize('target_suffix', ['', '/leaf'])
def test_accepted_list_pointer_target_survives_compaction(
    index_token, sequence_type, scope, target_suffix,
):
    leaf = {'frames': list(range(5000))}
    value = {'leaf': leaf}
    items = sequence_type([
        {'metric_definitions': copy.deepcopy(value)},
        {'metric_definitions': copy.deepcopy(value)},
        {'metric_definitions': copy.deepcopy(value)},
    ])
    namespace = {'canonical_evidence': {}, 'items': items}
    pointer = ('#/items/' if scope == 'local' else '#/namespace/items/') + index_token + '/metric_definitions' + target_suffix
    target = leaf if target_suffix else value
    namespace['consumer'] = metadata_reference(pointer, target, scope=scope)
    payload = {'namespace': namespace}
    original = copy.deepcopy(payload)
    expanded_before = resolve_metadata_references(payload)
    reference_before = copy.deepcopy(namespace['consumer'])
    compacted = compact_repeated_metadata(payload)
    assert payload == original
    assert compacted['namespace']['consumer'] == reference_before
    assert canonical_json(resolve_metadata_references(compacted)) == canonical_json(expanded_before)
    assert compacted['namespace']['items'][1]['metric_definitions'] == value
    assert '$ref' in compacted['namespace']['items'][2]['metric_definitions']
```

Arabic digit `\u0661` is already accepted by the current `isdigit()/int()` pair; do not introduce acceptance for tokens where `int()` currently fails. Expand the same fixture to an existing reference to `#/namespace/items/<token>` (protected target ancestor), with target equal to the second `items` entry and the same canonical/input/digest assertions.

Add nested sequence + escaped key fixture: payload root key `a/b~c`, sequence `[sequence_type([{'metric_definitions': value}, ...])]`, target `#/a~1b~0c/00/01/metric_definitions`; protect actual second inner entry, retain reference unchanged, round-trip canonical equality and safe inner duplicate compaction. Make an equivalent local namespace fixture or parametrize scope so its actual absolute path includes namespace prefix.

Add Mapping-numeric-key fixture to prevent global string normalization: `payload={'01': {'metric_definitions': value}, '1': {'metric_definitions': value}, 'extra': {'metric_definitions': value}}`, existing global consumer points `#/01/metric_definitions`; assert protected `'01'` bytes, safe `'extra'` duplicate still compacts and canonical/input/reference invariants. Also cover mixed Mapping `01` then aliased sequence index in one pointer.

- [ ] **Step 2: Run maintained RED before production edits.**

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'i1-pointer-red-20261010-01' -TestArguments @('tests/test_analysis_final_closure_v0634.py','-k','accepted_list_pointer or numeric_mapping or nested_escaped','-q','-ra')
```

Expected failures: digest mismatch after compaction for accepted sequence aliases; canonical spelling/control cases may pass. Record exact test names and count; retain old `whole-fix-rereview-pointer-20261010-01` without rerunning to reproduce historical evidence.

- [ ] **Step 3: Apply minimal shared traversal change.** Preserve the current traversal error expressions and branches, adding path accumulation only after the same successful lookup:

```python
def _pointer_target_with_path(root: Any, pointer: str) -> tuple[Any, tuple[str, ...]]:
    if not isinstance(pointer, str) or not pointer.startswith('#/'):
        raise MetadataReferenceError('metadata reference has an invalid pointer')
    current = root
    path = []
    for raw_part in pointer[2:].split('/'):
        part = raw_part.replace('~1', '/').replace('~0', '~')
        if isinstance(current, Mapping):
            if part not in current:
                raise MetadataReferenceError(f'metadata reference target is missing: {pointer}')
            current = current[part]
            path.append(part)
        elif isinstance(current, (list, tuple)) and part.isdigit():
            index = int(part)
            if index >= len(current):
                raise MetadataReferenceError(f'metadata reference target is missing: {pointer}')
            current = current[index]
            path.append(str(index))
        else:
            raise MetadataReferenceError(f'metadata reference source is invalid: {pointer}')
    return current, tuple(path)

def _pointer_target(root: Any, pointer: str) -> Any:
    return _pointer_target_with_path(root, pointer)[0]
```

In compactor `walk` retain its strict `resolve_metadata_references` check before rewriting. Use `target_root = local_root if value.get('scope') == 'local' else root`, then `_, target_path = _pointer_target_with_path(target_root, value[REFERENCE_TAG])` and `protected.append((local_path if value.get('scope') == 'local' else ()) + target_path)`. No duplicate decoding algorithm elsewhere, pointer rewriting, schema or public parsing change.

- [ ] **Step 4: Run focused GREEN on final production.**

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'i1-pointer-focused-green-20261010-01' -TestArguments @('tests/test_analysis_final_closure_v0634.py','tests/test_analysis_metadata_references_v0633.py','tests/test_analysis_large_metadata_v0634.py','tests/test_analysis_streaming_json_v0634.py','-q','-ra')
```

Inspect failures and warnings, repair only in-scope regressions; each production correction needs a new unique focused run and accurate revision chronology.

- [ ] **Step 5: Run one final 17-file related covering on frozen production.**

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'i1-pointer-covering-20261010-01' -TestArguments @('tests/test_analysis_final_closure_v0634.py','tests/test_analysis_large_metadata_v0634.py','tests/test_analysis_metadata_references_v0633.py','tests/test_analysis_streaming_json_v0634.py','tests/test_analysis_publication_metadata_v0631.py','tests/test_analysis_artifact_manifest_v0614.py','tests/test_publication_transaction_v0633.py','tests/test_publication_recovery_v0633.py','tests/test_publication_integration_v0633.py','tests/test_publication_error_boundaries_v0633.py','tests/test_analysis_trust_pipeline_v0614.py','tests/test_analysis_trust_standalone_v0614.py','tests/test_analysis_scientific_report_trust_v0614.py','tests/test_final_report_trust_v0614.py','tests/test_analysis_comparison_trust_v0614.py','tests/test_analysis_standalone_cross_tree_provenance.py','tests/test_windows_plan_json_encoding_v059.py','-q','-ra')
```

Classify warnings/skips/xfails/subtests separately. Freeze both maintained files afterward. Do not run concurrent/repeated covering merely to wait for reviews.

- [ ] **Step 6: Report, snapshot delta and independent task review instead of Git commit.** Use `Manage-I1PointerReview.ps1 -Mode Review -Name 'task-1'`; report `task-1-report.md` in the new workspace. Include exact commands, raw results, RED-before-source proof, final source/test hashes, selected test names, input compatibility and self-review. No source outside the two named files without a preserved expanded baseline. Controller dispatches a fresh spec/quality reviewer; no worker reviewer.

## Task 2: Frozen evidence, version identity and honest current documentation

**Files:** Modify only current `README.md`, `docs/updates/README.md`, `docs/updates/v0.6.34.md`. New verification/report files are under D: only. Do not modify Task 1 production/tests, historical release notes or any live version file.

**Interfaces:** Consumes accepted Task 1 report/review and final hashes. Reads existing frozen registry via `analysis.result_registry.load_frozen_registry` and checks original evidence/five version identities. Produces current doc qualification and D: evidence, no new scientific report/PDF required.

- [ ] **Step 1: Save docs baseline after Task 1 acceptance.** Read current docs, prior `whole-change-fix-rereview.md` and Task1 accepted report; preserve the previous 5/6 failure as historical, not a statement about new code.
- [ ] **Step 2: Create/run a D: read-only verification script.** Route process-local TEMP/TMP/cache/bytecode to a fresh `D:\autogmx\evidence\i1-pointer-20261010-01`; use `py -3.14 -B`. Core identity checks:

```python
from pathlib import Path
import hashlib
from analysis.result_registry import load_frozen_registry
from analysis.provenance import digest_json
source = Path('D:/autogmx/evidence/uu-v0633-20261008-0834/final')
expected_hashes = {
    'results/analysis_results.json': 'b3302fe7029f29a53256ca4c2841fcdf1bab5e7eee57623b5064888fbc4e8c8c',
    'manifest/artifact_manifest.json': 'd26b11b834f81a277dcca7f791e16ba4505b8a657f9e97268438b1ea62555fbf',
    'report/MD_analysis_report.md': '7088aa2916ca7191decc2bac9efacb88ea4900afbd9aabb6033e3b206502ee13',
}
before = {name: hashlib.sha256((source/name).read_bytes()).hexdigest() for name in expected_hashes}
assert before == expected_hashes
snapshot = load_frozen_registry(source/'results/analysis_results.json')
assert snapshot.result_set_digest == '7eff93b1c95e1509d6b7027cc63d90981e7c0050a22e3c0951ad5f61cadf24f7'
assert snapshot.run_id == '82e29945c3f1777cbdcbc20e2ea2199f435e68a52769786e6e3a6d5e394e19ad'
assert snapshot.execution_id == '6edcc285-cbc3-467b-a7dd-8c4bcc3327f0'
after = {name: hashlib.sha256((source/name).read_bytes()).hexdigest() for name in expected_hashes}
assert before == after
```

Inspect actual snapshot API before accessing results, then assert 45 count and 27SUCCESS/12SUSPECT/4INVALID/2BLOCKED, canonical Backbone mean0.27857684323114273 and snapshot dictionary non-mutation during metadata resolution. Hash original latest derived PDF against7c861e118a1f1a32f5adc0207cd80fec677ebc3351de2486756cd206b708d15f without rerender. Persist actual script hash, commands and checks. No source/fixture change to satisfy identity assertions.

- [ ] **Step 3: Read-only version check and preserve29historical note hashes.**

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
$env:TEMP='D:\autogmx\tmp'
$env:TMP='D:\autogmx\tmp'
py -3.14 -B packaging/versioning.py check
```

Save stdout/log on D:, read existing prior SHA manifest for historical hashes/live identity baseline; check all29notes and allfive live files unchanged. Version remains0.6.34; do not execute versioning set.

- [ ] **Step 4: Update3currentdocs with actual new evidence.** Explain I1 is independently accepted at Task1 level, pending final integration review. Record exact new RED/focused/covering counts and warnings/skips from raw Task1 results; previous5/6review+1failure is still historical. Preserve4722pass/2failfull chronology, old556coverage/43derivedchecks/52pagePDF as pre-I1 evidence, original science failures/M1/platform gaps. Do not relabel oldPDF as fresh-I1generated or all-fullGREEN. Link new design/plan. Report no commit/package/push/newruntime, and source closure distinct from deployment validation.

- [ ] **Step 5: Save delta/report and independent documentation/evidence review.** `Manage-I1PointerReview.ps1 -Mode Review -Name 'task-2'`; report `task-2-report.md`. Verify Task1 source/test hashes still identical, original records unmodified, docs hashes recorded. No completed suites rerun.

## Final integration review and handoff

After both tasks accepted, build this plan's union-only5file delta from Task1 original2files + Task2 original3docs. Dispatch fresh most-capable reviewer for actual-path/source-owner/local-global/producer-consumer integration and evidence claims, not a repeated27file predecessor review. Point to all parked/minor/ruling lines. No completed-suite repeat; one focused diagnostic only for a specific unanswered doubt. Apply SDD final onefixwave+onescopedrereview cap if findings occur.

Controller publishes final task status and every new-plan Ruling with error costs, preserving D: workspace since no implementation commits exist. Final integration acceptance can close I1/source-level6/6 only within reviewed scope; it cannot certify old SASA root causes, M1, skipped environments, all-fullGREEN or fresh UU/Linux/HPC runtime. No automatic Git operation, package, newPDF or MD.

## Plan self-review

Task1 covers shared type-aware traversal, all accepted-alias/Mapping/local/global/overlap regression obligations and affected writers/readers/report/publication gates. Task2 covers immutable original evidence/live versions/historical notes and truthful currentdocs. Private helper contract matches both consumers; public signatures do not change. No ambiguous new syntax support, placeholder steps or silent second predecessorfixwave. Approved execution selection is retained; no further execution-choice prompt.
