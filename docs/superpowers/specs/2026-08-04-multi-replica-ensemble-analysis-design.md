# AutoGMX 三重复等权联合分析设计

日期：2026-08-04  
目标版本：0.5.93

## 目标

在保留三个独立生产重复及各自完整分析结果的前提下，增加一个可恢复的 ensemble 联合分析阶段。三个重复使用相同的分析起止时间、相同抽帧策略和相同帧数，产生联合构象分析、跨重复统计、三重复原始 RMSD/RMSF 曲线以及可供 VMD 查看、带明确重复边界的合并轨迹。

联合轨迹仅表示三个独立重复的等权构象集合，不得解释为连续 300 ns 动力学过程。

## 配置与启用条件

新增分析配置：

```yaml
analysis:
  combine_replicates: true
  generate_combined_replica_trajectory: true
  replica_weighting: equal
```

- `simulation.replicas >= 2` 且 `combine_replicates=true` 时启用。
- 配置缺失该字段且 `simulation.replicas >= 2` 时默认启用，因此已有三重复项目续跑分析也会新增联合阶段，但不会覆盖原结果；界面提供“等权联合分析多个重复”和“生成 VMD 合并轨迹”两个复选框。
- `replica_weighting` 当前只允许 `equal`，不提供未经验证的按轨迹长度加权。
- 仍遵守现有 `analysis.start_time_ns`、`analysis.end_time_ns`、`max_analysis_frames` 和抽帧设置。

## 输入一致性硬门

联合分析开始前必须满足：

1. 所有请求的生产重复均已完成并拥有可验证的 TPR、XTC 和 EDR。
2. 每个 TPR 的原子数、原子名称、残基标识和顺序相同。
3. 三条轨迹都覆盖同一个用户选择时间窗口。
4. PBC 处理、拟合选择、配体选择和分析组一致。
5. 每个重复在统一窗口内至少拥有两帧有效坐标。

任何检查失败都保护性停止联合阶段，不删除三个重复已经完成的独立分析。

## 等权抽帧和公共对齐

1. 每个重复先独立执行现有的 PBC nojump、whole/compact 处理。
2. 以共享分叉前结构（优先 `06_em/em.gro`，否则审定的公共输入结构）作为共同参考。
3. 对每条轨迹使用同一个蛋白 Backbone 或 C-alpha 选择做平移/旋转拟合。
4. 在相同绝对时间窗口内统计每条轨迹可用帧数。
5. 目标帧数为三者最小可用帧数，并受 `max_analysis_frames` 限制。
6. 每个重复用确定性的均匀索引抽取完全相同数量的帧；联合模型中每个重复总权重均为 `1/3`。
7. 写出 `analysis/ensemble/frame_replica_map.csv`，字段至少包含：联合帧号、重复编号、重复内帧号、原始时间 ps、显示时间 ps、原始轨迹路径。

## 联合轨迹与 VMD

- 输出 `analysis/ensemble/combined_equal_weight.xtc` 和匹配的公共结构/TPR 引用。
- 显示时间按重复片段顺序平移以保持单调；`frame_replica_map.csv` 保存真实原始时间。
- 输出 `analysis/ensemble/replica_boundaries.json`，记录每个重复在联合轨迹中的起止帧和显示时间。
- VMD 启动入口加载该轨迹，并在状态说明中显示重复边界。
- 报告和 README 明确：重复边界处不是物理时间连续点，不对联合轨迹做扩散、时间自相关或动力学速率解释。

## 分析方法

### 直接叠加但不跨重复平均

- `plots/ensemble/rmsd_replicas_raw.png`：replica 1、2、3 的逐帧 RMSD 原始曲线，使用各自原始时间轴，不画跨重复平均线。
- `plots/ensemble/rmsf_replicas_raw.png`：三个重复各自独立计算的 RMSF 曲线，不做跨重复平均；RMSF 本身仍是每条轨迹内部的时间波动统计。
- 同时输出对应 CSV，保留重复编号和原始值。

### 等权联合标量结果

