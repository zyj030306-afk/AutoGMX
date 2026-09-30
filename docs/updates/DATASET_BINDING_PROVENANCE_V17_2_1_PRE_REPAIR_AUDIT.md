# Dataset Binding + External Input Provenance V17.2.1 — Pre-repair Audit

日期：2026-09-30（Asia/Singapore）。

审计基线：AutoGMX **0.6.27**，提交
`4c1a97000bef8f03699b0494a8339a8fae5d4704`，分支
`autogmx-v0623-analysis-v12`。

任务依据：用户提供的 *Dataset Binding Audit + External Scientific Input
Provenance P0 Repair V17.2.1*。本文是实施前审计，不是修复完成报告。
本轮未修改产品源码、版本或数值算法，未提交、推送或重新发行。

## 1. 结论与证据等级

- **HISTORICAL_CONFIRMED_PROVENANCE_BUG**：用户真实 Windows/GROMACS
  日志中的 outside-root 发布失败有明确依据。但当前基线已经包含
  `1fb5e30` / `e42c418` 的外部输入修复，不能把旧实现当作当前源码。
  当前 sibling-input trusted publication 回归通过；真实用户 workload
  的最终发布尚未重跑验证。
- **DATASET_BINDING_BUG_NOT_REPRODUCED**：本轮执行 M5/WT/MUT 同 basename
  诊断，明确选择 WT，五段链路始终为 WT。没有证据允许重写 GUI selection
  architecture。
- **CONFIRMED_SOURCE_SAFETY_GAPS**：合成故障注入复现了运行中源轨迹变化仍能
  发布，以及外来 heavy trajectory 在拒绝前已被 PCA 消费。另一个 65 MiB
  诊断证明：未被抽样覆盖的内容变化可以不改变当前 command checkpoint key。
  这些是执行/信任边界缺口，不是 GUI 错绑的复现。

证据标签：`SOURCE` 为直接源码，`TEST` 为已有 pytest 回归，`DIAGNOSTIC`
为临时夹具调用现有逻辑，`HISTORICAL` 为既有归档审计或本次附件陈述。
所有 GROMACS 数值命令均为合成 runner；不可据此声称真实 GROMACS 成功。

## 2. 附件要求的 20 个源码问题

