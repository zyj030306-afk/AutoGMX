# AutoGMX 0.5.70 修改文件清单

## 核心修改

- `workflow/checkpoint.py`：内容相同、仅时间戳变化时刷新输出指纹，不再误判检查点失效。
- `workflow/pipeline.py`：为 `01_structure` 增加临时重建与 SHA256 对照恢复；不匹配文件绝不覆盖。
- `app/gui/main_window.py`：运行中的 MD/分析阻止直接关闭；工作流结束时记录退出码和退出状态。
- `tests/test_checkpoint_inputs.py`：时间戳变化恢复测试。
- `tests/test_resume_structure_recovery_v0570.py`：相同输出安全认领及篡改输出拒绝测试。
- `tests/test_gui_close_guard_v0570.py`：运行中关闭保护测试。
- 版本、发布清单、安装元数据和操作文档统一更新至 0.5.70。

## 安全边界

- 不凭文件名、存在性或时间戳认领旧输出；必须由当前输入和配置重新生成相同内容。
- 不删除、重命名或覆盖不匹配的用户文件。
- 未完成 NPT/MD 仍只通过 GROMACS `.cpt`、`-cpi` 和 `-append` 续算。
