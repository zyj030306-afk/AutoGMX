# Combined Analysis Publication Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让标准 Analysis 与可选阶段组合摘要/报告通过同一可信发布事务提交，保持科学身份和数值不变，失败可回滚。

**Architecture:** 在 `analysis/combined_publication.py` 增加无 Qt 协调器，复用既有清单、冻结注册表、事务和报告生成器。工作线程保留阶段调度与合并逻辑，只将登记过的摘要/报告改写交给协调器；不修改 GUI 信任门控或科学解释规则。

**Tech Stack:** Python >=3.10、pytest、PySide6；现有 `PublicationTransaction`、`ArtifactManifestWriter`、`FrozenAnalysisResultRegistry`、规范 JSON/metadata-reference 和科学报告接口，不新增依赖。

**Approved spec:** [2026-10-16-combined-analysis-publication-design.md](2026-10-16-combined-analysis-publication-design.md)，用户于 2026-10-16 确认。计划基线 `e75cd07`，版本仍为 0.6.34。

## Global Constraints

- `run_id`、`execution_id`、完整冻结结果及其 `result_set_digest` 必须保留。
- 不把冻结结果内的 `FAILED`、`BLOCKED`、`NOT_APPLICABLE` 等状态提升为科学成功。
- 不根据磁盘现状重新计算哈希并“修好”签名，不用特殊报告恢复入口接纳旧坏结果。
- 尚未进入冻结注册表的大论文图数据继续显示为未纳入/阻止使用。
- 入场和提交前检查现有取消请求；成功提交后才到达的停止请求不追溯撤销有效发布。
- 所有生成测试目录、日志、JUnit、临时文件、缓存、诊断和报告放在 `D:\autogmx`。
- 源码、测试源、Git 和受版本控制的设计/计划仍在当前 C: 仓库；不写机器级环境，不把本机 D: 路径写入便携配置，不遍历 reparse point。
- 不修改 MD 算法、科学验证、GUI 同步全量校验、实时日志读取或历史权限诊断；不安装依赖、不升级版本、不打包、不推送、不启动 UU/MD/Linux/HPC。
- 保留现有未跟踪的 `None/` 和三份历史计划；禁止 `git add .`、清理无关文件或重置工作树。

## 工作目录、验证与证据纪律

仓库：`C:\Users\name is zyj\Desktop\school\postgraduate\Royal Jelly acid\codex\.autogmx-v0611-source-133104`。开始执行前重新读取父级 `AGENTS.md`、`git status --short` 和本计划；若新增重叠修改先核对，不覆盖用户文件。

所有命令示例从仓库运行。只用 stock wrapper 执行 pytest；它路由 TEMP/TMP、缓存、bytecode、basetemp、JUnit 和日志，并恢复进程环境。每批名称含 GUID，不能复用旧目录。

RED → 修改测试/源码 → GREEN 是计划内 TDD；未改代码的权限/锁失败不能通过反复运行消除。任一批失败都保留首次 XML、console、run.json 和临时目录；查明是本修复、测试错误还是已知基线。遇到权限拒绝停止相关文件操作，不变更 ACL，不绕过安全边界。

已有定向基线：105 passed / 1 failed / 9 skipped。`safe_stop.jsonl` 打开权限失败未解决；缺少 `pypdf` 的 9 个 PDF 文本断言未运行。旧整合门禁也未闭合。新通过数不能覆盖这些记录，不能声称全仓全绿或真实科学运行通过。

本计划本身不运行测试，不实现源代码。实施时每任务分别记录 RED/GREEN 批次及 commit；只提交达到该任务验收要求的源码和测试。

## 文件与接口地图

新增：

- `analysis/combined_publication.py`：验证入场、专用输出预检、报告/摘要控制发布；不能 import `app.gui` 或 PySide6。
- `tests/combined_publication_helpers.py`：小型真实发布夹具与只读比较，不写仓库临时文件。
- `tests/test_analysis_combined_publication_v0634.py`：真实清单/冻结快照/报告验证。
- `tests/test_analysis_combined_publication_errors_v0634.py`：故障、取消、并发和回滚。
- `tests/test_analysis_combined_publication_gui_v0634.py`：工作线程、单项完成门控、批处理 relay 集成。

修改：

- `app/gui/main_window.py:6825` 附近的摘要写入/组合报告 helper，以及 `StandaloneAnalysisWorker._run_with_identity` 的标准返回、可选阶段前和最终发布部分。保留其余 UI 结构。
- `tests/test_big_thesis_workflow_v0601.py`、`tests/test_selected_residue_analysis_gui_v0601.py`：调整旧编排 mock 到新边界，不能给生产添加“测试用免信任”开关。
- `docs/updates/v0.6.34.md`：实施后增补本次结果和限制，不重写历史失败。

既有 `analysis/publication_transaction.py`、`analysis/artifact_manifest.py`、`analysis/legacy_result_adapter.py`、`analysis/scientific_report.py`、`workflow/pipeline.py` 原则上不改；使用现有接口即可。若实际测试发现必须修改这些公共契约，先说明原因和影响，不在实现中顺便扩展设计。

最终外部接口（Task 1 先交付无报告选项的可用子集，Task 2 以默认关键字扩展，保持 Task 1 调用兼容）：

```python
@dataclass(frozen=True)
class CombinedPublicationBaseline:
    root: Path
    manifest: ArtifactManifest
    snapshot: FrozenAnalysisResultRegistry
    provenance: RunProvenance
    generation: str | None
```

