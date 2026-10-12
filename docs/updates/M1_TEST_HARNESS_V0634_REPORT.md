# M1 测试夹具与 xunit2 证据报告 — v0.6.34

日期与状态：2026-10-10 M1 Task 3 文档快照。Task 1、Task 2 独立规格通过、质量 Approved；Task 3 文档独立审查及 M1 最终整合复审待控制器执行。此快照不预先声明后续门禁 verdict。源码版本仍为 0.6.34，未发行。

[已批准设计](2026-10-10-m1-test-harness-design.md) · [实施计划](2026-10-10-m1-test-harness-plan.md) · [版本记录](v0.6.34.md) · [更新索引](README.md)。批准输入是本机 `D:\autogmx\reports\M1-preflight-20261010-01.md`；M1 过程根为 `D:\autogmx\tmp\sdd\2026-10-10-m1-harness`。D: 路径仅标识本机审计文件，不是便携配置。

## 实现范围与科学证据边界

Task 1 仅修改两个事务 helper 文件、新增 `tests/transaction_sampling.py` 与 `tests/test_transaction_sampling_harness_v0634.py`。测试 helper 在模块 reader 和 coordinator 导入别名处抛出 `OSError("transaction sentinel fixture: actual sampling unavailable")`，standard 的 late import 也读到同一模块边界。真实 `actual_sampling_from_role_evidence` 不被替换，role/path/count/axis/SHA256 校验保持；真实准入、publication/source identity、registry/cache 与 rollback 继续执行。禁读 spy 断言调用数为零，真实可信 snapshot/digest、旧 bundle byte equality、source mutation 和 render failure 均有回归。

standalone planned sampling 为 full / stride 1，保留用户 cap/window，未观测 counts 与 trajectory interval 保持未知；pipeline 原模拟 selected_interval_frames / estimated_analyzed_frames 200 只标为 planned-only。combined helpers 的两种顺序及 monkeypatch restoration 已覆盖。actual sampling 为 UNAVAILABLE，没有 fabricated coordinates/elements/timestamps/validated frame count；invalid TPR 的 unknown-element 与 hbond fail-closed 语义不变。没有修改生产 parser/destructor/validator、算法、依赖、全局 MDAnalysis/autouse/warnings/JUnit 配置。

Task 2 仅修改 `tests/test_first_frame_rmsd_gromacs_equivalence.py`，新增 `tests/test_rmsd_junit_harness_v0634.py`。integration 私有 recorder 保留原 result JSON，改用 `record_testsuite_property` 的 `rmsd_gromacs_equivalence` suite property，envelope 包含 `test_owner`、`evidence_path`、`result`。独立 calibration 前提、full-series 计算/比较/成功断言和环境 skip 契约保持。

Task 3 只读既有报告/复审、原始 XML/console/log/run.json 与 SHA256，更新本报告、版本记录和索引；没有新 suite、旧 I1、版本检查、renderer 或远程 runtime。Task 1/2 的实际文件基线及控制器 guards 与 Git HEAD 归因分开；前序 dirty/untracked 修改保留。

## 分批原始测试记录

每行是一个独立 parent run；JUnit 栏顺序为 tests / failures / errors / skipped。时间来自 console，exit/参数来自 run.json，不与 XML 的累计时间混用。链接指向原 results.xml；同一目录的 console.log、pytest.log、run.json 与 basetemp 全部保留。子进程是其 parent harness 的证据，不能再与 parent 数量相加；focused 的 deselection 也不是 skip。

