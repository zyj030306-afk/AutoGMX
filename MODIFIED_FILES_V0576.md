# AutoGMX 0.5.76 修改文件清单

- `workflow/pipeline.py`
  - 根拓扑语义比较忽略 `[ system ]` 的自由文本显示标题。
  - 动态分子 allow-list 与其余科学校验保持不变。
- `tests/test_resume_recovery_v0571.py`
  - 覆盖 `Protein in water` 与 `Protein` 标题兼容。
  - 继续验证 Protein 数量与 include 篡改均被拒绝。
- `README.md`、`USER_GUIDE.md`、`MD_WORKFLOW_GUIDE.md`、`INSTALLATION.md`
  - 说明 v0.5.76 续跑规则和操作方式。
- 版本、安装器和发布元数据统一更新至 0.5.76。

用户上传的 `topol.top`、`topology_components.json` 和 `project.yaml` 仅用于只读诊断，没有被修改。
