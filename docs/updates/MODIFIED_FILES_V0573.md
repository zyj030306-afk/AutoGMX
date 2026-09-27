# AutoGMX 0.5.73 修改文件清单

## 拓扑兼容恢复

- `workflow/pipeline.py`
  - TOP/ITP/PRM 科学语义规范化：忽略注释、空白、路径分隔及等价数值格式。
  - GRO 规范化：忽略标题，严格比较原子/残基身份、坐标、速度和盒矢量。
  - topology_components.json 科学字段投影：忽略版本、显示标签和诊断文字，保留分子身份、电荷、范围及依赖。
  - 新增 `reports/topology_recovery_diff.json`，列出每个冲突文件第一处科学差异。
- `tests/test_resume_recovery_v0571.py`
  - 注释/空白/数值格式等价测试。
  - 电荷参数变化拒绝测试。
  - 元数据显示标签兼容与 molecule identity 变化拒绝测试。
  - 拓扑差异报告测试。

## 版本和文档

- 版本、安装器、Docker、指南和打包元数据更新至 0.5.73。
- v0.5.71 的全阶段续跑和 v0.5.72 的 PDB 结构语义恢复保持不变。
