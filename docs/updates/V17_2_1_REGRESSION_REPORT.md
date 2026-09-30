# AutoGMX v0.6.28 — V17.2.1 Regression Report

日期：2026-09-30（Asia/Singapore）。审计基线：
`4c1a97000bef8f03699b0494a8339a8fae5d4704`（v0.6.27）。

本报告的 SOURCE/UNIT gates 只表示源码和合成夹具验证。真正的 Windows +
GROMACS 2025.1 用户数据、F: 目录、跨卷 IO 与 5+ GiB workload 不由这些 gates
替代。历史审计见 [预修复报告](DATASET_BINDING_PROVENANCE_V17_2_1_PRE_REPAIR_AUDIT.md)，
语义结论见 [绑定报告](DATASET_BINDING_V17_2_1_REPORT.md) 和
[来源报告](EXTERNAL_INPUT_PROVENANCE_V17_2_1_REPORT.md)。

## 验证环境与证据位置

- Python 3.14.5：`C:/Users/name is zyj/AppData/Local/Python/pythoncore-3.14-64/python.exe`。
- Windows，本地 offscreen PySide6：`QT_QPA_PLATFORM=offscreen`。
- TEMP/TMP、pytest cache、独立 basetemp、log 与 JUnit 均位于源码仓库外的
  `C:/Users/name is zyj/Desktop/school/postgraduate/Royal Jelly acid/codex/.validation-v17-2-1`。
- 没有访问或覆盖用户原始模拟数据，没有创建官方源码/Linux/Windows 包。

## 最终源码冻结验证

最终 focused gate 为 `focused-gate.xml` / `focused-gate.log`：
**200 passed，3 skipped，41 warnings，0 failed**；exit 0；393.26 秒。
包括四个 V17.2.1 新测试文件、V14 sampling/cache、cross-tree comparison、
integrated trust、只读 checkpoint resume、GUI resume、release versioning、
checkpoint inputs 与 runner checkpoint。

随后在冻结源码/测试上运行全量 `python -m pytest -q`，JUnit 为
`full-gate.xml`：**4115 passed，34 skipped，2 xfailed，133 warnings，12 subtests，
0 failed，0 errors，4163 tests，1630.282 秒（27:10.282），exit 0**。
跳过和 xfail 的原因见下表和原始日志；它们没有被改写成 PASS。

冻结前和全量完成后 tracked/non-ignored task Python 文件均为 **607**，内容清单
摘要相同：`98efc9c108bb7e788899a5b6be57f311f7b7a50d4ebbd538991cab7ca462d175`。
因此 full pytest 期间没有 Python 源/测试漂移。

