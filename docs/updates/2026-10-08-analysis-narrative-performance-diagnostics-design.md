# AutoGMX Analysis：可信文字、无损元数据与失败诊断闭合设计

日期：2026-10-08（Asia/Singapore）。目标版本：v0.6.34。

状态：用户已选择“文字、性能、诊断一起修复”（方案 1），并于 2026-10-08 回复“继续”确认本成文设计。此文档不是实现完成、源码验证通过或真实远端复测通过的声明。当前应用版本仍为 v0.6.33。

## 1. 目标与范围

修复现有 Analysis 管线的三个相连边界：冻结结果到可读报告的投影、plan/summary 的重复科学元数据存储、验证失败到冻结结果的诊断传递。继续使用现有结果模型、metadata references 和 publication transaction，不重建分析架构。

实施顺序固定为：

1. 恢复与证据一致的中文解读及对象、单位、统计语义；覆盖 GUI 当前报告入口和 MD/HTML/PDF 导出。
2. 无损减少重复元数据以及整对象复制、编码、哈希造成的开销；验证科学内容、引用完整性和发布原子性。
3. 保留 SASA 失败细节，纠正氢键预检未知状态的处理，说明 PCA/FEL 的真实限制；仅修复有证据支持的程序缺陷。

每阶段具有独立回归门禁；前一阶段通过后再进入下一阶段。恢复文字无需重跑 MD 或 GROMACS 数值分析。

## 2. 已核对的真实基线

UU 远端 v0.6.33 运行：`F:\gromacsWin\autogmx\1\20261008\v0633-retest-0834\01_md-8dafae33`。

本地不可变证据：`D:\autogmx\evidence\uu-v0633-20261008-0834\final`。

- 08:34:26 开始、09:32:43 完成，共 58 分 17 秒；97% 报告阶段约 13 分 17 秒。时间是现有运行观察，不把全部耗时归因于 JSON。
- 发布状态 `analysis_complete`，事务 `committed`；57/57 manifest-listed artifacts 的大小及 SHA256 核验通过。
- 45 个结果：27 SUCCESS、12 SUSPECT、4 INVALID、2 BLOCKED、0 FAILED；完整性通过不代表所有科学结果通过。
- `analysis_plan.json` 为 1,031,027,876 bytes，`analysis_summary.json` 为 1,315,736,190 bytes。大型空间证据重复嵌入；目前 compactor 默认只处理 `ligand_image_definition`。
- `rmsd::receptor_backbone` 冻结统计 mean 为 0.27857684323114273 nm，冻结解读有完整中文、对象 Backbone、真实 `time_series` 语义；最终 MD 却显示“旧版元数据未记录”“没有可核验的一维统计量”。
- 同一冻结 RMSD 记录有 strong-drift 诊断，但旧 `meaning` 模板仍提及相对平台。因此不能直接原样回填全部旧文字。
- GUI `_open_analysis_report` 打开 `summary.report.html`，不是另一个独立文字生成器。当前证据能确认报告入口共同退化；如后续 GUI 复测发现额外展示缺陷，单独记录，不将恢复 HTML 等同所有界面已验证。
- SASA 最终几何验证失败的具体 `details` 在 outcome/adapter 路径中丢失。现有证据不足以定位到确切几何失败分支，不能猜测或放宽阈值。
- modern hbond 对两配体均报告 0 donor/acceptor，legacy fallback 产生结果但为 SUSPECT。TPR 元素字段错误是候选解释，尚未由原 TPR 确认。
- PCA PC1 cosine content 约 0.894，LOW 置信及 FEL BLOCKED 有真实诊断支持，不作为需要“变绿”的错误。

原始轨迹/TPR 与远端 processed 大文件未独立下载并哈希；plan/summary 尚未完整语义审计。这些限制必须继续列出。

## 3. 阶段 A：冻结证据驱动的可读报告

### 数据来源和组件边界