| # | 问题 | 当前实现与源码证据 |
| ---: | --- | --- |
| 1 | GUI 选择后哪个对象是真实 selection？ | `AnalysisDatasetPanel` 的当前 `QTreeWidgetItem` 携带 dataset ID；执行集合来自 `checked_dataset_ids()`。`AnalysisPage._datasets_by_id[id]` 给出实际 `AnalysisDataset`，其 `inputs` 是具体来源。当前编辑对象与批量勾选集合是两个状态，不应混为一谈。见 `app/gui/analysis_dataset_panel.py:146,164,192`。 |
| 2 | 使用 row/text/path/object/ID？ | 使用 `Qt.UserRole` 存储的 **dataset ID** 查字典。dataset ID 的生成包含 source root、相对目录和候选文件的完整位置，不是 `md` 或 `md.xtc` basename。位置是 GUI binding identity，不是 scientific run ID。见 `analysis/input_datasets.py:366`。 |
| 3 | 开始分析至 AnalysisInputs 的完整调用链？ | 导入：`_refresh_detection` → `discover_analysis_datasets(self._paths)` → `_make_dataset` / `_make_inputs` → `_install_dataset_discovery`。选择：panel signal → `_set_current_dataset(id)` → `dataset.inputs`。执行：`_run` 的 discovery 分支 → `_build_batch_plan` → checked ID 查对象 → `replace(dataset.inputs, ...)` → `AnalysisBatchJob.inputs` → `_start_next_batch_job` → `StandaloneAnalysisWorker.run` → `run_standalone_analysis`。仅勾选一套数据也走这个入口。见 `main_window.py:8754,8954,11249,11600,12606,7143`。 |
| 4 | 创建 AnalysisInputs 后再 discovery 吗？ | GUI job/worker/standalone 数值链路没有再次 discovery。旧 `run_from_paths()` 和 CLI 则在进入 standalone 前调用一次旧 `discover_inputs()`。冻结请求恢复通过 `decode_frozen_request()` 重建明确路径，不用 discovery。见 `standalone.py:3255,3283,3403`、`app/gui/analysis_resume_worker.py:26`。 |
| 5 | 单数据集执行重新扫描父目录吗？ | 已绑定 GUI job 和 `run_standalone_analysis(inputs, ...)` 不扫描父目录。旧 convenience 入口只扫描用户给出的 paths，但如果用户给的是整个 project，会在那个范围内择优选文件，不能等同于安全的唯一绑定入口。 |
| 6 | selected root 会从 WT/09_md 扩大吗？ | scanner 不向上寻找来源。用户选择 WT/09_md 时 source root 保持该目录；用户选择 project 后，dataset 的 `selected_roots` 保留 discovery source root，具体 topology/trajectory 仍为各 dataset 目录下的文件。此字段是扫描范围，不意味着执行又扫描 project。见 `input_datasets.py:123,299,484`。 |
| 7 | refresh/sort 会改变 row→dataset 映射吗？ | panel sorting 当前关闭，身份在 item.UserRole 中，非 row-index 绑定。refresh 清空 items/checks/current state 后重新安装按 ID 查找的对象；没有保留旧行号并映射到新行的路径。已有 stale catalog 结果按 dataset ID、generation、topology fingerprint 拒绝。不能由此证明所有真实交互时序都已验证。见 panel `set_discovery()`、`main_window.py:8815` 起的安装与 `9020–9174` 的异步 guards。 |
| 8 | analysis_plan.json 何时生成？ | standalone 在 sampling、坐标/索引准备、能力 probe、输入/cache identity 后首次写入；**不是首个 source-consuming 命令之前**，无 GRO 时 `resolve_coordinates()` 已运行 trjconv。plan 在 PBC/heavy/spatial materialization 与实际 capability 解析后继续更新。pipeline 在 preprocessing 前写 plan，但此前已 probe backend 和构建 planned identity。见 `standalone.py:1769,2235,2257,2367,2434,2477,3190`、`pipeline.py:1050,1100`。 |
| 9 | plan 写入后 inputs 还能变化吗？ | `AnalysisInputs` 是可变 dataclass，standalone 反复读取其字段。GUI job 用 `replace()` 脱离原对象，但仅显式复制 ligand 列表，部分字典/列表仍共享；job 的 frozen dataclass 不使嵌套 inputs 不可变。更重要的是 source **文件 bytes** 可在计划与发布之间变化，目前无整轮稳定性断言。冻结的 persistent request JSON 不等于 OS 文件冻结。 |
| 10 | 首个 source-consuming 命令的 TPR/XTC 来自哪？ | 无 GRO 时 `resolve_coordinates()` 用 `inputs.topology/trajectory` 导出 frame0；有 GRO 时首个 source trjconv 是 `preprocess_trajectory()` 的 whole 命令，参数来自同一 inputs 的 topology 和 source trajectory。见 `standalone.py:1769,2269`、`trajectory.py:431`。 |
| 11 | downstream trajectory paths 来自哪？ | `preprocess_trajectory()` 返回 geometry/aligned/reference 与已有 role hashes；heavy helper 返回 fitted 或本 run heavy_uniform；spatial helper 返回 SASA/receptor-relative roles；coordinator 写入 options，再由 `AnalysisTrajectoryRouter` 和 standard analyses 消费。这是合法的派生链，不能要求所有 `-f` 都等于源 XTC。见 `trajectory.py:623,1119`、`standalone.py:2303–2434`、`standard.py:1211,1332`。 |
| 12 | standalone 与 batch 是否同一 binding path？ | GUI 中单个 checked dataset 和多个 checked datasets 共用同一 batch-job → worker → standalone 路径。无 discovery 的 legacy 单次入口使用 frozen request decode → 同一 worker。集成 MD pipeline 另用 `production_files(project_root, config, replica=...)`，不使用 GUI discovery。见 `pipeline.py:865`。 |
| 13 | provenance 为何要求 scientific input 在 root 下？ | **旧版本**把所有四个 file roles 一起送进 root-relative helper，导致真实 P0。**当前版本**中 tpr/source_trajectory/input_structure 允许 external，只有 analysis_trajectory 强制 root。standalone root 已是 output_dir。pipeline 的 provenance root 仍是 project_root，而 writer/publication 是 analysis_root，存在需要明确校准的两种作用域。见 `provenance.py:291`、`standalone.py:2933`、`pipeline.py:1683,1800`。 |
| 14 | normalize_relative_path 谁在使用？ | 当前直接调用处限于 provenance builder、artifact `_safe_path` / `register_file`、publication snapshot 相对路径生成。全仓相关 Python 搜索没有其他直接调用。它解析 symlink 后用 `relative_to(root)`，逃逸仍失败。见 `provenance.py:145,310`、`artifact_manifest.py:93,306,454,456`。 |
| 15 | ArtifactManifestWriter 是否依赖 strict containment？ | 是。`_root`、`_no_links`、`_safe_path`、`_file` 同时限制 root、traversal、symlink/junction/reparse point、非空 regular files，并复核 artifact 内容和 run/execution lineage；发布不会因为 external input 而放宽这些条件。见 `artifact_manifest.py:80,87,98,295,368`。 |
| 16 | build_run_id 包含 path 吗？ | 不包含。当前键是 identity schema、TPR SHA、source SHA、analysis trajectory SHA、时间窗、atom count、object registry digest。它也不直接包含 EDR/index/GRO SHA、CPU、用户名或 output path。EDR/index 等额外来源与设置进入 AnalysisDefinitionDigest/cache identity；不能把这个 digest 和既有 run_id 合约混为一谈。见 `provenance.py:156`、`standalone.py:1019`。 |
| 17 | FileProvenance 当前 schema？ | FileProvenance 无独立 version 字段，由 **RunProvenance schema 2** 定义：root scope 用 relative_path；external_input scope 用 sanitized logical basename；两种都含完整 SHA 与 size。RunProvenance 目前只覆盖 structure/tpr/source/aligned 四个记录，EDR/user NDX 在 cache/scientific payload 内，而非独立 run-provenance role。见 `provenance.py:174,228`、`docs/schemas/run-provenance-v2.schema.json`。 |
| 18 | legacy 怎么反序列化？ | `FileProvenance.from_dict()` 将无 path_scope 的 schema-1 记录解释为 root；RunProvenance 接受 1/2，拒绝 v1 内 external scope、未知 scope、external analysis trajectory。trusted loader 也接受 run snapshot 1/2，numerical snapshot 仍是 1；验证不重写旧文件。见 `provenance.py:210,247`、`legacy_result_adapter.py:487`。 |
| 19 | StrongFileIdentityRegistry 何时复用？ | standalone/pipeline/standard entry decorators 提供 invocation-local scope；sampling/cache source fingerprints、trajectory role hashes、scientific validation 与最终 provenance 可复用稳定 stamp 的完整 SHA。NTFS ChangeTime/POSIX ctime 支撑缓存失效。临时 WT 诊断源 XTC 为 4 次请求、1 次完整读取、3 次命中。**persistent freeze/inspect 的 hash_input() 仍有独立 SHA loop，其局部 cache 不与 worker strong registry 共享；Qt 跨线程也不会自动传递 ContextVar。** comparison 验证已发布生成物，不重新扫描原 source XTC。见 `file_identity.py:91,108,163,182`、`resume.py:195,244,268`。 |
| 20 | publication failure 为什么在后期发生？ | provenance 构建仍位于 numerical processing/plotting 后、报告/publication 前。目前没有独立 PROVENANCE_POLICY_PREFLIGHT。runnable() 主要检查非 None，未完成 existence/readability/role/schema/输出 policy 可行性检查；因此其它输入/policy 失败仍可能很晚暴露。旧 outside-root 本身已被上一轮 role separation 修复，不能声称本轮又复现了它。见 `standalone.py:178,1961,2933`。 |

