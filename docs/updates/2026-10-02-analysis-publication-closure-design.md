# AutoGMX v0.6.31 — Analysis 发布闭合修复设计（已确认）

状态：用户于 2026-10-02 回复“继续”，确认书面设计；首次全量发现安全停止竞态。用户于 2026-10-03 回复“确认，继续遇到问题继续修复”，批准下方最小修复；修复后全量 4191 passed、0 failed，源码 ZIP / Linux TAR.GZ 已生成并核验。真实远程复测待执行。

来源：[v0.6.30 真实远程复测报告](REMOTE_ANALYSIS_V0630_RETEST_20261002.md)。设计制定时源码为 v0.6.30；现已实施 v0.6.31，保留既有未提交变更。本文不授权提交、推送或启动新上传软件。

## 目标与边界

闭合 Path 元数据在 realized definition、plan、report、summary 和 cache 发布边界的表示问题，补齐失败回滚；修复真实 GROMACS 2025.1 complex Rg 和 total energy 的命令缺口。

不改变轨迹采样、帧数、PBC、空间组装、范德华半径、力场、配体状态、SASA 科学门禁、P450/heme 或已生成的数值结果。所有 INVALID/SUSPECT/BLOCKED 状态继续真实保留。PCA/SASA/动画的后续科学状态逐项审计，不在本设计中预先承诺改判或调整参数。

## 方案比较

1. **推荐：显式构建边界规范化 + 严格验证保留。** 运行时 Path 在构建持久化载荷时转换为原有文本路径；共同边界覆盖 standalone/integrated。冻结结果、摘要算法、科学状态和全局 JSON writer 不放宽。实现量适中，可测试表示等价性和完整发布。
2. **仅逐字段 `str()`。** 改动很少，但嵌套路径或新空间产物容易再次遗漏，不能有效覆盖 summary/report/cache 的同类问题。
3. **全局 JSON writer `default=str`。** 可绕开报错，但会让任意对象与错误数值悄悄进入科学摘要；拒绝采用。

## 元数据与科学契约

- 采用一个小型、分析专用的运行时元数据规范化函数；先检查现有 GUI/report helper，避免引入通用序列化框架。
- 只额外承认 PathLike 值的文本文件位置。转换使用已有字符串表示，不重新 resolve、不读文件、不改变大小写或内容哈希。
- Mapping 递归保留字符串键；list/tuple 递归保留顺序。未知对象、bytes 路径、set、非字符串键及非有限数仍由严格验证拒绝，不将其任意字符串化。
- 规范化产生独立载荷，不原地修改正在使用的 runtime Path、冻结结果或来源记录。
- realized definition 在送入 `realized_analysis_definition_digest()` 前已是 JSON 兼容文本载荷；Path 与相同文本必须得到相同摘要。任何内容 SHA、选择成员、实际命令或科学定义的变化仍必须改变摘要。
- `freeze_json()`、`canonical_json()`、frozen registry 和全局 `atomic_write_json()` 仍拒绝 Path 与其他非 JSON 对象。禁止从摘要中删除空间证据以消除错误。

## 具体数据流

1. `analysis/plan.py` 的 realized-definition 构建边界，显式规范化运行时证据；两条协调器共用该入口。
2. `analysis/standalone.py` 与 `analysis/pipeline.py` 构建最终 descriptive summary 时，规范化其中的空间记录、frame sources 等运行时元数据，再送入严格 writer。
3. `analysis/scientific_report.py` 使用相同有限规则处理描述性报告载荷，替换本版只覆盖 frame_sources 的不完整规则；数值统计继续只来自冻结结果。
4. cache 只持有与已发布摘要相同的 JSON 文本载荷；正常命令 checkpoint 复用规则不变。

## 发布原子性与诊断

- standalone 当前在渲染后构建 definition/digest/plan 的部分没有被 rollback 覆盖。将这些易失败计算提前到渲染前，或纳入现有完整发布事务；选择不重排科学执行步骤的最小改法。
- 必须覆盖报告渲染、身份验证、reuse summary、最终 plan/summary 构建与写入、manifest、结果镜像和 cache 的异常路径。
- 异常时恢复先前完整可见发布字节；第一次失败不得残留伪装为本次完成的报告控制文件。不删除数值产物、命令 checkpoint、日志或历史证据。
- 对 report 后 definition/digest 与 plan 写入故障增加注入测试。异常必须保留原类型与因果链，不吞掉失败。
- GUI 工作线程失败时把 Python traceback 保存到本次 logs 的独立诊断文件，并继续用简明消息通知 GUI；诊断写入失败不能遮盖原异常。只记录错误上下文，不记录任意局部变量或秘密。

