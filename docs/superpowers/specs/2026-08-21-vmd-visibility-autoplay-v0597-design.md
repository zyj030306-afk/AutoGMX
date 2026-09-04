# AutoGMX 0.5.97 VMD 溶剂/离子显示与自动播放设计

目标版本：0.5.97

## 1. 问题与证据

用户希望自行选择打开 VMD 时是否显示溶剂和离子，并确认该选择只控制显示/隐藏，不从轨迹中删除原子。

用户提供的 0.5.96 `viewer_session.json` 和 `vmd_launch.log` 同时证明内存安全加载已经生效：

- 会话记录 `viewer_frame_step=16`、预计加载 626 帧和约 1.93 GiB 坐标内存；
- 最新 processed 会话不再出现 `out of memory`；
- VMD 明确输出 `AutoGMX VMD session loaded: 173 frames` 和 `AutoGMX VMD frame step: 16`；
- 脚本执行完后停在 `vmd >` 提示符，没有开始播放。

现有 Tcl 只包含 `animate style Loop` 和 `animate goto 0`。前者设置循环方式，后者停在第一帧；缺少 `animate forward`，因此轨迹虽然已加载却没有动画。水和离子目前已分别创建 VMD representation，但其 `visible` 参数固定为 0，只能在 VMD 内手动打开。

## 2. 目标与非目标

### 目标

- 在 AutoGMX 分析页增加一个“打开 VMD 时显示溶剂和离子”复选框。
- 默认不勾选，保持现有蛋白–配体清晰视图。
- 勾选后让水和离子的既有 representation 在 VMD 启动时可见；未勾选时仍保留并允许用户在 VMD 内手动打开。
- VMD 成功加载超过一帧后自动从第 0 帧开始循环播放。
- 处理后轨迹、原始轨迹和等权多重复轨迹使用相同显示与播放行为。
- 改变显示选择只更新 Tcl 和会话元数据，不重新运行 GROMACS。
- 让 VMD 全帧处理缓存以处理修订号而不是应用发布版本为失效边界，避免未来纯查看器修改重复转换大型轨迹。
- 以新版本 0.5.97 发布源码 ZIP 和 SHA256；保留 0.5.96 发布物不变。

### 非目标

- 不从 GRO、XTC/TRR、PBC 中间轨迹或原始轨迹中删除溶剂/离子原子。
- 不分别提供“显示溶剂”和“显示离子”两个开关。
- 不改变自动步长、内存估算、GROMACS 命令、PBC 流程、MD、分析或科研结果。
- 不控制 VMD 播放速度，不增加速度滑块或 AutoGMX 到 VMD 的实时控制通道。
- 不自动安装或升级 VMD；官方 64 位 VMD 仍是推荐方案。

## 3. 采用方案

采用一个 GUI 复选框和两个 Tcl 参数：

1. `viewer_show_solvent_and_ions: bool` 决定水和离子 representation 的初始 `visible` 值。
2. Tcl 在全部帧加载、representation 创建和视角重置后检查 `numframes > 1`，条件成立时执行 `animate forward`。

未采用两个独立显示开关，因为用户要求的是一个“是否保留溶剂离子”的选择，单一开关已经覆盖需求。未采用抽取 solute-only 轨迹，因为用户明确选择只显示/隐藏，而且删除原子会改变文件、缓存和内存估算语义。

## 4. 界面与用户行为

在现有“VMD 加载步长”旁增加复选框：

- 文案：`打开 VMD 时显示溶剂和离子`；
- 默认：不勾选；
- 提示：`只改变初始显示，不减少轨迹文件或内存；可在 VMD 表示列表中再次切换。`；
- VMD 会话准备期间禁用，完成、失败或取消后恢复；
- 选择只影响本次 AutoGMX 界面会话，不新增持久化配置。

勾选时，所有在 `components.water_resnames` 和 `components.ion_resnames` 中识别出的水与离子 representation 初始可见。未识别到水或离子时该选项仍可安全传递，Tcl 不创建不存在的 representation。

VMD 加载后：

- 只有一帧时保持静态，不执行无意义的播放；
- 超过一帧时设置 Loop、回到第 0 帧并执行 `animate forward`；
- 用户可随时使用 VMD 自身按钮暂停、继续、快进或调整速度。

## 5. 数据流与会话元数据

GUI 把布尔值传给 `VmdSessionWorker`，再传给 `prepare_vmd_session()` 和 `render_vmd_tcl()`。会话 JSON 新增：