| 原始批次与 JUnit | console / exit | JUnit | pytest warning 与原始 logger |
| --- | --- | --- | --- |
| [m1-reader-callers-20261010-01](D:/autogmx/tests/m1-reader-callers-20261010-01/results.xml)（实现前诊断） | 2 passed / 2 warnings / 18.92 s / exit 0 | 2 / 0 / 0 / 0 | 2 PytestUnraisableExceptionWarning；logger 1 invalid-TPR CRITICAL |
| [m1-sampling-red-20261010-01](D:/autogmx/tests/m1-sampling-red-20261010-01/results.xml) | 12 failed / 12.92 s / exit 1 | 12 / 12 / 0 / 0 | 0 pytest warnings；logger 1 netCDF4 WARNING + 3 invalid-TPR CRITICAL |
| [m1-sampling-green-focused-20261010-01](D:/autogmx/tests/m1-sampling-green-focused-20261010-01/results.xml)（失败中间迭代） | 2 failed / 10 passed / 90.94 s / exit 1 | 12 / 2 / 0 / 0 | 0 pytest warnings；logger 1 netCDF4 WARNING + 5 invalid-TPR CRITICAL |
| [m1-sampling-green-focused-20261010-02](D:/autogmx/tests/m1-sampling-green-focused-20261010-02/results.xml) | 5 passed / 8 deselected / 27.90 s / exit 0 | 5 / 0 / 0 / 0 | 0 pytest warnings；logger 1 netCDF4 WARNING + 2 invalid-TPR CRITICAL |
| [m1-sampling-green-covering-20261010-01](D:/autogmx/tests/m1-sampling-green-covering-20261010-01/results.xml)（最终事务门禁） | 259 passed / 832.38 s / exit 0 | 259 / 0 / 0 / 0 | 0 pytest warnings；logger 1 netCDF4 WARNING + 177 invalid-TPR CRITICAL |
| [m1-sampling-scientific-boundary-20261010-01](D:/autogmx/tests/m1-sampling-scientific-boundary-20261010-01/results.xml)（专用源码门禁） | 65 passed / 36.78 s / exit 0 | 65 / 0 / 0 / 0 | 0 pytest warnings；logger 1 netCDF4 WARNING + 3 invalid-TPR CRITICAL |
| [m1-junit-red-20261010-01](D:/autogmx/tests/m1-junit-red-20261010-01/results.xml) | 2 failed / 10.73 s / exit 1 | 2 / 2 / 0 / 0 | 子进程 xunit2 PytestWarning 被 scoped error gate 提升为 setup error；parent 无 warning-summary、pytest.log 空；另一个 child 是缺 recorder import error |
| [m1-junit-green-20261010-01](D:/autogmx/tests/m1-junit-green-20261010-01/results.xml) | 3 passed / 1 skipped / 10.05 s / exit 0 | 4 / 0 / 0 / 1 | 0 pytest warnings；pytest.log 空；真实等价性因 GROMACS unavailable 为 NOT RUN |

采样 RED 保留 forbidden-reader / missing-helper / unknown-plan 不匹配。focused-01 的两个 source-mutation 失败来自测试初始异常 tuple/message 预期错误；生产正确抛出 `AnalysisInputContractError`（RuntimeError 子类）及 `INPUT_CHANGED_DURING_RUN`，禁读 spy 已为零。测试改为要求该精确 contract，render failure 仍要求精确 OSError 与注入 message；旧 bundle/snapshot digest 断言不弱化。focused-02 只选 mutation/restoration，新增 combined helper restoration 后共 13 harness cases，随后最终 259-case gate 覆盖全部。所有 RED、中间失败和 partial 历史输出原样保留。

最终事务 run 的六个 consumer 是 `test_analysis_trust_standalone_v0614.py`、`test_analysis_trust_pipeline_v0614.py`、`test_analysis_publication_metadata_v0631.py`、`test_publication_integration_v0633.py`、`test_publication_error_boundaries_v0633.py`、`test_analysis_standalone_cross_tree_provenance.py`，加新 transaction harness。科学边界 run 为 `test_analysis_v14_reuse.py`、`test_first_frame_rmsd.py`、`test_effective_first_frame.py`、`test_trajectory_capability_v17.py`、`test_analysis_diagnostic_closure_v0634.py`。两项最终 sampling runs 的参数均含 `-W error::pytest.PytestUnraisableExceptionWarning`；Task 2 parent/child 均为 xunit2 与 `-W error::pytest.PytestWarning`。参数、命令与输出原文见各自 run.json、Task 1/2 报告和 child-command.json；没有 blanket suppression。

