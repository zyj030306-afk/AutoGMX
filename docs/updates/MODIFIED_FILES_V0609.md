# AutoGMX 0.6.09 修改记录

本版本新增“结束本次 MD／重新设置参数”，解决生产期在 0 ps、无 md.cpt 但已有部分轨迹时无法安全重新开始的问题。

## 使用

1. 运行页点击“结束本次 MD／重新设置参数”；或首页点击“重新设置已有项目…”并选择 config/project.yaml。
2. 运行中选择安全停止或立即强制结束，等待本项目进程退出。
3. 选择归档或永久删除旧结果。参数页预填原配置，体系相关输入保持锁定。
4. 修改 MD/资源参数后生成重启预览，查看各重复的复用/重建阶段、理由、文件清单和大小。
5. 确认后后台提交，重新生成受影响阶段并显示新尝试次数。永久删除还需独立确认。
6. 返回修改和取消重新设置不会移动旧结果。普通暂停仍保留当前尝试供断点继续。

## 主要文件

- workflow/md_restart.py：配置比较、输入/输出验证、多重复规划、归档/删除、回滚、崩溃恢复、兼容检查点哈希迁移。
- workflow/stage_status.py、workflow/state_machine/store.py：选择性失效和历史保留。
- workflow/pipeline.py：未完成重启事务的启动保护。
- workflow/control.py、workflow/runner.py：重启安全停止等待用户确认强制结束，保留普通停止逻辑。
- workflow/simulation.py：关闭 CUDA Graphs 时覆盖继承的 GMX_CUDA_GRAPH=1，避免系统环境变量重新启用实验路径；全新启动遇到 cuFFT 时先归档残留输出，再从头尝试关闭 Graphs／CPU PME，不覆盖用户数据。
- workflow/mdrun_recovery.py：增加无检查点的“干净首次启动”回退计划；仅由启动前无 mdrun 输出的调用携带该资格，续跑仍必须使用非空 `.cpt`。
- workflow/diagnostics.py：错误建议同步到 v0.6.09，并区分干净首次启动自动回退与已有残留输出时的归档重启流程。
- app/gui/restart_support.py：参数填充/更新、计划文本、后台任务、原生工作流进程归属验证。
- app/gui/main_window.py：入口、选择对话框、取消、后台预览/提交、恢复和重新启动。
- tests/test_md_restart_*_v0609.py：后端和 Qt 交互回归；tests/test_release_v0609.py：版本/打包检查。
- version.py、pyproject.toml、包版本回退和安装脚本：同步为 0.6.09。

## 验证范围

测试只使用隔离项目和模拟数据。进程测试会创建专属短时 Python 父/子进程，检查强制结束不影响另一个测试进程。它不能代替真实 GROMACS 的科学结果和 UU 远程验证。

Windows 原生工作流支持强制结束；检测到 WSL 配体工具时仅允许安全停止，因为尚未持有 Linux 端进程身份。详细结果见 PYTHON_TEST_REPORT_V0609.md。