复现命令（在源码根目录，以明确解释器执行）：

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$validation = 'C:/Users/name is zyj/Desktop/school/postgraduate/Royal Jelly acid/codex/.validation-v17-2-1'
$env:TEMP = "$validation/temp"
$env:TMP = "$validation/temp"
& 'C:/Users/name is zyj/AppData/Local/Python/pythoncore-3.14-64/python.exe' -m pytest -q --basetemp "$validation/scratch/full-gate" -o "cache_dir=$validation/pytest-cache" --junitxml "$validation/full-gate.xml"
```

## 按要求分类的证据

| 项目 | 状态 | 证据与限制 |
| --- | --- | --- |
| external sibling / nested sibling provenance | PASS | schema-3 五 source roles + root-scoped analysis trajectory，source policy 不要求位于 output root。 |
| 五阶段 WT binding evidence | PASS / NOT_REPRODUCED | 真 panel ID/discovery/job/plan/first source command 均为 WT；不是原用户会话重放。 |
| row-index reorder repair | NOT_APPLICABLE | GUI 本来使用 dataset ID，不新增假定的 row bug 修复。 |
| explicit-file / selected scope / ambiguity | PASS | 只在所选作用域解析一次；歧义/缺失拒绝，不向上重猜。 |
| preflight failure timing | PASS | stat/readability/role/root 检查不 hash；missing/mismatch 在 fake GROMACS 首次调用前失败。 |
| source mutation / trusted-return guard | PASS | standalone/integrated 五 roles、GRO cache、最终 progress/publication 回滚与无可靠 ChangeTime fallback。 |
| generated traversal / containment | PASS | `../` escape、同根未准入/变化 generated 被拒；strict artifact helpers 未改。 |
| generated symlink / reparse IO | USER_VALIDATION_REQUIRED | 本机无 symlink 创建权限，focused 中一项跳过；模拟 alias policy 不代替 IO。 |
| valid source → preprocessing → heavy/spatial lineage | PASS | 合法派生路径准入；不要求 downstream -f 等于 original XTC。 |
| cross-dataset generated trajectory | PASS | foreign heavy 在 numerical consumer 前报 TRAJECTORY_LINEAGE_MISMATCH。 |
| provenance schema 1/2/3 | PASS | readers/backward serialization + v3 JSON schema；new roles 仅 v3 可 populated。 |
| scientific run/checkpoint identity | PASS | same-byte relocation不改科学投影；同 basename不同内容、65 MiB内部 edit、settings/command/backend 变化不误复用。 |
| legacy checkpoint trust/read-only | PASS | exact legacy-only/location-exact；sampled-only不升级，inspect 不改 marker。 |
| command mutation / original-source lineage | PASS | generated-only command 仍保留 frozen sources；命令内变更不留下新 reusable marker。 |
| completed numerical retry after publication failure | PASS | retry 0 extra external launches，checkpoint hits等于初次成功命令数；trusted loader SUCCESS。 |
| standalone / batch publication + comparison outputs | PASS（synthetic） | verified Reference/Comparator，再执行真实 comparison engine；nonempty summary CSV、top_changed.csv、plot_manifest、HTML report；不是仅 schedule called。 |
| stable SHA reuse + live worker handoff | PASS（scaled counters） | 1 read/7 hits、跨 thread 1 read/2 hits、实际 freeze-to-prepared-worker 2 source reads/1 hit；persisted forged digest 被拒。 |
| actual 5+ GiB hashing/performance | USER_VALIDATION_REQUIRED | 65 MiB与小夹具计数不是5 GiB墙钟/IO实测，未给虚构性能数字。 |
| unchanged science / sampling | PASS（source/regression） | 数学/PBC/SASA/P450/plot系统未重写；10001→stride3→3334保留；scientific generation不递增。 |
| real Windows + GROMACS standalone/batch/comparison | USER_VALIDATION_REQUIRED | 没有真实 gmx numerical command，不能写 fully fixed in real runtime。 |
| true Windows D:/E: volume IO | USER_VALIDATION_REQUIRED | Windows path-policy test通过，但stat/hash为模拟；非真实多卷。 |
| Linux runtime/HPC execution | USER_VALIDATION_REQUIRED | 本轮没有 Linux workload/归档验证，之前发行记录不能替代本轮。 |

## 红/绿回归与自审

预修复审计故障注入证明 source mutation 可发布、foreign heavy 可消费、65 MiB
未抽样 byte edit 不改 command key。本轮正式回归将它们转为拒绝断言。
自审使用 Python/Qt/performance review，先以 red test 证明再补齐：

- source GRO 改变却被 integrated complete cache 收养；
- relocated source + 65 MiB exact generated output 的只读 inspect 被 bounded 输出预检错拒；
- 不可靠 ChangeTime 下 publication 没有对比初始 source content；
- generated-only command 失去 original frozen source lineage；
- command 内 source mutation 留下 reusable marker。

中间 red JUnit (`review-red.xml`、`stamp-red.xml`、`lineage-red.xml`、
`command-race-red.xml`) 是预期证明，不是最终 gates。
`focused-final.xml` 曾因文档测试硬编码上一版本失败，后改为读取真实
`version.__version__`，最终 `focused-gate.xml` 通过。早先非冻结代码的成功记录
也不替代最终全量测试。

## 警告、跳过与运行限制

focused 的 41 warnings 是 sentinel/synthetic XTC 引发的 MDAnalysis ReaderBase
deallocator `_xdr` warning，保留原日志。两项 POSIX permission-bit tests 在 Windows
不适用；一项实际 symlink test 无权限。全量 warning/skip/xfail 将按最终日志补充，
不把它们省略成“全部场景验证成功”。

## Compile、版本、文档与源码门禁

- `python -m compileall -q .`：exit 0。全树只报告两个历史缓存目录不能枚举：
  `.pytest-full-v0611-20260908-r2` 和 `.pytest_cache`；没有 Python 编译错误。
- 为排除旧 scratch 影响，将上述 607 个 Python 文件复制到外部验证镜像
  `.../.validation-v17-2-1/compile-source-mirror-final`，对镜像执行同一
  `python -m compileall -q .`：exit 0、无输出（源码编译 PASS）。
- `packaging/versioning.py check`：PASS，版本 `0.6.28`。
- `git diff --check`：PASS；更新说明及计划中的 84 个相对链接：0 缺失。
- `normalize_relative_path`、`ArtifactManifestWriter` strict helpers 的 diff
  审查保持不变；没有 drive-root workaround、source XTC copy 或 symlink disguise。

因此源码门禁可以关闭为：

```text
V17_2_1_SOURCE_GATE = PASS
V17_2_1_UNIT_REGRESSION_GATE = PASS (4115 passed, 0 failed)
V17_2_1_COMPILE_GATE = PASS
V17_2_1_WINDOWS_RUNTIME_GATE = USER_VALIDATION_REQUIRED
```

本轮只做本地实现/验证/审计；三份用户已有 design drafts 不加入 scoped commit，
不自动推送 GitHub，不生成发布包。