## GROMACS 命令修复

- modern gyrate 增加 `-n <本次生成的index.ndx>`，保留 `-sel group "Complex"`、现有 Protein/Receptor 选择、轨迹、质量加权及 PBC flag；不改用另一套原子选择或静默切换 legacy。
- provenance 和 required_inputs 必须真实反映 index 文件；测试 runner 模拟不传 index 时自定义组无法匹配，不能只断言退出码 0。
- total energy 的选择名称使用真实菜单中的 `Total-Energy`，不硬编码菜单序号 13。保留逐项 energy 提取、时间窗口和单位；不存在该能量项时仍记录失败，不用 Potential 或两列能量拼接冒充。
- 原 hbond 回退规则和 `HBOND_BACKEND_SEMANTICS_WARNING` 不变；不能因为 legacy 退出 0 就升级为无警告 SUCCESS。

modern gyrate 的 `-n` 额外索引组及默认质量加权均见 [GROMACS 2025.1 文档](https://manual.gromacs.org/2025.1/onlinehelp/gmx-gyrate.html)。总能量名称修正直接依据本次菜单证据，不依赖假定不同 EDR 的固定序号。

## 验证要求

- **表示单测：** 嵌套 WindowsPath/Path、tuple、字符串路径等价；不改输入对象；任意 object、bytes、set、NaN/Infinity 与非字符串键仍拒绝。
- **共同 builder：** 包含实际 spatial-analysis Path 字段的 realized definition 可严格持久化并摘要；与等价字符串载荷摘要一致；证据变更使摘要变化。
- **standalone/integrated 协调器：** 复用现有 trust fixture，但注入空间轨迹成功分支返回的真实 Path；调用实际 coordinator、real report、strict writer、manifest publisher 和 verifier，不把这些修复目标替换为 fake-success。
- **发布回滚：** 首次运行与已有发布各覆盖 definition/digest、plan、summary、manifest、mirror、cache 故障；旧发布字节一致，新可见控制文件不存在，数值 checkpoint 保留，重试可按既有内容验证规则复用。
- **命令回归：** modern custom Complex index、旧 gyrate 路径、总能量选择、独立能量项以及 hbond fallback 语义警告全部验证。
- **远端闭环：** 本地修复验证后再递增至 v0.6.31、生成源码和 Linux 包、核对包内版本与哈希。保留 v0.6.30 失败目录，使用独立 v0.6.31 输出；不通过改少分析项或改时间窗口规避错误。
- **完成判定：** GUI 工作线程正常完成、最终摘要存在、可信 manifest/mirror 可验证、报告 trace/digest 一致。另列每项科学状态；“发布通过”不写成“全部科学结果有效”。
- 上传及运行新软件按远程操作确认规则执行；未经确认不自行启动新传输的软件。Git 提交/推送另遵守用户当次授权。

## 后续审计清单

### 2026-10-03 已批准补充：流式安全停止竞态

已退出子进程的停止分派线程必须先完成同步，再读取其最终 outcome、验证 checkpoint 和选择终态。所有分支显式定义 checkpoint；禁止只设默认 None 后跳过缺失/空/不可读检查点的拒绝。无检查点的普通命令仍可安全停止；有检查点的命令必须通过原 post-exit verifier。正在运行的进程若信号失败或安全等待超时，仍有界返回原状态，不增加强制终止。

确定性回归用事件阻塞 dispatcher，并在主线程 join 时释放，强制覆盖子进程/pipe 先退出的时序。测试包括无检查点、可读非空、缺失、空和不可读检查点；另覆盖 dispatcher 已完成、自然结束、仍存活的 SIGNAL_FAILED/SAFE_STOP_TIMEOUT，以及 kill/terminate/force_stop 未调用。继续使用既有检查点有效性规则，不声称合成 checkpoint 经过真实 GROMACS 验证。

方案比较：仅初始化变量可能绕过门禁，不采用；增加共享锁或通用线程协调框架超出所需；采用已退出进程先 join 的最小排序修复。未退出进程不增加 join 阻塞。此批准不扩展到改变科学参数、Git 提交/推送或远端新软件启动。

本设计实施后仍须基于真实产物审查 SASA 组装几何/半径、PCA 二维投影格式与时间轴、DCCM/PCA 警告、动画产物注册以及冻结请求恢复证据。保持不确定结论，不能把失败状态整体清除以获得漂亮的汇总表。

自审：没有未定义的成功条件、宽松 JSON fallback 或科学参数变更；表示修复与科学有效性分开；新软件启动与 Git 权限不由设计批准代替。对应[实施计划](2026-10-02-analysis-publication-closure-plan.md)已制定并执行。