`analysis/scientific_report.py::_snapshot_report_rows` 继续是统一报告投影入口。提取可复用的纯格式化逻辑，输入仅为冻结的 canonical statistics、按来源解析后的结构化 details、status/warnings/failure/sampling，以及已有可信图像关联。

- 使用 `resolve_result_details` 校验并解析 `figure_analysis` / `figure_analyses_by_source` 的引用，拒绝坏 pointer、source、scope、digest 和循环引用。
- 正常科学解读的统计数值只来自 `result.statistics`；多来源结果使用与该图 source 对应的 `statistics.by_source`，不能给每张图套用首个来源的均值。没有 canonical 一维统计的矩阵/动画等结果不编造标量均值。
- 从已冻结 metadata 恢复对象、选择身份、方法、参考、单位、问题、真实横轴与 statistical basis。缺失字段明确写“未记录”，不从文件名臆造化学身份。
- 使用冻结结构化统计和诊断重新生成“结果分析、科学意义、需结合的结果、注意事项”。旧 narrative、caller record prose、旧 sidecar 中的数值或结论不能直接成为报告真值。
- 冻结 details 内的附加结构化值（例如分段均值、stability、derived summary）须有准确来源关联，并核对其中重复记录的统计与 canonical statistics 一致；只作明确标注的描述性诊断，不取代 canonical 主统计。缺绑定或有冲突时不显示相应诊断并写明不可核验。无一维统计时仍可显示已冻结、已绑定的非标量诊断，但不伪装为一维统计或结论。不以数字字符串替换来修补旧 prose。
- 图文件关联只负责展示，不负责提供统计；不新增扫描原始 XVG、重算统计或搜索目录寻找“看起来正确”的结果。

### 语义与状态

- SUCCESS/WARNING：提供具体中文观察及局限；只有已冻结证据支持的判断才能写入。strong drift 或未知平台状态不能写成“检测到相对平台”。
- SUSPECT：显示带标签的诊断值、明确警告和不可信原因，禁止正常科学结论；不能因为文字恢复而升格。
- INVALID/BLOCKED/FAILED/NOT_APPLICABLE/LEGACY_UNVERIFIED：显示状态、具体原因、上游依赖/限制及可行核查方向；无可用结果时不生成均值、结合或稳定性结论。
- 时间序列、单帧 SNAPSHOT、非时间点统计、残基位置、直方图、模态、构象投影和矩阵分别处理。非时间结果不出现时间区间、ACF、ESS、时间 CI 或平台断言；n=1 不出现 SD/漂移/收敛。
- 一个 result 的多张图均按来源关联展示；report trace 仍按结果唯一标识核对，不能因多图而重复计数或改变冻结状态。

### 格式与 GUI

MD/HTML/CSV/PDF 消费同一已校验投影。PDF 不再用 `evidence_text` JSON 替代正常中文解读；包含与 MD/HTML 一致的解释和限制，并按页排版，不截断长警告。核验中文字体可用性；缺少字体时明确提示，不静默输出空白/方框并声称成功。

保留 GUI 当前“打开图文报告”的路径和批量/组合报告安全边界；不新增独立 viewer 或外部语言模型。单独测试 GUI 完成后的 report 路径绑定；真实 GUI 打开与可读性仍需远端验证。

纯重渲染不改变冻结 result_set_digest、结果数值、status 或原 run/execution 身份。新报告只能按现有事务和 trace 核对规则发布；不能就地改写本地或远端原始验收证据。

## 4. 阶段 B：无损存储与有界编码

### 科学元数据去重

扩展 `analysis/metadata_references.py` 的现有机制，限定在显式科学证据键：现有 `ligand_image_definition`，以及在 plan/summary 构造路径中确认的 `trajectory_roles`、`spatial_analysis`、`sasa_spatial_definition` 和 `metric_definitions`。仅 exact equal 且 canonical UTF-8 编码大小至少为 8192 bytes 的 mappings 可去重；普通数值数组和不相关用户字段不单独压缩或删减。

