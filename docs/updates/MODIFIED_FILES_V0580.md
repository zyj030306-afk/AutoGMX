# AutoGMX 0.5.80 修改文件清单

- `workflow/checkpoint.py`
  - 全局配置哈希变化时，仅凭完全一致的阶段输入和输出内容指纹迁移旧 marker。
  - marker 保留旧/新哈希、UTC 时间与迁移依据；真实内容变化仍拒绝。
- `tests/test_checkpoint_inputs.py`
  - 覆盖安全迁移、输入变化、输出变化和缺少阶段输入记录四条路径。
- `tests/test_resume_recovery_v0571.py`
  - 直接复现旧受限 EM marker 跨版本续跑，验证不会调用 GROMACS。
- `tests/conftest.py`
  - 测试会话复用唯一离屏 `QApplication`，消除跨 Qt 模块重建单例的偶发进程退出。
- `workflow/diagnostics.py`、版本元数据、手册和发布脚本
  - 更新为 0.5.80，并说明严格迁移边界。

0.5.79 的完整受限 EM/普通 EM 认领、0.5.78 的 GRO 残基重新编号兼容，以及 0.5.77 的拓扑快照恢复全部保留。
