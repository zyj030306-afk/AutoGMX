# AutoGMX 多聚体 VMD 展示设计

## 背景

AutoGMX 0.5.97 的“准备完整轨迹并用 VMD 打开”流程会依次执行：

1. `-pbc mol -center -ur compact`
2. `-pbc nojump`
3. `-fit rot+trans`

这能保持每个分子自身完整，却不能保证由多个独立蛋白分子组成的二聚体或更高多聚体始终显示在同一个周期图像中。结果是多聚体在 VMD 中可能看似分开，即使周期性边界条件下的链间距离和界面接触仍然稳定。

GROMACS 建议复杂 PBC 可视化按“分子完整化、聚合、移除跳跃（如需要）、居中、装盒、拟合”的顺序分多次调用 `gmx trjconv`。其中 `-pbc cluster` 只适合已知确实构成聚集体的对象，因此 AutoGMX 必须允许用户关闭自动选择。

参考：https://manual.gromacs.org/documentation/2026.0/user-guide/terminology.html#periodic-boundary-conditions

## 目标

- 在分析模块的 VMD 区域自动识别 TPR 中是否包含多条蛋白链。
- 检测到两条或更多蛋白链时，默认启用多聚体展示；用户可以手动取消。
- 多聚体模式以“全部蛋白链＋全部已识别配体”的 `Complex` 索引组进行 PBC 聚合。
- 输出轨迹仍包含完整 `System`，因此不删除溶剂或离子；溶剂和离子不参与聚合。
- 继续支持现有“打开 VMD 时显示溶剂和离子”选项，两项互不依赖。
- 只改变 VMD 展示轨迹，不改变原始轨迹或科研分析输入。

## 非目标

- 不用多聚体展示状态判断二聚体是否稳定或是否发生真实解离。
- 不改变 RMSD、RMSF、SASA、距离、能量等分析流程。
- 不在原始轨迹模式中执行 PBC 修复。
- 不删除、覆盖或就地修改用户提供的 TPR、XTC、TRR、TNG、GRO 或 PDB 文件。

## 用户界面

在“完整轨迹与 VMD”选项区域增加：

- 复选框：`多聚体显示（保持全部蛋白链和配体聚合）`
- 状态文字：
  - 检测到两条或更多蛋白链：`检测到 N 条蛋白链，已自动开启多聚体显示。`
  - 检测到一条蛋白链：`检测到 1 条蛋白链，按单体显示。`
  - 无法检测：`未能确认蛋白链数量；可手动开启多聚体显示。`

选择新的分析输入后，复选框按新 TPR 的检测结果重新初始化。初始化完成后，用户可以自由勾选或取消，程序不再覆盖本次手动选择。

工具提示必须说明：

> 只修正周期性边界下的 VMD 视觉显示，不改变分析结果，也不能证明多聚体保持结合。

“直接用 VMD 打开原始轨迹”继续保留。若多聚体选项已勾选，点击原始轨迹按钮时先提示：

> 原始模式不会执行多聚体聚合或 PBC 修复；请使用“准备完整轨迹并用 VMD 打开”获得稳定的多聚体显示。

用户确认后仍可打开原始轨迹作为对照；取消则不启动任务。等权多重复合并轨迹继续沿用现有 raw 特例，并在日志中说明不会重复应用多聚体处理。

## 自动检测

新增一个无副作用的拓扑检测函数，输入为 TPR 路径，输出包括：

- `protein_chain_count: int | None`
- `source: str`
- `warning: str | None`

检测规则：

1. 使用项目已有依赖 MDAnalysis 仅解析 TPR 拓扑，不读取完整轨迹。
2. 选择蛋白原子后，优先统计包含蛋白原子的不同 segment。
3. segment 信息不可用时，统计非空 protein chain ID。
4. 没有蛋白时返回 `0`；解析失败或标识不足时返回 `None`，不得阻止用户继续操作。
5. `count >= 2` 时默认勾选；`count` 为 `0`、`1` 或 `None` 时默认不勾选。

检测结果只决定界面默认值，不替代用户选择。

## VMD 展示轨迹处理

### 单体模式

未勾选多聚体时，保持 0.5.97 的现有流程及输出命名不变：

1. `mol + center + compact`
2. `nojump`
3. `rot+trans fit`
4. 导出首帧 `viewer_structure.gro`

### 多聚体模式

勾选多聚体时，使用独立的完整帧流水线。所有 `trjconv` 调用均不得使用 `-skip` 或 `-dt`：

1. `whole`
   - 输入：原始轨迹
   - PBC：`-pbc whole`
   - 输出组：`System`
   - 输出：`intermediate/viewer_whole.xtc`
