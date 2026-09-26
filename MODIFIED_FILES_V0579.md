# AutoGMX 0.5.79 修改文件清单

- `workflow/simulation.py`
  - 完整但无阶段检查点的受限 EM 输出可在完成标记和当前 QC 通过后安全认领。
  - 受限 EM 仅缺能量摘要时，从已有 EDR 重新提取，不重跑 mdrun。
  - 普通 EM 的完整旧结果在 TPR 冲突判断之前认领，避免因没有 CPT 被误拒绝。
  - 检查点标记存在但指纹不一致时仍保护性停止；部分输出仍不会被覆盖。
- `workflow/diagnostics.py`
  - 为受限 EM 缺少标记和标记完整性失败提供独立诊断。
- `tests/test_resume_recovery_v0571.py`
  - 验证完整旧受限 EM 与普通 EM 均可零 GROMACS 重跑恢复。
- `tests/conftest.py`
  - 整个测试会话复用一个离屏 `QApplication`，避免跨 Qt 测试模块销毁并重建单例导致解释器偶发退出。
- `packaging/build_release_archives.py`
  - 保留 0.5.77、0.5.78 与 0.5.79 的连续修复和测试审计记录。
- 版本、手册和发布元数据更新至 0.5.79。

0.5.78 的 GRO 残基重新编号兼容，以及 0.5.77 的拓扑快照恢复和 Qt 生命周期修复全部保留。
