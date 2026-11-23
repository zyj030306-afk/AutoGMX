# GUI V18 功能分类与新旧布局映射

| 原位置 | 新位置 | 原业务对象 |
| --- | --- | --- |
| 首页 | 工作台的开始入口、继续已有项目、环境与诊断 | MainWindow、InstallWizard、续跑 QProcess |
| 新建并运行 MD · 基础表单 | MD 模拟 · 结构与组分、体系条件、配体参数、模拟计划 | ProjectPage、MultiComponentSelector |
| MD 长高级设置 | MD 模拟 · 高级科学配置按主题展开 | advanced_container、原 QFormLayout 行、HEME、两类缓冲液面板、QM 与 HPC 导出 |
| MD 运行与日志 | MD 模拟 · 运行监控 | workflow_tabs、运行/停止/续跑控件、run_splitter |
| MD 专家设置 | MD 模拟 · 专家状态机 | WorkflowGraphEditor，按当前模式显示 |
| 分析长页 · 文件与数据列表 | 轨迹分析 · 数据导入 | 原 AnalysisDatasetPanel、输入识别结果与主配体 |
| 分析长页 · 勾选网格 | 轨迹分析 · 分析项目 | 既有 20 项 flag；稳定性、相互作用、高级构象、残基专题与可视化/论文输出 |
| 分析长页 · 残基目录 | 轨迹分析 · 残基专题 | ResidueFocusPanel、所选残基结果入口 |
| 分析长页 · 时间和输出 | 轨迹分析 · 执行设置 | 时间、RMSD 参考、采样策略、线程、轨迹导出及输出位置 |
| 分析长页 · 运行、日志、打开结果 | 轨迹分析常驻操作及「运行」「结果」 | 原运行按钮、原分析分栏、原报告/诊断回调 |
| 组合选择及比较 | 批量与比较，数据集链接指向原表 | AnalysisComparisonPanel、完成报告和比较状态 |
| 完整轨迹与 VMD | 可视化 · 轨迹查看与动画 | VMD 会话、原始/处理轨迹、显示采样和选中残基、MP4 参数入口 |
| 分析环境、WSL 和控制台 | 环境与工具，链接到同一探测或控制台 | 原 AnalysisPage/EnvironmentPage/ConsolePage |
| 继续已准备的 MD | Windows 导航与工作台 | PreparedMdPage |
| 分子对接 | 主导航分子对接、工作台快捷入口 | DockingPage，Vina 参数和现有任务 |

## 实施与验收顺序

1. 在 theme.py 统一导航、标题、表面和运行状态的表现。Qt 布局组件只管理展示。
2. 在 AnalysisPage 内重排控件，保留 QCheckBox、数据、worker、停止与恢复所有权。对需要显示的跨区信息提供导航入口。
3. 拆出 MD 高级配置折叠面，保留 ProjectPage 预检、监控、状态机的入口。
4. 通过 sidebar 驱动原 main_tabs 并同步选中态，保存导航和工作区的 UI-only 设置，保留旧键。
5. 测试全部页面、控件身份、科学默认、后台操作、恢复、不同尺寸和缩放。保存真实 Qt 截图，记录全量回归和编译状态。
