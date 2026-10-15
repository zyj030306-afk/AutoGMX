# AutoGMX v0.6.34 — bounded drain 测试时序加固设计

日期：2026-10-15（Asia/Singapore）。状态：口头方案以“继续”确认，书面设计提交 `a1af120` 后用户以“确定”确认，进入实施计划。设计提交时尚未修改测试或生产代码、尚未重跑验证。本文是 2026-10-12 自审边界设计单元 C 的测试补充，不是新的 runner 行为设计，也不是 Task 5 完成声明。

## 1. 依据与选择

基线提交：`7bcf911866629dd4fe338f2457b1e4c214f98e6d`，版本 0.6.34。

定向运行 `repair-boundary-procmon-targeted-20261015-01` 为 4 passed / 1 failed / 0 skipped，JUnit 99.155 秒、exit 1。失败节点是 `test_finite_descendant_flood_after_exit_hits_retention_limit[True]`，实际原因 `pipe_eof_timeout` 而不是测试期待的 `output_retention_limit`。原始记录、有限子进程清理证据和限定范围的 ProcMon PML/CSV 均保留在本机 `D:/autogmx`。

独立诊断报告 `D:/autogmx/tmp/sdd/2026-10-12-self-review-boundary-repairs/procmon-diagnostic-independent-review-20261015-01.md` 确认：排空完成后的命令记录关闭于 10:14:01.1397561，子进程的启动标记写入于 10:14:01.2377560，随后才休眠并发出两次大量写入请求。容量数据并没有在已结束的排空窗口内到达。这是测试夹具的时序假设问题，未证明生产逻辑违反单元 C。

采用用户确认的方案：真实有限子进程测试验证生命周期和两种有效边界；受控测试分别严格验证容量先到与期限先到。替代方案是给真实子进程增加就绪/释放握手并维持容量唯一预期，但增加夹具复杂性且仍受运行线程调度影响，本次不采用。增加生产排空期限、固定改报容量原因、删除失败用例或将其无条件 skip 均不属于方案。

## 2. 范围与不变项

唯一可修改的测试源是 `tests/test_runner_bounded_drain_v0635.py`。设计、后续实施计划和日期化说明可维护在仓库文档中；不修改 `workflow/runner.py` 或其他生产文件。

- 生产默认 drain 期限仍为 0.5 秒，退出后每流默认保留量仍为 1 MiB；局部容量测试继续使用每流 4096 字节。
- 保留正常退出真实 code 0、超时 code 124、停止所有权、回调错误优先级、`COMMAND_OUTPUT_INCOMPLETE`、输出不完整禁止发布命令成功 checkpoint 等现有契约。
- 不改变科学算法、角色/hash/status 门禁或正常运行期间的完整输出，不改变版本、不打包、不推送。
- 测试源码、Git 和受控文档仍在 C: 当前仓库；所有生成物、诊断、缓存、字节码、TEMP/TMP、JUnit 和报告都放在 `D:/autogmx`，使用 stock wrapper 和唯一 RunName。
- 不修改保护/权限，不关闭或配置其他应用，不删除旧失败记录、`None/` 或无关草稿，不遍历重解析点。
- 历史 PermissionError 原因未确认，之前整合 gate 和独立的 exit124 调度敏感失败仍保留。此次测试加固通过不能替代整个 Task 5 验收，也不授权新抓取或反复重跑整套测试。

## 3. 三个测试单元

### A. 真实有限后代：验证实际获胜的边界

将有限大量输出测试改名为 `test_finite_descendant_flood_after_exit_is_bounded`，保留 `streaming=False/True` 两个参数。在实施报告中记录旧/新节点映射，原 RED 路径和内容不改写。

继续使用有限自然结束的真实父/子进程。必须断言：正常父进程退出 code 0；早期 `early\n` 输出保留；`output_complete=False`；原因只能是 `output_retention_limit` 或 `pipe_eof_timeout`；退出后的 stdout/stderr 保留量每流不超过 4096 字节；保留现有正常调度下小于 2 秒的返回断言；保留有界自然完成/PID 消失检查。

增加或加强命令记录一致性断言：记录中的原因与返回结果相同，含 `COMMAND_OUTPUT_INCOMPLETE`，并且没有命令成功 checkpoint。在断言前保存本次 timing/原因/完整性等测试证据，便于未来失败诊断；只保存非敏感字段。不得通过重试、更大生产期限、删参数或全局 warning 屏蔽制造绿色结果。

