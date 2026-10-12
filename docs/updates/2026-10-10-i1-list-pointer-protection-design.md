# AutoGMX v0.6.34 — I1 列表指针目标保护单独修复设计

日期：2026-10-10（Asia/Singapore）。状态：用户已回复“确定”确认成文设计；实施与独立审查尚未完成。

用户已要求“进入单独修复”。本任务承接已批准的 Analysis 无损元数据契约，独立处理前一轮唯一 Important 残留，不重做 I2–I6 或科学分析。本版仍为未验收、未发行的 v0.6.34 候选。

## 已确认问题与边界

前一轮独立复审的唯一诊断 `D:\autogmx\tests\whole-fix-rereview-pointer-20261010-01` 为 1 failed / 0.83 s / exit 1，无 warnings/skips。当前解析器接受 `#/items/01/metric_definitions`：解析时 `int('01') == 1`，而 compactor 保护路径保存原 token `01`，遍历候选保存 `1`。因此已引用的第二个重复目标仍可被替换，原 consumer 随后 digest mismatch。原输入不变，压缩前展开通过，压缩后展开失败。

没有证据表明原 UU 冻结输入或 canonical producer 使用这种拼写；这不取消当前接受输入必须无损的要求。旧诊断、已验收的 I2–I6、556-pass 覆盖、43-check 派生报告和全部历史失败证据保留，不改写为新修复通过。

## 方案与推荐

1. **推荐：以实际遍历路径保护目标。** 共用现有指针解析逻辑，解析目标时同时得到路径；只有遇到 list/tuple 才把已接受的索引 token 变为实际 `str(index)`，Mapping 的 key 保持原样。兼容性和科学摘要不变，修复 compactor 内部保护身份。
2. 严格拒绝所有非 canonical 数组索引：逻辑可收紧，但会改变已经接受的输入与读取合同，需要额外兼容决策，不选。
3. 在 compactor 另写一套指针归一化器：可能较短，但与 resolver 再次分歧，不选。

## 推荐设计

变更限于 `analysis/metadata_references.py` 的私有指针遍历与 compactor 目标保护路径；保持 `_pointer_target(root, pointer)` 的目标值语义以及所有公开函数签名、reference schema 和序列化格式。

一次类型感知的遍历同时识别目标与实际路径。JSON Pointer 的 `~1`/`~0` 解码仍使用当前规则；Mapping 的 `"01"` 与 `"1"` 是不同 key，不能全局字符串替换；list/tuple 的已接受数字 token 则按当前解析器实际索引记录路径。global 从全局根遍历；local 从现有 namespace 根遍历，再附上该 namespace 的实际全局位置。目标、祖先和后代仍按原 overlap 规则保护，不改变 canonical owner 选择或禁用安全去重。

不改变解析器接受范围或错误合同；不放宽 source/schema/scope/digest/cycle、缺失或越界目标的严格检查。原指针与 source 字符串、reference SHA256 保持不变，只改内部保护路径。不得修改 payload 或冻结结果。

## 实施与验证范围

- 在维护测试 `tests/test_analysis_final_closure_v0634.py` 或现有 metadata-reference 测试中加入失败回归；复用 D: 旧诊断作为独立失败证据，不覆写。
- 用 `/1`、`/01`、`/001` 检查 list/tuple；覆盖 global/local namespace、被引用目标及 ancestor/descendant、嵌套序列、转义 Mapping key，以及数字样式 Mapping key 不能错误合并。若包含非 ASCII 索引，只覆盖当前 `isdigit()` 且 `int()` 成功的已接受拼写，不新增解析语法。
- 每例检查输入不变、已有 consumer 指针/source/digest 不变、压缩前后严格展开值与 canonical bytes 相同；同时证明不相关安全重复仍会去重。
- 先跑维护回归 RED，再最小生产修复；仅用 `D:\autogmx\scripts\Run-AutoGMXTests.ps1`，唯一 run 名称。
- GREEN 覆盖新回归、metadata references、large metadata、streaming JSON、plan/reader、公用报告和 publication/trust 边界。保留原全量失败时序，不重复全量来确认历史证据，不相加不同批次数量。
- 使用新 actual-file SHA256 基线和独立任务审查，审查接受索引兼容性、类型感知路径与无损边界。审查通过后更新当前 README、updates 索引和 v0.6.34 记录，保持版本不递增；本轮仍不等同新 UU/Linux/HPC/GROMACS 运行。

## 约束与非目标

所有新基线、scratch、脚本、缓存、TEMP/TMP、日志、JUnit 和生成证据都在 `D:\autogmx`；维护源码、测试源文件及跟踪文档保留在当前 checkout。独立任务使用新账本目录，不覆写前一轮账本或审查文件。

不弱化 digest 校验、不改科学阈值、TPR、SASA 几何、统计、status、run/execution 或冻结 digest；不扩大到 M1 测试噪声清理，不擅自处理未证明的 parser 语法缺陷；不打包、推送、启动 UU BAT 或 MD。保护现有 dirty checkout，不 reset/clean 或全量 stage。设计和基线保留，但本次准备阶段不提交 Git，以免混入前序尚未集成的维护修改。

## 设计自审

范围只有 I1 接受输入的保护身份一致性；推荐方案不改变公开接受语法。Mapping/序列、global/local、ancestor/descendant 和转义边界都有明确门禁；无占位要求，没有与已批准科学限制或 D: 输出策略冲突。实施计划承接本设计，沿用已选择的子代理实施与独立审查。
