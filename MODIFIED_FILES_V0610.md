# AutoGMX 0.6.10 修改记录

- `app/console.py`：项目级白名单命令解析、配置选择、只读状态/日志和 CLI 分发。
- `app/gui/console_page.py`：独立 GUI 控制台、项目选择、确认、实时输出和安全停止。
- `workflow/project_lock.py`：按规范化输出目录的跨进程运行锁、活动进程核验和停止请求入口。
- `workflow/console_session.py`、`workflow/runner.py`：控制台会话审计与可选 stdout/stderr 流式输出。
- `md_workflow.py`、`app/cli.py`、`app/paths.py`：统一 `autogmx console` 和冻结版 CLI 启动。
- `README.md`、`USER_GUIDE.md`、`MODIFICATION_NOTES.md`：控制台用法与安全边界。

本版本未改变 MD/分析算法、参数默认值或既有 cuFFT 回退策略；真实 UU 远程验证需另行执行。