## xunit2 成功与真实等价性 NOT RUN

GREEN parent 的 3 passes 是两个新 harness cases 加既有 same-frame numerical floor test；真实 integration node 是 1 skip（GROMACS unavailable）。实际真实 GROMACS 等价性及成功独立 calibration 均 **NOT RUN**。

缺输入 child 选择实际 integration node；其 [child XML](D:/autogmx/tests/m1-junit-green-20261010-01/basetemp/test_missing_real_inputs_remai0/child-results.xml) 为 1 test / 0 failures / 0 errors / 1 skip，原因 `REAL_GMX_RMS_EQUIVALENCE = NOT RUN: real TPR/XTC fixture unavailable`。无 testcase properties、无 equivalence suite property、无 evidence JSON。不存在的 GROMACS path 只用于确定地到达缺 fixture guard；没有真实工具执行。

recording-only child 的 [XML](D:/autogmx/tests/m1-junit-green-20261010-01/basetemp/test_recording_only_evidence_r0/child-results.xml) 为 1 test / 0 failures / 0 errors / 0 skips，恰有一项 suite property、无 testcase property。owner 精确为 `test_first_frame_rmsd_gromacs_equivalence.py::test_python_engine_matches_gmx_rms_over_the_full_series`；path 指向该 child-basetemp 下的 [JSON](D:/autogmx/tests/m1-junit-green-20261010-01/basetemp/test_recording_only_evidence_r0/child-basetemp/test_recording_only0/rmsd_gromacs_equivalence.json)。XML 与 JSON result roundtrip 相同，包括 Unicode / XML metacharacters；payload 明示 `recording_only: true`、`REAL_GMX_RMS_EQUIVALENCE: "NOT RUN"`。这是 recording unit 成功，不能认证 calibration、科学 sampling 或真实 full-series equivalence。

## 告警、日志与未处理范围

| 分类 | 本次证据与限制 |
| --- | --- |
| 事务 sentinel XTC 析构 pytest warning | 六个 consumer + harness 的最终 run，以及专用源码边界 run，均无 PytestUnraisableExceptionWarning；真实 reader spy 为零。只支持这些 fixture 边界；没有修复 MDAnalysis 无效 reader destructor 本身，也没有全量重审旧 220/162/157 warnings |
| RMSD record_property/xunit2 | RED child setup error 复现，GREEN suite property、JSON 与 missing-input skip 通过；没有 equivalence success 伪记录 |
| SASA type/mass、非有限 geometry offset reload、V15 unknown-mass PendingDeprecation | 设计中明确单列；没有在 M1 中修复或将全部旧来源归因完成。专用边界 65-case 成功不代表旧全量所有此类噪声消失 |
| TPR parser CRITICAL | 两项最终 sampling logs 分别 177 / 3 条，均 invalid-TPR 诊断；保留 unknown-element/hbond fail-closed；logger severity 不等于 review Critical、pytest warning 或 JUnit failure |
| netCDF4 performance WARNING | 两项最终 sampling logs 各 1 条，原文 `netCDF4 is not available. Writing AMBER ncdf files will be slow.`；属于 logger/dependency availability，不是 pytest warning；未安装依赖或抑制日志 |
| Git LF-to-CRLF | Task 1/2 read-only baseline diff 报告保留工具提示；Task 3 两个 read-only 文档 diff 另有 4 条同类提示（各 baseline/current 一条）；不计入 pytest/JUnit，没有改换行配置 |
| 平台/环境 skips | 新 sampling gates 为零 skip；新 JUnit parent 为 1 GROMACS skip。旧 WinError 1314 / POSIX / checkpoint 等缺口与旧 xfails/subtests 仍按原历史记录；没有改权限或重跑平台环境 |