## 3. 本轮诊断记录

### 3.1 同名数据集选择链路

临时夹具：`project/{M5,WT,MUT}/09_md/md.{tpr,xtc,edr,gro}`。
调用真实 discovery、Qt panel ID/check-state、page batch-plan builder、standalone
coordinator；仅环境检测、catalog worker 与 GROMACS/报告使用已有测试替身。

```text
GUI selected item.UserRole = WT dataset ID
→ selected discovery object.directory = WT/09_md
→ AnalysisBatchJob.inputs = WT/09_md/md.tpr + md.xtc
→ analysis_plan.inputs = WT/09_md/md.tpr + md.xtc
→ first source trjconv -s WT/09_md/md.tpr -f WT/09_md/md.xtc
→ load_snapshot_or_legacy(output).status = SUCCESS
```

三个 dataset ID 不同。结论为 `DATASET_BINDING_BUG_NOT_REPRODUCED`。
本轮未以 row-sort 为假想原因创建新 selection 架构。sorting 不是当前绑定机制，
专门的 row-index reuse 修复为 `NOT_APPLICABLE`；现有 stale-catalog 回归通过。

历史 M5：附件称旧 plan/inputs/source commands 均指向 M5，这最多说明该次执行
在那些观测点已绑定 M5。没有同期 GUI selection ID/冻结时刻的证据，无法分辨
误选、旧 request、较宽 scope 或真实 earlier divergence；不得写成
`REQUEST_ALREADY_BOUND_TO_M5` 已独立确认，更不能宣称已确认 GUI row-index bug。

