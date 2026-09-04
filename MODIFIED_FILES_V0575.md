# AutoGMX 0.5.75 修改文件清单

- `app/gui/main_window.py`
  - 首页续跑启动后自动进入 MD“运行进度与日志”页。
  - 首页进程输出同步到 MD 日志；MD 页显示阶段、物理时间、ETA、CPU、内存、GPU 与显存。
  - MD 页安全停止按钮控制同一个首页续跑进程，活动状态纳入窗口关闭保护。
  - 续跑进程无法启动时恢复按钮、停止遥测并解除关闭保护，避免界面永久卡在运行状态。
- `workflow/pipeline.py`
  - 根 `topol.top` 恢复比较使用动态分子 allow-list，仅忽略 solvate/genion 后写入的溶剂、标准离子、当前溶液组分和显式缓冲液数量。
  - 蛋白、配体、include、参数和未知分子继续严格比较；差异报告列出额外语句。
- `tests/test_resume_dashboard_v0575.py`
  - 覆盖跳转到运行页、遥测启动/结束、安全停止路由、关闭保护以及 CPU/内存/GPU/显存格式。
- `tests/test_resume_recovery_v0571.py`
  - 覆盖 NH4/SOL/NA/CL 后期数量恢复和 Protein 数量篡改拒绝。
- 文档、版本、安装器和发布元数据统一更新至 0.5.75。

用户旧项目、F: 盘文件、GROMACS 安装与 WSL 环境均未被修改。