## 独立接受、身份与后续门禁

[Task 1 report](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/task-1-report.md) / [独立 review](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/task-1-review.md)：规格通过 / 质量 Approved，0 Critical / 0 Important / 1 Minor；Minor 是上表残留 TPR/netCDF4 原始 logger 噪声，继续披露。[Task 2 report](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/task-2-report.md) / [独立 review](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/task-2-review.md)：规格通过 / 质量 Approved，0 / 0 / 0；环境真实等价性未验证明确保留。两项独立 review 未重跑已完成 suites。

Task 3 读取 [raw index](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/task-1-2-run-index.json)，重新核对八个 run 的四项原始文件 SHA256，32/32 一致；读取原 XML/console/log/run.json 验证上表 counts、exit、warning/log 类别和 skip。独立重新读取当前六项测试文件 SHA256，均与 finalized reports 相同：

| 实施文件 | 当前 SHA256 |
| --- | --- |
| tests/test_analysis_trust_pipeline_v0614.py | 702ba153b815fec43c6616e3e8acb40afa78c720e6fcae9de2ba57b3dfe109dc |
| tests/test_analysis_trust_standalone_v0614.py | 0cdbc7de15397e12fccbb9f223d683ddeffab96980162bf2479e51deb5a02b69 |
| tests/transaction_sampling.py | dbb1428425d1608a46572169d8d9c359511e5cd79108feed2ac353f9403cba80 |
| tests/test_transaction_sampling_harness_v0634.py | e8e7430ecb1ff17b3e6905dec37530202782c70a756585c06a5a834fdfa31116 |
| tests/test_first_frame_rmsd_gromacs_equivalence.py | ca38bf6633840871732d79275e75780877bdd6b542bbfb34607d3aadc835949d |
| tests/test_rmsd_junit_harness_v0634.py | 79561165240fc8b44f48419bc29d4d6048c933b36a791f158a706d2e0397d053 |

[Task 1 guard](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/task-1-controller-guard.json) 与 [Task 2 guard](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/task-2-controller-guard.json) 记录实际文件 delta，仅相应授权 test files 变化，HEAD 为 `43472e1cae60c48f4e40cf48bb906b02a50dc60e`。Task 3 开始前，1111 项 task-3-baseline 文件 SHA256 均与当前相同。Task 3 只维护本报告、v0.6.34.md、更新索引；其收尾实际 delta 与 hashes 见 [Task 3 report](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/task-3-report.md)，独立审查由控制器另行执行。

[uu-before.json](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/uu-before.json) 与 [uu-after-test-tasks.json](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/uu-after-test-tasks.json) 记录既有 UU 的两个 manifest 与 analysis_results.json，Task 1/2 后三项 SHA256 全相同。此项是控制器只读 byte identity 证据；没有新 UU 数据或 renderer/scientific runtime。

后续 [M1 final-integration-review.md](D:/autogmx/tmp/sdd/2026-10-10-m1-harness/final-integration-review.md) 是最终门禁路径；截至本 Task 3 快照尚未记录该 verdict。I1 的既有 dated 快照、旧 5/6 review、1-failure 诊断、原全量 4722 passed / 2 failed、旧 fixture-only batches、PDF 视觉/派生证据及各自 review 均保留原范围，没有改写为本 M1 成功。

没有 full suite、commit/stage/merge、package/release/push、版本变更、新 UU/BAT/MD、Linux/HPC/远程 GUI 或科学 runtime。所有新生成测试及审计产物在 D:\autogmx，维护源码/文档在既有 C: checkout。没有新科学等价性、all-full GREEN 或全部日志洁净声明；本报告支持已批准的 harness gates 与清楚的证据归属。
