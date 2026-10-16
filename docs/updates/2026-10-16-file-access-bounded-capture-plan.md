# Bounded Two-Node File Access Capture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 对两个最新访问失败节点执行一次限时、精确范围的文件系统抓取，保存可审查的复现或未复现证据，不预设根因。

**Architecture:** 一个不可并行拆分的操作任务：预检及停止状态配置 → 门禁核验 → 单批运行及限时停止 → 保存/核验/分类。只修改本计划的执行状态；所有原始和派生诊断产物放在 D:。控制器通过独立规格/质量审查验收，不自行重复测试。

**Tech Stack:** 已有 Microsoft Process Monitor 4.11 x64、computer-use 的 `@oai/sky`、PowerShell、stock Run-AutoGMXTests.ps1、Python3.14/pytest。

**Spec:** `docs/updates/2026-10-16-file-access-bounded-capture-design.md`，提交 `cf5a36ece77a558fa1e8baf97a7d5034cdc3affb`，用户“确认”书面复核。既有源码基线 `e07e26c67a734b39edb27f90521fd3311075f093`；保持当前非 main/master checkout。沿用已选逐任务子代理及独立审查，不重新询问执行方式。

## Global Constraints

- 不修改生产源码、测试源码、科学算法、结果身份、成功/checkpoint 门禁、版本或超时预算；不增加写入重试或吞异常。
- 不更改 ACL、UAC、防护、索引或无关应用设置，不抓取范围外活动，不发布、打包、推送或删除数据。
- 测试仅两个精确节点各一次，唯一 RunName `file-access-two-node-20261016-01`。目录已存在则停止，不覆盖、不自动换名、不循环重试、不增负载或扩大 suite。
- 新测试/缓存/字节码/TEMP/TMP/JUnit/脚本/原始证据/报告全部在 D:/autogmx，维护源码、Git 和受控文档留当前 C: 仓库。不修改机器级环境或便携配置，不遍历重解析点。
- 抓取只允许精确 Path 前缀和 File System Event Class；包含所有访问者、成功/失败及 Close 操作。实际核验 Drop Filtered Events、D: backing 和启停状态。
- 抓取上限自启用采集起120秒。开始前必须落实已验证的工具定时停止或用户独立两分钟计时/正常停止；不能靠模型之后再轮询保证时限。无此条件不开始。
- 若达到上限而测试未完成，正常停止采集并明确覆盖不完整；不终止无关程序。未复现则记录未复现并停止，任何通过不得抹除历史失败。
- 使用 computer-use 受支持接口，遵守逐次观察/输入/刷新和有限恢复；UAC/权限提示交用户处理，不绕过。
- 本诊断不代表父 Task5/whole-branch 通过，真实 UU/GROMACS/MD/Linux/HPC、广泛科学和安全验证仍 NOT RUN。

## File structure

| Path | Responsibility |
| --- | --- |
| 本设计、本计划 | 已批准范围与执行状态，仅这两份维护文档属于本诊断 Git 变更 |
| D:/autogmx/tmp/sdd/2026-10-16-file-access-bounded-capture | 本计划专有 ledger、brief、report、review package，保留不删除 |
| D:/autogmx/evidence/procmon-file-access-20261016-01 | setup.md、file-access.pml、file-access.csv；原始证据不覆盖 |
| D:/autogmx/tmp/procmon-session-20261016-01 | Process Monitor 进程局部 TEMP/TMP |
| D:/autogmx/tests/file-access-two-node-20261016-01 | wrapper 创建的唯一测试输出根，不提前创建其 basetemp |
| D:/autogmx/reports/AutoGMX-v0.6.34-file-access-two-node-20261016-01.md | 本批完整诊断报告及因果限制 |

### Task 1: Collect and classify one bounded two-node capture

**Files:** Create上述D:产物；Modify本计划checkboxes。禁止改动生产/测试源码、wrapper或其他维护文档。

