# AutoGMX v0.6.30 — UU 真实复测失败证据

日期：2026-10-02；时区：UTC+08:00。

## 结论

本次真实复测失败。19:46:33，GUI 工作线程结束，最终日志记录：

```text
md 失败：Unsupported JSON value: WindowsPath
分析工作线程已结束。
```

进度停留在 97%，报告按钮未启用。没有把本地测试、GROMACS 单项退出码或部分报告文件的存在替代为完整远程成功。

## 运行身份与参数

- GUI 标题确认 v0.6.30。
- 远端源码目录：`F:\gromacsWin\autogmx\1\新建文件夹\AutoGMX-Source-v0.6.30\AutoGMX-Source-v0.6.30`。
- 输入目录：`F:\gromacsWin\autogmx\1\20260902\wt\09_md`，使用原始 `md.tpr`、`md.xtc`、`md.gro`、`md.edr`。
- 独立输出目录：`F:\gromacsWin\autogmx\1\20261002\v0630-retest\01_md-8dafae33`。
- GROMACS：2025.1，`F:\gromacsWin\gmx2025.1_GPU\bin\gmx.exe`。
- 默认完整分析、完整时间窗口；12 CPU 线程；重型上限 5000 帧；动画 180 帧、20 fps。
- 源轨迹 10001 帧，0–100000 ps；重型轨迹实际 3334 帧、skip 3。mdmat 仍使用 Geometry 完整轨迹。
- L01 对应 NDP；L02 也参与分析。未更改配体化学状态、力场、拓扑或原始输入。

## 过程与产物

1. 预处理完成，越过旧版输入准入失败点。
2. SASA 帧验证推进到 10001 帧；命令流程继续，但科学门禁并非全部通过。
3. 距离矩阵阶段长时间保持 59.3%。观察到 `gmx.exe` 约 12.6% 整机 CPU 活动，且最后 mdmat 退出码为 0，不能据此认定死锁。
4. 完成绘图；19:46:13 进入报告阶段；19:46:33 失败。
5. 随后通过 UU 文件传输检查并下载了报告与附表。远端确有 MD、HTML、PDF、trace 和 report_manifest，先前“可能全部回滚”的判断不成立。
6. 输出根目录清单未见 `analysis_summary.json`、`manifest` 或 `results`；不能消费这些部分报告作为可信完成发布。

下载的 report_manifest 和 trace 一致记录：

```text
run_id: 82e29945c3f1777cbdcbc20e2ea2199f435e68a52769786e6e3a6d5e394e19ad
execution_id: ce4c2c53-cb7a-4a91-844b-fe52313a40cd
result_set_digest: e2884fa083c51beb0c052797f42ef5fbc383569c8b2dece7fe22f2bd55727e27
rendered_results: 45
```

身份一致只是报告内部一致性，不补足缺失的最终可信发布。

`.autogmx-control` 下载副本只有 1 字节的 `runtime.lock`，不足以证明本次具有可恢复的冻结请求。

## 已证实的命令缺口

| 项目 | 实际证据 | 结论 |
| --- | --- | --- |
| receptor Rg | modern gyrate、Protein、退出码 0 | 命令成功 |
| complex Rg | `-sel group "Complex"`，无 `-n index.ndx`，退出码 1，组无法匹配 | 自定义组索引未传入 |
| total energy | stdin 为 `Total Energy\n0\n`；菜单为 `Total-Energy`；退出码 1 | 名称不匹配，未提取总能量 |
| L01/L02 hbond | modern 返回无供体/受体；两次 legacy 均退出 0 | 回退成功，但保留后端语义警告，不推断配体无氢键能力 |
| DSSP | 真实 modern dssp 退出 0 | `help do_dssp` 的探测失败不等于 DSSP 分析失败 |
| mdmat | 退出码 0 | 长耗时计算已完成 |