真实用例允许两种原因仅因为先到达的边界不同；它不负责单独证明容量分支正确。严格容量责任由单元 B 承担，严格迟到/期限责任由单元 C 承担。

### B. 受控容量先到：保留精确容量原因

保留 ASCII 和 invalid-UTF8 两个现有参数，以及 `_CommandOutput` 的真实 reader/队列/丢弃逻辑，不伪造最终原因或返回结果。

先以有界同步确认早期输出已被消费；设置 post-exit 后释放受控 Pipe；在有限的测试设施等待内确认 reader 已触发现有 `discard_event`，并精确断言 `output_retention_limit`，再调用 drain。测试设施等待最多 3 秒，显式失败并清理，不能转成 skip，也不能被解释为生产 drain 期限变更。

保留每流 4096 字节上限、UTF-8 字节计数、队列 maxsize 128/最终清空、结果内部收集引用和 callback 释放，以及 Pipe 自然关闭/有限数据消费断言。所有释放和线程清理在 finally 中完成，即使某条断言失败也不得遗留测试拥有的等待线程。

### C. 受控期限先到：迟到数据不能改变已返回结果

新增受控迟到输出用例：早期文本先可读取；额外字节和 EOF 在 drain 返回之前被明确扣住。使用受控 monotonic 时钟和真实 `_CommandOutput` 逻辑，把同一个 0.5 秒剩余预算耗尽；不能手动设置 `incomplete_reason`、closed 或 mock 最终 result 来证明结论。

精确断言 `pipe_eof_timeout`、`output_complete=False`、早期输出保留、受控时钟不超过指定 deadline、各 worker join 只能消耗同一剩余预算。返回后才释放迟到字节和 EOF，验证 reader 在丢弃模式中有限自然完成，已返回 stdout/stderr/原因保持不变且内部队列和引用不再增长；finally 必须释放并有界回收测试线程。

保留既有 controlled-clock shared-join/wait 用例、正常运行超容量但不截断用例、不完整输出不发布成功 checkpoint 用例及现有 safe-stop 竞态断言；不调整本次范围外的 `.7s` inherited-parent timeout 测试。

## 4. 实施与验收

书面设计经用户核对后，生成一个窄范围实施计划，沿用已选的逐任务子代理实施＋独立规格/质量审查。设计阶段不执行新的 pytest，也不重复原不稳定用例以追求 RED；既有定向失败和独立分类作为已保存的基线证据。

验证先运行修改后的单个测试模块，再运行该模块与 runner/checkpoint/stop 的相邻模块：`test_runner_checkpoint.py`、`test_console_runner_stop_failures_v0633.py`、`test_console_runner_stop_race_v0631.py`、`test_windows_safe_stop_v0615_runner.py`、`test_windows_safe_stop_v0615_checkpoint.py`。每批使用独立的新 D: RunName，保留日志、JUnit、run.json 和 basetemp，记录全部失败/skip/时间，不把失败批次改写成成功。

必须确认 diff 仅为授权测试/文档、生产源码 hash 未变化、有限测试进程/线程已清理、独立审查认可三个单元的责任分工，并补齐旧/新节点与原 RED 的映射。任何新增科学或生产缺陷另行分类，不扩大本任务修复范围。

完成措辞仅为“bounded-drain 测试时序加固已验证”，不是“文件锁冲突已解决”“整合 gate 已通过”或“全部历史问题已修复”。真实 UU/GROMACS/MD/Linux/HPC、整个仓库 suite 和安全验证均未包含。

## 5. 设计自审

- 范围一致：只改一个测试源，生产期限、容量和成功/失败门禁不变。
- 责任完整：真实生命周期、精确容量、精确期限分别有独立断言，不以宽泛原因集合代替所有容量验证。
- 有界性明确：生产 0.5 秒、容量 4096 字节与设施等待最多 3 秒不同；无无限 wait/join 或遗留测试线程。
- 历史诚实：原 RED 与非绿色整合 gate 保留；未重现的 PermissionError 没有被宣布修好。
- 没有占位条款、版本/发布动作、权限绕过或无关重构；实施需另有具体计划与独立审查。