**Interfaces:** Consumes批准设计、当前源码哈希、两个既有pytest节点及签名Procmon64.exe；Produces一次运行的原始PML/CSV/JUnit/run.json/console/logger、setup时间记录、完整报告和仅执行状态文档提交。无TDD/新测试源码：这是一项诊断，不构造新的RED/GREEN。UI/权限/计时条件缺失时返回NEEDS_CONTEXT，保存已完成准备，不重复创建或运行已完成步骤。

- [x] **Step 1: Verify baseline, unique destinations and tool**

Read `workflow/runtime_state.py:287`、`workflow/runner.py:340` 的直接写入/错误合同及两节点定义，不广泛审计旧仓库。用 `git rev-parse HEAD`、`git status --short`、`Get-FileHash`记录runner/test哈希，`Get-AuthenticodeSignature`重新核验 `D:/autogmx/tools/procmon-20261015-01/bin/Procmon64.exe` 为Microsoft有效签名。对所有拟创建目录逐祖先检查ReparsePoint，实际run根必须不存在；只创建证据、Process Monitor tmp和本计划dossier，不能重用旧raw目录。只读观察现有ProcMon进程；不启动第二个未知会话、不终止别人的进程。

- [x] **Step 2: Configure while stopped and establish independent stop**

先完整读取computer-use SKILL.md、guidance.md、confirmations.md及需用的API文档。通过node_repl初始化`@oai/sky`并选择实际返回的唯一窗口。无现有窗口时，启动已验证EXE，使用`/NoConnect`确保无采集；Process局部TEMP/TMP指向上述D:tmp，恢复调用者环境。若需要交互窗口可正常显示；安全提示用户手动处理。启动参数不当作配置已生效证据。

在停止状态通过实际界面配置并核验：`Path begins with D:\autogmx\tests\file-access-two-node-20261016-01\ Include`、`Event Class is File System Include`；所有会遗漏访问者或Close的排除项禁用，成功操作不排除。核验已应用、Drop Filtered Events勾选和命名backing `D:\autogmx\evidence\procmon-file-access-20261016-01\file-access.pml`。截图/观察不得推断截断字段。计时使用工具已验证能力，否则请用户提前准备独立两分钟计时；用户尚未确认计时就不开始抓取。输入无效按技能一次恢复后停止，不写自定义Win32/特权输入或编造配置二进制。

setup.md记录每个门禁观察、精确路径、工具身份、时间、输入失败和手动接管步骤。此步骤未完成则返回NEEDS_CONTEXT，明确不运行测试。

- [ ] **Step 3: Start verified capture, run exactly once, stop bounded**

执行偏差（2026-10-16）：已核验精确范围、命名 D: backing/PML 后仅运行指定两节点一次，结果2 passed；但保留事件首末14:20:49.6514870–14:23:56.9409002跨度187.2894132秒，证明超过120秒至少67.2894132秒。用户确认独立计时准备/启动，自动正常停止输入无效后交用户手动停止；实际启停时刻未精确记录。本项限时要求未满足，保持未勾选；不补抓、不重跑、不声称合规。

实际观察到精确范围采集已开始且D:PML存在之后，立即一次执行：

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' `
  -RunName 'file-access-two-node-20261016-01' `
  -TestArguments @(
    'tests/test_runner_bounded_drain_v0635.py::test_finite_descendant_flood_after_exit_is_bounded[True]',
    'tests/test_runner_bounded_drain_v0635.py::test_normal_running_output_exceeds_post_exit_limit[False]',
    '-q')
```

用短时返回/会话继续读取输出，不能阻塞超过60秒影响停止协调。正常在wrapper完成后立即正常停止；120秒到则停止抓取并记录测试是否仍进行。记录独立计时机制、实际采集开始/停止、wrapper起止、观察时间的不确定性；不把最后一条文件事件或PML写入时刻当成采集停止。一次运行后即使未复现也不得再次运行。两项不是都完成、出现不同异常或捕获条件失效，均如实分列，不推断通过。

- [x] **Step 4: Preserve exports and verify evidence**