- `capture_combined_publication(root: Path) -> CombinedPublicationBaseline`：读取一个当前有效且稳定的已提交发布；否则抛出异常，不修改文件。
- `preflight_optional_publication(root: Path, *, has_standard: bool, optional_output_roots: Sequence[Path]) -> CombinedPublicationBaseline | None`：标准发布返回 baseline；无标准且确实 legacy 返回 `None`；可信根 optional-only、无效发布、路径重叠则写入前拒绝。
- `publish_combined_analysis(root: Path, summary: Mapping[str, object], *, baseline: CombinedPublicationBaseline, language: str = "zh", rebuild_report: bool = False, cancelled: Callable[[], bool] | None = None) -> dict[str, object]`：成功提交才返回；取消抛 `WorkflowCancelled`；其他失败保留原异常。
- `rebuild_combined_report(root: Path, summary: Mapping[str, object], language: str, *, result_snapshot: FrozenAnalysisResultRegistry | None = None) -> dict[str, object]`：只负责报告生成和报告字段合并；可信路径必须显式传快照。`None` 只留给真正无可信文件的 legacy 路径，不是可信路径的 fallback。

`CombinedPublicationBaseline` 只是本次调用的已验证基线，不是新的锁或授权令牌。事务权限仍只能由精确的 `PublicationTransaction` 对象提供。

---

### Task 1: 真实摘要修订与数值身份不变

**Files:** Create `analysis/combined_publication.py`、`tests/combined_publication_helpers.py`、`tests/test_analysis_combined_publication_v0634.py`。

**Interfaces:** 消费现有事务、清单与注册表；产出 `CombinedPublicationBaseline`、`capture_combined_publication` 和 `publish_combined_analysis(root, summary, *, baseline, cancelled=None)`。本任务只支持摘要修订，不提供未实现的报告选项。

- [ ] **Step 1: 新建真实发布夹具和 RED 测试。** 夹具复用维护中的 `_run`，模拟外部科学命令，不 mock 清单/事务/加载器。限制旧补丁作用域，避免后续真实 renderer 被意外替换。

```python
# tests/combined_publication_helpers.py
import json
from analysis.artifact_manifest import ArtifactManifest
from test_analysis_trust_standalone_v0614 import _run

def publication_case(tmp_path, monkeypatch):
    with monkeypatch.context() as stage:
        _run(tmp_path, stage, selection=["rmsf"])
    root = tmp_path / "out"
    summary = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    return root, summary

def read_manifest(root):
    value = json.loads((root / "manifest/artifact_manifest.json").read_text(encoding="utf-8"))
    return ArtifactManifest.from_dict(value)

def numerical_records(manifest):
    return tuple(r for r in manifest.artifacts if r.analysis_id != "publication_control")
```

```python
def test_combined_summary_keeps_publication_and_numbers(tmp_path, monkeypatch):
    from analysis import combined_publication as cp
    from analysis.legacy_result_adapter import load_snapshot_or_legacy
    from analysis.metadata_references import resolve_metadata_references
    from combined_publication_helpers import publication_case, read_manifest, numerical_records
    root, summary = publication_case(tmp_path, monkeypatch)
    before = load_snapshot_or_legacy(root)
    first = read_manifest(root)
    baseline = cp.capture_combined_publication(root)
    summary["selected_residues"] = {"status": "complete", "plot_paths": [], "warnings": []}
    result = cp.publish_combined_analysis(root, summary, baseline=baseline)
    after = load_snapshot_or_legacy(root)
    second = read_manifest(root)
    assert before.status.value == after.status.value == "SUCCESS"
    assert before.snapshot == after.snapshot
    assert numerical_records(first) == numerical_records(second)
    assert second.revision == first.revision + 1
    assert second.result_set_digest == first.result_set_digest
    stored = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
    assert stored == result
    assert resolve_metadata_references(stored)["selected_residues"]["status"] == "complete"
    assert not (root / ".analysis_cache/analysis_manifest.json").exists()
```

测试文件补 `import json`。先只运行此节点；预期因缺少协调器而失败，保存 RED。另保留已有实际 GUI writer → INVALID 的历史复现，不重新写原证据。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('combined-t1-red-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_combined_publication_v0634.py::test_combined_summary_keeps_publication_and_numbers','-q')
```

- [ ] **Step 2: 实现入场捕获。** 用 `_root`、`publication_gate_before`、`_verified_publication_content`、`publication_gate_after` 和签名 run snapshot 构造 baseline；这些私有适配集中在此模块。`RunProvenance.from_dict` 读取的是 `manifest.run_manifest_relative_path`，不是可被覆盖的 run mirror。加载 JSON 使用既有严格 `_json`，不接受重复键/非有限常量。

```python
def capture_combined_publication(root):
    root = _root(root)
    gate = publication_gate_before(root)
    manifest, snapshot = _verified_publication_content(root)
    provenance = RunProvenance.from_dict(_json(_safe_path(root, manifest.run_manifest_relative_path)))
    publication_gate_after(root, gate, manifest)
    return CombinedPublicationBaseline(root, manifest, snapshot, provenance,
                                       None if gate is None else gate["generation"])
```

- [ ] **Step 3: 实现摘要事务。** 使用深复制的 JSON 安全摘要，不修改调用者；恢复 `trust_snapshot`、`result_set_digest`、可信路径和 `summary_json` 等权威字段，然后规范化/压缩并用既有 `atomic_write_json` 写入。该 writer 已使用独有同目录临时文件及 finally 清理，不另造固定 `.tmp` 实现。

```python
safe = deepcopy(dict(summary))
snapshot = baseline.snapshot
safe["trust_snapshot"] = {k: getattr(snapshot, k) for k in
                          ("run_id", "execution_id", "result_set_digest")}