- `viewer_show_solvent_and_ions: true|false`；
- `viewer_autoplay: true`。

查看步长、显示选项和自动播放均属于 Tcl/查看器状态，不属于 GROMACS 处理签名。命中缓存时只重写 Tcl、刷新脚本指纹和上述查看字段；所有大型 XTC/GRO 输出继续复用。

`render_vmd_tcl()` 的显示参数必须是 Python 布尔值；非布尔调用在写 Tcl 前报用户可读错误。Tcl 只插入常量 0/1，不接受用户文本。

## 6. 缓存修订边界

0.5.96 的处理签名仍包含 `autogmx_version`，导致每次发布升级都会使全帧 VMD 缓存失效。0.5.97 引入 `vmd_processing_revision=1`：

- `autogmx_version` 继续写入会话元数据用于诊断，但不参与处理签名哈希；
- `vmd_processing_revision`、输入指纹、GROMACS 指纹、配体名、全帧 `frame_step=1`、PBC pipeline 和重复边界共同决定处理缓存；
- 未来只有 GROMACS/PBC/输出内容发生变化时才提升 `vmd_processing_revision`；纯 Tcl、显示或文案修改不提升。

一次性迁移接受 0.5.95 或 0.5.96 旧会话，但必须满足：删除 `autogmx_version` 后的旧处理字段与当前字段一致、当前修订号为 1、全部输出指纹有效。迁移后写入当前签名、修订号和版本。其他版本、处理字段差异或指纹差异一律重建。

## 7. Tcl 顺序与错误处理

生成脚本的关键顺序为：

1. `mol new` 加载 GRO；
2. `mol addfile ... step N waitfor all` 加载轨迹；
3. 创建蛋白、配体、水、离子及其他 representation；
4. `animate style Loop`；
5. `animate goto 0`；
6. `display resetview`；
7. `if {[molinfo $autogmx_molid get numframes] > 1} { animate forward }`；
8. 输出已加载帧数、步长、溶剂/离子初始可见性和自动播放状态。

如果 VMD 在 `waitfor all` 前发生外部进程错误，现有 `vmd_launch.log` 继续保留原生输出。自动播放不吞掉错误，不改变 AutoGMX 的完成、失败、取消、线程和日志生命周期。

## 8. 测试设计

至少覆盖：

- GUI 复选框存在、默认未勾选、忙碌时禁用、结束后恢复；
- worker 把布尔值传到 `prepare_vmd_session()`；
- 默认 Tcl 的水和离子 representation 仍存在但初始隐藏；
- 勾选后的水和离子 representation 初始可见；
- 蛋白和配体可见性不受影响，其他未知组分仍默认隐藏；
- Tcl 在 `waitfor all` 和 representation 创建后、脚本结束前包含多帧条件和 `animate forward`；
- 单帧条件不会无条件启动播放；
- 会话 JSON 记录显示选择和自动播放；
- 同一输入切换显示选择时复用大型轨迹、GROMACS 调用次数不增加，只更新 Tcl/脚本指纹；
- 0.5.96 实际形态的缓存迁移成功；处理字段变化或输出损坏时拒绝迁移；
- 相同 `vmd_processing_revision` 的后续版本签名不因应用版本变化；修订号变化时签名必须变化；
- 0.5.96 的内存安全步长、线程安全、processed/raw/ensemble、盒子预览和发布保护回归继续通过。

随后运行聚焦 VMD/Qt 测试、完整 pytest、Python 语法编译，并从最终 ZIP 解压后运行发布聚焦测试。真实 VMD 冒烟验证由用户机器完成，成功标准是日志出现 loaded frames 后窗口自动播放，并按复选框初始显示或隐藏水/离子。

## 9. 版本与发布

- 将版本从 0.5.96 提升到 0.5.97。
- 更新 README、用户指南、安装指南、修改记录、0.5.97 修改文件清单和测试报告。
- 生成并复验 `dist/AutoGMX-Source-v0.5.97.zip` 与 `.sha256`。
- 不覆盖、重写或删除 0.5.96 ZIP 与校验文件。

## 10. 完成标准

- 默认打开 VMD 时水和离子隐藏，勾选后初始可见，且两种情况都保留完整轨迹原子。
- 多帧 VMD 会话在加载完成后自动循环播放，不再停在第一帧提示符。
- 更改显示选择不触发 GROMACS，符合条件的 0.5.96 会话升级后不重新转换。
- 自动步长和全部科研处理保持不变。
- 聚焦、完整和解压包测试通过，0.5.96 发布物保持不变。
