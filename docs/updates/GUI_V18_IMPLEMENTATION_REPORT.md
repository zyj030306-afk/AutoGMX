# AutoGMX GUI V18 实施报告

V18 基于 v0.6.34 的现有工作副本，包括结构拖放、分析环境确认与强制停止、已准备 MD 接管以及 Vina 对接。主界面采用原生 Qt 左导航和独立可滚动的任务视图。

- 轨迹分析分为数据导入、分析项目、残基专题、执行设置、批量与比较、可视化、运行、结果和分析环境。开始、续分析和安全停止放在常驻操作栏。20 个科学分析复选框按五类布局，每个 flag 的状态仍由同一个控件持有。预设选择显示实时选中项数。
- MD 基础表单保留结构、组分、体系、配体和模拟计划。11 个高级主题可独立折叠。预检及 MD 运行操作放在滚动项外。专家工作流仍由原图形编辑器管理。
- 工作台提供开始、导入、对接、续跑与诊断入口。环境页集中显示已有 GROMACS、分析环境、配体工具与 VMD 状态，并链接到原管理区域。
- 点击普通数据行只查看当前组合。批量成员需明确勾选，勾选时继续聚焦该组合以编辑各数据集参数。窄窗先显示组合名、TPR、轨迹和状态，可展开全部文件列。比较工作区复用原面板，可视化继续使用原始/处理轨迹入口和已连接会话。

## 实现范围

| 文件 | 变化 |
| --- | --- |
| `app/gui/workspace.py` | 新增工作区、侧栏和操作网格的展示组件 |
| `app/gui/theme.py` | 补充主导航、标题、折叠与工作区视觉规则 |
| `app/gui/main_window.py` | 工作台、MD 折叠、分析分区、常驻动作、上下文入口、UI-only QSettings |
| `app/gui/analysis_dataset_panel.py` | 窄窗列切换、路径省略、输入空状态，移除行点击与批量勾选的联动 |
| `app/gui/analysis_comparison_panel.py` | 比较列表高度限制 |

原控制器和后台任务对象由同一个页面拥有。新增连接用于导航、展开、预设显示和选中计数。退出保护保持原流程，自动比较排程依据窗口可用性判断，离开分析视图时仍执行原排程。启动探针使用 AnalysisPage 子定时器，隐藏或已关闭窗口不启动新探测。所有既有 QSettings 键保留，本次新增键使用 `ui/v18_` 前缀。

科学默认、预设映射、GROMACS 命令、轨迹采样、PBC、分析与比较数值、断点及 provenance 实现沿用原工作副本。详见[改造前审计](GUI_V18_PRE_REDESIGN_AUDIT.md)、[功能映射](GUI_V18_FUNCTION_CLASSIFICATION.md)、[设计系统](GUI_V18_DESIGN_SYSTEM.md)和[回归报告](GUI_V18_REGRESSION_REPORT.md)。

## 截图

以下来自 Windows 上的 Qt 渲染。示例数据集、执行阶段和进度使用明确标注的布局样本。

| 工作区 | 截图 |
| --- | --- |
| 工作台 | [01](gui-v18/01_home.png) |
| MD 基础、高级、运行 | [02](gui-v18/02_md_basic.png) · [03](gui-v18/03_md_advanced.png) · [04](gui-v18/04_md_running.png) |
| 数据导入、分析分类、残基 | [05](gui-v18/05_analysis_input.png) · [06](gui-v18/06_analysis_categories.png) · [07](gui-v18/07_residue_focus.png) |
| 比较、VMD | [08](gui-v18/08_batch_comparison.png) · [09](gui-v18/09_vmd.png) |
| 分析运行和结果 | [10](gui-v18/10_analysis_running.png) · [11](gui-v18/11_results.png) |
| 环境、对接和执行设置 | [12](gui-v18/12_environment.png) · [13](gui-v18/13_docking.png) · [14](gui-v18/14_execution_settings.png) · [15](gui-v18/15_analysis_environment.png) |

760×560 窗口中，长表单和诊断仍可纵向滚动。对接页的外部程序选择与结果区保留在原工作流内。原生窗口、全量测试及科学运行验证边界以回归报告为准。