- 保留 canonical owner 和所有帧级证据；其他位置使用现有带 SHA256 的 JSON pointer。优化的是重复存储，不是抽掉验证帧或减少采样。
- canonical owner 的子树不能在其摘要计算后被另一轮替换；父子候选重叠时排除会导致 owner 改写或引用目标丢失的替换，避免嵌套 hash 失效。
- 保持 global/local namespace 语义和本地 canonical evidence；不得把局部引用重绑定到其他结果或全局根。
- 老版未压缩 payload 仍可读取；新 payload 经严格解析后与未压缩值深度相等，解析后科学定义摘要一致。
- 读取边界明确解析需要的定义；不能将未解析 `$ref` 当作完整 geometry/trajectory definition，也不能为了展示文字全量展开所有 GB 级重复证据。

### 序列化与哈希

审查 `canonical_json` / `digest_json` / `atomic_write_json` / `write_analysis_plan` 和 standalone/pipeline 的 normalization 边界。在保留严格类型、finite 检查和 JSON canonical 字节语义的前提下，增加分块编码/摘要写入能力，消除可避免的整对象 freeze/thaw 和整字符串/bytes 复制。

- 所有 canonical 兼容输入的新旧 UTF-8 字节与 digest 必须逐字节相同；非字符串键、NaN/Inf、不可序列化对象仍拒绝，Path 的接受仅限已有 runtime normalization 边界。
- 临时文件位于目标同目录，flush/fsync 后 atomic replace；中途错误保留旧文件，清理临时文件。恢复/回滚和 Windows replace retry 保留。
- 分块输出不是更快的保证；用重复大型 payload、唯一大型 payload、小 payload 分别测量中位耗时、峰值内存与写入大小。若仅降低内存但时间回退，继续优化或保留原小对象路径，报告真实结果。
- 规模测试验证多层同名键、转义 pointer、local namespace、坏 digest、循环引用、owner 保护、深度相等和摘要一致。性能门禁以实测趋势和结构断言为主，不在 CI 中使用脆弱的绝对秒数阈值。

## 5. 阶段 C：失败诊断完整传递

### SASA

`analysis/standard.py` 保留几何验证的完整 `to_dict()`，包括 code、message、details；membership 失败与 geometry 失败不能互相覆盖证据。`record_outcome` 到 `legacy_result_adapter` 再到冻结 `AnalysisResult.details` 的诊断链保留当前 run 的结构化验证。

failure.code 保持机器可检索；failure.message 优先实际 validation message，不以短代码覆盖详细原因。报告给出具体帧/组件/检查项（仅在记录确实存在时）和证据链接；不以旧 prepare 阶段 VALID 代替最终坐标校验。

不修改 SASA probe、半径、PBC 几何阈值或 scientific validator 以使旧数据通过。只有取得可复现输入、确认实现错误后，才提出单独科学修复及对应回归。

### 氢键

当前 `_hbond_element_status` 的解析失败/缺组/未知元素必须显式表示未知；调用处不能将缺字典键（None）当成 `no-candidates`。仅有明确、匹配当前 NDX 成员的元素预检证据及相应后端规则，才能判定候选元素确实不存在；元素候选不等于实际 donor/acceptor，后者还依赖拓扑连接和后端定义。

保留 initial backend、失败原因、fallback backend、effective geometry、GROMACS 版本与元素检查状态。modern 零供受体和 legacy 有结果的分歧写入诊断；legacy fallback 仍受原科学语义警告约束。不自动修改 TPR，不从原子名猜元素，不把读取不到元素解释为没有氢键。

### PCA/FEL

报告说明实际 cosine content、采样置信和依赖阻断原因，仅使用冻结的结构化诊断。保留 LOW/SUSPECT/BLOCKED；不放宽 cosine、ESS 或其他门槛。不能从“某字段直接为 null”推断诊断缺失，必须使用实际 schema 的 sampling 字段。