safe["result_set_digest"] = snapshot.result_set_digest
safe["output_root"] = str(root)
safe["summary_json"] = str(root / "analysis_summary.json")
safe["trust_manifest"] = str(root / "manifest/artifact_manifest.json")
safe["trust_snapshot_path"] = str(root / "results/analysis_results.json")
safe = compact_repeated_metadata(normalize_runtime_metadata(safe, copy=False))
```

在 `with PublicationTransaction(root, baseline.provenance) as transaction` 内、写文件前用 `_assert_active` 与 `_verified_publication_content` 核对当前 manifest/snapshot 等于 baseline，并核对 `transaction._previous_marker` 的 generation；同时检查规范 root 相等。不能用 `verify_publication_candidate` 核对旧清单：旧清单尚未带本次 transaction ID，该调用会错误拒绝正常入场。写入前后不调用 pending 下的公共加载器。

只重新登记 `summary:analysis_summary.json`：`analysis_id="publication_control"`、`status=AnalysisStatus.NOT_APPLICABLE`、`method="combined analysis publication"`、`method_version=__version__`、`analysis_definition_digest=digest_json({"publication_control": "combined-summary-v1"})`、`source_hashes={"result_set_digest": snapshot.result_set_digest}`。保留所有其他记录，不将新控制 ID加入数值注册表。

```python
publish_manifest_revision(root, baseline.provenance, records,
    results=snapshot.results, publication_state=baseline.manifest.publication_state,
    transaction=transaction)
(root / ".analysis_cache/analysis_manifest.json").unlink(missing_ok=True)
candidate, frozen = verify_publication_candidate(root, transaction)
if frozen != snapshot or numerical_records_of(candidate) != numerical_records_of(baseline.manifest):
    raise ValueError("Combined publication changed frozen numerical results")
transaction.commit()
```

生产模块定义私有 `numerical_records_of(manifest)` 为过滤非 `publication_control` 记录的 tuple，与测试 helper 独立实现。不要 import 测试 helper。取消检查在入场和提交前执行，使用既有 `workflow.errors.WorkflowCancelled`。不捕获异常转成功；让事务 context manager 执行原有回滚。

- [ ] **Step 4: 增补身份/规范化测试并 GREEN。** 对 `summary["trust_snapshot"]` 注入假 ID 后断言发布摘要仍为原快照；对所有原结果逐条比较完整 `to_dict()`，不只比较总 digest。将两个相同的大 `metric_definitions` 结构加入摘要并用 `resolve_metadata_references` 验证无损展开；输入 `summary` 的深复制在调用后必须不变。无效 JSON 值须在提交前失败并恢复有效发布。

```python
original = deepcopy(summary)
expanded = resolve_metadata_references(original)
result = cp.publish_combined_analysis(root, summary, baseline=baseline)
assert summary == original
assert resolve_metadata_references(result)["metric_definitions"] == expanded["metric_definitions"]
assert [r.to_dict() for r in load_snapshot_or_legacy(root).snapshot.results] == [
    r.to_dict() for r in baseline.snapshot.results]
```

实际测试为大结构准备 `metric_definitions={"definition": "x" * 9000}` 及 `nested={"metric_definitions": deepcopy(summary["metric_definitions"])}`，不要引用未创建的字段。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('combined-t1-green-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_combined_publication_v0634.py','tests/test_analysis_metadata_references_v0633.py','-q')
```

- [ ] **Step 5: 差异检查、审查并提交该可用子集。** `git diff --check`；确认没有新增依赖或 Qt import，只 stage 三个新文件；commit `fix: publish combined analysis summaries transactionally`。本仓库为 Python/Qt，适用检查是本计划的 pytest 与 Git 差异检查；fix 技能中的 `yarn prettier`/`yarn linc` 不适用，不能声称这些 Node 工具已经验证本项目，也不为此新增依赖或 suppress 失败。

### Task 2: 冻结报告重建和控制记录保留

**Files:** Modify `analysis/combined_publication.py`、`tests/test_analysis_combined_publication_v0634.py`；接入旧 GUI wrapper 留给 Task 3。

**Interfaces:** 消费 Task 1 baseline/publisher；扩展 `publish_combined_analysis` 为接口地图中的最终签名；新增 `rebuild_combined_report`。现有只传 `baseline` 的调用仍有效。

- [ ] **Step 1: 增加 pending 下真实 renderer 的 RED。** 用 Task 1 夹具，monkeypatch 只包装实际 `analysis.scientific_report.generate_scientific_report`；不替换它的数值、trace、清单生成。发布器应在 pending 内明确传快照。

```python
def test_report_rebuild_gets_frozen_snapshot_under_pending(tmp_path, monkeypatch):
    from analysis import combined_publication as cp, scientific_report
    root, summary = publication_case(tmp_path, monkeypatch)
    baseline = cp.capture_combined_publication(root)
    real = scientific_report.generate_scientific_report
    observed = []
    def render(*args, result_snapshot=None, **kwargs):
        assert load_snapshot_or_legacy(root).status.value == "INVALID"
        assert result_snapshot == baseline.snapshot
        observed.append(result_snapshot)
        return real(*args, result_snapshot=result_snapshot, **kwargs)
    monkeypatch.setattr(cp, "generate_scientific_report", render)
    summary["big_thesis_plots"] = {"status": "complete", "plot_paths": [],
                                   "point_records": [{"mean": 987654321}]}
    result = cp.publish_combined_analysis(root, summary, baseline=baseline,
                                          language="zh", rebuild_report=True)
    assert observed == [baseline.snapshot]
    assert result["report"]["big_thesis_plots"]["status"] == "blocked"
    assert load_snapshot_or_legacy(root).snapshot == baseline.snapshot
    for name in ("MD_analysis_report.md", "MD_analysis_report.html", "MD_analysis_report_trace.json"):
        assert "987654321" not in (root / "report" / name).read_text(encoding="utf-8")
```

