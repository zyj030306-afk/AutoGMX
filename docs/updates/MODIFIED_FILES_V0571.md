# AutoGMX 0.5.71 修改文件清单

## 断点恢复核心

- `workflow/checkpoint.py`：增加具名验证后的安全认领接口；继续使用路径、大小和 SHA256 指纹。
- `workflow/resume.py`：新增原子写入的 `reports/resume_recovery.json` 恢复证据记录。
- `workflow/runner.py`：命令检查点可跨 AutoGMX 版本与纯 mtime 变化迁移，仍要求命令、程序、路径、输入和输出内容一致。
- `workflow/pipeline.py`：输入转换和完整拓扑树临时重建比较；最终报告检查点。
- `workflow/system_builder.py`：缺失离子标记时校验盒、非水组分和拓扑分子计数。
- `workflow/simulation.py`：安全恢复 TPR/CPT、完整未标记阶段和当前质量检查；不覆盖不同的运行期 MDP。
- `analysis/pipeline.py`：逐重复分析、集合汇总及生产输入指纹恢复。
- `workflow/project_catalog.py`：只读扫描多个旧版/新版项目。
- `md_workflow.py`：启动 resume 时把遗留活动状态迁移为 interrupted。

## 图形界面

- `app/gui/main_window.py`：首页新增“扫描项目目录…”，显示进度、阶段、CPT 和遗留活动状态，选择一个项目续跑。

## 测试与文档

- `tests/test_resume_recovery_v0571.py`
- `tests/test_project_catalog_v0571.py`
- `docs/superpowers/plans/2026-07-29-all-project-resume.md`
- `README.md`、`USER_GUIDE.md`、`MD_WORKFLOW_GUIDE.md`、`INSTALLATION.md`
- `MODIFICATION_NOTES.md`、`PYTHON_COMPATIBILITY.md`
- 版本、安装器和打包元数据统一更新至 0.5.71。