### 3.2 运行中 source mutation

在真实 standalone coordinator 的“运行所选分析…”进度回调中，预处理后更改
原 source XTC 内容。不是在 hash 函数内部注入变化。

```text
mutation_injected_after_preprocessing = true
aligned.role.source_sha256 = f9e1a756ea8da3c89a0369fb078762428c64b36ee59d38854ec3b9c0a290d05c
publication.source.sha256 = 99b29d2a184cb79694ff7a8fa9695a1a60f0f69ef31da9ff118265492b140ee8
source_digests_equal = false
INPUT_CHANGED_DURING_RUN raised = false
publication loader = SUCCESS
```

结论：现有“哈希期间变化”检查不足以代替整轮 source stability 检查。
合成 numerical outputs 的可信加载成功不表示其数值具有真实科学有效性；这里
证明的是不一致 source snapshot 仍能完成 publication。

### 3.3 外来 generated heavy trajectory

保留 WT 来源，故意将 heavy helper 返回路径替换为
`analysis/M5-run/processed/heavy/heavy_uniform.xtc`。

```text
foreign generated path consumed = true
consuming commands = covar, anaeig
error = null
TRAJECTORY_LINEAGE_MISMATCH before consumption = false
```

这是**人为注入的执行边界测试**，不是 GUI 自行跳转到 M5 的证据。
当前 role evidence 有 source/parent hashes，但并无所有 derived roles 的
run-root/source-lineage admission gate，heavy record 尤其未绑定 parent SHA。

### 3.4 大输入 command checkpoint 精确身份缺口

使用 65 MiB `md.xtc`，在 4 MiB 偏移修改一个字节，再恢复 mtime；该位置不在
现有 first/middle/last samples 中。调用真实 `_command_checkpoint()`，未执行
GROMACS 或伪造数值成功状态。