2. `cluster`
   - 输入：`viewer_whole.xtc`
   - PBC：`-pbc cluster`
   - 聚合组：`Complex`（全部蛋白链＋全部已识别配体）
   - 输出组：`System`
   - 输出：`intermediate/viewer_cluster.xtc`
3. `center`
   - 输入：`viewer_cluster.xtc`
   - 参数：`-pbc mol -center -ur compact`
   - 居中组：`Complex`
   - 输出组：`System`
   - 输出：`intermediate/viewer_center.xtc`
4. `fit`
   - 输入：`viewer_center.xtc`
   - 参数：`-fit rot+trans`
   - 拟合组：优先 `Backbone`，然后 `Receptor`，最后 `Solute`
   - 输出组：`System`
   - 输出：`viewer_full.xtc`
5. 从 `viewer_full.xtc` 导出首帧 `viewer_structure.gro`。

多聚体流程不使用 `nojump`。原因是以未聚合的 TPR 作为 `nojump` 参考可能撤销先前的 whole/cluster 处理；逐帧 cluster、居中和最终拟合已经满足稳定展示目的。

`Complex` 为空时拒绝多聚体转换，并显示可操作的错误信息。`System`、居中组或拟合组缺失时继续沿用现有必需索引组错误。

## 溶剂和离子

- 每一步都输出 `System`，因此溶剂和离子保留在 `viewer_full.xtc`。
- `cluster` 的聚合组只选择 `Complex`，溶剂和离子不影响聚合中心。
- `render_vmd_tcl(..., show_solvent_and_ions=...)` 保持现有行为：只控制 VMD 表示的初始可见性，不改变轨迹内容和内存估算。

## 会话、缓存和报告

会话准备接口增加布尔参数 `viewer_multimer_mode`。以下字段写入 `viewer_session.json`：

- `viewer_multimer_mode`
- `detected_protein_chain_count`
- `multimer_detection_source`
- `multimer_cluster_group`，启用时为 `Complex`，否则为 `null`
- 与实际流程一致的 `pbc_pipeline`

缓存签名必须包含 `viewer_multimer_mode`，避免单体和多聚体轨迹错误复用。VMD 处理修订号从 1 升至 2：

- 旧修订会话只可在当前为单体模式且输出指纹仍有效时迁移复用。
- 当前为多聚体模式时，旧会话必须重建。
- 切换复选框后必须重建或复用与该模式完全匹配的会话。

VMD Tcl 日志和分析日志分别记录 `multimer display: on/off` 以及检测到的蛋白链数。

## 错误处理

- MDAnalysis 不可导入、TPR 不支持或拓扑字段不足：显示“未能确认”，默认关闭，但允许手动开启。
- 手动开启后 `Complex` 不存在：停止转换并提示检查蛋白/配体识别和索引。
- 任一步 GROMACS 命令失败：沿用现有 CommandRunner 日志、检查点和安全停止机制。
- 原始模式：不静默忽略多聚体选择，必须先提示用户。
- 多重复合并 raw 特例：不重复处理，在日志中明确说明。

## 测试标准

### 拓扑检测

- 两个 protein segment 返回 `2` 并触发默认勾选。
- 一个 protein segment 返回 `1` 并保持关闭。
- segment 不可用时可回退到 chain ID。
- MDAnalysis 解析失败返回 `None` 和警告，不抛出到 GUI。

### 轨迹命令

- 单体模式仍生成现有四个命令，命令内容不变。
- 多聚体模式依次生成 whole、cluster、center、fit、dump 五个命令。
- cluster 的标准输入依次选择 `Complex` 和 `System`。
- 多聚体命令中不存在 `nojump`、`-skip` 或 `-dt`。
- 每一步输出 `System`，溶剂和离子不会因索引选择被删除。

### 缓存与会话

- 相同输入、相同模式可复用缓存。
- 单体与多聚体模式互相切换会使缓存签名变化。
- 多聚体模式不会复用修订号 1 的旧轨迹。
- 会话记录包含检测结果、模式、聚合组和真实处理链。
- 溶剂/离子可见性变化只重写 Tcl，不重跑轨迹转换。

### GUI

- 新控件文字、默认值和工具提示正确。
- 检测到两条链时自动勾选，用户可取消。
- 忙碌期间禁用多聚体控件。
- 工作线程接收冻结后的布尔值，不跨线程访问控件。
- 原始模式在多聚体已勾选时显示明确提示。
- 现有 VMD 线程安全、内存步长、自动播放和溶剂/离子测试全部继续通过。

## 版本与交付

- AutoGMX 版本提升到 `0.5.98`。
- 更新版本一致性测试和用户可见变更记录。
- 交付源码包及 SHA-256；Windows 安装包仅在现有发布流程要求时重建。