在该测试文件顶部导入 `publication_case`、`read_manifest`、`load_snapshot_or_legacy`。RED 预期为新关键字/renderer seam 缺失：

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('combined-t2-red-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_combined_publication_v0634.py::test_report_rebuild_gets_frozen_snapshot_under_pending','-q')
```

- [ ] **Step 2: 迁移而非重写报告组合逻辑。** 从 GUI `_finalize_combined_analysis_report` 提取入 `rebuild_combined_report`，保留 inputs/selected/figure_records/basins/big-thesis 的既有类型检查及 `big_thesis_report_plot_count` 处理。输入契约为 JSON 安全 Mapping，深复制，局部 `_summary_items(summary, key)` 保留原 helper 对非 list/tuple 的拒绝行为。函数不读取未验证的数值作为新统计。

```python
report = generate_scientific_report(
    root, dict(inputs), tuple(str(v) for v in selected), safe, records,
    basins=dict(basins) if isinstance(basins, Mapping) else None,
    language=str(language),
    big_thesis=dict(nested_big) if isinstance(nested_big, Mapping) else None,
    result_snapshot=result_snapshot,
)
safe["figure_records"] = records
safe["report"] = normalize_runtime_metadata(report)
```

上面变量由原 helper 的检查/提取语句定义。可信发布器只在事务内部调用 `rebuild_combined_report(root, safe, language, result_snapshot=baseline.snapshot)`；先得到最终 report 字段再规范化/写最终摘要。其余不重建报告的路径不调用 renderer。

- [ ] **Step 3: 精确更新本次改写的 controls。** `changed_ids={"summary:analysis_summary.json"}`；`rebuild_report` 为真时再加入 `PUBLICATION_CONTROL_PATHS` 中所有 `report:` ID。保留集合外的原始 `ArtifactRecord`，包括 `FINAL_REPORT_CONTROL_PATHS`。所有重新登记路径必须存在且为安全、非空 regular file；缺报告不能删该 control 蒙混提交。

```python
changed_ids = {"summary:analysis_summary.json"}
if rebuild_report:
    changed_ids.update(oid for oid in PUBLICATION_CONTROL_PATHS if oid.startswith("report:"))
records = [r for r in baseline.manifest.artifacts
           if not (r.analysis_id == "publication_control" and r.object_id in changed_ids)]
for oid in sorted(changed_ids):
    writer.register_file(root / PUBLICATION_CONTROL_PATHS[oid],
        analysis_id="publication_control", object_id=oid,
        status=AnalysisStatus.NOT_APPLICABLE, method="combined analysis publication",
        method_version=__version__,
        analysis_definition_digest=digest_json({"publication_control": "combined-summary-v1"}),
        source_hashes={"result_set_digest": baseline.snapshot.result_set_digest})
records.extend(writer._records.values())
```

- [ ] **Step 4: 补充最终报告保留和状态断言。** 使用 `test_final_report_trust_v0614.trusted_project`，先真实 `workflow.pipeline.report(config)` 得到 `reports_complete`，然后 capture/组合发布；前后比较最终 controls 的记录和文件字节，以及 publication_state、完整 snapshot。该夹具已有 PDF stub，因此此用例不算真实 PDF 文本验收。

```python
from test_final_report_trust_v0614 import trusted_project
from workflow import pipeline as wp
root, snapshot, config = trusted_project(tmp_path, monkeypatch)
wp.report(config)
before = read_manifest(root)
assert before.publication_state == "reports_complete"
final_before = tuple(r for r in before.artifacts if r.object_id.startswith("final_report:"))
summary = json.loads((root / "analysis_summary.json").read_text(encoding="utf-8"))
baseline = cp.capture_combined_publication(root)
cp.publish_combined_analysis(root, summary, baseline=baseline, rebuild_report=True)
after = read_manifest(root)
assert after.publication_state == "reports_complete"
assert tuple(r for r in after.artifacts if r.object_id.startswith("final_report:")) == final_before
assert load_snapshot_or_legacy(root).snapshot == snapshot
```

另在同用例保存每个 `final_before` 路径字节再比较。将 `snapshot.results` 的每条状态与 report trace 对应状态比较，保留 `SUSPECT` 和 `NOT_APPLICABLE`；不以发布 SUCCESS 替代科学状态断言。

- [ ] **Step 5: GREEN、审查、提交。** 运行下列命令。报告 PDF 未执行的断言和 skips 单列；不得安装 `pypdf` 补绿。`git diff --check`；只提交本任务两文件，commit `fix: rebuild combined reports from the admitted frozen snapshot`。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('combined-t2-green-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_combined_publication_v0634.py','tests/test_big_thesis_reporting_v0605.py','tests/test_final_report_trust_v0614.py','tests/test_report_frozen_summary_v0635.py','-q')
```

### Task 3: 可选阶段预检与 worker 单一提交边界

