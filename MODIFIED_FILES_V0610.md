# AutoGMX 0.6.10 修改记录

## 2026-09-08 重新设置参数输入框

- `app/gui/main_window.py`：锁定非重启参数时，保留可编辑控件的内部子编辑器。
- `tests/test_md_restart_gui_v0609.py`：温度、压力、时长、CPU、内存键盘输入及取消后重入回归。
- `MODIFICATION_NOTES.md`、`PYTHON_TEST_REPORT_V0610.md`：修复与验证记录。

## 2026-09-08 停止后预检互锁

- `app/gui/main_window.py`：整个进程树退出前延迟完成、保存前活动任务保护、超时显式确认、首页续跑一致处理。
- `tests/test_stop_preflight_state_v0610.py`：模拟和真实子进程生命周期测试。
- `docs/releases/v0.6.10-stop-preflight-20260908.md`：现场证据、修复范围和安全部署边界。

## 日志问题完整核对补丁

- `analysis/reader_paths.py`、`analysis/animation.py`：原生 Windows XDR 中文路径只读别名、异常与正常出口关闭 reader，实际 MP4 验证。
- `analysis/capabilities.py`、`analysis/standard.py`：探测 `distance -oav` 并保留命名图例；TPR 显式元素预检及缺失元素的 legacy 氢键核验。
- `analysis/plotting.py`、`analysis/energy_landscape.py`、`analysis/standalone.py`：补齐所有 PCA 两列消费者及独立自由能景观，CSV/统计不误标时间，保留显式列索引，缓存 schema 4。
- `analysis/scientific_report.py`：缺失代表时间时输出明确说明，不显示 `None ps`。
- `tests/test_log_issue_completion_v0610.py`、`tests/test_animation_xdr_recovery_v0610.py`、`tests/test_multimer_analysis_v0602.py`：原生中文路径 MP4、字节保护、别名清理、命令与拓扑预检、绘图/缓存回归。
- `docs/releases/v0.6.10-log-issues.md`：逐问题状态、官方源码依据、用户端复验边界。

## 分析警告恢复修复（2026-09-07）

- `analysis/plotting.py`：PCA 投影兼容两列 `PC1 PC2` XVG；仅在图内使用帧序号着色，不写回输入文件。
- `analysis/energy_landscape.py`：两列 PCA 坐标可直接进行自由能盆地分析，代表帧不伪造 `representative_time_ps`。
- `analysis/standard.py`：legacy 氢键命令返回无供体/受体时统一记录 `not-applicable`，避免重复失败告警。
- `tests/test_pca_two_column_compatibility_v0610.py`、`tests/test_hbond_inapplicable_v0610.py`：新增兼容性回归。
- `docs/superpowers/specs/2026-09-07-analysis-warning-recovery-design.md`、`docs/superpowers/plans/2026-09-07-analysis-warning-recovery.md`：设计和实施计划。

- `app/console.py`：项目级白名单命令解析、配置选择、只读状态/日志和 CLI 分发。
- `app/gui/console_page.py`：独立 GUI 控制台、项目选择、确认、实时输出和安全停止。
- `workflow/project_lock.py`：按规范化输出目录的跨进程运行锁、活动进程核验和停止请求入口。
- `workflow/console_session.py`、`workflow/runner.py`：控制台会话审计与可选 stdout/stderr 流式输出。
- `md_workflow.py`、`app/cli.py`、`app/paths.py`：统一 `autogmx console` 和冻结版 CLI 启动。
- `README.md`、`USER_GUIDE.md`、`MODIFICATION_NOTES.md`：控制台用法与安全边界。

本版本未改变 MD/分析算法、参数默认值或既有 cuFFT 回退策略；真实 UU 远程验证需另行执行。
