# AutoGMX VMD 完整轨迹实施计划

依据：[完整设计](../specs/2026-07-26-autogmx-vmd-trajectory-design.md)

1. 在 `analysis/trajectory.py` 增加全帧查看轨迹准备函数，输出 center、nojump、fit 和首帧 GRO；禁止 `-skip/-dt`，沿用 `CommandRunner` 阶段断点。
2. 新建 `analysis/vmd_integration.py`，实现跨平台 VMD 候选发现、无界面验证、用户记录、轨迹资源估算、会话签名、Tcl/JSON 原子写入和安全启动。
3. 为纯后端增加测试：发现顺序、特殊路径、Tcl 选择、全帧命令、缓存失效、资源预警、停止恢复和假 VMD argv。
4. 在 `app/gui/main_window.py` 增加独立 VMD probe/session worker 和“轨迹与 VMD”卡片；支持准备/原始打开、扫描、手选、官方下载、停止、进度、ETA、目录和日志。
5. 增加 GUI 源码/行为回归，确保 VMD 失败不改变分析/MD 状态，分析线程与 VMD 准备不会并发写同一输出。
6. 统一版本到 0.5.40，更新 README、安装/用户指南、修改清单、测试报告和发布清单。
7. 运行 VMD 定向测试与全量 pytest；清理缓存和临时环境；生成唯一源码 ZIP，独立核对顶层目录、清单集合、大小和逐文件 SHA256。
