# AutoGMX 0.5.79 回归测试报告

- 日期：2026-07-29
- 触发错误：`restrained_01` 已有完整结果，但缺少对应 workflow checkpoint marker。
- 根因：受限 EM 只有“检查点完全匹配”或“目录必须为空”两条路径，没有使用普通阶段已有的完整旧结果认领策略。

## 修复策略

- 完整 TPR/GRO/EDR/LOG/能量摘要：检查 mdrun 完成标记和当前 QC 后认领。
- 仅缺能量摘要：验证核心输出后，只执行 `gmx energy` 读取已有 EDR。
- 部分输出、失败日志或 QC 失败：保护性停止，不覆盖旧文件。
- 已有 marker 但输入/输出指纹变化：保持完整性失败，不用新 marker 掩盖差异。
- 普通 EM：把完整结果认领提前到 TPR 冲突判断之前。
- Qt 测试基础设施：会话级持有唯一离屏 `QApplication`，消除跨模块重建 Qt 单例时的无堆栈进程退出。

## 自动测试

- 定向恢复与诊断：30 项通过。
- 完整 Pytest：865 项测试和 12 个子测试通过（Python 3.12.13）。
- Pyflakes 与 compileall：通过。
- UTF-8 严格解码、U+FFFD/NUL、JSON/YAML/TOML、PowerShell AST：通过。
- 发布 ZIP：独立核对 SHA256、重复条目、路径穿越、CRC 和必要报告文件，全部通过。
