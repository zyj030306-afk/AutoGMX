# v0.6.31 Analysis Publication — 验证报告

日期：2026-10-02，2026-10-03 补充。发布修复及安全停止竞态修复完成；当版全量 4191 passed、0 failed。源码 ZIP / Linux TAR.GZ 已生成并通过包内容与 SHA256 核验。后续真实远程复测已完成，45 结果中 26 成功、19 非成功，清单/报告摘要一致，见[独立审计](REMOTE_ANALYSIS_V0631_RETEST_20261003.md)。下文保留发行时验证历史；后续 v0.6.32 源码修复不覆盖本版归档。

## 证据分级

- 真实远程事实：v0.6.30 在 97% 报 `Unsupported JSON value: WindowsPath`，报告文件存在但没有最终 summary/manifest/mirror，不能视为成功。见 [原始证据记录](REMOTE_ANALYSIS_V0630_RETEST_20261002.md)。
- 本地复现：实际 builder、standalone 与 integrated 协调器均复现同类异常；故障测试显示 11 个报告/表格文件遗留。它们不是捕获的远程 Python 调用栈。
- 本地修复：真实报告/严格 writer/manifest publisher/verifier 参与测试；外部 GROMACS 命令用合成 runner，不能作为真实分子动力学科学验证。

## 已执行的测试

- 初始路径、严格拒绝与两个协调器发布：13 passed。
- definition/digest/plan/summary/manifest/mirror/cache 首次及已有发布故障矩阵，加路径发布与严格拒绝：27 passed。已强化为真实写入后注入异常，并增加 final plan 字节恢复断言，全部通过。
- 命令、独立 energy、hbond fallback、报告 Path 相邻回归：16 passed。
- GUI traceback、后端合同、身份交接：72 passed。强化后的 5 项 traceback 测试全部通过，包含安全路径 ValueError 不遮盖原错误。
- trust、standalone/integrated、跨树 checkpoint 重试与报告相邻测试：128 passed，75 条合成 TPR/XTC 析构 warning；失败后数值命令复用测试通过。
- 版本门禁：41 passed、2 skipped（Windows 不支持 POSIX 权限位测试）；命令/诊断/文档组合复查：10 passed。
- 版本绑定更新与 README 同步期间的一次并行测试先读到旧 README，导致 1 项文档合同失败；同步后上述门禁重跑通过。记录为实施时序问题，不能混作最终全量结果。
- 合成 TPR/XTC fixture 会产生 MDAnalysis 析构 warning；不将其解释为真实输入失败，也不隐去 warning。

## 首次全量结果与新增发现（修复前历史）

命令：`py -3.14 -m pytest -q --tb=short -p no:cacheprovider --basetemp ../.pytest-v0631-full --junitxml ../.pytest-v0631-full-results.xml`。

结果：**4177 passed、1 failed、34 skipped、2 xfailed、149 warnings、12 subtests passed**，耗时 1829.51 秒（30 分 29 秒）。JUnit 保留在仓库外工作目录，不纳入源码包或 Git。所有本轮新增的 36 项回归通过；专项与全量结果重复，不能合计成独立覆盖数量。

唯一失败为 `tests/test_console_runner_stream_v0610.py::test_stream_stop_waits_without_force`，主异常在 `workflow/runner.py:1155`：`UnboundLocalError: checkpoint`。附带 logging closed-file 错误不是该主异常的替代解释，也不是临时目录权限/清理抖动。

单项复测 **1 passed**（2.06 秒）；整个 console stream 模块复测 **5 passed**（3.91 秒）。不以复测通过宣称竞态消失。

源码检查（该次检查时 `workflow/runner.py` 无 diff）确认：子进程和两个 pipe 结束时，停止分派线程可能尚未写入 `stop_outcome`。`_run_streaming()` 的 None 分支调用 `_finalize_exited()`，但没有给局部 `checkpoint` 赋值；其后 `stop_thread.join()` 完成，终态分支读取该变量，触发异常。线程还可能在早先的分支判断后改变 outcome。

当时建议另行确认一个最小修复：先完成已退出进程的停止分派同步，再基于最终 outcome 完成 checkpoint 验证和终态判定；所有分支显式定义结果，不以默认 None 绕开损坏/缺失 checkpoint 的拒绝。用确定性线程时序测试覆盖退出先于 dispatcher、正常停止、有效/无效 checkpoint、超时/信号失败及不强制结束。批准前没有修改 runner。