```text
input_strategy = sampled
full_source_sha_changed = true
sampled_input_sha_changed = false
command_checkpoint_key_changed = false
bounded registry performed fresh reads = true
```

因此不是缓存 stamp 没失效，而是**重读后的 bounded identity 本来就不覆盖
全部 bytes**。普通 `CheckpointStore` 的 `file_fingerprints()` 是完整 SHA；
不能用它的通过结果推断 CommandRunner 的 sampled required-input 身份同样精确。
见 `workflow/runner.py:545,561,586`、`file_identity.py:225,279`。

### 3.5 实际 comparison 生成物

现有 cross-tree 测试先验证 Reference/Comparators publication，再调用真实
ComparisonWorker/ComparisonEngine。测试完成目录中另行检查到非空：

- `comparison_summary.json`、`comparison_summary.csv`、`comparison_request.json`；
- metric overlay/difference/distribution 图与 RMSF `top_changed.csv`；
- `report/comparison_report.html`、`plot_manifest.json`、summary heatmap。

不是仅检查 schedule 被调用。GUI finalize/queued-launch seam 使用替身 thread，
engine/worker 随后同步真实执行；没有声称真实 Qt 后台线程或真实 GROMACS 已验证。

## 4. 必須维持的 provenance policy

此表是本轮目标；当前 primary scientific roles 已满足 external admission，
EDR/user NDX 的独立 provenance 记录、提前 policy gate 仍待补齐。

| Role | Outside output root allowed | Root containment required |
| --- | ---: | ---: |
| source TPR | YES | NO |
| source XTC/TRR/TNG | YES | NO |
| source GRO/PDB | YES | NO |
| source EDR | YES | NO |
| user NDX | YES | NO |
| md_whole.xtc | NO | YES |
| md_nojump.xtc | NO | YES |
| md_center.xtc | NO | YES |
| md_fit.xtc | NO | YES |
| heavy_uniform.xtc | NO | YES |
| generated geometry/aligned/receptor-relative/SASA trajectories | NO | YES |
| generated index/XVG/CSV/XPM/PNG/PDB/cache artifacts | NO | YES |
| reports/manifests/publication control files | NO | YES |

`normalize_relative_path` 与 ArtifactManifestWriter 不放宽；不将 root 改为盘根，
不复制巨大 XTC，不以 symlink 伪装内部输入。

跨盘：当前 external builder 使用 resolved file/stat/hash 与 root containment
分类，external 允许分支不需要 commonpath，因此策略不拒绝不同盘。
本轮尚无真实 D:/E: 两盘 IO 验证：`WINDOWS_RUNTIME_VALIDATION_REQUIRED`。
后续补独立 Windows-path policy 单测，不把 PureWindowsPath 当成真实多盘 IO。

外部 input symlink：builder 会 resolve/hash target；但 folder discovery 和
persistent input admission 有明确的 no-link 策略，会拒绝或跳过 links，而不是
因为 target 在 output 外拒绝。generated symlink/reparse containment 始终严格。
不得为了缓存/外部输入支持全局删除这些 no-link guards；显式 source link 若需
接纳，须在独立 admission 边界绑定 canonical target，保持历史 reader 安全。

## 5. 待修缺口与最小建议

