# AutoGMX v0.6.34 — 两用例文件访问失败限时抓取设计

日期：2026-10-16（Asia/Singapore）。状态：用户回复“1”选择推荐的单次限范围 Process Monitor 抓取；本书面设计待复核。未启动新抓取或测试，不代表访问失败已修复。

## 1. 目标与已有证据

源码基线 `e07e26c67a734b39edb27f90521fd3311075f093`，版本保持 0.6.34。前一项 inherited-pipe/timeout 测试职责分离已完成独立审查，本次不重新实施。

最新两个失败都发生在 `workflow/runtime_state.py` 的 `append_safe_stop_event` 打开 `logs/safe_stop.jsonl` 追加写入时，测试子进程实际退出码为 0。模块批次随后成功写入 FAILED 诊断；相邻批次保存了一次 PROCESS_EXITED，后续追加及诊断追加失败。两文件现可读取且不是 ReadOnly，不能据此推断失败瞬间的权限或共享模式。生产代码没有把日志写入失败转换成成功。

历史抓取未捕获相关 Python 失败写入，部分采样读写也没有重叠，不支持归因 SnapGene、防病毒、索引或其他进程。只读评估为 `D:/autogmx/reports/AutoGMX-v0.6.34-file-access-readonly-assessment-20261016-01.md`。本次目标是获得一个从测试开始前到结束后的、范围可靠的操作证据窗口，不承诺偶发问题必定复现。

备选方案是对新建测试文件人为持有不兼容句柄，仅证明错误处理。用户选择真实定向抓取；本设计不实施该备选夹具。

## 2. 唯一测试批次与路径

仅使用现有 stock wrapper `D:/autogmx/scripts/Run-AutoGMXTests.ps1`，唯一 RunName 为 `file-access-two-node-20261016-01`，精确选择以下两个节点各一次：

1. `tests/test_runner_bounded_drain_v0635.py::test_finite_descendant_flood_after_exit_is_bounded[True]`
2. `tests/test_runner_bounded_drain_v0635.py::test_normal_running_output_exceeds_post_exit_limit[False]`

测试根目录 `D:/autogmx/tests/file-access-two-node-20261016-01`；抓取目录 `D:/autogmx/evidence/procmon-file-access-20261016-01`，保存新的 `file-access.pml`、`file-access.csv` 和配置/时间记录；Process Monitor 的进程局部临时目录为 `D:/autogmx/tmp/procmon-session-20261016-01`；最终派生报告放 `D:/autogmx/reports`。所有新脚本、缓存、字节码、JUnit、TEMP/TMP 和过程文件均留在 D:/autogmx，不修改机器级环境变量或便携配置。

创建前检查既有祖先不是重解析点、不遍历重解析点。RunName 对应目录如果已经存在则停止，不覆盖、不自动换名重试、不清理历史目录。维护源码、Git 和受控设计文档仍在当前 C: 仓库。

## 3. 抓取前门禁

使用已有、重新核验签名的 Microsoft Process Monitor，先保持抓取关闭。任何安全/UAC 提示由用户处理；不自动接受或绕过。通过已安装 computer-use 技能支持的接口核验界面，不能用自制原生输入或特权方法替代失效操作。

只保留两个启用的范围 Include 条件：

- `Path begins with D:\autogmx\tests\file-access-two-node-20261016-01\`。
- `Event Class is File System`。

不得增加只看 Python、只看失败结果或排除 System/Close 的过滤。禁用会漏掉范围内访问者/关闭操作的既有默认排除项。观察所有规则已应用，`Drop Filtered Events` 实际勾选；命名 backing file 实际指向本次 D: PML。不允许依赖未核实的启动参数、截断字段或上次配置。

开始测试前必须观察到已启用正确范围的抓取和实际 D: backing file。无法核验则不运行测试。自动输入没有生效时遵循 computer-use 的重新观察/一次允许恢复限制，随后让用户操作；不盲目重复点击。

## 4. 单次运行与两分钟边界

先开始抓取，再执行上述两节点；正常情况下在 wrapper 完成并写出元数据后立即停止抓取。抓取上限从实际启用采集时计为 120 秒，不是 pytest 的生产命令 timeout，也不改变 runner 的 0.25 秒宽限或 0.5 秒 drain。

开始前必须落实独立于模型长等待的停止手段：已验证的工具自身定时停止能力，或者用户事前设置两分钟计时并到时正常停止抓取。不能把模型之后再轮询当作可靠限时设施；无法落实则不开始采集。达到上限而测试尚未完成时，正常停止采集、保留测试与日志并标记覆盖不完整，不终止无关程序，不伪称完整抓取。

只执行这一批一次，不循环复现、不自动 retry、不增大负载、不扩大为模块/六模块/全仓库 gate。没有访问失败就记录“本次未复现”并停止；出现其他失败单独分类，不能强行归为历史访问故障。只允许本任务正常配置/关闭 Process Monitor，不关闭或重配置被观察到的其他应用。

## 5. 保存与证据核验

确认采集已停止后导出本次全部保留事件为 CSV，原 PML 保留。正常关闭工具释放文件，再使用普通读取和 SHA256 核验；读取遭拒则停止并记录，不换方法绕过。绝不覆盖或删除上次 PML/CSV。

核对：CSV 实际列、行数、首末时间、所有路径都在精确测试根目录内；导出计数与工具计数；测试 `run.json` 的节点、起止、ExitCode；JUnit 的 tests/pass/failure/error/skip/time；console/logger 噪声和按类别解释的 skip。保留文件 SHA256、源码基线及运行前后 runner/测试文件哈希。抓取活动时段覆盖与最后一个文件事件时刻分别记录：没有后续事件不自动证明采集提前停止，文件最终写入时间也不等于末次采集事件。

因果判断需要实际失败操作的进程/路径/访问模式/OS 结果、明确时间顺序及足够的相关打开/关闭证据。CSV 缺乏句柄标识或初始句柄早于窗口时，不能仅靠同路径先后排序证明同一句柄或唯一致因。若只有可能机制、覆盖缺口或没有复现，报告中明确保留不确定性，不归咎于进程存在本身。

## 6. 不变项与完成条件

不修改生产源码、测试源码、科学算法、结果身份、成功/checkpoint 门禁、版本或超时预算；不增加写入重试或吞异常。不更改 ACL、UAC、防护、索引或无关应用设置，不抓取范围外活动，不发布、打包、推送或删除数据。

完成条件是单次诊断的实际操作/覆盖/结果/限制得到诚实记录，不是必须取得绿色，也不是必须证明某个预设原因。若证据支持后续源代码修复，再单独设计并验证最小修复；本设计不预授权未知修复。

历史模块/相邻/combined gate 的失败不被本批结果覆盖，父 Task5 整合与 whole-branch 验收仍待完成；真实 UU/GROMACS/MD、Linux/HPC、广泛科学和安全验证仍是 NOT RUN。

## 7. 设计自审与执行前状态

- 范围唯一：两个已存在节点、一个新 RunName、一个精确路径前缀，无额外源码修改。
- 时限明确：120 秒针对抓取，不能偷换生产 timeout；必须先落实可靠停止手段。
- 无成功预设：复现、未复现、其他失败或覆盖不完整分别记录，不自动重试。
- 无历史改写：已有原始证据和非绿色状态全部保留。
- 无未定占位：文件、规则、观察顺序、失败处理和验收边界已指定。
- 已完成：上下文探索、方案比较及用户选择方案1；不需要视觉设计讨论。
- 待完成：用户复核本书面设计后，使用 writing-plans 形成操作计划，再进入工具配置与单次采集。当前没有启动新 Process Monitor、测试或抓取。