Task 2 实施补充（2026-10-16，用户授权后继续）：Task 2 的原验收被共享追踪读取器不兼容 `summary_evidence` 阻断。仅允许修正 `workflow/pipeline.py::_read_report_trace` 并增加 `tests/test_report_trace_reader_v0634.py`。缺省字段保持兼容，已知字段须为 Mapping，原始 JSON 不改写；任意其他未知字段继续拒绝，现有冻结身份/状态/数值一致性检查不变。以新增读取器正向节点作 RED；修改后一次运行新读取器文件、`tests/test_final_report_trust_v0614.py` 及 `tests/test_analysis_combined_publication_v0634.py::test_report_rebuild_retains_final_report_controls_and_scientific_states`。保留原 72/27/9，记录新 counts 和异常，不通过修改夹具或安装依赖补绿。此修复列为 Task 2 fix round 1，独立 scoped re-review 通过后才进入 Task 3。

**Files:** Modify `analysis/combined_publication.py`、`app/gui/main_window.py`；Create `tests/test_analysis_combined_publication_gui_v0634.py`；Modify 上述两个旧编排测试文件。

**Interfaces:** 消费 Task 2 最终发布接口；实现接口地图中的 `preflight_optional_publication`。工作线程沿用现有 started/progress/timing/finished/failed/cancelled 信号和构造参数。

- [ ] **Step 1: 工作线程真实发布 RED。** 新文件提供如下 helper：真实 `_run` 只替代标准阶段内部的外部科学命令；可选工作流为受控返回；最终 publisher/loader 不 mock。

```python
def run_worker(root, monkeypatch, *, residue=False, big=False, standard=True):
    from types import SimpleNamespace
    from app.gui.main_window import StandaloneAnalysisWorker
    worker = StandaloneAnalysisWorker(SimpleNamespace(), root,
        ["rmsf"] if standard else [], 0.0, None, "gmx", "zh", 180, 20, 0, 1, False,
        residue_request=SimpleNamespace(output_dir=root, multimer_mode=False) if residue else None,
        big_thesis_request=SimpleNamespace(output_dir=root) if big else None,
        big_thesis_only=bool(big and not standard and not residue))
    done, failed, cancelled = [], [], []
    worker.finished.connect(done.append)
    worker.failed.connect(failed.append)
    worker.cancelled.connect(cancelled.append)
    worker.run()
    return done, failed, cancelled

@pytest.mark.parametrize("residue,big", [(True, False), (False, True), (True, True)])
def test_worker_optional_stages_leave_valid_publication(tmp_path, monkeypatch, residue, big):
    from analysis import standalone as sa, residue_workflow, big_thesis_plotting
    from combined_publication_helpers import publication_case
    root, summary = publication_case(tmp_path, monkeypatch)
    frozen = load_snapshot_or_legacy(root).snapshot
    monkeypatch.setattr(sa, "run_standalone_analysis", lambda *a, **k: deepcopy(summary))
    monkeypatch.setattr(residue_workflow, "run_selected_residue_workflow",
        lambda *a, **k: {"status": "complete", "plot_paths": [], "csv_files": [], "warnings": []})
    monkeypatch.setattr(big_thesis_plotting, "run_big_thesis_plots",
        lambda *a, **k: {"status": "complete", "plot_paths": [], "warnings": []})
    done, failed, cancelled = run_worker(root, monkeypatch, residue=residue, big=big)
    assert not failed and not cancelled and len(done) == 1
    assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
    assert load_snapshot_or_legacy(root).snapshot == frozen
```

文件顶部导入 pytest、json、deepcopy、loader。先运行这个参数化节点，预期当前 worker 的事务外替换导致 INVALID：

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('combined-t3-red-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_combined_publication_gui_v0634.py::test_worker_optional_stages_leave_valid_publication','-q')
```

- [ ] **Step 2: 实现预检。** 对 `has_standard=True` 使用 capture，比较每条已登记路径和所有可选目标树；对 `has_standard=False` 先检查公共 publication gate 及 `_has_trust_files`，只允许无可信文件且非 pending/owner 的 legacy。可信根 optional-only 抛中文错误，明确要求独立输出目录或标准分析；残缺清单不能降级。

```python
for raw in optional_output_roots:
    target = _safe_path(root, raw)
    for record in baseline.manifest.artifacts:
        recorded = _safe_path(root, record.relative_path)
        if recorded == target or target in recorded.parents or recorded in target.parents:
            raise ValueError("可选阶段输出与已登记产物重叠，已停止覆盖。")
```

还要对 `PUBLICATION_CONTROL_PATHS`、`FINAL_REPORT_CONTROL_PATHS`、run/results/marker/owner/cache 控制路径执行相同比较，而非仅检查已登记 records；保护 `RunProvenance` 中所有 `path_scope="root"` 的非空源记录的 `relative_path`，不从 external_input 的 basename 猜出本地路径。目标不允许是根、外部路径、`..` 或 reparse point。

worker 根据实际 request.output_dir 构造目标：残基的 `selected_residues`、`vmd_session`（现有 `VMD_SESSION_DIRNAME`）、`.analysis_cache/vmd_commands`、`logs` 和 `.autogmx-control/runtime.lock`；大论文图的 `big_thesis_plots` 及其同树 staging。当前 stop_file 位于本根 `.autogmx-control`，`CommandRunner._runtime_root` 返回本根，`workflow.runtime_state.append_safe_stop_event` 写 `logs/safe_stop.jsonl` 并使用上述 runtime.lock，日志已由 `logs` 树保护。不能把共享根目录本身作为“递归输出树”。请求输出根不同于 worker 根时拒绝，不先运行再发现覆盖。无需更改残基/VMD/大论文图算法。

- [ ] **Step 3: 接入 worker。** 标准返回后、删除旧可选字段后，若有可选请求或删除标记则执行预检并保留 baseline；无标准时同样在可选工作流启动前预检。标准且无组合变化时不 capture、不追加修订。最终替换现有事务外重建/缓存删除/写摘要代码：

```python
if changed_optional_summary:
    summary = dict(_json_safe_analysis_value(summary))
    if baseline is not None:
        summary = publish_combined_analysis(self.output_dir, summary, baseline=baseline,
            language=self.language,
            rebuild_report=has_big_thesis or removed_previous_big_thesis,
            cancelled=lambda: stop_requested(stop_request_path(self.output_dir, "analysis")))
    else:
        if has_big_thesis or removed_previous_big_thesis:
            summary = _finalize_combined_analysis_report(self.output_dir, summary, self.language)
        (self.output_dir / ".analysis_cache/analysis_manifest.json").unlink(missing_ok=True)
        _write_analysis_summary_atomic(self.output_dir, summary)