- RMSD、回转半径、SASA、氢键、关键距离和能量项生成三重复叠加图、等权联合分布、每重复均值、跨重复算术均值、样本标准差和探索性 95% t 区间。
- 统计单位是独立重复，不把轨迹帧伪装成生物学重复。

### 统一构象模型

- PCA：在等权合并、公共参考对齐后的坐标上拟合一个 PCA 模型，再分别投影三条重复；图中按重复着色。
- 聚类：在联合 PCA/坐标空间中建立统一聚类，输出每个簇的总体占有率和每重复占有率。
- 自由能景观：基于联合 PCA 坐标和等权帧构建，同时输出每个重复在同一景观上的投影；只作为采样构象概率图，不等同于结合自由能。

### 先独立计算再等权汇总

- RMSF：逐重复值、跨重复均值和重复间标准差分开输出；原始三曲线始终保留。
- DCCM：逐重复计算相关矩阵，对非对角相关系数裁剪后做 Fisher-z 等权平均，再反变换；不直接把重复边界拼入协方差。
- 接触图和二级结构：先求每个重复的占有率，再对三个占有率矩阵/表等权平均。
- MM/PBSA 或 MM/GBSA：继续逐重复运行，仅汇总重复级结果及不确定度，不把帧级能量直接当作独立重复。

## 输出目录

```text
analysis/ensemble/
  ensemble_manifest.json
  frame_replica_map.csv
  replica_boundaries.json
  combined_equal_weight.xtc
  aggregate_metrics.csv
  pca/
  clustering/
  free_energy_landscape/
  dccm/
  contacts/
  secondary_structure/
plots/ensemble/
  rmsd_replicas_raw.png
  rmsf_replicas_raw.png
  *_replica_overlay.png
  *_pooled_distribution.png
reports/
  ensemble_analysis.md
  ensemble_analysis.json
```

若用户关闭合并轨迹，只省略 `combined_equal_weight.xtc`；其他联合统计仍生成。

## 断点续跑、进度和 ETA

- 联合阶段在三个独立重复分析之后执行。
- 每个联合子步骤记录输入指纹、配置指纹、输出指纹和状态。
- 用户停止分析时保留已完成子步骤；继续时只重跑缺失或失效步骤。
- GUI 增加“联合分析”阶段进度，显示当前子步骤、完成率、已处理重复数和 ETA。
- 输入轨迹、统一时间窗口、抽帧上限、选择组或联合配置变化时，仅使相关联合节点失效。

## 报告解释

- 最终报告同时提供逐重复结果、原始三重复 RMSD/RMSF 图和联合结果。
- 报告列出每个重复实际使用的时间窗口、原始帧数、抽取帧数和总权重。
- 当三个重复差异较大时显示收敛警告，不用一条联合均值掩盖重复间异质性。
- 合并轨迹相关图中绘制或标注重复边界。

## 测试要求

- 三条输入各有不同帧数时，每条抽取相同的最小帧数。
- 原始 RMSD 图含三条曲线且不生成跨重复平均曲线。
- 原始 RMSF 图含三条独立曲线；跨重复均值另存而不替换原曲线。
- PCA/聚类/FEL 使用共同模型并保留每帧重复标签。
- DCCM 使用逐重复 Fisher-z 汇总，不读取合并边界为连续坐标。
- 原子顺序、时间覆盖或分析选择不一致时保护性停止。
- 合并轨迹映射可以从任意联合帧反查重复和原始时间。
- 联合步骤支持停止、输入指纹续跑和 ETA。
- 单重复项目和关闭 `combine_replicates` 的旧行为不变。
- 全树编译、相关回归和完整 pytest 通过后生成唯一 0.5.93 源码 ZIP 与 SHA256。

## 非目标

- 不把三个独立重复解释为一条连续动力学轨迹。
- 不对重复边界计算扩散、时间自相关、驻留时间或速率常数。
- 不删除或覆盖 `analysis/replica_001`、`replica_002`、`replica_003` 及各自绘图。
- 不把帧数当作独立重复数量，也不报告虚假的帧级置信区间。