仅初始化 `checkpoint = None` 不能作为完整修复，可能将未验证检查点视为安全完成。另一选择是交付注明已知缺陷的候选包；当时未采用，正式封包等待确认扩展修复范围。

## 2026-10-03 批准后的安全停止修复

用户回复“确认，继续遇到问题继续修复”。补充设计和计划仍放在 docs/updates；没有提交或推送 Git。

- 新增 `tests/test_console_runner_stop_race_v0631.py`，用事件和 join 控制线程顺序，不靠 sleep 概率。旧代码 **5 failed / 8 passed**：延迟 dispatcher 的无/有效/缺失/空/不可读 checkpoint 用例全部在 dispatcher 完成前进入 verifier。修复前失败为顺序断言，直接阻止掩盖原始竞态。
- `_run_streaming()` 在已退出进程的收尾分类前 join dispatcher，然后执行原 finalize/verifier 门禁；显式定义 checkpoint，删除后置 join。仍存活的 SIGNAL_FAILED / SAFE_STOP_TIMEOUT 不增加 join，不调用 kill/terminate/force_stop。
- 修复后的新增用例与 console stream / safe-stop runner：**32 passed**（6.33 秒）。其中新增 13 项覆盖两个 dispatcher 顺序、五种 checkpoint 状态、自然结束、仍存活的超时和信号失败。合成 checkpoint 仅验证现有 filesystem 规则，不是 GROMACS 二进制内容证明。
- 停止、checkpoint、runner、console、crash/orphan/recovery 相邻回归：**262 passed、1 skipped、1 warning**（62.00 秒）。跳过真实 GROMACS 测试；warning 来自合成 XTC fixture 的 MDAnalysis 析构。
- 修复后全量命令：`py -3.14 -m pytest -q --tb=short -p no:cacheprovider --basetemp ../.pytest-v0631-full-post-stop --junitxml ../.pytest-v0631-full-post-stop-results.xml`。

### 修复后最终全量结果

**4191 passed、0 failed、34 skipped、2 xfailed、149 warnings、12 subtests passed**，1636.87 秒（27 分 16 秒），进程退出码 0。本轮 36 项发布/诊断/命令测试和新增 13 项竞态测试，共 49 项，均在本次全量中通过。

JUnit 核对：4239 个 testcase、0 failures、0 errors、36 skipped。XML 的 testcase 包含 12 个 subtest，且 2 个 xfail 编码为 skipped；与 pytest 上述计数一致，不能把 XML 36 skipped 当成额外跳过项。

34 个 skipped 包括 Windows 无 symlink 权限、缺少原生 POSIX/bash 能力、POSIX 权限位不适用，以及本机无 GROMACS 的两项真实运行验证。2 个 xfail 是 Qt 6.11.2 offscreen 不传播 ignored wheel 事件至 QScrollArea 的既有预期限制，非此次修复造成。149 warnings 包括合成 XTC fixture 析构、猜测属性/质量、轨迹 offsets 与 JUnit record_property 警告；不隐藏、不将其当作真实分子轨迹失败。

最终说明同步后，`test_release_versioning.py` / `test_release_v0616.py` / `test_dual_platform_release_v0612.py` 重跑 **54 passed、2 skipped**（17.71 秒）；跳过项是 Windows 不适用的 POSIX 权限位。`packaging/versioning.py check` 与 `git diff --check` PASS（仅 LF/CRLF 提示）。首次文档烟测命令误引用不存在的 `tests/test_docs_updates_layout.py`，pytest 在发现阶段退出、没有运行测试；纠正路径后的结果为上述通过，不把命令错误伪装成应用测试失败或掩去。

首次失败全量与 red 测试历史在上文保留。专项、相邻和全量覆盖重叠，不相加为独立测试数量。全部 JUnit 文件留在仓库外，不纳入发行包。

## 源码自审

按 code-review-expert 检查数据写入、严格类型边界、缓存、错误因果链、命令输入与范围。自审发现并补测两处：final plan 写入后故障也需恢复快照；严格 writer 的 symlink/reparse 安全拒绝不能遮盖原失败。修复保持既有安全拒绝，不删除数值产物或扩大科学状态许可。