```

`changed_optional_summary` 明确定义为现有四个条件的 OR。legacy 分支也写好 `summary_json`，保留 JSON 安全接口和原警告，不造可信身份。`_write_analysis_summary_atomic` 改用既有 `atomic_write_json`，消除固定临时文件；可信分支不再调用它。GUI `_finalize_combined_analysis_report` 只做 JSON 安全转换后委托 `rebuild_combined_report`，保留旧直接测试的 legacy 行为，不能在可信分支无快照调用。

- [ ] **Step 4: 更新旧编排 mock 并增加预检/清理回归。** 旧测试用 fake 标准字典不再足以模拟可信发布。只验证顺序/合并的用例在测试内 patch 新 capture/publisher 边界并明确其不证明信任；可信端到端用上面的真实夹具。禁止在生产使用“缺 manifest 就当 legacy”的标准路径。

新增参数化用例：`selected_residues`、`big_thesis_plots` 旧摘要的添加→不再请求→移除，每轮使用前轮实际已提交 summary，标准 stub 只返回当前已发布值；检查旧 plot/warning 后缀删除、必要报告重建、loader SUCCESS。对无变更标准运行保存 manifest 字节，结束后断言不变。无标准的 legacy-only 沿原行为；可信根/残缺根拒绝时用 `Mock(side_effect=AssertionError("must not run"))` 验证所有可选 runner 未被调用。

```python
before = (root / "manifest/artifact_manifest.json").read_bytes()
done, failed, cancelled = run_worker(root, monkeypatch, residue=True, standard=False)
assert failed and not done and not cancelled
optional_runner.assert_not_called()
assert (root / "manifest/artifact_manifest.json").read_bytes() == before
```

`optional_runner` 是该测试提前安装到 `run_selected_residue_workflow` 的 Mock，不使用全局未定义对象。路径重叠测试从真实 baseline 的一条 numerical record 取路径，把其父目录传给预检，断言文件字节与 manifest 不变。

- [ ] **Step 5: GREEN、审查、提交。** 运行下列命令；核对科学状态/门控未改，`git diff --check`；只 stage 本任务五文件，commit `fix: route optional analysis stages through one publication boundary`。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('combined-t3-green-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_combined_publication_gui_v0634.py','tests/test_analysis_combined_publication_v0634.py','tests/test_big_thesis_workflow_v0601.py','tests/test_selected_residue_analysis_gui_v0601.py','tests/test_big_thesis_gui_v0601.py','-q')
```

### Task 4: 失败、并发、取消和回滚故障矩阵

**Files:** Create `tests/test_analysis_combined_publication_errors_v0634.py`；必要的最小错误传播修正在 `analysis/combined_publication.py`，不重写公共事务。

**Interfaces:** 消费最终 publisher、baseline、preflight；故障仅注入实际文件/renderer/清单/事务边界，不引入生产 `test_mode` 或注入框架。

- [ ] **Step 1: 新建参数化故障测试。** baseline 使用真实夹具，保存 `DEFAULT_CONTROL_PATHS`、marker、report/tables 的字节与路径集合（只遍历这两棵生成目录，不遍历整个根或链接）。阶段取 `report,summary,cache,manifest,candidate,commit,owner_release`，各自只在候选写入时抛同一个 `primary=OSError("injected "+stage)`，避免误伤夹具创建或回滚。分别 patch cp 的 renderer、摘要 `atomic_write_json`、精确缓存路径 `Path.unlink`、cp 的 revision writer/candidate verifier、事务 commit marker writer、精确 owner 路径的首次 unlink。

```python
with pytest.raises(OSError) as caught:
    cp.publish_combined_analysis(root, changed, baseline=baseline, rebuild_report=True)
assert caught.value is primary
assert load_snapshot_or_legacy(root).status.value == "SUCCESS"
assert load_snapshot_or_legacy(root).snapshot == baseline.snapshot
assert {p: p.read_bytes() for p in before} == before
assert not (root / pt.OWNER_PATH).exists()
```

定义 `before` 为 `{Path: bytes}`；`changed=deepcopy(summary)` 并加残基摘要。成功回滚时新增报告/表格文件应移除，旧集合恢复。补充底层 writer 两种失败：`os.fdopen` 的 write 失败（仅在该调用局部 context 中 patch），以及 `_replace_with_retry` 对摘要替换抛错；检查没有固定 `.tmp` 或新的 `.analysis_summary.json.*.tmp` 残留，不把旧无关临时文件删掉。

- [ ] **Step 2: 新增回滚失败/所有权边界用例。** 报告先写一份候选再抛 `primary`，同时仅对旧报告的 rollback `pt.atomic_write_bytes` 抛 `PermissionError("rollback denied")`。断言捕获的仍是 primary、异常 notes 包含 rollback、marker 仍 pending、公共 loader INVALID。另仿照 `tests/test_publication_error_boundaries_v0633.py::test_commit_owner_release_denial_is_failure_not_success` 模拟持续 owner unlink 拒绝，验证 retained fence 阻止公共 SUCCESS；将 owner 内容变成不同 writer 时也不能擅自删它。Step 1 的一次性释放拒绝与此持续拒绝分开，不能共用“回滚必成功”的断言。

