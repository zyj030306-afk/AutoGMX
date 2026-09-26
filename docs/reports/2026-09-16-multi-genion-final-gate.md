# 多组分 genion 与最终 grompp 修复

本轮发现旧新增路径把 Cl- 直接作为 GROMACS 名称，复用第一次 ions.tpr 处理后续离子，且缺少最终 grompp。

修复：明确映射 Na+/K+/Cl- 至 NA/K/CL；后续 genion 前用当前坐标及已更新拓扑重建阶段 TPR；复用 _validate_existing_ion_stage 后生成 final_system.tpr，只有 grompp 成功才写 ions 检查点。未知/不支持的离子不猜测名称。

测试新增名称与最终命令断言、最终 grompp 失败不能发布检查点、可替换水量 required-1/required/required+1 边界。使用 mock runner；不是实际 GROMACS 化学或力场验证。

仍未完成：真实 GROMACS、完整 composition checkpoint/resume identity、collection 索引/报告、N 组分独立参数文件、MCPB gate、完整配置到 builder 的所有入口，以及重复盐物种去重。多次 genion 的真实联动仍待验证。本轮未打包。

状态：METHANOL_NH4CL_EXECUTION_INCOMPLETE
真实工具状态：REAL_GROMACS_METHANOL_NH4CL_NOT_RUN