本次不增加通用事务/序列化框架，不清理既有 dirty worktree。未验证断电级多文件原子性、并发写入同一输出目录或远程全部科学有效性。

2026-10-03 顺序修复自审（code-review-expert）：检查了 join 的位置、终态分支变量定义、verifier 是否保留、自然退出、存活进程失败/超时返回、线程清理测试和强制结束调用。该收尾修改只增加已退出进程的 dispatcher 同步，并移除旧后置 join；没有新增 force 路径、共享锁、科学有效性规则或 checkpoint 删除。运行时元数据仍不放宽 frozen model / writer。未发现本轮范围内新增阻断问题；本地全量已通过，真实远端仍待测。未验证 backend 本身无限挂起、磁盘断电、同目录并发运行或真实 GROMACS 内容恢复。

缓存升级复测边界：源码确认 complete-cache signature 按科学 definition/backend 构建，不直接包含 `autogmx_version`；单纯升级版本不强制重算，这是原有复用策略。旧完整发布中失败项在命令修复后是否会被 complete-cache 提前返回，本轮没有跨 v0.6.30→v0.6.31 完整缓存升级的实测证据，不能宣称已覆盖。真实 v0.6.30 本次发布失败、缺少最终 summary/cache；新版仍使用独立输出目录确保实际执行新命令，不删除旧缓存或原始产物。后续需用含旧 Rg/总能量失败结果的完整可信缓存做专项复现，再决定是否增加有限重试门禁；不为此全局清缓存或改变科学身份。

## 发行与远程状态

五处版本绑定为 0.6.31，版本一致性检查返回 PASS。首次因竞态暂缓封包；修复后全量通过，已解除该封包门禁。使用现有 builder 生成：

- `dist/AutoGMX-Source-v0.6.31.zip` 及同名 `.zip.sha256`：1059 个源码/文档文件，另有 1 个 source-manifest.json。
- `dist/v0.6.31/AutoGMX-Linux-v0.6.31.tar.gz` 及同名 `.tar.gz.sha256`：1002 个源码/文档文件，另有 1 个 RELEASE_NOTES.md。

重开 ZIP/TAR 核验 PASS：实际归档与当前源码（仅文档使用既有便携化规则）逐字节一致；全部修复、新增测试和更新说明均包含；source manifest 的文件名/长度/SHA256 全量吻合；无重复/路径穿越/链接成员；排除缓存、原始轨迹、运行日志与远程证据，Linux 另排除 Windows 专用文件；版本、tar 模式/所有者/时间戳正确。两包重算 SHA256 与旁边 checksum 文件一致。

最终说明更新后重新构建，并对最终包重复上述核验。包哈希保存在包旁 `.sha256`，不嵌入被归档的本报告，以避免循环引用。没有生成 Windows EXE。

最近一次观察时 UU 连接仍在；本轮没有重新检查连接或上传/启动新版本。按 computer-use 规则，当次上传需要确认；本版源码不能通过 UI 调用 `.bat`/终端启动，需用户手动启动新版 GUI 后再复测。不覆盖旧版失败目录。真实 Linux/HPC 运行也未验证，没有提交或推送 Git。

## 剩余真实问题

| 项目 | v0.6.30 已观察状态 | 本版处理 |
| --- | --- | --- |
| hbond | legacy 退出 0，但后端语义 SUSPECT | 保留警告，不改判 |
| isolated SASA | 缺失/猜测 vdW 半径，SUSPECT | 未改变半径 |
| in-complex SASA | `SASA_SURFACE_GEOMETRY_INVALID` | 未改变组装/门禁 |
| PCA projection | `NON_MONOTONIC_TIME_AXIS` | 待核对 anaeig 二维格式，不断言原轨迹时间错误 |
| FEL/basins | 上游依赖 BLOCKED | 保留依赖保护 |
| PCA basis/DCCM | SUSPECT | 未放宽证据 |
| 动画 | 缺少当前 execution outcome | 待审产物注册，不等同视频缺失 |
| 跨会话恢复 | `.autogmx-control` 只有 runtime.lock | 不足以宣称真实恢复验证完成 |