```python
assert caught.value is primary
assert any("rollback" in note.lower() for note in getattr(primary, "__notes__", ()))
assert pt.read_publication_marker(root)["phase"] == "pending"
assert load_snapshot_or_legacy(root).status.value == "INVALID"
```

既有“unlink 已实际完成但系统调用随后报错”的 post-delete owner syscall 不确定性不在本轮新增故障矩阵内，不宣称被修复或获得原生平台认证；不为它重设计公共事务协议。若本计划明确列出的普通文件/所有权故障已使现有公共事务无法满足批准设计，应报告阻塞并请求单独扩展，不在 helper 中绕过公共所有权约束。

- [ ] **Step 3: 新增并发、坏旧数据与取消测试。** 首先发布一次新修订，再拿旧 baseline 发布，断言在摘要/renderer 写入前拒绝，当前新修订字节不变。另开真实事务占用目录时拒绝第二 writer；事务 pending 内的公共读者 INVALID，而发布器新 candidate 的 token 校验正常。直接修改已登记摘要后 capture/publish 必须拒绝，不能重签；删除 run snapshot 或伪造 pending 也不得降级为 legacy。

```python
baseline = cp.capture_combined_publication(root)
cp.publish_combined_analysis(root, summary, baseline=baseline)
current = (root / "manifest/artifact_manifest.json").read_bytes()
with pytest.raises(ValueError):
    cp.publish_combined_analysis(root, summary, baseline=baseline)
assert (root / "manifest/artifact_manifest.json").read_bytes() == current
```

取消测试不依赖计数猜测时机：renderer 包装器完成真实渲染后设置 `stop["requested"]=True`，publisher 的 `cancelled=lambda: stop["requested"]` 应在提交前抛 `WorkflowCancelled` 并恢复旧发布；入场即为 True 时无文件变更。提交后才改变 stop 标志，验证已返回的有效 publication 不被撤销，不为此新增 GUI 状态机制。

- [ ] **Step 4: 一次 RED 后修正最小错误路径，再 GREEN。** 先执行下列第一条命令，记录哪些是预期缺陷、哪些现有事务已正确通过。若全通过就记录无需改生产，不强造 RED。只对明确未满足设计的 helper 行为做最小修正；不能为故障测试降低异常优先级或放宽验证，再执行第二条相邻覆盖命令。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('combined-t4-red-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_combined_publication_errors_v0634.py','-q')
```

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('combined-t4-green-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_combined_publication_errors_v0634.py','tests/test_publication_transaction_v0633.py','tests/test_publication_error_boundaries_v0633.py','tests/test_publication_recovery_v0633.py','-q')
```

- [ ] **Step 5: 审查并提交。** 检查每个故障保留首异常、没有成功返回、回滚结果与原科学状态一致；`git diff --check`；只 stage 新 errors 文件及确实需要的 helper 修正，commit `test: enforce combined publication rollback and ownership boundaries`。

### Task 5: GUI/批处理完成门控、相邻回归和交付记录

**Files:** Modify `tests/test_analysis_combined_publication_gui_v0634.py`、`docs/updates/v0.6.34.md`；生成报告仅在 `D:\autogmx\reports`。本任务不修改版本身份或公共 GUI 完成校验逻辑。

**Interfaces:** 消费 Tasks 1–4 最终 worker/publisher。使用现有 `AnalysisPage._on_done`、`BatchTerminalRelay` 和 batch generation/dataset gate；不增加第二套完成状态。

- [ ] **Step 1: 单项门控与 worker 信号测试。** 创建真实发布并通过 worker 组合后，设置 page 的 `_frozen_single_request={"output_dir": str(root), "request": {"selection": ["rmsf"]}}`，观察 `_single_state_terminal`，调用真实 `_on_done(done[0])`；断言发生 completed 而非 failed，不能 patch loader 成 SUCCESS。另对 publisher 抛错/取消的 worker 断言 done 为空，failure/cancelled 各走正确单一信号。page 在测试后 deleteLater/processEvents，沿用 session QApplication。

```python
terminal, errors = [], []
page._single_state_terminal = terminal.append
page._on_failed = errors.append
page._on_done(done[0])
assert terminal == ["completed"]
assert not errors
```

`done` 来自 Task 3 `run_worker` 的实际成功结果。测试无需启动 GROMACS 或实际窗口。

- [ ] **Step 2: 批处理接入与迟到信号测试。** 使用真实 `QThread` 运行同一 `StandaloneAnalysisWorker`，通过 `BatchTerminalRelay(page, generation, dataset_id)` 连接完成/失败信号，沿现有 `tests/test_analysis_batch_thread_affinity_v0604.py` 的有限 QEventLoop/QTimer 清理模式。page 的 terminal 接收测试记录线程、generation、dataset、已提交 marker 和真实 loader 结果；只 patch后续 UI 图表展示，不替换发布。

```python
assert observed["thread"] == page.thread()
assert observed["generation"] == generation
assert observed["dataset_id"] == dataset_id
assert observed["publication_status"] == "SUCCESS"
assert observed["marker_phase"] == "committed"
```