## 6. 验证与验收

1. 先增加会失败的回归：中文和对象恢复、多来源图关联、旧 prose 与 stats 冲突、strong-drift 不作平台断言、所有非成功状态解释抑制、非时间/n=1、坏 metadata refs、PDF 内容及字体/分页边界。
2. 运行既有 final-report trust、non-temporal statistics、metadata references、publication consistency/transaction/recovery 与 standalone/pipeline 门禁，确保不会重算 raw XVG 或引用陈旧 sidecar。
3. 对元数据 writer/digest 新旧字节对照；注入编码/写入/替换失败；检查旧文件与已提交 manifest 保持不变。增加无损规模测试和独立基准。
4. SASA 诊断从 validator 至 result/report round trip；氢键预检 unavailable/缺组/未知/已知无候选及现代失败到 legacy fallback 均覆盖，禁止未知转 NOT_APPLICABLE。
5. 使用现有 UU 冻结结果在新的 D: 派生验证目录重渲染，不修改 `final` 原件；检查 RMSD mean、对象、时间语义、中文与限制、全部状态数、trace/result digest，并核对多来源图未漏失。
6. 在阶段门禁通过后运行风险相关覆盖批次及全量源码测试；批次分别记录，不相加冒充单一测试总数。
7. 只有源码及派生证据验证完成后同步 v0.6.34 版本身份和更新说明。真实远端新版本部署/GUI 打开/完整 GROMACS 复测另列验证级别，不能由本地测试推断；不自动启动远端 BAT 或 MD。

所有新测试、缓存、日志、JUnit、scratch、派生证据、生成报告与发行包均位于 `D:\autogmx`。优先使用 `D:\autogmx\scripts\Run-AutoGMXTests.ps1`，保持 C: 源码、测试源文件、Git 和跟踪文档不动。维护文档继续集中在 `docs/updates`；不把该主机 D: 路径写入便携软件配置。

## 7. 非目标与发布边界

不改现有科学结果来消除告警，不删历史失败证据，不自动推送 GitHub，不擅自启动 MD；不把旧验证结论重写为新版本通过。已有 dirty worktree 的其他改动保留，仅为本修复新增/修改必要文件，并分别记录。

报告修复、性能修复、诊断修复、源码回归、真实远端验证分别给出状态。原 57/57 artifact 的核验结果保持原样；新报告需要自己的产物登记、摘要和一致性证据。

## 8. 官方依据

- [GROMACS 2025.1 gmx sasa](https://manual.gromacs.org/documentation/2025.1/onlinehelp/gmx-sasa.html)：surface/output 选择关系，以及跨 PBC 拆开的 surface 的风险。
- [GROMACS 2025.1 gmx hbond](https://manual.gromacs.org/documentation/2025.1/onlinehelp/gmx-hbond.html)、[hbond-legacy](https://manual.gromacs.org/documentation/2025.1/onlinehelp/gmx-hbond-legacy.html)：后端元素与 donor/acceptor 规则不同，不把 fallback 当成等价实现。
- [官方 v2025.1 hbond.cpp](https://raw.githubusercontent.com/gromacs/gromacs/v2025.1/src/gromacs/trajectoryanalysis/modules/hbond.cpp)：modern donor/acceptor 搜索使用拓扑元素字段；这支持检查元素元数据，不证明本次 TPR 已损坏。
- [GROMACS covariance analysis](https://manual.gromacs.org/documentation/2025.1/reference-manual/analysis/covariance-analysis.html)：高 cosine content 的扩散型采样限制。
- [Python json](https://docs.python.org/3/library/json.html)：iterencode 提供分块编码能力，不承诺比 dumps 更快。
- [RFC 6901](https://www.rfc-editor.org/rfc/rfc6901.html)：JSON pointer、转义与解析错误语义。