停止后导出All events/CSV到本次指定路径，保留PML。正常关闭本任务的ProcMon后普通读取/计算SHA256；拒绝访问就记录并停止，不改权限或替代读取。核对CSV列与行数、首末事件、所有Path在精确前缀、工具事件计数；缺失、范围异常或采集不完整都作为实际限制，不声称完整因果证据。不要输出无关敏感内容。

```powershell
$run='D:\autogmx\tests\file-access-two-node-20261016-01'
[xml]$xml=Get-Content -LiteralPath (Join-Path $run 'results.xml') -Raw
$meta=Get-Content -LiteralPath (Join-Path $run 'run.json') -Raw | ConvertFrom-Json
$suite=$xml.testsuites.testsuite
$suite | Select-Object tests,failures,errors,skipped,time
$meta | Select-Object Started,Finished,ExitCode,Arguments
Get-Item -LiteralPath (Join-Path $run 'pytest.log') | Select-Object Length
Get-FileHash -LiteralPath 'D:\autogmx\evidence\procmon-file-access-20261016-01\file-access.pml','D:\autogmx\evidence\procmon-file-access-20261016-01\file-access.csv' -Algorithm SHA256
```

实际tests应为2但不把期望代替证据；有skip逐项分类。console/logger噪声保留，logger级别不是pytest失败数。检查本次测试自己记录的清理事实和精确PID，不影响其他进程；没有独立PID证据则披露。保存运行后源码hash及git状态，确认生产/test未改。

- [x] **Step 5: Classify, report and commit only execution status**

取证保存/分类报告完成，独立审查待进行。完整报告 `D:/autogmx/reports/AutoGMX-v0.6.34-file-access-two-node-20261016-01.md`；操作与哈希记录在本次 evidence/setup.md 和专属 task-1-report.md。CSV8075行与工具计数一致，范围外0；历史 Python safe_stop 追加失败未复现，20条 SHARING VIOLATION 均为 SnapGene 的其他路径读请求，不能归因历史失败。无源码修复，历史与父 whole-branch 门禁不转绿；Step3时限偏差保留。

写完整D:报告：baseline/实际运行source身份限制、所有原始路径/hash、命令/单次运行、门禁/覆盖时间、两用例结果与计数/耗时/退出/skip/noise、失败操作及同路径访问时间序列。缺乏句柄标识不能假定同句柄；只有潜在机制不能归因。未复现明确写未复现；无源码修复，历史失败和平台/科学限制保留。TDD不适用，不伪造RED/GREEN。

任务报告写本dossier `task-1-report.md`，返回DONE_WITH_CONCERNS、NEEDS_CONTEXT等真实状态。仅任务实际完成后更新本计划执行checkboxes并提交这个文件；部分准备停在手动条件时不提前勾满或提交完成状态。`fix`的Yarn命令不适用此Python文档/诊断任务，用窄范围Git检查，禁止扩大运行测试。

```powershell
git add -- docs/updates/2026-10-16-file-access-bounded-capture-plan.md
git diff --cached --check
git commit -m 'docs: record bounded two-node capture execution status'
```

不自行派子代理或审查者。独立审查由控制器派发，只读现有raw，不能复跑测试。规格与质量均通过后才接受该诊断报告；这不转绿历史gate。

## Controller acceptance and plan self-review

- 此任务UI步骤有序且只有一个操作者；沿用逐任务实施/独立审查，禁止并行实现/输入。UI手动接管属于门禁，未满足时暂停并明确要求用户操作。
- task brief及review package通过技能脚本显式输出D:；诊断进展和raw保留，禁止自动删dossier。既有未跟踪None/和三个旧plan不触碰。
- 自审对应：设计2→Step1/3；设计3→Step2；设计4→Step2/3；设计5→Step4/5；设计6→Global Constraints/报告。生产源码不变、无新依赖、无构造结果、无占位API、无额外测试批次。
- 单任务review检查执行与证据，最终只覆盖本诊断文档/报告和门禁，不冒充父whole-branch。缺失最终review模板时使用已安装code-review-expert及四references；不产生新测试或扩大审查。
