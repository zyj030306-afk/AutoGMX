# 分析勾选加载与配体标签：本机验证记录

日期：2026-09-07；版本仍为 0.6.10，本次没有覆盖已有发布 ZIP 或发布 GitHub。

## 修改

- `app/gui/analysis_dataset_panel.py`：勾选完整组合立即设为当前项并发出加载通知；
  已有焦点的行也显式通知，AnalysisPage 现有去重逻辑防止重复加载。
- `app/gui/ligand_labels.py`：Qt 无关的只读标签函数。仅识别标准项目
  `09_md/md.tpr` 或 `09_md/replica_NNN/md.tpr` 与同目录同 stem 轨迹；
  从对应 `02_topology/topology_components.json` 的 ligands 读取唯一的
  residue_name → component_id/component_label 映射。最多读取 2 MiB，拒绝
  链接/重解析点及不可靠字段，不跟随文件内路径，不读取其他目录的同名映射。
- `app/gui/main_window.py`：主配体下拉框显示原始组件标签与括号中的残基标识，
  悬停提示完整标签；itemData、配置、选择组仍使用原残基名。
- `tests/test_analysis_selection_labels_v0610.py`：15 项新增回归。

只有独立 TPR/XTC 而缺少可信的原项目映射时显示“原名未知（L01）”；不会凭
编号或分子式猜名称。原始标签是 LIG/UNL 时仍显示该标签，不等于取得化学全名。
项目内元数据并非对外部替换 TPR 的密码学身份证明，不应用其认领混入的其他模拟。

## 验证

Windows / Python 3.14.5 / PySide6 离屏 Qt。

- 新增测试最初复现勾选未激活、同焦点行不通知和 AnalysisPage 输入未加载；
  名称辅助模块尚未实现时相关测试也失败。初次测试还暴露超长参数自动测试名
  导致 Windows 路径问题，已给用例添加短 ID；不将该测试框架问题归因于产品。
- 最终相关回归：121 passed、3 skipped，13.06 秒。
- 跳过项均为既有符号链接测试受 WinError 1314 限制；另有模拟重解析属性的
  新增读取拒绝测试通过，但不声称真实 junction 验收。
- 覆盖真实鼠标复选框点击、键盘空格、程序勾选、最新当前项、多组保留、
  默认不勾选、不可选行、取消勾选、草稿/目录缓存、VMD 就绪和忙碌保护。
- 真实 Qt 页面测试使用合成输入，残基目录读取用替身回调；验证请求只发生一次，
  结果进入现有槽并启用控件，没有启动 VMD 或真实分子分析。
- 标签覆盖普通/重复目录、同名配体链号、缺失/冲突/过大/损坏元数据、项目隔离、
  重解析点拒绝以及显示改变但内部残基值不变。
- 四个改动 Python 文件 AST 语法检查及已跟踪差异 `git diff --check` 通过。
- 沿用原 Qt 主题与控件；ui-ux-pro-max 检查侧重键盘操作、明确状态和原生交互，
  没有新增视觉体系或手机界面。本机组合截图已查看。

测试 XML：`D:/gromacs/selection-labels-final-20260907.xml`。
截图：`D:/gromacs/selection-labels-final-20260907/test_actual_checkbox_loads_onc0/checkbox-loaded.png`。

## 新上传日志的独立诊断

用户独立分析日志记录 16:50:51 在动画阶段（71.8%）报
`XDR read error = notfound`，之前 rms/rmsf/sasa/covar/anaeig/cluster/mdmat
均有成功退出记录。动画输入为预处理 fitted 轨迹；动画代码使用 MDAnalysis
按帧索引读取。当前日志没有 Python traceback，不能判断初始化、索引定位或
具体哪一帧出错，更不能认定原始 md.xtc 损坏。

动画调用位于统一绘图/CSV/报告之前，因此失败会阻断后续导出。可先取消
trajectory_animation 并单独分析；已有原始数据应保留，缓存是否复用按原规则。
两个配体氢键步骤都报没有供体/受体，不能记作测得零氢键。
do_dssp 帮助探测失败并非最终故障，后面的 gmx dssp 已成功。

本次未修改动画/氢键算法。没有读取远程完整 traceback 或复现远程 XDR 错误。

## 部署边界

目前只修改 `D:/gromacs/AutoGMX-Source-v0.6.05` 本机源码；名称虽旧，版本为 0.6.10。
原远程程序和已发布 ZIP 不会自动变化。部署时须退出无活动任务的 AutoGMX，
备份后同时替换上述两个 GUI 文件并加入新 ligand_labels.py；不要在运行中替换。
main_window.py 含此前未提交改动，本次没有整文件提交或覆盖用户其他工作。