| 优先级 | 缺口 | 证据 / 最小范围 |
| --- | --- | --- |
| P0 | source 在运行中变化仍可 publication | mutation 诊断复现；source snapshot 的早期 stat/full identity 与发布前复核必须一致，否则 fail closed。 |
| P0 | 外来 generated trajectory 可在早期被消费 | injected heavy 诊断复现；在 coordinator/runner admission 和 native-consumer 入口校验本 run containment、role/source/parent lineage，不改数学。 |
| P0 | analysis command checkpoint 的大输入身份仍 sampled | 65 MiB 诊断复现；analysis-scoped exact source/derived identity gate 使用已有 strong registry，不能把全 MD runner 顺带改为反复 hash 大文件。 |
| P1 | 缺少 policy feasibility preflight 与标准错误类别 | 当前 source；在 sampling/probe/坐标导出/昂贵分析前检查角色、existence/readability/basic stat、publication root/schema 可表达性。preflight 不算完整 SHA。 |
| P1 | 旧 convenience/CLI 入口遇到歧义仍择优选第一份 | `discover_inputs()` 直接证据；执行入口复用既有 conservative dataset resolver，要求唯一明确组合，返回 AMBIGUOUS_TOPOLOGY/TRAJECTORY，不扫描父目录找替代。不要改 GUI model。 |
| P1 | plan 缺少明确 binding ID；启动日志不总列全 source roles | 当前 source；扩展现有 AnalysisInputs/job/plan trace，打印 dataset、五种来源和 output，并加入 expected-vs-frozen binding 断言。位置信息仅诊断/relink，不进入 scientific ID。 |
| P1 | persistent freeze 与执行分离完整 SHA；EDR/NDX run-provenance role 未显式记录 | source audit；最小接入已有 registry 和临时 stat-guarded identity handoff，不重写 persistent resume。若添加 run-provenance 字段，正式 schema 3 + schema 1/2 backward reading。 |

### 备选方案

1. 仅补日志/测试：能改善定位，但无法闭合已复现的 mutation、lineage、checkpoint
   三个缺口，不推荐作为完整 V17.2.1。
2. **推荐：沿现有对象与执行链补边界检查**。分离 source/generated helper，加入
   lightweight policy preflight、source stat/content freeze 与 publication recheck、
   run-owned derived lineage assertions，以及 analysis-scoped strong checkpoint gate。
   保持 GUI ID 选择、batch state、比较统计与 persistent resume 架构。
3. 重写 GUI/request/scheduler：没有 identity divergence 证据，本轮不采用。

### 待用户确认的设计边界

- 选择 chain 未复现错绑，只增加诊断/断言，不新增 dataset database/request framework。
- 来源缺失返回 `SELECTED_SOURCE_INPUT_MISSING`；绑定不符返回
  `DATASET_BINDING_MISMATCH`；变化返回 `INPUT_CHANGED_DURING_RUN`；外来派生路径
  返回 `TRAJECTORY_LINEAGE_MISMATCH`。不可捕获后标记 SUCCEEDED。
- external/generated 路径策略通过显式 role helper 分开，不削弱共同 strict helper。
  如扩展 provenance roles，发布 schema 3，legacy 1/2 继续读取；artifact manifest
  无需为 external input 改安全合约。pipeline 的 provenance scope 对齐既有
  publication root，不搬动绘图产物或改变数值算法。
- 每个稳定来源的完整 SHA 只产生一次；沿用 StrongFileIdentityRegistry 和可靠
  stat/NTFS ChangeTime 的失效检查。跨 Qt worker 的临时 identity/registry transfer
  只复用本次实际读取证据，不能盲信持久化 SHA 或用户提供的 digest。
- checkpoint scientific key 以 content、settings、backend、role/command 绑定；
  绝对路径保留为诊断/执行 location，不作为 scientific identity。旧 publication-failed
  run 仅复用已可证明匹配的 numerical checkpoints，证据不足的 sampled-only checkpoint
  不能升级为可信，仅重做 publication 的路径也不能绕过 source revalidation。
- 比较仍须 verified trusted publications，补齐 summary/metric/report materialization
  的正式断言，不改 effect size、兼容性或缺失指标语义。
- 保留 `build_run_id()` 的既有 path-independent primary identity 合约；额外 source
  roles 仍明确进入 scientific definition/checkpoint 身份。不机械 bump scientific
  implementation generation：数值/PBC/sampling 没有变化。
