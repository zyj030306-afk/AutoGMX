# AutoGMX MD 双模式状态机实施计划

依据：`docs/superpowers/specs/2026-07-26-autogmx-md-state-machine-design.md`  
基线：AutoGMX v0.5.40  
目标：增量升级到 v0.5.41；每一阶段保持 CLI 和已有项目可用。

## 阶段 0：基线和阻断缺陷

1. 为真实 `_validate_project_uncached()` 增加端到端最小测试，复现并修复未定义 `env`。
2. 为 MDP 增加“每个键只出现一次”测试并删除重复 `constraint-algorithm`。
3. 扩大 CLI 顶层异常捕获，程序缺陷也生成 Traceback 错误报告；保留 `KeyboardInterrupt`/系统退出语义。
4. 修复 `resume --to <stage>` 后仍无条件分析和报告的阶段边界。

验证：

```powershell
python -m pytest tests/test_config_mdp.py tests/test_validation_cache.py tests/test_md_state_machine_v0541.py -q
```

## 阶段 1：状态机内核

1. 新建 `workflow/state_machine/schema.py`：节点、边、定义、运行记录和合法状态。
2. 新建 `workflow/state_machine/store.py`：UTF-8、锁内更新、临时文件＋`os.replace`、旧 `stage_status.json` 迁移。
3. 新建 `workflow/state_machine/fingerprint.py`：参数、输入、上游产物和能力指纹；向下游传播 `stale`。
4. 新建 `workflow/state_machine/engine.py`：依赖计算、状态转换、节点执行包装和异常收尾。
5. 新建 `workflow/state_machine/artifacts.py`：产物验证和清单；大文件沿用采样哈希策略。
6. 保留 `workflow/stage_status.py` 兼容函数，使它同步写入新状态存储。

验证：状态合法性、原子写入、并发更新、崩溃恢复、失效传播、旧状态迁移。

## 阶段 2：模板和工作流编译

1. 新建模板：快速预检、标准结构 MD、PLAS-5k、ESMACS 风格。
2. 标准模板固定为 EM 后分叉、3 个独立热化/平衡/生产分支、每个 100 ns。
3. 新建 `compiler.py`，把模板和项目参数解析成 `workflow_definition.yaml`。
4. 生成模板差异和 `reports/protocol.md`。
5. 将 `project.yaml` 与工作流定义分离，增加 schema migration 和只读失败回退。

验证：模板黄金文件、3 个唯一种子、关键盒/时长/重复值和论文偏差表。

## 阶段 3：GROMACS 2020+ 能力和 MDP

1. 探测版本、精度、MPI、CUDA/SYCL/HIP 和分析命令。
2. 通过帮助文本和微型 `grompp` 探测实际能力。
3. GROMACS 2020 使用 Berendsen 初始 NPT；2021+ 优先 C-rescale；生产使用 Parrinello–Rahman。
4. 所有阶段 MDP 先经过目标 `grompp`；不自动 `maxwarn`。
5. 生成每重复唯一速度种子，保留用户可复现种子。
6. 默认检查点间隔从 15 分钟改为 5 分钟，可配置。

验证：模拟 2020/2021 能力配置、MDP 语法、GPU 参数降级和微型运行。

## 阶段 4：准备、溶液和平衡质量门

1. 把结构修复、质子化、晶体水、配体状态、盒和溶液审核注册为节点。
2. 盒型预览增加实际 `editconf/solvate` 预构建接口；无 GROMACS 时保留估算并明确标识。
3. 盐计数扣除已有离子；多原子离子走插入流程而不是 `genion`。
4. NPT 质量门按重复执行，0.5 ns 分段延长，可靠性模板上限 5 ns。
5. 将固定 20 ns 分析起点替换成诊断建议＋用户确认。

验证：溶液整数计数、盒结果、稳定/漂移样例和软门覆盖审计。

## 阶段 5：现有 CLI 和执行器接入

1. `validate/parameterize/prepare/run/analyze/report/resume/status` 映射到节点子图。
2. `--from/--to` 只执行请求范围；未请求分析时不分析。
3. 现有 `CheckpointStore` 标记迁移为节点产物，不重复计算已有有效结果。
4. MD 暂停、恢复、延长和参数改变分段遵循 TPR/CPT 指纹规则。
5. 分析子任务也写节点状态、进度、ETA 和失败日志。

验证：旧 CLI 回归、局部运行、恢复、错误 TPR、延长和新分段。

## 阶段 6：普通向导和专家图编辑器

1. 普通模式拆成环境、组分、准备、盒/溶液、模拟、资源、复核和执行页面。
2. 每页提供上一步/下一步与阻断原因。
3. 专家模式实现节点库、画布、检查器和验证区；内置模板只读。
4. 普通/专家切换无损；专家修改保存为项目自定义模板。
5. 提供模板差异、命令和 MDP 预览。

验证：Qt 无头测试、最大化/高 DPI、模式往返、非法边、只读模板和恢复后重开。

## 阶段 7：进度、ETA、报告和安全

1. MD 读取实际步数和 ns/day；分析读取实际子任务进度。
2. 总进度覆盖准备、MD、分析和报告，不提前 100%。
3. ETA 使用平滑速度、关键路径和“校准中”状态。
4. 错误报告包含 Traceback、命令参数数组、能力配置、节点和恢复建议。
5. 所有外部命令保持参数数组；清理日志中的秘密；检查下载哈希和压缩包路径。

验证：假日志、并行/串行 ETA、异常分类、路径字符和日志脱敏。

## 阶段 8：整体验收与交付

1. 运行全部单元和集成测试。
2. 对源代码执行 `compileall` 和关键导入检查。
3. 生成兼容性与测试报告。
4. 更新版本、变更说明、用户指南和源清单。
5. 只生成一个 `AutoGMX-Source-v0.5.41.zip` 和一个对应 `.sha256`。

## 实施原则

- 每阶段先补失败测试，再修改实现。
- 不在一个补丁中同时重写执行器、GUI 和安装器。
- 不删除旧标记，直到迁移和回退测试通过。
- 不修改用户项目和外部安装目录。
- 每次修改后运行与改动直接相关的测试；阶段结束再扩大测试集合。