GROMACS 2025.1 的现代 gyrate 明确支持额外索引组 `-n`，修复可维持当前选择框架、质量加权和 PBC 参数。[官方命令文档](https://manual.gromacs.org/2025.1/onlinehelp/gmx-gyrate.html)

## 路径异常：证据与推断分开

远端 failure log 没有 Python traceback。以下是当前源码与本地复现，不是远端已捕获的堆栈：

- `prepare_v10_spatial_analysis_trajectories()` 的 `sasa_analysis_trajectory` 和 `receptor_relative_ligand_trajectory` 是 Path 对象。
- standalone 和 integrated 将整个 `spatial_analysis` 原样放入 realized definition。
- `build_realized_analysis_definition()` 保留这些对象，`realized_analysis_definition_digest()` 最终调用严格的 `freeze_json()`。
- Windows Python 3.14 上直接调用实际 builder，再计算包含该路径的 definition digest，复现 `TypeError: Unsupported JSON value: WindowsPath`。
- 同一字段显式转换为字符串后，严格摘要计算成功；没有修改源码或放宽验证器。
- standalone 的该摘要计算和随后 plan 写入位于已有回滚 try 块之外，解释了报告留存与摘要缺失这一观察组合，但仍需协调器回归和修复后远程复测验证。

先前怀疑的原始 `frame_sources` 是另一个需要覆盖的发布字段，但真实 builder 已把轨迹路径转换为文本，不能把它直接认定为本次根因。v0.6.30 的 renderer 单测只测试报告入口，没有覆盖空间轨迹 Path 进入协调器的路径。

## 尚未闭合的科学/结果状态

附表记录以下状态。它们不是因为 JSON 发布失败就可以忽略，也不能统一改成 SUCCESS：

- 氢键数量、距离和角度为 SUSPECT：legacy 成功，但 modern/legacy 语义存在分歧警告。
- isolated SASA 为 SUSPECT：GROMACS 报告缺失或猜测范德华半径。
- receptor/complex/in-complex ligand SASA 为 INVALID：`SASA_SURFACE_GEOMETRY_INVALID`。
- PCA projection 为 INVALID：`NON_MONOTONIC_TIME_AXIS`；FEL/basins 因依赖关系阻断。需检查真实 anaeig 输出与时间列解析，不能先认定源轨迹时间异常。
- PCA basis/eigenvalues、DCCM 带 SUSPECT 状态，需逐项检查警告与有效证据。
- trajectory animation 为 FAILED：`No current execution outcome was recorded`；这只说明冻结结果没有该次产物证据，尚未证明视频实际不存在。
- complex Rg 与 total energy 为 FAILED，见上表。

本次只完成证据归档与设计草案，没有新代码修复、版本递增、发布包生成、提交或推送，也未开始 `best.pdb` 的 MD 模拟。

## 本地证据与完整性

证据保存在工作区仓库外的 `.autogmx-v0630-remote-evidence-20261002/final`。原始大日志不纳入源码包或 Git。

| 文件 | SHA256 |
| --- | --- |
| logs/analysis_live.log | `537fe346e555b8a0ac0613cbe645017f0809174013e6f1e2ab8c08a0702467e6` |
| logs/analysis_failure.log | `de3ca9d4800473c6c822a7fbf9ddd21487f52097c5f1b754b7464aa22267a6a0` |
| report/report_manifest.json | `611b42b66e328b442a70b6467a552552ff431c795702e88916cf41d98b010ffa` |
| report/MD_analysis_report_trace.json | `86a5d88eee23081742ceefc9cf8bfbcfd2ea13559e6e0b575a8e304acb6b1bd6` |

同时下载了 commands.log、safe_stop.jsonl、GROMACS capabilities、MD/HTML/PDF 和 6 个 tables 文件。远端原始输入和失败输出目录均保留。

此前本地 4141 passed、34 skipped、2 xfailed 和单独重跑的 Windows 清理抖动记录仍是源码回归证据，不升级为此次真实远程通过证据。