- 修复完成后的应用版本按既有自动版本递增偏好为 **0.6.28**；当前审计不改版本。
  本轮没有新的 push/源码包授权，不能沿用上一轮已完成的发行操作。

## 6. 本轮审计测试与未完成 gates

明确使用 Python 3.14.5 和 offscreen Qt；scratch 与 TEMP/TMP 分离，位于仓库外层
`.validation-v17-2-1`，未覆盖用户数据。所有临时 fault-injection 项目已由
TemporaryDirectory 清理；pytest 证据保留在 audit scratch/JUnit 中。

| 项目 | 状态 | 本轮证据 |
| --- | --- | --- |
| Existing provenance/cross-tree publication/comparison/containment/legacy/checkpoint suites | PASS | 118 passed, 7 skipped, 4 warnings；exit 0；`audit-focused.xml`。 |
| Existing GUI checked binding / stale catalog / exact-registry / heavy-role / read-only resume tests | PASS | 13 passed；exit 0；`audit-binding-reuse.xml`。 |
| M5/WT/MUT five-stage binding diagnosis | PASS / NOT_REPRODUCED | 全链 WT，trusted loader SUCCESS；不是正式新增 pytest。 |
| Source mutation admission | FAIL | 变化未被拒绝、最终 source digest 与预处理来源不一致。 |
| Cross-dataset generated heavy admission | FAIL | 外来路径被 covar/anaeig 消费，无 lineage mismatch。 |
| Exact large command input identity | FAIL | 完整 SHA 变化、checkpoint key 不变；65 MiB，不是 5+ GiB 性能测量。 |
| Strict generated traversal / artifact containment | PASS | 当前已有回归通过；未修改 strict helpers。 |
| Real symlink IO checks | USER_VALIDATION_REQUIRED | 7 项跳过：本机没有符号链接创建权限；没有将 skip 写成 PASS。 |
| Complete comparison materialization | PASS（synthetic inputs） | 当前 engine 写出 summary、metric 图/CSV、HTML report；另行目录检查。 |
| Early provenance policy feasibility | FAIL / GAP | 当前没有独立 preflight，尚待正式 negative timing tests。 |
| Same invocation strong source SHA reuse | PASS（synthetic instrumentation） | 4 requests / 1 full read / 3 hits；非真实 5 GiB benchmark。 |
| Cross-worker SHA reuse / 5+ GiB workload | NOT_YET_VALIDATED | 独立 freeze SHA loop 为 source gap；需正式 registry handoff 回归和分级性能证据。 |
| Final full pytest / compileall for V17.2.1 repair | NOT_RUN | 实施尚未开始，不拿上一轮全量结果冒充本轮完成。 |
| Real Windows + GROMACS 2025.1 standalone/batch | USER_VALIDATION_REQUIRED | 未运行真实 gmx workload、真实 F: 来源和不同盘 IO。 |

四个 MDAnalysis synthetic-XTC deallocator warnings 来自现有 sentinel fixture，
非真实 trajectory 数值验证；诊断也出现同类 warning，均保留证据，不掩盖。

```text
V17_2_1_PRE_REPAIR_AUDIT = COMPLETE
DATASET_BINDING_BUG = NOT_REPRODUCED
V17_2_1_IMPLEMENTATION = NOT_STARTED / DESIGN_CONFIRMATION_PENDING
V17_2_1_SOURCE_GATE = NOT_YET_PASS
V17_2_1_WINDOWS_RUNTIME_GATE = USER_VALIDATION_REQUIRED
```

下一步：用户确认最小设计后编写实施计划、正式红绿回归、最小源码修复，输出
`DATASET_BINDING_V17_2_1_REPORT.md`、`EXTERNAL_INPUT_PROVENANCE_V17_2_1_REPORT.md`
和 `V17_2_1_REGRESSION_REPORT.md`。focused → full pytest 0 failed → compileall PASS
后才可给本轮 source gate PASS；真实 runtime gate 单独保留。