记录函数以 page 的实际 `_on_batch_item_done(summary,generation,dataset_id)` 签名接收，observed 值在该接收时读取。对旧 generation 或不同 dataset 调用真实 `_accept_batch_terminal` 应为 False；对 worker 发布失败走 failed relay，不走 done。`QTimer` 和 `QThread.wait` 各用有限 3000ms 清理，不以无限等待掩盖失败。

- [ ] **Step 3: 执行新增门控和一次相邻覆盖批次。** RED/GREEN 若 Step 1–2 暴露缺陷，保留两批；若现有 worker 接入已满足则记录直接通过。不得修改生产完成门控来迎合测试。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('combined-t5-covering-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_combined_publication_v0634.py','tests/test_analysis_combined_publication_errors_v0634.py','tests/test_analysis_combined_publication_gui_v0634.py','tests/test_analysis_trust_standalone_v0614.py','tests/test_big_thesis_workflow_v0601.py','tests/test_big_thesis_reporting_v0605.py','tests/test_big_thesis_gui_v0601.py','tests/test_selected_residue_analysis_gui_v0601.py','tests/test_final_report_trust_v0614.py','tests/test_publication_integration_v0633.py','tests/test_publication_transaction_v0633.py','tests/test_publication_error_boundaries_v0633.py','tests/test_publication_recovery_v0633.py','tests/test_analysis_report_projection_v0634.py','tests/test_report_frozen_summary_v0635.py','tests/test_analysis_metadata_references_v0633.py','tests/test_analysis_large_metadata_v0634.py','tests/test_analysis_batch_thread_affinity_v0604.py','tests/test_analysis_worker_lifetime_v0529.py','-q')
```

这不是全仓 suite。历史失败的 `test_verified_checkpoint_evidence_not_saved_percent` 不作为本修复的“重试项目”，但保留它尚未解决的状态。覆盖中若出现同类权限拒绝，保留原记录并报告验证边界，不能排除失败节点再宣布覆盖通过。

- [ ] **Step 4: 形成新证据与版本说明。** 用下面命令确定报告路径，再以 `apply_patch` 创建该路径，不覆盖旧报告。填入每批实际 run path、代码 commit、JUnit counts/时间/exit、skip/warning/reason、科学身份前后比较及失败原文；读取各批 `results.xml` 和 `run.json`，不能从 console 的末尾一句猜计数。记录报告 SHA256。

```powershell
$actualReportPath = Join-Path 'D:\autogmx\reports' ('AutoGMX-v0.6.34-combined-publication-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[guid]::NewGuid().ToString('N')+'.md')
if (Test-Path -LiteralPath $actualReportPath) { throw 'Report path already exists' }
$actualReportPath
```

在版本说明最上面新增日期小节，内容严格使用本次观察值：修复了何种发布错误、冻结数值和状态如何证明未改、哪些 fault/GUI/批处理用例通过，以及 safe_stop/PDF/旧整合门禁和真实平台仍未闭合。不要把旧结果重新标为本次全绿，也不要宣称每个平台都验证过。

```powershell
$run = 'D:\autogmx\tests\' + $actualRunName
[xml]$junit = Get-Content -LiteralPath (Join-Path $run 'results.xml') -Raw
$junit.testsuites.testsuite | Select-Object tests,failures,errors,skipped,time
Get-Content -LiteralPath (Join-Path $run 'run.json')
Get-FileHash -LiteralPath $actualReportPath -Algorithm SHA256
```

`$actualRunName`、`$actualReportPath` 必须由本次 wrapper 输出和新建报告的精确路径设置，先验证位于规定 D: 子目录；它们不是待填文档占位，也不是删除目标。

- [ ] **Step 5: 最终自审与提交。** 对照规格 1–9 节审查 git diff、有效/无效路径、取消与失败注入、科学状态、metadata 无损、Qt-free import 和 D: 路由。若使用子代理执行，按该技能进行独立规格/质量审查后才接受任务；未取得独立结论时明确标记待审。

`git diff --check`；只 stage 新 GUI 测试和 `docs/updates/v0.6.34.md`，commit `test: verify combined publication completion and document scope`。读回最终 commit/status，保留无关 untracked 文件。给用户的结论区分“源码修复”“受控命令回归”“真实科学运行未执行”。不推送、不打包、不升级版本。

## 规格覆盖自审

- 规格问题与目标：Tasks 1、3 的实际 writer/loader 回归；不是仅 JSON 可读。
- 数值不变/科学状态：Tasks 1、2 的完整 snapshot、records、trace 和 reports_complete。
- 最小组件与单一发布边界：Tasks 1–3；公共事务/验证器原则上不改。
- 原发布入场/并发修订/可选路径重叠：Tasks 1、3、4；旧清单与新候选的 token 校验分开。
- 报告先于最终摘要、typed controls、缓存回滚：Tasks 1、2、4。
- legacy/optional-only/坏旧结果：Tasks 3、4；没有信任晋级。
- 异常/取消/回滚失败与 pending：Task 4；GUI/批处理信号 Task 5。
- 数据路由/验证声明/已知失败：全局约束及 Task 5。

已检查接口名称/参数在后续任务一致；报告选项只在 Task 2 加入，Task 1 的已交付路径持续可用。所有代码片段均是计划中的修改/测试内容，不表示已写入对应源文件或运行通过。本文自审不替代实施后的独立审查。

## 执行交接

计划完成后由用户选择：1. 逐任务子代理实施并进行规格/质量审查（推荐）；2. 当前会话逐项实施并设检查点。选择前不启动子代理、不改生产或测试源。可用的对应技能为 `subagent-driven-development`；若选择 inline 而 `executing-plans` 不可用，明确说明缺失后按本文逐项/验证/检查点执行，不伪称加载了缺失技能。
